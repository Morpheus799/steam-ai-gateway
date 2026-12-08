import asyncio
import base64
import json
import logging
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from steam_ai_gateway.api.deps import CurrentGamePlayer, DbSession
from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import GatewayError
from steam_ai_gateway.core.media import (
    infer_audio_format,
    infer_image_mime_type,
    read_upload_limited,
)
from steam_ai_gateway.services.gateway import GatewayService, _format_validation_error
from steam_ai_gateway.services.rate_limit import RateLimitService
from steam_ai_gateway.services.token_store import PlayerTokenStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/game", tags=["game"])


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _build_gateway_service(request: Request, session: AsyncSession) -> GatewayService:
    settings = request.app.state.settings
    redis_client = request.app.state.redis_client
    return GatewayService(
        session=session,
        redis_client=redis_client,
        plugin_registry=request.app.state.plugin_registry,
        llm_router=request.app.state.llm_router,
        rate_limiter=RateLimitService(redis_client, settings),
        settings=settings,
    )


async def _parse_game_request_payload(request: Request, settings: Settings) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "").lower()
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        payload: dict[str, Any] = {}
        raw_payload = form.get("payload")
        if raw_payload is not None:
            if not isinstance(raw_payload, str):
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="form.payload: Input should be a JSON string",
                )
            try:
                parsed = json.loads(raw_payload)
            except ValueError as exc:
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="form.payload: Invalid JSON payload",
                ) from exc
            if not isinstance(parsed, dict):
                raise GatewayError(
                    status_code=422,
                    code="VALIDATION_ERROR",
                    message="form.payload: Input should be a JSON object",
                )
            payload.update(parsed)

        uploaded_images: list[dict[str, Any]] = list(payload.get("images") or [])
        uploaded_audios: list[dict[str, Any]] = list(payload.get("audios") or [])

        for key, value in form.multi_items():
            if isinstance(value, UploadFile):
                if key in ("image", "images"):
                    if len(uploaded_images) >= settings.max_images_per_request:
                        raise GatewayError(
                            status_code=422,
                            code="TOO_MANY_IMAGES",
                            message=(
                                "Image count exceeds max allowed limit "
                                f"{settings.max_images_per_request}"
                            ),
                        )
                    mime_type = infer_image_mime_type(value)
                    raw = await read_upload_limited(
                        value,
                        max_bytes=settings.max_image_bytes,
                        label="Image",
                    )
                    uploaded_images.append(
                        {
                            "mime_type": mime_type,
                            "data_base64": base64.b64encode(raw).decode("ascii"),
                        }
                    )
                elif key in ("audio", "audios"):
                    if len(uploaded_audios) >= settings.max_audios_per_request:
                        raise GatewayError(
                            status_code=422,
                            code="TOO_MANY_AUDIOS",
                            message=(
                                "Audio count exceeds max allowed limit "
                                f"{settings.max_audios_per_request}"
                            ),
                        )
                    audio_format = infer_audio_format(value)
                    raw = await read_upload_limited(
                        value,
                        max_bytes=settings.max_audio_bytes,
                        label="Audio",
                    )
                    uploaded_audios.append(
                        {
                            "format": audio_format,
                            "data_base64": base64.b64encode(raw).decode("ascii"),
                        }
                    )
                else:
                    raise GatewayError(
                        status_code=422,
                        code="VALIDATION_ERROR",
                        message=f"Unsupported upload field '{key}'; use 'images' or 'audios'",
                    )
            elif key != "payload" and raw_payload is None:
                if key == "stream":
                    lowered = value.strip().lower()
                    if lowered in ("true", "1"):
                        payload[key] = True
                    elif lowered in ("false", "0"):
                        payload[key] = False
                    else:
                        payload[key] = value
                else:
                    payload[key] = value

        if uploaded_images:
            payload["images"] = uploaded_images
        if uploaded_audios:
            payload["audios"] = uploaded_audios
        return payload

    try:
        parsed_json = await request.json()
    except ValueError as exc:
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="body: Invalid JSON payload",
        ) from exc
    if not isinstance(parsed_json, dict):
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="body: Input should be a JSON object",
        )
    return parsed_json


@router.post("/{plugin_name}")
async def invoke_game_plugin(
    plugin_name: str,
    request: Request,
    current_player: CurrentGamePlayer,
    session: DbSession,
) -> Any:
    payload = await _parse_game_request_payload(request, request.app.state.settings)
    stream_flag = payload.get("stream", False)
    if not isinstance(stream_flag, bool):
        raise GatewayError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="body.stream: Input should be a valid boolean",
        )

    request_id = str(getattr(request.state, "request_id", "unknown"))
    service = _build_gateway_service(request, session)

    if not stream_flag:
        return await service.invoke(
            plugin_name=plugin_name,
            payload=payload,
            player_claims=current_player,
            request_id=request_id,
        )

    # 先在返回 HTTP 200 流之前完成鉴权、限流、插件准入、封禁与流式支持检查
    plugin_payload, incoming_contexts = GatewayService.extract_incoming_contexts(payload)
    await service.prepare_stream(
        plugin_name=plugin_name,
        player_claims=current_player,
        request_id=request_id,
        consume_rate_limit=True,
        incoming_contexts=incoming_contexts,
    )

    token_store = PlayerTokenStore(request.app.state.redis_client)
    track_stream_slot = not current_player.is_draining
    if track_stream_slot:
        await token_store.acquire_stream_slot(
            app_id=current_player.app_id,
            steam_id=current_player.steam_id,
            jti=current_player.jti,
            ttl_seconds=request.app.state.settings.jwt_expire_seconds,
        )

    session_factory = request.app.state.session_factory

    async def event_stream() -> AsyncGenerator[str]:
        try:
            async with session_factory() as stream_session:
                stream_service = _build_gateway_service(request, stream_session)
                try:
                    plugin, ctx = await stream_service.prepare_stream(
                        plugin_name=plugin_name,
                        player_claims=current_player,
                        request_id=request_id,
                        consume_rate_limit=False,
                        incoming_contexts=incoming_contexts,
                    )
                    async for chunk in plugin.handle_stream(plugin_payload, ctx):
                        yield _format_sse("delta", chunk)
                    context_updates = await stream_service.finalize_contexts(ctx)
                    done_payload: dict[str, Any] = {"request_id": request_id}
                    if context_updates:
                        done_payload["contexts"] = context_updates
                    yield _format_sse("done", done_payload)
                except asyncio.CancelledError:
                    raise
                except ValidationError as exc:
                    yield _format_sse(
                        "error",
                        {
                            "code": "VALIDATION_ERROR",
                            "message": _format_validation_error(exc),
                            "request_id": request_id,
                        },
                    )
                except GatewayError as exc:
                    yield _format_sse(
                        "error",
                        {
                            "code": exc.code,
                            "message": exc.message,
                            "request_id": request_id,
                        },
                    )
                except Exception as exc:
                    logger.exception(
                        "Unhandled streaming error for request_id=%s",
                        request_id,
                        exc_info=exc,
                    )
                    yield _format_sse(
                        "error",
                        {
                            "code": "INTERNAL_ERROR",
                            "message": "Internal server error",
                            "request_id": request_id,
                        },
                    )
        finally:
            if track_stream_slot:
                try:
                    await asyncio.shield(
                        token_store.release_stream_slot(
                            app_id=current_player.app_id,
                            steam_id=current_player.steam_id,
                            jti=current_player.jti,
                        )
                    )
                except Exception:
                    logger.warning(
                        "Failed to release stream slot for request_id=%s",
                        request_id,
                    )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


class SessionCreateResponse(BaseModel):
    session_id: str
    idle_ttl_seconds: int


class SessionDeleteResponse(BaseModel):
    session_id: str
    deleted: bool


@router.post("/{plugin_name}/sessions", response_model=SessionCreateResponse, status_code=201)
async def create_game_session(
    plugin_name: str,
    request: Request,
    current_player: CurrentGamePlayer,
    session: DbSession,
    slot: str | None = None,
) -> SessionCreateResponse:
    service = _build_gateway_service(request, session)
    session_id, idle_ttl = await service.create_session(
        plugin_name=plugin_name,
        player_claims=current_player,
        slot=slot,
    )
    return SessionCreateResponse(session_id=session_id, idle_ttl_seconds=idle_ttl)


@router.delete("/{plugin_name}/sessions/{session_id}", response_model=SessionDeleteResponse)
async def delete_game_session(
    plugin_name: str,
    session_id: str,
    request: Request,
    current_player: CurrentGamePlayer,
    session: DbSession,
    slot: str | None = None,
) -> SessionDeleteResponse:
    service = _build_gateway_service(request, session)
    deleted = await service.delete_session(
        plugin_name=plugin_name,
        session_id=session_id,
        player_claims=current_player,
        slot=slot,
    )
    return SessionDeleteResponse(session_id=session_id, deleted=deleted)
