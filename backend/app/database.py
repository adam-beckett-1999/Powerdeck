import os
from collections.abc import Generator

from sqlalchemy import URL, create_engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def get_database_url() -> URL:
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        return make_url(database_url)

    postgres_keys = (
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    )
    required_keys = ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD")
    if any(os.environ.get(key) for key in postgres_keys):
        missing = [key for key in required_keys if not os.environ.get(key)]
        if missing:
            raise RuntimeError(f"Missing database configuration: {', '.join(missing)}")
        return URL.create(
            "postgresql+psycopg",
            username=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
            host=os.environ.get("POSTGRES_HOST", "localhost"),
            port=int(os.environ.get("POSTGRES_PORT", "5432")),
            database=os.environ["POSTGRES_DB"],
        )

    return make_url("sqlite:///./powerdeck.db")


def _create_engine():
    url = get_database_url()
    options = {"connect_args": {"check_same_thread": False}} if url.get_backend_name() == "sqlite" else {}
    return create_engine(url, pool_pre_ping=True, **options)


engine = _create_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session
