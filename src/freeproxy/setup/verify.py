from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


@dataclass(slots=True)
class VerifyResult:
    ok: bool
    skipped: bool
    message: str

    @property
    def checked(self) -> bool:
        return not self.skipped


def _origin(base_url: str) -> str:
    parts = urlsplit(base_url)
    if not parts.scheme or not parts.netloc:
        return base_url.rstrip("/")
    return f"{parts.scheme}://{parts.netloc}"


def _model_count(response: httpx.Response) -> int:
    try:
        payload = response.json()
    except ValueError:
        return 0
    data = payload.get("data") if isinstance(payload, dict) else None
    return len(data) if isinstance(data, list) else 0


def verify_gateway(
    base_url: str,
    api_key_env: str,
    *,
    enabled: bool = True,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 3.0,
) -> VerifyResult:
    """Check ``GET /v1/models`` and ``/health`` without ever echoing the key."""
    if not enabled:
        return VerifyResult(ok=False, skipped=True, message="verification disabled (--no-verify)")
    key = os.environ.get(api_key_env, "").strip()
    if not key:
        return VerifyResult(
            ok=False,
            skipped=True,
            message=f"{api_key_env} is not set; skipped gateway verification",
        )

    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {key}"}
    try:
        with httpx.Client(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            models: httpx.Response | None = None
            try:
                models = client.get(f"{base}/models", headers=headers)
            except httpx.HTTPError:
                models = None

            if models is not None and models.status_code == 200:
                count = _model_count(models)
                return VerifyResult(
                    ok=True,
                    skipped=False,
                    message=f"/v1/models reachable ({count} models)",
                )

            health_status: int | None = None
            try:
                health_status = client.get(f"{_origin(base)}/health", headers=headers).status_code
            except httpx.HTTPError:
                health_status = None

            if models is None:
                detail = "gateway unreachable"
                if health_status == 200:
                    detail = "gateway reachable at /health but /v1/models failed"
                return VerifyResult(ok=False, skipped=False, message=detail)
            if models.status_code in (401, 403):
                return VerifyResult(
                    ok=False,
                    skipped=False,
                    message=(f"/v1/models returned HTTP {models.status_code}; check {api_key_env}"),
                )
            suffix = "" if health_status is None else f"; /health HTTP {health_status}"
            return VerifyResult(
                ok=False,
                skipped=False,
                message=f"/v1/models returned HTTP {models.status_code}{suffix}",
            )
    except httpx.HTTPError as exc:
        return VerifyResult(
            ok=False,
            skipped=False,
            message=f"gateway unreachable ({type(exc).__name__})",
        )
