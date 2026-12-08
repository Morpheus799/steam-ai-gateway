from typing import Any

from steam_ai_gateway.plugins_core.utils import extract_json_object


def parse_json_reply(raw_text: str, fallback_mood: str) -> dict[str, Any]:
    parsed = extract_json_object(raw_text)
    if parsed is not None:
        return parsed
    return {"reply": raw_text, "mood": fallback_mood}
