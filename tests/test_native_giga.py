from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from freeproxy.config import ProviderConfig, ProxyConfig
from freeproxy.main import _giga_provider_config
from freeproxy.native.common import NativeError
from freeproxy.native.giga import (
    DEFAULT_TOKEN_URL,
    GIGA_MODELS,
    GigaService,
    create_giga_app,
)
from scripts.check_upstreams import giga_status

from .conftest import gateway, make_provider, make_settings


class RecordingStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


def _oauth(token: str = "token-1", *, clock: float = 1000.0, ttl: float = 1800.0) -> httpx.Response:
    return httpx.Response(
        200,
        json={"access_token": token, "expires_at": int((clock + ttl) * 1000)},
    )


def _chat_ok(content: str = "hello") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-giga",
            "object": "chat.completion",
            "created": 0,
            "model": "GigaChat-3-Ultra",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    )


async def _post_chat(app, payload: dict[str, Any] | None = None) -> httpx.Response:
    body = payload or {
        "model": "GigaChat-3-Ultra",
        "messages": [{"role": "user", "content": "hi"}],
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://native"
    ) as client:
        return await client.post("/v1/chat/completions", json=body)


def _giga_provider(
    *,
    models: list[str] | None = None,
    default_model: str = "GigaChat-3-Ultra",
) -> ProviderConfig:
    return ProviderConfig(
        id="giga",
        name="GigaChat",
        base_url="http://giga.native",
        api_key="",
        auth_mode="none",
        native="giga",
        prefix="giga",
        models=models or list(GIGA_MODELS),
        default_model=default_model,
        models_path="/v1/models",
        chat_path="/v1/chat/completions",
        max_rpm=100,
        max_concurrency=4,
        timeout_seconds=30,
    )


@pytest.mark.asyncio
async def test_giga_oauth_bearer_auth_key():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _oauth()

    service = GigaService(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        assert await service.tokens.access_token() == "token-1"
    finally:
        await service.aclose()

    request = seen[0]
    assert str(request.url) == DEFAULT_TOKEN_URL
    assert request.headers["authorization"] == "Bearer auth-key"
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    uuid.UUID(request.headers["rquid"])
    assert request.content == b"scope=GIGACHAT_API_PERS"


@pytest.mark.asyncio
async def test_giga_oauth_basic_client_credentials_and_bearer_precedence():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _oauth()

    service = GigaService(
        client_id="client-id",
        client_secret="client-secret",
        transport=httpx.MockTransport(handler),
        timeout_seconds=5,
    )
    try:
        await service.tokens.access_token()
    finally:
        await service.aclose()
    expected = base64.b64encode(b"client-id:client-secret").decode()
    assert seen[0].headers["authorization"] == f"Basic {expected}"

    seen.clear()
    service = GigaService(
        auth_key="auth-key",
        client_id="client-id",
        client_secret="client-secret",
        transport=httpx.MockTransport(handler),
        timeout_seconds=5,
    )
    try:
        await service.tokens.access_token()
    finally:
        await service.aclose()
    assert seen[0].headers["authorization"] == "Bearer auth-key"


@pytest.mark.asyncio
async def test_giga_token_cache_and_refresh_near_expiry():
    clock = {"now": 1000.0}
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _oauth(f"token-{len(calls)}", clock=clock["now"])

    service = GigaService(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: clock["now"],
        timeout_seconds=5,
    )
    try:
        assert await service.tokens.access_token() == "token-1"
        clock["now"] = 1700.0
        assert await service.tokens.access_token() == "token-1"
        assert len(calls) == 1
        clock["now"] = 2741.0  # expires_at is 2800, so this is inside the 60s margin
        assert await service.tokens.access_token() == "token-2"
        assert len(calls) == 2
    finally:
        await service.aclose()


@pytest.mark.asyncio
async def test_giga_concurrent_callers_share_one_refresh():
    calls = 0
    started = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        started.set()
        return _oauth(f"token-{calls}", clock=1000.0)

    service = GigaService(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        tokens = await asyncio.gather(*(service.tokens.access_token() for _ in range(6)))
    finally:
        await service.aclose()
    assert started.is_set()
    assert calls == 1
    assert set(tokens) == {"token-1"}


@pytest.mark.asyncio
async def test_giga_401_refreshes_and_retries_once():
    oauth_calls = 0
    chat_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        if request.url.path.endswith("/oauth"):
            oauth_calls += 1
            return _oauth(f"token-{oauth_calls}", clock=1000.0)
        chat_auth.append(request.headers["authorization"])
        if request.headers["authorization"] == "Bearer token-1":
            return httpx.Response(401, json={"message": "token expired"})
        return _chat_ok()

    app = create_giga_app(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        response = await _post_chat(app)
    finally:
        await app.state.close()

    assert response.status_code == 200
    assert oauth_calls == 2
    assert chat_auth == ["Bearer token-1", "Bearer token-2"]


@pytest.mark.asyncio
async def test_giga_repeated_401_returns_upstream_auth_error():
    oauth_calls = 0
    chat_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls, chat_calls
        if request.url.path.endswith("/oauth"):
            oauth_calls += 1
            return _oauth(f"token-{oauth_calls}", clock=1000.0)
        chat_calls += 1
        return httpx.Response(401, json={"message": "still unauthorized"})

    app = create_giga_app(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        response = await _post_chat(app)
    finally:
        await app.state.close()

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "upstream_auth_error"
    assert oauth_calls == 2
    assert chat_calls == 2


@pytest.mark.asyncio
async def test_giga_concurrent_401_requests_share_one_forced_refresh():
    total = 5
    oauth_calls = 0
    initial_requests = 0
    all_initial_sent = asyncio.Event()
    chat_tokens: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls, initial_requests
        if request.url.path.endswith("/oauth"):
            oauth_calls += 1
            current = oauth_calls
            await asyncio.sleep(0.01)
            return _oauth(f"token-{current}", clock=1000.0)
        authorization = request.headers["authorization"]
        chat_tokens.append(authorization)
        if authorization == "Bearer token-1":
            initial_requests += 1
            if initial_requests == total:
                all_initial_sent.set()
            await asyncio.wait_for(all_initial_sent.wait(), timeout=5)
            return httpx.Response(401, json={"message": "token expired"})
        return _chat_ok()

    app = create_giga_app(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        responses = await asyncio.gather(*(_post_chat(app) for _ in range(total)))
    finally:
        await app.state.close()

    assert [response.status_code for response in responses] == [200] * total
    assert oauth_calls == 2
    assert chat_tokens.count("Bearer token-1") == total
    assert chat_tokens.count("Bearer token-2") == total


@pytest.mark.asyncio
async def test_giga_429_preserves_retry_after():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return _oauth()
        return httpx.Response(
            429,
            json={"message": "rate limited"},
            headers={"Retry-After": "7"},
        )

    app = create_giga_app(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        response = await _post_chat(app)
    finally:
        await app.state.close()

    assert response.status_code == 429
    assert response.headers["retry-after"] == "7"
    assert response.json()["error"]["code"] == "upstream_rate_limited"


@pytest.mark.asyncio
async def test_giga_5xx_is_mapped_and_html_is_not_dumped():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return _oauth()
        return httpx.Response(
            500,
            text="<html><body>Internal upstream failure</body></html>",
            headers={"content-type": "text/html"},
        )

    app = create_giga_app(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        response = await _post_chat(app)
    finally:
        await app.state.close()

    message = response.json()["error"]["message"]
    assert response.status_code == 502
    assert "HTTP 500" in message
    assert "<html" not in message
    assert "Internal upstream failure" in message


@pytest.mark.asyncio
async def test_giga_sse_passthrough_and_stream_closed():
    stream = RecordingStream(
        [
            b'data: {"choices":[{"index":0,"delta":{"content":"Hel"}}]}\n\n',
            b'data: {"choices":[{"index":0,"delta":{"content":"lo"}}]}\n\n',
            b"data: [DONE]\n\n",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return _oauth()
        return httpx.Response(
            200,
            stream=stream,
            headers={"content-type": "text/event-stream"},
        )

    app = create_giga_app(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://native"
            ) as client,
            client.stream(
                "POST",
                "/v1/chat/completions",
                json={
                    "model": "GigaChat-3-Ultra",
                    "messages": [{"role": "user", "content": "hi"}],
                    "stream": True,
                },
            ) as response,
        ):
            body = b"".join([chunk async for chunk in response.aiter_bytes()])
    finally:
        await app.state.close()

    assert response.status_code == 200
    assert b"Hel" in body and b"lo" in body and b"[DONE]" in body
    assert stream.closed


@pytest.mark.asyncio
async def test_giga_stream_disconnect_closes_upstream():
    stream = RecordingStream([b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'] * 4)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return _oauth()
        return httpx.Response(
            200,
            stream=stream,
            headers={"content-type": "text/event-stream"},
        )

    service = GigaService(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        completion = await service.open_stream(
            {
                "model": "GigaChat-3-Ultra",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            }
        )
        generator = service.stream_chat(completion)
        first = await anext(generator)
        assert b'"content":"a"' in first
        await generator.aclose()
    finally:
        await service.aclose()

    assert completion.response.is_closed
    assert stream.closed


@pytest.mark.asyncio
async def test_giga_models_and_health_without_network():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected network call: {request.url}")

    app = create_giga_app(
        auth_key="auth-key",
        transport=httpx.MockTransport(handler),
        timeout_seconds=5,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://native"
        ) as client:
            models = await client.get("/v1/models")
            health = await client.get("/health")
    finally:
        await app.state.close()

    assert models.status_code == 200
    assert [item["id"] for item in models.json()["data"]] == list(GIGA_MODELS)
    assert all(item["owned_by"] == "giga" for item in models.json()["data"])
    assert health.status_code == 200
    assert health.json() == {"healthy": True, "mode": "native-giga"}


@pytest.mark.asyncio
async def test_giga_unconfigured_health_and_chat():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected network call: {request.url}")

    app = create_giga_app(transport=httpx.MockTransport(handler), timeout_seconds=5)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://native"
        ) as client:
            health = await client.get("/health")
            response = await client.post(
                "/v1/chat/completions",
                json={
                    "model": "GigaChat-3-Ultra",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
    finally:
        await app.state.close()

    assert health.status_code == 503
    assert health.json()["healthy"] is False
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "provider_not_configured"


@pytest.mark.asyncio
async def test_giga_tls_ca_bundle_is_passed_to_client(tmp_path: Path):
    ca_bundle = tmp_path / "giga-ca.pem"
    ca_bundle.write_text("test bundle")
    captured: dict[str, Any] = {}

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        captured.update(kwargs)
        return httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
            timeout=1.0,
        )

    service = GigaService(
        auth_key="auth-key",
        ca_bundle=ca_bundle,
        client_factory=factory,
    )
    try:
        assert captured["verify"] == str(ca_bundle)
    finally:
        await service.aclose()


@pytest.mark.asyncio
async def test_giga_tls_verification_disabled_warns(caplog: pytest.LogCaptureFixture):
    captured: dict[str, Any] = {}

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        captured.update(kwargs)
        return httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
            timeout=1.0,
        )

    with caplog.at_level(logging.WARNING, logger="freeproxy.native.giga"):
        service = GigaService(
            auth_key="auth-key",
            verify_ssl=False,
            client_factory=factory,
        )
    try:
        assert captured["verify"] is False
        assert any("verification is disabled" in record.message for record in caplog.records)
    finally:
        await service.aclose()


@pytest.mark.asyncio
async def test_giga_oauth_error_does_not_leak_secrets(caplog: pytest.LogCaptureFixture):
    secret = "super-secret-auth-key"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"message": f"invalid credentials: {secret}"},
        )

    with caplog.at_level(logging.DEBUG, logger="freeproxy.native.giga"):
        app = create_giga_app(
            auth_key=secret,
            transport=httpx.MockTransport(handler),
            timeout_seconds=5,
        )
        try:
            response = await _post_chat(app)
        finally:
            await app.state.close()

    assert secret not in response.text
    assert "[redacted]" in response.text
    assert all(secret not in record.getMessage() for record in caplog.records)


def test_giga_settings_accept_giga_and_fp_giga_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIGA_AUTH_KEY", "  auth-key  ")
    monkeypatch.setenv("FP_GIGA_CLIENT_ID", "client-id")
    monkeypatch.setenv("GIGA_VERIFY_SSL", "NO")
    monkeypatch.setenv("GIGA_CA_BUNDLE", "")
    monkeypatch.setenv("GIGA_SCOPE", "")
    settings = make_settings()

    assert settings.giga_auth_key.get_secret_value() == "auth-key"
    assert settings.giga_client_id.get_secret_value() == "client-id"
    assert settings.giga_verify_ssl is False
    assert settings.giga_ca_bundle is None
    assert settings.giga_scope == "GIGACHAT_API_PERS"


def test_giga_settings_reject_invalid_verify_ssl(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIGA_VERIFY_SSL", "maybe")
    with pytest.raises(ValidationError):
        make_settings()


@pytest.mark.asyncio
async def test_giga_gateway_routing_and_header_boundary():
    chat_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return _oauth()
        chat_requests.append(request)
        return _chat_ok("from giga")

    provider = ProviderConfig(
        id="giga",
        name="GigaChat",
        base_url="http://giga.native",
        api_key="",
        auth_mode="none",
        native="giga",
        prefix="giga",
        models=list(GIGA_MODELS),
        default_model="GigaChat-3-Ultra",
        models_path="/v1/models",
        chat_path="/v1/chat/completions",
        max_rpm=100,
        max_concurrency=4,
        timeout_seconds=30,
    )
    config = ProxyConfig(
        providers=[provider],
        aliases={"auto": ["giga/GigaChat-3-Ultra"]},
    )
    settings = make_settings(giga_auth_key="auth-key", default_alias="auto")
    assert settings.giga_auth_key.get_secret_value() == "auth-key"

    async with gateway(
        settings,
        config,
        handler,
        native_http_transports={"giga": httpx.MockTransport(handler)},
    ) as (_app, client):
        response = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer test-key-0123456789abcdef"},
            json={
                "model": "GigaChat-3-Ultra",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )

    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == "from giga"
    assert len(chat_requests) == 1
    assert chat_requests[0].headers["authorization"] == "Bearer token-1"
    assert chat_requests[0].headers["authorization"] != "Bearer test-key-0123456789abcdef"
    assert "x-api-key" not in chat_requests[0].headers
    assert json.loads(chat_requests[0].content)["messages"]


@pytest.mark.asyncio
async def test_giga_missing_ca_bundle_fails_closed(tmp_path: Path):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _oauth()

    missing = tmp_path / "missing" / "ca.pem"
    app = create_giga_app(
        auth_key="auth-key",
        ca_bundle=missing,
        verify_ssl=True,
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://native"
        ) as client:
            health = await client.get("/health")
            chat = await client.post(
                "/v1/chat/completions",
                json={
                    "model": "GigaChat-3-Ultra",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
        with pytest.raises(NativeError) as excinfo:
            await app.state.service.tokens.access_token()
    finally:
        await app.state.close()

    assert health.status_code == 503
    assert health.json()["healthy"] is False
    assert "GIGA_CA_BUNDLE" in health.json()["detail"]
    assert chat.status_code == 503
    assert chat.json()["error"]["code"] == "provider_not_configured"
    assert excinfo.value.code == "provider_not_configured"
    assert calls == []


@pytest.mark.asyncio
async def test_giga_verify_ssl_false_with_missing_ca_stays_healthy(tmp_path: Path):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/oauth"):
            return _oauth()
        return _chat_ok()

    missing = tmp_path / "missing" / "ca.pem"
    app = create_giga_app(
        auth_key="auth-key",
        ca_bundle=missing,
        verify_ssl=False,
        transport=httpx.MockTransport(handler),
        clock=lambda: 1000.0,
        timeout_seconds=5,
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://native"
        ) as client:
            health = await client.get("/health")
            chat = await client.post(
                "/v1/chat/completions",
                json={
                    "model": "GigaChat-3-Ultra",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
    finally:
        await app.state.close()

    assert health.status_code == 200
    assert health.json() == {"healthy": True, "mode": "native-giga"}
    assert chat.status_code == 200
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_giga_oauth_error_redacts_basic_credentials(
    caplog: pytest.LogCaptureFixture,
):
    client_id = "client-id-abc"
    client_secret = "client-secret-xyz"
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"message": f"invalid {basic} {client_id} {client_secret}"},
        )

    service = GigaService(
        client_id=client_id,
        client_secret=client_secret,
        transport=httpx.MockTransport(handler),
        timeout_seconds=5,
    )
    try:
        with (
            caplog.at_level(logging.DEBUG, logger="freeproxy.native.giga"),
            pytest.raises(NativeError) as excinfo,
        ):
            await service.tokens.access_token()
    finally:
        await service.aclose()

    assert excinfo.value.code == "upstream_auth_error"
    assert "[redacted]" in excinfo.value.message
    for raw in (basic, client_id, client_secret):
        assert raw not in excinfo.value.message
        assert all(raw not in record.getMessage() for record in caplog.records)


def test_giga_model_helper_applies_listed_model():
    provider = _giga_provider(
        models=["GigaChat-3-Ultra", "GigaChat-3-Pro"],
        default_model="GigaChat-3-Ultra",
    )
    settings = make_settings(giga_model="GigaChat-3-Pro")

    result = _giga_provider_config(provider, settings)

    assert result is not provider
    assert result.default_model == "GigaChat-3-Pro"
    assert provider.default_model == "GigaChat-3-Ultra"


def test_giga_model_helper_keeps_default_for_unknown_model(
    caplog: pytest.LogCaptureFixture,
):
    provider = _giga_provider(models=["GigaChat-3-Ultra"])
    settings = make_settings(giga_model="GigaChat-9-Imaginary")

    with caplog.at_level(logging.WARNING, logger="freeproxy.lifecycle"):
        result = _giga_provider_config(provider, settings)

    assert result is provider
    assert result.default_model == "GigaChat-3-Ultra"
    assert any(
        "GIGA_MODEL 'GigaChat-9-Imaginary' is not listed" in record.getMessage()
        for record in caplog.records
    )


def test_giga_model_helper_ignores_other_providers():
    provider = make_provider(
        "glm",
        base_url="http://glm.test/v1",
        prefix="glm",
        models=["glm-4.7"],
        default_model="glm-4.7",
        api_key="glm-upstream-key",
    )
    settings = make_settings(giga_model="GigaChat-3-Pro")

    assert _giga_provider_config(provider, settings) is provider


def test_giga_status_requires_ca_bundle_when_verifying(tmp_path: Path):
    ok, detail = giga_status(make_settings(giga_auth_key="auth-key"))
    assert ok is False
    assert "GIGA_CA_BUNDLE" in detail

    missing = tmp_path / "missing.pem"
    ok, detail = giga_status(make_settings(giga_auth_key="auth-key", giga_ca_bundle=str(missing)))
    assert ok is False
    assert "GIGA_CA_BUNDLE" in detail

    valid = tmp_path / "ca.pem"
    valid.write_text("test bundle")
    ok, detail = giga_status(make_settings(giga_auth_key="auth-key", giga_ca_bundle=str(valid)))
    assert ok is True
    assert "missing" not in detail


def test_giga_status_ok_when_verification_disabled():
    ok, detail = giga_status(make_settings(giga_auth_key="auth-key", giga_verify_ssl=False))
    assert ok is True
    assert "TLS verification disabled" in detail
