import hmac
from dataclasses import dataclass

import httpx

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import AuthError, ForbiddenError, UpstreamError


@dataclass(frozen=True, slots=True)
class SteamAuthResult:
    steam_id: str
    owner_steam_id: str
    vac_banned: bool
    publisher_banned: bool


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
        if self._settings.auth_mock_mode:
            return self._authenticate_mock(ticket)

        api_key = self._settings.steam_web_api_key.get_secret_value()
        if not api_key:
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

    def _authenticate_mock(self, ticket: str) -> SteamAuthResult:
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
