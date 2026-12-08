import asyncio
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
import httpx2
from any_llm import AnyLLM
from any_llm.exceptions import (
    AnyLLMError,
    ContentFilterError,
    ContextLengthExceededError,
    InvalidRequestError,
    UnsupportedParameterError,
)
from any_llm.utils.aio import aclose_quietly
from google.genai import types as genai_types

from steam_ai_gateway.core.exceptions import GatewayError
from steam_ai_gateway.plugins_core.contracts import (
    AudioPart,
    ChatMessage,
    ImagePart,
    ReasoningEffort,
    TextPart,
)

SUPPORTED_PROTOCOLS: frozenset[str] = frozenset({"openai", "anthropic", "gemini"})
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({401, 402, 403, 404, 408, 409, 429})

RESERVED_LLM_KWARGS: frozenset[str] = frozenset(
    {
        "model",
        "model_id",
        "messages",
        "api_key",
        "api_base",
        "provider",
        "stream",
        "stream_options",
        "timeout",
        "max_tokens",
        "max_completion_tokens",
        "http_client",
        "http_options",
        "client_args",
        "unified_exceptions",
        "max_retries",
    }
)
FORBIDDEN_EXTRA_HEADERS: frozenset[str] = frozenset(
    {"authorization", "x-api-key", "x-goog-api-key", "host"}
)
THINKING_PARAM_ERR_KEYWORDS: tuple[str, ...] = ("thinking", "reasoning")
RESPONSE_FORMAT_ERR_KEYWORDS: tuple[str, ...] = (
    "response_format",
    "json_object",
    "json_schema",
    "structured_output",
    "output_config",
)
GENERIC_PARAM_ERR_KEYWORDS: tuple[str, ...] = (
    "unknown field",
    "unrecognized",
    "extra_forbidden",
    "unexpected keyword",
    "additional properties",
    "unsupported parameter",
    "invalid parameter",
)
_PARAM_REJECTION_PATTERNS: tuple[str, ...] = (
    *GENERIC_PARAM_ERR_KEYWORDS,
    *THINKING_PARAM_ERR_KEYWORDS,
    *RESPONSE_FORMAT_ERR_KEYWORDS,
)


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

    @classmethod
    def from_model(
        cls,
        channel: Any,
        *,
        protocol: str,
        timeout_cap: float | None = None,
    ) -> "ChannelRuntime":
        timeout = float(channel.timeout_seconds)
        return cls(
            id=channel.id,
            name=channel.name,
            model_alias=channel.model_alias,
            provider_protocol=protocol,
            upstream_model=channel.upstream_model,
            api_base=channel.api_base,
            api_key=channel.api_key,
            priority=channel.priority,
            weight=max(1, channel.weight),
            rpm_limit=channel.rpm_limit,
            tpm_limit=channel.tpm_limit,
            timeout_seconds=min(timeout, timeout_cap) if timeout_cap is not None else timeout,
            input_price_per_1m_usd=Decimal(str(channel.input_price_per_1m_usd)),
            output_price_per_1m_usd=Decimal(str(channel.output_price_per_1m_usd)),
        )


@dataclass(frozen=True, slots=True)
class LLMCallSpec:
    messages: list[ChatMessage]
    temperature: float
    max_tokens: int
    response_schema: dict[str, Any] | None = None
    response_format: dict[str, Any] | None = None
    reasoning_effort: ReasoningEffort | None = None
    extra_body: dict[str, Any] | None = None
    extra_headers: dict[str, str] | None = None
    llm_kwargs: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class LLMCompletionOutput:
    content: str
    model_alias: str
    channel_name: str | None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    reasoning: str | None = None


@dataclass(frozen=True, slots=True)
class LLMStreamEvent:
    delta: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    channel_name: str | None = None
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


def _serialize_part(part: TextPart | ImagePart | AudioPart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"type": "text", "text": part.text}
    cleaned = part.data_base64.strip()
    raw_b64 = (
        cleaned.split(",", 1)[1].strip()
        if cleaned.lower().startswith("data:") and "," in cleaned
        else cleaned
    )
    if isinstance(part, ImagePart):
        return {
            "type": "image_url",
            "image_url": {"url": f"data:{part.mime_type};base64,{raw_b64}", "detail": part.detail},
        }
    return {"type": "input_audio", "input_audio": {"data": raw_b64, "format": part.format}}


def serialize_messages_for_any_llm(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    return [
        {
            "role": m.role,
            "content": m.content
            if isinstance(m.content, str)
            else [_serialize_part(p) for p in m.content],
        }
        for m in messages
    ]


def normalize_response_format(
    *,
    response_schema: dict[str, Any] | None = None,
    response_format: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if response_schema is None:
        return response_format
    schema_obj = (
        response_schema
        if "name" in response_schema and "schema" in response_schema
        else {"name": "response", "schema": response_schema}
    )
    return {"type": "json_schema", "json_schema": schema_obj}


def _normalize_api_base(protocol: str, api_base: str | None) -> tuple[str | None, str | None]:
    if not api_base:
        return None, None
    cleaned = api_base.strip().rstrip("/")
    if protocol == "openai":
        return cleaned.removesuffix("/chat/completions") or None, None
    if protocol == "anthropic":
        return cleaned.removesuffix("/v1/messages").removesuffix("/v1") or None, None
    if protocol == "gemini":
        for suffix in ("/v1beta", "/v1alpha", "/v1"):
            if cleaned.endswith(suffix):
                return cleaned[: -len(suffix)] or None, suffix.lstrip("/")
    return cleaned or None, None


def _map_any_llm_exception(exc: Exception, *, channel_name: str) -> ChannelRequestError:
    if isinstance(exc, ChannelRequestError):
        return exc

    status_code = getattr(exc, "status_code", None) if isinstance(exc, AnyLLMError) else None
    err_text = str(exc)

    if isinstance(exc, UnsupportedParameterError) or (
        isinstance(exc, InvalidRequestError)
        and (status_code or 400) in (400, 422)
        and any(tok in err_text.lower() for tok in _PARAM_REJECTION_PATTERNS)
    ):
        return ChannelRequestError(
            f"Channel '{channel_name}' rejected unsupported parameter: {err_text}",
            retryable=True,
            status_code=status_code or 400,
            client_error=GatewayError(400, "UNSUPPORTED_LLM_PARAMETER", err_text[:300]),
        )

    if status_code is None and isinstance(
        exc, (InvalidRequestError, ContextLengthExceededError, ContentFilterError)
    ):
        status_code = 400
    retryable = status_code is None or status_code in _RETRYABLE_STATUS_CODES or status_code >= 500
    return ChannelRequestError(
        f"Channel '{channel_name}' provider error: {err_text}",
        retryable=retryable,
        status_code=status_code,
    )


def create_any_llm_provider(
    channel: ChannelRuntime,
    *,
    httpx_client: httpx.AsyncClient | None = None,
    httpx2_client: httpx2.AsyncClient | None = None,
) -> AnyLLM:
    protocol = channel.provider_protocol
    if protocol not in SUPPORTED_PROTOCOLS:
        raise ChannelRequestError(
            f"Channel '{channel.name}' uses unsupported protocol '{protocol}'",
            retryable=True,
        )

    api_base, api_version = _normalize_api_base(protocol, channel.api_base)
    create_kwargs: dict[str, Any] = {"unified_exceptions": True, "max_retries": 0}
    if protocol == "gemini":
        http_opts = {
            k: v
            for k, v in (("httpx_async_client", httpx_client), ("api_version", api_version))
            if v is not None
        }
        if http_opts:
            create_kwargs["http_options"] = genai_types.HttpOptions(**http_opts)
    elif httpx2_client is not None:
        create_kwargs["http_client"] = httpx2_client

    try:
        return AnyLLM.create(protocol, api_key=channel.api_key, api_base=api_base, **create_kwargs)
    except Exception as exc:
        raise _map_any_llm_exception(exc, channel_name=channel.name) from exc


async def _invoke_acompletion(
    provider: AnyLLM,
    channel: ChannelRuntime,
    spec: LLMCallSpec,
    *,
    stream: bool,
) -> Any:
    if channel.provider_protocol == "anthropic" and any(
        isinstance(part, AudioPart)
        for msg in spec.messages
        if not isinstance(msg.content, str)
        for part in msg.content
    ):
        raise ChannelRequestError(
            "Anthropic Messages API does not support audio input",
            retryable=True,
            client_error=GatewayError(
                400, "AUDIO_INPUT_NOT_SUPPORTED", "Anthropic protocol does not support audio input"
            ),
        )

    call_kwargs: dict[str, Any] = {
        "model": channel.upstream_model,
        "messages": serialize_messages_for_any_llm(spec.messages),
        "temperature": spec.temperature,
        "max_tokens": spec.max_tokens,
        "stream": stream,
        "reasoning_effort": spec.reasoning_effort if spec.reasoning_effort is not None else "auto",
        "timeout": channel.timeout_seconds,
    }
    if stream:
        call_kwargs["stream_options"] = {"include_usage": True}

    effective_format = normalize_response_format(
        response_schema=spec.response_schema,
        response_format=spec.response_format,
    )
    if effective_format is not None:
        call_kwargs["response_format"] = effective_format

    if channel.provider_protocol == "gemini":
        opts = {
            k: dict(v)
            for k, v in (("extra_body", spec.extra_body), ("headers", spec.extra_headers))
            if v
        }
        if opts:
            call_kwargs["http_options"] = genai_types.HttpOptions(**opts)
    else:
        if spec.extra_body:
            call_kwargs["extra_body"] = dict(spec.extra_body)
        if spec.extra_headers:
            call_kwargs["extra_headers"] = dict(spec.extra_headers)

    if spec.llm_kwargs:
        call_kwargs.update(
            {k: v for k, v in spec.llm_kwargs.items() if k not in RESERVED_LLM_KWARGS}
        )

    try:
        return await provider.acompletion(**call_kwargs)
    except Exception as exc:
        raise _map_any_llm_exception(exc, channel_name=channel.name) from exc


async def complete_with_any_llm(
    provider: AnyLLM,
    channel: ChannelRuntime,
    spec: LLMCallSpec,
) -> LLMCompletionOutput:
    completion = await _invoke_acompletion(provider, channel, spec, stream=False)
    choices = getattr(completion, "choices", None) or []
    message = choices[0].message if choices else None
    content = message.content if message and isinstance(message.content, str) else ""
    reasoning_obj = getattr(message, "reasoning", None) if message else None
    reasoning = (
        reasoning_obj.content
        if reasoning_obj is not None and isinstance(reasoning_obj.content, str)
        else None
    )
    usage = getattr(completion, "usage", None)
    prompt_tokens = int(usage.prompt_tokens) if usage is not None and usage.prompt_tokens else 0
    completion_tokens = (
        int(usage.completion_tokens) if usage is not None and usage.completion_tokens else 0
    )
    return LLMCompletionOutput(
        content=content,
        model_alias=channel.model_alias,
        channel_name=channel.name,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=calculate_cost_usd(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            input_price_per_1m_usd=channel.input_price_per_1m_usd,
            output_price_per_1m_usd=channel.output_price_per_1m_usd,
        ),
        reasoning=reasoning,
    )


async def stream_with_any_llm(
    provider: AnyLLM,
    channel: ChannelRuntime,
    spec: LLMCallSpec,
) -> AsyncGenerator[LLMStreamEvent]:
    stream_iter = await _invoke_acompletion(provider, channel, spec, stream=True)
    prompt_tokens = 0
    completion_tokens = 0
    try:
        async for chunk in stream_iter:
            choices = getattr(chunk, "choices", None) or []
            delta = choices[0].delta if choices else None
            if delta is not None and isinstance(delta.content, str) and delta.content:
                yield LLMStreamEvent(delta=delta.content, channel_name=channel.name)
            if (usage := getattr(chunk, "usage", None)) is not None:
                if usage.prompt_tokens:
                    prompt_tokens = int(usage.prompt_tokens)
                if usage.completion_tokens:
                    completion_tokens = int(usage.completion_tokens)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        raise _map_any_llm_exception(exc, channel_name=channel.name) from exc
    finally:
        await aclose_quietly(stream_iter)

    yield LLMStreamEvent(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=calculate_cost_usd(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            input_price_per_1m_usd=channel.input_price_per_1m_usd,
            output_price_per_1m_usd=channel.output_price_per_1m_usd,
        ),
        channel_name=channel.name,
        is_final=True,
    )
