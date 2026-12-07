import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request, Response

from steam_ai_gateway.admin import setup_admin
from steam_ai_gateway.api.admin import router as admin_router
from steam_ai_gateway.api.auth import router as auth_router
from steam_ai_gateway.api.game import router as game_router
from steam_ai_gateway.api.health import router as health_router
from steam_ai_gateway.clients.llm import LLMRouterService
from steam_ai_gateway.core.config import Settings, get_settings
from steam_ai_gateway.core.exceptions import register_exception_handlers
from steam_ai_gateway.core.logging import configure_logging, reset_request_id, set_request_id
from steam_ai_gateway.db.redis import build_redis_client
from steam_ai_gateway.db.session import build_engine, build_session_factory
from steam_ai_gateway.plugins_core.registry import PluginRegistry
from steam_ai_gateway.repositories.plugin import PluginConfigRepository
from steam_ai_gateway.repositories.provider import ProviderChannelRepository

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    settings: Settings = app.state.settings
    engine = app.state.db_engine
    session_factory = app.state.session_factory
    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(settings.steam_api_timeout_seconds),
        proxy=settings.outbound_proxy,
        trust_env=False,
    )
    llm_http_client = httpx.AsyncClient(
        proxy=settings.outbound_proxy,
        trust_env=False,
    )
    plugin_registry = PluginRegistry(runtime_dir=Path(settings.plugin_runtime_dir))
    plugin_registry.load_from_directory(Path(settings.plugins_dir))
    llm_router = LLMRouterService(settings, http_client=llm_http_client)
    redis_client = build_redis_client(settings)
    async with session_factory() as session:
        await PluginConfigRepository(session).sync_discovered_plugins(plugin_registry)
        active_channels = await ProviderChannelRepository(session).list_active()
        llm_router.reload_channels(active_channels)
    app.state.http_client = http_client
    app.state.llm_http_client = llm_http_client
    app.state.plugin_registry = plugin_registry
    app.state.llm_router = llm_router
    app.state.redis_client = redis_client
    try:
        yield
    finally:
        plugin_registry.close()
        await http_client.aclose()
        await llm_http_client.aclose()
        await engine.dispose()
        await redis_client.aclose()


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        settings = get_settings()

    configure_logging(settings.log_level)

    app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    app.state.settings = settings
    app.state.db_engine = engine
    app.state.session_factory = session_factory

    @app.middleware("http")
    async def attach_request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = uuid4().hex
        request.state.request_id = request_id
        token = set_request_id(request_id)
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            reset_request_id(token)
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "HTTP request completed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(game_router)
    app.include_router(admin_router)
    app.state.admin = setup_admin(app, engine=engine, settings=settings)

    return app


app = create_app()
