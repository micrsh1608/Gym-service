from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class GymClass(Base):
    __tablename__ = "gym_classes"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_classes_capacity"),
        CheckConstraint("ends_at > starts_at", name="ck_classes_time_range"),
        CheckConstraint("status IN ('SCHEDULED', 'CANCELLED')", name="ck_classes_status"),
        Index("ix_classes_status_start", "status", "starts_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    instructor: Mapped[str] = mapped_column(String(120))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    capacity: Mapped[int]
    status: Mapped[str] = mapped_column(String(9), default="SCHEDULED")


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("status IN ('BOOKED', 'CANCELLED')", name="ck_bookings_status"),
        CheckConstraint(
            "(status = 'BOOKED' AND cancelled_at IS NULL) OR "
            "(status = 'CANCELLED' AND cancelled_at IS NOT NULL)",
            name="ck_bookings_cancelled_at",
        ),
        Index(
            "uq_bookings_active",
            "class_id",
            "member_id",
            unique=True,
            postgresql_where=text("status = 'BOOKED'"),
        ),
        Index("ix_bookings_class_time", "class_id", "booked_at", "id"),
        Index("ix_bookings_member_time", "member_id", "booked_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    class_id: Mapped[UUID] = mapped_column(ForeignKey("gym_classes.id"))
    member_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(9), default="BOOKED")
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Attendance(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (
        UniqueConstraint("member_id", "local_date", name="uq_attendance_member_date"),
        Index("ix_attendance_member_time", "member_id", "checked_in_at", "id"),
        Index("ix_attendance_date", "local_date", "checked_in_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    member_id: Mapped[UUID]
    staff_id: Mapped[UUID]
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    local_date: Mapped[date] = mapped_column(Date)
