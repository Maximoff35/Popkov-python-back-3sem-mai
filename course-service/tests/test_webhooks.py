"""Verify the grader's signed HTTP requests and persistent acknowledgements."""

import asyncio
import hmac
import json
import time
from secrets import token_hex
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from scripts.send_grade_event import send_file
from src.core.config import get_settings
from src.core.external_client import ExternalServiceError, ExternalServiceTimeout
from src.main import app
from tests.test_api import create_submission, headers, setup_scenario

PATH = "/api/v1/webhooks/grader"
SECRET = token_hex(32)


@pytest.fixture(autouse=True)
def configure_webhook(migrated_db, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "webhook_secret", SecretStr(SECRET))
    monkeypatch.setattr(settings, "webhook_tolerance", 300)
    monkeypatch.setattr(settings, "dev_bootstrap_admin", True)


def signed(body, *, offset=0, secret=SECRET):
    timestamp = str(int(time.time()) + offset)
    message = timestamp.encode() + b"." + body
    digest = hmac.new(secret.encode(), message, "sha256").hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature": f"sha256={digest}",
    }


def deliver(client, event):
    body = json.dumps(event).encode()
    return client.post(PATH, content=body, headers=signed(body))


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert (error["status"], error["code"], error["path"]) == (status, code, PATH)
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_webhook_authentication(monkeypatch):
    body = json.dumps(
        {"id": str(uuid4()), "submission_id": str(uuid4()), "score": 82}
    ).encode()
    valid = signed(body)
    with TestClient(app) as client:
        for key in ("X-Webhook-Timestamp", "X-Webhook-Signature"):
            missing = valid.copy()
            del missing[key]
            repeated = [*valid.items(), (key, valid[key])]
            for invalid in (missing, repeated):
                response = client.post(PATH, content=body, headers=invalid)
                assert_error(response, 401, "UNAUTHORIZED")

        for invalid in (
            signed(body, secret=get_settings().jwt_secret),
            signed(body, offset=-600),
            signed(body, offset=600),
            {**valid, "X-Webhook-Timestamp": "invalid"},
        ):
            response = client.post(PATH, content=body, headers=invalid)
            assert_error(response, 401, "UNAUTHORIZED")

        # A trailing space changes the bytes while preserving the JSON value.
        tampered = client.post(PATH, content=body + b" ", headers=valid)
        assert_error(tampered, 401, "UNAUTHORIZED")
        monkeypatch.setattr(get_settings(), "webhook_secret", None)
        disabled = client.post(PATH, content=body, headers=valid)
        assert_error(disabled, 503, "SERVICE_UNAVAILABLE")


def test_signed_invalid_payload_and_unknown_submission():
    event = {"id": str(uuid4()), "submission_id": str(uuid4()), "score": 42}
    with TestClient(app) as client:
        for score in (-1, 101, False, "42", 42.0):
            response = deliver(client, {**event, "score": score})
            assert_error(response, 422, "VALIDATION_ERROR")
        assert_error(deliver(client, {**event, "extra": 1}), 422, "VALIDATION_ERROR")
        assert_error(deliver(client, event), 404, "NOT_FOUND")


def test_recover_failed_submission_and_replay_after_restart(monkeypatch):
    with TestClient(app) as client:
        grader = AsyncMock(side_effect=ExternalServiceTimeout("No response"))
        monkeypatch.setattr(app.state.grader, "evaluate", grader)
        professor, student, _, assignment = setup_scenario(client)
        submission = create_submission(client, assignment["id"], student["id"])
        assert submission.status_code == 201
        grader.assert_awaited_once()
        submission_id = submission.json()["id"]
        url = f"/api/v1/submissions/{submission_id}"
        auth = headers(student["id"], "student")
        assert client.get(url, headers=auth).json()["status"] == "FAILED"

        event = {"id": str(uuid4()), "submission_id": submission_id, "score": 82}
        first = deliver(client, event)
        assert first.status_code == 200 and first.json() == {"duplicate": False}
        assert client.get(url, headers=auth).json()["status"] == "COMPLETED"
        changed = {**event, "score": 90}
        assert_error(deliver(client, changed), 409, "CONFLICT")
        assert_error(deliver(client, {**changed, "id": str(uuid4())}), 409, "CONFLICT")

    with TestClient(app) as client:
        replay = deliver(client, event)
        assert replay.status_code == 200 and replay.json() == {"duplicate": True}
        review = client.post(
            f"{url}/review",
            headers=headers(professor["id"], "professor", post=True),
            json={"final_score": 95},
        )
        assert review.status_code == 201 and review.json()["auto_score"] == 82


def test_lost_acknowledgement_retries_same_file(tmp_path, monkeypatch):
    """Lose a real success response and deliver the same bytes a second time."""
    settings = get_settings()
    monkeypatch.setattr(settings, "webhook_url", f"http://testserver{PATH}")
    monkeypatch.setattr(settings, "grader_backoff", 0)
    monkeypatch.setattr(settings, "grader_retries", 1)
    replies = []
    with TestClient(app) as client:
        parameters = client.get("/openapi.json").json()["paths"][PATH]["post"]
        assert {p["name"] for p in parameters["parameters"] if p["required"]} == {
            "X-Webhook-Signature",
            "X-Webhook-Timestamp",
        }
        monkeypatch.setattr(app.state.grader, "evaluate", AsyncMock(return_value=87))
        _, student, _, assignment = setup_scenario(client)
        submission = create_submission(client, assignment["id"], student["id"]).json()
        event = {"id": str(uuid4()), "submission_id": submission["id"], "score": 87}
        path = tmp_path / "event.json"
        body = json.dumps(event, indent=2).encode()
        path.write_bytes(body)

        def network(request):
            assert request.content == body
            response = client.post(
                request.url.path, content=request.content, headers=dict(request.headers)
            )
            assert response.status_code == 200, response.text
            replies.append(response.json())
            if len(replies) == 1:
                raise httpx.ReadTimeout("Acknowledgement lost")
            return httpx.Response(200, json=response.json())

        assert asyncio.run(send_file(path, httpx.MockTransport(network))) is True
        assert replies == [{"duplicate": False}, {"duplicate": True}]
        assert path.read_bytes() == body


def test_sender_keeps_event_when_delivery_fails(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "grader_backoff", 0)
    monkeypatch.setattr(settings, "grader_retries", 2)
    path = tmp_path / "pending.json"
    event = {"id": str(uuid4()), "submission_id": str(uuid4()), "score": 50}
    path.write_text(json.dumps(event), encoding="utf-8")
    for status, attempts in ((503, 3), (401, 1), (200, 1)):
        unavailable = AsyncMock(return_value=httpx.Response(status))
        with pytest.raises(ExternalServiceError):
            asyncio.run(send_file(path, httpx.MockTransport(unavailable)))
        assert unavailable.await_count == attempts
        assert json.loads(path.read_bytes()) == event
