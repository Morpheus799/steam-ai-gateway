import secrets

from sqladmin.authentication import AuthenticationBackend
from starlette.requests import Request

from steam_ai_gateway.core.config import Settings
from steam_ai_gateway.services.ip_guard import IpGuardService, extract_client_ip
from steam_ai_gateway.services.settings_store import verify_current_admin_credentials


class AdminAuth(AuthenticationBackend):
    """独立于玩家 JWT 体系的管理后台会话认证（支持运行时凭据热更新与 IP 失败锁定）。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        super().__init__(
            secret_key=settings.admin_session_secret.get_secret_value(),
            https_only=(settings.app_env == "prod"),
            same_site="lax",
        )

    async def login(self, request: Request) -> bool:
        main_app = request.app.state.main_app
        settings = main_app.state.settings
        client_ip = extract_client_ip(request, settings)
        guard = IpGuardService(main_app.state.redis_client, settings)
        await guard.ensure_admin_login_allowed(client_ip)

        form = await request.form()
        username = str(form.get("username", ""))
        password = str(form.get("password", ""))
        if verify_current_admin_credentials(main_app, username, password):
            await guard.clear_admin_login_failures(client_ip)
            cv = int(getattr(main_app.state, "admin_credentials_version", 0))
            request.session.update(
                {
                    "user_id": main_app.state.settings.admin_username,
                    "admin_authenticated": True,
                    "admin_cv": cv,
                }
            )
            return True

        await guard.record_admin_login_failure(client_ip)
        return False

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        if not request.session.get("admin_authenticated"):
            return False
        main_app = request.app.state.main_app
        user_id = str(request.session.get("user_id", ""))
        session_cv = request.session.get("admin_cv", 0)
        current_cv = int(getattr(main_app.state, "admin_credentials_version", 0))
        if session_cv != current_cv:
            request.session.clear()
            return False
        return secrets.compare_digest(user_id, main_app.state.settings.admin_username)
