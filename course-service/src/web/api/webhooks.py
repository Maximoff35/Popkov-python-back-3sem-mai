"""Signed delivery of a finished grade from the grading service."""

import hmac
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from src.application.grading import receive_grade
from src.core.config import get_settings
from src.core.webhook import sign_event
from src.schemas.models import GradeEvent
from src.web.dependencies import UnitOfWorkDep

router = APIRouter(prefix="/api/v1/webhooks", tags=["Webhooks"])


async def verify_webhook(request: Request) -> None:
    """Authenticate the original request bytes before changing any data."""
    settings = get_settings()
    if settings.webhook_secret is None:
        raise HTTPException(503, "Grading webhook is disabled")
    timestamp = request.headers.get("X-Webhook-Timestamp", "")
    signature = request.headers.get("X-Webhook-Signature", "")
    if (
        len(request.headers.getlist("X-Webhook-Timestamp")) != 1
        or len(request.headers.getlist("X-Webhook-Signature")) != 1
        or not re.fullmatch(r"[0-9]{1,12}", timestamp)
        or abs(int(time.time()) - int(timestamp)) > settings.webhook_tolerance
        or not signature.isascii()
    ):
        raise HTTPException(401, "Invalid webhook headers or expired timestamp")

    secret = settings.webhook_secret.get_secret_value()
    expected = sign_event(secret, timestamp, await request.body())
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "Invalid webhook signature")


@router.post("/grader", dependencies=[Depends(verify_webhook)])
async def grader_webhook(
    event: GradeEvent, unit_of_work: UnitOfWorkDep
) -> dict[str, bool]:
    """Acknowledge only after the transaction succeeds, including safe replays."""
    duplicate = await receive_grade(unit_of_work, event)
    return {"duplicate": duplicate}
