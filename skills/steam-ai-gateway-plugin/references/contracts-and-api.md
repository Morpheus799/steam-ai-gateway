# Steam AI Gateway Plugin Contracts and API Reference

## 1. Core Contracts (`steam_ai_gateway.plugins_core.contracts`)

### Manifest and Slot Specs

- `PluginManifest(name, display_name, version, author, description, allowed_app_ids, llm_slots, supports_stream=True)`
  - `allowed_app_ids: tuple[int, ...]` (must be non-empty)
  - `llm_slots: tuple[LLMSlotSpec, ...]` (must be non-empty, unique `slot` names)
- `LLMSlotSpec(slot, description, default_temperature=0.7, default_max_tokens=512, supports_stream=False, supports_image=False, supports_audio=False, default_reasoning_effort=None, context_mode="none", anti_rollback=False, max_context_bytes=None, max_history_turns=None)`
  - `default_reasoning_effort: ReasoningEffort | None = None` (applied by `ScopedLLMClient` when the plugin omits explicit `reasoning_effort`, and displayed on the WebUI slot card)
  - `context_mode: Literal["none", "server_session", "encrypted_client"] = "none"`
  - `anti_rollback: bool = False` (only for `encrypted_client`; persists `last_hash` + `prev_hash` per `(app_id, steam_id, plugin_name, slot, session_id)` in DB)
  - `max_context_bytes: int | None = None` (falls back to `settings.default_max_context_bytes`; hard payload byte limit, never silently trims encrypted history)
  - `max_history_turns: int | None = None` (optional per-slot sliding-window override for `server_session` slots only; ignored for `encrypted_client`, where plugins own history trimming via `replace_history`)
- `BaseGamePlugin`: inherit when `supports_stream=False` to get default `handle_stream` raising `GatewayError(400, "STREAM_NOT_SUPPORTED", ...)`.

### Messages and Multimodal Parts

- `ChatMessage(role: Literal["system", "user", "assistant"], content: str | Sequence[TextPart | ImagePart | AudioPart])`
- `TextPart(text: str)`
- `ImagePart(mime_type: Literal["image/jpeg", "image/png", "image/webp", "image/gif"], data_base64: str, detail: Literal["auto", "low", "high"] = "auto")`
- `AudioPart(format: Literal["wav", "mp3", "ogg", "flac", "m4a", "webm"], data_base64: str)`
  - Note: Anthropic protocol rejects audio input with `AUDIO_INPUT_NOT_SUPPORTED`; the gateway router automatically fails over to another healthy channel under the same `model_alias` (such as Gemini or OpenAI) when configured.

### Runtime Context (`PluginContext`)

| Field | Type | Description |
| :--- | :--- | :--- |
| `request_id` | `str` | Request trace ID |
| `app_id` | `int` | Authenticated Steam AppID |
| `steam_id` | `str` | Authenticated SteamID |
| `plugin_name` | `str` | Invoked plugin name |
| `max_input_chars` | `int` | Plugin-level input length cap |
| `plugin_settings` | `dict[str, Any]` | Admin-configured JSON settings for this `(app_id, plugin_name)` |
| `slot_configs` | `dict[str, dict[str, Any]]` | Per-slot `risk_config` maps from active `PluginLLMBinding` rows |
| `session_store` | `SessionStoreProtocol` | Convenience alias to the sole stateful slot's store (when a plugin declares exactly 1 `server_session` or `encrypted_client` slot), else `NullSessionStore` |
| `slot_sessions` / `slot_session(slot)` | `dict[str, SessionStoreProtocol]` | Slot-scoped context store (`EncryptedSessionStore` / slot `RedisSessionStore` / `NullSessionStore`) |
| `llm` | `LLMClientProtocol` | Scoped LLM handle enforcing slot ACL, quota, RPM/TPM, multimodal limits, usage billing |
| `plugin_dir` | `Path \| None` | Extracted directory (`.zip`) or parent directory (`.py`) |

### `ctx.llm` Signatures

```python
result: LLMResult = await ctx.llm.complete(
    slot="turn",
    messages=messages,
    player_input="",  # checked by length + duplicate-input throttle when non-empty
    response_format=None,  # e.g. {"type": "json_object"}
    response_schema=None,  # overrides binding.response_schema; {"name": ..., "schema": ...}
    reasoning_effort=None,  # "none"|"minimal"|"low"|"medium"|"high"|"xhigh"|"max"|"auto"
    extra_body=None,  # merged on top of plugin_settings["extra_body"] and f"{slot}_extra_body"
    extra_headers=None,  # forbidden auth headers are rejected
    adaptive_params=False,  # True enables 3-step parameter negotiation + router-level cache
    reset_param_cache=False,  # True clears cached capability before negotiating (use for probe)
    **llm_kwargs,  # non-reserved provider kwargs
)

async for delta in ctx.llm.stream(
    slot="chat",
    messages=messages,
    player_input=player_text,
    response_format=None,
    reasoning_effort=None,
    extra_body=None,
    extra_headers=None,
    **llm_kwargs,
):
    yield {"delta": delta}
```

`LLMResult` fields: `content: str`, `slot: str`, `model_alias: str`, `prompt_tokens: int`, `completion_tokens: int`, `reasoning: str | None`.

## 2. Built-in Utilities (`steam_ai_gateway.plugins_core.utils`)

- `strip_code_fence(text: str) -> str`: strips leading/trailing Markdown fences (including ```` ```json ````).
- `extract_json_object(raw_text: str) -> dict[str, Any] | None`: strips fences, tries `json.loads`, falls back to outermost `{...}` substring extraction, returns `dict` or `None`.
- `clean_single_line(raw: Any, max_len: int = 0, *, strip_backticks: bool = False) -> str`: normalizes `\r`/`\n`/`\t` to spaces, optionally removes backticks, strips whitespace, truncates to `max_len` when `> 0`.

## 3. Shared Schemas and Exceptions

- `steam_ai_gateway.schemas.common`:
  - `StrictRequestModel`: `ConfigDict(extra="forbid", str_strip_whitespace=True)`
  - `ImageInput(mime_type, data_base64, detail="auto")`
  - `AudioInput(format, data_base64)`
- `steam_ai_gateway.core.exceptions.GatewayError(status_code: int, code: str, message: str)`:
  - Standard plugin-raised error codes:
    - `400 STREAM_NOT_SUPPORTED` (handled automatically by `GatewayService` / `BaseGamePlugin`)
    - `422 VALIDATION_ERROR` (converted automatically from Pydantic `ValidationError`)
    - `502 INVALID_LLM_OUTPUT` (raise when model output fails game-specific validation)

## 4. Gateway-Managed `plugin_settings` Keys and Guardrails

`ScopedLLMClient` automatically reads these keys from `plugin_settings` (configured in WebUI):

- `extra_body: dict`: merged into every slot call (`complete` and `stream`).
- `<slot>_extra_body: dict`: overrides `extra_body` for `<slot>`.
- `disable_thinking: bool`: used when `adaptive_params=True` (defaults to `reasoning_effort == "none"`).
- `response_format_mode: "auto" | "json_object" | "json_schema" | "none"`: overrides automatic `response_format` negotiation when `adaptive_params=True`.

Forbidden passthrough keys (rejected with HTTP `400 INVALID_LLM_PARAMETER`):
- `llm_kwargs`: `model`, `model_id`, `messages`, `api_key`, `api_base`, `provider`, `stream`, `stream_options`, `timeout`, `max_tokens`, `max_completion_tokens`, `http_client`, `http_options`, `client_args`, `unified_exceptions`, `max_retries`.
- `extra_body`: `model`, `messages`, `stream`, `max_tokens`, `max_completion_tokens`.
- `extra_headers` (case-insensitive): `authorization`, `x-api-key`, `x-goog-api-key`, `host`.

## 5. Game Client HTTP and SSE Protocol

- **Steam auth**: `POST /api/auth/steam` with `{"app_id": 480, "ticket": "...", "plugin_name": "<name>"}` -> `{"access_token": "...", "token_type": "bearer", "expires_in": ...}`. Player JWTs are single-active per `(app_id, steam_id)`: exchanging a new ticket supersedes the previous JWT immediately when idle; if an SSE stream started by the previous JWT is still in progress, only the first ticket exchange is permitted (additional exchanges during the same active stream return HTTP `409 STREAM_REFRESH_LIMIT`), the stream completes uninterrupted, and `/api/game/*` keeps accepting that previous JWT until the in-flight stream ends (after which it returns HTTP `401 AUTH_FAILED`).
- **Invoke plugin**: `POST /api/game/<plugin_name>` with `Authorization: Bearer <token>`:
  - Accepts `application/json` or `multipart/form-data` (`payload` JSON field + `images`/`audios` file uploads).
  - For slots declaring `context_mode="encrypted_client"`: clients send `"_contexts": {"<slot>": "<v1.kid.blob>"}` at top level (stripped before plugin schema validation).
  - When `payload["stream"]` is `False` (default): returns the JSON dict from `plugin.handle(payload, ctx)`, merged with `"_contexts": {"<slot>": "<new_blob_or_null>"}` whenever any encrypted slot was mutated or cleared.
  - When `payload["stream"]` is `True`: returns `text/event-stream` with `event: delta` (each yielded dict from `handle_stream`), `event: done` (`{"request_id": ..., "contexts": {...}}` when encrypted slots changed), or `event: error` (`{"code", "message", "request_id"}`).
  - Context-specific error codes: `400 INVALID_CONTEXT_TOKEN` (tampered/wrong scope/unknown key), `409 CONTEXT_ROLLBACK_DETECTED` (`anti_rollback=True` hash mismatch), `422 CONTEXT_TOO_LARGE` (exceeds `max_context_bytes`).
- **Sessions** (requires at least one slot declaring `context_mode="server_session"`):
  - `POST /api/game/<plugin_name>/sessions[?slot=<slot>]` -> `201 {"session_id", "idle_ttl_seconds"}` (`slot` optional when only 1 `server_session` slot exists)
  - `DELETE /api/game/<plugin_name>/sessions/<session_id>[?slot=<slot>]` -> `200 {"session_id", "deleted"}`
