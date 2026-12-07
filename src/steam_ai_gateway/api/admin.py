from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from sqlalchemy import ColumnElement, desc, func, or_, select
from sqlalchemy.exc import IntegrityError

from steam_ai_gateway.admin.views import mask_secret
from steam_ai_gateway.api.deps import CurrentAdmin, DbSession
from steam_ai_gateway.core.exceptions import AuthError, GatewayError, NotFoundError
from steam_ai_gateway.core.security import create_admin_access_token
from steam_ai_gateway.models.player import Player
from steam_ai_gateway.models.plugin_config import PluginConfig, PluginLLMBinding
from steam_ai_gateway.models.provider import ProviderChannel, UsageLog
from steam_ai_gateway.models.risk import AuditLog, PlayerBan
from steam_ai_gateway.plugins_core.contracts import LLMSlotSpec, PluginManifest
from steam_ai_gateway.plugins_core.registry import PluginRegistry
from steam_ai_gateway.repositories.plugin import PluginConfigRepository
from steam_ai_gateway.repositories.provider import ProviderChannelRepository
from steam_ai_gateway.repositories.stats import (
    Granularity,
    GroupByField,
    SortByField,
    StatsFilter,
    StatsRepository,
    to_utc,
)
from steam_ai_gateway.schemas.admin import (
    AdminAccountStatus,
    AdminCredentialsUpdateRequest,
    AdminCredentialsUpdateResponse,
    AdminLoginRequest,
    AdminLoginResponse,
    AuditLogItemResponse,
    CurrentAdminResponse,
    EditableSystemSettings,
    LockedIpItemResponse,
    LockedIpListResponse,
    PaginatedAuditLogsResponse,
    PaginatedBansResponse,
    PaginatedPlayersResponse,
    PaginatedUsageLogsResponse,
    PlayerBanCreateRequest,
    PlayerBanItemResponse,
    PlayerBanUnbanResponse,
    PlayerItemResponse,
    PlayerSortField,
    PlayerUpdateRequest,
    PluginBindingItemResponse,
    PluginBindingUpdateRequest,
    PluginConfigItemResponse,
    PluginConfigUpdateRequest,
    PluginDeleteResponse,
    PluginInventorySummary,
    PluginListResponse,
    PluginRescanResponse,
    PluginUploadResponse,
    ProviderChannelCreateRequest,
    ProviderChannelDeleteResponse,
    ProviderChannelListResponse,
    ProviderChannelResponse,
    ProviderChannelTestResponse,
    ProviderChannelUpdateRequest,
    ReadonlyRuntimeInfo,
    RequestTraceResponse,
    StatsBreakdownResponse,
    StatsOverviewResponse,
    StatsTimeseriesResponse,
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    UnlockIpResponse,
    UsageLogItemResponse,
)
from steam_ai_gateway.services.ban import BanService
from steam_ai_gateway.services.ip_guard import IpGuardService, extract_client_ip
from steam_ai_gateway.services.settings_store import (
    RuntimeSettingsService,
    verify_current_admin_credentials,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])

MAX_PLUGIN_UPLOAD_BYTES = 20 * 1024 * 1024
_PLUGIN_UPLOAD_CHUNK_SIZE = 65_536
_FORBIDDEN_FILENAME_CHARS = frozenset({"/", "\\", "\x00", "\r", "\n", '"', "'", ";"})


def _validate_plugin_upload_filename(raw_filename: str | None) -> str:
    if not raw_filename or not raw_filename.strip():
        raise GatewayError(
            status_code=400,
            code="INVALID_PLUGIN_FILENAME",
            message="Uploaded file must have a non-empty filename",
        )
    filename = raw_filename.strip()
    if any(ch in _FORBIDDEN_FILENAME_CHARS for ch in filename) or ".." in filename:
        raise GatewayError(
            status_code=400,
            code="UNSAFE_PLUGIN_FILENAME",
            message=f"Unsafe plugin filename '{filename}'",
        )
    if Path(filename).name != filename or filename.startswith((".", "_")):
        raise GatewayError(
            status_code=400,
            code="UNSAFE_PLUGIN_FILENAME",
            message="Plugin filename must be a single filename not starting with '.' or '_'",
        )
    suffix = Path(filename).suffix.lower()
    if suffix not in (".py", ".zip"):
        raise GatewayError(
            status_code=400,
            code="UNSUPPORTED_PLUGIN_FORMAT",
            message="Only .py and .zip plugin files are supported",
        )
    if not Path(filename).stem:
        raise GatewayError(
            status_code=400,
            code="INVALID_PLUGIN_FILENAME",
            message="Plugin filename stem must not be empty",
        )
    return filename


async def _read_plugin_upload_bytes(upload: UploadFile) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_PLUGIN_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_PLUGIN_UPLOAD_BYTES:
            raise GatewayError(
                status_code=413,
                code="PLUGIN_FILE_TOO_LARGE",
                message=f"Plugin file exceeds max allowed size of {MAX_PLUGIN_UPLOAD_BYTES} bytes",
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise GatewayError(
            status_code=400,
            code="EMPTY_PLUGIN_FILE",
            message="Uploaded plugin file must not be empty",
        )
    return raw


def _build_attachment_disposition(filename: str) -> str:
    ascii_fallback = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in ('"', "\\", ";") else "_" for ch in filename
    )
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def _build_stats_filter(
    *,
    start_at: datetime | None,
    end_at: datetime | None,
    app_id: int | None,
    steam_id: str | None,
    plugin_name: str | None,
    slot_name: str | None,
    model_alias: str | None,
) -> StatsFilter:
    if start_at is not None and end_at is not None and to_utc(start_at) > to_utc(end_at):
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="start_at must be less than or equal to end_at",
        )
    return StatsFilter(
        start_at=start_at,
        end_at=end_at,
        app_id=app_id,
        steam_id=steam_id,
        plugin_name=plugin_name,
        slot_name=slot_name,
        model_alias=model_alias,
    )


def _normalize_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _serialize_channel(ch: ProviderChannel) -> ProviderChannelResponse:
    return ProviderChannelResponse(
        id=ch.id,
        name=ch.name,
        model_alias=ch.model_alias,
        provider_protocol=ch.provider_protocol,
        upstream_model=ch.upstream_model,
        api_base=ch.api_base,
        api_key_masked=mask_secret(ch.api_key),
        priority=ch.priority,
        weight=ch.weight,
        rpm_limit=ch.rpm_limit,
        tpm_limit=ch.tpm_limit,
        timeout_seconds=ch.timeout_seconds,
        input_price_per_1m_usd=ch.input_price_per_1m_usd,
        output_price_per_1m_usd=ch.output_price_per_1m_usd,
        is_active=ch.is_active,
        created_at=ch.created_at,
        updated_at=ch.updated_at,
    )


def _serialize_binding(
    binding: PluginLLMBinding,
    slot_map: dict[str, LLMSlotSpec],
) -> PluginBindingItemResponse:
    spec = slot_map.get(binding.slot_name)
    return PluginBindingItemResponse(
        id=binding.id,
        plugin_config_id=binding.plugin_config_id,
        slot_name=binding.slot_name,
        model_alias=binding.model_alias,
        temperature=binding.temperature,
        max_tokens=binding.max_tokens,
        response_schema=binding.response_schema,
        rpm_limit=binding.rpm_limit,
        tpm_limit=binding.tpm_limit,
        max_input_chars=binding.max_input_chars,
        risk_config=binding.risk_config,
        is_active=binding.is_active,
        slot_description=spec.description if spec is not None else "",
        supports_stream=spec.supports_stream if spec is not None else False,
        supports_image=spec.supports_image if spec is not None else False,
        supports_audio=spec.supports_audio if spec is not None else False,
        declared_in_manifest=spec is not None,
        created_at=binding.created_at,
        updated_at=binding.updated_at,
    )


def _serialize_plugin_config(
    config: PluginConfig,
    registry: PluginRegistry,
    manifest_map: dict[str, PluginManifest],
) -> PluginConfigItemResponse:
    manifest = manifest_map.get(config.plugin_name)
    slot_map = {spec.slot: spec for spec in manifest.llm_slots} if manifest is not None else {}
    icon = registry.get_icon(config.plugin_name)
    file_path = registry.get_file_path(config.plugin_name)
    bindings = sorted(config.llm_bindings, key=lambda b: (b.slot_name, b.id))
    return PluginConfigItemResponse(
        id=config.id,
        app_id=config.app_id,
        plugin_name=config.plugin_name,
        display_name=config.display_name,
        version=config.version,
        author=config.author,
        description=config.description,
        max_input_chars=config.max_input_chars,
        max_llm_calls_per_request=config.max_llm_calls_per_request,
        plugin_settings=config.plugin_settings,
        context_mode=config.context_mode,
        max_history_turns=config.max_history_turns,
        max_total_turns=config.max_total_turns,
        session_idle_ttl_seconds=config.session_idle_ttl_seconds,
        session_max_lifetime_seconds=config.session_max_lifetime_seconds,
        max_concurrent_sessions=config.max_concurrent_sessions,
        is_active=config.is_active,
        loaded=manifest is not None,
        package_format=registry.get_package_format(config.plugin_name),
        source_filename=file_path.name if file_path is not None else None,
        has_icon=icon is not None,
        icon_etag=icon.sha256 if icon is not None else None,
        file_hash=registry.get_file_hash(config.plugin_name),
        llm_bindings=[_serialize_binding(b, slot_map) for b in bindings],
        created_at=config.created_at,
        updated_at=config.updated_at,
    )


def _serialize_player(player: Player) -> PlayerItemResponse:
    return PlayerItemResponse(
        id=player.id,
        app_id=player.app_id,
        steam_id=player.steam_id,
        total_requests=player.total_requests,
        total_prompt_tokens=player.total_prompt_tokens,
        total_completion_tokens=player.total_completion_tokens,
        total_cost_usd=player.total_cost_usd,
        quota_limit_usd=player.quota_limit_usd,
        last_login_at=player.last_login_at,
        is_active=player.is_active,
        created_at=player.created_at,
        updated_at=player.updated_at,
    )


def _serialize_ban(ban: PlayerBan) -> PlayerBanItemResponse:
    return PlayerBanItemResponse(
        id=ban.id,
        app_id=ban.app_id,
        steam_id=ban.steam_id,
        ban_type=ban.ban_type,
        reason=ban.reason,
        operator=ban.operator,
        expire_at=ban.expire_at,
        is_active=ban.is_active,
        created_at=ban.created_at,
        updated_at=ban.updated_at,
    )


def _serialize_usage_log(log: UsageLog) -> UsageLogItemResponse:
    return UsageLogItemResponse(
        id=log.id,
        request_id=log.request_id,
        app_id=log.app_id,
        steam_id=log.steam_id,
        plugin_name=log.plugin_name,
        slot_name=log.slot_name,
        model_alias=log.model_alias,
        channel_name=log.channel_name,
        status=log.status,
        prompt_tokens=log.prompt_tokens,
        completion_tokens=log.completion_tokens,
        cost_usd=log.cost_usd,
        latency_ms=log.latency_ms,
        ttft_ms=log.ttft_ms,
        created_at=log.created_at,
    )


def _serialize_audit_log(log: AuditLog) -> AuditLogItemResponse:
    return AuditLogItemResponse(
        id=log.id,
        app_id=log.app_id,
        request_id=log.request_id,
        steam_id=log.steam_id,
        plugin_name=log.plugin_name,
        event_type=log.event_type,
        matched_rule=log.matched_rule,
        player_input=log.player_input,
        model_output=log.model_output,
        prompt_tokens=log.prompt_tokens,
        completion_tokens=log.completion_tokens,
        created_at=log.created_at,
    )


async def _reload_router_channels(request: Request, session: DbSession) -> None:
    active_channels = await ProviderChannelRepository(session).list_active()
    request.app.state.llm_router.reload_channels(active_channels)


# --- Admin Auth ---


@router.post("/auth/login", response_model=AdminLoginResponse)
async def admin_login(
    payload: AdminLoginRequest,
    request: Request,
) -> AdminLoginResponse:
    settings = request.app.state.settings
    client_ip = extract_client_ip(request, settings)
    guard = IpGuardService(request.app.state.redis_client, settings)
    await guard.ensure_admin_login_allowed(client_ip)

    if not verify_current_admin_credentials(request.app, payload.username, payload.password):
        await guard.record_admin_login_failure(client_ip)
        raise AuthError("Invalid admin credentials")

    await guard.clear_admin_login_failures(client_ip)
    cv = int(getattr(request.app.state, "admin_credentials_version", 0))
    access_token, expires_in = create_admin_access_token(
        username=settings.admin_username,
        settings=settings,
        credentials_version=cv,
    )
    return AdminLoginResponse(
        access_token=access_token,
        expires_in=expires_in,
        username=settings.admin_username,
    )


@router.get("/auth/me", response_model=CurrentAdminResponse)
async def get_admin_me(
    current_admin: CurrentAdmin,
) -> CurrentAdminResponse:
    return CurrentAdminResponse(
        username=current_admin.username,
        issued_at=current_admin.issued_at,
        expires_at=current_admin.expires_at,
    )


# --- Dashboard Stats ---


@router.get("/stats/overview", response_model=StatsOverviewResponse)
async def get_stats_overview(
    _admin: CurrentAdmin,
    session: DbSession,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    steam_id: str | None = None,
    plugin_name: str | None = None,
    slot_name: str | None = None,
    model_alias: str | None = None,
) -> StatsOverviewResponse:
    filters = _build_stats_filter(
        start_at=start_at,
        end_at=end_at,
        app_id=app_id,
        steam_id=steam_id,
        plugin_name=plugin_name,
        slot_name=slot_name,
        model_alias=model_alias,
    )
    return await StatsRepository(session).get_overview(filters)


@router.get("/stats/timeseries", response_model=StatsTimeseriesResponse)
async def get_stats_timeseries(
    _admin: CurrentAdmin,
    session: DbSession,
    granularity: Granularity = "hour",
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    steam_id: str | None = None,
    plugin_name: str | None = None,
    slot_name: str | None = None,
    model_alias: str | None = None,
) -> StatsTimeseriesResponse:
    filters = _build_stats_filter(
        start_at=start_at,
        end_at=end_at,
        app_id=app_id,
        steam_id=steam_id,
        plugin_name=plugin_name,
        slot_name=slot_name,
        model_alias=model_alias,
    )
    items = await StatsRepository(session).get_timeseries(filters, granularity=granularity)
    return StatsTimeseriesResponse(granularity=granularity, items=items)


@router.get("/stats/breakdown", response_model=StatsBreakdownResponse)
async def get_stats_breakdown(
    _admin: CurrentAdmin,
    session: DbSession,
    group_by: GroupByField = "plugin_name",
    sort_by: SortByField = "cost",
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    steam_id: str | None = None,
    plugin_name: str | None = None,
    slot_name: str | None = None,
    model_alias: str | None = None,
) -> StatsBreakdownResponse:
    filters = _build_stats_filter(
        start_at=start_at,
        end_at=end_at,
        app_id=app_id,
        steam_id=steam_id,
        plugin_name=plugin_name,
        slot_name=slot_name,
        model_alias=model_alias,
    )
    items = await StatsRepository(session).get_breakdown(
        filters,
        group_by=group_by,
        sort_by=sort_by,
        limit=limit,
    )
    return StatsBreakdownResponse(group_by=group_by, sort_by=sort_by, items=items)


# --- Provider Channels CRUD ---


@router.get("/channels", response_model=ProviderChannelListResponse)
async def list_channels(
    _admin: CurrentAdmin,
    session: DbSession,
    model_alias: str | None = None,
    provider_protocol: str | None = None,
    is_active: bool | None = None,
    q: str | None = None,
) -> ProviderChannelListResponse:
    conditions: list[ColumnElement[bool]] = []
    if model_alias:
        conditions.append(ProviderChannel.model_alias == model_alias.strip())
    if provider_protocol:
        conditions.append(ProviderChannel.provider_protocol == provider_protocol.strip().lower())
    if is_active is not None:
        conditions.append(ProviderChannel.is_active.is_(is_active))
    if q and q.strip():
        needle = f"%{q.strip()}%"
        conditions.append(
            or_(
                ProviderChannel.name.ilike(needle),
                ProviderChannel.model_alias.ilike(needle),
                ProviderChannel.upstream_model.ilike(needle),
            )
        )

    stmt = (
        select(ProviderChannel)
        .where(*conditions)
        .order_by(
            ProviderChannel.model_alias.asc(),
            ProviderChannel.priority.asc(),
            ProviderChannel.id.asc(),
        )
    )
    channels = list((await session.execute(stmt)).scalars().all())
    aliases_stmt = (
        select(ProviderChannel.model_alias).distinct().order_by(ProviderChannel.model_alias.asc())
    )
    aliases = [str(val) for val in (await session.execute(aliases_stmt)).scalars().all()]
    return ProviderChannelListResponse(
        items=[_serialize_channel(ch) for ch in channels],
        model_aliases=aliases,
    )


@router.post("/channels", response_model=ProviderChannelResponse, status_code=201)
async def create_channel(
    payload: ProviderChannelCreateRequest,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> ProviderChannelResponse:
    api_key = payload.api_key.strip()
    if not api_key:
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="api_key must not be empty",
        )
    channel = ProviderChannel(
        name=payload.name.strip(),
        model_alias=payload.model_alias.strip(),
        provider_protocol=payload.provider_protocol,
        upstream_model=payload.upstream_model.strip(),
        api_base=_normalize_optional_str(payload.api_base),
        api_key=api_key,
        priority=payload.priority,
        weight=payload.weight,
        rpm_limit=payload.rpm_limit,
        tpm_limit=payload.tpm_limit,
        timeout_seconds=payload.timeout_seconds,
        input_price_per_1m_usd=payload.input_price_per_1m_usd,
        output_price_per_1m_usd=payload.output_price_per_1m_usd,
        is_active=payload.is_active,
    )
    session.add(channel)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise GatewayError(
            status_code=409,
            code="CONFLICT",
            message=f"Provider channel name '{channel.name}' already exists",
        ) from exc

    await session.refresh(channel)
    await _reload_router_channels(request, session)
    return _serialize_channel(channel)


@router.patch("/channels/{channel_id}", response_model=ProviderChannelResponse)
async def update_channel(
    channel_id: int,
    payload: ProviderChannelUpdateRequest,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> ProviderChannelResponse:
    channel = await session.get(ProviderChannel, channel_id)
    if channel is None:
        raise NotFoundError(f"Provider channel {channel_id} not found")

    fields = payload.model_fields_set
    if "name" in fields and payload.name is not None:
        channel.name = payload.name.strip()
    if "model_alias" in fields and payload.model_alias is not None:
        channel.model_alias = payload.model_alias.strip()
    if "provider_protocol" in fields and payload.provider_protocol is not None:
        channel.provider_protocol = payload.provider_protocol
    if "upstream_model" in fields and payload.upstream_model is not None:
        channel.upstream_model = payload.upstream_model.strip()
    if "api_base" in fields:
        channel.api_base = _normalize_optional_str(payload.api_base)
    if "api_key" in fields and payload.api_key is not None and payload.api_key.strip():
        channel.api_key = payload.api_key.strip()
    if "priority" in fields and payload.priority is not None:
        channel.priority = payload.priority
    if "weight" in fields and payload.weight is not None:
        channel.weight = payload.weight
    if "rpm_limit" in fields:
        channel.rpm_limit = payload.rpm_limit
    if "tpm_limit" in fields:
        channel.tpm_limit = payload.tpm_limit
    if "timeout_seconds" in fields and payload.timeout_seconds is not None:
        channel.timeout_seconds = payload.timeout_seconds
    if "input_price_per_1m_usd" in fields and payload.input_price_per_1m_usd is not None:
        channel.input_price_per_1m_usd = payload.input_price_per_1m_usd
    if "output_price_per_1m_usd" in fields and payload.output_price_per_1m_usd is not None:
        channel.output_price_per_1m_usd = payload.output_price_per_1m_usd
    if "is_active" in fields and payload.is_active is not None:
        channel.is_active = payload.is_active

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise GatewayError(
            status_code=409,
            code="CONFLICT",
            message=f"Provider channel name '{channel.name}' already exists",
        ) from exc

    await session.refresh(channel)
    await _reload_router_channels(request, session)
    return _serialize_channel(channel)


@router.delete("/channels/{channel_id}", response_model=ProviderChannelDeleteResponse)
async def delete_channel(
    channel_id: int,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> ProviderChannelDeleteResponse:
    channel = await session.get(ProviderChannel, channel_id)
    if channel is None:
        raise NotFoundError(f"Provider channel {channel_id} not found")
    await session.delete(channel)
    await session.commit()
    await _reload_router_channels(request, session)
    return ProviderChannelDeleteResponse(deleted=True, id=channel_id)


@router.post("/channels/{channel_id}/test", response_model=ProviderChannelTestResponse)
async def test_channel(
    channel_id: int,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> ProviderChannelTestResponse:
    channel = await session.get(ProviderChannel, channel_id)
    if channel is None:
        raise NotFoundError(f"Provider channel {channel_id} not found")
    probe = await request.app.state.llm_router.probe_channel(channel)
    return ProviderChannelTestResponse(
        channel_id=channel.id,
        channel_name=channel.name,
        ok=probe.ok,
        latency_ms=probe.latency_ms,
        status_code=probe.status_code,
        preview=probe.preview,
        error=probe.error,
    )


# --- Plugins & Slot Bindings ---


@router.get("/plugins", response_model=PluginListResponse)
async def list_plugins(
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    is_active: bool | None = None,
    q: str | None = None,
) -> PluginListResponse:
    registry: PluginRegistry = request.app.state.plugin_registry
    manifests = registry.list_manifests()
    manifest_map = {m.name: m for m in manifests}

    all_configs_stmt = select(PluginConfig.id, PluginConfig.is_active)
    all_rows = (await session.execute(all_configs_stmt)).all()
    total_configs = len(all_rows)
    active_configs = sum(1 for row in all_rows if row.is_active)

    zip_plugins = sum(1 for m in manifests if registry.get_package_format(m.name) == "zip")
    py_plugins = sum(1 for m in manifests if registry.get_package_format(m.name) == "py")

    conditions: list[ColumnElement[bool]] = []
    if app_id is not None:
        conditions.append(PluginConfig.app_id == app_id)
    if is_active is not None:
        conditions.append(PluginConfig.is_active.is_(is_active))
    if q and q.strip():
        needle = f"%{q.strip()}%"
        conditions.append(
            or_(
                PluginConfig.plugin_name.ilike(needle),
                PluginConfig.display_name.ilike(needle),
                PluginConfig.description.ilike(needle),
            )
        )

    stmt = (
        select(PluginConfig)
        .where(*conditions)
        .order_by(PluginConfig.app_id.asc(), PluginConfig.plugin_name.asc())
    )
    configs = list((await session.execute(stmt)).scalars().all())

    aliases_stmt = (
        select(ProviderChannel.model_alias).distinct().order_by(ProviderChannel.model_alias.asc())
    )
    aliases = [str(val) for val in (await session.execute(aliases_stmt)).scalars().all()]

    return PluginListResponse(
        items=[_serialize_plugin_config(cfg, registry, manifest_map) for cfg in configs],
        available_model_aliases=aliases,
        summary=PluginInventorySummary(
            total_configs=total_configs,
            active_configs=active_configs,
            loaded_plugins=len(manifests),
            zip_plugins=zip_plugins,
            py_plugins=py_plugins,
        ),
    )


@router.patch("/plugins/{plugin_config_id}", response_model=PluginConfigItemResponse)
async def update_plugin_config(
    plugin_config_id: int,
    payload: PluginConfigUpdateRequest,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> PluginConfigItemResponse:
    config = await session.get(PluginConfig, plugin_config_id)
    if config is None:
        raise NotFoundError(f"Plugin config {plugin_config_id} not found")

    fields = payload.model_fields_set
    if "is_active" in fields and payload.is_active is not None:
        config.is_active = payload.is_active
    if "max_input_chars" in fields and payload.max_input_chars is not None:
        config.max_input_chars = payload.max_input_chars
    if "max_llm_calls_per_request" in fields and payload.max_llm_calls_per_request is not None:
        config.max_llm_calls_per_request = payload.max_llm_calls_per_request
    if "context_mode" in fields and payload.context_mode is not None:
        config.context_mode = payload.context_mode
    if "max_history_turns" in fields and payload.max_history_turns is not None:
        config.max_history_turns = payload.max_history_turns
    if "max_total_turns" in fields and payload.max_total_turns is not None:
        config.max_total_turns = payload.max_total_turns
    if "session_idle_ttl_seconds" in fields and payload.session_idle_ttl_seconds is not None:
        config.session_idle_ttl_seconds = payload.session_idle_ttl_seconds
    if (
        "session_max_lifetime_seconds" in fields
        and payload.session_max_lifetime_seconds is not None
    ):
        config.session_max_lifetime_seconds = payload.session_max_lifetime_seconds
    if "max_concurrent_sessions" in fields and payload.max_concurrent_sessions is not None:
        config.max_concurrent_sessions = payload.max_concurrent_sessions
    if "plugin_settings" in fields:
        config.plugin_settings = payload.plugin_settings

    await session.commit()
    await session.refresh(config)
    registry: PluginRegistry = request.app.state.plugin_registry
    manifest_map = {m.name: m for m in registry.list_manifests()}
    return _serialize_plugin_config(config, registry, manifest_map)


@router.patch(
    "/plugins/{plugin_config_id}/bindings/{binding_id}",
    response_model=PluginBindingItemResponse,
)
async def update_plugin_binding(
    plugin_config_id: int,
    binding_id: int,
    payload: PluginBindingUpdateRequest,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> PluginBindingItemResponse:
    config = await session.get(PluginConfig, plugin_config_id)
    if config is None:
        raise NotFoundError(f"Plugin config {plugin_config_id} not found")

    binding = await session.get(PluginLLMBinding, binding_id)
    if binding is None or binding.plugin_config_id != plugin_config_id:
        raise NotFoundError(f"Plugin binding {binding_id} not found")

    fields = payload.model_fields_set
    if "model_alias" in fields and payload.model_alias is not None:
        binding.model_alias = payload.model_alias.strip()
    if "temperature" in fields and payload.temperature is not None:
        binding.temperature = payload.temperature
    if "max_tokens" in fields and payload.max_tokens is not None:
        binding.max_tokens = payload.max_tokens
    if "response_schema" in fields:
        binding.response_schema = payload.response_schema
    if "rpm_limit" in fields:
        binding.rpm_limit = payload.rpm_limit
    if "tpm_limit" in fields:
        binding.tpm_limit = payload.tpm_limit
    if "max_input_chars" in fields:
        binding.max_input_chars = payload.max_input_chars
    if "risk_config" in fields:
        binding.risk_config = payload.risk_config
    if "is_active" in fields and payload.is_active is not None:
        binding.is_active = payload.is_active

    await session.commit()
    await session.refresh(binding)

    registry: PluginRegistry = request.app.state.plugin_registry
    manifest_map = {m.name: m for m in registry.list_manifests()}
    manifest = manifest_map.get(config.plugin_name)
    slot_map = {spec.slot: spec for spec in manifest.llm_slots} if manifest is not None else {}
    return _serialize_binding(binding, slot_map)


@router.delete("/plugins/{plugin_config_id}", response_model=PluginDeleteResponse)
async def delete_plugin(
    plugin_config_id: int,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
    delete_file: bool = False,
) -> PluginDeleteResponse:
    config = await session.get(PluginConfig, plugin_config_id)
    if config is None:
        raise NotFoundError(f"Plugin config {plugin_config_id} not found")

    plugin_name = config.plugin_name
    if not delete_file:
        await session.delete(config)
        await session.commit()
        return PluginDeleteResponse(
            deleted_config_ids=[plugin_config_id],
            plugin_name=plugin_name,
            file_deleted=False,
            deleted_filename=None,
        )

    registry: PluginRegistry = request.app.state.plugin_registry
    plugins_dir = Path(request.app.state.settings.plugins_dir).resolve()
    file_path = registry.get_file_path(plugin_name)
    file_deleted = False
    deleted_filename: str | None = None
    backup_bytes: bytes | None = None
    target_file: Path | None = None

    if file_path is not None:
        if file_path.is_symlink():
            raise GatewayError(
                status_code=400,
                code="UNSAFE_PLUGIN_PATH",
                message=f"Refusing to delete symlink plugin file '{file_path.name}'",
            )
        resolved_file = file_path.resolve()
        if resolved_file.parent != plugins_dir or resolved_file.suffix.lower() not in (
            ".py",
            ".zip",
        ):
            raise GatewayError(
                status_code=400,
                code="UNSAFE_PLUGIN_PATH",
                message=f"Plugin file '{resolved_file.name}' is outside plugins directory",
            )
        if resolved_file.is_file():
            target_file = resolved_file
            backup_bytes = resolved_file.read_bytes()
            resolved_file.unlink()
            file_deleted = True
            deleted_filename = resolved_file.name

    try:
        registry.reload_from_directory(plugins_dir)
    except Exception as exc:
        if target_file is not None and backup_bytes is not None and not target_file.exists():
            target_file.write_bytes(backup_bytes)
        raise GatewayError(
            status_code=400,
            code="PLUGIN_RELOAD_FAILED",
            message=f"Plugin reload failed after file deletion: {exc}",
        ) from exc

    stmt = select(PluginConfig).where(PluginConfig.plugin_name == plugin_name)
    configs = list((await session.execute(stmt)).scalars().all())
    deleted_ids = [cfg.id for cfg in configs]
    for cfg in configs:
        await session.delete(cfg)
    await session.commit()

    return PluginDeleteResponse(
        deleted_config_ids=deleted_ids,
        plugin_name=plugin_name,
        file_deleted=file_deleted,
        deleted_filename=deleted_filename,
    )


@router.post("/plugins/rescan", response_model=PluginRescanResponse)
async def rescan_plugins(
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> PluginRescanResponse:
    plugins_dir = Path(request.app.state.settings.plugins_dir)
    try:
        result = request.app.state.plugin_registry.reload_from_directory(plugins_dir)
    except Exception as exc:
        raise GatewayError(
            status_code=400,
            code="PLUGIN_RELOAD_FAILED",
            message=f"Plugin reload failed: {exc}",
        ) from exc

    synced = await PluginConfigRepository(session).sync_discovered_plugins(
        request.app.state.plugin_registry
    )
    return PluginRescanResponse(
        added=list(result.added),
        updated=list(result.updated),
        removed=list(result.removed),
        unchanged=list(result.unchanged),
        synced_configs=synced,
    )


@router.post("/plugins/upload", response_model=PluginUploadResponse)
async def upload_plugin(
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
    file: Annotated[UploadFile, File(...)],
    overwrite: Annotated[bool, Form()] = True,
) -> PluginUploadResponse:
    filename = _validate_plugin_upload_filename(file.filename)
    raw_bytes = await _read_plugin_upload_bytes(file)

    plugins_dir = Path(request.app.state.settings.plugins_dir).resolve()
    plugins_dir.mkdir(parents=True, exist_ok=True)
    target_path = (plugins_dir / filename).resolve()
    if target_path.parent != plugins_dir:
        raise GatewayError(
            status_code=400,
            code="UNSAFE_PLUGIN_PATH",
            message=f"Resolved plugin path escapes plugins directory for '{filename}'",
        )
    if target_path.is_symlink():
        raise GatewayError(
            status_code=400,
            code="UNSAFE_PLUGIN_PATH",
            message=f"Refusing to overwrite symlink plugin file '{filename}'",
        )

    existed = target_path.exists()
    if existed and not overwrite:
        raise GatewayError(
            status_code=409,
            code="PLUGIN_FILE_EXISTS",
            message=f"Plugin file '{filename}' already exists; enable overwrite to replace it",
        )
    if existed and not target_path.is_file():
        raise GatewayError(
            status_code=400,
            code="UNSAFE_PLUGIN_PATH",
            message=f"Target path '{filename}' is not a regular file",
        )

    backup_bytes = target_path.read_bytes() if existed else None
    target_path.write_bytes(raw_bytes)

    try:
        result = request.app.state.plugin_registry.reload_from_directory(plugins_dir)
    except Exception as exc:
        if backup_bytes is not None:
            target_path.write_bytes(backup_bytes)
        else:
            target_path.unlink(missing_ok=True)
        raise GatewayError(
            status_code=400,
            code="PLUGIN_RELOAD_FAILED",
            message=f"Plugin reload failed after upload: {exc}",
        ) from exc

    synced = await PluginConfigRepository(session).sync_discovered_plugins(
        request.app.state.plugin_registry
    )
    return PluginUploadResponse(
        filename=filename,
        size_bytes=len(raw_bytes),
        overwritten=existed,
        added=list(result.added),
        updated=list(result.updated),
        removed=list(result.removed),
        unchanged=list(result.unchanged),
        synced_configs=synced,
    )


@router.get("/plugins/{plugin_name}/download")
async def download_plugin(
    plugin_name: str,
    _admin: CurrentAdmin,
    request: Request,
) -> Response:
    registry: PluginRegistry = request.app.state.plugin_registry
    plugins_dir = Path(request.app.state.settings.plugins_dir).resolve()
    file_path = registry.get_file_path(plugin_name)
    if file_path is None:
        raise NotFoundError(f"Downloadable source file for plugin '{plugin_name}' not found")
    if file_path.is_symlink():
        raise GatewayError(
            status_code=400,
            code="UNSAFE_PLUGIN_PATH",
            message=f"Refusing to read symlink plugin file '{file_path.name}'",
        )
    resolved_file = file_path.resolve()
    if resolved_file.parent != plugins_dir or resolved_file.suffix.lower() not in (".py", ".zip"):
        raise GatewayError(
            status_code=400,
            code="UNSAFE_PLUGIN_PATH",
            message=f"Plugin file '{resolved_file.name}' is outside plugins directory",
        )
    if not resolved_file.is_file():
        raise NotFoundError(f"Plugin file '{resolved_file.name}' does not exist on disk")

    media_type = (
        "application/zip"
        if resolved_file.suffix.lower() == ".zip"
        else "text/x-python; charset=utf-8"
    )
    return Response(
        content=resolved_file.read_bytes(),
        media_type=media_type,
        headers={
            "Content-Disposition": _build_attachment_disposition(resolved_file.name),
            "Cache-Control": "no-store",
        },
    )


@router.get("/plugins/{plugin_name}/icon")
async def get_plugin_icon(
    plugin_name: str,
    _admin: CurrentAdmin,
    request: Request,
) -> Response:
    icon = request.app.state.plugin_registry.get_icon(plugin_name)
    if icon is None:
        raise NotFoundError(f"Icon for plugin '{plugin_name}' not found")
    return Response(
        content=icon.data,
        media_type=icon.mime_type,
        headers={
            "ETag": f'"{icon.sha256}"',
            "Cache-Control": "private, max-age=300",
        },
    )


# --- Players & Bans ---


@router.get("/players", response_model=PaginatedPlayersResponse)
async def list_players(
    _admin: CurrentAdmin,
    session: DbSession,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    steam_id: str | None = None,
    is_active: bool | None = None,
    sort_by: PlayerSortField = "total_cost_usd",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedPlayersResponse:
    conditions: list[ColumnElement[bool]] = []
    if app_id is not None:
        conditions.append(Player.app_id == app_id)
    if steam_id and steam_id.strip():
        conditions.append(Player.steam_id.ilike(f"%{steam_id.strip()}%"))
    if is_active is not None:
        conditions.append(Player.is_active.is_(is_active))

    total = int(
        (await session.execute(select(func.count(Player.id)).where(*conditions))).scalar_one()
    )
    order_col_map: dict[PlayerSortField, Any] = {
        "created_at": Player.created_at,
        "last_login_at": Player.last_login_at,
        "total_cost_usd": Player.total_cost_usd,
        "total_requests": Player.total_requests,
    }
    order_col = order_col_map[sort_by]
    stmt = (
        select(Player)
        .where(*conditions)
        .order_by(desc(order_col), Player.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    players = list((await session.execute(stmt)).scalars().all())
    return PaginatedPlayersResponse(
        items=[_serialize_player(p) for p in players],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.patch("/players/{player_id}", response_model=PlayerItemResponse)
async def update_player(
    player_id: int,
    payload: PlayerUpdateRequest,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> PlayerItemResponse:
    player = await session.get(Player, player_id)
    if player is None:
        raise NotFoundError(f"Player {player_id} not found")

    fields = payload.model_fields_set
    if "quota_limit_usd" in fields:
        player.quota_limit_usd = payload.quota_limit_usd

    if "is_active" in fields and payload.is_active is not None:
        ban_service = BanService(
            session=session,
            redis_client=request.app.state.redis_client,
            settings=request.app.state.settings,
        )
        await ban_service.sync_player_active_state(player=player, is_active=payload.is_active)
    else:
        await session.commit()

    await session.refresh(player)
    return _serialize_player(player)


@router.get("/bans", response_model=PaginatedBansResponse)
async def list_bans(
    _admin: CurrentAdmin,
    session: DbSession,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    steam_id: str | None = None,
    is_active: bool | None = None,
    ban_type: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedBansResponse:
    conditions: list[ColumnElement[bool]] = []
    if app_id is not None:
        conditions.append(PlayerBan.app_id == app_id)
    if steam_id and steam_id.strip():
        conditions.append(PlayerBan.steam_id.ilike(f"%{steam_id.strip()}%"))
    if is_active is not None:
        conditions.append(PlayerBan.is_active.is_(is_active))
    if ban_type and ban_type.strip():
        conditions.append(PlayerBan.ban_type == ban_type.strip())

    total = int(
        (await session.execute(select(func.count(PlayerBan.id)).where(*conditions))).scalar_one()
    )
    stmt = (
        select(PlayerBan)
        .where(*conditions)
        .order_by(PlayerBan.created_at.desc(), PlayerBan.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    bans = list((await session.execute(stmt)).scalars().all())
    return PaginatedBansResponse(
        items=[_serialize_ban(b) for b in bans],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/bans", response_model=PlayerBanItemResponse, status_code=201)
async def create_ban(
    payload: PlayerBanCreateRequest,
    current_admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> PlayerBanItemResponse:
    if payload.ban_type == "temporary" and payload.duration_seconds is None:
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="duration_seconds is required for temporary bans",
        )
    duration = payload.duration_seconds if payload.ban_type == "temporary" else None
    ban_service = BanService(
        session=session,
        redis_client=request.app.state.redis_client,
        settings=request.app.state.settings,
    )
    ban = await ban_service.ban_player(
        app_id=payload.app_id,
        steam_id=payload.steam_id.strip(),
        reason=payload.reason.strip(),
        ban_type=payload.ban_type,
        duration_seconds=duration,
        operator=current_admin.username,
    )
    await session.refresh(ban)
    return _serialize_ban(ban)


@router.post("/bans/{ban_id}/unban", response_model=PlayerBanUnbanResponse)
async def unban_player_by_record(
    ban_id: int,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> PlayerBanUnbanResponse:
    ban = await session.get(PlayerBan, ban_id)
    if ban is None:
        raise NotFoundError(f"Ban record {ban_id} not found")
    ban_service = BanService(
        session=session,
        redis_client=request.app.state.redis_client,
        settings=request.app.state.settings,
    )
    deactivated = await ban_service.unban_player(app_id=ban.app_id, steam_id=ban.steam_id)
    return PlayerBanUnbanResponse(
        ban_id=ban_id,
        app_id=ban.app_id,
        steam_id=ban.steam_id,
        deactivated_count=deactivated,
    )


# --- Usage & Audit Logs ---


@router.get("/logs/usage", response_model=PaginatedUsageLogsResponse)
async def list_usage_logs(
    _admin: CurrentAdmin,
    session: DbSession,
    request_id: str | None = None,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    steam_id: str | None = None,
    plugin_name: str | None = None,
    slot_name: str | None = None,
    model_alias: str | None = None,
    channel_name: str | None = None,
    status: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PaginatedUsageLogsResponse:
    if start_at is not None and end_at is not None and to_utc(start_at) > to_utc(end_at):
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="start_at must be less than or equal to end_at",
        )
    conditions: list[ColumnElement[bool]] = []
    if request_id and request_id.strip():
        conditions.append(UsageLog.request_id.ilike(f"%{request_id.strip()}%"))
    if app_id is not None:
        conditions.append(UsageLog.app_id == app_id)
    if steam_id and steam_id.strip():
        conditions.append(UsageLog.steam_id.ilike(f"%{steam_id.strip()}%"))
    if plugin_name and plugin_name.strip():
        conditions.append(UsageLog.plugin_name == plugin_name.strip())
    if slot_name and slot_name.strip():
        conditions.append(UsageLog.slot_name == slot_name.strip())
    if model_alias and model_alias.strip():
        conditions.append(UsageLog.model_alias == model_alias.strip())
    if channel_name and channel_name.strip():
        conditions.append(UsageLog.channel_name == channel_name.strip())
    if status and status.strip():
        conditions.append(UsageLog.status == status.strip())
    if start_at is not None:
        conditions.append(UsageLog.created_at >= to_utc(start_at))
    if end_at is not None:
        conditions.append(UsageLog.created_at <= to_utc(end_at))

    total = int(
        (await session.execute(select(func.count(UsageLog.id)).where(*conditions))).scalar_one()
    )
    stmt = (
        select(UsageLog)
        .where(*conditions)
        .order_by(UsageLog.created_at.desc(), UsageLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return PaginatedUsageLogsResponse(
        items=[_serialize_usage_log(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/logs/usage/by-request/{request_id}", response_model=RequestTraceResponse)
async def get_request_trace(
    request_id: str,
    _admin: CurrentAdmin,
    session: DbSession,
) -> RequestTraceResponse:
    usage_stmt = (
        select(UsageLog)
        .where(UsageLog.request_id == request_id)
        .order_by(UsageLog.created_at.asc(), UsageLog.id.asc())
    )
    audit_stmt = (
        select(AuditLog)
        .where(AuditLog.request_id == request_id)
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    )
    usage_rows = list((await session.execute(usage_stmt)).scalars().all())
    audit_rows = list((await session.execute(audit_stmt)).scalars().all())
    return RequestTraceResponse(
        request_id=request_id,
        usage_logs=[_serialize_usage_log(r) for r in usage_rows],
        audit_logs=[_serialize_audit_log(r) for r in audit_rows],
    )


@router.get("/logs/audit", response_model=PaginatedAuditLogsResponse)
async def list_audit_logs(
    _admin: CurrentAdmin,
    session: DbSession,
    request_id: str | None = None,
    app_id: Annotated[int | None, Query(ge=1)] = None,
    steam_id: str | None = None,
    plugin_name: str | None = None,
    event_type: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PaginatedAuditLogsResponse:
    if start_at is not None and end_at is not None and to_utc(start_at) > to_utc(end_at):
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="start_at must be less than or equal to end_at",
        )
    conditions: list[ColumnElement[bool]] = []
    if request_id and request_id.strip():
        conditions.append(AuditLog.request_id.ilike(f"%{request_id.strip()}%"))
    if app_id is not None:
        conditions.append(AuditLog.app_id == app_id)
    if steam_id and steam_id.strip():
        conditions.append(AuditLog.steam_id.ilike(f"%{steam_id.strip()}%"))
    if plugin_name and plugin_name.strip():
        conditions.append(AuditLog.plugin_name == plugin_name.strip())
    if event_type and event_type.strip():
        conditions.append(AuditLog.event_type == event_type.strip())
    if start_at is not None:
        conditions.append(AuditLog.created_at >= to_utc(start_at))
    if end_at is not None:
        conditions.append(AuditLog.created_at <= to_utc(end_at))

    total = int(
        (await session.execute(select(func.count(AuditLog.id)).where(*conditions))).scalar_one()
    )
    stmt = (
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return PaginatedAuditLogsResponse(
        items=[_serialize_audit_log(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


# --- System Settings & Admin Credentials ---


def _serialize_system_settings(
    request: Request,
    overridden_keys: list[str],
) -> SystemSettingsResponse:
    settings = request.app.state.settings
    raw_steam_key = settings.steam_web_api_key.get_secret_value()
    return SystemSettingsResponse(
        editable=EditableSystemSettings(
            steam_api_base_url=settings.steam_api_base_url,
            steam_web_api_key_masked=mask_secret(raw_steam_key),
            has_steam_web_api_key=bool(raw_steam_key),
            steam_api_timeout_seconds=settings.steam_api_timeout_seconds,
            jwt_expire_seconds=settings.jwt_expire_seconds,
            admin_jwt_expire_seconds=settings.admin_jwt_expire_seconds,
            rate_limit_rpm_default=settings.rate_limit_rpm_default,
            rate_limit_tpm_default=settings.rate_limit_tpm_default,
            cooldown_strike_threshold=settings.cooldown_strike_threshold,
            cooldown_duration_seconds=settings.cooldown_duration_seconds,
            audit_sample_rate=settings.audit_sample_rate,
            max_images_per_request=settings.max_images_per_request,
            max_image_bytes=settings.max_image_bytes,
            max_audios_per_request=settings.max_audios_per_request,
            max_audio_bytes=settings.max_audio_bytes,
            admin_login_max_failures=settings.admin_login_max_failures,
            admin_login_fail_window_seconds=settings.admin_login_fail_window_seconds,
            admin_login_lockout_seconds=settings.admin_login_lockout_seconds,
            auth_ip_rpm_limit=settings.auth_ip_rpm_limit,
        ),
        overridden_keys=overridden_keys,
        admin_account=AdminAccountStatus(
            username=settings.admin_username,
            has_password_override=bool(getattr(request.app.state, "admin_password_hash", None)),
            credentials_version=int(getattr(request.app.state, "admin_credentials_version", 0)),
        ),
        readonly=ReadonlyRuntimeInfo(**RuntimeSettingsService.build_readonly_info(settings)),
    )


@router.get("/settings", response_model=SystemSettingsResponse)
async def get_system_settings(
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> SystemSettingsResponse:
    overridden = await RuntimeSettingsService.list_overridden_runtime_keys(session)
    return _serialize_system_settings(request, overridden)


@router.patch("/settings", response_model=SystemSettingsResponse)
async def update_system_settings(
    payload: SystemSettingsUpdateRequest,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> SystemSettingsResponse:
    fields = payload.model_fields_set
    updates: dict[str, Any] = {}

    if "steam_api_base_url" in fields and payload.steam_api_base_url is not None:
        updates["steam_api_base_url"] = payload.steam_api_base_url.strip()
    if payload.clear_steam_web_api_key:
        updates["steam_web_api_key"] = ""
    elif (
        "steam_web_api_key" in fields
        and payload.steam_web_api_key is not None
        and payload.steam_web_api_key.strip()
    ):
        updates["steam_web_api_key"] = payload.steam_web_api_key.strip()

    direct_fields = (
        "steam_api_timeout_seconds",
        "jwt_expire_seconds",
        "admin_jwt_expire_seconds",
        "rate_limit_rpm_default",
        "rate_limit_tpm_default",
        "cooldown_strike_threshold",
        "cooldown_duration_seconds",
        "audit_sample_rate",
        "max_images_per_request",
        "max_image_bytes",
        "max_audios_per_request",
        "max_audio_bytes",
        "admin_login_max_failures",
        "admin_login_fail_window_seconds",
        "admin_login_lockout_seconds",
        "auth_ip_rpm_limit",
    )
    for key in direct_fields:
        if key in fields:
            val = getattr(payload, key)
            if val is not None:
                updates[key] = val

    overridden = await RuntimeSettingsService.update_runtime_settings(
        request.app,
        session,
        updates,
    )
    return _serialize_system_settings(request, overridden)


@router.post("/settings/reset", response_model=SystemSettingsResponse)
async def reset_system_settings(
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> SystemSettingsResponse:
    overridden = await RuntimeSettingsService.reset_runtime_settings(request.app, session)
    return _serialize_system_settings(request, overridden)


@router.post("/settings/credentials", response_model=AdminCredentialsUpdateResponse)
async def update_admin_credentials(
    payload: AdminCredentialsUpdateRequest,
    _admin: CurrentAdmin,
    request: Request,
    session: DbSession,
) -> AdminCredentialsUpdateResponse:
    next_username, next_version = await RuntimeSettingsService.update_admin_credentials(
        request.app,
        session,
        current_password=payload.current_password,
        new_username=payload.new_username,
        new_password=payload.new_password,
    )
    access_token, expires_in = create_admin_access_token(
        username=next_username,
        settings=request.app.state.settings,
        credentials_version=next_version,
    )
    return AdminCredentialsUpdateResponse(
        access_token=access_token,
        expires_in=expires_in,
        username=next_username,
        credentials_version=next_version,
    )


@router.get("/security/locked-ips", response_model=LockedIpListResponse)
async def list_locked_ips(
    _admin: CurrentAdmin,
    request: Request,
) -> LockedIpListResponse:
    guard = IpGuardService(request.app.state.redis_client, request.app.state.settings)
    records = await guard.list_locked_admin_ips()
    return LockedIpListResponse(
        items=[
            LockedIpItemResponse(ip=r.ip, ttl_seconds=r.ttl_seconds, reason=r.reason)
            for r in records
        ]
    )


@router.delete("/security/locked-ips", response_model=UnlockIpResponse)
async def unlock_locked_ip(
    _admin: CurrentAdmin,
    request: Request,
    ip: Annotated[str, Query(min_length=1, max_length=64)],
) -> UnlockIpResponse:
    cleaned_ip = ip.strip()
    guard = IpGuardService(request.app.state.redis_client, request.app.state.settings)
    unlocked = await guard.unlock_admin_ip(cleaned_ip)
    return UnlockIpResponse(ip=cleaned_ip, unlocked=unlocked)
