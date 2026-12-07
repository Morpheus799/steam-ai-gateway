import json
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import httpx

from steam_ai_gateway.core.exceptions import GatewayError
from steam_ai_gateway.plugins_core.contracts import AudioPart, ChatMessage, ImagePart, TextPart

DEFAULT_OPENAI_BASE = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_BASE = "https://api.anthropic.com"
DEFAULT_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
ANTHROPIC_API_VERSION = "2023-06-01"

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({401, 403, 408, 409, 429})

AUDIO_FORMAT_TO_MIME: dict[str, str] = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "webm": "audio/webm",
}


@dataclass(frozen=True, slots=True)
class ChannelRuntime:
    id: int
    name: str
    model_alias: str
    provider_protocol: str
    upstream_model: str
    api_base: str | None
    api_key: str
    priority: int
    weight: int
    rpm_limit: int | None
    tpm_limit: int | None
    timeout_seconds: float
    input_price_per_1m_usd: Decimal
    output_price_per_1m_usd: Decimal


@dataclass(frozen=True, slots=True)
class AdapterCompletionResult:
    content: str
    prompt_tokens: int
    completion_tokens: int


@dataclass(frozen=True, slots=True)
class AdapterStreamChunk:
    delta: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    is_final: bool = False


class ChannelRequestError(Exception):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        status_code: int | None = None,
        client_error: GatewayError | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.client_error = client_error


def calculate_cost_usd(
    *,
    prompt_tokens: int,
    completion_tokens: int,
    input_price_per_1m_usd: Decimal,
    output_price_per_1m_usd: Decimal,
) -> Decimal:
    total = (
        Decimal(prompt_tokens) * input_price_per_1m_usd
        + Decimal(completion_tokens) * output_price_per_1m_usd
    ) / Decimal("1000000")
    return total.quantize(Decimal("0.000001"))


def _strip_data_uri_prefix(data_base64: str) -> str:
    cleaned = data_base64.strip()
    if cleaned.lower().startswith("data:") and "," in cleaned:
        return cleaned.split(",", 1)[1].strip()
    return cleaned


def _is_retryable_status(status_code: int) -> bool:
    return status_code in RETRYABLE_STATUS_CODES or status_code >= 500


async def _raise_for_http_error(resp: httpx.Response, *, channel_name: str) -> None:
    if resp.status_code < 400:
        return
    try:
        body_bytes = await resp.aread()
        excerpt = body_bytes.decode("utf-8", errors="replace")[:300]
    except Exception:
        excerpt = ""
    raise ChannelRequestError(
        f"Channel '{channel_name}' returned HTTP {resp.status_code}: {excerpt}",
        retryable=_is_retryable_status(resp.status_code),
        status_code=resp.status_code,
    )


def _extract_system_and_non_system(messages: list[ChatMessage]) -> tuple[str, list[ChatMessage]]:
    system_parts: list[str] = []
    other_messages: list[ChatMessage] = []
    for msg in messages:
        if msg.role == "system":
            if isinstance(msg.content, str):
                if msg.content:
                    system_parts.append(msg.content)
            else:
                for part in msg.content:
                    if isinstance(part, TextPart) and part.text:
                        system_parts.append(part.text)
        else:
            other_messages.append(msg)
    return "\n\n".join(system_parts), other_messages


class ProviderAdapter(Protocol):
    def build_request(
        self,
        *,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
        stream: bool,
    ) -> tuple[str, dict[str, str], dict[str, Any]]: ...

    async def complete(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AdapterCompletionResult: ...

    def stream(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AsyncGenerator[AdapterStreamChunk]: ...


class OpenAIAdapter:
    """默认 OpenAI Chat Completions 协议适配器（兼容 OpenAI/DeepSeek/OpenRouter/vLLM 等）。"""

    @staticmethod
    def _endpoint_url(api_base: str | None) -> str:
        base = (api_base or DEFAULT_OPENAI_BASE).strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    @staticmethod
    def _serialize_message(message: ChatMessage) -> dict[str, Any]:
        if isinstance(message.content, str):
            return {"role": message.role, "content": message.content}

        blocks: list[dict[str, Any]] = []
        for part in message.content:
            if isinstance(part, TextPart):
                blocks.append({"type": "text", "text": part.text})
            elif isinstance(part, ImagePart):
                pure_b64 = _strip_data_uri_prefix(part.data_base64)
                blocks.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{part.mime_type};base64,{pure_b64}",
                            "detail": part.detail,
                        },
                    }
                )
            elif isinstance(part, AudioPart):
                pure_b64 = _strip_data_uri_prefix(part.data_base64)
                blocks.append(
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": pure_b64,
                            "format": part.format,
                        },
                    }
                )
        return {"role": message.role, "content": blocks}

    def build_request(
        self,
        *,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
        stream: bool,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = self._endpoint_url(channel.api_base)
        headers = {
            "Authorization": f"Bearer {channel.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": channel.upstream_model,
            "messages": [self._serialize_message(m) for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if response_schema is not None:
            json_schema_obj = (
                response_schema
                if "name" in response_schema and "schema" in response_schema
                else {"name": "response", "schema": response_schema}
            )
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": json_schema_obj,
            }
        return url, headers, payload

    async def complete(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AdapterCompletionResult:
        url, headers, payload = self.build_request(
            channel=channel,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            stream=False,
        )
        try:
            resp = await client.post(
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(channel.timeout_seconds),
            )
        except httpx.HTTPError as exc:
            raise ChannelRequestError(
                f"Channel '{channel.name}' network error: {exc}",
                retryable=True,
            ) from exc

        await _raise_for_http_error(resp, channel_name=channel.name)
        data = resp.json()
        choices = data.get("choices") or []
        content = ""
        if choices:
            raw_content = (choices[0].get("message") or {}).get("content")
            if isinstance(raw_content, str):
                content = raw_content
            elif isinstance(raw_content, list):
                content = "".join(
                    str(item.get("text", ""))
                    for item in raw_content
                    if isinstance(item, dict) and item.get("type") == "text"
                )
        usage = data.get("usage") or {}
        return AdapterCompletionResult(
            content=content,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )

    async def stream(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AsyncGenerator[AdapterStreamChunk]:
        url, headers, payload = self.build_request(
            channel=channel,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            stream=True,
        )
        prompt_tokens = 0
        completion_tokens = 0
        completed = False
        try:
            async with client.stream(
                "POST",
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(channel.timeout_seconds),
            ) as resp:
                await _raise_for_http_error(resp, channel_name=channel.name)
                async for line in resp.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    data_str = stripped[5:].strip()
                    if data_str == "[DONE]":
                        completed = True
                        break
                    try:
                        event = json.loads(data_str)
                    except ValueError:
                        continue
                    if event.get("error"):
                        err = event["error"]
                        err_msg = (
                            err.get("message", str(err)) if isinstance(err, dict) else str(err)
                        )
                        raise ChannelRequestError(
                            f"OpenAI stream error: {err_msg}",
                            retryable=True,
                        )
                    choices = event.get("choices") or []
                    if choices:
                        first_choice = choices[0]
                        if first_choice.get("finish_reason"):
                            completed = True
                        delta_text = (first_choice.get("delta") or {}).get("content")
                        if isinstance(delta_text, str) and delta_text:
                            yield AdapterStreamChunk(delta=delta_text)
                    usage = event.get("usage")
                    if isinstance(usage, dict):
                        prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                        completion_tokens = int(usage.get("completion_tokens") or completion_tokens)
        except ChannelRequestError:
            raise
        except httpx.HTTPError as exc:
            raise ChannelRequestError(
                f"Channel '{channel.name}' stream network error: {exc}",
                retryable=True,
            ) from exc

        if not completed:
            raise ChannelRequestError(
                f"Channel '{channel.name}' OpenAI stream ended prematurely",
                retryable=True,
            )

        yield AdapterStreamChunk(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            is_final=True,
        )


class AnthropicAdapter:
    """Anthropic Messages API 协议适配器（/v1/messages，支持文本与图片）。"""

    @staticmethod
    def _endpoint_url(api_base: str | None) -> str:
        base = (api_base or DEFAULT_ANTHROPIC_BASE).strip().rstrip("/")
        if base.endswith("/v1/messages"):
            return base
        if base.endswith("/v1"):
            return f"{base}/messages"
        return f"{base}/v1/messages"

    @staticmethod
    def _serialize_message(message: ChatMessage) -> dict[str, Any]:
        if isinstance(message.content, str):
            return {"role": message.role, "content": message.content}

        blocks: list[dict[str, Any]] = []
        for part in message.content:
            if isinstance(part, TextPart):
                blocks.append({"type": "text", "text": part.text})
            elif isinstance(part, ImagePart):
                pure_b64 = _strip_data_uri_prefix(part.data_base64)
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": part.mime_type,
                            "data": pure_b64,
                        },
                    }
                )
            elif isinstance(part, AudioPart):
                raise ChannelRequestError(
                    "Anthropic Messages API does not support audio input",
                    retryable=True,
                    client_error=GatewayError(
                        status_code=400,
                        code="AUDIO_INPUT_NOT_SUPPORTED",
                        message="Anthropic protocol does not support audio input",
                    ),
                )
        return {"role": message.role, "content": blocks}

    def build_request(
        self,
        *,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
        stream: bool,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = self._endpoint_url(channel.api_base)
        headers = {
            "x-api-key": channel.api_key,
            "anthropic-version": ANTHROPIC_API_VERSION,
            "content-type": "application/json",
        }
        system_prompt, non_system = _extract_system_and_non_system(messages)
        if response_schema is not None:
            schema_json = json.dumps(response_schema, ensure_ascii=False)
            schema_hint = f"Return valid JSON strictly matching this schema: {schema_json}"
            system_prompt = f"{system_prompt}\n\n{schema_hint}" if system_prompt else schema_hint

        payload: dict[str, Any] = {
            "model": channel.upstream_model,
            "messages": [self._serialize_message(m) for m in non_system],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": stream,
        }
        if system_prompt:
            payload["system"] = system_prompt
        return url, headers, payload

    async def complete(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AdapterCompletionResult:
        url, headers, payload = self.build_request(
            channel=channel,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            stream=False,
        )
        try:
            resp = await client.post(
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(channel.timeout_seconds),
            )
        except httpx.HTTPError as exc:
            raise ChannelRequestError(
                f"Channel '{channel.name}' network error: {exc}",
                retryable=True,
            ) from exc

        await _raise_for_http_error(resp, channel_name=channel.name)
        data = resp.json()
        content_blocks = data.get("content") or []
        content = "".join(
            str(block.get("text", ""))
            for block in content_blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        usage = data.get("usage") or {}
        return AdapterCompletionResult(
            content=content,
            prompt_tokens=int(usage.get("input_tokens") or 0),
            completion_tokens=int(usage.get("output_tokens") or 0),
        )

    async def stream(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AsyncGenerator[AdapterStreamChunk]:
        url, headers, payload = self.build_request(
            channel=channel,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            stream=True,
        )
        prompt_tokens = 0
        completion_tokens = 0
        completed = False
        try:
            async with client.stream(
                "POST",
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(channel.timeout_seconds),
            ) as resp:
                await _raise_for_http_error(resp, channel_name=channel.name)
                async for line in resp.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    data_str = stripped[5:].strip()
                    try:
                        event = json.loads(data_str)
                    except ValueError:
                        continue
                    event_type = event.get("type")
                    if event_type == "message_start":
                        usage = (event.get("message") or {}).get("usage") or {}
                        prompt_tokens = int(usage.get("input_tokens") or prompt_tokens)
                    elif event_type == "content_block_delta":
                        delta = event.get("delta") or {}
                        if delta.get("type") == "text_delta":
                            text = delta.get("text")
                            if isinstance(text, str) and text:
                                yield AdapterStreamChunk(delta=text)
                    elif event_type == "message_delta":
                        usage = event.get("usage") or {}
                        completion_tokens = int(usage.get("output_tokens") or completion_tokens)
                    elif event_type == "message_stop":
                        completed = True
                        break
                    elif event_type == "error":
                        err = event.get("error") or {}
                        raise ChannelRequestError(
                            f"Anthropic stream error: {err.get('message', 'unknown')}",
                            retryable=True,
                        )
        except ChannelRequestError:
            raise
        except httpx.HTTPError as exc:
            raise ChannelRequestError(
                f"Channel '{channel.name}' stream network error: {exc}",
                retryable=True,
            ) from exc

        if not completed:
            raise ChannelRequestError(
                f"Channel '{channel.name}' Anthropic stream ended prematurely",
                retryable=True,
            )

        yield AdapterStreamChunk(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            is_final=True,
        )


class GeminiAdapter:
    """Google Gemini API 协议适配器（支持文本、图片与音频）。"""

    @staticmethod
    def _endpoint_url(api_base: str | None, upstream_model: str, *, stream: bool) -> str:
        base = (api_base or DEFAULT_GEMINI_BASE).strip().rstrip("/")
        model_path = (
            upstream_model if upstream_model.startswith("models/") else f"models/{upstream_model}"
        )
        if stream:
            return f"{base}/{model_path}:streamGenerateContent?alt=sse"
        return f"{base}/{model_path}:generateContent"

    @staticmethod
    def _serialize_message(message: ChatMessage) -> dict[str, Any]:
        role = "model" if message.role == "assistant" else "user"
        if isinstance(message.content, str):
            return {"role": role, "parts": [{"text": message.content}]}

        parts: list[dict[str, Any]] = []
        for part in message.content:
            if isinstance(part, TextPart):
                parts.append({"text": part.text})
            elif isinstance(part, ImagePart):
                pure_b64 = _strip_data_uri_prefix(part.data_base64)
                parts.append(
                    {
                        "inlineData": {
                            "mimeType": part.mime_type,
                            "data": pure_b64,
                        }
                    }
                )
            elif isinstance(part, AudioPart):
                pure_b64 = _strip_data_uri_prefix(part.data_base64)
                mime_type = AUDIO_FORMAT_TO_MIME.get(part.format, f"audio/{part.format}")
                parts.append(
                    {
                        "inlineData": {
                            "mimeType": mime_type,
                            "data": pure_b64,
                        }
                    }
                )
        return {"role": role, "parts": parts}

    def build_request(
        self,
        *,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
        stream: bool,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = self._endpoint_url(channel.api_base, channel.upstream_model, stream=stream)
        headers = {
            "x-goog-api-key": channel.api_key,
            "Content-Type": "application/json",
        }
        system_prompt, non_system = _extract_system_and_non_system(messages)
        generation_config: dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if response_schema is not None:
            generation_config["responseMimeType"] = "application/json"
            generation_config["responseSchema"] = response_schema.get("schema", response_schema)

        payload: dict[str, Any] = {
            "contents": [self._serialize_message(m) for m in non_system],
            "generationConfig": generation_config,
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        return url, headers, payload

    @staticmethod
    def _extract_text_from_candidates(data: dict[str, Any]) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(
            str(part.get("text", ""))
            for part in parts
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )

    async def complete(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AdapterCompletionResult:
        url, headers, payload = self.build_request(
            channel=channel,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            stream=False,
        )
        try:
            resp = await client.post(
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(channel.timeout_seconds),
            )
        except httpx.HTTPError as exc:
            raise ChannelRequestError(
                f"Channel '{channel.name}' network error: {exc}",
                retryable=True,
            ) from exc

        await _raise_for_http_error(resp, channel_name=channel.name)
        data = resp.json()
        content = self._extract_text_from_candidates(data)
        usage = data.get("usageMetadata") or {}
        return AdapterCompletionResult(
            content=content,
            prompt_tokens=int(usage.get("promptTokenCount") or 0),
            completion_tokens=int(usage.get("candidatesTokenCount") or 0),
        )

    async def stream(
        self,
        *,
        client: httpx.AsyncClient,
        channel: ChannelRuntime,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
    ) -> AsyncGenerator[AdapterStreamChunk]:
        url, headers, payload = self.build_request(
            channel=channel,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            stream=True,
        )
        prompt_tokens = 0
        completion_tokens = 0
        completed = False
        try:
            async with client.stream(
                "POST",
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(channel.timeout_seconds),
            ) as resp:
                await _raise_for_http_error(resp, channel_name=channel.name)
                async for line in resp.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    data_str = stripped[5:].strip()
                    try:
                        event = json.loads(data_str)
                    except ValueError:
                        continue
                    if event.get("error"):
                        err = event["error"]
                        err_msg = (
                            err.get("message", str(err)) if isinstance(err, dict) else str(err)
                        )
                        raise ChannelRequestError(
                            f"Gemini stream error: {err_msg}",
                            retryable=True,
                        )
                    candidates = event.get("candidates") or []
                    if candidates and candidates[0].get("finishReason"):
                        completed = True
                    delta_text = self._extract_text_from_candidates(event)
                    if delta_text:
                        yield AdapterStreamChunk(delta=delta_text)
                    usage = event.get("usageMetadata")
                    if isinstance(usage, dict):
                        prompt_tokens = int(usage.get("promptTokenCount") or prompt_tokens)
                        completion_tokens = int(
                            usage.get("candidatesTokenCount") or completion_tokens
                        )
        except ChannelRequestError:
            raise
        except httpx.HTTPError as exc:
            raise ChannelRequestError(
                f"Channel '{channel.name}' stream network error: {exc}",
                retryable=True,
            ) from exc

        if not completed:
            raise ChannelRequestError(
                f"Channel '{channel.name}' Gemini stream ended prematurely",
                retryable=True,
            )

        yield AdapterStreamChunk(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            is_final=True,
        )


ADAPTERS: dict[str, ProviderAdapter] = {
    "openai": OpenAIAdapter(),
    "anthropic": AnthropicAdapter(),
    "gemini": GeminiAdapter(),
}

SUPPORTED_PROTOCOLS: frozenset[str] = frozenset(ADAPTERS.keys())
