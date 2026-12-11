"""Settings used by the container deployment. No database or network."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app import load_secret_files
from app.api.dependencies import Container
from app.core.exceptions import ConfigurationError
from app.core.gemini_config import GeminiSettings
from app.core.production import check_production_settings, production_problems
from app.database.config import DatabaseSettings
from app.main import create_app
from tests.fixtures.api_fakes import api_settings

STRONG_KEY = "Qb7c2Vn9xKp4Lm1Zr8Tw3Hy6Df0Gs5Ja-uEo"
STRONG_PASSWORD = "pV4n8Xq2Rk7Lm3Wz9Tb6Hc1y"


@pytest.fixture(autouse=True)
def _no_database_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_ECHO"):
        monkeypatch.delenv(name, raising=False)


def database(**kwargs: object) -> DatabaseSettings:
    values = {"db_host": "db", "db_name": "support", "db_user": "support_app", "db_password": STRONG_PASSWORD}
    return DatabaseSettings(_env_file=None, **(values | kwargs))


def api(**kwargs: object):
    return api_settings(**({"app_env": "production", "secret_key": STRONG_KEY, "rate_limit_enabled": True} | kwargs))


# ---------------------------------------------------------------- secret files
def test_secret_files_fill_unset_settings_only(tmp_path):
    key, empty = tmp_path / "key", tmp_path / "empty"
    key.write_text("from-file\n", encoding="utf-8")
    empty.write_text("", encoding="utf-8")
    environ = {"SECRET_KEY_FILE": str(key), "GEMINI_API_KEY_FILE": str(empty),
               "DB_PASSWORD_FILE": str(key), "DB_PASSWORD": "explicit"}
    load_secret_files(environ)
    assert environ["SECRET_KEY"] == "from-file"
    assert "GEMINI_API_KEY" not in environ
    assert environ["DB_PASSWORD"] == "explicit"


def test_a_named_secret_file_that_is_missing_stops_the_start(tmp_path):
    with pytest.raises(RuntimeError, match="SECRET_KEY_FILE") as info:
        load_secret_files({"SECRET_KEY_FILE": str(tmp_path / "nowhere")})
    assert "nowhere" not in str(info.value)


# ---------------------------------------------------------------- database URL
def test_database_url_is_built_from_parts_and_keeps_any_password():
    password = "p@ss:w/rd?#%& with space"
    url = make_url(database(db_password=password, db_port=6000).database_url.get_secret_value())
    assert (url.drivername, url.host, url.port, url.database) == ("postgresql+psycopg", "db", 6000, "support")
    assert (url.username, url.password) == ("support_app", password)


def test_an_explicit_url_wins_and_missing_parts_build_nothing():
    explicit = "postgresql+psycopg://other:pw@host:5432/elsewhere"
    assert database(database_url=explicit).database_url.get_secret_value() == explicit
    assert database(db_password=None).database_url is None
    assert database(db_host=None).database_url is None


# ----------------------------------------------------------- production checks
def test_a_complete_production_configuration_passes():
    assert production_problems(api(), database()) == []


@pytest.mark.parametrize(("api_values", "db_values", "expected"), [
    ({"secret_key": "change-me-change-me-change-me-change-me"}, {}, "SECRET_KEY"),
    ({"secret_key": "a" * 40}, {}, "SECRET_KEY"),
    ({"debug": True}, {}, "DEBUG"),
    ({}, {"db_echo": True}, "DB_ECHO"),
    ({"log_level": "DEBUG"}, {}, "LOG_LEVEL"),
    ({"rate_limit_enabled": False}, {}, "RATE_LIMIT_ENABLED"),
    ({}, {"db_password": None}, "not configured"),
    ({}, {"db_user": "postgres"}, "superuser"),
    ({}, {"db_password": "short"}, "password"),
    ({}, {"db_password": "change-me-please-now-123"}, "password"),
    ({}, {"db_name": "support_test"}, "testing"),
])
def test_unsafe_production_settings_are_refused(api_values, db_values, expected):
    with pytest.raises(ConfigurationError, match=expected) as info:
        check_production_settings(api(**api_values), database(**db_values), GeminiSettings(_env_file=None))
    assert STRONG_PASSWORD not in str(info.value) and STRONG_KEY not in str(info.value)


def test_missing_gemini_configuration_only_warns(monkeypatch, caplog):
    for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_EMBEDDING_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with caplog.at_level(logging.WARNING):
        check_production_settings(api(), database(), GeminiSettings(_env_file=None))
    assert "Gemini is not configured" in caplog.text


# --------------------------------------------------------------- HTTP settings
def build(**settings) -> TestClient:
    container = Container(api_settings(**settings), readiness=lambda: (True, {"database": "ok"}))
    return TestClient(create_app(container=container))


def test_only_trusted_hosts_and_local_health_checks_are_answered():
    client = build(trusted_hosts="api.internal, support.test")
    assert client.get("/health/live", headers={"Host": "support.test"}).status_code == 200
    assert client.get("/health/live", headers={"Host": "localhost:8000"}).status_code == 200
    refused = client.get("/health/live", headers={"Host": "attacker.test"})
    assert refused.status_code == 400 and refused.headers["X-Content-Type-Options"] == "nosniff"
    assert build().get("/health/live", headers={"Host": "anything.test"}).status_code == 200


def test_server_log_messages_use_the_application_handler():
    server = logging.getLogger("uvicorn.error")
    server.addHandler(logging.NullHandler())
    server.propagate = False
    build()
    assert server.handlers == [] and server.propagate
