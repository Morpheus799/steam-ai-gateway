import base64
import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import AuthError

PLAYER_JWT_AUDIENCE = "steam-ai-gateway-player"
ADMIN_JWT_AUDIENCE = "steam-ai-gateway-admin"
_PBKDF2_SCHEME = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 600_000


def hash_admin_password(plain_password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        plain_password.encode("utf-8"),
        salt,
        _PBKDF2_ITERATIONS,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    return f"{_PBKDF2_SCHEME}${_PBKDF2_ITERATIONS}${salt_b64}${dk_b64}"


def verify_admin_password(plain_password: str, encoded_hash: str) -> bool:
    parts = encoded_hash.split("$")
    if len(parts) != 4 or parts[0] != _PBKDF2_SCHEME:
        return False
    try:
        iterations = int(parts[1])
        salt = base64.b64decode(parts[2].encode("ascii"))
        expected = base64.b64decode(parts[3].encode("ascii"))
    except (ValueError, TypeError):
        return False
    if iterations < 10_000 or not salt or not expected:
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        plain_password.encode("utf-8"),
        salt,
        iterations,
    )
    return secrets.compare_digest(actual, expected)


@dataclass(frozen=True, slots=True)
class PlayerClaims:
    steam_id: str
    app_id: int
    jti: str
    issued_at: datetime
    expires_at: datetime
    is_draining: bool = False


@dataclass(frozen=True, slots=True)
class AdminClaims:
    username: str
    issued_at: datetime
    expires_at: datetime


def create_access_token(
    steam_id: str,
    app_id: int,
    settings: Settings,
    *,
    jti: str | None = None,
) -> tuple[str, int, str]:
    now = datetime.now(tz=UTC)
    expires_at = now + timedelta(seconds=settings.jwt_expire_seconds)
    token_jti = jti or secrets.token_hex(16)
    payload = {
        "sub": steam_id,
        "app_id": app_id,
        "aud": PLAYER_JWT_AUDIENCE,
        "jti": token_jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return token, settings.jwt_expire_seconds, token_jti


def decode_access_token(token: str, settings: Settings) -> PlayerClaims:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            audience=PLAYER_JWT_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "aud", "jti"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Access token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("Invalid access token") from exc

    if payload.get("role") == "admin":
        raise AuthError("Admin token cannot be used for player endpoints")

    steam_id = payload.get("sub")
    app_id = payload.get("app_id")
    jti = payload.get("jti")
    iat = payload.get("iat")
    exp = payload.get("exp")

    if not isinstance(steam_id, str) or not steam_id:
        raise AuthError("Invalid token subject")
    if isinstance(app_id, bool) or not isinstance(app_id, int):
        raise AuthError("Invalid token app_id")
    if not isinstance(jti, str) or not jti:
        raise AuthError("Invalid token id")
    if not isinstance(iat, int) or not isinstance(exp, int):
        raise AuthError("Invalid token timestamps")

    return PlayerClaims(
        steam_id=steam_id,
        app_id=app_id,
        jti=jti,
        issued_at=datetime.fromtimestamp(iat, tz=UTC),
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
    )


def create_admin_access_token(
    username: str,
    settings: Settings,
    *,
    credentials_version: int = 0,
) -> tuple[str, int]:
    now = datetime.now(tz=UTC)
    expires_at = now + timedelta(seconds=settings.admin_jwt_expire_seconds)
    payload = {
        "sub": username,
        "role": "admin",
        "aud": ADMIN_JWT_AUDIENCE,
        "cv": credentials_version,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.admin_session_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return token, settings.admin_jwt_expire_seconds


def decode_admin_access_token(
    token: str,
    settings: Settings,
    *,
    expected_credentials_version: int = 0,
) -> AdminClaims:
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
    cv = payload.get("cv", 0)

    if role != "admin":
        raise AuthError("Invalid admin token role")
    if not isinstance(username, str) or not secrets.compare_digest(
        username, settings.admin_username
    ):
        raise AuthError("Invalid admin token subject")
    if isinstance(cv, bool) or not isinstance(cv, int) or cv != expected_credentials_version:
        raise AuthError("Admin credentials have been rotated")
    if not isinstance(iat, int) or not isinstance(exp, int):
        raise AuthError("Invalid admin token timestamps")

    return AdminClaims(
        username=username,
        issued_at=datetime.fromtimestamp(iat, tz=UTC),
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
    )
