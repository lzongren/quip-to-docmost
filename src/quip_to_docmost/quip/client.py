"""A thin, rate-limited, retrying HTTP client for the Quip Automation API.

Docs: https://quip.com/dev/automation/documentation
"""

from __future__ import annotations

import threading
import time
from types import TracebackType

import httpx

from quip_to_docmost.log import get_logger
from quip_to_docmost.quip.models import QuipFolder, QuipThread, QuipUser

log = get_logger(__name__)

# Status codes worth retrying: rate limiting and transient server errors.
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class RateLimiter:
    """Serialises calls so that at most one request is issued per ``min_interval``."""

    def __init__(self, requests_per_minute: int) -> None:
        self._min_interval = 60.0 / max(requests_per_minute, 1)
        self._lock = threading.Lock()
        self._next_at = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_at - now
            if wait > 0:
                time.sleep(wait)
            self._next_at = max(now, self._next_at) + self._min_interval


class QuipClient:
    def __init__(
        self,
        token: str,
        base_url: str,
        *,
        requests_per_minute: int = 40,
        timeout: float = 60.0,
        max_retries: int = 5,
        client: httpx.Client | None = None,
    ) -> None:
        # httpx joins relative paths onto base_url using urljoin semantics, so the
        # base must end with "/" and request paths must not start with "/".
        normalized_base = base_url.rstrip("/") + "/"
        self._limiter = RateLimiter(requests_per_minute)
        self._max_retries = max_retries
        self._client = client or httpx.Client(
            base_url=normalized_base,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        )

    def __enter__(self) -> QuipClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # -- low-level request handling -----------------------------------------

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return min(float(retry_after), 60.0)
            except ValueError:
                pass
        reset = response.headers.get("X-RateLimit-Reset")
        if reset:
            try:
                delay = float(reset) - time.time()
                if delay > 0:
                    return min(delay + 1.0, 120.0)
            except ValueError:
                pass
        return min(2.0**attempt, 30.0)

    def _request(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            self._limiter.acquire()
            try:
                response = self._client.request(method, path, **kwargs)  # type: ignore[arg-type]
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt < self._max_retries:
                    delay = min(2.0**attempt, 30.0)
                    log.warning("Network error on %s (%s); retrying in %.0fs", path, exc, delay)
                    time.sleep(delay)
                    continue
                raise

            if response.status_code in _RETRY_STATUS and attempt < self._max_retries:
                delay = self._retry_delay(response, attempt)
                log.warning(
                    "Quip returned %s on %s; retrying in %.0fs",
                    response.status_code,
                    path,
                    delay,
                )
                time.sleep(delay)
                continue

            response.raise_for_status()
            return response

        assert last_exc is not None  # only reachable if every attempt raised
        raise last_exc

    def _get_json(self, path: str, params: dict[str, object] | None = None) -> dict:
        return self._request("GET", path, params=params).json()

    # -- API surface ---------------------------------------------------------

    def get_authenticated_user(self) -> QuipUser:
        return QuipUser.model_validate(self._get_json("users/current"))

    def get_folder(self, folder_id: str) -> QuipFolder:
        return QuipFolder.model_validate(self._get_json(f"folders/{folder_id}"))

    def get_thread(self, thread_id: str) -> QuipThread:
        return QuipThread.model_validate(self._get_json(f"threads/{thread_id}"))

    def get_blob(self, thread_id: str, blob_id: str) -> tuple[bytes, str | None]:
        """Download an embedded blob (image/attachment). Returns ``(bytes, content_type)``."""
        response = self._request("GET", f"blob/{thread_id}/{blob_id}")
        return response.content, response.headers.get("Content-Type")

    def export_thread(self, thread_id: str, fmt: str) -> bytes:
        """Export a thread as ``docx``, ``xlsx`` or ``pdf``. Returns the raw file bytes."""
        return self._request("GET", f"threads/{thread_id}/export/{fmt}").content
