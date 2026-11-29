"""Native GigaChat (Sber) provider.

GigaChat exposes an OpenAI-compatible chat endpoint, so the proxy forwards the
request body unchanged and passes SSE through without parsing it. The only
provider-specific work is OAuth token management and error mapping.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .common import NativeError, openai_error_event, retry_after_seconds

logger = logging.getLogger("freeproxy.native.giga")

GIGA_MODELS: tuple[str, ...] = (
    "GigaChat-3-Ultra",
    "GigaChat-3-Pro",
    "GigaChat-3-Lightning",
    "GigaChat-2-Max",
    "GigaChat-2-Pro",
    "GigaChat-2",
)

DEFAULT_SCOPE = "GIGACHAT_API_PERS"
DEFAULT_MODEL = "GigaChat-3-Ultra"
DEFAULT_BASE_URL = "https://api.giga.chat/v1"
DEFAULT_TOKEN_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"

TOKEN_REFRESH_MARGIN_SECONDS = 60.0
DEFAULT_TOKEN_TTL_SECONDS = 1800.0
MAX_ERROR_DETAIL_CHARS = 300

ClientFactory = Callable[..., httpx.AsyncClient]


def build_http_client(
    *,
    transport: httpx.AsyncBaseTransport | None,
    verify: bool | str,
    timeout_seconds: float,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport,
        verify=verify,
        timeout=httpx.Timeout(timeout_seconds, connect=min(30.0, timeout_seconds)),
        follow_redirects=False,
        trust_env=False,
    )


def _redact(text: str, secrets: Sequence[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _ca_bundle_problem(path: Path) -> str | None:
    """Return a safe error message when the configured CA bundle is unusable."""
    try:
        if not path.is_file():
            return f"GIGA_CA_BUNDLE not found: {path}"
        with path.open("rb") as handle:
            handle.read(1)
    except OSError:
        return f"GIGA_CA_BUNDLE not found: {path}"
    return None


def _json_error_message(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    error = value.get("error")
    if isinstance(error, dict):
        for key in ("message", "detail", "description"):
            message = error.get(key)
            if isinstance(message, str) and message.strip():
                return message.strip()
    for key in ("message", "detail", "description", "error"):
        message = value.get(key)
        if isinstance(message, str) and message.strip():
            return message.strip()
    return ""


def _short_error_detail(
    response: httpx.Response,
    body: bytes | str,
    secrets: Sequence[str],
) -> str:
    """Return a short, secret-free error detail without dumping HTML."""
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    text = text.strip()
    if not text:
        return ""
    content_type = response.headers.get("content-type", "").lower()
    detail = text
    if "json" in content_type or text.startswith("{"):
        with contextlib.suppress(ValueError):
            parsed = json.loads(text)
            detail = _json_error_message(parsed) or text
    detail = re.sub(r"<[^>]+>", " ", detail)
    detail = re.sub(r"\s+", " ", detail).strip()
    if len(detail) > MAX_ERROR_DETAIL_CHARS:
        detail = detail[:MAX_ERROR_DETAIL_CHARS] + "..."
    return _redact(detail, secrets)


def _upstream_message(
    status: int,
    response: httpx.Response,
    body: bytes | str,
    secrets: Sequence[str],
) -> str:
    detail = _short_error_detail(response, body, secrets)
    message = f"GigaChat upstream error (HTTP {status})"
    return f"{message}: {detail}" if detail else message


class GigaTokenManager:
    """OAuth access-token cache shared by all requests.

    ``expires_at`` from the OAuth response is in epoch milliseconds. A missing
    or invalid value falls back to a 30-minute TTL. Tokens are refreshed 60
    seconds before expiry and concurrent callers share a single refresh.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        auth_key: str = "",
        client_id: str = "",
        client_secret: str = "",
        scope: str = DEFAULT_SCOPE,
        token_url: str = DEFAULT_TOKEN_URL,
        clock: Callable[[], float] = time.time,
        config_error: str | None = None,
    ) -> None:
        self.client = client
        self.auth_key = auth_key.strip()
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.scope = scope.strip() or DEFAULT_SCOPE
        self.token_url = token_url
        self.clock = clock
        self.config_error = config_error
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.auth_key or (self.client_id and self.client_secret))

    @property
    def token(self) -> str | None:
        return self._token

    def redaction_secrets(self) -> list[str]:
        values = [self.auth_key, self.client_id, self.client_secret, self._token or ""]
        if self.client_id and self.client_secret:
            credentials = f"{self.client_id}:{self.client_secret}".encode()
            values.append(base64.b64encode(credentials).decode())
        return [value for value in values if value]

    def _secrets(self) -> list[str]:
        return self.redaction_secrets()

    def _authorization(self) -> str:
        if self.config_error:
            raise NativeError(503, self.config_error, "provider_not_configured")
        if self.auth_key:
            return f"Bearer {self.auth_key}"
        if self.client_id and self.client_secret:
            credentials = f"{self.client_id}:{self.client_secret}".encode()
            return "Basic " + base64.b64encode(credentials).decode()
        raise NativeError(
            503,
            "GigaChat credentials are not configured. Set GIGA_AUTH_KEY or "
            "GIGA_CLIENT_ID and GIGA_CLIENT_SECRET.",
            "provider_not_configured",
        )

    def _fresh(self, now: float) -> bool:
        return bool(self._token) and now < self._expires_at - TOKEN_REFRESH_MARGIN_SECONDS

    async def access_token(self) -> str:
        self._authorization()
        if self._fresh(self.clock()):
            assert self._token is not None
            return self._token
        async with self._lock:
            if self._fresh(self.clock()):
                assert self._token is not None
                return self._token
            return await self._refresh_locked()

    async def force_refresh(self, used_token: str | None = None) -> str:
        """Refresh after a 401, unless another caller already replaced ``used_token``."""
        self._authorization()
        async with self._lock:
            if (
                used_token is not None
                and self._token
                and self._token != used_token
                and self._fresh(self.clock())
            ):
                return self._token
            return await self._refresh_locked()

    async def _refresh_locked(self) -> str:
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "RqUID": str(uuid.uuid4()),
            "Authorization": self._authorization(),
        }
        try:
            response = await self.client.post(
                self.token_url,
                headers=headers,
                data={"scope": self.scope},
            )
        except httpx.HTTPError as exc:
            raise NativeError(
                503,
                f"GigaChat OAuth request failed: {type(exc).__name__}",
                "upstream_unavailable",
            ) from exc

        if response.status_code >= 400:
            body = await response.aread()
            message = _upstream_message(
                response.status_code,
                response,
                body,
                self._secrets(),
            )
            retry_after = retry_after_seconds(response)
            await response.aclose()
            raise NativeError(502, message, "upstream_auth_error", retry_after=retry_after)

        try:
            data = response.json()
        except ValueError:
            await response.aclose()
            raise NativeError(
                502,
                "GigaChat OAuth returned a non-JSON response",
                "upstream_error",
            ) from None
        await response.aclose()

        token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise NativeError(
                502,
                "GigaChat OAuth response has no access_token",
                "upstream_error",
            )

        now = self.clock()
        expires_at = now + DEFAULT_TOKEN_TTL_SECONDS
        raw_expires = data.get("expires_at") if isinstance(data, dict) else None
        if raw_expires is not None:
            with contextlib.suppress(TypeError, ValueError, OverflowError):
                parsed = float(raw_expires) / 1000.0
                if parsed > now:
                    expires_at = parsed
        self._token = token.strip()
        self._expires_at = expires_at
        return self._token


class GigaCompletion:
    """An already-opened upstream response whose bytes are forwarded as-is."""

    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self._closed = False

    async def chunks(self) -> AsyncIterator[bytes]:
        async for chunk in self.response.aiter_bytes():
            if chunk:
                yield chunk

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self.response.aclose()


class GigaService:
    def __init__(
        self,
        *,
        auth_key: str = "",
        client_id: str = "",
        client_secret: str = "",
        scope: str = DEFAULT_SCOPE,
        token_url: str = DEFAULT_TOKEN_URL,
        base_url: str = DEFAULT_BASE_URL,
        ca_bundle: Path | None = None,
        verify_ssl: bool = True,
        timeout_seconds: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        client_factory: ClientFactory = build_http_client,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.chat_url = f"{self.base_url}/chat/completions"
        self.model = model
        self.auth_key = auth_key.strip()
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.ca_bundle = ca_bundle
        self.verify_ssl = verify_ssl
        self.config_error: str | None = None
        if not verify_ssl:
            self.verify: bool | str = False
            logger.warning(
                "GigaChat TLS certificate verification is disabled "
                "(GIGA_VERIFY_SSL=false); this is insecure"
            )
        elif ca_bundle is not None:
            self.config_error = _ca_bundle_problem(Path(ca_bundle))
            if self.config_error:
                logger.warning(
                    "GigaChat CA bundle is missing or unreadable (%s); the "
                    "provider stays up but chat and token requests fail closed "
                    "until GIGA_CA_BUNDLE is fixed",
                    ca_bundle,
                )
                # Do not hand a missing path to httpx (it raises at client
                # construction) and do not silently disable TLS verification.
                self.verify = True
            else:
                self.verify = str(ca_bundle)
        else:
            self.verify = True
        self._client = client_factory(
            transport=transport,
            verify=self.verify,
            timeout_seconds=timeout_seconds,
        )
        self.tokens = GigaTokenManager(
            self._client,
            auth_key=self.auth_key,
            client_id=self.client_id,
            client_secret=self.client_secret,
            scope=scope,
            token_url=token_url,
            clock=clock,
            config_error=self.config_error,
        )

    @property
    def configured(self) -> bool:
        return self.tokens.configured

    def _secrets(self) -> list[str]:
        return self.tokens.redaction_secrets()

    def _chat_headers(self, token: str, *, stream: bool) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }

    async def _send_once(
        self,
        payload: dict[str, Any],
        token: str,
        *,
        stream: bool,
    ) -> httpx.Response:
        request = self._client.build_request(
            "POST",
            self.chat_url,
            headers=self._chat_headers(token, stream=stream),
            json=payload,
        )
        return await self._client.send(request, stream=True)

    async def _send(self, payload: dict[str, Any], *, stream: bool) -> httpx.Response:
        token = await self.tokens.access_token()
        response = await self._send_once(payload, token, stream=stream)
        if response.status_code == 401:
            await response.aclose()
            token = await self.tokens.force_refresh(token)
            response = await self._send_once(payload, token, stream=stream)
        return response

    async def _raise_for_error(self, response: httpx.Response) -> None:
        status = response.status_code
        retry_after = retry_after_seconds(response)
        body = await response.aread()
        message = _upstream_message(status, response, body, self._secrets())
        await response.aclose()
        if status in {401, 403}:
            raise NativeError(
                status,
                message,
                "upstream_auth_error",
                retry_after=retry_after,
            )
        if status == 429:
            raise NativeError(429, message, "upstream_rate_limited", retry_after=retry_after)
        if status >= 500:
            raise NativeError(502, message, "upstream_error")
        raise NativeError(status, message, "upstream_error", retry_after=retry_after)

    async def chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = await self._send(payload, stream=False)
        if response.status_code >= 400:
            await self._raise_for_error(response)
        try:
            body = await response.aread()
        finally:
            await response.aclose()
        try:
            data = json.loads(body)
        except ValueError:
            raise NativeError(
                502,
                "GigaChat returned a non-JSON response",
                "upstream_error",
            ) from None
        if not isinstance(data, dict):
            raise NativeError(
                502,
                "GigaChat returned an unexpected JSON value",
                "upstream_error",
            )
        return data

    async def open_stream(self, payload: dict[str, Any]) -> GigaCompletion:
        response = await self._send(payload, stream=True)
        if response.status_code >= 400:
            await self._raise_for_error(response)
        return GigaCompletion(response)

    async def stream_chat(self, completion: GigaCompletion) -> AsyncIterator[bytes]:
        try:
            async for chunk in completion.chunks():
                yield chunk
        except httpx.HTTPError as exc:
            logger.warning("native GigaChat stream error: %s", type(exc).__name__)
            yield openai_error_event(
                f"GigaChat network error: {type(exc).__name__}",
                "upstream_unavailable",
            )
            yield b"data: [DONE]\n\n"
        finally:
            await completion.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()


def _native_error_response(exc: NativeError) -> JSONResponse:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "message": exc.message,
                "type": "upstream_error",
                "code": exc.code,
                "param": None,
            }
        },
        headers=headers,
    )


def create_giga_app(
    *,
    auth_key: str = "",
    client_id: str = "",
    client_secret: str = "",
    scope: str = DEFAULT_SCOPE,
    token_url: str = DEFAULT_TOKEN_URL,
    base_url: str = DEFAULT_BASE_URL,
    ca_bundle: Path | None = None,
    verify_ssl: bool = True,
    timeout_seconds: float = 120.0,
    model: str = DEFAULT_MODEL,
    transport: httpx.AsyncBaseTransport | None = None,
    clock: Callable[[], float] = time.time,
    client_factory: ClientFactory = build_http_client,
) -> FastAPI:
    service = GigaService(
        auth_key=auth_key,
        client_id=client_id,
        client_secret=client_secret,
        scope=scope,
        token_url=token_url,
        base_url=base_url,
        ca_bundle=ca_bundle,
        verify_ssl=verify_ssl,
        timeout_seconds=timeout_seconds,
        transport=transport,
        clock=clock,
        client_factory=client_factory,
        model=model,
    )
    app = FastAPI()

    async def close() -> None:
        await service.aclose()

    app.state.service = service
    app.state.close = close
    app.state.default_model = model

    @app.get("/health")
    async def health() -> JSONResponse:
        configured = service.configured
        healthy = configured and service.config_error is None
        content: dict[str, Any] = {"healthy": healthy, "mode": "native-giga"}
        if service.config_error:
            content["detail"] = service.config_error
        return JSONResponse(
            status_code=200 if healthy else 503,
            content=content,
        )

    @app.get("/v1/models")
    async def models() -> dict[str, Any]:
        return {
            "object": "list",
            "data": [
                {
                    "id": model_id,
                    "object": "model",
                    "created": 0,
                    "owned_by": "giga",
                }
                for model_id in GIGA_MODELS
            ],
        }

    @app.post("/v1/chat/completions")
    async def chat(request: Request) -> Any:
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse(
                status_code=400,
                content={"error": {"message": "Invalid JSON", "type": "invalid_request_error"}},
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "message": "Request body must be an object",
                        "type": "invalid_request_error",
                    }
                },
            )
        if not isinstance(payload.get("messages"), list) or not payload["messages"]:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "message": "messages must be a non-empty array",
                        "type": "invalid_request_error",
                    }
                },
            )
        try:
            if service.config_error:
                raise NativeError(
                    503,
                    service.config_error,
                    "provider_not_configured",
                )
            if not service.configured:
                raise NativeError(
                    503,
                    "GigaChat credentials are not configured. Set GIGA_AUTH_KEY or "
                    "GIGA_CLIENT_ID and GIGA_CLIENT_SECRET.",
                    "provider_not_configured",
                )
            if payload.get("stream") is True:
                completion = await service.open_stream(payload)
                return StreamingResponse(
                    service.stream_chat(completion),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )
            return JSONResponse(content=await service.chat(payload))
        except NativeError as exc:
            return _native_error_response(exc)
        except httpx.HTTPError as exc:
            logger.warning("native GigaChat network error: %s", type(exc).__name__)
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "message": f"GigaChat network error: {type(exc).__name__}",
                        "type": "upstream_error",
                        "code": "upstream_unavailable",
                        "param": None,
                    }
                },
            )
        except Exception:
            logger.exception("native GigaChat error")
            return JSONResponse(
                status_code=502,
                content={
                    "error": {
                        "message": "Native GigaChat error",
                        "type": "upstream_error",
                        "code": "native_error",
                        "param": None,
                    }
                },
            )

    return app
