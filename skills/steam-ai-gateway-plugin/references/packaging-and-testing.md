# Packaging, Starter Templates, and Testing Reference

## 1. Zip Security and Registry Rules (`PluginRegistry`)

`PluginRegistry` scans `plugins/` for top-level `*.py` and `*.zip` files (subdirectories such as `plugins/_<name>_src/` are ignored at runtime).

Enforced archive limits:
- Root `main.py` is mandatory and must define `create_plugin()`.
- `MAX_ZIP_ENTRIES = 200`
- `MAX_ZIP_FILE_BYTES = 4 MiB`
- `MAX_ZIP_TOTAL_BYTES = 20 MiB`
- `MAX_ICON_BYTES = 256 KiB` (`icon.ico` checked for `\x00\x00\x01\x00`, `icon.png` checked for `\x89PNG\r\n\x1a\n`; if both exist, `icon.ico` is checked first).
- Symlinks, absolute paths, drive prefixes, and `..` path segments are rejected.
- Hot reload uses SHA-256 hashing of the `.py` / `.zip` file; unchanged plugins keep their existing Python instances.

Import conventions inside `.zip` plugins:
- Import sibling helper modules with relative imports (`from .helpers.parsers import ...`).
- Read bundled data files via `Path(__file__).parent / "data" / "..."` (or `ctx.plugin_dir / "data" / "..."`).

## 2. Minimal Non-Streaming Structured JSON Plugin Skeleton

```python
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field

from steam_ai_gateway.core.exceptions import GatewayError
from steam_ai_gateway.plugins_core.contracts import (
    BaseGamePlugin,
    ChatMessage,
    LLMSlotSpec,
    PluginContext,
    PluginManifest,
)
from steam_ai_gateway.plugins_core.utils import clean_single_line, extract_json_object
from steam_ai_gateway.schemas.common import StrictRequestModel

RESPONSE_SCHEMA: dict[str, Any] = {
    "name": "game_decision",
    "schema": {
        "type": "object",
        "properties": {"choice": {"type": "string", "enum": ["a", "b"]}},
        "required": ["choice"],
        "additionalProperties": False,
    },
}

CleanShortText = Annotated[
    str,
    Field(max_length=64),
    AfterValidator(lambda v: clean_single_line(v, 64, strip_backticks=True)),
]


class MyGamePayload(StrictRequestModel):
    action: Literal["decide", "probe"]
    state_label: CleanShortText = ""
    stream: Literal[False] = False


class MyGamePlugin(BaseGamePlugin):
    manifest = PluginManifest(
        name="my_game",
        display_name="My Game AI",
        version="0.1.0",
        author="my-studio",
        description="Structured decision plugin for My Game.",
        allowed_app_ids=(480,),
        llm_slots=(
            LLMSlotSpec(
                slot="decide",
                description="Fast structured game decision",
                default_temperature=0.2,
                default_max_tokens=128,
                supports_stream=False,
            ),
        ),
        supports_stream=False,
    )

    def __init__(self) -> None:
        self._system_prompt = (
            (Path(__file__).parent / "data" / "system.md").read_text(encoding="utf-8").strip()
        )

    async def handle(self, payload: dict[str, Any], ctx: PluginContext) -> dict[str, Any]:
        req = MyGamePayload.model_validate(payload)
        result = await ctx.llm.complete(
            slot="decide",
            messages=[
                ChatMessage(role="system", content=self._system_prompt),
                ChatMessage(
                    role="user",
                    content=json.dumps({"state_label": req.state_label}, ensure_ascii=False),
                ),
            ],
            response_schema=RESPONSE_SCHEMA,
            reasoning_effort="none",
            adaptive_params=True,
            reset_param_cache=(req.action == "probe"),
        )
        parsed = extract_json_object(result.content)
        if not parsed or parsed.get("choice") not in ("a", "b"):
            raise GatewayError(502, "INVALID_LLM_OUTPUT", "Model returned invalid choice")
        return {
            "choice": parsed["choice"],
            "model_alias": result.model_alias,
            "usage": {
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
            },
        }


def create_plugin() -> MyGamePlugin:
    return MyGamePlugin()
```

## 3. Pytest Integration Test Pattern

Place tests in `tests/test_<name>_plugin.py` using fixtures from `tests/conftest.py`:

```python
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from steam_ai_gateway.clients.llm import LLMCompletionOutput
from steam_ai_gateway.repositories.plugin import PluginConfigRepository
from tests.conftest import login_admin_api, login_player


async def activate_plugin(app: FastAPI, plugin_name: str, alias: str = "fast") -> None:
    async with app.state.session_factory() as session:
        cfg = await PluginConfigRepository(session).get_by_app_and_name(480, plugin_name)
        assert cfg is not None
        cfg.is_active = True
        for binding in cfg.llm_bindings:
            binding.model_alias = alias
            binding.is_active = True
        await session.commit()


@pytest.mark.asyncio
async def test_plugin_end_to_end(
    gateway_app: FastAPI,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await activate_plugin(gateway_app, "my_game")
    _, headers = await login_player(client, app_id=480, steam_id="76561198000000201")

    async def fake_complete(**kwargs: Any) -> LLMCompletionOutput:
        return LLMCompletionOutput(
            content='{"choice":"a"}',
            model_alias=kwargs["model_alias"],
            channel_name="stub",
            prompt_tokens=20,
            completion_tokens=5,
            cost_usd=Decimal("0"),
        )

    monkeypatch.setattr(gateway_app.state.llm_router, "complete", fake_complete)
    resp = await client.post("/api/game/my_game", headers=headers, json={"action": "decide"})
    assert resp.status_code == 200
    assert resp.json()["choice"] == "a"
```

Checklist of cases to test:
1. Registry discovery (`registry.get("<name>")`, `get_package_format`, `get_icon`, `/api/admin/plugins/<name>/icon`).
2. Happy paths for all actions/slots and prompt assembly assertions.
3. Invalid payload fields (`422`), streaming rejection (`400 STREAM_NOT_SUPPORTED`) or SSE stream events, invalid LLM JSON (`502 INVALID_LLM_OUTPUT`).
4. Adaptive fallback + cache reuse + `gateway_app.state.llm_router.reload_channels([])` cache invalidation (when `adaptive_params=True`).
5. `plugin_settings` `extra_body` and `<slot>_extra_body` passthrough when used.
