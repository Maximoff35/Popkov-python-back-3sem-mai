"""Replays require current access and canonical resource identifiers."""

from uuid import UUID

from tests import test_api

api_client = test_api.api_client


def test_assignment_replay_after_reassignment(api_client):
    professor, _, course, _ = test_api.setup_scenario(api_client)
    auth = test_api.headers(professor["id"], "professor", post=True)
    course_path = f"/api/v1/courses/{course['id']}"
    path = f"{course_path}/assignments"
    body = {"title": "New assignment", "description": "Write tests"}
    assert api_client.post(path, headers=auth, json=body).status_code == 201

    replacement = test_api.create_user(
        api_client, "professor", "New Professor", "new@example.com"
    )
    update = {field: course[field] for field in ("title", "description", "status")}
    update["professor_id"] = replacement["id"]
    response = api_client.put(course_path, headers=test_api.headers(), json=update)
    assert response.status_code == 200
    assert api_client.post(path, headers=auth, json=body).status_code == 403


def test_submission_replay_after_withdrawal(api_client):
    _, student, course, assignment = test_api.setup_scenario(api_client)
    auth = test_api.headers(student["id"], "student", post=True)
    path = f"/api/v1/assignments/{assignment['id']}/submissions"
    body = {"content": "My solution"}
    assert api_client.post(path, headers=auth, json=body).status_code == 201

    enrollment = f"/api/v1/courses/{course['id']}/students/{student['id']}"
    assert api_client.delete(enrollment, headers=test_api.headers()).status_code == 204
    assert api_client.post(path, headers=auth, json=body).status_code == 403


def test_submission_replay_normalizes_uuid(api_client):
    _, student, _, assignment = test_api.setup_scenario(api_client)
    auth = test_api.headers(student["id"], "student", post=True)
    path = f"/api/v1/assignments/{assignment['id']}/submissions"
    alternate = path.replace(assignment["id"], UUID(assignment["id"]).hex.upper())
    body = {"content": "My solution"}
    first = api_client.post(path, headers=auth, json=body)
    replay = api_client.post(alternate, headers=auth, json=body)
    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json()
    assert api_client.get(path, headers=auth).json()["pagination"]["total"] == 1


def test_enrollment_replay_normalizes_student_id(api_client):
    _, _, course, _ = test_api.setup_scenario(api_client)
    student = test_api.create_user(api_client, "student", "Jane", "jane@example.com")
    auth = test_api.headers(post=True)
    path = f"/api/v1/courses/{course['id']}/students"
    first = api_client.post(f"{path}/{student['id']}", headers=auth)
    replay = api_client.post(f"{path}/00{student['id']}", headers=auth)
    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json()
    assert api_client.post(f"{path}/invalid", headers=auth).status_code == 422
