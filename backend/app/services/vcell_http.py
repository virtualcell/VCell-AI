"""
The HTTP client for every call vcell-ai makes to VCell's API (v0, v1, v2).

Two things every such call needs, kept in one place:

1. **It identifies itself.** VCell's style guide asks every client to send
   `VCell-Client` and `VCell-Client-Version`; vcell-rest logs them as
   `user_agent.name` / `user_agent.version`, which is how VCell's operators tell
   vcell-ai's traffic from a crawler's. All of vcell-ai's anonymous traffic comes
   from one address, so that distinction matters.

2. **It honours `Retry-After`.** vcell-rest rate-limits anonymous callers per
   client address (design `docs/api-v2-anonymous-limits-design.md` in the vcell
   repo, D-20). Every anonymous chat user shares vcell-ai's budget. A refusal is
   `429` (the caller's own share: rate, hourly or concurrency) or `503` (the
   server's anonymous capacity is full), each with `Retry-After`. The retry
   rules are the VCell desktop's (`RetryAfterHttpClient`, design §4.1.2):

   - a `429` is retried **once**, if its `Retry-After` is at most 10 s; a
     second retry would mostly meet a second `429`, because `Retry-After` is
     already the time until the budget refills;
   - a `503` **with** a `Retry-After` of at most 10 s is retried up to 3
     attempts in all;
   - each wait is varied by +-20 %, so callers told the same `Retry-After` do
     not come back together, and the waits add up to at most 20 s;
   - a `503` without `Retry-After` (a fault, a proxy's) and any longer
     `Retry-After` are not retried: the response goes back to the caller;
   - only `GET` and `HEAD` are retried, so a non-idempotent call is never
     replayed.
"""

import asyncio
import os
import random
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Callable, Optional

import httpx

from app.core.logger import get_logger

logger = get_logger("vcell_http")

VCELL_CLIENT_NAME = "vcell-ai"
# Set from the release tag at image build time (Dockerfile ARG APP_VERSION).
VCELL_CLIENT_VERSION = os.getenv("APP_VERSION", "dev")

VCELL_CLIENT_HEADERS = {
    "VCell-Client": VCELL_CLIENT_NAME,
    "VCell-Client-Version": VCELL_CLIENT_VERSION,
    "User-Agent": f"{VCELL_CLIENT_NAME}/{VCELL_CLIENT_VERSION}",
}

MAX_WAIT_SECONDS = 10.0
MAX_TOTAL_WAIT_SECONDS = 20.0
MAX_ATTEMPTS_503 = 3
MAX_ATTEMPTS_429 = 2
JITTER = 0.2
_RETRYABLE_METHODS = {"GET", "HEAD"}


def retry_after_seconds(response: httpx.Response) -> Optional[float]:
    """`Retry-After` in seconds (delta-seconds or an HTTP date), or None if absent or unreadable."""
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


class RetryAfterTransport(httpx.AsyncBaseTransport):
    """Wraps a transport and retries VCell's `429`/`503` refusals by their `Retry-After` (module docstring)."""

    def __init__(
        self,
        inner: Optional[httpx.AsyncBaseTransport] = None,
        sleep: Callable[[float], "asyncio.Future"] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
    ):
        self._inner = inner or httpx.AsyncHTTPTransport()
        self._sleep = sleep
        self._rand = rand

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        attempt = 1
        waited = 0.0
        while True:
            response = await self._inner.handle_async_request(request)
            wait = self._wait_before_retry(request, response, attempt, waited)
            if wait is None:
                return response
            await response.aclose()
            logger.warning(
                f"VCell answered {response.status_code} for {request.method} {request.url.path}; "
                f"retrying in {wait:.1f}s (attempt {attempt + 1})"
            )
            await self._sleep(wait)
            waited += wait
            attempt += 1

    def _wait_before_retry(
        self, request: httpx.Request, response: httpx.Response, attempt: int, waited: float
    ) -> Optional[float]:
        status = response.status_code
        if status not in (429, 503) or request.method not in _RETRYABLE_METHODS:
            return None
        max_attempts = MAX_ATTEMPTS_429 if status == 429 else MAX_ATTEMPTS_503
        if attempt >= max_attempts:
            return None
        retry_after = retry_after_seconds(response)
        if retry_after is None or retry_after > MAX_WAIT_SECONDS:
            return None
        wait = retry_after * (1 + JITTER * (2 * self._rand() - 1))
        if waited + wait > MAX_TOTAL_WAIT_SECONDS:
            return None
        return wait

    async def aclose(self) -> None:
        await self._inner.aclose()


def vcell_client(**kwargs) -> httpx.AsyncClient:
    """
    An `httpx.AsyncClient` for VCell: the identifying headers, plus the
    `Retry-After` retries. Accepts AsyncClient's keyword arguments (`timeout`, ...);
    per-request headers such as `Authorization` are added to the defaults.
    """
    headers = {**VCELL_CLIENT_HEADERS, **(kwargs.pop("headers", None) or {})}
    transport = RetryAfterTransport(kwargs.pop("transport", None))
    return httpx.AsyncClient(headers=headers, transport=transport, **kwargs)
