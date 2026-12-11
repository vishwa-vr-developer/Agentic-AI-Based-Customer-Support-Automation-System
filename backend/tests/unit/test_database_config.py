"""Configuration tests. These need no running database."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from app.core.exceptions import ConfigurationError
from app.database.config import DatabaseSettings, resolve_database_url
from app.database.connection import mask_url, safe_error

DEV = "postgresql+psycopg://user:s3cret@localhost:5432/app_dev"
TEST = "postgresql+psycopg://user:s3cret@localhost:5432/app_test"


def make_settings(**kwargs: object) -> DatabaseSettings:
    # _env_file=None ignores the developer's real .env during these tests.
    return DatabaseSettings(_env_file=None, **kwargs)


@pytest.fixture(autouse=True)
def _no_database_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """URLs exported in the developer's or CI shell must not leak into these tests."""
    for name in ("DATABASE_URL", "TEST_DATABASE_URL", "EMBEDDING_DIMENSION"):
        monkeypatch.delenv(name, raising=False)


def test_settings_are_loaded_without_a_database_url() -> None:
    assert make_settings().database_url is None


def test_url_must_use_psycopg_driver() -> None:
    with pytest.raises(ValidationError):
        make_settings(database_url="postgresql://user:pw@localhost/db")


def test_invalid_url_error_does_not_leak_password() -> None:
    with pytest.raises(ValidationError) as info:
        make_settings(database_url="postgresql+psycopg://user:topsecret@localhost:5432")
    assert "topsecret" not in str(info.value)


def test_url_is_secret_in_repr() -> None:
    settings = make_settings(database_url=DEV)
    assert "s3cret" not in repr(settings)
    assert isinstance(settings.database_url, SecretStr)


def test_resolve_selects_dev_or_test_url() -> None:
    settings = make_settings(database_url=DEV, test_database_url=TEST)
    assert resolve_database_url(settings) == DEV
    assert resolve_database_url(settings, testing=True) == TEST


def test_resolve_refuses_test_url_equal_to_dev_url() -> None:
    settings = make_settings(database_url=DEV, test_database_url=DEV)
    with pytest.raises(ConfigurationError):
        resolve_database_url(settings, testing=True)


def test_missing_urls_raise_configuration_error() -> None:
    settings = make_settings()
    with pytest.raises(ConfigurationError):
        resolve_database_url(settings)
    with pytest.raises(ConfigurationError):
        resolve_database_url(settings, testing=True)


def test_embedding_dimension_bounds() -> None:
    assert make_settings().embedding_dimension == 768
    with pytest.raises(ValidationError):
        make_settings(embedding_dimension=3072)  # exceeds pgvector's 2000-dim index limit
    with pytest.raises(ValidationError):
        make_settings(embedding_dimension=0)


def test_mask_url_hides_password() -> None:
    masked = mask_url(DEV)
    assert "s3cret" not in masked and "***" in masked


def test_safe_error_is_short_and_single_line() -> None:
    text = safe_error(RuntimeError("line one\nline two"))
    assert text == "RuntimeError: line one"
