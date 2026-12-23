"""One-time, read-only copy of an up-to-date PostgreSQL database to SQLite."""

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, URL, create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError


def sqlite_row(row):
    return {
        key: value.astimezone(timezone.utc).replace(tzinfo=None)
        if isinstance(value, datetime) and value.tzinfo is not None
        else value
        for key, value in row.items()
    }


def migrate(source_engine: Engine, destination: Path) -> None:
    if destination.exists():
        raise RuntimeError("SQLite destination already exists; refusing to overwrite it")

    backend_dir = Path(__file__).resolve().parents[1]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "migrations"))
    head = ScriptDirectory.from_config(config).get_current_head()

    fd, temporary_name = tempfile.mkstemp(prefix=".rackfuse-migration-", dir=destination.parent)
    os.close(fd)
    temporary = Path(temporary_name)
    destination_engine = None
    try:
        old_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = str(URL.create("sqlite", database=str(temporary)))
        try:
            command.upgrade(config, "head")
        finally:
            if old_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = old_url

        destination_engine = create_engine(URL.create("sqlite", database=str(temporary)))
        with source_engine.connect() as source, destination_engine.connect() as target:
            if source.dialect.name == "postgresql":
                source.execute(text("SET TRANSACTION READ ONLY"))
            source_metadata = MetaData()
            source_metadata.reflect(bind=source)
            target_metadata = MetaData()
            target_metadata.reflect(bind=target)
            if set(source_metadata.tables) != set(target_metadata.tables):
                raise RuntimeError("Source tables do not match the current schema")
            for name in target_metadata.tables:
                if set(source_metadata.tables[name].columns.keys()) != set(
                    target_metadata.tables[name].columns.keys()
                ):
                    raise RuntimeError(f"Source columns do not match the current schema: {name}")
            versions = source.execute(select(source_metadata.tables["alembic_version"])).scalars().all()
            if versions != [head]:
                raise RuntimeError("Source database must be upgraded to the current Alembic revision")

            target.execute(text("PRAGMA foreign_keys=ON"))
            for target_table in target_metadata.sorted_tables:
                if target_table.name == "alembic_version":
                    continue
                source_table = source_metadata.tables[target_table.name]
                result = source.execute(select(source_table))
                copied = 0
                while batch := result.mappings().fetchmany(500):
                    target.execute(target_table.insert(), [sqlite_row(row) for row in batch])
                    copied += len(batch)
                count = target.execute(select(func.count()).select_from(target_table)).scalar_one()
                source_count = source.execute(select(func.count()).select_from(source_table)).scalar_one()
                if count != copied or count != source_count:
                    raise RuntimeError(f"Row count verification failed: {target_table.name}")
            if target.execute(text("PRAGMA foreign_key_check")).first() is not None:
                raise RuntimeError("SQLite foreign key verification failed")
            target.commit()

        destination_engine.dispose()
        destination_engine = None
        # A hard link publishes the completed file atomically without replacing an existing database.
        os.link(temporary, destination)
    finally:
        if destination_engine is not None:
            destination_engine.dispose()
        temporary.unlink(missing_ok=True)


def main() -> None:
    url = URL.create(
        "postgresql+psycopg",
        username=os.environ["MIGRATION_POSTGRES_USER"],
        password=os.environ["MIGRATION_POSTGRES_PASSWORD"],
        host=os.environ.get("MIGRATION_POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("MIGRATION_POSTGRES_PORT", "5432")),
        database=os.environ["MIGRATION_POSTGRES_DB"],
    )
    engine = create_engine(url, isolation_level="REPEATABLE READ")
    try:
        migrate(engine, Path("/data/rackfuse.db"))
    except SQLAlchemyError:
        raise SystemExit("Database migration failed; check connectivity and database schema.") from None
    finally:
        engine.dispose()
    print("Migration complete. PostgreSQL was not modified.")


if __name__ == "__main__":
    main()
