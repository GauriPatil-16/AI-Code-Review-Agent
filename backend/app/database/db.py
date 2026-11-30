from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import BACKEND_ROOT, get_settings


class Base(DeclarativeBase):
    pass


def database_url() -> str:
    url = get_settings().database_url
    if url.startswith("sqlite:///") and ":memory:" not in url:
        path = Path(url.removeprefix("sqlite:///"))
        if not path.is_absolute():
            path = BACKEND_ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return "sqlite:///" + path.as_posix()
    return url


engine = create_engine(
    database_url(), connect_args={"check_same_thread": False, "timeout": 30}
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db():
    from app.database import models  # noqa: F401

    Base.metadata.create_all(engine)
    # Additive migration preserves existing proposals and their original PR mode.
    columns = {c["name"] for c in inspect(engine).get_columns("fix_workflows")}
    with engine.begin() as connection:
        for name, declaration in {
            "publish_mode": "VARCHAR NOT NULL DEFAULT 'fix_pr'",
            "merge_target": "JSON",
            "merge_commit_sha": "VARCHAR",
            "merge_requested": "BOOLEAN NOT NULL DEFAULT 0",
        }.items():
            if name not in columns:
                connection.execute(
                    text(f"ALTER TABLE fix_workflows ADD COLUMN {name} {declaration}")
                )


def get_db():
    with SessionLocal() as session:
        yield session
