from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from steam_ai_gateway.schemas.common import StrictRequestModel


class SteamAuthRequest(StrictRequestModel):
    app_id: int = Field(ge=1)
    ticket: str = Field(min_length=1, max_length=4096)
    identity: str | None = Field(default=None, max_length=128)
    plugin_name: str | None = Field(default=None, min_length=1, max_length=64)


class SteamAuthResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    steam_id: str
    app_id: int


class CurrentPlayerResponse(BaseModel):
    steam_id: str
    app_id: int
    issued_at: datetime
    expires_at: datetime
