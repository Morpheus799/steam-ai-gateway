import json
from typing import Any


def strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        first_newline = cleaned.find("\n")
        if first_newline != -1:
            cleaned = cleaned[first_newline + 1 :]
        else:
            cleaned = cleaned[3:].strip()
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return cleaned.strip()


def extract_json_object(raw_text: str) -> dict[str, Any] | None:
    content = strip_code_fence(raw_text)
    if not content:
        return None
    for candidate in (content, _slice_json_object(content)):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _slice_json_object(text: str) -> str:
    start_idx = text.find("{")
    end_idx = text.rfind("}")
    if start_idx == -1 or end_idx <= start_idx:
        return ""
    return text[start_idx : end_idx + 1]


def clean_single_line(raw: Any, max_len: int = 0, *, strip_backticks: bool = False) -> str:
    if raw is None:
        return ""
    cleaned = str(raw).replace("\r", " ").replace("\n", " ").replace("\t", " ")
    if strip_backticks:
        cleaned = cleaned.replace("`", "")
    cleaned = cleaned.strip()
    if max_len > 0 and len(cleaned) > max_len:
        return cleaned[:max_len]
    return cleaned
