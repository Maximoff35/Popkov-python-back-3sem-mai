"""Prevent broken course memberships and startup failures on a second launch."""

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from src.core.config import get_settings
from src.main import app
from tests import test_api

api_client = test_api.api_client


def test_cannot_demote_last_admin(api_client):
    response = api_client.patch(
        "/api/v1/users/1", headers=test_api.headers(), json={"role": "student"}
    )
    assert response.status_code == 409
    assert (
        api_client.get("/api/v1/users", headers=test_api.headers()).status_code == 200
    )


def test_change_role_requires_leaving_courses(api_client):
    professor, student, course, _ = test_api.setup_scenario(api_client)
    for user in (professor, student):
        response = api_client.patch(
            f"/api/v1/users/{user['id']}",
            headers=test_api.headers(),
            json={"role": "admin"},
        )
        assert response.status_code == 409

    path = f"/api/v1/courses/{course['id']}/students/{student['id']}"
    assert api_client.delete(path, headers=test_api.headers()).status_code == 204
    changed = api_client.patch(
        f"/api/v1/users/{student['id']}",
        headers=test_api.headers(),
        json={"role": "professor"},
    )
    assert changed.status_code == 200


@pytest.mark.parametrize("remove", [False, True])
def test_bootstrap_respects_admin_handover(migrated_db, monkeypatch, remove):
    monkeypatch.setattr(get_settings(), "dev_bootstrap_admin", True)
    with TestClient(app) as client:
        second = test_api.create_user(
            client, "admin", "New Admin", "second@example.com"
        )
        auth = test_api.headers(second["id"], "admin")
        if remove:
            assert client.delete("/api/v1/users/1", headers=auth).status_code == 204
        else:
            changed = client.patch(
                "/api/v1/users/1", headers=auth, json={"role": "student"}
            )
            assert changed.status_code == 200

    with TestClient(app) as restarted:
        assert restarted.get("/api/v1/users", headers=auth).status_code == 200
        assert (
            restarted.get("/api/v1/users", headers=test_api.headers()).status_code
            == 401
        )


def test_old_outbox_schema_fails_at_startup(migrated_db):
    command.downgrade(Config("alembic.ini"), "0002")
    with pytest.raises(RuntimeError, match="outbox.*alembic upgrade head"):
        with TestClient(app):
            pytest.fail("The API started with an outdated outbox schema")
