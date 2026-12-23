from app.core.logger import get_logger
import httpx
import asyncio
import html
import re
import time
import hashlib
from app.services.vcell_http import vcell_client
from app.schemas.vcelldb_schema import BiomodelRequestParams, SimulationRequestParams
from urllib.parse import urlencode, quote, urlparse
from app.core.config import settings
from langfuse import observe
from typing import List, Optional

# Every VCell address derives from one setting, VCELL_BASE_URL (app/core/config.py).
VCELL_BASE_URL = settings.VCELL_BASE_URL.rstrip("/")
VCELL_API_BASE_URL = f"{VCELL_BASE_URL}/api/v0"
VCELL_API_V1_BASE_URL = f"{VCELL_BASE_URL}/api/v1"
VCELL_API_V2_BASE_URL = f"{VCELL_BASE_URL}/api/v2"
VCELL_HOSTNAME = urlparse(VCELL_BASE_URL).hostname

logger = get_logger("vcelldb_service")


def sanitize_vcml_content(vcml_content: str) -> str:
    """
    Sanitizes VCML content by removing only ImageData tags and their content.
    
    Args:
        vcml_content (str): Raw VCML content as string.
        
    Returns:
        str: Sanitized VCML content with ImageData tags removed.
    """
    # Remove only ImageData tags and their content using regex
    # This pattern matches <ImageData ...> ... </ImageData> including nested content
    # The pattern handles multiline content and preserves the rest of the XML structure
    sanitized_content = re.sub(
        r'<ImageData[^>]*>.*?</ImageData>',
        '',
        vcml_content,
        flags=re.DOTALL | re.MULTILINE
    )
    
    # Clean up any extra whitespace that might be left after removing ImageData
    sanitized_content = re.sub(r'\n\s*\n', '\n', sanitized_content)
    
    logger.info("VCML content sanitized: ImageData tags removed")
    return sanitized_content


async def check_vcell_connectivity() -> bool:
    """
    Check if the VCell API is reachable by attempting to resolve the hostname.

    Returns:
        bool: True if the API is reachable, False otherwise.
    """
    try:
        import socket

        hostname = VCELL_HOSTNAME
        logger.info(f"Checking connectivity to {hostname}")

        # Try to resolve the hostname
        ip_address = socket.gethostbyname(hostname)
        logger.info(f"Successfully resolved {hostname} to {ip_address}")
        return True
    except socket.gaierror as e:
        logger.error(f"DNS resolution failed for {hostname}: {e}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error checking connectivity: {e}")
        return False



# VCell treats a login with no linked account as anonymous, so each uncached
# check of an unlinked login spends a token of vcell-ai's shared anonymous rate
# limit. Answers are kept for 60 s, the same lifetime VCell's own limiter uses
# for this lookup. Keyed by a hash of the token, so no token is held in memory
# longer than the request that sent it. Failed checks are not cached.
VCELL_LINK_CACHE_TTL_SECONDS = 60.0
VCELL_LINK_CACHE_MAX_ENTRIES = 1024
_vcell_link_cache: dict[str, tuple[float, bool]] = {}


def _link_cache_key(auth0_token: str) -> str:
    return hashlib.sha256(auth0_token.encode("utf-8")).hexdigest()


def _cached_link(key: str) -> Optional[bool]:
    entry = _vcell_link_cache.get(key)
    if entry is None:
        return None
    expires_at, linked = entry
    if time.monotonic() >= expires_at:
        _vcell_link_cache.pop(key, None)
        return None
    return linked


def _cache_link(key: str, linked: bool) -> None:
    now = time.monotonic()
    if len(_vcell_link_cache) >= VCELL_LINK_CACHE_MAX_ENTRIES:
        for stale in [k for k, (exp, _) in _vcell_link_cache.items() if exp <= now]:
            del _vcell_link_cache[stale]
        while len(_vcell_link_cache) >= VCELL_LINK_CACHE_MAX_ENTRIES:
            # dicts keep insertion order: drop the oldest entry
            del _vcell_link_cache[next(iter(_vcell_link_cache))]
    _vcell_link_cache[key] = (now + VCELL_LINK_CACHE_TTL_SECONDS, linked)


@observe(name="VCELL_ACCOUNT_LINKED")
async def is_vcell_account_linked(auth0_token: str) -> bool:
    """
    Whether this Auth0 login is linked to a VCell account (GET /api/v2/users/me).

    VCell's API accepts the caller's Auth0 access token directly; it no longer
    issues or accepts a separate legacy v0 token. A login that is not linked to a
    VCell account reads public data only, so the token is sent only for a linked
    login, and the results include private and shared biomodels only then.

    Answers are cached for 60 s per token (see VCELL_LINK_CACHE_TTL_SECONDS).

    Any failure counts as "not linked", so that an outage of this auxiliary call
    can't take down biomodel search: the main query keeps its own
    raise_for_status, so a genuine problem on the data path still surfaces.

    Args:
        auth0_token (str): Verified Auth0 access token.

    Returns:
        bool: True when VCell reports the login linked to an account.
    """
    cache_key = _link_cache_key(auth0_token)
    cached = _cached_link(cache_key)
    if cached is not None:
        return cached

    url = f"{VCELL_API_V2_BASE_URL}/users/me"
    try:
        async with vcell_client() as client:
            response = await client.get(
                url, headers={"Authorization": f"Bearer {auth0_token}"}
            )
            response.raise_for_status()
            linked = bool(response.json().get("linked"))
    except httpx.HTTPStatusError as e:
        logger.warning(
            f"Could not check the VCell account (HTTP {e.response.status_code}); "
            "querying public data only"
        )
        return False
    except (httpx.RequestError, ValueError) as e:
        logger.warning(
            f"Could not check the VCell account ({e}); querying public data only"
        )
        return False

    _cache_link(cache_key, linked)
    if not linked:
        logger.info("No VCell account linked to this login; querying public data only")
    return linked


async def _vcell_auth_headers(auth0_token: Optional[str]) -> dict:
    """The Authorization header for a linked login's Auth0 token, else none (public data only)."""
    if auth0_token and await is_vcell_account_linked(auth0_token):
        return {"Authorization": f"Bearer {auth0_token}"}
    return {}


def _unescape_html(value):
    """
    Undo the HTML escaping in all texts of a VCell API response.

    The API returns annotations like "cloned from &apos;Tutorial_FRAP&apos;",
    which would be shown exactly like that.

    Args:
        value: A parsed JSON value.

    Returns:
        The same value, with e.g. an apostrophe instead of "&apos;".
    """
    if isinstance(value, str):
        return html.unescape(value)
    if isinstance(value, list):
        return [_unescape_html(item) for item in value]
    if isinstance(value, dict):
        return {key: _unescape_html(item) for key, item in value.items()}
    return value


@observe(name="FETCH_BIOMODELS")
async def fetch_biomodels(
    params: BiomodelRequestParams, auth0_token: Optional[str] = None
) -> dict:
    """
    Fetch a list of biomodels from the VCell API based on filtering and sorting parameters.

    Args:
        params (BiomodelRequestParams): Request parameters for filtering biomodels.
        auth0_token (Optional[str]): Verified Auth0 access token for the
            logged-in user, if any. When the login is linked to a VCell account,
            it is sent to VCell so the results include the user's private
            and shared biomodels in addition to public ones. When omitted,
            only public biomodels are returned.

    Returns:
        dict: A dictionary containing a list of biomodels with metadata.
    """
    # Transform None to "" (optional, only if needed for empty fields)
    params_dict = {k: (v if v is not None else "") for k, v in params.dict().items()}

    logger.info(f"Fetching biomodels with parameters: {params_dict}")

    # Construct the query string using urlencoded parameters (params_dict)
    query_string = urlencode(params_dict)

    # Construct the full URL
    url = f"{VCELL_API_BASE_URL}/biomodel?{query_string}"

    # Log the URL being queried
    logger.info(f"Querying URL: {url}")

    # Only send the token for a linked login. A logged-in user who
    # hasn't linked a VCell account falls through to an anonymous request and
    # still gets the public catalogue.
    headers = await _vcell_auth_headers(auth0_token)
    includes_private = bool(headers)

    # Perform the API request
    async with vcell_client() as client:
        response = await client.get(url, headers=headers)
        response.raise_for_status()
        raw_data = response.json()

    # Extract biomodels list (assuming API returns a list directly)
    biomodels = raw_data if isinstance(raw_data, list) else raw_data.get("data", [])
    biomodels = _unescape_html(biomodels)

    # The legacy VCell API has a bug where, for a model shared with several
    # people, groupUsers repeats the caller's own name once per share instead
    # of listing the actual users it's shared with. Dedupe here so at least
    # we don't surface the repeated names to the frontend.
    for model in biomodels:
        group_users = model.get("groupUsers")
        if group_users:
            model["groupUsers"] = list(dict.fromkeys(group_users))

    # Build response with metadata
    return {
        "search_params": params_dict,
        # False means these are public results only — either the caller is
        # anonymous, or they're logged in without a linked VCell account. Lets the
        # UI distinguish "you have no private models" from "we couldn't check".
        "includes_private": includes_private,
        "models_count": len(biomodels),
        "unique_model_keys (bmkey)": [
            model.get("bmKey") for model in biomodels if model.get("bmKey")
        ],
        "data": biomodels,
    }


@observe(name="FETCH_SIMULATION_DETAILS")
async def fetch_simulation_details(
    params: SimulationRequestParams, auth0_token: Optional[str] = None
) -> dict:
    """
    Fetch detailed information about a specific simulation for a given biomodel.

    Args:
        params (SimulationRequestParams): Contains both biomodel ID and simulation ID.
        auth0_token (Optional[str]): Verified Auth0 access token, if any; sent
            to VCell for a linked login (see _vcell_auth_headers).

    Returns:
        Simulation: A Simulation object containing simulation details.
    """
    headers = await _vcell_auth_headers(auth0_token)
    async with vcell_client() as client:
        response = await client.get(
            f"{VCELL_API_BASE_URL}/biomodel/{params.bmId}/simulation/{params.simId}",
            headers=headers,
        )
        response.raise_for_status()
        return response.json()


@observe(name="GET_VCML_FILE")
async def get_vcml_file(
    biomodel_id: str,
    truncate: bool = False,
    max_retries: int = 3,
    auth0_token: Optional[str] = None,
) -> str:
    """
    Fetches the VCML file content for a given biomodel with retry logic.

    Args:
        biomodel_id (str): ID of the biomodel.
        truncate (bool): Whether to truncate the VCML file.
        max_retries (int): Maximum number of retry attempts.
        auth0_token (Optional[str]): Verified Auth0 access token, if any; sent
            to VCell for a linked login (see _vcell_auth_headers).
    Returns:
        str: VCML content of the biomodel.
    """
    logger.info(f"Fetching VCML file for biomodel: {biomodel_id}")

    # Check connectivity first
    if not await check_vcell_connectivity():
        logger.error(
            "VCell API is not reachable. Please check your network connection and DNS settings."
        )
        raise Exception(
            "VCell API is not reachable. Please check your network connection and DNS settings."
        )

    headers = await _vcell_auth_headers(auth0_token)
    for attempt in range(max_retries + 1):
        try:
            url = f"{VCELL_API_BASE_URL}/biomodel/{biomodel_id}/biomodel.vcml"
            logger.info(
                f"Requesting URL: {url} (attempt {attempt + 1}/{max_retries + 1})"
            )

            async with vcell_client(timeout=30.0) as client:
                response = await client.get(url, headers=headers)
                logger.info(f"Response status: {response.status_code}")
                logger.info(f"Response headers: {dict(response.headers)}")
                response.raise_for_status()

                if truncate:
                    return sanitize_vcml_content(response.text[:500])
                else:
                    return sanitize_vcml_content(response.text)

        except httpx.HTTPStatusError as e:
            logger.error(
                f"HTTP error fetching VCML file for biomodel {biomodel_id}: {e.response.status_code} - {e.response.text}"
            )
            # A 4xx won't change on a retry, and VCell's 429 and 503 refusals
            # (the ones carrying Retry-After) were already retried by it in
            # vcell_http; each repeat of this route costs 10 tokens of the
            # shared anonymous budget.
            if attempt == max_retries or not _worth_retrying(e.response):
                raise e
            logger.warning(f"Retrying in {2 ** attempt} seconds...")
            await asyncio.sleep(2**attempt)

        except httpx.RequestError as e:
            logger.error(
                f"Request error fetching VCML file for biomodel {biomodel_id}: {str(e)}"
            )
            if attempt == max_retries:
                raise e
            logger.warning(f"Retrying in {2 ** attempt} seconds...")
            await asyncio.sleep(2**attempt)

        except Exception as e:
            logger.error(
                f"Unexpected error fetching VCML file for biomodel {biomodel_id}: {str(e)}"
            )
            if attempt == max_retries:
                raise e
            logger.warning(f"Retrying in {2 ** attempt} seconds...")
            await asyncio.sleep(2**attempt)

    # This should never be reached, but just in case
    raise Exception(
        f"Failed to fetch VCML file for biomodel {biomodel_id} after {max_retries + 1} attempts"
    )


def _worth_retrying(response: httpx.Response) -> bool:
    """A server fault worth another try: a 5xx that isn't one of VCell's Retry-After refusals."""
    return response.status_code >= 500 and "Retry-After" not in response.headers


def _has_defined_molecules(bngl_content: str) -> bool:
    """
    Checks whether the "molecule types" block in BNGL content defines any
    molecules. VCell's BNGL export always names this block
    "begin molecule types" / "end molecule types" (confirmed against several
    real exported models).

    Args:
        bngl_content (str): Raw BNGL content.
    Returns:
        bool: True if the block exists and lists at least one molecule;
        False if the block is missing or empty.
    """
    match = re.search(
        r"begin\s+molecule types\s*\n(.*?)\n\s*end\s+molecule types",
        bngl_content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return False

    lines = [
        line for line in match.group(1).splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    return bool(lines)


@observe(name="GET_BNGL_FILE")
async def get_bngl_file(
    biomodel_id: str, max_retries: int = 3, auth0_token: Optional[str] = None
) -> str:
    """
    Fetches the BNGL file content for a given biomodel with retry logic.

    Args:
        biomodel_id (str): ID of the biomodel.
        max_retries (int): Maximum number of retry attempts.
        auth0_token (Optional[str]): Verified Auth0 access token, if any; sent
            to VCell for a linked login (see _vcell_auth_headers).
    Returns:
        str: BNGL content of the biomodel, or empty string if not rule-based.
    """
    logger.info(f"Fetching BNGL file for biomodel: {biomodel_id}")

    # Check connectivity first
    if not await check_vcell_connectivity():
        logger.error(
            "VCell API is not reachable. Please check your network connection and DNS settings."
        )
        raise Exception(
            "VCell API is not reachable. Please check your network connection and DNS settings."
        )

    headers = await _vcell_auth_headers(auth0_token)
    for attempt in range(max_retries + 1):
        try:
            url = f"{VCELL_API_BASE_URL}/biomodel/{biomodel_id}/biomodel.bngl"
            logger.info(
                f"Requesting URL: {url} (attempt {attempt + 1}/{max_retries + 1})"
            )

            async with vcell_client(timeout=30.0) as client:
                response = await client.get(url, headers=headers)
                logger.info(f"Response status: {response.status_code}")
                logger.info(f"Response headers: {dict(response.headers)}")

                if response.status_code == 404:
                    logger.info(f"BNGL not available for biomodel {biomodel_id}")
                    return ""

                response.raise_for_status()
                bngl_content = response.text.strip()

                # Check if content is empty or minimal (some models might return empty BNGL)
                if not bngl_content or len(bngl_content) < 50:
                    logger.info(f"Empty or minimal BNGL content for biomodel {biomodel_id}")
                    return ""

                # Skip visualization if the molecule-definitions block is missing or empty
                if not _has_defined_molecules(bngl_content):
                    logger.info(
                        f"No molecule definitions found for biomodel {biomodel_id}, skipping visualization"
                    )
                    return ""

                return bngl_content

        except httpx.HTTPStatusError as e:
            # Note: a 404 is already handled above via the manual status
            # check before raise_for_status(), so it can't land here.
            logger.error(
                f"HTTP error fetching BNGL file for biomodel {biomodel_id}: {e.response.status_code} - {e.response.text}"
            )
            # A 4xx won't change on a retry, and VCell's 429 and 503 refusals
            # (the ones carrying Retry-After) were already retried by it in
            # vcell_http; each repeat of this route costs 10 tokens of the
            # shared anonymous budget.
            if attempt == max_retries or not _worth_retrying(e.response):
                raise e
            logger.warning(f"Retrying in {2 ** attempt} seconds...")
            await asyncio.sleep(2**attempt)

        except httpx.RequestError as e:
            logger.error(
                f"Request error fetching BNGL file for biomodel {biomodel_id}: {str(e)}"
            )
            if attempt == max_retries:
                raise e
            logger.warning(f"Retrying in {2 ** attempt} seconds...")
            await asyncio.sleep(2**attempt)

        except Exception as e:
            logger.error(
                f"Unexpected error fetching BNGL file for biomodel {biomodel_id}: {str(e)}"
            )
            if attempt == max_retries:
                raise e
            logger.warning(f"Retrying in {2 ** attempt} seconds...")
            await asyncio.sleep(2**attempt)

    # This should never be reached, but just in case
    raise Exception(
        f"Failed to fetch BNGL file for biomodel {biomodel_id} after {max_retries + 1} attempts"
    )


@observe(name="GET_SBML_FILE")
async def get_sbml_file(biomodel_id: str, auth0_token: Optional[str] = None) -> str:
    """
    Fetches the SBML file content for a given biomodel.

    Args:
        biomodel_id (str): ID of the biomodel.
        auth0_token (Optional[str]): Verified Auth0 access token, if any; sent
            to VCell for a linked login (see _vcell_auth_headers).

    Returns:
        str: SBML content of the biomodel.
    """
    headers = await _vcell_auth_headers(auth0_token)
    try:
        url = f"{VCELL_API_BASE_URL}/biomodel/{biomodel_id}/biomodel.sbml"
        logger.info(f"Requesting SBML file URL: {url}")

        async with vcell_client(timeout=180.0) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            return response.text
    except httpx.HTTPStatusError as e:
        logger.error(
            f"HTTP error fetching SBML file for biomodel {biomodel_id}: {e.response.status_code} - {e.response.text}"
        )
        raise e
    except httpx.RequestError as e:
        logger.error(
            f"Request error fetching SBML file for biomodel {biomodel_id}: {str(e)}"
        )
        raise e
    except Exception as e:
        logger.error(
            f"Unexpected error fetching SBML file for biomodel {biomodel_id}: {str(e)}"
        )
        raise e


@observe(name="GET_DIAGRAM_URL")
async def get_diagram_url(biomodel_id: str) -> str:
    """
    Gets diagram image URL for a given biomodel.

    Args:
        biomodel_id (str): ID of the biomodel.

    Returns:
        str: URL pointing to the biomodel's diagram image.
    """
    return f"{VCELL_API_BASE_URL}/biomodel/{biomodel_id}/diagram"


@observe(name="GET_DIAGRAM_IMAGE")
async def get_diagram_image(
    biomodel_id: str, auth0_token: Optional[str] = None
) -> bytes:
    """
    Fetches the diagram image for a given biomodel from the VCell API and returns the image bytes.

    Args:
        biomodel_id (str): ID of the biomodel.
        auth0_token (Optional[str]): Verified Auth0 access token for the
            logged-in user, if any. Required to fetch the diagram for a
            private or shared biomodel.

    Returns:
        bytes: The image content (PNG) of the biomodel diagram.
    """
    # As in fetch_biomodels: without a linked login we fall back to an anonymous
    # request, which still serves public diagrams. A private one will 403/404,
    # which is the correct answer for a caller who can't see it.
    headers = await _vcell_auth_headers(auth0_token)

    async with vcell_client() as client:
        response = await client.get(
            f"{VCELL_API_BASE_URL}/biomodel/{biomodel_id}/diagram", headers=headers
        )
        response.raise_for_status()
        return response.content


@observe(name="FETCH_BIOMODEL_APPLICATIONS_FILES")
async def fetch_biomodel_applications_files(
    biomodel_id: str, auth0_token: Optional[str] = None
) -> dict:
    """
    Fetch applications data along with SBML and BNGL file URLs for a given biomodel.

    Args:
        biomodel_id (str): ID of the biomodel.
        auth0_token (Optional[str]): Verified Auth0 access token, if any; lets
            a linked login list the applications of its private models.

    Returns:
        dict: A dictionary containing applications data and file URLs for each application.
    """
    params = BiomodelRequestParams(bmId=biomodel_id)
    logger.info(f"Fetching biomodel applications files for biomodel: {biomodel_id}")
    biomodel_data = await fetch_biomodels(params, auth0_token)
    logger.info(f"Biomodel data: {biomodel_data}")
    applications = []
    if biomodel_data.get("data") and len(biomodel_data["data"]) > 0:
        biomodel = biomodel_data["data"][0]
        applications = biomodel.get("applications", [])
    logger.info(f"Applications: {applications}")
    # Generate file URLs for each application
    applications_with_files = []
    for app in applications:
        app_name = app.get("name", "")
        # URL encode the app name for use in query parameters
        encoded_app_name = quote(app_name)

        # Paths on vcell-ai's own API (relative to its base URL), not VCell
        # addresses: the download goes through the backend, which sends a
        # linked login's token and identifies vcell-ai to VCell.
        bngl_url = f"/biomodel/{biomodel_id}/download/bngl?appname={encoded_app_name}"
        sbml_url = f"/biomodel/{biomodel_id}/download/sbml?appname={encoded_app_name}"

        # Add file URLs to the application data
        app_with_files = {**app, "bngl_url": bngl_url, "sbml_url": sbml_url}
        logger.info(f"Application with files: {app_with_files}")
        applications_with_files.append(app_with_files)
    logger.info(f"Applications with files: {applications_with_files}")
    return {
        "biomodel_id": biomodel_id,
        "applications": applications_with_files,
        "total_applications": len(applications_with_files),
    }


DOWNLOAD_FORMATS = {
    "vcml": ("biomodel.vcml", "application/xml"),
    "sbml": ("biomodel.sbml", "application/xml"),
    "bngl": ("biomodel.bngl", "text/plain"),
}


@observe(name="DOWNLOAD_BIOMODEL_FILE")
async def download_biomodel_file(
    biomodel_id: str,
    file_format: str,
    appname: Optional[str] = None,
    auth0_token: Optional[str] = None,
) -> tuple[bytes, str]:
    """
    Fetch a biomodel's VCML, or an application's SBML or BNGL, unaltered, for
    the user to download. The frontend no longer links to VCell directly, so
    the request carries a linked login's token and vcell-ai's VCell-Client
    header, and VCell's Retry-After is honoured.

    Args:
        biomodel_id (str): ID (bmKey) of the biomodel.
        file_format (str): "vcml", "sbml" or "bngl" (DOWNLOAD_FORMATS).
        appname (Optional[str]): Application name, for SBML and BNGL.
        auth0_token (Optional[str]): Verified Auth0 access token, if any.

    Returns:
        tuple[bytes, str]: The file's bytes and its media type.

    Raises:
        ValueError: For an unknown format.
        httpx.HTTPStatusError: VCell's own error, passed on.
    """
    if file_format not in DOWNLOAD_FORMATS:
        raise ValueError(f"Unknown format: {file_format}")
    file_name, media_type = DOWNLOAD_FORMATS[file_format]
    params = {"appname": appname} if appname and file_format != "vcml" else None

    headers = await _vcell_auth_headers(auth0_token)
    async with vcell_client(timeout=180.0) as client:
        response = await client.get(
            f"{VCELL_API_BASE_URL}/biomodel/{biomodel_id}/{file_name}",
            params=params,
            headers=headers,
        )
        response.raise_for_status()
        return response.content, media_type


@observe(name="FETCH_PUBLICATIONS")
async def fetch_publications() -> List[dict]:
    """
    Fetch a list of publications from the VCell API.

    Returns:
        List[dict]: A list of publication dictionaries with sanitized data.
    """
    url = f"{VCELL_API_BASE_URL}/publication?submitLow=&submitHigh=&startRow=1&maxRows=1000&hasData=all&waiting=on&queued=on&dispatched=on&running=on"
    
    logger.info(f"Fetching publications from URL: {url}")
    
    try:
        async with vcell_client() as client:
            response = await client.get(url)
            response.raise_for_status()
            publications = response.json()
            
            # Ensure we return a list of dictionaries
            if isinstance(publications, list):
                # Sanitize publications by removing unwanted fields
                sanitized_publications = []
                for pub in publications:
                    if isinstance(pub, dict):
                        # Create a copy and remove unwanted fields. pubKey, date
                        # and url are kept: the UI links to the publication by
                        # pubKey and shows the publication date, and endnoteid /
                        # wittid are internal bookkeeping ids (always 0 or -1).
                        sanitized_pub = pub.copy()
                        sanitized_pub.pop('wittid', None)
                        sanitized_pub.pop('endnoteid', None)

                        # Clean up author arrays - remove empty strings and combine
                        authors = pub.get('authors', [])
                        if authors:
                            # Remove empty strings and separators, combine into single string
                            clean_authors = [a.strip() for a in authors if a.strip() and a.strip() not in ['&', ',']]
                            sanitized_pub['authors'] = ', '.join(clean_authors)
                        
                        sanitized_publications.append(sanitized_pub)
                    else:
                        # If not a dict, keep as is but log warning
                        logger.warning(f"Publication is not a dictionary: {type(pub)}")
                        sanitized_publications.append(pub)
                
                logger.info(f"Successfully fetched and sanitized {len(sanitized_publications)} publications")
                return sanitized_publications
            else:
                logger.warning(f"Unexpected response format: {type(publications)}")
                return []
                
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error fetching publications: {e.response.status_code} - {e.response.text}")
        raise e
    except httpx.RequestError as e:
        logger.error(f"Request error fetching publications: {str(e)}")
        raise e
    except Exception as e:
        logger.error(f"Unexpected error fetching publications: {str(e)}")
        raise e


# The VCell API has no per-biomodel publication endpoint: the only link between
# a biomodel and a paper is each publication's `biomodelReferences` list, so
# finding a biomodel's publications means scanning the whole feed. That feed is
# small and slow-moving (~250 records, ~175 KB), so it is fetched once and kept
# in memory behind a TTL alongside a bmKey -> publications index.
PUBLICATIONS_CACHE_TTL_SECONDS = 6 * 60 * 60

_publications_cache: Optional[List[dict]] = None
_publications_by_bmkey: dict[str, List[dict]] = {}
_publications_cached_at: float = 0.0
_publications_lock = asyncio.Lock()


def _index_publications_by_bmkey(publications: List[dict]) -> dict[str, List[dict]]:
    """
    Build a bmKey -> publications lookup from the publication feed.

    A publication can reference several biomodels and a biomodel can appear in
    more than one publication, so this is a genuine many-to-many fan-out. The
    reference lists themselves are dropped from the indexed copy: on a biomodel
    page, the other models a paper happens to cite are noise.

    Args:
        publications (List[dict]): Publications as returned by fetch_publications.

    Returns:
        dict[str, List[dict]]: Publications keyed by referenced biomodel key.
    """
    index: dict[str, List[dict]] = {}

    for publication in publications:
        if not isinstance(publication, dict):
            continue

        entry = {
            key: value
            for key, value in publication.items()
            if key not in ("biomodelReferences", "mathmodelReferences")
        }

        for reference in publication.get("biomodelReferences") or []:
            bm_key = reference.get("bmKey")
            if bm_key:
                index.setdefault(str(bm_key), []).append(entry)

    return index


async def _get_publications_index() -> dict[str, List[dict]]:
    """
    Return the bmKey -> publications index, refreshing the cached feed if the
    TTL has expired.

    If the refresh fails but a previous index is still held, the stale index is
    served rather than failing the caller: publication metadata is supplementary
    and an outdated list beats an error on the biomodel page.

    Returns:
        dict[str, List[dict]]: Publications keyed by referenced biomodel key.
    """
    global _publications_cache, _publications_by_bmkey, _publications_cached_at

    # The lock is held across the fetch so a burst of concurrent callers on a
    # cold cache triggers one upstream request instead of one each.
    async with _publications_lock:
        is_fresh = (
            _publications_cache is not None
            and (time.monotonic() - _publications_cached_at)
            < PUBLICATIONS_CACHE_TTL_SECONDS
        )

        if not is_fresh:
            try:
                publications = await fetch_publications()
                _publications_cache = publications
                _publications_by_bmkey = _index_publications_by_bmkey(publications)
                _publications_cached_at = time.monotonic()
                logger.info(
                    f"Publications cache refreshed: {len(publications)} publications, "
                    f"{len(_publications_by_bmkey)} biomodels with publications"
                )
            except Exception as e:
                if _publications_cache is None:
                    raise e
                logger.warning(
                    f"Publications refresh failed, serving stale cache: {str(e)}"
                )

        return _publications_by_bmkey


@observe(name="FETCH_BIOMODEL_PUBLICATIONS")
async def fetch_biomodel_publications(biomodel_id: str) -> List[dict]:
    """
    Fetch the publications that reference a given biomodel.

    Matching is on the exact bmKey, which pins one specific saved version of a
    model, so other versions of a published model return nothing.

    Args:
        biomodel_id (str): ID (bmKey) of the biomodel.

    Returns:
        List[dict]: Publications referencing the biomodel; empty if none do.
    """
    index = await _get_publications_index()
    publications = index.get(str(biomodel_id), [])

    logger.info(
        f"Found {len(publications)} publication(s) for biomodel {biomodel_id}"
    )
    return publications


async def attach_publications_to_biomodels(biomodels: List[dict]) -> List[dict]:
    """
    Annotate biomodels in place with the publications that reference them.

    Used on the LLM tool path so answers cite real publication metadata instead
    of the free-text "model published as ..." prose in the `annot` field. Models
    with no publications are left untouched rather than carrying an empty list,
    to keep them out of the model's context.

    Args:
        biomodels (List[dict]): Biomodels as returned by fetch_biomodels.

    Returns:
        List[dict]: The same list, with a `publications` key where applicable.
    """
    try:
        index = await _get_publications_index()
    except Exception as e:
        # Publications are supplementary; never fail a biomodel lookup over them.
        logger.warning(f"Could not attach publications to biomodels: {str(e)}")
        return biomodels

    for model in biomodels:
        publications = index.get(str(model.get("bmKey")))
        if publications:
            model["publications"] = publications

    return biomodels

