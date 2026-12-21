from fastapi import APIRouter, Depends, HTTPException, Response
from typing import List, Literal, Optional
from app.core.auth import get_optional_auth0_token
from app.schemas.vcelldb_schema import BiomodelRequestParams, SimulationRequestParams
from app.controllers.vcelldb_controller import (
    get_biomodels_controller,
    get_simulation_details_controller,
    get_vcml_controller,
    get_bngl_controller,
    get_sbml_controller,
    get_diagram_url_controller,
    get_diagram_image_controller,
    get_biomodel_applications_files_controller,
    download_biomodel_file_controller,
    get_publications_controller,
    get_biomodel_publications_controller,
    get_biomodel_summary_controller,
    get_published_biomodel_keys_controller,
    get_publications_listing_controller,
)

router = APIRouter()


@router.get("/biomodel", response_model=dict)
async def get_biomodels(
    params: BiomodelRequestParams = Depends(),
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Endpoint to retrieve biomodels based on provided filters and sorting.
    If a valid Authorization bearer token is sent, results also include
    the logged-in user's private and shared biomodels.
    """
    try:
        return await get_biomodels_controller(params, auth0_token)
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/simulations", response_model=dict)
async def get_simulations(
    biomodel_id: str,
    params: SimulationRequestParams = Depends(),
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Endpoint to retrieve simulations for a specific biomodel by biomodel ID.
    """
    params.bmId = biomodel_id
    try:
        return await get_simulation_details_controller(params, auth0_token)
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/biomodel.vcml", response_model=str)
async def get_vcml(
    biomodel_id: str,
    truncate: bool = False,
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Endpoint to get VCML file contents for a given biomodel.
    """
    try:
        return await get_vcml_controller(biomodel_id, truncate, auth0_token)
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/biomodel.bngl", response_model=dict)
async def get_bngl(
    biomodel_id: str,
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Endpoint to get BNGL file contents for a given biomodel.
    Returns empty data if the model is not rule-based.
    """
    try:
        return await get_bngl_controller(biomodel_id, auth0_token)
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/biomodel.sbml", response_model=str)
async def get_sbml(
    biomodel_id: str,
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Endpoint to get SBML file contents for a given biomodel.
    """
    try:
        return await get_sbml_controller(biomodel_id, auth0_token)
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/diagram", response_model=str)
async def get_diagram_url(biomodel_id: str):
    """
    Endpoint to get the diagram image URL for a given biomodel.
    """
    try:
        return await get_diagram_url_controller(biomodel_id)
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/diagram/image")
async def get_diagram_image(
    biomodel_id: str,
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Endpoint to get the diagram image (PNG) for a given biomodel. If a
    valid Authorization bearer token is sent, this also works for private
    and shared biomodels.
    """
    return await get_diagram_image_controller(biomodel_id, auth0_token)


@router.get("/biomodel/{biomodel_id}/download/{file_format}")
async def download_biomodel_file(
    biomodel_id: str,
    file_format: Literal["vcml", "sbml", "bngl"],
    appname: Optional[str] = None,
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Download a biomodel's VCML, or an application's SBML or BNGL (pass
    `appname`), as VCell exports it. Goes through vcell-ai rather than straight
    to VCell, so a linked login's private models download too.
    """
    return await download_biomodel_file_controller(
        biomodel_id, file_format, appname, auth0_token
    )


@router.get("/biomodel/{biomodel_id}/applications/files", response_model=dict)
async def get_biomodel_applications_files(
    biomodel_id: str,
    auth0_token: Optional[str] = Depends(get_optional_auth0_token),
):
    """
    Endpoint to get applications data along with SBML and BNGL file URLs for a given biomodel.
    """
    try:
        return await get_biomodel_applications_files_controller(
            biomodel_id, auth0_token
        )
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/publications", response_model=List[dict])
async def get_biomodel_publications(biomodel_id: str):
    """
    Endpoint to retrieve the publications that reference a given biomodel.
    Returns an empty list for the many biomodels that aren't cited anywhere.
    """
    try:
        return await get_biomodel_publications_controller(biomodel_id)
    except HTTPException as e:
        raise e


@router.get("/biomodel/{biomodel_id}/summary", response_model=dict)
async def get_biomodel_summary(biomodel_id: str):
    """
    Endpoint to retrieve the precomputed AI-generated summary for a biomodel.
    Returns 404 for biomodels that have not been summarized yet.
    """
    try:
        return await get_biomodel_summary_controller(biomodel_id)
    except HTTPException as e:
        raise e


@router.get("/biomodels/with-publications", response_model=List[str])
async def get_published_biomodel_keys():
    """
    Endpoint listing the biomodel keys that any publication references, so the
    search page can filter to published models without a request per result.
    """
    try:
        return await get_published_biomodel_keys_controller()
    except HTTPException as e:
        raise e


@router.get("/publications/listing", response_model=List[dict])
async def get_publications_listing_endpoint():
    """
    Endpoint backing the "VCell Published Models" page: every publication with
    the biomodels it references and those models' owners.
    """
    try:
        return await get_publications_listing_controller()
    except HTTPException as e:
        raise e


@router.get("/publications", response_model=List[dict])
async def get_publications():
    """
    Endpoint to retrieve publications from the VCell API.
    """
    try:
        return await get_publications_controller()
    except HTTPException as e:
        raise e
