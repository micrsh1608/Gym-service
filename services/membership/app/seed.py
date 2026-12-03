import os
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import password_hasher
from .database import make_engine
from .models import Plan, Subscription, User, utc_now


DEMO_USERS = (
    ("admin@gymflow.test", "Quản trị GymFlow", "ADMIN"),
    ("staff@gymflow.test", "Nhân viên GymFlow", "STAFF"),
    ("member1@gymflow.test", "Hội viên 1", "MEMBER"),
    ("member2@gymflow.test", "Hội viên 2", "MEMBER"),
    ("newmember@gymflow.test", "Hội viên chưa có gói", "MEMBER"),
    ("expired@gymflow.test", "Hội viên hết hạn", "MEMBER"),
)
DEMO_PLANS = (
    (
        "plan-basic",
        "Basic",
        300_000,
        30,
        "Tập tại phòng gym trong 30 ngày (có thể thanh toán thêm 50.000 đ để mở quyền đặt lớp).",
        False,
        0,
        0,
        False,
    ),
    (
        "plan-standard",
        "Standard",
        900_000,
        90,
        "Tập gym và tham gia lớp nhóm trong 90 ngày (đặt trước 7 ngày, tối đa 3 lịch sắp tới, hỗ trợ danh sách chờ).",
        True,
        7,
        3,
        True,
    ),
    (
        "plan-premium",
        "Premium",
        1_650_000,
        180,
        "Tập gym và tham gia lớp nhóm trong 180 ngày (đặt trước 14 ngày, tối đa 5 lịch sắp tới, hỗ trợ danh sách chờ).",
        True,
        14,
        5,
        True,
    ),
)
DEMO_ENTITLEMENTS = (
    ("member1@gymflow.test", 1),
    ("member2@gymflow.test", 1),
    ("expired@gymflow.test", 120),
)


def demo_id(label: str):
    return uuid5(NAMESPACE_URL, f"https://gymflow.test/demo/{label}")


def seed_demo(database: Session, password: str) -> None:
    for email, name, role in DEMO_USERS:
        user_id = demo_id(email)
        user = database.scalar(select(User).where(User.email == email))
        if user is None:
            database.add(
                User(
                    id=user_id,
                    email=email,
                    display_name=name,
                    role=role,
                    password_hash=password_hasher.hash(password),
                )
            )
        elif user.id != user_id or user.role != role:
            raise ValueError(f"Seed account {email} is already used outside the demo fixtures")

    for key, name, amount, duration, description, allows_classes, advance_days, max_future, allows_wl in DEMO_PLANS:
        plan_id = demo_id(key)
        if database.get(Plan, plan_id) is None:
            database.add(Plan(
                id=plan_id,
                name=name,
                amount_vnd=amount,
                duration_days=duration,
                description=description,
                allows_group_classes=allows_classes,
                booking_advance_days=advance_days,
                max_future_bookings=max_future,
                allows_waitlist=allows_wl,
            ))
    database.flush()

    plan = database.get(Plan, demo_id("plan-standard"))
    now = utc_now()
    for email, days_ago in DEMO_ENTITLEMENTS:
        purchase_id = demo_id(f"subscription/{email}")
        if database.get(Subscription, purchase_id) is None:
            start = now - timedelta(days=days_ago)
            database.add(
                Subscription(
                    id=purchase_id,
                    member_id=demo_id(email),
                    plan_id=plan.id,
                    idempotency_key=purchase_id,
                    plan_name_snapshot=plan.name,
                    amount_vnd=plan.amount_vnd,
                    duration_days=plan.duration_days,
                    allows_gym_snapshot=plan.allows_gym,
                    allows_classes_snapshot=plan.allows_group_classes,
                    booking_advance_days_snapshot=plan.booking_advance_days,
                    max_future_bookings_snapshot=plan.max_future_bookings,
                    allows_waitlist_snapshot=plan.allows_waitlist,
                    payment_status="PAID",
                    fulfillment_status="FULFILLED",
                    starts_at=start,
                    ends_at=start + timedelta(days=plan.duration_days),
                )
            )


def main() -> None:
    if os.getenv("APP_ENV") not in {"development", "test"}:
        raise SystemExit("Demo seed requires APP_ENV=development or APP_ENV=test")
    password = os.getenv("DEMO_PASSWORD", "")
    if not 8 <= len(password) <= 128:
        raise SystemExit("DEMO_PASSWORD must be between 8 and 128 characters")
    engine = make_engine(os.environ["DATABASE_URL"])
    try:
        with Session(engine) as database, database.begin():
            seed_demo(database, password)
    finally:
        engine.dispose()
    print("Membership demo fixtures are ready.")


if __name__ == "__main__":
    main()
