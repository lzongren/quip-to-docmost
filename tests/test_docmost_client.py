import httpx
import pytest

from quip_to_docmost.docmost.client import DocmostClient, DocmostError


def _client(handler) -> DocmostClient:
    inner = httpx.Client(
        base_url="https://docmost.example/api/",
        transport=httpx.MockTransport(handler),
    )
    return DocmostClient(
        base_url="https://docmost.example/api",
        email="admin@example.com",
        password="secret",
        client=inner,
    )


def test_login_captures_auth_cookie():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/auth/login"
        return httpx.Response(200, headers={"set-cookie": "authToken=xyz; Path=/"})

    client = _client(handler)
    try:
        client.login()
        assert "authToken" in client._client.cookies
    finally:
        client.close()


def test_login_without_cookie_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"userHasMfa": True})

    client = _client(handler)
    try:
        with pytest.raises(DocmostError):
            client.login()
    finally:
        client.close()


def test_list_spaces_unwraps_envelope():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": {"items": [{"id": "s1", "slug": "eng"}]}, "success": True, "status": 200},
        )

    client = _client(handler)
    try:
        assert client.list_spaces() == [{"id": "s1", "slug": "eng"}]
    finally:
        client.close()


def test_create_page_unwraps_and_sends_format():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"data": {"id": "p1"}, "success": True, "status": 200})

    client = _client(handler)
    try:
        page = client.create_page(
            space_id="s1", title="T", parent_page_id="parent", content="<p>hi</p>"
        )
    finally:
        client.close()

    assert page["id"] == "p1"
    assert captured["spaceId"] == "s1"
    assert captured["parentPageId"] == "parent"
    assert captured["format"] == "html"


def test_upload_file_returns_raw_unwrapped_body():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/files/upload"
        return httpx.Response(200, json={"id": "a1", "fileName": "x.png"})

    client = _client(handler)
    try:
        attachment = client.upload_file(
            page_id="p1", filename="x.png", data=b"bytes", content_type="image/png"
        )
    finally:
        client.close()

    assert attachment == {"id": "a1", "fileName": "x.png"}


def test_error_response_raises_docmost_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"message": "bad slug", "statusCode": 400})

    client = _client(handler)
    try:
        with pytest.raises(DocmostError, match="bad slug"):
            client.create_space("Name", "slug!")
    finally:
        client.close()


def test_create_page_does_not_retry_after_transport_error():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("response lost", request=request)

    client = _client(handler)
    try:
        with pytest.raises(httpx.ReadTimeout):
            client.create_page(space_id="s1", title="T")
    finally:
        client.close()

    assert calls == 1


def test_upload_file_does_not_retry_retryable_status():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"message": "try again"})

    client = _client(handler)
    try:
        with pytest.raises(DocmostError, match="503"):
            client.upload_file(page_id="p1", filename="x.png", data=b"bytes")
    finally:
        client.close()

    assert calls == 1


def test_list_spaces_still_retries_transient_errors():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={"message": "try again"})
        return httpx.Response(
            200,
            json={"data": {"items": []}, "success": True, "status": 200},
        )

    client = _client(handler)
    try:
        assert client.list_spaces() == []
    finally:
        client.close()

    assert calls == 2
