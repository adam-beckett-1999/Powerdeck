import os
from collections.abc import Generator

from sqlalchemy import URL, create_engine, event, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def get_database_url() -> URL:
    postgres_keys = (
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    )
    if any(os.environ.get(key) for key in postgres_keys):
        raise RuntimeError("PostgreSQL configuration is no longer supported; migrate to SQLite first")
    url = make_url(os.environ.get("DATABASE_URL") or "sqlite:///./rackfuse.db")
    if url.drivername != "sqlite":
        raise RuntimeError("DATABASE_URL must use SQLite")
    return url


def _create_engine():
    url = get_database_url()
    engine = create_engine(url, pool_pre_ping=True, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


engine = _create_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session
