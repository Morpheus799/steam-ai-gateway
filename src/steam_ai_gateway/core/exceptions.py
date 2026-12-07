import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from steam_ai_gateway.schemas.common import ErrorDetail, ErrorResponse

logger = logging.getLogger(__name__)


class GatewayError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers
        super().__init__(message)


class AuthError(GatewayError):
    def __init__(self, message: str = "Authentication failed") -> None:
        super().__init__(status_code=401, code="AUTH_FAILED", message=message)


class ForbiddenError(GatewayError):
    def __init__(self, message: str = "Access forbidden") -> None:
        super().__init__(status_code=403, code="FORBIDDEN", message=message)


class NotFoundError(GatewayError):
    def __init__(self, message: str = "Resource not found") -> None:
        super().__init__(status_code=404, code="NOT_FOUND", message=message)


class RateLimitError(GatewayError):
    def __init__(
        self,
        message: str = "Rate limit exceeded",
        *,
        code: str = "RATE_LIMITED",
        retry_after: int | None = None,
    ) -> None:
        headers = {"Retry-After": str(max(1, retry_after))} if retry_after is not None else None
        super().__init__(status_code=429, code=code, message=message, headers=headers)


class RiskBlockedError(GatewayError):
    def __init__(self, message: str = "Request blocked by risk control") -> None:
        super().__init__(status_code=403, code="RISK_BLOCKED", message=message)


class UpstreamError(GatewayError):
    def __init__(self, message: str = "Upstream service unavailable") -> None:
        super().__init__(status_code=502, code="UPSTREAM_ERROR", message=message)


def _get_request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "unknown"))


def _error_json_response(
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    payload = ErrorResponse(error=ErrorDetail(code=code, message=message, request_id=request_id))
    headers = {"X-Request-ID": request_id}
    if extra_headers:
        headers.update(extra_headers)
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(GatewayError)
    async def handle_gateway_error(request: Request, exc: GatewayError) -> JSONResponse:
        return _error_json_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=_get_request_id(request),
            extra_headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        if errors:
            first = errors[0]
            loc = ".".join(str(part) for part in first.get("loc", []))
            msg = f"{loc}: {first.get('msg', 'Invalid input')}"
        else:
            msg = "Invalid request payload"
        return _error_json_response(
            status_code=422,
            code="VALIDATION_ERROR",
            message=msg,
            request_id=_get_request_id(request),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "HTTP error"
        return _error_json_response(
            status_code=exc.status_code,
            code=f"HTTP_{exc.status_code}",
            message=detail,
            request_id=_get_request_id(request),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = _get_request_id(request)
        logger.exception("Unhandled error for request_id=%s", request_id, exc_info=exc)
        return _error_json_response(
            status_code=500,
            code="INTERNAL_ERROR",
            message="Internal server error",
            request_id=request_id,
        )
