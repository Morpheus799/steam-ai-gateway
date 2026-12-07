from fastapi import FastAPI
from sqladmin import Admin
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from steam_ai_gateway.admin.auth import AdminAuth
from steam_ai_gateway.admin.views import create_admin_views
from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.core.exceptions import RateLimitError


async def _handle_admin_rate_limit(request: Request, exc: Exception) -> PlainTextResponse:
    _ = request
    assert isinstance(exc, RateLimitError)
    return PlainTextResponse(
        content=exc.message,
        status_code=exc.status_code,
        headers=exc.headers,
    )


def setup_admin(
    app: FastAPI,
    *,
    engine: AsyncEngine,
    settings: Settings,
) -> Admin:
    admin = Admin(
        app=app,
        engine=engine,
        base_url=settings.sqladmin_base_path,
        title=f"{settings.app_name} Admin",
        authentication_backend=AdminAuth(settings),
        debug=settings.debug,
    )
    admin.admin.state.main_app = app
    admin.admin.add_exception_handler(RateLimitError, _handle_admin_rate_limit)
    for view_cls in create_admin_views(app):
        admin.add_view(view_cls)
    return admin
