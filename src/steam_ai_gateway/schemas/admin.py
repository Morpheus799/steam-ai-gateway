from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from steam_ai_gateway.schemas.common import StrictRequestModel


class AdminLoginRequest(StrictRequestModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class AdminLoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    username: str


class CurrentAdminResponse(BaseModel):
    username: str
    issued_at: datetime
    expires_at: datetime


class StatsOverviewResponse(BaseModel):
    total_requests: int
    success_requests: int
    failed_requests: int
    success_rate: float
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_cost_usd: Decimal
    avg_latency_ms: float
    avg_ttft_ms: float | None
    active_players: int


class StatsTimeBucket(BaseModel):
    bucket: str
    total_requests: int
    success_requests: int
    failed_requests: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_cost_usd: Decimal
    avg_latency_ms: float


class StatsTimeseriesResponse(BaseModel):
    granularity: Literal["hour", "day"]
    items: list[StatsTimeBucket]


class StatsBreakdownItem(BaseModel):
    key: str
    total_requests: int
    success_requests: int
    failed_requests: int
    success_rate: float
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_cost_usd: Decimal
    avg_latency_ms: float
    avg_ttft_ms: float | None


class StatsBreakdownResponse(BaseModel):
    group_by: Literal["app_id", "steam_id", "plugin_name", "slot_name", "model_alias"]
    sort_by: Literal["cost", "requests", "tokens"]
    items: list[StatsBreakdownItem]


class PluginRescanResponse(BaseModel):
    added: list[str]
    updated: list[str]
    removed: list[str]
    unchanged: list[str]
    synced_configs: int
