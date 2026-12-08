import asyncio
import random
import time
from collections.abc import AsyncGenerator
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.clients.llm import (
    AdaptiveParamCapability,
    LLMCompletionOutput,
    LLMRouterService,
)
from steam_ai_gateway.clients.providers import (
    FORBIDDEN_EXTRA_HEADERS,
    GENERIC_PARAM_ERR_KEYWORDS,
    RESERVED_LLM_KWARGS,
    RESPONSE_FORMAT_ERR_KEYWORDS,
    THINKING_PARAM_ERR_KEYWORDS,
)
from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import (
    ForbiddenError,
    GatewayError,
    RateLimitError,
    UpstreamError,
)
from steam_ai_gateway.core.media import validate_multimodal_messages
from steam_ai_gateway.core.security import PlayerClaims
from steam_ai_gateway.models.player import Player
from steam_ai_gateway.models.plugin_config import PluginConfig, PluginLLMBinding
from steam_ai_gateway.plugins_core.contracts import (
    ChatMessage,
    GamePlugin,
    LLMResult,
    NullSessionStore,
    PluginContext,
    PluginManifest,
    ReasoningEffort,
    ResponseFormatMode,
    SessionStoreProtocol,
)
from steam_ai_gateway.plugins_core.registry import PluginRegistry
from steam_ai_gateway.repositories.player import PlayerRepository
from steam_ai_gateway.repositories.plugin import PluginConfigRepository
from steam_ai_gateway.repositories.risk import AuditLogRepository
from steam_ai_gateway.repositories.usage import UsageRepository
from steam_ai_gateway.services.encrypted_context import EncryptedSessionStore
from steam_ai_gateway.services.quota import QuotaReservationService, usd_to_micro
from steam_ai_gateway.services.rate_limit import RateLimitService
from steam_ai_gateway.services.session_store import RedisSessionStore


def _format_validation_error(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "Invalid plugin request payload"
    first = errors[0]
    loc = ".".join(str(part) for part in first.get("loc", []))
    return f"{loc}: {first.get('msg', 'Invalid input')}"


class ScopedLLMClient:
    """绑定单次请求的受控 LLM 调用句柄，供动态插件通过 ctx.llm 使用。"""

    def __init__(
        self,
        *,
        request_id: str,
        player: Player,
        plugin_manifest: PluginManifest,
        plugin_config: PluginConfig,
        bindings_by_slot: dict[str, PluginLLMBinding],
        llm_router: LLMRouterService,
        player_repo: PlayerRepository,
        usage_repo: UsageRepository,
        audit_repo: AuditLogRepository,
        rate_limiter: RateLimitService,
        quota_service: QuotaReservationService,
        settings: Settings,
    ) -> None:
        self._request_id = request_id
        self._player = player
        self._manifest = plugin_manifest
        self._config = plugin_config
        self._bindings = bindings_by_slot
        self._llm_router = llm_router
        self._player_repo = player_repo
        self._usage_repo = usage_repo
        self._audit_repo = audit_repo
        self._rate_limiter = rate_limiter
        self._quota_service = quota_service
        self._settings = settings
        self._call_count = 0
        self._accumulated_cost = Decimal(str(player.total_cost_usd))

    @staticmethod
    def _effective_media_limit(
        default_limit: int,
        risk_config: dict[str, Any] | None,
        key: str,
    ) -> int:
        if not isinstance(risk_config, dict):
            return default_limit
        override = risk_config.get(key)
        if isinstance(override, int) and not isinstance(override, bool) and override > 0:
            return min(default_limit, override)
        return default_limit

    async def _prepare_call(
        self,
        *,
        slot: str,
        messages: list[ChatMessage],
        player_input: str,
        stream: bool,
    ) -> tuple[PluginLLMBinding, int, int, int]:
        if slot not in self._manifest.slot_names:
            raise ForbiddenError(f"LLM slot '{slot}' is not declared by plugin")

        binding = self._bindings.get(slot)
        if binding is None:
            raise UpstreamError(f"LLM slot '{slot}' is not bound or disabled")

        slot_spec = next(s for s in self._manifest.llm_slots if s.slot == slot)
        if stream and not slot_spec.supports_stream:
            raise GatewayError(
                status_code=400,
                code="STREAM_NOT_SUPPORTED",
                message=f"LLM slot '{slot}' does not support streaming",
            )

        if self._call_count >= self._config.max_llm_calls_per_request:
            raise RateLimitError("Exceeded max LLM calls allowed per request")

        effective_max_chars = (
            binding.max_input_chars
            if binding.max_input_chars is not None
            else self._config.max_input_chars
        )
        if len(player_input) > effective_max_chars:
            raise GatewayError(
                status_code=422,
                code="INPUT_TOO_LONG",
                message=f"player_input exceeds max length {effective_max_chars}",
            )

        image_count, audio_count = validate_multimodal_messages(
            messages,
            slot=slot,
            supports_image=slot_spec.supports_image,
            supports_audio=slot_spec.supports_audio,
            max_images=self._effective_media_limit(
                self._settings.max_images_per_request, binding.risk_config, "max_images"
            ),
            max_image_bytes=self._effective_media_limit(
                self._settings.max_image_bytes, binding.risk_config, "max_image_bytes"
            ),
            max_audios=self._effective_media_limit(
                self._settings.max_audios_per_request, binding.risk_config, "max_audios"
            ),
            max_audio_bytes=self._effective_media_limit(
                self._settings.max_audio_bytes, binding.risk_config, "max_audio_bytes"
            ),
        )

        if binding.rpm_limit is not None:
            await self._rate_limiter.check_and_consume_slot_rpm(
                self._player.app_id,
                self._player.steam_id,
                self._config.plugin_name,
                slot,
                binding.rpm_limit,
            )
        if binding.tpm_limit is not None:
            await self._rate_limiter.check_slot_tpm(
                self._player.app_id,
                self._player.steam_id,
                self._config.plugin_name,
                slot,
                binding.tpm_limit,
            )

        if player_input:
            await self._rate_limiter.check_duplicate_input(
                self._player.app_id,
                self._player.steam_id,
                player_input,
            )

        reserved_micro = 0
        if self._player.quota_limit_usd is not None:
            latest_player = await self._player_repo.get_by_app_and_steam(
                self._player.app_id,
                self._player.steam_id,
            )
            current_spent = self._accumulated_cost
            if latest_player is not None:
                current_spent = max(current_spent, Decimal(str(latest_player.total_cost_usd)))
                self._accumulated_cost = current_spent
            est_cost = self._llm_router.estimate_max_call_cost_usd(
                model_alias=binding.model_alias,
                messages=messages,
                max_tokens=binding.max_tokens,
            )
            reserved_micro = await self._quota_service.reserve(
                app_id=self._player.app_id,
                steam_id=self._player.steam_id,
                current_spent_usd=current_spent,
                quota_limit_usd=self._player.quota_limit_usd,
                reserve_usd=est_cost,
            )

        self._call_count += 1
        return binding, image_count, audio_count, reserved_micro

    async def _maybe_audit_sample(
        self,
        *,
        slot: str,
        player_input: str,
        model_output: str,
        prompt_tokens: int,
        completion_tokens: int,
        image_count: int = 0,
        audio_count: int = 0,
    ) -> None:
        rate = self._settings.audit_sample_rate
        if rate <= 0.0:
            return
        if rate >= 1.0 or random.random() < rate:
            audit_input = player_input
            if image_count or audio_count:
                summary = f"[media: images={image_count}, audios={audio_count}]"
                audit_input = f"{audit_input} {summary}".strip()
            await self._audit_repo.create_log(
                request_id=self._request_id,
                app_id=self._player.app_id,
                steam_id=self._player.steam_id,
                plugin_name=self._config.plugin_name,
                event_type="sampled",
                matched_rule=f"slot:{slot}",
                player_input=audit_input or None,
                model_output=model_output or None,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )

    @staticmethod
    def _validate_passthrough_params(
        *,
        response_format: dict[str, Any] | None,
        reasoning_effort: ReasoningEffort | None,
        extra_body: dict[str, Any] | None,
        extra_headers: dict[str, str] | None,
        llm_kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        for key in llm_kwargs:
            if key in RESERVED_LLM_KWARGS:
                raise GatewayError(
                    status_code=400,
                    code="INVALID_LLM_PARAMETER",
                    message=(
                        f"LLM parameter '{key}' is managed by the gateway and cannot be overridden"
                    ),
                )
        if extra_body is not None:
            for key in extra_body:
                if key in {"model", "messages", "stream", "max_tokens", "max_completion_tokens"}:
                    raise GatewayError(
                        status_code=400,
                        code="INVALID_LLM_PARAMETER",
                        message=(
                            f"extra_body field '{key}' is managed by the gateway "
                            "and cannot be overridden"
                        ),
                    )
        if extra_headers is not None:
            for header_name in extra_headers:
                if header_name.strip().lower() in FORBIDDEN_EXTRA_HEADERS:
                    raise GatewayError(
                        status_code=400,
                        code="INVALID_LLM_PARAMETER",
                        message=(
                            f"HTTP header '{header_name}' is managed by the gateway "
                            "and cannot be overridden"
                        ),
                    )

        router_extras: dict[str, Any] = {}
        if response_format is not None:
            router_extras["response_format"] = response_format
        if reasoning_effort is not None:
            router_extras["reasoning_effort"] = reasoning_effort
        if extra_body is not None:
            router_extras["extra_body"] = extra_body
        if extra_headers is not None:
            router_extras["extra_headers"] = extra_headers
        if llm_kwargs:
            router_extras["llm_kwargs"] = llm_kwargs
        return router_extras

    async def _record_usage(
        self,
        *,
        slot: str,
        model_alias: str,
        channel_name: str | None,
        status: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: Decimal,
        latency_ms: int,
        ttft_ms: int | None = None,
    ) -> None:
        await self._usage_repo.record_usage(
            request_id=self._request_id,
            player_id=self._player.id,
            app_id=self._player.app_id,
            steam_id=self._player.steam_id,
            plugin_name=self._config.plugin_name,
            slot_name=slot,
            model_alias=model_alias,
            channel_name=channel_name,
            status=status,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            ttft_ms=ttft_ms,
        )

    async def _release_quota(self, reserved_micro: int) -> None:
        if reserved_micro > 0:
            await asyncio.shield(
                self._quota_service.release(
                    app_id=self._player.app_id,
                    steam_id=self._player.steam_id,
                    reserved_micro=reserved_micro,
                )
            )

    async def _finalize_success_metrics(
        self,
        *,
        slot: str,
        player_input: str,
        model_output: str,
        prompt_tokens: int,
        completion_tokens: int,
        image_count: int,
        audio_count: int,
    ) -> None:
        total_tokens = prompt_tokens + completion_tokens
        await self._rate_limiter.record_tpm(
            self._player.app_id,
            self._player.steam_id,
            total_tokens,
        )
        await self._rate_limiter.record_slot_tpm(
            self._player.app_id,
            self._player.steam_id,
            self._config.plugin_name,
            slot,
            total_tokens,
        )
        await self._maybe_audit_sample(
            slot=slot,
            player_input=player_input,
            model_output=model_output,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            image_count=image_count,
            audio_count=audio_count,
        )

    def _merge_settings_extra_body(
        self,
        slot: str,
        explicit_extra_body: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        settings = self._config.plugin_settings or {}
        merged: dict[str, Any] = {}
        for candidate in (
            settings.get("extra_body"),
            settings.get(f"{slot}_extra_body"),
            explicit_extra_body,
        ):
            if isinstance(candidate, dict):
                merged.update(candidate)
        return merged or None

    async def _complete_adaptive(
        self,
        *,
        slot: str,
        binding: PluginLLMBinding,
        messages: list[ChatMessage],
        effective_schema: dict[str, Any] | None,
        response_format: dict[str, Any] | None,
        reasoning_effort: ReasoningEffort | None,
        router_extras: dict[str, Any],
        reset_param_cache: bool,
    ) -> LLMCompletionOutput:
        settings = self._config.plugin_settings or {}
        disable_thinking = bool(settings.get("disable_thinking", reasoning_effort == "none"))
        configured_rf_mode = str(settings.get("response_format_mode", "auto")).strip().lower()
        cache_key = (
            self._config.app_id,
            self._config.plugin_name,
            slot,
            binding.model_alias,
        )
        if reset_param_cache:
            self._llm_router.clear_param_capability(cache_key)

        cached = self._llm_router.get_param_capability(cache_key)
        allow_reasoning_none = (
            disable_thinking
            if cached is None
            else (disable_thinking and cached.allow_reasoning_none)
        )
        rf_mode: ResponseFormatMode
        if configured_rf_mode in ("json_object", "json_schema", "none"):
            rf_mode = configured_rf_mode  # type: ignore[assignment]
        elif cached is not None:
            rf_mode = cached.response_format_mode
        elif isinstance(response_format, dict) and response_format.get("type") == "json_schema":
            rf_mode = "json_schema"
        elif response_format is None and effective_schema is None:
            rf_mode = "none"
        else:
            rf_mode = "json_object"

        base_extras = {
            k: v
            for k, v in router_extras.items()
            if k not in ("response_format", "reasoning_effort", "extra_body")
        }
        attempt_extra_body = (
            dict(router_extras["extra_body"]) if "extra_body" in router_extras else None
        )
        if cached is not None and not cached.allow_reasoning_none and attempt_extra_body:
            attempt_extra_body = {
                k: v
                for k, v in attempt_extra_body.items()
                if k not in ("thinking", "reasoning_effort")
            } or None

        for _ in range(3):
            call_extras = dict(base_extras)
            if allow_reasoning_none:
                call_extras["reasoning_effort"] = "none"
            elif reasoning_effort is not None and reasoning_effort != "none":
                call_extras["reasoning_effort"] = reasoning_effort

            if rf_mode == "json_object":
                call_extras["response_format"] = {"type": "json_object"}
            elif rf_mode == "json_schema" and effective_schema is not None:
                call_extras["response_format"] = {
                    "type": "json_schema",
                    "json_schema": effective_schema,
                }
            if attempt_extra_body:
                call_extras["extra_body"] = dict(attempt_extra_body)

            try:
                output = await self._llm_router.complete(
                    model_alias=binding.model_alias,
                    messages=messages,
                    temperature=binding.temperature,
                    max_tokens=binding.max_tokens,
                    response_schema=None,
                    **call_extras,
                )
            except GatewayError as exc:
                if exc.code != "UNSUPPORTED_LLM_PARAMETER":
                    raise
                err_lower = exc.message.lower()
                mentions_thinking = any(k in err_lower for k in THINKING_PARAM_ERR_KEYWORDS)
                mentions_rf = any(k in err_lower for k in RESPONSE_FORMAT_ERR_KEYWORDS)
                mentions_generic = any(k in err_lower for k in GENERIC_PARAM_ERR_KEYWORDS)

                if allow_reasoning_none and (
                    mentions_thinking or (mentions_generic and not mentions_rf)
                ):
                    allow_reasoning_none = False
                    if attempt_extra_body:
                        attempt_extra_body = {
                            k: v
                            for k, v in attempt_extra_body.items()
                            if k not in ("thinking", "reasoning_effort")
                        } or None
                    continue

                if rf_mode != "none" and (mentions_rf or mentions_generic):
                    if (
                        rf_mode == "json_object"
                        and effective_schema is not None
                        and ("json_object" in err_lower or "json_schema" in err_lower)
                    ):
                        rf_mode = "json_schema"
                    else:
                        rf_mode = "none"
                    continue

                raise

            self._llm_router.set_param_capability(
                cache_key,
                AdaptiveParamCapability(
                    allow_reasoning_none=allow_reasoning_none,
                    response_format_mode=rf_mode,
                ),
            )
            return output

        raise GatewayError(
            status_code=502,
            code="UPSTREAM_ERROR",
            message="Failed to negotiate compatible LLM parameters",
        )

    def _resolve_reasoning_effort(
        self,
        slot: str,
        explicit: ReasoningEffort | None,
    ) -> ReasoningEffort | None:
        if explicit is not None:
            return explicit
        slot_spec = next((s for s in self._manifest.llm_slots if s.slot == slot), None)
        return slot_spec.default_reasoning_effort if slot_spec is not None else None

    async def complete(
        self,
        slot: str,
        messages: list[ChatMessage],
        *,
        player_input: str = "",
        response_format: dict[str, Any] | None = None,
        response_schema: dict[str, Any] | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        extra_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        adaptive_params: bool = False,
        reset_param_cache: bool = False,
        **llm_kwargs: Any,
    ) -> LLMResult:
        effective_reasoning = self._resolve_reasoning_effort(slot, reasoning_effort)
        merged_extra_body = self._merge_settings_extra_body(slot, extra_body)
        router_extras = self._validate_passthrough_params(
            response_format=response_format,
            reasoning_effort=effective_reasoning,
            extra_body=merged_extra_body,
            extra_headers=extra_headers,
            llm_kwargs=llm_kwargs,
        )
        binding, image_count, audio_count, reserved_micro = await self._prepare_call(
            slot=slot,
            messages=messages,
            player_input=player_input,
            stream=False,
        )
        effective_schema = (
            response_schema if response_schema is not None else binding.response_schema
        )
        t0 = time.perf_counter()
        try:
            try:
                if adaptive_params:
                    output = await self._complete_adaptive(
                        slot=slot,
                        binding=binding,
                        messages=messages,
                        effective_schema=effective_schema,
                        response_format=response_format,
                        reasoning_effort=effective_reasoning,
                        router_extras=router_extras,
                        reset_param_cache=reset_param_cache,
                    )
                else:
                    output = await self._llm_router.complete(
                        model_alias=binding.model_alias,
                        messages=messages,
                        temperature=binding.temperature,
                        max_tokens=binding.max_tokens,
                        response_schema=effective_schema,
                        **router_extras,
                    )
            except UpstreamError:
                await self._record_usage(
                    slot=slot,
                    model_alias=binding.model_alias,
                    channel_name=None,
                    status="upstream_error",
                    prompt_tokens=0,
                    completion_tokens=0,
                    cost_usd=Decimal("0"),
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
                raise

            await self._record_usage(
                slot=slot,
                model_alias=output.model_alias,
                channel_name=output.channel_name,
                status="success",
                prompt_tokens=output.prompt_tokens,
                completion_tokens=output.completion_tokens,
                cost_usd=output.cost_usd,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
            self._accumulated_cost += output.cost_usd
        finally:
            await self._release_quota(reserved_micro)

        await self._finalize_success_metrics(
            slot=slot,
            player_input=player_input,
            model_output=output.content,
            prompt_tokens=output.prompt_tokens,
            completion_tokens=output.completion_tokens,
            image_count=image_count,
            audio_count=audio_count,
        )
        return LLMResult(
            content=output.content,
            slot=slot,
            model_alias=output.model_alias,
            prompt_tokens=output.prompt_tokens,
            completion_tokens=output.completion_tokens,
            reasoning=output.reasoning,
        )

    async def stream(
        self,
        slot: str,
        messages: list[ChatMessage],
        *,
        player_input: str = "",
        response_format: dict[str, Any] | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        extra_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        **llm_kwargs: Any,
    ) -> AsyncGenerator[str]:
        effective_reasoning = self._resolve_reasoning_effort(slot, reasoning_effort)
        merged_extra_body = self._merge_settings_extra_body(slot, extra_body)
        router_extras = self._validate_passthrough_params(
            response_format=response_format,
            reasoning_effort=effective_reasoning,
            extra_body=merged_extra_body,
            extra_headers=extra_headers,
            llm_kwargs=llm_kwargs,
        )
        binding, image_count, audio_count, reserved_micro = await self._prepare_call(
            slot=slot,
            messages=messages,
            player_input=player_input,
            stream=True,
        )
        t0 = time.perf_counter()
        ttft_ms: int | None = None
        prompt_tokens = 0
        completion_tokens = 0
        cost_usd = Decimal("0")
        channel_name: str | None = None
        chunks: list[str] = []

        try:
            try:
                async for event in self._llm_router.stream(
                    model_alias=binding.model_alias,
                    messages=messages,
                    temperature=binding.temperature,
                    max_tokens=binding.max_tokens,
                    response_schema=binding.response_schema,
                    **router_extras,
                ):
                    if event.channel_name:
                        channel_name = event.channel_name
                    if event.delta:
                        if ttft_ms is None:
                            ttft_ms = int((time.perf_counter() - t0) * 1000)
                        chunks.append(event.delta)
                        yield event.delta
                    if event.is_final:
                        prompt_tokens = event.prompt_tokens
                        completion_tokens = event.completion_tokens
                        cost_usd = event.cost_usd
            except UpstreamError:
                await self._record_usage(
                    slot=slot,
                    model_alias=binding.model_alias,
                    channel_name=channel_name,
                    status="upstream_error",
                    prompt_tokens=0,
                    completion_tokens=0,
                    cost_usd=Decimal("0"),
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    ttft_ms=ttft_ms,
                )
                raise
            except (asyncio.CancelledError, GeneratorExit):
                est_prompt, est_completion, est_cost = self._llm_router.estimate_partial_cost_usd(
                    model_alias=binding.model_alias,
                    channel_name=channel_name,
                    messages=messages,
                    output_text="".join(chunks),
                )
                await asyncio.shield(
                    self._record_usage(
                        slot=slot,
                        model_alias=binding.model_alias,
                        channel_name=channel_name,
                        status="client_cancelled",
                        prompt_tokens=est_prompt,
                        completion_tokens=est_completion,
                        cost_usd=est_cost,
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        ttft_ms=ttft_ms,
                    )
                )
                self._accumulated_cost += est_cost
                raise

            await self._record_usage(
                slot=slot,
                model_alias=binding.model_alias,
                channel_name=channel_name,
                status="success",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                ttft_ms=ttft_ms,
            )
            self._accumulated_cost += cost_usd
        finally:
            await self._release_quota(reserved_micro)

        await self._finalize_success_metrics(
            slot=slot,
            player_input=player_input,
            model_output="".join(chunks),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            image_count=image_count,
            audio_count=audio_count,
        )


class GatewayService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        redis_client: Redis,
        plugin_registry: PluginRegistry,
        llm_router: LLMRouterService,
        rate_limiter: RateLimitService,
        settings: Settings,
    ) -> None:
        self._session = session
        self._redis = redis_client
        self._plugin_registry = plugin_registry
        self._llm_router = llm_router
        self._rate_limiter = rate_limiter
        self._settings = settings
        self._player_repo = PlayerRepository(session)
        self._plugin_repo = PluginConfigRepository(session)
        self._usage_repo = UsageRepository(session)
        self._audit_repo = AuditLogRepository(session)
        self._quota_service = QuotaReservationService(redis_client)

    @staticmethod
    def extract_incoming_contexts(
        payload: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, str | None]]:
        if "_contexts" not in payload:
            return payload, {}
        raw_contexts = payload.get("_contexts")
        cleaned_payload = {k: v for k, v in payload.items() if k != "_contexts"}
        if raw_contexts is None:
            return cleaned_payload, {}
        if not isinstance(raw_contexts, dict):
            raise GatewayError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="_contexts: Input should be a JSON object",
            )
        normalized: dict[str, str | None] = {}
        for slot_key, blob in raw_contexts.items():
            if not isinstance(slot_key, str) or not slot_key.strip():
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="_contexts: Slot keys must be non-empty strings",
                )
            if blob is not None and not isinstance(blob, str):
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message=f"_contexts.{slot_key}: Context value must be a string or null",
                )
            normalized[slot_key.strip()] = blob
        return cleaned_payload, normalized

    def _build_redis_session_store(
        self,
        *,
        player_claims: PlayerClaims,
        config: PluginConfig,
        scope_name: str | None = None,
        max_history_turns: int | None = None,
        max_session_bytes: int | None = None,
    ) -> RedisSessionStore:
        return RedisSessionStore(
            redis_client=self._redis,
            app_id=player_claims.app_id,
            steam_id=player_claims.steam_id,
            plugin_name=scope_name or config.plugin_name,
            max_history_turns=(
                max_history_turns if max_history_turns is not None else config.max_history_turns
            ),
            max_total_turns=config.max_total_turns,
            idle_ttl_seconds=config.session_idle_ttl_seconds,
            max_lifetime_seconds=config.session_max_lifetime_seconds,
            max_concurrent_sessions=config.max_concurrent_sessions,
            max_session_bytes=(
                max_session_bytes
                if max_session_bytes is not None
                else self._settings.default_max_context_bytes
            ),
        )

    def _build_session_stores(
        self,
        *,
        manifest: PluginManifest,
        player_claims: PlayerClaims,
        config: PluginConfig,
        incoming_contexts: dict[str, str | None],
    ) -> tuple[SessionStoreProtocol, dict[str, SessionStoreProtocol]]:
        slot_sessions: dict[str, SessionStoreProtocol] = {}
        encrypted_slot_names: set[str] = set()
        stateful_stores: list[SessionStoreProtocol] = []

        for spec in manifest.llm_slots:
            if spec.context_mode == "encrypted_client":
                encrypted_slot_names.add(spec.slot)
                store: SessionStoreProtocol = EncryptedSessionStore(
                    db_session=self._session,
                    settings=self._settings,
                    app_id=player_claims.app_id,
                    steam_id=player_claims.steam_id,
                    plugin_name=config.plugin_name,
                    slot_name=spec.slot,
                    incoming_blob=incoming_contexts.get(spec.slot),
                    anti_rollback=spec.anti_rollback,
                    max_context_bytes=(
                        spec.max_context_bytes
                        if spec.max_context_bytes is not None
                        else self._settings.default_max_context_bytes
                    ),
                    max_history_turns=(
                        spec.max_history_turns
                        if spec.max_history_turns is not None
                        else self._settings.default_max_context_history_turns
                    ),
                )
                slot_sessions[spec.slot] = store
                stateful_stores.append(store)
            elif spec.context_mode == "server_session":
                store = self._build_redis_session_store(
                    player_claims=player_claims,
                    config=config,
                    scope_name=f"{config.plugin_name}:{spec.slot}",
                    max_history_turns=spec.max_history_turns,
                    max_session_bytes=spec.max_context_bytes,
                )
                slot_sessions[spec.slot] = store
                stateful_stores.append(store)

        unknown_ctx_slots = [k for k in incoming_contexts if k not in encrypted_slot_names]
        if unknown_ctx_slots:
            raise GatewayError(
                status_code=422,
                code="VALIDATION_ERROR",
                message=(
                    f"_contexts.{unknown_ctx_slots[0]}: "
                    "Slot does not declare encrypted_client context mode"
                ),
            )

        default_store: SessionStoreProtocol = (
            stateful_stores[0] if len(stateful_stores) == 1 else NullSessionStore()
        )
        return default_store, slot_sessions

    @staticmethod
    async def finalize_contexts(ctx: PluginContext) -> dict[str, str | None]:
        updates: dict[str, str | None] = {}
        for slot_name, store in ctx.slot_sessions.items():
            if isinstance(store, EncryptedSessionStore):
                changed, sealed = await store.finalize()
                if changed:
                    updates[slot_name] = sealed
        return updates

    async def _load_active_plugin_and_player(
        self,
        *,
        plugin_name: str,
        player_claims: PlayerClaims,
    ) -> tuple[GamePlugin, PluginConfig, Player]:
        plugin = self._plugin_registry.get(plugin_name)
        if player_claims.app_id not in plugin.manifest.allowed_app_ids:
            raise ForbiddenError("AppID is not allowed for this plugin")

        config = await self._plugin_repo.get_by_app_and_name(
            app_id=player_claims.app_id,
            plugin_name=plugin_name,
        )
        if config is None or not config.is_active:
            raise ForbiddenError("Plugin is not enabled for this app")

        player = await self._player_repo.get_by_app_and_steam(
            app_id=player_claims.app_id,
            steam_id=player_claims.steam_id,
        )
        if (
            player is None
            or not player.is_active
            or await self._player_repo.has_active_ban(player_claims.app_id, player_claims.steam_id)
        ):
            raise ForbiddenError("Player is banned or disabled")

        return plugin, config, player

    async def _prepare_context(
        self,
        *,
        plugin_name: str,
        player_claims: PlayerClaims,
        request_id: str,
        consume_rate_limit: bool = True,
        incoming_contexts: dict[str, str | None] | None = None,
    ) -> tuple[GamePlugin, PluginContext]:
        if consume_rate_limit:
            await self._rate_limiter.check_request_allowed(
                player_claims.app_id,
                player_claims.steam_id,
            )

        plugin, config, player = await self._load_active_plugin_and_player(
            plugin_name=plugin_name,
            player_claims=player_claims,
        )

        if player.quota_limit_usd is not None:
            reserved_micro = await self._quota_service.get_reserved_micro(
                player.app_id,
                player.steam_id,
            )
            if usd_to_micro(Decimal(str(player.total_cost_usd))) + reserved_micro >= usd_to_micro(
                player.quota_limit_usd
            ):
                raise ForbiddenError("Player quota limit exceeded")

        active_bindings = self._plugin_repo.active_bindings_map(config)
        scoped_llm = ScopedLLMClient(
            request_id=request_id,
            player=player,
            plugin_manifest=plugin.manifest,
            plugin_config=config,
            bindings_by_slot=active_bindings,
            llm_router=self._llm_router,
            player_repo=self._player_repo,
            usage_repo=self._usage_repo,
            audit_repo=self._audit_repo,
            rate_limiter=self._rate_limiter,
            quota_service=self._quota_service,
            settings=self._settings,
        )
        slot_configs = {slot: dict(b.risk_config or {}) for slot, b in active_bindings.items()}
        default_store, slot_sessions = self._build_session_stores(
            manifest=plugin.manifest,
            player_claims=player_claims,
            config=config,
            incoming_contexts=incoming_contexts or {},
        )
        ctx = PluginContext(
            request_id=request_id,
            app_id=player_claims.app_id,
            steam_id=player_claims.steam_id,
            plugin_name=plugin_name,
            max_input_chars=config.max_input_chars,
            plugin_settings=dict(config.plugin_settings or {}),
            session_store=default_store,
            llm=scoped_llm,
            slot_configs=slot_configs,
            plugin_dir=self._plugin_registry.get_plugin_dir(plugin_name),
            slot_sessions=slot_sessions,
        )
        return plugin, ctx

    async def invoke(
        self,
        *,
        plugin_name: str,
        payload: dict[str, Any],
        player_claims: PlayerClaims,
        request_id: str,
    ) -> dict[str, Any]:
        plugin_payload, incoming_contexts = self.extract_incoming_contexts(payload)
        plugin, ctx = await self._prepare_context(
            plugin_name=plugin_name,
            player_claims=player_claims,
            request_id=request_id,
            incoming_contexts=incoming_contexts,
        )
        try:
            result = await plugin.handle(plugin_payload, ctx)
        except ValidationError as exc:
            raise GatewayError(
                status_code=422,
                code="VALIDATION_ERROR",
                message=_format_validation_error(exc),
            ) from exc
        context_updates = await self.finalize_contexts(ctx)
        if context_updates:
            return {**result, "_contexts": context_updates}
        return result

    async def prepare_stream(
        self,
        *,
        plugin_name: str,
        player_claims: PlayerClaims,
        request_id: str,
        consume_rate_limit: bool = True,
        incoming_contexts: dict[str, str | None] | None = None,
    ) -> tuple[GamePlugin, PluginContext]:
        plugin, ctx = await self._prepare_context(
            plugin_name=plugin_name,
            player_claims=player_claims,
            request_id=request_id,
            consume_rate_limit=consume_rate_limit,
            incoming_contexts=incoming_contexts,
        )
        if not plugin.manifest.supports_stream:
            raise GatewayError(
                status_code=400,
                code="STREAM_NOT_SUPPORTED",
                message=f"Plugin '{plugin_name}' does not support streaming",
            )
        return plugin, ctx

    async def _require_server_session_store(
        self,
        *,
        plugin_name: str,
        player_claims: PlayerClaims,
        slot: str | None = None,
    ) -> tuple[PluginConfig, RedisSessionStore]:
        plugin, config, _ = await self._load_active_plugin_and_player(
            plugin_name=plugin_name,
            player_claims=player_claims,
        )
        server_slots = [
            spec for spec in plugin.manifest.llm_slots if spec.context_mode == "server_session"
        ]
        if not server_slots:
            raise GatewayError(
                status_code=400,
                code="SESSION_NOT_ENABLED",
                message="Plugin does not declare any server_session LLM slot",
            )
        if slot is not None:
            cleaned_slot = slot.strip()
            target_spec = next((s for s in server_slots if s.slot == cleaned_slot), None)
            if target_spec is None:
                raise GatewayError(
                    status_code=400,
                    code="SESSION_NOT_ENABLED",
                    message=(
                        f"LLM slot '{cleaned_slot}' does not declare server_session context mode"
                    ),
                )
        elif len(server_slots) == 1:
            target_spec = server_slots[0]
        else:
            raise GatewayError(
                status_code=422,
                code="VALIDATION_ERROR",
                message=(
                    "Query parameter 'slot' is required when plugin declares "
                    "multiple server_session slots"
                ),
            )

        return config, self._build_redis_session_store(
            player_claims=player_claims,
            config=config,
            scope_name=f"{config.plugin_name}:{target_spec.slot}",
            max_history_turns=target_spec.max_history_turns,
            max_session_bytes=target_spec.max_context_bytes,
        )

    async def create_session(
        self,
        *,
        plugin_name: str,
        player_claims: PlayerClaims,
        slot: str | None = None,
    ) -> tuple[str, int]:
        config, store = await self._require_server_session_store(
            plugin_name=plugin_name,
            player_claims=player_claims,
            slot=slot,
        )
        session_id = await store.create_session()
        return session_id, config.session_idle_ttl_seconds

    async def delete_session(
        self,
        *,
        plugin_name: str,
        session_id: str,
        player_claims: PlayerClaims,
        slot: str | None = None,
    ) -> bool:
        _, store = await self._require_server_session_store(
            plugin_name=plugin_name,
            player_claims=player_claims,
            slot=slot,
        )
        return await store.delete_session(session_id)
