import os

import pytest
from pydantic import ValidationError
from sqlmodel import Session

from app.core.config import Settings, get_settings
from app.database.connection import get_engine, get_session


def test_settings_are_read_from_environment() -> None:
    settings = get_settings()

    assert settings.postgres_user == os.environ["POSTGRES_USER"]
    assert settings.postgres_db == os.environ["POSTGRES_DB"]
    assert settings.postgres_port == int(os.environ["POSTGRES_PORT"])


def test_tests_always_use_a_dedicated_test_database() -> None:
    assert get_settings().postgres_db.endswith("_test")


def test_database_url_uses_postgres_driver_and_settings() -> None:
    url = get_settings().database_url

    assert url.drivername == "postgresql+psycopg"
    assert url.username == os.environ["POSTGRES_USER"]
    assert url.host == os.environ["POSTGRES_HOST"]
    assert url.database == os.environ["POSTGRES_DB"]


def test_database_url_escapes_special_characters_in_password() -> None:
    settings = Settings(
        postgres_user="user",
        postgres_password="p@ss/word:1",
        postgres_db="db",
    )

    rendered = settings.database_url.render_as_string(hide_password=False)

    assert "p%40ss%2Fword%3A1" in rendered


def test_missing_credentials_raise_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("POSTGRES_PASSWORD")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_public_base_url_can_be_configured() -> None:
    assert get_settings().public_base_url == "http://hooks.test.example"


def test_public_base_url_has_local_development_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PUBLIC_BASE_URL")

    assert Settings(_env_file=None).public_base_url == "http://localhost:8000"


def test_engine_is_created_without_connecting_and_reused() -> None:
    engine = get_engine()

    assert engine.url.database == os.environ["POSTGRES_DB"]
    assert get_engine() is engine


def test_get_session_yields_session_bound_to_engine() -> None:
    session_generator = get_session()
    session = next(session_generator)

    assert isinstance(session, Session)
    assert session.get_bind() is get_engine()

    session_generator.close()
