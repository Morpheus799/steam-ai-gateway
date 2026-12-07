from fastapi import FastAPI
from sqladmin import Admin
from sqlalchemy.ext.asyncio import AsyncEngine

from steam_ai_gateway.admin.auth import AdminAuth
from steam_ai_gateway.admin.views import create_admin_views
from steam_ai_gateway.core.config import Settings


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
    for view_cls in create_admin_views(app):
        admin.add_view(view_cls)
    return admin
