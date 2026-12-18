from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import app, create_app


def test_application_starts() -> None:
    assert isinstance(app, FastAPI)
    assert create_app().title == "HookLens"


def test_health_endpoint_returns_ok(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
