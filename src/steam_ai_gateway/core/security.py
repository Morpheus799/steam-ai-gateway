import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import AuthError

ADMIN_JWT_AUDIENCE = "steam-ai-gateway-admin"


@dataclass(frozen=True, slots=True)
class PlayerClaims:
    steam_id: str
    app_id: int
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AdminClaims:
    username: str
    issued_at: datetime
    expires_at: datetime


def create_access_token(steam_id: str, app_id: int, settings: Settings) -> tuple[str, int]:
    now = datetime.now(tz=UTC)
    expires_at = now + timedelta(seconds=settings.jwt_expire_seconds)
    payload = {
        "sub": steam_id,
        "app_id": app_id,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return token, settings.jwt_expire_seconds


def decode_access_token(token: str, settings: Settings) -> PlayerClaims:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Access token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("Invalid access token") from exc

    if payload.get("role") == "admin":
        raise AuthError("Admin token cannot be used for player endpoints")

    steam_id = payload.get("sub")
    app_id = payload.get("app_id")
    iat = payload.get("iat")
    exp = payload.get("exp")

    if not isinstance(steam_id, str) or not steam_id:
        raise AuthError("Invalid token subject")
    if isinstance(app_id, bool) or not isinstance(app_id, int):
        raise AuthError("Invalid token app_id")
    if not isinstance(iat, int) or not isinstance(exp, int):
        raise AuthError("Invalid token timestamps")

    return PlayerClaims(
        steam_id=steam_id,
        app_id=app_id,
        issued_at=datetime.fromtimestamp(iat, tz=UTC),
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
    )


def create_admin_access_token(username: str, settings: Settings) -> tuple[str, int]:
    now = datetime.now(tz=UTC)
    expires_at = now + timedelta(seconds=settings.admin_jwt_expire_seconds)
    payload = {
        "sub": username,
        "role": "admin",
        "aud": ADMIN_JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.admin_session_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return token, settings.admin_jwt_expire_seconds


def decode_admin_access_token(token: str, settings: Settings) -> AdminClaims:
    try:
        payload = jwt.decode(
            token,
            settings.admin_session_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            audience=ADMIN_JWT_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "role", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Admin access token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("Invalid admin access token") from exc

    username = payload.get("sub")
    role = payload.get("role")
    iat = payload.get("iat")
    exp = payload.get("exp")

    if role != "admin":
        raise AuthError("Invalid admin token role")
    if not isinstance(username, str) or not secrets.compare_digest(
        username, settings.admin_username
    ):
        raise AuthError("Invalid admin token subject")
    if not isinstance(iat, int) or not isinstance(exp, int):
        raise AuthError("Invalid admin token timestamps")

    return AdminClaims(
        username=username,
        issued_at=datetime.fromtimestamp(iat, tz=UTC),
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
    )
