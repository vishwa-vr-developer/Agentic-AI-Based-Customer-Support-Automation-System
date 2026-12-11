"""Every test runs against a fake backend: no network, no real data."""

from __future__ import annotations

import pytest

import config
from api import client
from fake_backend import FakeBackend


@pytest.fixture(autouse=True)
def backend(monkeypatch, tmp_path) -> FakeBackend:
    fake = FakeBackend()
    monkeypatch.setattr(client, "transport", fake.transport)
    monkeypatch.setenv("BACKEND_API_URL", "http://backend.test")
    for name in ("API_TIMEOUT_SECONDS", "UPLOAD_ALLOWED_TYPES", "RAG_MAX_FILE_MB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "missing.env")  # not the developer's .env
    return fake
