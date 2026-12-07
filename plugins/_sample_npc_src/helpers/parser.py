import json
from typing import Any


def parse_json_reply(raw_text: str, fallback_mood: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_text)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    return {"reply": raw_text, "mood": fallback_mood}
