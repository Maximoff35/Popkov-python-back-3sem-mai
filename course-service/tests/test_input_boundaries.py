"""Check numeric and datetime limits at the API boundary."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.schemas.models import (
    AssignmentCreate,
    AssignmentPatch,
    CourseCreate,
    ReviewCreate,
    ReviewPatch,
)
from tests import test_api

api_client = test_api.api_client


@pytest.mark.parametrize("invalid", [0, 2**63])
def test_invalid_user_ids_are_rejected_before_lookup(api_client, invalid):
    auth = test_api.headers()
    users = "/api/v1/users"
    courses = "/api/v1/courses"
    student = f"{courses}/{uuid4()}/students/{invalid}"
    assert api_client.get(f"{users}/{invalid}", headers=auth).status_code == 422
    assert api_client.delete(student, headers=auth).status_code == 422
    query = api_client.get(courses, params={"professor_id": invalid}, headers=auth)
    assert query.status_code == 422
    token = test_api.headers(user_id=invalid)
    assert api_client.get(users, headers=token).status_code == 401
    with pytest.raises(ValidationError, match="professor_id"):
        CourseCreate(title="a" * 16, description="b" * 64, professor_id=invalid)


def test_largest_sqlite_id_is_valid_but_missing(api_client):
    response = api_client.get(f"/api/v1/users/{2**63 - 1}", headers=test_api.headers())
    assert response.status_code == 404


@pytest.mark.parametrize("model", [ReviewCreate, ReviewPatch])
def test_boolean_is_not_a_score(model):
    for value in (True, False):
        with pytest.raises(ValidationError, match="final_score"):
            model(final_score=value)
    for score in (0, 100):
        assert model(final_score=score).final_score == score


@pytest.mark.parametrize(
    "deadline", ["9999-12-31T23:59:59-03:00", "0001-01-01T00:00:00+03:00"]
)
def test_deadline_must_fit_in_utc(deadline):
    with pytest.raises(ValidationError, match="UTC"):
        AssignmentCreate(title="A", description="B", deadline=deadline)
    with pytest.raises(ValidationError, match="UTC"):
        AssignmentPatch(deadline=deadline)
