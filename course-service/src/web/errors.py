"""Unified HTTP error handling."""

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from src.application.errors import (
    AccessDenied,
    BusinessError,
    Conflict,
    InconsistentState,
    InvalidInput,
    ResourceNotFound,
)

ERROR_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "TOO_MANY_REQUESTS",
    500: "INTERNAL_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


BUSINESS_ERROR_STATUS: dict[type[BusinessError], int] = {
    AccessDenied: 403,
    ResourceNotFound: 404,
    Conflict: 409,
    InvalidInput: 422,
    InconsistentState: 500,
}


def error_response(
    request: Request,
    status_code: int,
    message: str,
    code: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Create an error response matching the OpenAPI contract."""

    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code or ERROR_CODES.get(status_code, "HTTP_ERROR"),
                "message": message,
                "status": status_code,
                "path": request.url.path,
                "request_id": str(getattr(request.state, "request_id", "")),
            }
        },
        headers=headers,
    )


async def http_exception_handler(
    request: Request,
    exc: HTTPException,
) -> JSONResponse:
    """Handle HTTP errors raised by FastAPI or application code."""

    return error_response(
        request=request,
        status_code=exc.status_code,
        message=str(exc.detail),
        headers=dict(exc.headers) if exc.headers else None,
    )


async def business_exception_handler(
    request: Request, exc: BusinessError
) -> JSONResponse:
    """Translate a use-case failure into the existing API error envelope."""
    return error_response(
        request, BUSINESS_ERROR_STATUS.get(type(exc), 500), str(exc), exc.code
    )


async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Handle invalid path, query, header and body parameters."""

    errors = jsonable_encoder(exc.errors(), exclude={"input", "ctx"})

    return error_response(
        request=request,
        status_code=422,
        message=str(errors),
    )
