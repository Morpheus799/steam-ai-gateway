import hmac
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import AuthError, ForbiddenError, UpstreamError

logger = logging.getLogger(__name__)

MOCK_STEAM_ALLOWED_APP_ID = 480
STEAM_ID64_INDIVIDUAL_MIN = 76561197960265728
STEAM_ID64_INDIVIDUAL_MAX = 76561202255233023
STEAM_GET_PLAYER_SUMMARIES_BATCH_SIZE = 100


def is_mock_steam_id(steam_id: str, settings: Settings) -> bool:
    if not steam_id or not settings.auth_mock_allowed_steam_ids:
        return False
    return any(hmac.compare_digest(steam_id, item) for item in settings.auth_mock_allowed_steam_ids)


def is_valid_steam_id64(steam_id: str) -> bool:
    if len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit():
        return False
    numeric = int(steam_id)
    return STEAM_ID64_INDIVIDUAL_MIN <= numeric <= STEAM_ID64_INDIVIDUAL_MAX


def build_default_steam_profile_url(steam_id: str) -> str:
    return f"https://steamcommunity.com/profiles/{steam_id}"


def _sanitize_http_url(raw: object, *, allowed_hosts: frozenset[str] | None = None) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if allowed_hosts is not None and (parsed.hostname or "").lower() not in allowed_hosts:
        return None
    return cleaned


@dataclass(frozen=True, slots=True)
class SteamAuthResult:
    steam_id: str
    owner_steam_id: str
    vac_banned: bool
    publisher_banned: bool


@dataclass(frozen=True, slots=True)
class SteamPlayerProfile:
    steam_id: str
    persona_name: str | None = None
    avatar_url: str | None = None
    profile_url: str | None = None


class SteamClient:
    def __init__(self, http_client: httpx.AsyncClient, settings: Settings) -> None:
        self._http_client = http_client
        self._settings = settings

    async def authenticate_ticket(
        self,
        app_id: int,
        ticket: str,
        identity: str | None = None,
    ) -> SteamAuthResult:
        if self._settings.auth_mock_mode and ticket.startswith("mock:"):
            return self._authenticate_mock(app_id=app_id, ticket=ticket)

        api_key = self._settings.steam_web_api_key.get_secret_value()
        if not api_key:
            if self._settings.auth_mock_mode:
                raise AuthError("Mock mode requires ticket format 'mock:<steam_id>'")
            raise UpstreamError("Steam Web API key is not configured")

        base_url = self._settings.steam_api_base_url.rstrip("/")
        url = f"{base_url}/ISteamUserAuth/AuthenticateUserTicket/v1/"
        params: dict[str, str | int] = {
            "key": api_key,
            "appid": app_id,
            "ticket": ticket,
        }
        if identity:
            params["identity"] = identity

        try:
            response = await self._http_client.get(
                url,
                params=params,
                timeout=self._settings.steam_api_timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise UpstreamError("Failed to contact Steam authentication service") from exc

        if response.status_code != 200:
            raise UpstreamError("Steam authentication service returned non-200 status")

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Invalid JSON from Steam authentication service") from exc

        response_body = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(response_body, dict):
            raise UpstreamError("Unexpected payload from Steam authentication service")

        if "error" in response_body:
            raise AuthError("Invalid Steam auth ticket")

        result_params = response_body.get("params")
        if not isinstance(result_params, dict) or result_params.get("result") != "OK":
            raise AuthError("Steam ticket authentication failed")

        steam_id = result_params.get("steamid")
        owner_steam_id = result_params.get("ownersteamid")
        if not isinstance(steam_id, str) or not steam_id:
            raise UpstreamError("Missing steamid in Steam response")
        if not isinstance(owner_steam_id, str) or not owner_steam_id:
            owner_steam_id = steam_id

        vac_banned = bool(result_params.get("vacbanned", False))
        publisher_banned = bool(result_params.get("publisherbanned", False))
        if publisher_banned:
            raise ForbiddenError("Player is publisher banned")

        return SteamAuthResult(
            steam_id=steam_id,
            owner_steam_id=owner_steam_id,
            vac_banned=vac_banned,
            publisher_banned=publisher_banned,
        )

    def _authenticate_mock(self, *, app_id: int, ticket: str) -> SteamAuthResult:
        if app_id != MOCK_STEAM_ALLOWED_APP_ID:
            raise ForbiddenError(
                f"Mock Steam authentication is only allowed for AppID {MOCK_STEAM_ALLOWED_APP_ID}"
            )
        prefix = "mock:"
        if not ticket.startswith(prefix):
            raise AuthError("Mock mode requires ticket format 'mock:<steam_id>'")
        steam_id = ticket[len(prefix) :].strip()
        if not steam_id or len(steam_id) > 32:
            raise AuthError("Invalid Steam auth ticket")
        allowed_ids = self._settings.auth_mock_allowed_steam_ids
        if allowed_ids and not any(hmac.compare_digest(steam_id, item) for item in allowed_ids):
            raise AuthError("Invalid Steam auth ticket")
        return SteamAuthResult(
            steam_id=steam_id,
            owner_steam_id=steam_id,
            vac_banned=False,
            publisher_banned=False,
        )

    async def get_player_summaries(
        self,
        steam_ids: Sequence[str],
    ) -> dict[str, SteamPlayerProfile] | None:
        api_key = self._settings.steam_web_api_key.get_secret_value().strip()
        if not api_key:
            return None

        unique_ids = list(dict.fromkeys(sid for sid in steam_ids if is_valid_steam_id64(sid)))
        if not unique_ids:
            return {}

        base_url = self._settings.steam_api_base_url.rstrip("/")
        url = f"{base_url}/ISteamUser/GetPlayerSummaries/v2/"
        profiles: dict[str, SteamPlayerProfile] = {}

        for start in range(0, len(unique_ids), STEAM_GET_PLAYER_SUMMARIES_BATCH_SIZE):
            batch = unique_ids[start : start + STEAM_GET_PLAYER_SUMMARIES_BATCH_SIZE]
            try:
                response = await self._http_client.get(
                    url,
                    params={"key": api_key, "steamids": ",".join(batch)},
                    timeout=self._settings.steam_api_timeout_seconds,
                )
            except httpx.HTTPError as exc:
                logger.warning(
                    "Steam GetPlayerSummaries request failed: %s (batch_size=%d)",
                    type(exc).__name__,
                    len(batch),
                )
                return None

            if response.status_code != 200:
                logger.warning(
                    "Steam GetPlayerSummaries returned status %d (batch_size=%d)",
                    response.status_code,
                    len(batch),
                )
                return None

            try:
                payload = response.json()
            except ValueError:
                logger.warning("Steam GetPlayerSummaries returned invalid JSON")
                return None

            response_body = payload.get("response") if isinstance(payload, dict) else None
            raw_players = response_body.get("players") if isinstance(response_body, dict) else None
            if not isinstance(raw_players, list):
                logger.warning("Steam GetPlayerSummaries returned unexpected payload structure")
                return None

            for entry in raw_players:
                if not isinstance(entry, dict):
                    continue
                sid = entry.get("steamid")
                if not isinstance(sid, str) or not is_valid_steam_id64(sid):
                    continue
                raw_name = entry.get("personaname")
                persona_name = (
                    raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
                )
                avatar_url = (
                    _sanitize_http_url(entry.get("avatarmedium"))
                    or _sanitize_http_url(entry.get("avatarfull"))
                    or _sanitize_http_url(entry.get("avatar"))
                )
                profile_url = _sanitize_http_url(
                    entry.get("profileurl"),
                    allowed_hosts=frozenset({"steamcommunity.com", "www.steamcommunity.com"}),
                ) or build_default_steam_profile_url(sid)
                profiles[sid] = SteamPlayerProfile(
                    steam_id=sid,
                    persona_name=persona_name,
                    avatar_url=avatar_url,
                    profile_url=profile_url,
                )

        return profiles
