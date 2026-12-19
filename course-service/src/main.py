"""Course service application entry point."""

import logging
import logging.config

import yaml

from src.core.config import get_settings
from src.web.api.assignments import (
    assignment_router,
)
from src.web.api.assignments import course_router as assignments_course_router
from src.web.api.courses import router as courses_router
from src.web.api.reviews import router as reviews_router
from src.web.api.submissions import assignment_router as submissions_assignment_router
from src.web.api.submissions import submission_router
from src.web.api.users import router as users_router
from src.web.api.webhooks import router as webhooks_router
from src.web.app import apply_openapi_contract, create_app
from src.web.lifespans import lifespan_app
from src.web.routers import service_router

logger = logging.getLogger(__name__)

if __name__ == "src.main":
    with open("log-config.yaml", "r", encoding="UTF-8") as f:
        log_config = yaml.safe_load(f)
        logging.config.dictConfig(log_config)
    settings = get_settings()
    routers = (
        service_router,
        courses_router,
        users_router,
        assignments_course_router,
        assignment_router,
        submissions_assignment_router,
        submission_router,
        reviews_router,
        webhooks_router,
    )
    app = create_app(settings, routers, lifespan=lifespan_app)
    with open("openapi.yaml", encoding="utf-8") as f:
        apply_openapi_contract(app, yaml.safe_load(f))
    logger.debug("Created app=%s", app)
