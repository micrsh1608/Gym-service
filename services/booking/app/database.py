import os
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session


class Base(DeclarativeBase):
    pass


def database_url() -> str:
    return os.environ["DATABASE_URL"]


@lru_cache
def engine() -> Engine:
    return create_engine(database_url(), pool_pre_ping=True, connect_args={"connect_timeout": 3})


def session() -> Iterator[Session]:
    with Session(engine(), expire_on_commit=False) as db:
        yield db
