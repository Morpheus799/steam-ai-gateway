from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from markupsafe import Markup, escape
from sqladmin import ModelView, action, expose
from sqladmin.forms import ModelConverter, converts
from sqlalchemy import select
from sqlalchemy.orm import ColumnProperty
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from wtforms import FloatField

from steam_ai_gateway.db.base import utc_now
from steam_ai_gateway.models.player import Player
from steam_ai_gateway.models.plugin_config import PluginConfig, PluginLLMBinding
from steam_ai_gateway.models.provider import ProviderChannel, UsageLog
from steam_ai_gateway.models.risk import AuditLog, PlayerBan
from steam_ai_gateway.repositories.player import PlayerRepository
from steam_ai_gateway.repositories.plugin import PluginConfigRepository
from steam_ai_gateway.repositories.provider import ProviderChannelRepository
from steam_ai_gateway.services.rate_limit import RateLimitService


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}****{value[-4:]}"


def _format_api_key(model: Any, _attr: Any) -> str:
    return mask_secret(str(getattr(model, "api_key", "") or ""))


def _get_main_app(request: Request) -> FastAPI:
    return request.app.state.main_app


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def _reload_llm_channels(main_app: FastAPI) -> None:
    async with main_app.state.session_factory() as session:
        active_channels = await ProviderChannelRepository(session).list_active()
    main_app.state.llm_router.reload_channels(active_channels)


async def _sync_player_ban_state(main_app: FastAPI, app_id: int, steam_id: str) -> None:
    now = utc_now()
    async with main_app.state.session_factory() as session:
        stmt = select(PlayerBan).where(
            PlayerBan.app_id == app_id,
            PlayerBan.steam_id == steam_id,
            PlayerBan.is_active.is_(True),
        )
        bans = list((await session.execute(stmt)).scalars().all())
        active_permanent: PlayerBan | None = None
        latest_temp: tuple[datetime, PlayerBan] | None = None

        for ban in bans:
            if ban.expire_at is None:
                active_permanent = ban
                break
            exp_utc = _as_utc(ban.expire_at)
            if exp_utc > now and (latest_temp is None or exp_utc > latest_temp[0]):
                latest_temp = (exp_utc, ban)

        player = await PlayerRepository(session).get_by_app_and_steam(app_id, steam_id)
        rate_limiter = RateLimitService(main_app.state.redis_client, main_app.state.settings)

        if active_permanent is not None:
            if player is not None and player.is_active:
                player.is_active = False
                await session.commit()
            await rate_limiter.add_to_blacklist(
                app_id,
                steam_id,
                reason=active_permanent.reason,
                ttl_seconds=None,
            )
            return

        if latest_temp is not None:
            exp_utc, temp_ban = latest_temp
            ttl_seconds = max(1, int((exp_utc - now).total_seconds()))
            if player is not None and not player.is_active:
                player.is_active = True
                await session.commit()
            await rate_limiter.add_to_blacklist(
                app_id,
                steam_id,
                reason=temp_ban.reason,
                ttl_seconds=ttl_seconds,
            )
            return

        if player is not None and not player.is_active:
            player.is_active = True
            await session.commit()
        await rate_limiter.remove_from_blacklist(app_id, steam_id)


class GatewayModelConverter(ModelConverter):
    """兼容 SQLAlchemy 2.1 中 Float 不再继承 Numeric 的表单字段转换器。"""

    @converts("Float", "FLOAT", "REAL", "DOUBLE")
    def conv_float(
        self,
        model: type,
        prop: ColumnProperty[Any],
        kwargs: dict[str, Any],
    ) -> Any:
        _ = (model, prop)
        return FloatField(**kwargs)


def create_admin_views(main_app: FastAPI) -> list[type[ModelView]]:
    def _format_plugin_name(model: Any, _attr: Any) -> Any:
        raw_name = str(getattr(model, "plugin_name", "") or "")
        safe_name = escape(raw_name)
        registry = getattr(main_app.state, "plugin_registry", None)
        if registry is not None and registry.get_icon(raw_name) is not None:
            sqladmin_base = escape(main_app.state.settings.sqladmin_base_path)
            return Markup(
                f'<img src="{sqladmin_base}/plugin-config/icon/{safe_name}" '
                'width="20" height="20" '
                'style="vertical-align:middle;margin-right:6px;" alt="" />'
                f"{safe_name}"
            )
        return raw_name

    class ProviderChannelAdmin(ModelView, model=ProviderChannel):
        form_converter = GatewayModelConverter
        name = "Provider Channel"
        name_plural = "Provider Channels"
        icon = "fa-solid fa-server"
        column_list = [
            ProviderChannel.id,
            ProviderChannel.name,
            ProviderChannel.model_alias,
            ProviderChannel.provider_protocol,
            ProviderChannel.upstream_model,
            ProviderChannel.api_base,
            ProviderChannel.api_key,
            ProviderChannel.priority,
            ProviderChannel.weight,
            ProviderChannel.rpm_limit,
            ProviderChannel.tpm_limit,
            ProviderChannel.input_price_per_1m_usd,
            ProviderChannel.output_price_per_1m_usd,
            ProviderChannel.is_active,
        ]
        column_searchable_list = [
            ProviderChannel.name,
            ProviderChannel.model_alias,
            ProviderChannel.provider_protocol,
            ProviderChannel.upstream_model,
        ]
        column_formatters = {ProviderChannel.api_key: _format_api_key}
        column_formatters_detail = {ProviderChannel.api_key: _format_api_key}

        async def after_model_change(
            self,
            data: dict[str, Any],
            model: Any,
            is_created: bool,
            request: Request,
        ) -> None:
            _ = (data, model, is_created)
            await _reload_llm_channels(_get_main_app(request))

        async def after_model_delete(self, model: Any, request: Request) -> None:
            _ = model
            await _reload_llm_channels(_get_main_app(request))

    class PluginConfigAdmin(ModelView, model=PluginConfig):
        name = "Plugin Config"
        name_plural = "Plugin Configs"
        icon = "fa-solid fa-plug"
        column_list = [
            PluginConfig.id,
            PluginConfig.app_id,
            PluginConfig.plugin_name,
            PluginConfig.display_name,
            PluginConfig.version,
            PluginConfig.context_mode,
            PluginConfig.max_input_chars,
            PluginConfig.max_llm_calls_per_request,
            PluginConfig.is_active,
        ]
        column_searchable_list = [PluginConfig.plugin_name, PluginConfig.display_name]
        column_formatters = {PluginConfig.plugin_name: _format_plugin_name}
        column_formatters_detail = {PluginConfig.plugin_name: _format_plugin_name}

        @expose("/icon/{plugin_name}", methods=["GET"])
        async def plugin_icon(self, request: Request) -> Response:
            plugin_name = str(request.path_params.get("plugin_name", ""))
            icon = _get_main_app(request).state.plugin_registry.get_icon(plugin_name)
            if icon is None:
                raise HTTPException(status_code=404, detail="Plugin icon not found")
            return Response(
                content=icon.data,
                media_type=icon.mime_type,
                headers={
                    "ETag": f'"{icon.sha256}"',
                    "Cache-Control": "private, max-age=300",
                },
            )

        @action(
            name="rescan_plugins",
            label="Rescan Plugins",
            add_in_list=True,
            add_in_detail=False,
        )
        async def rescan_plugins(self, request: Request) -> RedirectResponse:
            main_app = _get_main_app(request)
            plugins_dir = Path(main_app.state.settings.plugins_dir)
            try:
                main_app.state.plugin_registry.reload_from_directory(plugins_dir)
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Plugin reload failed: {exc}",
                ) from exc

            async with main_app.state.session_factory() as session:
                await PluginConfigRepository(session).sync_discovered_plugins(
                    main_app.state.plugin_registry
                )
            return RedirectResponse(
                request.url_for("admin:list", identity=self.identity),
                status_code=302,
            )

    class PluginLLMBindingAdmin(ModelView, model=PluginLLMBinding):
        form_converter = GatewayModelConverter
        name = "Plugin LLM Binding"
        name_plural = "Plugin LLM Bindings"
        icon = "fa-solid fa-sliders"
        column_list = [
            PluginLLMBinding.id,
            PluginLLMBinding.plugin_config,
            PluginLLMBinding.slot_name,
            PluginLLMBinding.model_alias,
            PluginLLMBinding.temperature,
            PluginLLMBinding.max_tokens,
            PluginLLMBinding.rpm_limit,
            PluginLLMBinding.tpm_limit,
            PluginLLMBinding.max_input_chars,
            PluginLLMBinding.is_active,
        ]
        column_searchable_list = [PluginLLMBinding.slot_name, PluginLLMBinding.model_alias]

    class PlayerAdmin(ModelView, model=Player):
        name = "Player"
        name_plural = "Players"
        icon = "fa-solid fa-user"
        can_create = False
        can_delete = False
        column_list = [
            Player.id,
            Player.app_id,
            Player.steam_id,
            Player.total_requests,
            Player.total_prompt_tokens,
            Player.total_completion_tokens,
            Player.total_cost_usd,
            Player.quota_limit_usd,
            Player.is_active,
            Player.last_login_at,
        ]
        column_searchable_list = [Player.steam_id]
        form_columns = [Player.quota_limit_usd, Player.is_active]

        async def after_model_change(
            self,
            data: dict[str, Any],
            model: Any,
            is_created: bool,
            request: Request,
        ) -> None:
            _ = (data, is_created)
            main_app = _get_main_app(request)
            rate_limiter = RateLimitService(main_app.state.redis_client, main_app.state.settings)
            if not model.is_active:
                await rate_limiter.add_to_blacklist(
                    model.app_id,
                    model.steam_id,
                    reason="disabled_by_admin",
                    ttl_seconds=None,
                )
            else:
                await _sync_player_ban_state(main_app, model.app_id, model.steam_id)

    class PlayerBanAdmin(ModelView, model=PlayerBan):
        name = "Player Ban"
        name_plural = "Player Bans"
        icon = "fa-solid fa-ban"
        column_list = [
            PlayerBan.id,
            PlayerBan.app_id,
            PlayerBan.steam_id,
            PlayerBan.ban_type,
            PlayerBan.reason,
            PlayerBan.operator,
            PlayerBan.expire_at,
            PlayerBan.is_active,
            PlayerBan.created_at,
        ]
        column_searchable_list = [PlayerBan.steam_id, PlayerBan.reason]
        column_default_sort = (PlayerBan.created_at, True)

        async def after_model_change(
            self,
            data: dict[str, Any],
            model: Any,
            is_created: bool,
            request: Request,
        ) -> None:
            _ = (data, is_created)
            await _sync_player_ban_state(_get_main_app(request), model.app_id, model.steam_id)

        async def after_model_delete(self, model: Any, request: Request) -> None:
            await _sync_player_ban_state(_get_main_app(request), model.app_id, model.steam_id)

    class UsageLogAdmin(ModelView, model=UsageLog):
        name = "Usage Log"
        name_plural = "Usage Logs"
        icon = "fa-solid fa-chart-bar"
        can_create = False
        can_edit = False
        can_delete = False
        column_list = [
            UsageLog.id,
            UsageLog.request_id,
            UsageLog.app_id,
            UsageLog.steam_id,
            UsageLog.plugin_name,
            UsageLog.slot_name,
            UsageLog.model_alias,
            UsageLog.status,
            UsageLog.prompt_tokens,
            UsageLog.completion_tokens,
            UsageLog.cost_usd,
            UsageLog.latency_ms,
            UsageLog.ttft_ms,
            UsageLog.created_at,
        ]
        column_searchable_list = [
            UsageLog.request_id,
            UsageLog.steam_id,
            UsageLog.plugin_name,
            UsageLog.slot_name,
            UsageLog.model_alias,
        ]
        column_default_sort = (UsageLog.created_at, True)

    class AuditLogAdmin(ModelView, model=AuditLog):
        name = "Audit Log"
        name_plural = "Audit Logs"
        icon = "fa-solid fa-shield-halved"
        can_create = False
        can_edit = False
        can_delete = False
        column_list = [
            AuditLog.id,
            AuditLog.request_id,
            AuditLog.app_id,
            AuditLog.steam_id,
            AuditLog.plugin_name,
            AuditLog.event_type,
            AuditLog.matched_rule,
            AuditLog.prompt_tokens,
            AuditLog.completion_tokens,
            AuditLog.created_at,
        ]
        column_searchable_list = [
            AuditLog.request_id,
            AuditLog.steam_id,
            AuditLog.plugin_name,
            AuditLog.event_type,
        ]
        column_default_sort = (AuditLog.created_at, True)

    return [
        ProviderChannelAdmin,
        PluginConfigAdmin,
        PluginLLMBindingAdmin,
        PlayerAdmin,
        PlayerBanAdmin,
        UsageLogAdmin,
        AuditLogAdmin,
    ]
