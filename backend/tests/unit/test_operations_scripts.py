"""Backup retention and integrity checks, and the log summary. No database needed."""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


db_backup, log_report, init_secrets = load("db_backup"), load("log_report"), load("init_secrets")
NOW = datetime(2026, 6, 30, tzinfo=UTC)


def touch(directory: Path, database: str, days_old: int, suffix: str = "dump") -> Path:
    path = directory / f"{database}-{(NOW - timedelta(days=days_old)).strftime(db_backup.STAMP)}.{suffix}"
    path.write_bytes(b"data")
    return path


def test_retention_removes_only_old_files_of_this_database(tmp_path):
    old, old_manifest = touch(tmp_path, "support", 30), touch(tmp_path, "support", 30, "json")
    recent = touch(tmp_path, "support", 2)
    other, notes = touch(tmp_path, "support_other", 30), tmp_path / "notes.txt"
    notes.write_text("keep", encoding="utf-8")
    removed = db_backup.prune(tmp_path, "support", 14, now=NOW)
    assert removed == sorted([old.name, old_manifest.name])
    assert recent.exists() and other.exists() and notes.exists()


def test_retention_never_removes_the_newest_backup(tmp_path):
    only = touch(tmp_path, "support", 400)
    assert db_backup.prune(tmp_path, "support", 14, now=NOW) == [] and only.exists()


def test_a_changed_backup_file_is_refused(tmp_path):
    dump = touch(tmp_path, "support", 0)
    db_backup.manifest_path(dump).write_text(json.dumps({"sha256": db_backup.digest(dump)}), encoding="utf-8")
    assert db_backup.read_manifest(dump)
    dump.write_bytes(b"changed")
    with pytest.raises(db_backup.BackupError, match="checksum"):
        db_backup.read_manifest(dump)


@pytest.mark.parametrize("name", ['x"; DROP DATABASE support; --', "a b", "", "1abc"])
def test_restore_refuses_unsafe_names_before_connecting(tmp_path, name):
    with pytest.raises(db_backup.BackupError, match="names"):
        db_backup.restore_into(None, tmp_path / "x.dump", name, None)


def test_log_summary_counts_routes_and_problems():
    lines = [
        json.dumps({"level": "INFO", "method": "GET", "route": "/a", "status": 200, "duration_ms": 10}),
        json.dumps({"level": "INFO", "method": "GET", "route": "/a", "status": 500, "duration_ms": 90}),
        json.dumps({"level": "ERROR", "logger": "app.x", "error_type": "ValueError", "message": "boom"}),
        "not json",
    ]
    report = log_report.summarise(lines)
    assert report["routes"]["GET /a"] == {"requests": 2, "p50_ms": 90, "p95_ms": 90,
                                          "errors_4xx": 0, "errors_5xx": 1}
    assert report["problems"] == {"ERROR app.x ValueError": 1}


def test_secret_files_are_random_and_never_overwritten(tmp_path):
    assert set(init_secrets.create(tmp_path)) == set(init_secrets.FILES)
    values = {name: (tmp_path / name).read_text(encoding="utf-8") for name in init_secrets.FILES}
    assert values["gemini_api_key"] == "" and len(values["secret_key"]) >= 32
    assert len(values["app_db_password"]) >= 16 and values["app_db_password"] != values["postgres_password"]
    (tmp_path / "gemini_api_key").write_text("pasted-by-hand", encoding="utf-8")
    assert init_secrets.create(tmp_path) == []
    assert (tmp_path / "gemini_api_key").read_text(encoding="utf-8") == "pasted-by-hand"
