"""How vcell-ai authenticates to VCell: the caller's Auth0 token, sent only for a login linked to a VCell account
(GET /api/v2/users/me); no legacy v0 token. Offline: httpx is given a mock transport."""
import httpx
import pytest

import app.services.vcelldb_service as svc

pytestmark = pytest.mark.asyncio


def _mock_client(monkeypatch, handler):
    seen = []

    def recording(request):
        seen.append(request)
        return handler(request)

    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(recording)
        return real(*args, **kwargs)

    monkeypatch.setattr(svc.httpx, "AsyncClient", factory)
    return seen


async def test_a_linked_login_sends_its_auth0_token(monkeypatch):
    seen = _mock_client(monkeypatch, lambda r: httpx.Response(200, json={"linked": True, "userId": "alice", "roles": []}))
    assert await svc._vcell_auth_headers("tok") == {"Authorization": "Bearer tok"}
    assert [str(r.url) for r in seen] == [f"{svc.VCELL_API_V2_BASE_URL}/users/me"]
    assert seen[0].headers["Authorization"] == "Bearer tok"


async def test_an_unlinked_login_reads_public_data_only(monkeypatch):
    _mock_client(monkeypatch, lambda r: httpx.Response(200, json={"linked": False, "roles": []}))
    assert await svc._vcell_auth_headers("tok") == {}


async def test_a_failed_check_reads_public_data_only(monkeypatch):
    _mock_client(monkeypatch, lambda r: httpx.Response(503))
    assert await svc._vcell_auth_headers("tok") == {}


async def test_no_login_makes_no_check(monkeypatch):
    seen = _mock_client(monkeypatch, lambda r: httpx.Response(500))
    assert await svc._vcell_auth_headers(None) == {}
    assert seen == []


async def test_biomodel_search_sends_the_token_to_v0_and_no_legacy_exchange(monkeypatch):
    def handler(request):
        if request.url.path == "/api/v2/users/me":
            return httpx.Response(200, json={"linked": True, "roles": []})
        assert request.url.path == "/api/v0/biomodel"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(200, json=[{"bmKey": "1", "name": "m", "groupUsers": ["a", "a"]}])

    seen = _mock_client(monkeypatch, handler)
    result = await svc.fetch_biomodels(svc.BiomodelRequestParams(bmName="m"), auth0_token="tok")
    assert result["includes_private"] is True
    assert result["data"][0]["groupUsers"] == ["a"]
    assert not any("bearerToken" in str(r.url) for r in seen)
