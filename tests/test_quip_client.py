import httpx

from quip_to_docmost.quip.client import QuipClient


def test_sets_bearer_auth_header():
    client = QuipClient(token="tok", base_url="https://platform.quip.com/1")
    try:
        assert client._client.headers["Authorization"] == "Bearer tok"
    finally:
        client.close()


def test_get_user_builds_versioned_url_and_retries_on_429(monkeypatch):
    monkeypatch.setattr("quip_to_docmost.quip.client.time.sleep", lambda *_: None)

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(
            200,
            json={"id": "U1", "name": "Alice", "private_folder_id": "root"},
        )

    inner = httpx.Client(
        base_url="https://platform.quip.com/1/",
        transport=httpx.MockTransport(handler),
    )
    client = QuipClient(
        token="tok", base_url="https://platform.quip.com/1", client=inner, max_retries=3
    )
    try:
        user = client.get_authenticated_user()
    finally:
        client.close()

    assert user.id == "U1"
    assert seen[0] == "/1/users/current"
    assert len(seen) == 2  # one retry after the 429


def test_get_blob_returns_bytes_and_content_type():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/1/blob/T/B"
        return httpx.Response(200, content=b"\x89PNG", headers={"Content-Type": "image/png"})

    inner = httpx.Client(
        base_url="https://platform.quip.com/1/",
        transport=httpx.MockTransport(handler),
    )
    client = QuipClient(token="tok", base_url="https://platform.quip.com/1", client=inner)
    try:
        data, content_type = client.get_blob("T", "B")
    finally:
        client.close()

    assert data == b"\x89PNG"
    assert content_type == "image/png"
