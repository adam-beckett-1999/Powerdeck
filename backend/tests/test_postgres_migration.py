import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, make_url, text

from app.migrate_postgres import migrate, sqlite_row


def create_source(path, monkeypatch, revision="head"):
    url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config("alembic.ini"), revision)
    return create_engine(url)


def test_migration_copies_all_data_and_refuses_overwrite(tmp_path, monkeypatch):
    source = create_source(tmp_path / "source.db", monkeypatch)
    with source.begin() as connection:
        connection.execute(text(
            "INSERT INTO users (id, username, password_hash, role, is_active) "
            "VALUES (7, 'existing', 'existing-hash', 'admin', 1)"
        ))
        connection.execute(text(
            "INSERT INTO oidc_identities (id, issuer, subject, user_id) "
            "VALUES (2, 'issuer', 'subject', 7)"
        ))
        connection.execute(text(
            "INSERT INTO devices (id, name, manufacturer, model) VALUES (4, 'test', 'test', 'test')"
        ))
    destination = tmp_path / "target.db"
    migrate(source, destination)
    target = create_engine(f"sqlite:///{destination}")
    with target.connect() as connection:
        assert connection.execute(text("SELECT username FROM users")).scalar_one() == "existing"
        assert connection.execute(text("SELECT user_id FROM oidc_identities")).scalar_one() == 7
        assert connection.execute(text("SELECT id FROM devices")).scalar_one() == 4
    with pytest.raises(RuntimeError, match="already exists"):
        migrate(source, destination)
    target.dispose()
    source.dispose()


def test_migration_rejects_outdated_source_without_creating_destination(tmp_path, monkeypatch):
    source = create_source(tmp_path / "source.db", monkeypatch, "0002")
    destination = tmp_path / "target.db"
    with pytest.raises(RuntimeError, match="Source tables|Alembic revision"):
        migrate(source, destination)
    assert not destination.exists()
    assert not list(Path(tmp_path).glob(".rackfuse-migration-*"))
    source.dispose()


def test_migration_converts_aware_timestamps_to_utc():
    timestamp = datetime(2026, 1, 1, 2, tzinfo=timezone(timedelta(hours=2)))
    assert sqlite_row({"time": timestamp})["time"] == datetime(2026, 1, 1)


@pytest.mark.skipif(not os.environ.get("RACKFUSE_TEST_POSTGRES_URL"), reason="PostgreSQL not configured")
def test_real_postgres_migration(tmp_path, monkeypatch):
    source_url = os.environ["RACKFUSE_TEST_POSTGRES_URL"]
    with monkeypatch.context() as patch:
        patch.setattr("app.database.get_database_url", lambda: make_url(source_url))
        command.upgrade(Config("alembic.ini"), "head")
    source = create_engine(source_url, isolation_level="REPEATABLE READ")
    with source.begin() as connection:
        connection.execute(text(
            "INSERT INTO users (id, username, password_hash, role, is_active) "
            "VALUES (7, 'existing', 'existing-hash', 'admin', true)"
        ))
        connection.execute(text(
            "INSERT INTO auth_sessions (token_hash, user_id, created_at, expires_at) "
            "VALUES ('session', 7, '2026-01-01 02:00:00+02', '2030-01-01 02:00:00+02')"
        ))
    destination = tmp_path / "target.db"
    migrate(source, destination)
    target = create_engine(f"sqlite:///{destination}")
    with target.connect() as connection:
        assert connection.execute(text("SELECT username FROM users")).scalar_one() == "existing"
        created = connection.execute(text("SELECT created_at FROM auth_sessions")).scalar_one()
        assert created.startswith("2026-01-01 00:00:00")
    with source.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
    target.dispose()
    source.dispose()
