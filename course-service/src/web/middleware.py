"""Request correlation middleware."""

import logging
from uuid import uuid4

from fastapi import Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from src.web.errors import error_response

logger = logging.getLogger(__name__)


async def request_id_middleware(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Assign a correlation ID and handle unexpected errors."""

    request_id = str(uuid4())
    request.state.request_id = request_id

    try:
        response = await call_next(request)
    # At the HTTP boundary, log unexpected failures and return a correlated 500.
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Unhandled request error: %s", request_id)

        response = error_response(
            request=request,
            status_code=500,
            message="Internal server error",
        )

    response.headers["X-Request-ID"] = request_id

    return response
