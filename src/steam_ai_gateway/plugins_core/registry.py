import hashlib
import logging
import types
from dataclasses import dataclass
from pathlib import Path

from steam_ai_gateway.core.exceptions import NotFoundError
from steam_ai_gateway.plugins_core.contracts import GamePlugin, PluginManifest

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LoadedPluginEntry:
    file_path: Path
    sha256: str
    plugin_name: str
    plugin: GamePlugin


@dataclass(frozen=True, slots=True)
class PluginReloadResult:
    added: tuple[str, ...]
    updated: tuple[str, ...]
    removed: tuple[str, ...]
    unchanged: tuple[str, ...]


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, GamePlugin] = {}
        self._manual_plugins: dict[str, GamePlugin] = {}
        self._entries_by_path: dict[Path, LoadedPluginEntry] = {}

    @staticmethod
    def _validate_plugin(plugin: GamePlugin) -> PluginManifest:
        manifest = getattr(plugin, "manifest", None)
        if not isinstance(manifest, PluginManifest):
            raise ValueError("Plugin must define a 'manifest: PluginManifest' attribute")
        name = manifest.name.strip()
        if not name:
            raise ValueError("Plugin manifest.name must be non-empty")
        if not manifest.allowed_app_ids:
            raise ValueError(f"Plugin '{name}' must declare at least one allowed_app_id")
        if not manifest.llm_slots:
            raise ValueError(f"Plugin '{name}' must declare at least one llm_slot")

        seen_slots: set[str] = set()
        for spec in manifest.llm_slots:
            slot_name = spec.slot.strip()
            if not slot_name:
                raise ValueError(f"Plugin '{name}' contains an empty llm slot name")
            if slot_name in seen_slots:
                raise ValueError(f"Plugin '{name}' declares duplicate llm slot: '{slot_name}'")
            seen_slots.add(slot_name)

        return manifest

    @staticmethod
    def _load_plugin_from_bytes(file_path: Path, source_bytes: bytes) -> GamePlugin:
        module_name = f"steam_ai_gateway_plugin_{file_path.stem}"
        module = types.ModuleType(module_name)
        module.__file__ = str(file_path)
        code = compile(source_bytes, str(file_path), "exec")
        exec(code, module.__dict__)

        factory = getattr(module, "create_plugin", None)
        if not callable(factory):
            raise ValueError(
                f"Plugin file '{file_path.name}' must define a 'create_plugin()' function"
            )
        return factory()

    def register(self, plugin: GamePlugin) -> None:
        manifest = self._validate_plugin(plugin)
        name = manifest.name.strip()
        if name in self._plugins:
            raise ValueError(f"Duplicate plugin name: '{name}'")
        self._manual_plugins[name] = plugin
        self._plugins[name] = plugin

    def get(self, plugin_name: str) -> GamePlugin:
        plugin = self._plugins.get(plugin_name)
        if plugin is None:
            raise NotFoundError(f"Plugin '{plugin_name}' not found")
        return plugin

    def list_manifests(self) -> list[PluginManifest]:
        return [self._plugins[name].manifest for name in sorted(self._plugins.keys())]

    def list_names(self) -> list[str]:
        return sorted(self._plugins.keys())

    def get_file_hash(self, plugin_name: str) -> str | None:
        for entry in self._entries_by_path.values():
            if entry.plugin_name == plugin_name:
                return entry.sha256
        return None

    def load_from_directory(self, directory: Path) -> list[str]:
        result = self.reload_from_directory(directory)
        return sorted([*result.added, *result.updated, *result.unchanged])

    def reload_from_directory(self, directory: Path) -> PluginReloadResult:
        """按文件 SHA-256 哈希执行增量重载；单文件加载或校验失败时抛出异常并保持旧注册表不变。"""
        if not directory.exists():
            logger.warning("Plugins directory does not exist: %s", directory)
            removed = tuple(sorted(entry.plugin_name for entry in self._entries_by_path.values()))
            self._entries_by_path = {}
            self._plugins = dict(self._manual_plugins)
            return PluginReloadResult(added=(), updated=(), removed=removed, unchanged=())
        if not directory.is_dir():
            raise ValueError(f"Plugins path is not a directory: {directory}")

        next_by_path: dict[Path, LoadedPluginEntry] = {}
        next_by_name: dict[str, GamePlugin] = dict(self._manual_plugins)
        added: list[str] = []
        updated: list[str] = []
        unchanged: list[str] = []

        for file_path in sorted(directory.glob("*.py")):
            if file_path.name.startswith("_"):
                continue
            resolved = file_path.resolve()
            source_bytes = resolved.read_bytes()
            digest = hashlib.sha256(source_bytes).hexdigest()
            old_entry = self._entries_by_path.get(resolved)

            if old_entry is not None and old_entry.sha256 == digest:
                entry = old_entry
                unchanged.append(entry.plugin_name)
            else:
                plugin = self._load_plugin_from_bytes(resolved, source_bytes)
                manifest = self._validate_plugin(plugin)
                name = manifest.name.strip()
                entry = LoadedPluginEntry(
                    file_path=resolved,
                    sha256=digest,
                    plugin_name=name,
                    plugin=plugin,
                )
                if old_entry is None:
                    added.append(name)
                else:
                    updated.append(name)

            if entry.plugin_name in next_by_name:
                raise ValueError(f"Duplicate plugin name: '{entry.plugin_name}'")

            next_by_path[resolved] = entry
            next_by_name[entry.plugin_name] = entry.plugin

        removed = sorted(
            old_entry.plugin_name
            for old_path, old_entry in self._entries_by_path.items()
            if old_path not in next_by_path
        )

        self._entries_by_path = next_by_path
        self._plugins = next_by_name

        return PluginReloadResult(
            added=tuple(sorted(added)),
            updated=tuple(sorted(updated)),
            removed=tuple(removed),
            unchanged=tuple(sorted(unchanged)),
        )
