"""vcell_http: how vcell-ai identifies itself to VCell and honours VCell's 429/503 Retry-After. Offline."""
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import app.services.vcell_http as vh
import app.services.vcelldb_service as svc

pytestmark = pytest.mark.asyncio


def _client(responses, waits, rand=lambda: 0.5):
    """A vcell_client over a scripted transport; records requests and sleeps instead of sleeping."""
    seen = []
    script = list(responses)

    def handler(request):
        seen.append(request)
        return script.pop(0) if len(script) > 1 else script[0]

    async def fake_sleep(seconds):
        waits.append(seconds)

    client = vh.vcell_client(transport=httpx.MockTransport(handler))
    client._transport._sleep = fake_sleep
    client._transport._rand = rand
    return client, seen


def _r(status, retry_after=None):
    headers = {} if retry_after is None else {"Retry-After": str(retry_after)}
    return httpx.Response(status, headers=headers, json={"type": "too-many-requests"} if status == 429 else None)


# --- identification ---


async def test_every_request_identifies_vcell_ai():
    waits = []
    client, seen = _client([_r(200)], waits)
    async with client:
        await client.get("https://vcell.example/api/v0/biomodel", headers={"Authorization": "Bearer t"})
    h = seen[0].headers
    assert h["VCell-Client"] == "vcell-ai"
    assert h["VCell-Client-Version"] == vh.VCELL_CLIENT_VERSION
    assert h["User-Agent"] == f"vcell-ai/{vh.VCELL_CLIENT_VERSION}"
    assert h["Authorization"] == "Bearer t"  # per-request headers are kept


# --- 429 ---


async def test_a_429_is_retried_once_after_its_retry_after():
    waits = []
    client, seen = _client([_r(429, 2), _r(200)], waits)
    async with client:
        response = await client.get("https://vcell.example/x")
    assert response.status_code == 200
    assert len(seen) == 2
    assert waits == [2.0]  # rand 0.5 = no jitter


async def test_a_second_429_is_not_retried():
    waits = []
    client, seen = _client([_r(429, 1)], waits)
    async with client:
        response = await client.get("https://vcell.example/x")
    assert response.status_code == 429
    assert len(seen) == 2
    assert len(waits) == 1


async def test_a_429_with_a_long_retry_after_is_not_retried():
    waits = []
    client, seen = _client([_r(429, 30)], waits)
    async with client:
        response = await client.get("https://vcell.example/x")
    assert response.status_code == 429
    assert len(seen) == 1 and waits == []


async def test_a_429_without_retry_after_is_not_retried():
    waits = []
    client, seen = _client([_r(429)], waits)
    async with client:
        assert (await client.get("https://vcell.example/x")).status_code == 429
    assert len(seen) == 1 and waits == []


async def test_an_http_date_retry_after_is_read():
    when = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=5), usegmt=True)
    response = httpx.Response(429, headers={"Retry-After": when})
    assert 3.0 <= vh.retry_after_seconds(response) <= 5.0


# --- 503 ---


async def test_a_503_with_retry_after_gets_three_attempts_in_all():
    waits = []
    client, seen = _client([_r(503, 2)], waits)
    async with client:
        response = await client.get("https://vcell.example/x")
    assert response.status_code == 503
    assert len(seen) == 3
    assert waits == [2.0, 2.0]


async def test_a_503_that_clears_is_served():
    waits = []
    client, seen = _client([_r(503, 5), _r(200)], waits)
    async with client:
        assert (await client.get("https://vcell.example/x")).status_code == 200
    assert len(seen) == 2


async def test_a_503_without_retry_after_is_not_retried():
    waits = []
    client, seen = _client([_r(503)], waits)
    async with client:
        assert (await client.get("https://vcell.example/x")).status_code == 503
    assert len(seen) == 1 and waits == []


async def test_waits_stop_at_20_seconds_in_all():
    waits = []
    # 10 s each with +20 % jitter (rand 1.0) = 12 s: the second wait would pass 20 s
    client, seen = _client([_r(503, 10)], waits, rand=lambda: 1.0)
    async with client:
        assert (await client.get("https://vcell.example/x")).status_code == 503
    assert waits == [12.0]
    assert len(seen) == 2


async def test_jitter_stays_within_20_percent():
    waits = []
    client, _ = _client([_r(429, 5), _r(200)], waits, rand=lambda: 0.0)
    async with client:
        await client.get("https://vcell.example/x")
    assert waits == [4.0]


# --- what is never retried ---


async def test_a_post_is_never_replayed():
    waits = []
    client, seen = _client([_r(429, 1)], waits)
    async with client:
        assert (await client.post("https://vcell.example/x", json={})).status_code == 429
    assert len(seen) == 1 and waits == []


async def test_other_errors_pass_straight_through():
    waits = []
    client, seen = _client([_r(500, 1)], waits)
    async with client:
        assert (await client.get("https://vcell.example/x")).status_code == 500
    assert len(seen) == 1 and waits == []


# --- the VCML loop no longer repeats refusals and client errors ---


@pytest.fixture
def _vcml_server(monkeypatch):
    async def ok():
        return True

    async def no_sleep(_):
        return None

    monkeypatch.setattr(svc, "check_vcell_connectivity", ok)
    monkeypatch.setattr(svc.asyncio, "sleep", no_sleep)
    seen = []
    real = httpx.AsyncClient
    state = {}

    def factory(*args, **kwargs):
        transport = kwargs["transport"]
        transport._inner = httpx.MockTransport(lambda r: (seen.append(r), state["response"])[1])
        transport._sleep = no_sleep
        return real(*args, **kwargs)

    monkeypatch.setattr(vh.httpx, "AsyncClient", factory)
    return seen, state


async def test_the_vcml_loop_does_not_repeat_a_429(_vcml_server):
    seen, state = _vcml_server
    state["response"] = _r(429, 1)
    with pytest.raises(httpx.HTTPStatusError):
        await svc.get_vcml_file("1")
    assert len(seen) == 2  # the transport's one retry, and nothing from the loop


async def test_the_vcml_loop_does_not_repeat_a_404(_vcml_server):
    seen, state = _vcml_server
    state["response"] = _r(404)
    with pytest.raises(httpx.HTTPStatusError):
        await svc.get_vcml_file("1")
    assert len(seen) == 1


async def test_the_vcml_loop_still_retries_a_server_fault(_vcml_server):
    # control: a plain 500 is still worth the loop's retries
    seen, state = _vcml_server
    state["response"] = _r(500)
    with pytest.raises(httpx.HTTPStatusError):
        await svc.get_vcml_file("1", max_retries=3)
    assert len(seen) == 4
