import asyncio
import logging
import math
import random
import time
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
import httpx2
from any_llm import AnyLLM

from steam_ai_gateway.clients.providers import (
    SUPPORTED_PROTOCOLS,
    ChannelRequestError,
    ChannelRuntime,
    LLMCallSpec,
    calculate_cost_usd,
    complete_with_any_llm,
    create_any_llm_provider,
    normalize_response_format,
    serialize_messages_for_any_llm,
    stream_with_any_llm,
)
from steam_ai_gateway.clients.providers import (
    LLMCompletionOutput as LLMCompletionOutput,
)
from steam_ai_gateway.clients.providers import (
    LLMStreamEvent as LLMStreamEvent,
)
from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import UpstreamError
from steam_ai_gateway.models.provider import ProviderChannel
from steam_ai_gateway.plugins_core.contracts import (
    AudioPart,
    ChatMessage,
    ImagePart,
    ReasoningEffort,
    ResponseFormatMode,
    TextPart,
)

logger = logging.getLogger(__name__)

_CHANNEL_WINDOW_SECONDS = 60.0
_DEFAULT_COOLDOWN_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class ChannelProbeResult:
    ok: bool
    latency_ms: int
    status_code: int | None = None
    preview: str = ""
    error: str | None = None


@dataclass(frozen=True, slots=True)
class AdaptiveParamCapability:
    allow_reasoning_none: bool = True
    response_format_mode: ResponseFormatMode = "json_object"


def _summarize_last_user_message(messages: list[ChatMessage]) -> tuple[str, str, int]:
    for msg in reversed(messages):
        if msg.role != "user":
            continue
        if isinstance(msg.content, str):
            return msg.content, "", max(1, len(msg.content))
        texts = [p.text for p in msg.content if isinstance(p, TextPart) and p.text]
        images = sum(1 for p in msg.content if isinstance(p, ImagePart))
        audios = sum(1 for p in msg.content if isinstance(p, AudioPart))
        text = " ".join(texts)
        suffix = f" [images={images}, audios={audios}]" if (images or audios) else ""
        return text, suffix, max(1, len(text) + images * 64 + audios * 64)
    return "", "", 1


class LLMRouterService:
    """基于 any-llm 的多协议、多渠道异步路由器（支持优先级分层、加权分发、渠道限流与故障切换）。"""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        httpx2_client: httpx2.AsyncClient | None = None,
        cooldown_seconds: float = _DEFAULT_COOLDOWN_SECONDS,
    ) -> None:
        self._settings = settings
        self._owns_client = http_client is None
        self._http_client = http_client or httpx.AsyncClient(
            proxy=settings.outbound_proxy,
            trust_env=False,
        )
        self._owns_httpx2_client = httpx2_client is None
        self._httpx2_client = httpx2_client or httpx2.AsyncClient(
            proxy=settings.outbound_proxy,
            trust_env=False,
        )
        self._providers_cache: dict[tuple[int, str, str, str], AnyLLM] = {}
        self._cooldown_seconds = cooldown_seconds
        self._channels_by_alias: dict[str, list[ChannelRuntime]] = {}
        self._channel_count: int = 0
        self._cooldown_until: dict[int, float] = {}
        self._rpm_window: dict[int, deque[float]] = {}
        self._tpm_window: dict[int, deque[tuple[float, int]]] = {}
        self._param_capabilities: dict[tuple[int, str, str, str], AdaptiveParamCapability] = {}

    @property
    def channel_count(self) -> int:
        return self._channel_count

    def get_param_capability(
        self, key: tuple[int, str, str, str]
    ) -> AdaptiveParamCapability | None:
        return self._param_capabilities.get(key)

    def set_param_capability(
        self, key: tuple[int, str, str, str], capability: AdaptiveParamCapability
    ) -> None:
        self._param_capabilities[key] = capability

    def clear_param_capability(self, key: tuple[int, str, str, str]) -> None:
        self._param_capabilities.pop(key, None)

    async def aclose(self) -> None:
        self._providers_cache.clear()
        self._param_capabilities.clear()
        if self._owns_client:
            await self._http_client.aclose()
        if self._owns_httpx2_client:
            await self._httpx2_client.aclose()

    @staticmethod
    def _provider_cache_key(channel: ChannelRuntime) -> tuple[int, str, str, str]:
        return (channel.id, channel.provider_protocol, channel.api_base or "", channel.api_key)

    def _get_provider(self, channel: ChannelRuntime) -> AnyLLM:
        key = self._provider_cache_key(channel)
        provider = self._providers_cache.get(key)
        if provider is None:
            provider = create_any_llm_provider(
                channel,
                httpx_client=self._http_client,
                httpx2_client=self._httpx2_client,
            )
            self._providers_cache[key] = provider
        return provider

    def reload_channels(self, channels: list[ProviderChannel]) -> int:
        grouped: dict[str, list[ChannelRuntime]] = {}
        active_ids: set[int] = set()
        active_keys: set[tuple[int, str, str, str]] = set()
        count = 0

        for ch in channels:
            if not ch.is_active:
                continue
            protocol = (ch.provider_protocol or "openai").strip().lower()
            if protocol not in SUPPORTED_PROTOCOLS:
                logger.warning(
                    "Skipping channel '%s' with unsupported protocol '%s'",
                    ch.name,
                    protocol,
                )
                continue

            runtime = ChannelRuntime.from_model(ch, protocol=protocol)
            grouped.setdefault(runtime.model_alias, []).append(runtime)
            active_ids.add(runtime.id)
            active_keys.add(self._provider_cache_key(runtime))
            count += 1

        self._channels_by_alias = grouped
        self._channel_count = count
        self._param_capabilities.clear()

        for stale_key in list(self._providers_cache):
            if stale_key not in active_keys:
                self._providers_cache.pop(stale_key, None)
        for state_map in (self._cooldown_until, self._rpm_window, self._tpm_window):
            for stale_id in list(state_map):
                if stale_id not in active_ids:
                    state_map.pop(stale_id, None)

        return self._channel_count

    def _prune_channel_windows(self, channel_id: int, now: float) -> None:
        cutoff = now - _CHANNEL_WINDOW_SECONDS
        rpm_q = self._rpm_window.get(channel_id)
        if rpm_q is not None:
            while rpm_q and rpm_q[0] <= cutoff:
                rpm_q.popleft()
        tpm_q = self._tpm_window.get(channel_id)
        if tpm_q is not None:
            while tpm_q and tpm_q[0][0] <= cutoff:
                tpm_q.popleft()

    def _try_acquire_channel(self, channel: ChannelRuntime, model_alias: str) -> bool:
        now = time.monotonic()
        self._prune_channel_windows(channel.id, now)
        if channel.rpm_limit is not None:
            rpm_q = self._rpm_window.get(channel.id)
            if rpm_q is not None and len(rpm_q) >= channel.rpm_limit:
                logger.warning(
                    "Skipping rate-limited channel '%s' for model '%s'",
                    channel.name,
                    model_alias,
                )
                return False
        if channel.tpm_limit is not None:
            tpm_q = self._tpm_window.get(channel.id)
            if tpm_q is not None and sum(tok for _, tok in tpm_q) >= channel.tpm_limit:
                logger.warning(
                    "Skipping rate-limited channel '%s' for model '%s'",
                    channel.name,
                    model_alias,
                )
                return False
        self._rpm_window.setdefault(channel.id, deque()).append(now)
        return True

    def _record_channel_success(self, channel_id: int, total_tokens: int) -> None:
        self._cooldown_until.pop(channel_id, None)
        if total_tokens > 0:
            self._tpm_window.setdefault(channel_id, deque()).append(
                (time.monotonic(), total_tokens)
            )

    def _mark_channel_failed(
        self,
        channel: ChannelRuntime,
        model_alias: str,
        exc: ChannelRequestError,
        *,
        mode: str,
    ) -> None:
        self._cooldown_until[channel.id] = time.monotonic() + self._cooldown_seconds
        logger.warning(
            "Upstream %s channel '%s' (%s) failed for model '%s': status=%s",
            mode,
            channel.name,
            channel.provider_protocol,
            model_alias,
            exc.status_code,
        )

    @staticmethod
    def _raise_all_failed(
        last_client_error: ChannelRequestError | None,
        had_upstream_failure: bool,
        fallback_message: str,
    ) -> None:
        if last_client_error is not None and not had_upstream_failure:
            assert last_client_error.client_error is not None
            raise last_client_error.client_error
        raise UpstreamError(fallback_message)

    @staticmethod
    def _weighted_shuffle(channels: list[ChannelRuntime]) -> list[ChannelRuntime]:
        if len(channels) <= 1:
            return list(channels)
        keyed = [
            (-math.log(max(random.random(), 1e-12)) / max(1, ch.weight), ch) for ch in channels
        ]
        keyed.sort(key=lambda item: item[0])
        return [ch for _, ch in keyed]

    def _require_candidates(self, model_alias: str) -> list[ChannelRuntime]:
        channels = self._channels_by_alias.get(model_alias)
        if not channels:
            raise UpstreamError(f"No active provider channels configured for model '{model_alias}'")

        now = time.monotonic()
        tiers: dict[int, list[ChannelRuntime]] = {}
        for ch in channels:
            tiers.setdefault(ch.priority, []).append(ch)

        healthy: list[ChannelRuntime] = []
        cooling: list[tuple[float, ChannelRuntime]] = []
        for priority in sorted(tiers):
            for ch in self._weighted_shuffle(tiers[priority]):
                cd_until = self._cooldown_until.get(ch.id, 0.0)
                if cd_until > now:
                    cooling.append((cd_until, ch))
                else:
                    healthy.append(ch)

        cooling.sort(key=lambda item: item[0])
        return [*healthy, *(ch for _, ch in cooling)]

    @staticmethod
    def _estimate_input_tokens(messages: list[ChatMessage]) -> int:
        total = 0
        for msg in messages:
            if isinstance(msg.content, str):
                total += max(1, len(msg.content))
                continue
            for part in msg.content:
                if isinstance(part, TextPart):
                    total += max(1, len(part.text))
                elif isinstance(part, (ImagePart, AudioPart)):
                    total += 512
        return max(1, total)

    def estimate_max_call_cost_usd(
        self,
        *,
        model_alias: str,
        messages: list[ChatMessage],
        max_tokens: int,
    ) -> Decimal:
        """按最坏单价估算单次调用的最大美元预占额，防止并发请求突破玩家费用上限。"""
        if self._settings.llm_mock_mode:
            return Decimal("0.000010")
        channels = self._channels_by_alias.get(model_alias) or []
        if not channels:
            return Decimal("0")
        return calculate_cost_usd(
            prompt_tokens=self._estimate_input_tokens(messages),
            completion_tokens=max(0, max_tokens),
            input_price_per_1m_usd=max(ch.input_price_per_1m_usd for ch in channels),
            output_price_per_1m_usd=max(ch.output_price_per_1m_usd for ch in channels),
        )

    def estimate_partial_cost_usd(
        self,
        *,
        model_alias: str,
        channel_name: str | None,
        messages: list[ChatMessage],
        output_text: str,
    ) -> tuple[int, int, Decimal]:
        """当流式调用在客户端中途取消时，按已产出内容估算消耗 Token 与美元费用。"""
        est_prompt = self._estimate_input_tokens(messages)
        est_completion = len(output_text) if output_text else 0
        if self._settings.llm_mock_mode:
            return est_prompt, est_completion, Decimal("0.000010")
        channels = self._channels_by_alias.get(model_alias) or []
        matched = next((ch for ch in channels if ch.name == channel_name), None)
        if matched is not None:
            in_price, out_price = matched.input_price_per_1m_usd, matched.output_price_per_1m_usd
        elif channels:
            in_price = max(ch.input_price_per_1m_usd for ch in channels)
            out_price = max(ch.output_price_per_1m_usd for ch in channels)
        else:
            return est_prompt, est_completion, Decimal("0")
        cost = calculate_cost_usd(
            prompt_tokens=est_prompt,
            completion_tokens=est_completion,
            input_price_per_1m_usd=in_price,
            output_price_per_1m_usd=out_price,
        )
        return est_prompt, est_completion, cost

    async def complete(
        self,
        *,
        model_alias: str,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        extra_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        llm_kwargs: dict[str, Any] | None = None,
    ) -> LLMCompletionOutput:
        if self._settings.llm_mock_mode:
            return self._mock_complete(model_alias=model_alias, messages=messages)

        spec = LLMCallSpec(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            response_format=response_format,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
            extra_headers=extra_headers,
            llm_kwargs=llm_kwargs,
        )
        last_client_error: ChannelRequestError | None = None
        had_upstream_failure = False

        for channel in self._require_candidates(model_alias):
            if not self._try_acquire_channel(channel, model_alias):
                had_upstream_failure = True
                continue
            try:
                result = await complete_with_any_llm(self._get_provider(channel), channel, spec)
            except ChannelRequestError as exc:
                if exc.client_error is not None:
                    last_client_error = exc
                    continue
                had_upstream_failure = True
                self._mark_channel_failed(channel, model_alias, exc, mode="completion")
                if not exc.retryable:
                    break
                continue

            self._record_channel_success(
                channel.id, result.prompt_tokens + result.completion_tokens
            )
            return result

        self._raise_all_failed(
            last_client_error,
            had_upstream_failure,
            "Upstream LLM completion failed across all channels",
        )
        raise AssertionError("unreachable")

    async def stream(
        self,
        *,
        model_alias: str,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        extra_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        llm_kwargs: dict[str, Any] | None = None,
    ) -> AsyncGenerator[LLMStreamEvent]:
        if self._settings.llm_mock_mode:
            async for event in self._mock_stream(messages=messages):
                yield event
            return

        spec = LLMCallSpec(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            response_format=response_format,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
            extra_headers=extra_headers,
            llm_kwargs=llm_kwargs,
        )
        last_client_error: ChannelRequestError | None = None
        had_upstream_failure = False

        for channel in self._require_candidates(model_alias):
            if not self._try_acquire_channel(channel, model_alias):
                had_upstream_failure = True
                continue

            emitted_any = False
            try:
                async for event in stream_with_any_llm(self._get_provider(channel), channel, spec):
                    if event.delta:
                        emitted_any = True
                        yield event
                    if event.is_final:
                        self._record_channel_success(
                            channel.id, event.prompt_tokens + event.completion_tokens
                        )
                        yield event
                        return
            except asyncio.CancelledError:
                raise
            except ChannelRequestError as exc:
                if exc.client_error is not None and not emitted_any:
                    last_client_error = exc
                    continue
                had_upstream_failure = True
                self._mark_channel_failed(channel, model_alias, exc, mode="stream")
                if emitted_any or not exc.retryable:
                    raise UpstreamError("Upstream LLM stream interrupted") from exc
                continue

        self._raise_all_failed(
            last_client_error,
            had_upstream_failure,
            "Upstream LLM stream failed across all channels",
        )

    async def probe_channel(self, channel: ProviderChannel) -> ChannelProbeResult:
        """向单个上游渠道发送最小探测请求，返回延迟与连通性状态。"""
        protocol = (channel.provider_protocol or "openai").strip().lower()
        if protocol not in SUPPORTED_PROTOCOLS:
            return ChannelProbeResult(
                ok=False,
                latency_ms=0,
                error=f"Unsupported protocol: '{protocol}'",
            )

        t0 = time.perf_counter()
        if self._settings.llm_mock_mode:
            return ChannelProbeResult(
                ok=True,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                status_code=200,
                preview=f"[mock:{channel.name}] probe ok",
            )

        runtime = ChannelRuntime.from_model(channel, protocol=protocol, timeout_cap=15.0)
        try:
            provider = create_any_llm_provider(
                runtime,
                httpx_client=self._http_client,
                httpx2_client=self._httpx2_client,
            )
            result = await complete_with_any_llm(
                provider,
                runtime,
                LLMCallSpec(
                    messages=[ChatMessage(role="user", content="ping")],
                    temperature=0.0,
                    max_tokens=1,
                ),
            )
            return ChannelProbeResult(
                ok=True,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                status_code=200,
                preview=result.content[:120],
            )
        except Exception as exc:
            status_code = exc.status_code if isinstance(exc, ChannelRequestError) else None
            return ChannelProbeResult(
                ok=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                status_code=status_code,
                error=str(exc)[:300],
            )

    @staticmethod
    def _build_request_kwargs(
        *,
        model_alias: str,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None,
        stream: bool,
        response_format: dict[str, Any] | None = None,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> dict[str, Any]:
        """构造标准 OpenAI Chat Completions 形态的请求参数（用于协议检查与测试）。"""
        payload: dict[str, Any] = {
            "model": model_alias,
            "messages": serialize_messages_for_any_llm(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        effective_format = normalize_response_format(
            response_schema=response_schema,
            response_format=response_format,
        )
        if effective_format is not None:
            payload["response_format"] = effective_format
        if reasoning_effort is not None:
            payload["reasoning_effort"] = reasoning_effort
        return payload

    @staticmethod
    def _mock_complete(
        *,
        model_alias: str,
        messages: list[ChatMessage],
    ) -> LLMCompletionOutput:
        last_user, media_suffix, prompt_tokens = _summarize_last_user_message(messages)
        reply_text = f"[mock:{model_alias}] 收到：{last_user}{media_suffix}"
        content = f'{{"reply": "{reply_text}", "mood": "friendly"}}'
        return LLMCompletionOutput(
            content=content,
            model_alias=model_alias,
            channel_name="mock-channel",
            prompt_tokens=prompt_tokens,
            completion_tokens=max(1, len(content)),
            cost_usd=Decimal("0.000010"),
        )

    @staticmethod
    async def _mock_stream(*, messages: list[ChatMessage]) -> AsyncGenerator[LLMStreamEvent]:
        last_user, media_suffix, prompt_tokens = _summarize_last_user_message(messages)
        parts = ["[mock] ", "收到：", (last_user or "你好") + media_suffix]
        for part in parts:
            yield LLMStreamEvent(delta=part, channel_name="mock-channel")
        yield LLMStreamEvent(
            prompt_tokens=prompt_tokens,
            completion_tokens=sum(len(p) for p in parts),
            cost_usd=Decimal("0.000010"),
            channel_name="mock-channel",
            is_final=True,
        )
