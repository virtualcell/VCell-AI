from typing import List

import httpx
from pydantic import ValidationError

from app.services.vcelldb_service import (
    fetch_biomodels,
    fetch_simulation_details,
    get_vcml_file,
    fetch_publications,
    attach_publications_to_biomodels,
)
from app.services.knowledge_base_service import get_similar_chunks
from app.schemas.vcelldb_schema import BiomodelRequestParams, SimulationRequestParams
from app.schemas.tool_schema import (
    ToolDefinition,
    ToolDefinitions,
    FunctionDefinition,
    ParameterSchema,
)
from app.core.logger import get_logger

logger = get_logger("tools_utils")

# Function calling Definitions using Pydantic schema objects
fetch_biomodels_tool = ToolDefinition(
    type="function",
    function=FunctionDefinition(
        name="fetch_biomodels",
        description="Retrieves a list of biomodels from the VCell database based on various filtering criteria such as the biomodel name, category, owner, and saved date range. This allows to search for specific biomodels based on their attributes and retrieve the results.",
        parameters=ParameterSchema(
            type="object",
            properties={
                "bmId": {
                    "type": "string",
                    "default": "",
                    "description": "The unique identifier of the biomodel. This can be used to retrieve specific biomodels directly by their ID.",
                },
                "bmName": {
                    "type": "string",
                    "default": "",
                    "description": "The name or part of the name of the biomodel you are searching for. This can be used to find biomodels that match the provided name or keyword.",
                },
                "category": {
                    "type": "string",
                    "enum": ["all", "public", "shared", "tutorial", "education"],
                    "description": "The category under which the biomodels are classified. Options include: 'all', 'public', 'shared', 'tutorial', and 'education'. Note that 'tutorial' and 'education' are curated collections owned by the 'tutorial' and 'Education' accounts respectively, so they ignore the 'owner' filter; combine 'owner' with 'all' or 'public' instead.",
                },
                "owner": {
                    "type": "string",
                    "default": "",
                    "description": "The owner of the biomodel. This filter allows users to search for biomodels owned by a specific user.",
                },
                # "savedLow": {
                #     "type": "string",
                #     "default": "",
                #     "format": "date",
                #     "description": "The lower bound of the saved date range for biomodels. Only biomodels saved after this date will be included in the results (format: YYYY-MM-DD).",
                # },
                # "savedHigh": {
                #     "type": "string",
                #     "default": "",
                #     "format": "date",
                #     "description": "The upper bound of the saved date range for biomodels. Only biomodels saved before this date will be included in the results (format: YYYY-MM-DD).",
                # },
                "startRow": {
                    "type": "integer",
                    "default": 1,
                    "description": "The starting row for pagination. This determines the first result to be included in the response.",
                },
                "maxRows": {
                    "type": "integer",
                    "default": 1000,
                    "description": "The maximum number of results to return per page.",
                },
                "orderBy": {
                    "type": "string",
                    "enum": ["date_desc", "date_asc", "name_desc", "name_asc"],
                    "default": "date_desc",
                    "description": "The order in which the biomodels should be sorted.",
                },
            },
            required=[
                "bmId",
                "bmName",
                "category",
                "owner",
                # "savedLow",
                # "savedHigh",
                "startRow",
                "maxRows",
                "orderBy",
            ],
            additionalProperties=False,
        ),
        strict=True,
    ),
)

fetch_simulation_details_tool = ToolDefinition(
    type="function",
    function=FunctionDefinition(
        name="fetch_simulation_details",
        description="Fetches detailed information about a specific simulation id. This function allows to retrieve all available details about a simulation, including simulation parameters, solver information, and result data. Use only when biomodel id and simulation id are given.",
        parameters=ParameterSchema(
            type="object",
            properties={
                "bmId": {
                    "type": "string",
                    "description": "Biomodel ID for which simulations will be fetched",
                },
                "simId": {
                    "type": "string",
                    "description": "Simulation ID to fetch specific simulation details",
                },
            },
            required=["bmId", "simId"],
            additionalProperties=False,
        ),
        strict=True,
    ),
)

get_vcml_file_tool = ToolDefinition(
    type="function",
    function=FunctionDefinition(
        name="get_vcml_file",
        description="Retrieves the VCML (Virtual Cell Markup Language) file content for a specified biomodel. VCML files provide a detailed, machine-readable description of a biomodel's structure and behavior, which is used for simulation and model analysis. This function allows to download the VCML representation of a biomodel for further analysis.",
        parameters=ParameterSchema(
            type="object",
            properties={
                "biomodel_id": {
                    "type": "string",
                    "description": "ID of the biomodel to retrieve VCML",
                }
            },
            required=["biomodel_id"],
            additionalProperties=False,
        ),
        strict=True,
    ),
)

search_vcell_knowledge_base_tool = ToolDefinition(
    type="function",
    function=FunctionDefinition(
        name="search_vcell_knowledge_base",
        description="Use this tool for ANY query that is NOT about fetching specific biomodels, simulations, or VCML files from the database. This tool searches the VCell knowledge base for general information, concepts, explanations, tutorials, software usage guides, biomodel creation instructions, simulation setup help, and any VCell-related educational content. IMPORTANT: Use this tool when the user asks for knowledge, information, explanations, or help with VCell concepts - NOT when they want to fetch specific data from the database. If the retrieved chunks are not relevant to the user's question, you can discard them and not use them in your response. This tool is your primary source for answering questions about VCell functionality, concepts, and how-to information.",
        parameters=ParameterSchema(
            type="object",
            properties={
                "query": {
                    "type": "string",
                    "description": "The search query to find relevant information in the VCell knowledge base. This should be a natural language question or topic about VCell concepts, usage, tutorials, or general information.",
                },
                "limit": {
                    "type": "integer",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 20,
                    "description": "The maximum number of relevant knowledge base chunks to return. Default is 5.",
                },
            },
            required=["query", "limit"],
            additionalProperties=False,
        ),
        strict=True,
    ),
)

fetch_publications_tool = ToolDefinition(
    type="function",
    function=FunctionDefinition(
        name="fetch_publications",
        description="Retrieves a list of publications from the VCell database. This function fetches all available publications including their metadata, status information, and associated data. Publications represent research papers, models, and other scientific content available in the VCell system. If asked for publications, research papers, pubmed articles, etc. use this tool. Retrieve publications then use what you need on the user's query.",
        parameters=ParameterSchema(
            type="object",
            properties={},
            required=[],
            additionalProperties=False,
        ),
        strict=True,
    ),
)

# List of all tool definitions
ToolsDefinitions = [
    fetch_biomodels_tool,
    fetch_simulation_details_tool,
    get_vcml_file_tool,
    search_vcell_knowledge_base_tool,
    fetch_publications_tool,
]


def _tool_error(name: str, error: Exception) -> dict:
    """
    Describe a failed tool call to the model. Exception text can hold URLs and
    internal addresses, so only the parts that help the model are passed on.
    """
    if isinstance(error, httpx.HTTPStatusError):
        reason = f"VCell answered with HTTP status {error.response.status_code}"
    elif isinstance(error, ValidationError) and error.title in (
        BiomodelRequestParams.__name__,
        SimulationRequestParams.__name__,
    ):
        reason = "invalid arguments: " + "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
    else:
        reason = type(error).__name__
    return {
        "status": "error",
        "message": f"{name} failed ({reason}). This is not an empty result: "
        "do not tell the user that nothing was found.",
    }


# Tool Executor Function
async def execute_tool(name, args, auth0_token: str | None = None):
    """
    Executes a function based on the provided tool name and arguments.
    Args:
        name (str): The name of the function to call (tool).
        args (dict): The arguments to pass to the function.
        auth0_token (str | None): Verified Auth0 access token for the
            logged-in user, if any. Forwarded to tools that support
            including the user's private/shared data.
    Returns:
        The result of the function call, or {"status": "error", "message": ...}
        if the call failed, like the knowledge base functions.
    """
    try:
        if name == "fetch_biomodels":
            logger.info(f"Executing tool: {name}")
            # Handle empty fields and validate
            # if args.get("savedLow") == "":
            #     args["savedLow"] = None
            # if args.get("savedHigh") == "":
            #     args["savedHigh"] = None
            args["maxRows"] = 1000
            params = BiomodelRequestParams(**args)
            result = await fetch_biomodels(params, auth0_token)
            # Give the model real publication metadata to cite, rather than
            # leaving it to parse the free-text `annot` field for a citation.
            await attach_publications_to_biomodels(result.get("data", []))
            return result

        elif name == "fetch_simulation_details":
            params = SimulationRequestParams(**args)
            return await fetch_simulation_details(params, auth0_token)

        elif name == "get_vcml_file":
            return await get_vcml_file(args["biomodel_id"], auth0_token=auth0_token)

        elif name == "search_vcell_knowledge_base":
            query = args["query"]
            limit = args.get("limit", 5)
            logger.info(f"Executing tool: {name} with query {query}")
            return get_similar_chunks(query=query, limit=limit)

        elif name == "fetch_publications":
            return await fetch_publications()

        else:
            return {"status": "error", "message": f"Unknown tool: {name}"}

    except Exception as e:
        logger.error(f"Tool {name} failed: {str(e)}", exc_info=True)
        return _tool_error(name, e)
