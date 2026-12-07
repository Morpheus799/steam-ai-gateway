import hashlib
import importlib.util
import io
import logging
import re
import shutil
import sys
import tempfile
import types
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from steam_ai_gateway.core.exceptions import NotFoundError
from steam_ai_gateway.plugins_core.contracts import GamePlugin, PluginIcon, PluginManifest

logger = logging.getLogger(__name__)

MAX_ZIP_ENTRIES = 200
MAX_ZIP_FILE_BYTES = 4 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 20 * 1024 * 1024
MAX_ICON_BYTES = 256 * 1024
_ZIP_COPY_CHUNK = 65_536
_ZIP_SYMLINK_MODE = 0o120000
_NON_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]")


@dataclass(frozen=True, slots=True)
class LoadedPluginEntry:
    file_path: Path
    sha256: str
    plugin_name: str
    plugin: GamePlugin
    package_format: Literal["py", "zip"]
    plugin_dir: Path
    extract_dir: Path | None = None
    module_prefix: str | None = None
    icon: PluginIcon | None = None


@dataclass(frozen=True, slots=True)
class PluginReloadResult:
    added: tuple[str, ...]
    updated: tuple[str, ...]
    removed: tuple[str, ...]
    unchanged: tuple[str, ...]


def _sanitize_ident(raw: str) -> str:
    cleaned = _NON_IDENT_RE.sub("_", raw).strip("_")
    return cleaned or "plugin"


def _cleanup_sys_modules(module_prefix: str | None) -> None:
    if not module_prefix:
        return
    prefix_dot = f"{module_prefix}."
    for name in list(sys.modules):
        if name == module_prefix or name.startswith(prefix_dot):
            sys.modules.pop(name, None)


def _cleanup_dir(path: Path | None) -> None:
    if path is not None and path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _safe_extract_zip(zip_bytes: bytes, dest_dir: Path, *, zip_name: str) -> None:
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Plugin archive '{zip_name}' is not a valid zip file") from exc

    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    total_extracted = 0

    with zf_ctx as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError(
                f"Plugin archive '{zip_name}' exceeds max entry limit {MAX_ZIP_ENTRIES}"
            )

        for info in infos:
            mode = (info.external_attr >> 16) & 0o170000
            if mode == _ZIP_SYMLINK_MODE:
                raise ValueError(f"Plugin archive '{zip_name}' must not contain symlinks")

            normalized = info.filename.replace("\\", "/")
            if not normalized or normalized.startswith("/"):
                raise ValueError(
                    f"Plugin archive '{zip_name}' contains unsafe path: '{info.filename}'"
                )

            posix_path = PurePosixPath(normalized)
            parts = posix_path.parts
            if not parts or any(part in ("..", "") for part in parts) or ":" in parts[0]:
                raise ValueError(
                    f"Plugin archive '{zip_name}' contains unsafe path: '{info.filename}'"
                )

            target = (dest_resolved.joinpath(*parts)).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(
                    f"Plugin archive '{zip_name}' path escapes target dir: '{info.filename}'"
                )

            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            entry_bytes = 0
            with zf.open(info, "r") as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(_ZIP_COPY_CHUNK)
                    if not chunk:
                        break
                    entry_bytes += len(chunk)
                    total_extracted += len(chunk)
                    if entry_bytes > MAX_ZIP_FILE_BYTES:
                        raise ValueError(
                            f"Plugin archive '{zip_name}' entry '{info.filename}' exceeds "
                            f"{MAX_ZIP_FILE_BYTES} bytes"
                        )
                    if total_extracted > MAX_ZIP_TOTAL_BYTES:
                        raise ValueError(
                            f"Plugin archive '{zip_name}' total extracted size exceeds "
                            f"{MAX_ZIP_TOTAL_BYTES} bytes"
                        )
                    dst.write(chunk)


def _load_icon_from_dir(extract_dir: Path, *, zip_name: str) -> PluginIcon | None:
    candidates: tuple[tuple[str, Literal["image/x-icon", "image/png"]], ...] = (
        ("icon.ico", "image/x-icon"),
        ("icon.png", "image/png"),
    )
    for filename, mime_type in candidates:
        icon_path = extract_dir / filename
        if not icon_path.is_file():
            continue
        raw = icon_path.read_bytes()
        if not raw or len(raw) > MAX_ICON_BYTES:
            raise ValueError(
                f"Plugin archive '{zip_name}' icon '{filename}' size must be 1..{MAX_ICON_BYTES}"
            )
        if mime_type == "image/x-icon" and not raw.startswith(b"\x00\x00\x01\x00"):
            raise ValueError(f"Plugin archive '{zip_name}' icon.ico has invalid ICO header")
        if mime_type == "image/png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"Plugin archive '{zip_name}' icon.png has invalid PNG header")
        return PluginIcon(
            data=raw,
            mime_type=mime_type,
            sha256=hashlib.sha256(raw).hexdigest(),
        )
    return None


class PluginRegistry:
    def __init__(self, *, runtime_dir: Path | None = None) -> None:
        self._runtime_dir = runtime_dir
        self._owns_temp_runtime = runtime_dir is None
        self._temp_dir_obj: tempfile.TemporaryDirectory[str] | None = None
        self._plugins: dict[str, GamePlugin] = {}
        self._manual_plugins: dict[str, GamePlugin] = {}
        self._entries_by_path: dict[Path, LoadedPluginEntry] = {}

    def _ensure_runtime_dir(self) -> Path:
        if self._runtime_dir is None:
            self._temp_dir_obj = tempfile.TemporaryDirectory(prefix="steam_ai_gateway_plugins_")
            self._runtime_dir = Path(self._temp_dir_obj.name)
        self._runtime_dir.mkdir(parents=True, exist_ok=True)
        return self._runtime_dir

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
    def _load_py_plugin_from_bytes(file_path: Path, source_bytes: bytes) -> GamePlugin:
        module_name = f"steam_ai_gateway_plugin_{_sanitize_ident(file_path.stem)}"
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

    @staticmethod
    def _load_zip_main_module(
        extract_dir: Path,
        *,
        stem: str,
        digest: str,
        zip_name: str,
    ) -> tuple[GamePlugin, str]:
        main_path = extract_dir / "main.py"
        if not main_path.is_file():
            raise ValueError(f"Plugin archive '{zip_name}' must contain a root 'main.py'")

        pkg_name = f"steam_ai_gateway_zip_{_sanitize_ident(stem)}_{digest[:12]}"
        try:
            pkg_mod = types.ModuleType(pkg_name)
            pkg_mod.__file__ = str(extract_dir / "__init__.py")
            pkg_mod.__path__ = [str(extract_dir)]
            pkg_mod.__package__ = pkg_name
            sys.modules[pkg_name] = pkg_mod

            main_mod_name = f"{pkg_name}.main"
            spec = importlib.util.spec_from_file_location(main_mod_name, main_path)
            if spec is None:
                raise RuntimeError(f"Cannot build module spec for '{main_path}'")
            main_mod = importlib.util.module_from_spec(spec)
            main_mod.__package__ = pkg_name
            main_mod.__file__ = str(main_path)
            sys.modules[main_mod_name] = main_mod

            source_bytes = main_path.read_bytes()
            code = compile(source_bytes, str(main_path), "exec")
            exec(code, main_mod.__dict__)

            factory = getattr(main_mod, "create_plugin", None)
            if not callable(factory):
                raise ValueError(
                    f"Plugin archive '{zip_name}' main.py must define a 'create_plugin()' function"
                )
            return factory(), pkg_name
        except Exception:
            _cleanup_sys_modules(pkg_name)
            raise

    def close(self) -> None:
        for entry in self._entries_by_path.values():
            _cleanup_sys_modules(entry.module_prefix)
        if self._temp_dir_obj is not None:
            self._temp_dir_obj.cleanup()
            self._temp_dir_obj = None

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

    def _find_entry_by_name(self, plugin_name: str) -> LoadedPluginEntry | None:
        for entry in self._entries_by_path.values():
            if entry.plugin_name == plugin_name:
                return entry
        return None

    def get_file_hash(self, plugin_name: str) -> str | None:
        entry = self._find_entry_by_name(plugin_name)
        return entry.sha256 if entry is not None else None

    def get_file_path(self, plugin_name: str) -> Path | None:
        entry = self._find_entry_by_name(plugin_name)
        return entry.file_path if entry is not None else None

    def get_icon(self, plugin_name: str) -> PluginIcon | None:
        entry = self._find_entry_by_name(plugin_name)
        return entry.icon if entry is not None else None

    def get_plugin_dir(self, plugin_name: str) -> Path | None:
        entry = self._find_entry_by_name(plugin_name)
        return entry.plugin_dir if entry is not None else None

    def get_package_format(self, plugin_name: str) -> Literal["py", "zip", "manual"] | None:
        entry = self._find_entry_by_name(plugin_name)
        if entry is not None:
            return entry.package_format
        if plugin_name in self._manual_plugins:
            return "manual"
        return None

    def load_from_directory(self, directory: Path) -> list[str]:
        result = self.reload_from_directory(directory)
        return sorted([*result.added, *result.updated, *result.unchanged])

    def reload_from_directory(self, directory: Path) -> PluginReloadResult:
        """按文件 SHA-256 哈希增量重载 .py 与 .zip 插件；任意单文件失败时回滚并保持旧注册表不变。"""
        if not directory.exists():
            logger.warning("Plugins directory does not exist: %s", directory)
            old_entries = list(self._entries_by_path.values())
            removed = tuple(sorted(entry.plugin_name for entry in old_entries))
            self._entries_by_path = {}
            self._plugins = dict(self._manual_plugins)
            for old in old_entries:
                _cleanup_sys_modules(old.module_prefix)
                _cleanup_dir(old.extract_dir)
            return PluginReloadResult(added=(), updated=(), removed=removed, unchanged=())
        if not directory.is_dir():
            raise ValueError(f"Plugins path is not a directory: {directory}")

        next_by_path: dict[Path, LoadedPluginEntry] = {}
        next_by_name: dict[str, GamePlugin] = dict(self._manual_plugins)
        added: list[str] = []
        updated: list[str] = []
        unchanged: list[str] = []

        staged_dirs: list[Path] = []
        staged_prefixes: list[str] = []

        candidates = sorted(
            p
            for p in directory.iterdir()
            if p.is_file() and not p.name.startswith("_") and p.suffix.lower() in (".py", ".zip")
        )

        try:
            for file_path in candidates:
                resolved = file_path.resolve()
                source_bytes = resolved.read_bytes()
                digest = hashlib.sha256(source_bytes).hexdigest()
                old_entry = self._entries_by_path.get(resolved)

                if old_entry is not None and old_entry.sha256 == digest:
                    entry = old_entry
                    unchanged.append(entry.plugin_name)
                elif resolved.suffix.lower() == ".py":
                    plugin = self._load_py_plugin_from_bytes(resolved, source_bytes)
                    manifest = self._validate_plugin(plugin)
                    name = manifest.name.strip()
                    entry = LoadedPluginEntry(
                        file_path=resolved,
                        sha256=digest,
                        plugin_name=name,
                        plugin=plugin,
                        package_format="py",
                        plugin_dir=resolved.parent,
                    )
                    if old_entry is None:
                        added.append(name)
                    else:
                        updated.append(name)
                else:
                    runtime_root = self._ensure_runtime_dir()
                    extract_dir = runtime_root / f"{_sanitize_ident(resolved.stem)}_{digest[:12]}"
                    _cleanup_dir(extract_dir)
                    staged_dirs.append(extract_dir)
                    _safe_extract_zip(source_bytes, extract_dir, zip_name=resolved.name)
                    icon = _load_icon_from_dir(extract_dir, zip_name=resolved.name)
                    plugin, pkg_prefix = self._load_zip_main_module(
                        extract_dir,
                        stem=resolved.stem,
                        digest=digest,
                        zip_name=resolved.name,
                    )
                    staged_prefixes.append(pkg_prefix)
                    manifest = self._validate_plugin(plugin)
                    name = manifest.name.strip()
                    entry = LoadedPluginEntry(
                        file_path=resolved,
                        sha256=digest,
                        plugin_name=name,
                        plugin=plugin,
                        package_format="zip",
                        plugin_dir=extract_dir,
                        extract_dir=extract_dir,
                        module_prefix=pkg_prefix,
                        icon=icon,
                    )
                    if old_entry is None:
                        added.append(name)
                    else:
                        updated.append(name)

                if entry.plugin_name in next_by_name:
                    raise ValueError(f"Duplicate plugin name: '{entry.plugin_name}'")

                next_by_path[resolved] = entry
                next_by_name[entry.plugin_name] = entry.plugin
        except Exception:
            for prefix in staged_prefixes:
                _cleanup_sys_modules(prefix)
            for d in staged_dirs:
                _cleanup_dir(d)
            raise

        prev_entries = self._entries_by_path
        removed = sorted(
            old_entry.plugin_name
            for old_path, old_entry in prev_entries.items()
            if old_path not in next_by_path
        )

        self._entries_by_path = next_by_path
        self._plugins = next_by_name

        # 释放被替换或已删除的旧插件运行时目录与模块命名空间
        kept_entries = set(next_by_path.values())
        for old_entry in prev_entries.values():
            if old_entry not in kept_entries:
                _cleanup_sys_modules(old_entry.module_prefix)
                _cleanup_dir(old_entry.extract_dir)

        return PluginReloadResult(
            added=tuple(sorted(added)),
            updated=tuple(sorted(updated)),
            removed=tuple(removed),
            unchanged=tuple(sorted(unchanged)),
        )
