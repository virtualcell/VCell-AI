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
        mock = httpx.MockTransport(recording)
        transport = kwargs.get("transport")
        if hasattr(transport, "_inner"):
            transport._inner = mock  # keep vcell_http's Retry-After layer in the path
        else:
            kwargs["transport"] = mock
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


# --- The linked-account check is cached (each uncached check of an unlinked login costs VCell anonymous budget) ---


@pytest.fixture(autouse=True)
def _empty_link_cache():
    svc._vcell_link_cache.clear()
    yield
    svc._vcell_link_cache.clear()


def _users_me(linked):
    return lambda r: httpx.Response(200, json={"linked": linked, "roles": []})


async def test_the_check_is_cached_per_token(monkeypatch):
    seen = _mock_client(monkeypatch, _users_me(False))
    assert await svc._vcell_auth_headers("tok") == {}
    assert await svc._vcell_auth_headers("tok") == {}
    assert len(seen) == 1
    # control: a different token is checked on its own
    assert await svc._vcell_auth_headers("other") == {}
    assert len(seen) == 2


async def test_the_cache_expires(monkeypatch):
    seen = _mock_client(monkeypatch, _users_me(True))
    now = [1000.0]
    monkeypatch.setattr(svc.time, "monotonic", lambda: now[0])
    await svc._vcell_auth_headers("tok")
    now[0] += svc.VCELL_LINK_CACHE_TTL_SECONDS - 1
    await svc._vcell_auth_headers("tok")
    assert len(seen) == 1
    now[0] += 2
    await svc._vcell_auth_headers("tok")
    assert len(seen) == 2


async def test_a_failed_check_is_not_cached(monkeypatch):
    status = [503]
    seen = _mock_client(
        monkeypatch,
        lambda r: httpx.Response(status[0], json={"linked": True, "roles": []}),
    )
    assert await svc._vcell_auth_headers("tok") == {}
    status[0] = 200
    assert await svc._vcell_auth_headers("tok") == {"Authorization": "Bearer tok"}
    assert len(seen) == 2


async def test_the_cache_holds_no_raw_token_and_is_bounded(monkeypatch):
    _mock_client(monkeypatch, _users_me(False))
    monkeypatch.setattr(svc, "VCELL_LINK_CACHE_MAX_ENTRIES", 3)
    for i in range(5):
        await svc._vcell_auth_headers(f"secret-{i}")
    assert len(svc._vcell_link_cache) == 3
    assert not any("secret" in k for k in svc._vcell_link_cache)


# --- A linked login's token reaches every VCell read, not only search and diagram ---


def _linked_vcell(expected_path_suffix, body):
    def handler(request):
        if request.url.path == "/api/v2/users/me":
            return httpx.Response(200, json={"linked": True, "roles": []})
        assert request.url.path.endswith(expected_path_suffix), request.url.path
        assert request.headers.get("Authorization") == "Bearer tok"
        return body(request)

    return handler


@pytest.fixture
def _no_dns(monkeypatch):
    async def ok():
        return True

    monkeypatch.setattr(svc, "check_vcell_connectivity", ok)


async def test_vcml_sends_the_token(monkeypatch, _no_dns):
    _mock_client(monkeypatch, _linked_vcell("/biomodel.vcml", lambda r: httpx.Response(200, text="<vcml/>")))
    assert await svc.get_vcml_file("1", auth0_token="tok") == "<vcml/>"


async def test_bngl_sends_the_token(monkeypatch, _no_dns):
    _mock_client(monkeypatch, _linked_vcell("/biomodel.bngl", lambda r: httpx.Response(404)))
    assert await svc.get_bngl_file("1", auth0_token="tok") == ""


async def test_sbml_sends_the_token(monkeypatch):
    _mock_client(monkeypatch, _linked_vcell("/biomodel.sbml", lambda r: httpx.Response(200, text="<sbml/>")))
    assert await svc.get_sbml_file("1", auth0_token="tok") == "<sbml/>"


async def test_simulation_details_send_the_token(monkeypatch):
    _mock_client(monkeypatch, _linked_vcell("/simulation/2", lambda r: httpx.Response(200, json={"key": "2"})))
    params = svc.SimulationRequestParams(bmId="1", simId="2")
    assert await svc.fetch_simulation_details(params, auth0_token="tok") == {"key": "2"}


async def test_applications_files_send_the_token(monkeypatch):
    _mock_client(
        monkeypatch,
        _linked_vcell("/api/v0/biomodel", lambda r: httpx.Response(200, json=[{"bmKey": "1", "applications": [{"name": "a b"}]}])),
    )
    result = await svc.fetch_biomodel_applications_files("1", auth0_token="tok")
    assert result["total_applications"] == 1


async def test_a_vcml_read_without_a_login_sends_no_token(monkeypatch, _no_dns):
    # control for the tests above: anonymous reads stay anonymous, and make no users/me call
    def handler(request):
        assert request.url.path != "/api/v2/users/me"
        assert "Authorization" not in request.headers
        return httpx.Response(200, text="<vcml/>")

    _mock_client(monkeypatch, handler)
    assert await svc.get_vcml_file("1") == "<vcml/>"


# --- Downloads go through vcell-ai (the frontend no longer links to VCell) ---


async def test_a_download_sends_the_token_appname_and_client_header(monkeypatch):
    def handler(request):
        if request.url.path == "/api/v2/users/me":
            return httpx.Response(200, json={"linked": True, "roles": []})
        assert request.url.path == "/api/v0/biomodel/1/biomodel.sbml"
        assert request.url.params["appname"] == "App 1"
        assert request.headers["Authorization"] == "Bearer tok"
        assert request.headers["VCell-Client"] == "vcell-ai"
        return httpx.Response(200, content=b"<sbml/>")

    _mock_client(monkeypatch, handler)
    content, media_type = await svc.download_biomodel_file("1", "sbml", "App 1", "tok")
    assert content == b"<sbml/>" and media_type == "application/xml"


async def test_a_vcml_download_ignores_appname(monkeypatch):
    def handler(request):
        assert request.url.path == "/api/v0/biomodel/1/biomodel.vcml"
        assert "appname" not in request.url.params
        return httpx.Response(200, content=b"<vcml/>")

    _mock_client(monkeypatch, handler)
    assert (await svc.download_biomodel_file("1", "vcml", "App 1"))[0] == b"<vcml/>"


async def test_an_unknown_download_format_is_refused(monkeypatch):
    seen = _mock_client(monkeypatch, lambda r: httpx.Response(200))
    with pytest.raises(ValueError):
        await svc.download_biomodel_file("1", "omex")
    assert seen == []


async def test_applications_files_point_at_vcell_ai_not_vcell(monkeypatch):
    _mock_client(monkeypatch, lambda r: httpx.Response(200, json=[{"bmKey": "1", "applications": [{"name": "a b"}]}]))
    app = (await svc.fetch_biomodel_applications_files("1"))["applications"][0]
    assert app["sbml_url"] == "/biomodel/1/download/sbml?appname=a%20b"
    assert app["bngl_url"] == "/biomodel/1/download/bngl?appname=a%20b"


def test_every_vcell_address_derives_from_the_setting():
    import app.services.publications_service as pubs
    import app.services.vcell_identity_service as ident

    base = svc.settings.VCELL_BASE_URL.rstrip("/")
    assert svc.VCELL_API_BASE_URL == f"{base}/api/v0"
    assert svc.VCELL_API_V2_BASE_URL == f"{base}/api/v2"
    assert pubs.VCELL_API_V1_BASE_URL == ident.VCELL_API_V1_BASE_URL == f"{base}/api/v1"
    assert svc.VCELL_HOSTNAME in base
