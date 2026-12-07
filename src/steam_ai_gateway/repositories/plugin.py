from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.models.plugin_config import PluginConfig, PluginLLMBinding
from steam_ai_gateway.plugins_core.registry import PluginRegistry


class PluginConfigRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_app_and_name(self, app_id: int, plugin_name: str) -> PluginConfig | None:
        stmt = select(PluginConfig).where(
            PluginConfig.app_id == app_id,
            PluginConfig.plugin_name == plugin_name,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def has_active_plugin_for_app(
        self,
        app_id: int,
        plugin_names: Sequence[str],
    ) -> bool:
        if not plugin_names:
            return False
        stmt = (
            select(PluginConfig.id)
            .where(
                PluginConfig.app_id == app_id,
                PluginConfig.plugin_name.in_(plugin_names),
                PluginConfig.is_active.is_(True),
            )
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def sync_discovered_plugins(self, plugin_registry: PluginRegistry) -> int:
        """将目录扫描到的插件清单与声明槽位同步至数据库，便于后台直接绑定模型与风控参数。"""
        synced = 0
        for manifest in plugin_registry.list_manifests():
            for app_id in manifest.allowed_app_ids:
                config = await self.get_by_app_and_name(app_id, manifest.name)
                if config is None:
                    config = PluginConfig(
                        app_id=app_id,
                        plugin_name=manifest.name,
                        display_name=manifest.display_name,
                        version=manifest.version,
                        author=manifest.author,
                        description=manifest.description,
                        is_active=False,
                    )
                    for spec in manifest.llm_slots:
                        config.llm_bindings.append(
                            PluginLLMBinding(
                                slot_name=spec.slot,
                                model_alias="",
                                temperature=spec.default_temperature,
                                max_tokens=spec.default_max_tokens,
                                is_active=False,
                            )
                        )
                    self._session.add(config)
                    synced += 1
                    continue

                config.display_name = manifest.display_name
                config.version = manifest.version
                config.author = manifest.author
                config.description = manifest.description
                existing_slots = {b.slot_name for b in config.llm_bindings}
                for spec in manifest.llm_slots:
                    if spec.slot not in existing_slots:
                        config.llm_bindings.append(
                            PluginLLMBinding(
                                slot_name=spec.slot,
                                model_alias="",
                                temperature=spec.default_temperature,
                                max_tokens=spec.default_max_tokens,
                                is_active=False,
                            )
                        )
                synced += 1

        await self._session.commit()
        return synced

    @staticmethod
    def active_bindings_map(config: PluginConfig) -> dict[str, PluginLLMBinding]:
        return {
            b.slot_name: b
            for b in config.llm_bindings
            if b.is_active and bool(b.model_alias.strip())
        }
