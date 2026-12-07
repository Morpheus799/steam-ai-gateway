import secrets

from sqladmin.authentication import AuthenticationBackend
from starlette.requests import Request

from steam_ai_gateway.core.config import Settings


class AdminAuth(AuthenticationBackend):
    """独立于玩家 JWT 体系的管理后台会话认证。"""

    def __init__(self, settings: Settings) -> None:
        self._username = settings.admin_username
        self._password = settings.admin_password.get_secret_value()
        super().__init__(
            secret_key=settings.admin_session_secret.get_secret_value(),
            https_only=(settings.app_env == "prod"),
            same_site="lax",
        )

    async def login(self, request: Request) -> bool:
        form = await request.form()
        username = str(form.get("username", ""))
        password = str(form.get("password", ""))
        username_ok = secrets.compare_digest(username, self._username)
        password_ok = secrets.compare_digest(password, self._password)
        if username_ok and password_ok:
            request.session.update({"user_id": self._username, "admin_authenticated": True})
            return True
        return False

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        if not request.session.get("admin_authenticated"):
            return False
        user_id = str(request.session.get("user_id", ""))
        return secrets.compare_digest(user_id, self._username)
