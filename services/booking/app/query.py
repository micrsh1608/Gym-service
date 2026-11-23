from typing import Annotated

from fastapi import Depends, Query
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from .database import session
from .errors import invalid_input
from .schemas import UTCDateTime

Database = Annotated[Session, Depends(session)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=9_223_372_036_854_775_807)]


def class_range(
    starts_from: Annotated[UTCDateTime | None, Query(alias="from")] = None,
    starts_to: Annotated[UTCDateTime | None, Query(alias="to")] = None,
) -> tuple[UTCDateTime | None, UTCDateTime | None]:
    if starts_from is not None and starts_to is not None and starts_to < starts_from:
        raise invalid_input("Giá trị to không được trước from.")
    return starts_from, starts_to


ClassRange = Annotated[tuple[UTCDateTime | None, UTCDateTime | None], Depends(class_range)]


def total_rows(db: Session, statement: Select) -> int:
    return db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
