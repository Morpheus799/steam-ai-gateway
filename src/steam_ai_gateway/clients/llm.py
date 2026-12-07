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

from steam_ai_gateway.clients.providers import (
    ADAPTERS,
    SUPPORTED_PROTOCOLS,
    ChannelRequestError,
    ChannelRuntime,
    OpenAIAdapter,
    calculate_cost_usd,
)
from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import UpstreamError
from steam_ai_gateway.models.provider import ProviderChannel
from steam_ai_gateway.plugins_core.contracts import AudioPart, ChatMessage, ImagePart, TextPart

logger = logging.getLogger(__name__)

CHANNEL_WINDOW_SECONDS = 60.0
DEFAULT_COOLDOWN_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class LLMCompletionOutput:
    content: str
    model_alias: str
    channel_name: str | None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal


@dataclass(frozen=True, slots=True)
class LLMStreamEvent:
    delta: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    channel_name: str | None = None
    is_final: bool = False


@dataclass(frozen=True, slots=True)
class ChannelProbeResult:
    ok: bool
    latency_ms: int
    status_code: int | None = None
    preview: str = ""
    error: str | None = None


def _summarize_last_user_message(messages: list[ChatMessage]) -> tuple[str, int, int]:
    for msg in reversed(messages):
        if msg.role != "user":
            continue
        if isinstance(msg.content, str):
            return msg.content, 0, 0
        texts: list[str] = []
        image_count = 0
        audio_count = 0
        for part in msg.content:
            if isinstance(part, TextPart) and part.text:
                texts.append(part.text)
            elif isinstance(part, ImagePart):
                image_count += 1
            elif isinstance(part, AudioPart):
                audio_count += 1
        return " ".join(texts), image_count, audio_count
    return "", 0, 0


class LLMRouterService:
    """自研多协议、多渠道异步路由器（支持优先级分层、加权分发、渠道限流与故障切换）。"""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
    ) -> None:
        self._settings = settings
        self._owns_client = http_client is None
        self._http_client = http_client or httpx.AsyncClient(
            proxy=settings.outbound_proxy,
            trust_env=False,
        )
        self._cooldown_seconds = cooldown_seconds
        self._channels_by_alias: dict[str, list[ChannelRuntime]] = {}
        self._channel_count: int = 0
        self._cooldown_until: dict[int, float] = {}
        self._rpm_window: dict[int, deque[float]] = {}
        self._tpm_window: dict[int, deque[tuple[float, int]]] = {}

    @property
    def channel_count(self) -> int:
        return self._channel_count

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http_client.aclose()

    def reload_channels(self, channels: list[ProviderChannel]) -> int:
        grouped: dict[str, list[ChannelRuntime]] = {}
        active_ids: set[int] = set()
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

            runtime = ChannelRuntime(
                id=ch.id,
                name=ch.name,
                model_alias=ch.model_alias,
                provider_protocol=protocol,
                upstream_model=ch.upstream_model,
                api_base=ch.api_base,
                api_key=ch.api_key,
                priority=ch.priority,
                weight=max(1, ch.weight),
                rpm_limit=ch.rpm_limit,
                tpm_limit=ch.tpm_limit,
                timeout_seconds=ch.timeout_seconds,
                input_price_per_1m_usd=Decimal(str(ch.input_price_per_1m_usd)),
                output_price_per_1m_usd=Decimal(str(ch.output_price_per_1m_usd)),
            )
            grouped.setdefault(runtime.model_alias, []).append(runtime)
            active_ids.add(runtime.id)
            count += 1

        self._channels_by_alias = grouped
        self._channel_count = count

        # 清理已下线渠道的历史冷却与滑窗状态
        for stale_id in list(self._cooldown_until):
            if stale_id not in active_ids:
                self._cooldown_until.pop(stale_id, None)
        for stale_id in list(self._rpm_window):
            if stale_id not in active_ids:
                self._rpm_window.pop(stale_id, None)
        for stale_id in list(self._tpm_window):
            if stale_id not in active_ids:
                self._tpm_window.pop(stale_id, None)

        return self._channel_count

    def _prune_channel_windows(self, channel_id: int, now: float) -> None:
        cutoff = now - CHANNEL_WINDOW_SECONDS
        rpm_q = self._rpm_window.get(channel_id)
        if rpm_q is not None:
            while rpm_q and rpm_q[0] <= cutoff:
                rpm_q.popleft()
        tpm_q = self._tpm_window.get(channel_id)
        if tpm_q is not None:
            while tpm_q and tpm_q[0][0] <= cutoff:
                tpm_q.popleft()

    def _within_channel_limits(self, channel: ChannelRuntime, now: float) -> bool:
        self._prune_channel_windows(channel.id, now)
        if channel.rpm_limit is not None:
            rpm_q = self._rpm_window.get(channel.id)
            if rpm_q is not None and len(rpm_q) >= channel.rpm_limit:
                return False
        if channel.tpm_limit is not None:
            tpm_q = self._tpm_window.get(channel.id)
            if tpm_q is not None and sum(tok for _, tok in tpm_q) >= channel.tpm_limit:
                return False
        return True

    def _record_channel_request(self, channel_id: int, now: float) -> None:
        self._rpm_window.setdefault(channel_id, deque()).append(now)

    def _record_channel_tokens(self, channel_id: int, tokens: int, now: float) -> None:
        if tokens > 0:
            self._tpm_window.setdefault(channel_id, deque()).append((now, tokens))

    def _mark_cooldown(self, channel_id: int, now: float) -> None:
        self._cooldown_until[channel_id] = now + self._cooldown_seconds

    def _clear_cooldown(self, channel_id: int) -> None:
        self._cooldown_until.pop(channel_id, None)

    @staticmethod
    def _weighted_shuffle(channels: list[ChannelRuntime]) -> list[ChannelRuntime]:
        if len(channels) <= 1:
            return list(channels)
        # Efraimidis-Spirakis 无放回加权随机排序
        keyed = [
            (-math.log(max(random.random(), 1e-12)) / max(1, ch.weight), ch) for ch in channels
        ]
        keyed.sort(key=lambda item: item[0])
        return [ch for _, ch in keyed]

    def _ordered_candidates(self, model_alias: str) -> list[ChannelRuntime]:
        channels = self._channels_by_alias.get(model_alias)
        if not channels:
            return []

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
        max_in_price = max(ch.input_price_per_1m_usd for ch in channels)
        max_out_price = max(ch.output_price_per_1m_usd for ch in channels)
        est_input = self._estimate_input_tokens(messages)
        return calculate_cost_usd(
            prompt_tokens=est_input,
            completion_tokens=max(0, max_tokens),
            input_price_per_1m_usd=max_in_price,
            output_price_per_1m_usd=max_out_price,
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
            in_price = matched.input_price_per_1m_usd
            out_price = matched.output_price_per_1m_usd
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
    ) -> LLMCompletionOutput:
        if self._settings.llm_mock_mode:
            return self._mock_complete(model_alias=model_alias, messages=messages)

        candidates = self._ordered_candidates(model_alias)
        if not candidates:
            raise UpstreamError(f"No active provider channels configured for model '{model_alias}'")

        last_client_error: ChannelRequestError | None = None
        had_upstream_failure = False

        for channel in candidates:
            now = time.monotonic()
            if not self._within_channel_limits(channel, now):
                had_upstream_failure = True
                logger.warning(
                    "Skipping rate-limited channel '%s' for model '%s'",
                    channel.name,
                    model_alias,
                )
                continue

            adapter = ADAPTERS[channel.provider_protocol]
            self._record_channel_request(channel.id, now)
            try:
                result = await adapter.complete(
                    client=self._http_client,
                    channel=channel,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_schema=response_schema,
                )
            except ChannelRequestError as exc:
                if exc.client_error is not None:
                    last_client_error = exc
                    continue
                had_upstream_failure = True
                self._mark_cooldown(channel.id, time.monotonic())
                logger.warning(
                    "Upstream channel '%s' (%s) failed for model '%s': status=%s",
                    channel.name,
                    channel.provider_protocol,
                    model_alias,
                    exc.status_code,
                )
                if not exc.retryable:
                    break
                continue

            self._clear_cooldown(channel.id)
            total_tokens = result.prompt_tokens + result.completion_tokens
            self._record_channel_tokens(channel.id, total_tokens, time.monotonic())
            cost_usd = calculate_cost_usd(
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                input_price_per_1m_usd=channel.input_price_per_1m_usd,
                output_price_per_1m_usd=channel.output_price_per_1m_usd,
            )
            return LLMCompletionOutput(
                content=result.content,
                model_alias=model_alias,
                channel_name=channel.name,
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                cost_usd=cost_usd,
            )

        if last_client_error is not None and not had_upstream_failure:
            assert last_client_error.client_error is not None
            raise last_client_error.client_error
        raise UpstreamError("Upstream LLM completion failed across all channels")

    async def stream(
        self,
        *,
        model_alias: str,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
        response_schema: dict[str, Any] | None = None,
    ) -> AsyncGenerator[LLMStreamEvent]:
        if self._settings.llm_mock_mode:
            async for event in self._mock_stream(messages=messages):
                yield event
            return

        candidates = self._ordered_candidates(model_alias)
        if not candidates:
            raise UpstreamError(f"No active provider channels configured for model '{model_alias}'")

        last_client_error: ChannelRequestError | None = None
        had_upstream_failure = False

        for channel in candidates:
            now = time.monotonic()
            if not self._within_channel_limits(channel, now):
                had_upstream_failure = True
                logger.warning(
                    "Skipping rate-limited channel '%s' for model '%s'",
                    channel.name,
                    model_alias,
                )
                continue

            adapter = ADAPTERS[channel.provider_protocol]
            self._record_channel_request(channel.id, now)
            emitted_any = False
            prompt_tokens = 0
            completion_tokens = 0

            try:
                async for chunk in adapter.stream(
                    client=self._http_client,
                    channel=channel,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_schema=response_schema,
                ):
                    if chunk.delta:
                        emitted_any = True
                        yield LLMStreamEvent(delta=chunk.delta, channel_name=channel.name)
                    if chunk.is_final:
                        prompt_tokens = chunk.prompt_tokens
                        completion_tokens = chunk.completion_tokens
            except asyncio.CancelledError:
                raise
            except ChannelRequestError as exc:
                if exc.client_error is not None and not emitted_any:
                    last_client_error = exc
                    continue
                had_upstream_failure = True
                self._mark_cooldown(channel.id, time.monotonic())
                logger.warning(
                    "Upstream stream channel '%s' (%s) failed for model '%s': status=%s",
                    channel.name,
                    channel.provider_protocol,
                    model_alias,
                    exc.status_code,
                )
                if emitted_any or not exc.retryable:
                    raise UpstreamError("Upstream LLM stream interrupted") from exc
                continue

            self._clear_cooldown(channel.id)
            total_tokens = prompt_tokens + completion_tokens
            self._record_channel_tokens(channel.id, total_tokens, time.monotonic())
            cost_usd = calculate_cost_usd(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                input_price_per_1m_usd=channel.input_price_per_1m_usd,
                output_price_per_1m_usd=channel.output_price_per_1m_usd,
            )
            yield LLMStreamEvent(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                channel_name=channel.name,
                is_final=True,
            )
            return

        if last_client_error is not None and not had_upstream_failure:
            assert last_client_error.client_error is not None
            raise last_client_error.client_error
        raise UpstreamError("Upstream LLM stream failed across all channels")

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
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return ChannelProbeResult(
                ok=True,
                latency_ms=latency_ms,
                status_code=200,
                preview=f"[mock:{channel.name}] probe ok",
            )

        runtime = ChannelRuntime(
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
            timeout_seconds=min(float(channel.timeout_seconds), 15.0),
            input_price_per_1m_usd=Decimal(str(channel.input_price_per_1m_usd)),
            output_price_per_1m_usd=Decimal(str(channel.output_price_per_1m_usd)),
        )
        adapter = ADAPTERS[protocol]
        try:
            result = await adapter.complete(
                client=self._http_client,
                channel=runtime,
                messages=[ChatMessage(role="user", content="ping")],
                temperature=0.0,
                max_tokens=1,
                response_schema=None,
            )
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return ChannelProbeResult(
                ok=True,
                latency_ms=latency_ms,
                status_code=200,
                preview=result.content[:120],
            )
        except ChannelRequestError as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return ChannelProbeResult(
                ok=False,
                latency_ms=latency_ms,
                status_code=exc.status_code,
                error=str(exc)[:300],
            )
        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return ChannelProbeResult(
                ok=False,
                latency_ms=latency_ms,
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
    ) -> dict[str, Any]:
        """构造默认 OpenAI Chat Completions 请求体（用于协议检查与测试）。"""
        dummy_channel = ChannelRuntime(
            id=0,
            name="preview",
            model_alias=model_alias,
            provider_protocol="openai",
            upstream_model=model_alias,
            api_base=None,
            api_key="",
            priority=0,
            weight=1,
            rpm_limit=None,
            tpm_limit=None,
            timeout_seconds=30.0,
            input_price_per_1m_usd=Decimal("0"),
            output_price_per_1m_usd=Decimal("0"),
        )
        _, _, payload = OpenAIAdapter().build_request(
            channel=dummy_channel,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
            stream=stream,
        )
        return payload

    @staticmethod
    def _mock_complete(
        *,
        model_alias: str,
        messages: list[ChatMessage],
    ) -> LLMCompletionOutput:
        last_user, image_count, audio_count = _summarize_last_user_message(messages)
        media_suffix = ""
        if image_count or audio_count:
            media_suffix = f" [images={image_count}, audios={audio_count}]"
        reply_text = f"[mock:{model_alias}] 收到：{last_user}{media_suffix}"
        content = f'{{"reply": "{reply_text}", "mood": "friendly"}}'
        return LLMCompletionOutput(
            content=content,
            model_alias=model_alias,
            channel_name="mock-channel",
            prompt_tokens=max(1, len(last_user) + image_count * 64 + audio_count * 64),
            completion_tokens=max(1, len(content)),
            cost_usd=Decimal("0.000010"),
        )

    @staticmethod
    async def _mock_stream(*, messages: list[ChatMessage]) -> AsyncGenerator[LLMStreamEvent]:
        last_user, image_count, audio_count = _summarize_last_user_message(messages)
        media_suffix = ""
        if image_count or audio_count:
            media_suffix = f" [images={image_count}, audios={audio_count}]"
        parts = ["[mock] ", "收到：", (last_user or "你好") + media_suffix]
        for part in parts:
            yield LLMStreamEvent(delta=part, channel_name="mock-channel")
        yield LLMStreamEvent(
            prompt_tokens=max(1, len(last_user) + image_count * 64 + audio_count * 64),
            completion_tokens=sum(len(p) for p in parts),
            cost_usd=Decimal("0.000010"),
            channel_name="mock-channel",
            is_final=True,
        )
