"""The download route's HTTP contract: attachment name, media type, and VCell's errors passed on. Offline."""
import httpx
import pytest
from fastapi import HTTPException

import app.controllers.vcelldb_controller as ctl

pytestmark = pytest.mark.asyncio


async def test_the_file_comes_back_as_a_named_attachment(monkeypatch):
    async def fake(bm, fmt, app, tok):
        return b"model", "text/plain"

    monkeypatch.setattr(ctl, "download_biomodel_file", fake)
    response = await ctl.download_biomodel_file_controller("123", "bngl", 'App "1"/x', None)
    assert response.body == b"model"
    assert response.media_type == "text/plain"
    assert response.headers["Content-Disposition"] == 'attachment; filename="123_App_1_x.bngl"'


@pytest.mark.parametrize("status,retry_after", [(404, None), (429, "3"), (503, "5")])
async def test_vcell_errors_are_passed_on(monkeypatch, status, retry_after):
    headers = {"Retry-After": retry_after} if retry_after else {}

    async def fake(*args):
        request = httpx.Request("GET", "https://vcell.example/x")
        raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(status, headers=headers, request=request))

    monkeypatch.setattr(ctl, "download_biomodel_file", fake)
    with pytest.raises(HTTPException) as caught:
        await ctl.download_biomodel_file_controller("1", "vcml", None, None)
    assert caught.value.status_code == status
    if retry_after:
        assert caught.value.headers["Retry-After"] == retry_after


@pytest.mark.parametrize(
    "token,appname,expected",
    [
        (None, None, "Biomodel 7 was not found, or it is private. Sign in to download your own private models."),
        ("tok", "NFSim", "Biomodel 7 (application 'NFSim') was not found, or you don't have access to it."),
    ],
)
async def test_a_404_says_not_found_or_private(monkeypatch, token, appname, expected):
    async def fake(*args):
        request = httpx.Request("GET", "https://vcell.example/x")
        raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(404, request=request))

    monkeypatch.setattr(ctl, "download_biomodel_file", fake)
    with pytest.raises(HTTPException) as caught:
        await ctl.download_biomodel_file_controller("7", "bngl", appname, token)
    assert caught.value.status_code == 404
    assert caught.value.detail.startswith(expected)
    assert "(404)" not in caught.value.detail
