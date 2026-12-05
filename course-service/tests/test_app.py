"""Tests for application endpoints."""

from uuid import UUID

import pytest


@pytest.mark.parametrize(
    "url_path,status_code,response_json",
    (
        ("/service", 200, {"healthy": True}),
    ),
)
def test_get(app_client, url_path, status_code, response_json):
    response = app_client.get(url_path)
    assert response.status_code == status_code
    assert response.json() == response_json


def test_not_found(app_client):
    response = app_client.get("/")

    assert response.status_code == 404

    error = response.json()["error"]

    assert error["code"] == "NOT_FOUND"
    assert error["message"] == "Not Found"
    assert error["status"] == 404
    assert error["path"] == "/"

    UUID(error["request_id"])

    assert response.headers["X-Request-ID"] == error["request_id"]


def test_get_openapi(app_client):
    response = app_client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json().get("openapi") == "3.1.0"


def test_get_swagger(app_client):
    response = app_client.get("/docs")
    assert response.status_code == 200
    assert "<!DOCTYPE html>" in response.text
