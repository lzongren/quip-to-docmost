"""HTTP client for the Docmost API (verified against Docmost v0.90.x).

Notable behaviours of the Docmost server this client relies on:

* All routes are under the ``/api`` prefix and the workspace is resolved from the
  request host, so the base URL must be the exact instance origin.
* ``POST /auth/login`` sets an httpOnly ``authToken`` cookie; subsequent requests
  authenticate via that cookie (kept in the httpx cookie jar).
* ``POST /pages/create`` accepts ``content`` as markdown/html/json (via ``format``)
  and performs the ProseMirror + Yjs conversion server-side.
* ``POST /files/upload`` requires an existing ``pageId`` and assigns the attachment
  id server-side; the served URL is ``/api/files/{id}/{fileName}``.
"""

from __future__ import annotations

import time
from types import TracebackType
from typing import Any

import httpx

from quip_to_docmost.log import get_logger

log = get_logger(__name__)

_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class DocmostError(RuntimeError):
    """Raised for non-retryable Docmost API errors, with the server's message."""


class DocmostClient:
    def __init__(
        self,
        base_url: str,
        email: str,
        password: str,
        *,
        timeout: float = 60.0,
        max_retries: int = 5,
        client: httpx.Client | None = None,
    ) -> None:
        self._email = email
        self._password = password
        self._max_retries = max_retries
        normalized_base = base_url.rstrip("/") + "/"
        self._client = client or httpx.Client(base_url=normalized_base, timeout=timeout)

    def __enter__(self) -> DocmostClient:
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

    # -- low-level -----------------------------------------------------------

    @staticmethod
    def _error_detail(response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            return response.text[:300]
        if isinstance(body, dict):
            message = body.get("message", body)
            return str(message)
        return str(body)

    @staticmethod
    def _unwrap(body: Any) -> Any:
        # Successful responses are wrapped as {data, success, status} by an interceptor,
        # except endpoints that stream via @Res() (e.g. files/upload), which return raw.
        if isinstance(body, dict) and "success" in body and "data" in body:
            return body["data"]
        return body

    def _request(
        self, method: str, path: str, *, retry: bool = True, **kwargs: Any
    ) -> httpx.Response:
        last_exc: Exception | None = None
        attempts = self._max_retries + 1 if retry else 1
        for attempt in range(attempts):
            try:
                response = self._client.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    delay = min(2.0**attempt, 30.0)
                    log.warning("Network error on %s (%s); retrying in %.0fs", path, exc, delay)
                    time.sleep(delay)
                    continue
                raise

            if response.status_code in _RETRY_STATUS and attempt + 1 < attempts:
                delay = min(2.0**attempt, 30.0)
                log.warning(
                    "Docmost returned %s on %s; retrying in %.0fs",
                    response.status_code,
                    path,
                    delay,
                )
                time.sleep(delay)
                continue

            if response.is_error:
                detail = self._error_detail(response)
                raise DocmostError(f"{method} /api/{path} -> {response.status_code}: {detail}")
            return response

        assert last_exc is not None
        raise last_exc

    def _post(self, path: str, json: dict[str, Any] | None = None, *, retry: bool = True) -> Any:
        return self._unwrap(self._request("POST", path, json=json, retry=retry).json())

    # -- API surface ---------------------------------------------------------

    def login(self) -> None:
        self._request(
            "POST",
            "auth/login",
            json={"email": self._email, "password": self._password},
        )
        if "authToken" not in self._client.cookies:
            raise DocmostError(
                "Login succeeded but no auth token was returned. This usually means "
                "MFA is enabled on the account, which is not supported."
            )

    def list_spaces(self) -> list[dict]:
        spaces: list[dict] = []
        page = 1
        while True:  # Docmost caps page size at 100; page through offset pagination.
            data = self._post("spaces/", json={"page": page, "limit": 100})
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list) or not items:
                break
            spaces.extend(items)
            if len(items) < 100:
                break
            page += 1
        return spaces

    def create_space(self, name: str, slug: str, description: str | None = None) -> dict:
        payload: dict[str, Any] = {"name": name, "slug": slug}
        if description:
            payload["description"] = description
        return self._post("spaces/create", json=payload, retry=False)

    def create_page(
        self,
        *,
        space_id: str,
        title: str | None = None,
        parent_page_id: str | None = None,
        content: str | None = None,
        content_format: str = "html",
    ) -> dict:
        payload: dict[str, Any] = {"spaceId": space_id}
        if title is not None:
            payload["title"] = title
        if parent_page_id:
            payload["parentPageId"] = parent_page_id
        if content:
            payload["content"] = content
            payload["format"] = content_format
        return self._post("pages/create", json=payload, retry=False)

    def upload_file(
        self,
        *,
        page_id: str,
        filename: str,
        data: bytes,
        content_type: str | None = None,
    ) -> dict:
        files = {"file": (filename, data, content_type or "application/octet-stream")}
        response = self._request(
            "POST", "files/upload", data={"pageId": page_id}, files=files, retry=False
        )
        return self._unwrap(response.json())
