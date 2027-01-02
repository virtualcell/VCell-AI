"""
A failed tool call must reach the model as an error, not as an empty result.

VCell and the services are replaced with fakes, so these run in CI without
network or credentials. Settings still have to construct at import time, hence
the placeholder env defaults below.
"""

import os

for _name, _value in {
    "FRONTEND_URL": "http://localhost:3000",
    "PROVIDER": "local",
    "AZURE_API_VERSION": "x",
    "AZURE_ENDPOINT": "http://azure.invalid",
    "AZURE_API_KEY": "x",
    "AZURE_DEPLOYMENT_NAME": "x",
    "AZURE_EMBEDDING_DEPLOYMENT_NAME": "x",
    "QDRANT_URL": "http://qdrant.invalid",
    "QDRANT_COLLECTION_NAME": "x",
    "LANGFUSE_SECRET_KEY": "x",
    "LANGFUSE_PUBLIC_KEY": "x",
    "LANGFUSE_HOST": "http://langfuse.invalid",
}.items():
    os.environ.setdefault(_name, _value)

import httpx
import pytest
from pydantic import BaseModel

from app.utils import tools_utils
from app.utils.tools_utils import execute_tool

pytestmark = pytest.mark.asyncio


def _raises(error):
    async def call(*args, **kwargs):
        raise error

    return call


def _http_error(status):
    request = httpx.Request("GET", "https://vcell.invalid/biomodel?owner=secret-owner")
    return httpx.HTTPStatusError(
        f"{status} for url {request.url}",
        request=request,
        response=httpx.Response(status, request=request),
    )


@pytest.mark.parametrize(
    "name, args",
    [
        ("fetch_biomodels", {"owner": "schaff"}),
        ("fetch_simulation_details", {"bmId": "1", "simId": "2"}),
        ("get_vcml_file", {"biomodel_id": "1"}),
        ("fetch_publications", {}),
    ],
)
async def test_vcell_failure_is_reported(monkeypatch, name, args):
    monkeypatch.setattr(tools_utils, name, _raises(_http_error(503)))

    result = await execute_tool(name, args)

    assert result["status"] == "error"
    assert "503" in result["message"]
    assert "secret-owner" not in result["message"]


async def test_connection_failure_is_reported(monkeypatch):
    monkeypatch.setattr(
        tools_utils, "fetch_biomodels", _raises(httpx.ConnectError("no route to 10.0.0.1"))
    )

    result = await execute_tool("fetch_biomodels", {"owner": "schaff"})

    assert "ConnectError" in result["message"]
    assert "10.0.0.1" not in result["message"]


async def test_invalid_arguments_name_the_field():
    result = await execute_tool("fetch_biomodels", {"category": "tutorials"})

    assert "category" in result["message"]
    assert "'tutorial'" in result["message"]


async def test_other_validation_errors_are_not_described(monkeypatch):
    class Reply(BaseModel):
        private_field: int

    async def bad_reply():
        return Reply(private_field="private value")

    monkeypatch.setattr(tools_utils, "fetch_publications", bad_reply)

    result = await execute_tool("fetch_publications", {})

    assert "ValidationError" in result["message"]
    assert "private" not in result["message"]


async def test_unknown_tool_is_reported():
    result = await execute_tool("delete_biomodel", {})

    assert "delete_biomodel" in result["message"]


async def test_a_search_with_no_matches_is_not_an_error(monkeypatch):
    async def no_matches(params, auth0_token=None):
        return {"models_count": 0, "unique_model_keys (bmkey)": [], "data": []}

    async def attach(biomodels):
        return None

    monkeypatch.setattr(tools_utils, "fetch_biomodels", no_matches)
    monkeypatch.setattr(tools_utils, "attach_publications_to_biomodels", attach)

    result = await execute_tool("fetch_biomodels", {"owner": "nobody"})

    assert result["models_count"] == 0
    assert "status" not in result
