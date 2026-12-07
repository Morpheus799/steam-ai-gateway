import secrets
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from steam_ai_gateway.api.deps import CurrentAdmin, DbSession
from steam_ai_gateway.core.exceptions import AuthError, GatewayError, NotFoundError
from steam_ai_gateway.core.security import create_admin_access_token
from steam_ai_gateway.repositories.plugin import PluginConfigRepository
from steam_ai_gateway.repositories.stats import (
    Granularity,
    GroupByField,
    SortByField,
    StatsFilter,
    StatsRepository,
    to_utc,
)
from steam_ai_gateway.schemas.admin import (
    AdminLoginRequest,
    AdminLoginResponse,
    CurrentAdminResponse,
    PluginRescanResponse,
    StatsBreakdownResponse,
    StatsOverviewResponse,
    StatsTimeseriesResponse,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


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


@router.post("/auth/login", response_model=AdminLoginResponse)
async def admin_login(
    payload: AdminLoginRequest,
    request: Request,
) -> AdminLoginResponse:
    settings = request.app.state.settings
    username_ok = secrets.compare_digest(payload.username, settings.admin_username)
    password_ok = secrets.compare_digest(
        payload.password,
        settings.admin_password.get_secret_value(),
    )
    if not (username_ok and password_ok):
        raise AuthError("Invalid admin credentials")

    access_token, expires_in = create_admin_access_token(
        username=settings.admin_username,
        settings=settings,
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
