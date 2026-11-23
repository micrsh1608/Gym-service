from collections.abc import Iterator
from typing import Annotated, TypeVar

from fastapi import Depends, Query, Request
from sqlalchemy import Select, create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session


Model = TypeVar("Model")
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


def make_engine(database_url: str) -> Engine:
    connect_args = {"connect_timeout": 3} if database_url.startswith("postgresql") else {}
    return create_engine(
        database_url,
        connect_args=connect_args,
        pool_pre_ping=True,
        hide_parameters=True,
    )


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.sessions() as session:
        yield session


Database = Annotated[Session, Depends(get_session)]


def paginate(
    session: Session,
    statement: Select[tuple[Model]],
    limit: int,
    offset: int,
) -> tuple[list[Model], int]:
    total = session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    rows = session.scalars(statement.limit(limit).offset(offset)).all()
    return list(rows), total
