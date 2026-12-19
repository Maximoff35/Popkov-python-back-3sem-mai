"""Black-box checks for the local Compose stack. Run explicitly with pytest e2e."""

from datetime import UTC, datetime, timedelta
from os import getenv
from time import monotonic, sleep
from uuid import uuid4

import httpx
import jwt

from src.core.config import get_settings


def auth(user_id=1, role="admin"):
    """Use a short-lived JWT signed with the same local secret as the API."""
    token = jwt.encode(
        {
            "sub": str(user_id),
            "role": role,
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        get_settings().jwt_secret,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


def create(client, path, actor, body=None):
    response = client.post(
        path, headers={**actor, "Idempotency-Key": str(uuid4())}, json=body
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_submission_to_final_review():
    """Exercise auth, storage, queue, worker, HTTP grader and the final review."""
    run_id = uuid4().hex[:12]
    port = int(getenv("E2E_PORT", "8000"))
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}/api/v1/", timeout=8, trust_env=False
    ) as client:
        assert client.get("courses").status_code == 401
        admin = auth()
        assert client.get("users", headers=admin).status_code == 200, (
            "Use the same .env as Compose and set DEV_BOOTSTRAP_ADMIN=true "
            "on a fresh test database."
        )
        users = {}
        for role in ("professor", "student"):
            users[role] = create(
                client,
                "users",
                admin,
                {
                    "role": role,
                    "full_name": f"Stack test {role}",
                    "email": f"{role}-{run_id}@example.org",
                },
            )["id"]
        student = auth(users["student"], "student")
        professor = auth(users["professor"], "professor")
        course = create(
            client,
            "courses",
            admin,
            {
                "title": f"Stack integration {run_id}",
                "description": (
                    "Verify the full grading flow across the API, queue and worker "
                    "on a separate local Compose database."
                ),
                "professor_id": users["professor"],
                "status": "PUBLISHED",
            },
        )
        path = f"courses/{course['id']}"
        assert client.get(path, headers=student).status_code == 403
        create(client, f"{path}/students/{users['student']}", admin)
        assert client.get(path, headers=student).status_code == 200
        assignment = create(
            client,
            f"{path}/assignments",
            professor,
            {"title": "HTTP grading", "description": "Submit a four-word solution."},
        )
        submit_path = f"assignments/{assignment['id']}/submissions"
        submission = create(
            client, submit_path, student, {"content": "one two three four"}
        )
        result_path = f"submissions/{submission['id']}"
        deadline = monotonic() + 40
        while True:
            result = client.get(result_path, headers=student).raise_for_status().json()
            if result["status"] == "COMPLETED":
                break
            assert result["status"] != "FAILED", result
            assert monotonic() < deadline, "Check the worker, Redis and grader logs"
            sleep(0.5)

        review_path = f"{result_path}/review"
        review = create(client, review_path, professor, {"final_score": 85})
        assert review["auto_score"] == 20
        stored = client.get(review_path, headers=student).raise_for_status().json()
        assert stored["final_score"] == 85
        assert stored["id"] == review["id"]
