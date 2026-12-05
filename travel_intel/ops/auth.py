"""
Lightweight Production Authentication (HMAC-SHA256 Bearer Tokens & API Keys):
- Zero heavy dependencies (uses stdlib hmac, hashlib, secrets, base64)
- Optional enforcement: when API_AUTH_KEY is configured, protects admin/ops/ingest
  and mutating endpoints while keeping public health & web UI accessible.
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional

from fastapi import Header, HTTPException, Request, status

from travel_intel.config import get_settings


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def _app_settings(request: Optional[Request] = None):
    if request is not None and getattr(request.app.state, "settings", None) is not None:
        return request.app.state.settings
    return get_settings()


def create_access_token(subject: str, ttl_seconds: int = 3600, settings=None) -> str:
    """Issues a compact HMAC-SHA256 signed bearer token."""
    settings = settings or get_settings()
    secret = (settings.api_auth_key or settings.app_name).encode("utf-8")
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    now = int(time.time())
    payload = _b64url_encode(
        json.dumps({"sub": subject, "iat": now, "exp": now + ttl_seconds}).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url_encode(hmac.new(secret, signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def verify_access_token(token: str, settings=None) -> Optional[dict]:
    """Verifies signature and expiration of an HMAC-SHA256 bearer token."""
    settings = settings or get_settings()
    secret = (settings.api_auth_key or settings.app_name).encode("utf-8")
    parts = token.split(".")
    if len(parts) != 3:
        return None
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(hmac.new(secret, signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(sig_b64, expected_sig):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def require_api_auth(
    request: Request,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> dict:
    """
    FastAPI dependency for protected endpoints.
    If `API_AUTH_KEY` is not set in environment, operates in open-access mode
    so local dev & unauthenticated public demo work out of the box.
    """
    settings = _app_settings(request)
    configured_key = (settings.api_auth_key or "").strip()
    if not configured_key:
        return {"authenticated": False, "mode": "open_demo", "subject": "anonymous"}

    if x_api_key and secrets.compare_digest(x_api_key.strip(), configured_key):
        return {"authenticated": True, "mode": "api_key", "subject": "api_key_user"}

    if authorization and authorization.lower().startswith("bearer "):
        tok = authorization[7:].strip()
        if secrets.compare_digest(tok, configured_key):
            return {"authenticated": True, "mode": "bearer_key", "subject": "api_key_user"}
        claims = verify_access_token(tok, settings=settings)
        if claims:
            return {"authenticated": True, "mode": "bearer_jwt", "subject": claims.get("sub", "user")}

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing authentication credentials (provide X-API-Key or Bearer token).",
        headers={"WWW-Authenticate": "Bearer"},
    )
