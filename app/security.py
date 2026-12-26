from __future__ import annotations

import base64
import binascii
import secrets

from fastapi import Depends, HTTPException, Request, status

from app.config import Settings


def _matches_basic_auth(auth_header: str, settings: Settings) -> bool:
    if not settings.dashboard_password:
        return False
    if not auth_header.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        username, password = decoded.split(":", 1)
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False

    user_ok = secrets.compare_digest(username, settings.dashboard_username)
    pass_ok = secrets.compare_digest(password, settings.dashboard_password)
    return user_ok and pass_ok


def _matches_api_key(request: Request, auth_header: str, settings: Settings) -> bool:
    if not settings.admin_api_key:
        return False

    x_api_key = request.headers.get("X-API-Key", "").strip()
    if x_api_key and secrets.compare_digest(x_api_key, settings.admin_api_key):
        return True

    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        if token and secrets.compare_digest(token, settings.admin_api_key):
            return True

    return False


def require_dashboard_auth(request: Request) -> None:
    """Protect dashboard and admin APIs with HTTP Basic Auth or X-API-Key/Bearer token.

    When neither DASHBOARD_PASSWORD nor ADMIN_API_KEY is configured, access is allowed
    for frictionless local development.
    """
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return

    auth_header = request.headers.get("Authorization", "")
    if _matches_api_key(request, auth_header, settings) or _matches_basic_auth(auth_header, settings):
        return

    headers = {}
    if settings.dashboard_password:
        headers["WWW-Authenticate"] = 'Basic realm="WhatsApp Triage Console", charset="UTF-8"'

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required (HTTP Basic Auth or X-API-Key header)",
        headers=headers,
    )
