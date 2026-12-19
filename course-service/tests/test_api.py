"""Integration tests for the course service API."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from src.core.config import get_settings
from src.core.external_client import (
    ExternalServiceError,
    ExternalServiceTimeout,
)
from src.main import app
from src.schemas.models import User, UserRole


@pytest.fixture
def api_client(monkeypatch, migrated_db):
    """Start the application with isolated test storage."""
    with TestClient(app) as client:
        client.portal.call(seed_admin, client.app.state.unit_of_work)
        monkeypatch.setattr(
            client.app.state.grader,
            "evaluate",
            AsyncMock(return_value=87),
        )
        yield client


async def seed_admin(unit_of_work):
    """Set up the authenticated test actor through the persistence interface."""
    async with unit_of_work(write=True) as transaction:
        users = transaction.repositories.users
        if await users.get(1) is None:
            assert await users.next_id() == 1
            await users.put(
                1,
                User(
                    id=1,
                    full_name="Test Administrator",
                    email="admin@example.com",
                    role=UserRole.ADMIN,
                    created_at=datetime.now(timezone.utc),
                ),
            )
            await transaction.commit()


def drain_outbox(client):
    """Wait for committed events without a polling sleep in the tests."""
    client.portal.call(client.app.state.outbox_worker.drain)


def headers(user_id=1, role="admin", post=False):
    """Generate a valid JWT and optional idempotency header."""
    payload = {
        "sub": str(user_id),
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }

    token = jwt.encode(
        payload,
        get_settings().jwt_secret,
        algorithm="HS256",
    )

    result = {"Authorization": f"Bearer {token}"}

    if post:
        result["Idempotency-Key"] = str(uuid4())

    return result


def create_user(client, role, name, email):
    """Create a user through the public API."""
    response = client.post(
        "/api/v1/users",
        headers=headers(post=True),
        json={
            "full_name": name,
            "email": email,
            "role": role,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_course(client, professor_id):
    """Create a course through the public API."""
    response = client.post(
        "/api/v1/courses",
        headers=headers(post=True),
        json={
            "title": "Advanced Python Backend Development",
            "description": (
                "A comprehensive practical course about FastAPI, "
                "asynchronous programming, REST API development "
                "and automated testing."
            ),
            "professor_id": professor_id,
            "status": "PUBLISHED",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_assignment(client, course_id, professor_id):
    """Create an assignment through the public API."""
    response = client.post(
        f"/api/v1/courses/{course_id}/assignments",
        headers=headers(professor_id, "professor", post=True),
        json={
            "title": "Implement REST API using FastAPI",
            "description": (
                "Develop a complete REST API for managing courses, "
                "assignments and submissions, including authentication, "
                "validation and automated testing."
            ),
            "deadline": "2026-12-01T18:00:00Z",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def setup_scenario(client):
    """Create a professor, student, course and assignment."""
    professor = create_user(
        client, "professor", "Test Professor", "professor@example.com"
    )
    student = create_user(
        client, "student", "Test Student", "student@example.com"
    )

    course = create_course(client, professor["id"])

    response = client.post(
        f"/api/v1/courses/{course['id']}/students/{student['id']}",
        headers=headers(post=True),
    )
    assert response.status_code == 201, response.text

    assignment = create_assignment(
        client, course["id"], professor["id"]
    )

    return professor, student, course, assignment


def create_submission(client, assignment_id, student_id):
    """Submit a solution as a student."""
    response = client.post(
        f"/api/v1/assignments/{assignment_id}/submissions",
        headers=headers(student_id, "student", post=True),
        json={
            "content": (
                "My complete implementation of the REST API "
                "using FastAPI and asynchronous endpoints."
            ),
        },
    )
    if response.status_code == 201:
        drain_outbox(client)
    return response


def test_restart_preserves_user_and_cached_response(migrated_db, monkeypatch):
    """The second application lifespan opens the same DB using a new engine."""
    monkeypatch.setattr(get_settings(), "dev_bootstrap_admin", True)
    request_headers = headers(post=True)
    body = {
        "full_name": "Persistent Student",
        "role": "student",
        "email": "persistent@example.org",
    }
    with TestClient(app) as client:
        first = client.post("/api/v1/users", json=body, headers=request_headers)
        assert first.status_code == 201
        assert first.json()["id"] == 2
    with TestClient(app) as client:
        replay = client.post("/api/v1/users", json=body, headers=request_headers)
        assert replay.status_code == 201
        assert replay.json() == first.json()
        assert client.get("/api/v1/users/2", headers=headers()).json() == first.json()
        users = client.get("/api/v1/users", headers=headers()).json()
        assert users["pagination"]["total"] == 2


def test_users_crud(api_client):
    client = api_client

    user = create_user(
        client, "professor", "Test Professor", "test@example.com"
    )
    user_id = user["id"]
    assert user["role"] == "professor"

    response = client.get(
        "/api/v1/users", headers=headers(),
        params={"limit": 1}
    )
    assert response.status_code == 200
    assert response.json()["pagination"]["total"] == 2
    assert [item["id"] for item in response.json()["data"]] == [user_id]

    response = client.get(
        f"/api/v1/users/{user_id}", headers=headers()
    )
    assert response.status_code == 200
    assert response.json()["id"] == user_id

    response = client.patch(
        f"/api/v1/users/{user_id}",
        headers=headers(),
        json={"full_name": "Updated Professor"},
    )
    assert response.status_code == 200
    assert response.json()["full_name"] == "Updated Professor"

    response = client.delete(
        f"/api/v1/users/{user_id}", headers=headers()
    )
    assert response.status_code == 204

    response = client.get(
        f"/api/v1/users/{user_id}", headers=headers()
    )
    assert response.status_code == 404


def test_courses_crud(api_client):
    client = api_client

    professor = create_user(
        client, "professor", "Test Professor", "professor@example.com"
    )
    student = create_user(
        client, "student", "Test Student", "student@example.com"
    )

    course = create_course(client, professor["id"])
    course_id = course["id"]
    UUID(course_id)

    response = client.get(
        "/api/v1/courses", headers=headers()
    )
    assert response.status_code == 200
    assert response.json()["pagination"]["total"] == 1

    response = client.get(
        f"/api/v1/courses/{course_id}", headers=headers()
    )
    assert response.status_code == 200
    assert response.json()["id"] == course_id

    response = client.patch(
        f"/api/v1/courses/{course_id}",
        headers=headers(professor["id"], "professor"),
        json={"title": "Updated Advanced Python Backend Course"},
    )
    assert response.status_code == 200
    assert response.json()["title"] == (
        "Updated Advanced Python Backend Course"
    )

    response = client.put(
        f"/api/v1/courses/{course_id}",
        headers=headers(),
        json={
            "title": "Completely Updated Python Backend Course",
            "description": (
                "A fully updated comprehensive course covering "
                "backend architecture, FastAPI, asynchronous "
                "programming and API testing."
            ),
            "professor_id": professor["id"],
            "status": "PUBLISHED",
        },
    )
    assert response.status_code == 200
    assert response.json()["id"] == course_id
    assert response.json()["status"] == "PUBLISHED"

    response = client.post(
        f"/api/v1/courses/{course_id}/students/{student['id']}",
        headers=headers(post=True),
    )
    assert response.status_code == 201

    response = client.get(
        f"/api/v1/courses/{course_id}/students",
        headers=headers(professor["id"], "professor"),
    )
    assert response.status_code == 200
    assert student["id"] in response.json()["students_ids"]

    response = client.get(
        f"/api/v1/courses/{course_id}",
        headers=headers(student["id"], "student"),
    )
    assert response.status_code == 200

    response = client.delete(
        f"/api/v1/courses/{course_id}/students/{student['id']}",
        headers=headers(),
    )
    assert response.status_code == 204

    response = client.delete(
        f"/api/v1/courses/{course_id}",
        headers=headers(),
    )
    assert response.status_code == 204


def test_assignments_crud(api_client):
    client = api_client

    professor = create_user(
        client, "professor", "Test Professor", "professor@example.com"
    )
    course = create_course(client, professor["id"])

    assignment = create_assignment(
        client, course["id"], professor["id"]
    )
    assignment_id = assignment["id"]

    response = client.get(
        f"/api/v1/courses/{course['id']}/assignments",
        headers=headers(professor["id"], "professor"),
    )
    assert response.status_code == 200
    assert response.json()["pagination"]["total"] == 1

    for cutoff, expected_ids in (
        ("2026-12-01T17:00:00Z", []),
        ("2026-12-01T18:00:00Z", [assignment_id]),
        ("2026-12-01T19:00:00Z", [assignment_id]),
    ):
        response = client.get(
            f"/api/v1/courses/{course['id']}/assignments",
            headers=headers(professor["id"], "professor"),
            params={"deadline": cutoff},
        )
        assert response.status_code == 200
        assert [item["id"] for item in response.json()["data"]] == expected_ids

    response = client.get(
        f"/api/v1/assignments/{assignment_id}",
        headers=headers(professor["id"], "professor"),
    )
    assert response.status_code == 200
    assert response.json()["course_id"] == course["id"]

    response = client.patch(
        f"/api/v1/assignments/{assignment_id}",
        headers=headers(professor["id"], "professor"),
        json={"title": "Implement Advanced REST API using FastAPI"},
    )
    assert response.status_code == 200
    assert response.json()["title"] == (
        "Implement Advanced REST API using FastAPI"
    )

    response = client.delete(
        f"/api/v1/assignments/{assignment_id}",
        headers=headers(professor["id"], "professor"),
    )
    assert response.status_code == 204

    response = client.get(
        f"/api/v1/assignments/{assignment_id}",
        headers=headers(professor["id"], "professor"),
    )
    assert response.status_code == 404


def test_submissions_and_attempt_limit(api_client):
    client = api_client
    professor, student, course, assignment = setup_scenario(client)

    assignment_id = assignment["id"]
    student_id = student["id"]

    first = create_submission(client, assignment_id, student_id)
    assert first.status_code == 201, first.text
    assert first.json()["attempt_number"] == 1
    assert first.json()["status"] == "SUBMITTED"

    submission_id = first.json()["id"]

    response = client.get(
        f"/api/v1/submissions/{submission_id}",
        headers=headers(student_id, "student"),
    )
    assert response.status_code == 200
    assert response.json()["id"] == submission_id

    response = client.get(
        f"/api/v1/assignments/{assignment_id}/submissions",
        headers=headers(professor["id"], "professor"),
    )
    assert response.status_code == 200
    assert response.json()["pagination"]["total"] == 1

    second = create_submission(client, assignment_id, student_id)
    third = create_submission(client, assignment_id, student_id)

    assert second.status_code == 201
    assert third.status_code == 201
    assert second.json()["attempt_number"] == 2
    assert third.json()["attempt_number"] == 3

    fourth = create_submission(client, assignment_id, student_id)
    assert fourth.status_code == 409

    assert fourth.json()["error"]["code"] == "SUBMISSION_LIMIT_EXCEEDED"


def test_reviews_crud(api_client, monkeypatch):
    client = api_client

    mock_evaluate = AsyncMock(return_value=87)

    monkeypatch.setattr(
        client.app.state.grader,
        "evaluate",
        mock_evaluate,
    )

    professor, student, course, assignment = setup_scenario(client)

    response = create_submission(
        client, assignment["id"], student["id"]
    )
    assert response.status_code == 201, response.text
    mock_evaluate.assert_awaited_once()

    submission_id = response.json()["id"]

    response = client.post(
        f"/api/v1/submissions/{submission_id}/review",
        headers=headers(professor["id"], "professor", post=True),
        json={
            "final_score": 85,
            "comment": "Good implementation",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["final_score"] == 85
    assert response.json()["professor_id"] == professor["id"]
    assert response.json()["auto_score"] == 87
    assert response.json()["final_score"] == 85
    mock_evaluate.assert_awaited_once()

    response = client.get(
        f"/api/v1/submissions/{submission_id}/review",
        headers=headers(student["id"], "student"),
    )
    assert response.status_code == 200
    assert response.json()["final_score"] == 85

    response = client.patch(
        f"/api/v1/submissions/{submission_id}/review",
        headers=headers(professor["id"], "professor"),
        json={
            "final_score": 95,
            "comment": "Excellent work",
        },
    )
    assert response.status_code == 200
    assert response.json()["final_score"] == 95

    response = client.post(
        f"/api/v1/submissions/{submission_id}/review",
        headers=headers(professor["id"], "professor", post=True),
        json={"final_score": 90},
    )
    assert response.status_code == 409


def test_authentication_and_errors(api_client):
    client = api_client

    response = client.get("/api/v1/users")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"

    student = create_user(
        client, "student", "Test Student", "student@example.com"
    )

    response = client.get(
        "/api/v1/users",
        headers=headers(student["id"], "student"),
    )
    assert response.status_code == 403

    response = client.patch(
        f"/api/v1/users/{student['id']}",
        headers=headers(student["id"], "student"),
        json={"role": "admin"},
    )
    assert response.status_code == 403

    response = client.get(
        "/api/v1/users/9999",
        headers=headers(),
    )
    assert response.status_code == 404

    error = response.json()["error"]
    UUID(error["request_id"])

    assert (
        response.headers["X-Request-ID"]
        == error["request_id"]
    )

    response = client.get(
        "/api/v1/courses?limit=1000",
        headers=headers(),
    )
    assert response.status_code == 422



def test_user_idempotency(api_client):
    client = api_client

    request_headers = headers(post=True)

    body = {
        "full_name": "Idempotent Test User",
        "email": "idempotent@example.com",
        "role": "student",
    }

    first = client.post(
        "/api/v1/users",
        headers=request_headers,
        json=body,
    )

    second = client.post(
        "/api/v1/users",
        headers=request_headers,
        json=body,
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()

    changed_body = {
        **body,
        "full_name": "Another Test User",
    }

    conflict = client.post(
        "/api/v1/users",
        headers=request_headers,
        json=changed_body,
    )

    assert conflict.status_code == 409

    users = client.get("/api/v1/users", headers=headers())
    assert users.json()["pagination"]["total"] == 2



def test_submission_idempotency(api_client):
    client = api_client

    professor, student, course, assignment = setup_scenario(client)

    url = f"/api/v1/assignments/{assignment['id']}/submissions"

    request_headers = headers(
        student["id"],
        "student",
        post=True,
    )

    body = {
        "content": (
            "My complete implementation of the REST API "
            "using FastAPI and asynchronous endpoints."
        ),
    }

    first = client.post(
        url,
        headers=request_headers,
        json=body,
    )

    repeated = client.post(
        url,
        headers=request_headers,
        json=body,
    )

    assert first.status_code == 201
    assert repeated.status_code == 201

    assert first.json()["id"] == repeated.json()["id"]
    assert repeated.json()["attempt_number"] == 1
    drain_outbox(client)
    client.app.state.grader.evaluate.assert_awaited_once()

    second = client.post(
        url,
        headers=headers(student["id"], "student", post=True),
        json=body,
    )

    assert second.status_code == 201
    assert second.json()["attempt_number"] == 2
    drain_outbox(client)
    assert client.app.state.grader.evaluate.await_count == 2

    response = client.get(
        url,
        headers=headers(professor["id"], "professor"),
    )

    assert response.status_code == 200
    assert response.json()["pagination"]["total"] == 2



@pytest.mark.parametrize(
    "exception",
    [
        ExternalServiceTimeout("Timeout"),
        ExternalServiceError("Service unavailable"),
    ],
)
def test_submission_external_service_failure(api_client, monkeypatch, exception):
    client = api_client
    professor, student, _, assignment = setup_scenario(client)

    mock_evaluate = AsyncMock(side_effect=exception)
    monkeypatch.setattr(client.app.state.grader, "evaluate", mock_evaluate)

    submission = create_submission(client, assignment["id"], student["id"])
    assert submission.status_code == 201, submission.text
    submission_id = submission.json()["id"]

    response = client.get(
        f"/api/v1/submissions/{submission_id}",
        headers=headers(student["id"], "student"),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "FAILED"

    review_url = f"/api/v1/submissions/{submission_id}/review"
    response = client.post(
        review_url,
        headers=headers(professor["id"], "professor", post=True),
        json={"final_score": 85},
    )
    assert response.status_code == 409
    assert response.headers["X-Request-ID"] == response.json()["error"]["request_id"]

    response = client.get(
        review_url,
        headers=headers(professor["id"], "professor"),
    )
    assert response.status_code == 404
    mock_evaluate.assert_awaited_once()
