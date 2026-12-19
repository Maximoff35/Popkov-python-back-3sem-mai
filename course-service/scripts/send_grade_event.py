"""Replay a saved grader event. Keep the JSON file until delivery is confirmed."""

import argparse
import asyncio
from pathlib import Path

import httpx

from src.core.config import get_settings
from src.core.external_client import ExternalServiceClient, ExternalServiceError
from src.schemas.models import GradeEvent


async def send_file(
    path: Path, transport: httpx.AsyncBaseTransport | None = None
) -> bool:
    """Use the original event ID and bytes even when an acknowledgement is lost."""
    settings = get_settings()
    if settings.webhook_secret is None:
        raise ValueError("Set WEBHOOK_SECRET in course-service/.env")
    body = path.read_bytes()
    GradeEvent.model_validate_json(body)
    client = ExternalServiceClient(
        settings.webhook_url,
        timeout=settings.grader_timeout,
        retries=settings.grader_retries,
        backoff=settings.grader_backoff,
        transport=transport,
    )
    try:
        return await client.deliver_grade(
            body, settings.webhook_secret.get_secret_value()
        )
    finally:
        await client.close()


def main() -> None:
    """Send a local JSON file to the course service."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event", type=Path)
    args = parser.parse_args()
    try:
        duplicate = asyncio.run(send_file(args.event))
    except ExternalServiceError as exc:
        parser.exit(1, f"{exc}. Keep the file for redelivery. {exc.__cause__}\n")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print("Already received" if duplicate else "Grade received")


if __name__ == "__main__":
    main()
