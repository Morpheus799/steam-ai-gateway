from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from steam_ai_gateway.schemas.common import StrictRequestModel

ProviderProtocolLiteral = Literal["openai", "anthropic", "gemini"]
BanTypeLiteral = Literal["temporary", "permanent"]
PlayerSortField = Literal["created_at", "last_login_at", "total_cost_usd", "total_requests"]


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


class PluginUploadResponse(BaseModel):
    filename: str
    size_bytes: int
    overwritten: bool
    added: list[str]
    updated: list[str]
    removed: list[str]
    unchanged: list[str]
    synced_configs: int


# --- Provider Channels ---


class ProviderChannelResponse(BaseModel):
    id: int
    name: str
    model_alias: str
    provider_protocol: str
    upstream_model: str
    api_base: str | None
    api_key_masked: str
    priority: int
    weight: int
    rpm_limit: int | None
    tpm_limit: int | None
    timeout_seconds: float
    input_price_per_1m_usd: Decimal
    output_price_per_1m_usd: Decimal
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ProviderChannelListResponse(BaseModel):
    items: list[ProviderChannelResponse]
    model_aliases: list[str]


class ProviderChannelCreateRequest(StrictRequestModel):
    name: str = Field(min_length=1, max_length=128)
    model_alias: str = Field(min_length=1, max_length=128)
    provider_protocol: ProviderProtocolLiteral = "openai"
    upstream_model: str = Field(min_length=1, max_length=128)
    api_base: str | None = Field(default=None, max_length=255)
    api_key: str = Field(min_length=1, max_length=255)
    priority: int = Field(default=0)
    weight: int = Field(default=1, ge=1)
    rpm_limit: int | None = Field(default=None, ge=1)
    tpm_limit: int | None = Field(default=None, ge=1)
    timeout_seconds: float = Field(default=30.0, gt=0)
    input_price_per_1m_usd: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    output_price_per_1m_usd: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    is_active: bool = True


class ProviderChannelUpdateRequest(StrictRequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    model_alias: str | None = Field(default=None, min_length=1, max_length=128)
    provider_protocol: ProviderProtocolLiteral | None = None
    upstream_model: str | None = Field(default=None, min_length=1, max_length=128)
    api_base: str | None = Field(default=None, max_length=255)
    api_key: str | None = Field(default=None, max_length=255)
    priority: int | None = Field(default=None)
    weight: int | None = Field(default=None, ge=1)
    rpm_limit: int | None = Field(default=None, ge=1)
    tpm_limit: int | None = Field(default=None, ge=1)
    timeout_seconds: float | None = Field(default=None, gt=0)
    input_price_per_1m_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    output_price_per_1m_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    is_active: bool | None = None


class ProviderChannelDeleteResponse(BaseModel):
    deleted: bool = True
    id: int


class ProviderChannelTestResponse(BaseModel):
    channel_id: int
    channel_name: str
    ok: bool
    latency_ms: int
    status_code: int | None = None
    preview: str = ""
    error: str | None = None


# --- Plugins & LLM Slot Bindings ---


class PluginBindingItemResponse(BaseModel):
    id: int
    plugin_config_id: int
    slot_name: str
    model_alias: str
    temperature: float
    max_tokens: int
    response_schema: dict[str, Any] | None
    rpm_limit: int | None
    tpm_limit: int | None
    max_input_chars: int | None
    risk_config: dict[str, Any] | None
    is_active: bool
    slot_description: str
    supports_stream: bool
    supports_image: bool
    supports_audio: bool
    default_reasoning_effort: (
        Literal["none", "minimal", "low", "medium", "high", "xhigh", "max", "auto"] | None
    ) = None
    context_mode: Literal["none", "server_session", "encrypted_client"] = "none"
    anti_rollback: bool = False
    max_context_bytes: int | None = None
    max_history_turns: int | None = None
    declared_in_manifest: bool
    created_at: datetime
    updated_at: datetime


class PluginConfigItemResponse(BaseModel):
    id: int
    app_id: int
    plugin_name: str
    display_name: str
    version: str
    author: str
    description: str
    max_input_chars: int
    max_llm_calls_per_request: int
    plugin_settings: dict[str, Any] | None
    max_history_turns: int
    max_total_turns: int
    session_idle_ttl_seconds: int
    session_max_lifetime_seconds: int
    max_concurrent_sessions: int
    is_active: bool
    loaded: bool
    package_format: Literal["py", "zip"] | None
    source_filename: str | None
    has_icon: bool
    icon_etag: str | None
    file_hash: str | None
    llm_bindings: list[PluginBindingItemResponse]
    created_at: datetime
    updated_at: datetime


class PluginDeleteResponse(BaseModel):
    deleted_config_ids: list[int]
    plugin_name: str
    file_deleted: bool
    deleted_filename: str | None = None


class PluginInventorySummary(BaseModel):
    total_configs: int
    active_configs: int
    loaded_plugins: int
    zip_plugins: int
    py_plugins: int


class PluginListResponse(BaseModel):
    items: list[PluginConfigItemResponse]
    available_model_aliases: list[str]
    summary: PluginInventorySummary


class PluginConfigUpdateRequest(StrictRequestModel):
    is_active: bool | None = None
    max_input_chars: int | None = Field(default=None, ge=1)
    max_llm_calls_per_request: int | None = Field(default=None, ge=1)
    max_history_turns: int | None = Field(default=None, ge=1)
    max_total_turns: int | None = Field(default=None, ge=1)
    session_idle_ttl_seconds: int | None = Field(default=None, ge=60)
    session_max_lifetime_seconds: int | None = Field(default=None, ge=60)
    max_concurrent_sessions: int | None = Field(default=None, ge=1)
    plugin_settings: dict[str, Any] | None = None


class PluginBindingUpdateRequest(StrictRequestModel):
    model_alias: str | None = Field(default=None, max_length=128)
    temperature: float | None = Field(default=None, ge=0.0)
    max_tokens: int | None = Field(default=None, ge=1)
    response_schema: dict[str, Any] | None = None
    rpm_limit: int | None = Field(default=None, ge=1)
    tpm_limit: int | None = Field(default=None, ge=1)
    max_input_chars: int | None = Field(default=None, ge=1)
    risk_config: dict[str, Any] | None = None
    is_active: bool | None = None


# --- Players & Bans ---


class PlayerItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    app_id: int
    steam_id: str
    is_mock_player: bool = False
    steam_persona_name: str | None = None
    steam_avatar_url: str | None = None
    steam_profile_url: str | None = None
    total_requests: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cost_usd: Decimal
    quota_limit_usd: Decimal | None
    last_login_at: datetime | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class PaginatedPlayersResponse(BaseModel):
    items: list[PlayerItemResponse]
    total: int
    page: int
    page_size: int


class PlayerUpdateRequest(StrictRequestModel):
    quota_limit_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    is_active: bool | None = None


class PlayerBanItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    app_id: int
    steam_id: str
    ban_type: str
    reason: str
    operator: str
    expire_at: datetime | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class PaginatedBansResponse(BaseModel):
    items: list[PlayerBanItemResponse]
    total: int
    page: int
    page_size: int


class PlayerBanCreateRequest(StrictRequestModel):
    app_id: int = Field(ge=1)
    steam_id: str = Field(min_length=1, max_length=32)
    ban_type: BanTypeLiteral = "temporary"
    duration_seconds: int | None = Field(default=None, ge=60)
    reason: str = Field(min_length=1, max_length=500)


class PlayerBanUnbanResponse(BaseModel):
    ban_id: int
    app_id: int
    steam_id: str
    deactivated_count: int


# --- Usage & Audit Logs ---


class UsageLogItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    request_id: str
    app_id: int
    steam_id: str
    plugin_name: str
    slot_name: str
    model_alias: str
    channel_name: str | None
    status: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    latency_ms: int
    ttft_ms: int | None
    created_at: datetime


class PaginatedUsageLogsResponse(BaseModel):
    items: list[UsageLogItemResponse]
    total: int
    page: int
    page_size: int


class AuditLogItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    app_id: int
    request_id: str
    steam_id: str
    plugin_name: str
    event_type: str
    matched_rule: str | None
    player_input: str | None
    model_output: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    created_at: datetime


class PaginatedAuditLogsResponse(BaseModel):
    items: list[AuditLogItemResponse]
    total: int
    page: int
    page_size: int


class RequestTraceResponse(BaseModel):
    request_id: str
    usage_logs: list[UsageLogItemResponse]
    audit_logs: list[AuditLogItemResponse]


# --- System Settings & Admin Credentials ---


class EditableSystemSettings(BaseModel):
    steam_api_base_url: str
    steam_web_api_key_masked: str
    has_steam_web_api_key: bool
    steam_api_timeout_seconds: float
    jwt_expire_seconds: int
    admin_jwt_expire_seconds: int
    rate_limit_rpm_default: int
    rate_limit_tpm_default: int
    cooldown_strike_threshold: int
    cooldown_duration_seconds: int
    audit_sample_rate: float
    max_images_per_request: int
    max_image_bytes: int
    max_audios_per_request: int
    max_audio_bytes: int
    admin_login_max_failures: int
    admin_login_fail_window_seconds: int
    admin_login_lockout_seconds: int
    auth_ip_rpm_limit: int
    default_max_context_bytes: int
    default_max_context_history_turns: int


class AdminAccountStatus(BaseModel):
    username: str
    has_password_override: bool
    credentials_version: int


class ReadonlyRuntimeInfo(BaseModel):
    app_name: str
    app_env: str
    debug: bool
    log_level: str
    db_dialect: str
    redis_mode: str
    auth_mock_mode: bool
    auth_mock_allowed_steam_ids_count: int
    llm_mock_mode: bool
    plugins_dir: str
    ui_base_path: str
    sqladmin_base_path: str
    outbound_proxy_configured: bool
    trusted_proxy_ips: list[str]


class SystemSettingsResponse(BaseModel):
    editable: EditableSystemSettings
    overridden_keys: list[str]
    admin_account: AdminAccountStatus
    readonly: ReadonlyRuntimeInfo


class SystemSettingsUpdateRequest(StrictRequestModel):
    steam_api_base_url: str | None = Field(default=None, min_length=1, max_length=255)
    steam_web_api_key: str | None = Field(default=None, max_length=255)
    clear_steam_web_api_key: bool = False
    steam_api_timeout_seconds: float | None = Field(default=None, gt=0)
    jwt_expire_seconds: int | None = Field(default=None, ge=60, le=86400)
    admin_jwt_expire_seconds: int | None = Field(default=None, ge=60, le=86400)
    rate_limit_rpm_default: int | None = Field(default=None, ge=1)
    rate_limit_tpm_default: int | None = Field(default=None, ge=100)
    cooldown_strike_threshold: int | None = Field(default=None, ge=1)
    cooldown_duration_seconds: int | None = Field(default=None, ge=10)
    audit_sample_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    max_images_per_request: int | None = Field(default=None, ge=1)
    max_image_bytes: int | None = Field(default=None, ge=1024)
    max_audios_per_request: int | None = Field(default=None, ge=1)
    max_audio_bytes: int | None = Field(default=None, ge=1024)
    admin_login_max_failures: int | None = Field(default=None, ge=1, le=100)
    admin_login_fail_window_seconds: int | None = Field(default=None, ge=30, le=86400)
    admin_login_lockout_seconds: int | None = Field(default=None, ge=30, le=86400)
    auth_ip_rpm_limit: int | None = Field(default=None, ge=1, le=10000)
    default_max_context_bytes: int | None = Field(default=None, ge=1024)
    default_max_context_history_turns: int | None = Field(default=None, ge=1)


class LockedIpItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ip: str
    ttl_seconds: int
    reason: str


class LockedIpListResponse(BaseModel):
    items: list[LockedIpItemResponse]


class UnlockIpResponse(BaseModel):
    ip: str
    unlocked: bool


class AdminCredentialsUpdateRequest(StrictRequestModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_username: str | None = Field(default=None, min_length=1, max_length=128)
    new_password: str | None = Field(default=None, min_length=8, max_length=256)


class AdminCredentialsUpdateResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    username: str
    credentials_version: int
