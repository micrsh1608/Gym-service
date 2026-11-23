import re
from datetime import UTC, date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

rfc3339 = re.compile(r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})")


def require_rfc3339(value: object) -> datetime | str:
    if isinstance(value, datetime) or (isinstance(value, str) and rfc3339.fullmatch(value)):
        return value
    raise ValueError("Thời gian phải theo RFC 3339 và có múi giờ.")


UTCDateTime = Annotated[
    AwareDatetime,
    BeforeValidator(require_rfc3339),
    AfterValidator(lambda value: value.astimezone(UTC)),
]
ClassText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Capacity = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]


class WriteModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClassCreate(WriteModel):
    name: ClassText
    instructor: ClassText
    starts_at: UTCDateTime
    ends_at: UTCDateTime
    capacity: Capacity


class ClassUpdate(WriteModel):
    name: ClassText | None = None
    instructor: ClassText | None = None
    starts_at: UTCDateTime | None = None
    ends_at: UTCDateTime | None = None
    capacity: Capacity | None = None

    @model_validator(mode="after")
    def fields_supplied(self) -> Self:
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Cần gửi ít nhất một trường cập nhật. Giá trị null không hợp lệ.")
        return self


class EmptyBody(WriteModel):
    pass


class CheckInRequest(WriteModel):
    member_id: UUID


class ClassView(ClassCreate):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    booked_count: int
    status: Literal["SCHEDULED", "CANCELLED"]


class ClassStats(BaseModel):
    scheduled_class_count: int
    booked_count: int


class BookingView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    class_id: UUID
    member_id: UUID
    status: Literal["BOOKED", "CANCELLED"]
    booked_at: UTCDateTime
    cancelled_at: UTCDateTime | None


class BookingClassView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    instructor: str
    starts_at: UTCDateTime
    ends_at: UTCDateTime
    status: Literal["SCHEDULED", "CANCELLED"]


class MyBookingView(BookingView):
    gym_class: BookingClassView


class AttendanceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    member_id: UUID
    staff_id: UUID
    checked_in_at: UTCDateTime
    local_date: date


class Page[T](BaseModel):
    items: list[T]
    limit: int
    offset: int
    total: int


def now_utc() -> datetime:
    return datetime.now(UTC)
