from fastapi.testclient import TestClient

from app.core.config import Settings

DASHBOARD = "http://localhost:5173"


def preflight(client: TestClient, origin: str, path: str = "/api/hooks") -> object:
    return client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )


def test_preflight_from_the_dashboard_origin_is_allowed(client: TestClient) -> None:
    response = preflight(client, DASHBOARD)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == DASHBOARD
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "PATCH" in response.headers["access-control-allow-methods"]
    assert "DELETE" in response.headers["access-control-allow-methods"]


def test_127_0_0_1_dashboard_origin_is_also_allowed(client: TestClient) -> None:
    origin = "http://127.0.0.1:5173"

    assert preflight(client, origin).headers["access-control-allow-origin"] == origin


def test_other_origins_are_not_allowed(client: TestClient) -> None:
    response = preflight(client, "https://evil.example")

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_simple_request_from_the_dashboard_exposes_the_total_count_header(
    client: TestClient,
) -> None:
    response = client.get("/health", headers={"Origin": DASHBOARD})

    assert response.headers["access-control-allow-origin"] == DASHBOARD


def test_total_count_header_is_readable_by_the_browser(api_client: TestClient) -> None:
    response = api_client.get("/api/hooks", headers={"Origin": DASHBOARD})

    assert "x-total-count" in response.headers["access-control-expose-headers"].lower()


def test_requests_from_other_origins_get_no_cors_headers(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": "https://evil.example"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_plain_options_webhook_requests_are_still_captured(api_client: TestClient) -> None:
    hook = api_client.post("/api/hooks", json={}).json()

    # No Origin / Access-Control-Request-Method headers: not a CORS preflight.
    response = api_client.options(f"/hook/{hook['token']}")

    assert response.status_code == 200
    assert response.json()["message"] == "Webhook captured successfully"


def test_cors_origin_list_parsing() -> None:
    settings = Settings(
        postgres_user="u",
        postgres_password="p",
        postgres_db="d",
        cors_origins=" http://a.example:3000/ ,http://b.example,, ",
        _env_file=None,
    )

    assert settings.cors_origin_list == ["http://a.example:3000", "http://b.example"]


def test_default_cors_origins_are_the_vite_dev_server() -> None:
    settings = Settings(postgres_user="u", postgres_password="p", postgres_db="d", _env_file=None)

    assert settings.cors_origin_list == ["http://localhost:5173", "http://127.0.0.1:5173"]
