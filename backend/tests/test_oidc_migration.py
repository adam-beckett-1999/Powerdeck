from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text


def test_upgrade_preserves_local_accounts_and_sessions(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config("alembic.ini")
    command.upgrade(config, "0002")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO users (id, username, password_hash, role, is_active) "
            "VALUES (1, 'existing', 'existing-hash', 'admin', 1)"
        ))
        connection.execute(text(
            "INSERT INTO auth_sessions (token_hash, user_id, created_at, expires_at) "
            "VALUES ('existing-session', 1, '2026-01-01', '2030-01-01')"
        ))
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT username, password_hash FROM users")).one() == (
            "existing", "existing-hash"
        )
        assert connection.execute(text("SELECT user_id FROM auth_sessions")).scalar_one() == 1
    engine.dispose()
