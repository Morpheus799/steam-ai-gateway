from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from steam_ai_gateway.core.exceptions import GatewayError

ImageMimeType = Literal["image/jpeg", "image/png", "image/webp", "image/gif"]
ImageDetail = Literal["auto", "low", "high"]
AudioFormat = Literal["wav", "mp3", "ogg", "flac", "m4a", "webm"]
PluginIconMimeType = Literal["image/x-icon", "image/png"]
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max", "auto"]
ResponseFormatMode = Literal["json_object", "json_schema", "none"]
SlotContextMode = Literal["none", "server_session", "encrypted_client"]


@dataclass(frozen=True, slots=True)
class PluginIcon:
    data: bytes
    mime_type: PluginIconMimeType
    sha256: str


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    mime_type: ImageMimeType
    data_base64: str
    detail: ImageDetail = "auto"


@dataclass(frozen=True, slots=True)
class AudioPart:
    format: AudioFormat
    data_base64: str


ContentPart = TextPart | ImagePart | AudioPart
MessageContent = str | Sequence[ContentPart]


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: MessageContent


@dataclass(frozen=True, slots=True)
class LLMSlotSpec:
    slot: str
    description: str
    default_temperature: float = 0.7
    default_max_tokens: int = 512
    supports_stream: bool = False
    supports_image: bool = False
    supports_audio: bool = False
    default_reasoning_effort: ReasoningEffort | None = None
    context_mode: SlotContextMode = "none"
    anti_rollback: bool = False
    max_context_bytes: int | None = None
    max_history_turns: int | None = None


@dataclass(frozen=True, slots=True)
class PluginManifest:
    name: str
    display_name: str
    version: str
    author: str
    description: str
    allowed_app_ids: tuple[int, ...]
    llm_slots: tuple[LLMSlotSpec, ...]
    supports_stream: bool = True

    @property
    def slot_names(self) -> frozenset[str]:
        return frozenset(spec.slot for spec in self.llm_slots)


@dataclass(frozen=True, slots=True)
class LLMResult:
    content: str
    slot: str
    model_alias: str
    prompt_tokens: int
    completion_tokens: int
    reasoning: str | None = None


class LLMClientProtocol(Protocol):
    async def complete(
        self,
        slot: str,
        messages: list[ChatMessage],
        *,
        player_input: str = "",
        response_format: dict[str, Any] | None = None,
        response_schema: dict[str, Any] | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        extra_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        adaptive_params: bool = False,
        reset_param_cache: bool = False,
        **llm_kwargs: Any,
    ) -> LLMResult: ...

    def stream(
        self,
        slot: str,
        messages: list[ChatMessage],
        *,
        player_input: str = "",
        response_format: dict[str, Any] | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        extra_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        **llm_kwargs: Any,
    ) -> AsyncGenerator[str]: ...


class SessionStoreProtocol(Protocol):
    async def get_history(self, session_id: str) -> list[ChatMessage]: ...

    async def append_turn(self, session_id: str, user_text: str, assistant_text: str) -> None: ...

    async def replace_history(self, session_id: str, messages: list[ChatMessage]) -> None: ...

    async def clear(self, session_id: str) -> None: ...


class NullSessionStore:
    """无状态模式或未启用 Redis 会话时的空实现。"""

    async def get_history(self, session_id: str) -> list[ChatMessage]:
        return []

    async def append_turn(self, session_id: str, user_text: str, assistant_text: str) -> None:
        return None

    async def replace_history(self, session_id: str, messages: list[ChatMessage]) -> None:
        return None

    async def clear(self, session_id: str) -> None:
        return None


@dataclass(frozen=True, slots=True)
class PluginContext:
    request_id: str
    app_id: int
    steam_id: str
    plugin_name: str
    max_input_chars: int
    plugin_settings: dict[str, Any]
    session_store: SessionStoreProtocol
    llm: LLMClientProtocol
    slot_configs: dict[str, dict[str, Any]] = field(default_factory=dict)
    plugin_dir: Path | None = None
    slot_sessions: dict[str, SessionStoreProtocol] = field(default_factory=dict)

    def slot_session(self, slot: str) -> SessionStoreProtocol:
        return self.slot_sessions.get(slot, self.session_store)


class GamePlugin(Protocol):
    manifest: PluginManifest

    async def handle(self, payload: dict[str, Any], ctx: PluginContext) -> dict[str, Any]: ...

    def handle_stream(
        self, payload: dict[str, Any], ctx: PluginContext
    ) -> AsyncGenerator[dict[str, Any]]: ...


class BaseGamePlugin:
    """为非流式插件提供默认 handle_stream 实现的基类。"""

    manifest: PluginManifest

    async def handle_stream(
        self, payload: dict[str, Any], ctx: PluginContext
    ) -> AsyncGenerator[dict[str, Any]]:
        raise GatewayError(
            status_code=400,
            code="STREAM_NOT_SUPPORTED",
            message=f"Plugin '{self.manifest.name}' does not support streaming",
        )
        yield {}  # pragma: no cover
