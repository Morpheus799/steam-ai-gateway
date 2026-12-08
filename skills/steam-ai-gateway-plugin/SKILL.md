---
name: steam-ai-gateway-plugin
description: >-
  Use this skill when creating, refactoring, packaging, testing, or debugging game plugins
  (.py or .zip) for steam-ai-gateway, or when migrating direct-LLM game client logic into a
  steam-ai-gateway server-side plugin.
---

# Steam AI Gateway Plugin Development

Follow this workflow when authoring or updating a game plugin for `steam-ai-gateway`.

For full SDK signatures and HTTP/SSE specs, read [contracts-and-api.md](./references/contracts-and-api.md).
For zip limits, starter skeletons, and pytest patterns, read [packaging-and-testing.md](./references/packaging-and-testing.md).

## Step 1: Choose Package Format and Layout

- Use a single `.py` file (`plugins/<name>.py`) only when the plugin needs no external data files, helper modules, or custom icon.
- Use a `.zip` package (`plugins/_<name>_src/` packed to `plugins/<name>.zip`) whenever the plugin ships prompt templates, helper modules, or a WebUI icon:

```text
plugins/_<name>_src/
├── main.py            # required: defines create_plugin()
├── icon.png           # recommended: 64x64 or 128x128 PNG (<= 256 KiB)
├── helpers/
│   ├── __init__.py
│   └── ...            # imported via relative imports (from .helpers...)
└── data/
    └── ...            # read via Path(__file__).parent / "data" / ...
```

## Step 2: Declare Manifest and LLM Slots

- Inherit from `BaseGamePlugin` (`steam_ai_gateway.plugins_core.contracts`) when `supports_stream=False` so non-streaming plugins do not write a dummy `handle_stream`.
- Declare `manifest = PluginManifest(...)` with:
  - `name`: lowercase `snake_case`, unique across `plugins/`.
  - `allowed_app_ids`: non-empty tuple of allowed Steam AppIDs (for example `(480,)`).
  - `llm_slots`: tuple of `LLMSlotSpec` separating distinct roles (for example fast turn decision vs long review/summary) with explicit `default_temperature`, `default_max_tokens`, `supports_stream`, `supports_image`, `supports_audio`, `default_reasoning_effort` (`None | "none" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max" | "auto"`), and optional slot-level context settings (`context_mode="none" | "server_session" | "encrypted_client"`, `anti_rollback=False`, `max_context_bytes=None`, `max_history_turns=None`).
  - `supports_stream`: set `False` unless `handle_stream` is implemented.
- Expose `def create_plugin() -> <PluginClass>:` at module level in `main.py`.

## Step 3: Define Strict Input Validation

- Subclass `StrictRequestModel` (`steam_ai_gateway.schemas.common`) for all payload models (`extra="forbid"`, `str_strip_whitespace=True`).
- Reuse `ImageInput` and `AudioInput` (`steam_ai_gateway.schemas.common`) when accepting multimodal inputs.
- Use `Annotated[str, Field(max_length=N), AfterValidator(...)]` with `clean_single_line` (`steam_ai_gateway.plugins_core.utils`) instead of repeating identical `@field_validator` methods across models.
- Let Pydantic `ValidationError` propagate from `handle` / `handle_stream`; `GatewayService` converts it to HTTP `422` (`VALIDATION_ERROR`).

## Step 4: Implement `handle` (and Optional `handle_stream`)

- Route all model calls through `ctx.llm.complete(...)` or `ctx.llm.stream(...)`. Never instantiate `httpx`, `openai`, `anthropic`, `google-genai`, or `any_llm` clients directly inside a plugin.
- **Structured JSON and non-thinking fast calls**:
  - Pass `response_schema=<schema_dict>`, `reasoning_effort="none"`, and `adaptive_params=True` to `ctx.llm.complete(...)`.
  - Pass `reset_param_cache=True` on probe/diagnostic actions so capability negotiation re-runs on demand.
  - Do not reimplement parameter fallback loops, capability caches, or `plugin_settings["extra_body"]` / `plugin_settings[f"{slot}_extra_body"]` merging inside plugins; `ScopedLLMClient` and `LLMRouterService` handle all of these and invalidate caches automatically on `reload_channels`.
- **`player_input` risk-control rule**:
  - Pass actual free-form player text to `player_input=` for chat/dialogue slots so length limits and duplicate-input throttling protect the gateway.
  - Pass `player_input=""` (default) for structured game-state JSON, `probe`, or `warmup` actions so repeated state transitions do not trigger duplicate-input throttling.
- **Output parsing and guardrails**:
  - Use `extract_json_object` and `clean_single_line` from `steam_ai_gateway.plugins_core.utils` instead of writing custom code-fence strippers.
  - Validate game-specific invariants (legal enum values, bounded lists, valid entity IDs) and raise `GatewayError(status_code=502, code="INVALID_LLM_OUTPUT", message=...)` when LLM output cannot be repaired safely.
- **Multi-turn context modes (server-side or encrypted client-side)**:
  - Declare `context_mode` on `LLMSlotSpec` (`"none"`, `"server_session"`, or `"encrypted_client"`) and access the slot-scoped store via `store = ctx.slot_session("<slot>")` (reusing `get_history`, `append_turn`, `replace_history`, `clear`).
  - With `context_mode="encrypted_client"`: the gateway strips top-level `_contexts` from the client payload before plugin validation, decrypts and verifies AES-256-GCM AEAD + optional DB `anti_rollback` hash on read, and attaches updated sealed blobs in non-streaming response `_contexts` or SSE `event: done` `contexts`. No idle TTL, max lifetime, max total turns, concurrent session limit, or turn-count history trimming applies; plugins own history trimming/summarization via `store.replace_history(...)`, and only `max_context_bytes` (defaulting to `settings.default_max_context_bytes`) bounds payload size (`422 CONTEXT_TOO_LARGE` when exceeded).
  - With `context_mode="server_session"`: `store` persists turns in Redis (lifecycle limits come from the plugin's admin policy; clients create/delete sessions via `/api/game/<plugin>/sessions` with optional `?slot=<slot>` when multiple `server_session` slots exist). With `"none"`, `store` is a `NullSessionStore` no-op.

## Step 5: Package, Test, and Verify

1. **Icon**: Prefer a single 64×64 or 128×128 `icon.png` (`<= 256 KiB`) rather than a multi-resolution `.ico` binary.
2. **Pack and validate zip**: Run [pack_plugin.py](./scripts/pack_plugin.py):

   ```bash
   uv run python "<path-to-skill>/scripts/pack_plugin.py" plugins/_<name>_src plugins/<name>.zip
   ```

3. **Write integration tests** under `tests/test_<name>_plugin.py` (see [packaging-and-testing.md](./references/packaging-and-testing.md)) covering:
   - Plugin discovery, manifest slots, package format, and `/api/admin/plugins/<name>/icon`.
   - Happy paths for every action/slot by monkeypatching `gateway_app.state.llm_router.complete` (and `stream` if supported).
   - Payload validation (`422`), streaming rejection (`400 STREAM_NOT_SUPPORTED`) or SSE events, and unparseable LLM output (`502 INVALID_LLM_OUTPUT`).
   - Adaptive parameter fallback and cache invalidation when using `adaptive_params=True`.
4. **Run full checks**:

   ```bash
   uv run ruff format src plugins tests
   uv run ruff check .
   uv run ruff format --check src plugins tests
   uv run pytest -q
   ```

## Guardrails

- The gateway strictly supports only 3 upstream protocols: `openai`, `anthropic`, and `gemini`. Never add protocol-specific workarounds for other providers in a plugin.
- Never pass gateway-managed parameters (`model`, `messages`, `api_key`, `api_base`, `provider`, `stream`, `max_tokens`, `http_client`, etc.) in `llm_kwargs` or `extra_body`, nor auth headers (`authorization`, `x-api-key`, `x-goog-api-key`, `host`) in `extra_headers`.
- Never load secrets or `.env` files inside a plugin; read admin-configured parameters from `ctx.plugin_settings` or `ctx.slot_configs`.
- Whenever editing `plugins/_<name>_src/`, always repack `plugins/<name>.zip` before running tests or deploying, because `PluginRegistry` loads `.py` and `.zip` files directly from `plugins/`.
