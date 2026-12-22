import re

import httpx
from typing import List, Optional
from fastapi import HTTPException, Response
from app.schemas.vcelldb_schema import BiomodelRequestParams, SimulationRequestParams
from app.services.vcelldb_service import (
    fetch_biomodels,
    fetch_simulation_details,
    get_vcml_file,
    get_bngl_file,
    get_sbml_file,
    get_diagram_url,
    get_diagram_image,
    fetch_biomodel_applications_files,
    download_biomodel_file,
    fetch_publications,
    fetch_biomodel_publications,
    _get_publications_index,
)
from app.services.publications_service import (
    get_publications_for_biomodel,
    get_biomodel_keys_with_publications,
    get_publications_listing,
    get_publications_listing_live,
)
from app.services.model_summary_service import get_stored_summary
from app.core.logger import get_logger

logger = get_logger("vcelldb_controller")


async def get_biomodels_controller(
    params: BiomodelRequestParams, auth0_token: Optional[str] = None
) -> dict:
    """
    Controller function to retrieve biomodels based on filters and sorting.
    Raises:
        HTTPException: If the VCell API request fails.
    """
    try:
        biomodels = await fetch_biomodels(params, auth0_token)
        return biomodels
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code, detail="Error fetching biomodels."
        )
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=500, detail="Error communicating with VCell API."
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def get_simulation_details_controller(
    params: SimulationRequestParams, auth0_token: Optional[str] = None
) -> dict:
    """
    Controller function to fetch detailed simulation data for a biomodel.
    Raises:
        HTTPException: If the VCell API request fails.
    """
    try:
        simulation = await fetch_simulation_details(params, auth0_token)
        return simulation
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail="Error fetching simulation details.",
        )
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=500, detail="Error communicating with VCell API."
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def get_vcml_controller(
    biomodel_id: str, truncate: bool = False, auth0_token: Optional[str] = None
) -> str:
    """
    Controller function to fetch the contents of the VCML file for a biomodel.
    Raises:
        HTTPException: If the URL cannot be generated.
    """
    try:
        return await get_vcml_file(biomodel_id, truncate, auth0_token=auth0_token)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error fetching VCML URL.")


async def get_bngl_controller(
    biomodel_id: str, auth0_token: Optional[str] = None
) -> dict:
    """
    Controller function to fetch the contents of the BNGL file for a biomodel.
    Returns:
        dict: Contains the BNGL data, or empty data if the model is not rule-based
        (get_bngl_file already returns "" for that case).
    Raises:
        HTTPException: If the VCell API request fails.
    """
    try:
        bngl_content = await get_bngl_file(biomodel_id, auth0_token=auth0_token)
        return {"data": bngl_content}
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error fetching BNGL file.")


async def get_sbml_controller(
    biomodel_id: str, auth0_token: Optional[str] = None
) -> str:
    """
    Controller function to fetch the contents of the SBML file for a biomodel.
    Raises:
        HTTPException: If the URL cannot be generated.
    """
    try:
        return await get_sbml_file(biomodel_id, auth0_token)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error fetching SBML URL.")


async def get_diagram_url_controller(biomodel_id: str) -> str:
    """
    Controller function to fetch the URL of the diagram image for a biomodel.
    Raises:
        HTTPException: If the URL cannot be generated.
    """
    try:
        return await get_diagram_url(biomodel_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error fetching diagram URL.")


async def get_diagram_image_controller(
    biomodel_id: str, auth0_token: Optional[str] = None
) -> Response:
    """
    Controller function to fetch the diagram image for a biomodel and return it as a PNG response.
    Raises:
        HTTPException: If the image cannot be fetched.
    """
    try:
        image_bytes = await get_diagram_image(biomodel_id, auth0_token)
        return Response(content=image_bytes, media_type="image/png")
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail="Biomodel not found.")
        raise HTTPException(
            status_code=e.response.status_code, detail="Error fetching diagram image."
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail="Error fetching diagram image.")


async def get_biomodel_applications_files_controller(
    biomodel_id: str, auth0_token: Optional[str] = None
) -> dict:
    """
    Controller function to fetch applications data along with SBML and BNGL file URLs for a biomodel.
    Raises:
        HTTPException: If the VCell API request fails.
    """
    try:
        return await fetch_biomodel_applications_files(biomodel_id, auth0_token)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail="Biomodel not found.")
        raise HTTPException(
            status_code=e.response.status_code,
            detail="Error fetching biomodel applications.",
        )
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=500, detail="Error communicating with VCell API. " + str(e)
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def get_biomodel_publications_controller(biomodel_id: str) -> List[dict]:
    """
    Controller function to fetch the publications referencing a biomodel.

    Reads the synced Supabase tables first and falls back to the live VCell feed
    when nothing is stored, so the section keeps working before the first sync
    and if Supabase is unreachable.

    Raises:
        HTTPException: If the VCell API request fails.
    """
    try:
        try:
            stored = get_publications_for_biomodel(biomodel_id)
            if stored:
                return stored
        except Exception as e:
            logger.warning(
                f"Supabase publications lookup failed for {biomodel_id}, "
                f"falling back to the live feed: {str(e)}"
            )

        return await fetch_biomodel_publications(biomodel_id)
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail="Error fetching biomodel publications.",
        )
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=500, detail="Error communicating with VCell API."
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def get_published_biomodel_keys_controller() -> List[str]:
    """
    Controller function to list the biomodels that any publication references.

    Falls back to the live VCell feed when Supabase has nothing stored, so the
    search filter still works before the first publications sync.
    """
    try:
        keys = get_biomodel_keys_with_publications()
        if keys:
            return keys
    except Exception as e:
        logger.warning(
            f"Supabase lookup of published biomodels failed, "
            f"falling back to the live feed: {str(e)}"
        )

    try:
        index = await _get_publications_index()
        return sorted(index.keys())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def get_biomodel_summary_controller(biomodel_id: str) -> dict:
    """
    Controller function to fetch the stored AI-generated summary for a biomodel.
    Raises:
        HTTPException: 404 when no summary has been generated for this biomodel.
    """
    try:
        row = get_stored_summary(biomodel_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if not row or row.get("status") != "ok" or not row.get("summary_md"):
        raise HTTPException(
            status_code=404, detail="No summary has been generated for this biomodel."
        )

    return {
        "bmKey": str(row["bm_key"]),
        "summary": row["summary_md"],
        "modelUsed": row.get("llm_model"),
        "generatedAt": row.get("generated_at"),
    }


async def get_publications_listing_controller() -> List[dict]:
    """
    Controller function for the published-models listing.

    Reads the live VCell feed so newly added publications show up without
    waiting for a sync, and falls back to the synced Supabase snapshot when
    that feed is unreachable.
    """
    try:
        live = await get_publications_listing_live()
        if live:
            return live
        logger.warning("Live publications feed returned nothing; using the stored copy")
    except Exception as e:
        logger.warning(
            f"Live publications feed unavailable, using the stored copy: {str(e)}"
        )

    try:
        return get_publications_listing()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def get_publications_controller() -> List[dict]:
    """
    Controller function to fetch publications from the VCell API.
    Raises:
        HTTPException: If the VCell API request fails.
    """
    try:
        publications = await fetch_publications()
        return publications
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code, detail="Error fetching publications."
        )
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=500, detail="Error communicating with VCell API."
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _download_file_name(biomodel_id: str, file_format: str, appname: Optional[str]) -> str:
    """A safe attachment name: <bmKey>[_<application>].<format>."""
    stem = biomodel_id
    if appname and file_format != "vcml":
        stem = f"{biomodel_id}_{appname}"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "biomodel"
    return f"{stem}.{file_format}"


def _download_error_detail(
    status: int,
    biomodel_id: str,
    file_format: str,
    appname: Optional[str],
    signed_in: bool,
) -> str:
    """What the user is told when VCell refuses a download."""
    if status in (429, 503):
        return "VCell is busy; try again shortly."
    if status == 404:
        # VCell answers 404 alike for a model that doesn't exist, a private one
        # the caller can't see, and an unknown application: it can't tell us which.
        what = f"Biomodel {biomodel_id}"
        if appname and file_format != "vcml":
            what += f" (application '{appname}')"
        if signed_in:
            return (
                f"{what} was not found, or you don't have access to it. "
                "Private models need a VCell account linked to your login."
            )
        return f"{what} was not found, or it is private. Sign in to download your own private models."
    return f"VCell could not provide the {file_format.upper()} file ({status})."


async def download_biomodel_file_controller(
    biomodel_id: str,
    file_format: str,
    appname: Optional[str] = None,
    auth0_token: Optional[str] = None,
) -> Response:
    """
    Controller for a VCML/SBML/BNGL download through vcell-ai. VCell's own
    error status is passed on (404 for an unknown or private model, 429/503 when
    VCell refuses after vcell_http's retries), with VCell's message where it has one.
    """
    try:
        content, media_type = await download_biomodel_file(
            biomodel_id, file_format, appname, auth0_token
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        headers = {}
        if "Retry-After" in e.response.headers:
            headers["Retry-After"] = e.response.headers["Retry-After"]
        detail = _download_error_detail(
            status, biomodel_id, file_format, appname, signed_in=auth0_token is not None
        )
        raise HTTPException(status_code=status, detail=detail, headers=headers or None)
    except httpx.RequestError:
        raise HTTPException(status_code=502, detail="Error communicating with VCell API.")
    file_name = _download_file_name(biomodel_id, file_format, appname)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )
