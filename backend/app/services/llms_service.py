from app.utils.tools_utils import (
    ToolsDefinitions as tools,
    execute_tool,
)

from app.services.vcelldb_service import (
    fetch_biomodels,
    get_vcml_file,
    get_diagram_image,
)

from app.utils.system_prompt import SYSTEM_PROMPT
from app.utils.faq_registry import FAQ_REGISTRY

from app.schemas.vcelldb_schema import BiomodelRequestParams
from app.core.litellm import get_litellm_client
from app.core.config import settings
import base64
import json
from app.core.logger import get_logger

logger = get_logger("llm_service")

LOCAL_MODEL = "local-model"

# Upper bound on model -> tool -> model rounds in get_response_with_tools.
MAX_TOOL_ROUNDS = 5


def _key_for_model(virtual_key: str, model: str) -> str:
    """
    A user's budget is enforced across every model on their virtual key, so
    retrying a budget-exceeded request against local-model with that same
    key would just fail again. Use the unconstrained master key instead.
    """
    if model == LOCAL_MODEL and settings.LITELLM_MASTER_KEY:
        return settings.LITELLM_MASTER_KEY
    return virtual_key


def _is_budget_error(error: Exception) -> bool:
    status_code = getattr(error, "status_code", None)
    error_text = str(error).lower()
    return status_code in {400, 402, 429} and any(
        marker in error_text for marker in ("budget", "quota", "limit", "exceeded")
    )


async def _create_chat_completion(virtual_key: str, model: str, **kwargs):
    """
    Call the requested model; on a budget-exceeded error, silently retry
    against local-model using the master key.
    """
    client = get_litellm_client(_key_for_model(virtual_key, model))
    try:
        return await client.chat.completions.create(model=model, **kwargs)
    except Exception as error:
        if model != LOCAL_MODEL and _is_budget_error(error):
            logger.info(
                f"Budget limit reached for {model}; falling back to {LOCAL_MODEL}"
            )
            local_client = get_litellm_client(_key_for_model(virtual_key, LOCAL_MODEL))
            return await local_client.chat.completions.create(
                model=LOCAL_MODEL, **kwargs
            )
        raise


async def get_llm_response(
    system_prompt: str,
    user_prompt: str,
    virtual_key: str,
    model: str,
):
    """
    Helper function to get a response from the LLM.
    args:
        system_prompt (str): The system prompt to guide the LLM.
        user_prompt (str): The user's query or request.
        virtual_key (str): The caller's LiteLLM virtual key.
        model (str): The LiteLLM model alias to use.
    returns:
        str: The response from the LLM.
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    response = await _create_chat_completion(
        virtual_key,
        model,
        messages=messages,
    )

    return response.choices[0].message.content


def _parse_tool_arguments(arguments: str) -> dict | None:
    """
    The arguments of a tool call, or None if they are not a JSON object. Some
    models send an empty string for a tool that takes no arguments.
    """
    try:
        args = json.loads(arguments or "{}")
    except (TypeError, ValueError):
        return None
    return args if isinstance(args, dict) else None


async def get_response_with_tools(
    conversation_history: list[dict],
    virtual_key: str,
    model: str,
    auth0_token: str | None = None,
) -> tuple[str, list, str]:
    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT,
        },
    ]

    messages = messages + conversation_history

    user_prompt = conversation_history[-1]["content"]

    logger.info(f"User prompt: {user_prompt}")

    bmkeys = []

    # The model may need several tool rounds (search, then search again with
    # different arguments when the first result is empty). Gemini does this
    # readily; the old single-round code took its second tool call as the final
    # answer, got content=None, and the route returned a 500. Keep looping
    # until the model answers in prose, with a cap so a model that never stops
    # asking for tools still terminates.
    for _ in range(MAX_TOOL_ROUNDS):
        completion = await _create_chat_completion(
            virtual_key,
            model,
            messages=messages,
            tools=tools,
            tool_choice="auto",
        )
        response_message = completion.choices[0].message
        tool_calls = response_message.tool_calls

        if not tool_calls:
            break

        assistant_message = response_message.model_dump(exclude_none=True)
        messages.append(assistant_message)

        for tool_call, sent_call in zip(tool_calls, assistant_message["tool_calls"]):
            # Extract the function name and arguments
            name = tool_call.function.name
            args = _parse_tool_arguments(tool_call.function.arguments)

            if not args:
                # Keep the history that goes back to the provider valid JSON.
                sent_call["function"]["arguments"] = "{}"

            if args is None:
                logger.warning(f"Tool Call: {name} with invalid arguments")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": "Error: the arguments were not a valid JSON object, "
                        "so the tool did not run. Call it again with valid arguments.",
                    }
                )
                continue

            logger.info(f"Tool Call: {name} with args: {args}")

            # Execute the tool function
            result = await execute_tool(name, args, auth0_token)

            logger.info(f"Tool Result: {str(result)[:500]}")

            # Extract bmkeys only if result is a dictionary and contains the expected key
            if isinstance(result, dict):
                bmkeys = result.get("unique_model_keys (bmkey)", [])

            # Send the result back to the model
            messages.append(
                {"role": "tool", "tool_call_id": tool_call.id, "content": str(result)}
            )

        logger.info(str(messages))
    else:
        # Round cap reached with the model still asking for tools. Forbid
        # further tool calls so this request yields prose from what it has.
        logger.info(f"Tool round cap ({MAX_TOOL_ROUNDS}) reached; forcing a text answer")
        completion = await _create_chat_completion(
            virtual_key,
            model,
            messages=messages,
            tools=tools,
            tool_choice="none",
        )
        response_message = completion.choices[0].message

    final_response = response_message.content or ""

    logger.info(f"LLM Response: {final_response}")

    return final_response, bmkeys, completion.model


async def get_faq_response(
    faq_id: str,
    virtual_key: str,
    model: str,
) -> tuple[str, list, str]:
    """
    Answer a hardcoded /chat quick-action FAQ. The tool and its arguments are
    looked up from FAQ_REGISTRY instead of letting the LLM decide, so this
    skips the tool-selection completion call entirely and only spends one
    LLM call formatting the tool result into a response.

    args:
        faq_id (str): Key into FAQ_REGISTRY identifying which quick action was clicked.
        virtual_key (str): The caller's LiteLLM virtual key.
        model (str): The LiteLLM model alias to use.
    returns:
        tuple[str, list, str]: The final response, bmkeys list, and model actually used.
    """
    faq = FAQ_REGISTRY.get(faq_id)
    if faq is None:
        raise ValueError(f"Unknown FAQ id: {faq_id}")

    logger.info(f"FAQ fast-path: {faq_id} -> tool {faq['tool']} args {faq['args']}")

    # execute_tool may mutate the args dict it's given (e.g. fetch_biomodels forces maxRows); pass a copy so FAQ_REGISTRY's entries stay untouched.
    result = await execute_tool(faq["tool"], dict(faq["args"]))

    logger.info(f"FAQ tool result: {str(result)[:500]}")

    bmkeys = []
    if isinstance(result, dict):
        bmkeys = result.get("unique_model_keys (bmkey)", [])

    user_prompt = f"Here is the data retrieved for this request: {result}\n\n{faq['question']}"

    response = await _create_chat_completion(
        virtual_key,
        model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    )

    final_response = response.choices[0].message.content

    logger.info(f"FAQ LLM Response: {final_response}")

    return final_response, bmkeys, response.model


async def analyse_vcml(
    biomodel_id: str, virtual_key: str, model: str, auth0_token: str | None = None
):
    """
    Analyze VCML content for a given biomodel.

    args:
        biomodel_id (str): The ID of the biomodel to analyze.
        virtual_key (str): The caller's LiteLLM virtual key.
        model (str): The LiteLLM model alias to use.
        auth0_token (str | None): Verified Auth0 access token for the
            logged-in user, if any. Needed to analyze a private or shared
            biomodel's VCML.
    returns:
        str: The VCML analysis response.
    """
    try:
        # Fetch VCML details
        logger.info(f"Fetching VCML file for biomodel: {biomodel_id}")
        vcml = await get_vcml_file(
            biomodel_id, truncate=False, auth0_token=auth0_token
        )
        # Analyze VCML with LLM
        logger.info(
            f"Analyzing VCML file for biomodel: {biomodel_id} with content: {str(vcml[:500])}"
        )
        vcml_system_prompt = "You are a VCell BioModel Assistant, designed to help users understand and interact with biological models in VCell. Your task is to provide human-readable, concise responses based on the given VCML."
        vcml_prompt = f"Analyze the following VCML content for Biomodel {biomodel_id}: {str(vcml)}"
        vcml_analysis = await get_llm_response(
            vcml_system_prompt, vcml_prompt, virtual_key, model
        )
        return vcml_analysis
    except Exception as e:
        logger.error(
            f"Error analyzing VCML for biomodel {biomodel_id}: {str(e)}", exc_info=True
        )
        return f"An error occurred during VCML analysis: {str(e)}"


async def analyse_biomodel(
    biomodel_id: str,
    user_prompt: str,
    virtual_key: str,
    model: str,
    auth0_token: str | None = None,
):
    """
    Analyze user query with biomodel context.

    args:
        biomodel_id (str): The ID of the biomodel to analyze.
        user_prompt (str): The user's query or request.
        virtual_key (str): The caller's LiteLLM virtual key.
        model (str): The LiteLLM model alias to use.
        auth0_token (str | None): Verified Auth0 access token for the
            logged-in user, if any.
    returns:
        str: The AI analysis response.
    """
    try:
        # Fetch Biomodel Information using BiomodelRequestParams
        params_dict = {
            "bmId": biomodel_id,
            "bmName": "",
            "category": "all",
            "owner": "",
            "startRow": 1,
            "maxRows": 1,
            "orderBy": "date_desc",
        }
        # Fetch biomodel details
        biomodel_params = BiomodelRequestParams(**params_dict)
        biomodels_info = await fetch_biomodels(biomodel_params, auth0_token)
        # Include relevant biomodel details in the user prompt
        biomodel_info = f"Here is some information about Biomodel {biomodel_id}: {str(biomodels_info)}"
        enhanced_user_prompt = f"{biomodel_info}\n\n{user_prompt}"
        # Analyze the user prompt with added biomodel context
        system_prompt = "You are a VCell BioModel Assistant, designed to help users understand and interact with biological models in VCell. Your task is to provide human-readable, accurate responses based on the given data. Give a response to the user's query, considering the provided biomodel information."
        user_analysis_response = await get_llm_response(
            system_prompt, enhanced_user_prompt, virtual_key, model
        )
        return user_analysis_response
    except Exception as e:
        logger.error(f"Error analyzing AI for biomodel {biomodel_id}: {str(e)}")
        return f"An error occurred during AI analysis: {str(e)}"


async def analyse_diagram(
    biomodel_id: str, virtual_key: str, model: str, auth0_token: str | None = None
):
    """
    Analyze diagram for a given biomodel.

    args:
        biomodel_id (str): The ID of the biomodel to analyze.
        virtual_key (str): The caller's LiteLLM virtual key.
        model (str): The LiteLLM model alias to use.
        auth0_token (str | None): Verified Auth0 access token for the
            logged-in user, if any. Required to analyze a private or
            shared biomodel's diagram.
    returns:
        str: The diagram analysis response.
    """
    try:
        # Fetch Biomodel Information for context
        params_dict = {
            "bmId": biomodel_id,
            "bmName": "",
            "category": "all",
            "owner": "",
            # "savedLow": None,
            # "savedHigh": None,
            "startRow": 1,
            "maxRows": 1,
            "orderBy": "date_desc",
        }
        biomodel_params = BiomodelRequestParams(**params_dict)
        biomodels_info = await fetch_biomodels(biomodel_params, auth0_token)
        biomodel_info = f"Here is some information about Biomodel {biomodel_id}: {str(biomodels_info)}"

        # Fetch the diagram image ourselves and inline it as base64: the
        # LLM provider fetches image_url URLs from its own infrastructure,
        # with no way for it to send our Authorization header, so a plain
        # VCell URL can never work for a private/shared biomodel.
        image_bytes = await get_diagram_image(biomodel_id, auth0_token)
        image_data_uri = f"data:image/png;base64,{base64.b64encode(image_bytes).decode('utf-8')}"
        # Diagram Analysis
        diagram_analysis_prompt = (
            "You are a VCell BioModel Assistant, designed to help users understand and interact with biological models in VCell. "
            + biomodel_info
            + "Your task is to analyze the diagram of the biomodel and provide a concise description of its components, interactions, and any other relevant information. "
        )
        diagram_analysis_prompt = [
            {"type": "text", "text": diagram_analysis_prompt},
            {"type": "image_url", "image_url": {"url": image_data_uri}},
        ]
        response = await _create_chat_completion(
            virtual_key,
            model,
            messages=[
                {
                    "role": "user",
                    "content": diagram_analysis_prompt,
                }
            ],
        )
        diagram_analysis = response.choices[0].message.content
        return diagram_analysis
    except Exception as e:
        logger.error(f"Error analyzing diagram for biomodel {biomodel_id}: {str(e)}")
        return f"An error occurred during diagram analysis: {str(e)}"
