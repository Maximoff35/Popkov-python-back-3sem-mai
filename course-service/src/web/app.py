"""FastAPI application factory."""

from collections.abc import Iterable
from typing import Any, cast

from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.types import HTTPExceptionHandler

from src.application.errors import BusinessError
from src.core.config import Settings
from src.web.errors import (
    business_exception_handler,
    http_exception_handler,
    validation_exception_handler,
)
from src.web.middleware import request_id_middleware


def create_app(
    settings: Settings, routers: Iterable[APIRouter], **params: Any
) -> FastAPI:
    """Create and configure the FastAPI application."""

    app_params = {**settings.app.model_dump(), **params}
    app = FastAPI(**app_params)

    app.middleware("http")(request_id_middleware)

    app.add_exception_handler(
        HTTPException,
        cast(HTTPExceptionHandler, http_exception_handler),
    )

    app.add_exception_handler(
        BusinessError,
        cast(HTTPExceptionHandler, business_exception_handler),
    )
    app.add_exception_handler(
        RequestValidationError,
        cast(HTTPExceptionHandler, validation_exception_handler),
    )

    for router in routers:
        app.include_router(router)

    return app


def apply_openapi_contract(app: FastAPI, contract: dict[str, Any]) -> None:
    """Document errors and headers that are checked directly on the request."""
    schema = app.openapi()
    components = schema.setdefault("components", {})
    components.setdefault("schemas", {})["Error"] = contract["components"]["schemas"][
        "Error"
    ]
    components["responses"] = contract["components"]["responses"]

    for path, methods in contract["paths"].items():
        for method, operation in schema["paths"].get(path, {}).items():
            if method in methods:
                for parameter in methods[method].get("parameters", []):
                    if parameter.get("in") == "header":
                        operation.setdefault("parameters", []).append(parameter)
                for status, response in methods[method]["responses"].items():
                    if status.startswith(("4", "5")):
                        operation["responses"][status] = response
