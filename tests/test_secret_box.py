import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.config import Settings
from app.core.secret_box import SecretBox, SecretBoxError


def test_round_trip_and_ciphertext_hides_the_values() -> None:
    box = SecretBox(Fernet.generate_key().decode())
    token = box.encrypt({"authorization": "Bearer super-secret"})

    assert "super-secret" not in token
    assert "authorization" not in token
    assert box.decrypt(token) == {"authorization": "Bearer super-secret"}


def test_a_different_key_cannot_decrypt() -> None:
    token = SecretBox(Fernet.generate_key().decode()).encrypt({"a": "b"})
    with pytest.raises(SecretBoxError):
        SecretBox(Fernet.generate_key().decode()).decrypt(token)


def test_garbage_cannot_be_decrypted() -> None:
    with pytest.raises(SecretBoxError):
        SecretBox(Fernet.generate_key().decode()).decrypt("not-a-token")


def test_no_key_means_no_box() -> None:
    assert SecretBox.from_key(None) is None
    assert SecretBox.from_key("") is None


def _settings(**values: str) -> Settings:
    return Settings(_env_file=None, postgres_user="u", postgres_password="p", postgres_db="d", **values)


def test_settings_reject_a_malformed_key_at_startup() -> None:
    with pytest.raises(ValidationError, match="RELAY_SECRET_KEY"):
        _settings(relay_secret_key="not-a-fernet-key")


def test_settings_accept_a_valid_key_and_treat_blank_as_unset() -> None:
    key = Fernet.generate_key().decode()
    assert _settings(relay_secret_key=f" {key} ").relay_secret_key == key
    assert _settings(relay_secret_key="  ").relay_secret_key is None
    assert _settings().relay_secret_key is None


def test_relay_defaults_are_the_safe_ones() -> None:
    settings = _settings()
    assert settings.relay_allow_private_destinations is False
    assert settings.relay_timeout_seconds == 10
