from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import (
    JWT_TTL,
    Principal,
    SignedIn,
    dummy_password_hash,
    issue_token,
    password_hasher,
    password_matches,
    require_role,
)
from .database import Database, Limit, Offset, paginate
from .errors import ApiError
from .models import User
from .schemas import LoginBody, LoginView, MemberPatch, Page, ProfilePatch, RegisterBody, UserView


router = APIRouter()


def account_by_id(database: Session, user_id: UUID) -> User:
    user = database.get(User, user_id)
    if user is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy tài khoản.")
    return user


def member_by_id(database: Session, member_id: UUID) -> User:
    member = account_by_id(database, member_id)
    if member.role != "MEMBER":
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy hội viên.")
    return member


@router.post("/api/auth/register", status_code=201)
def register(body: RegisterBody, database: Database) -> UserView:
    email = body.email.lower()
    user = User(email=email, password_hash=password_hasher.hash(body.password), display_name=body.display_name)
    database.add(user)
    try:
        database.commit()
    except IntegrityError as error:
        database.rollback()
        if database.scalar(select(User.id).where(User.email == email)) is not None:
            raise ApiError(409, "EMAIL_TAKEN", "Email đã được đăng ký.") from error
        raise
    return UserView.from_user(user)


@router.post("/api/auth/login")
def login(body: LoginBody, request: Request, database: Database) -> LoginView:
    user = database.scalar(select(User).where(User.email == body.email.lower()))
    stored_hash = user.password_hash if user is not None else dummy_password_hash
    if not password_matches(body.password, stored_hash) or user is None or not user.is_active:
        raise ApiError(401, "INVALID_CREDENTIALS", "Email hoặc mật khẩu không hợp lệ.")
    principal = Principal(user.id, user.role)
    return LoginView(
        access_token=issue_token(request.app.state.keys, principal),
        expires_in=int(JWT_TTL.total_seconds()),
        user=UserView.from_user(user),
    )


@router.get("/api/profile/me")
def get_profile(principal: SignedIn, database: Database) -> UserView:
    return UserView.from_user(account_by_id(database, principal.user_id))


@router.patch("/api/profile/me")
def patch_profile(body: ProfilePatch, principal: SignedIn, database: Database) -> UserView:
    user = account_by_id(database, principal.user_id)
    user.display_name = body.display_name
    database.commit()
    return UserView.from_user(user)


@router.get("/api/members")
def list_members(
    principal: SignedIn,
    database: Database,
    q: Annotated[str | None, Query(max_length=254)] = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[UserView]:
    require_role(principal, "ADMIN", "STAFF")
    statement = select(User).where(User.role == "MEMBER").order_by(User.created_at.desc(), User.id)
    if q and (term := q.strip()):
        statement = statement.where(
            or_(User.display_name.icontains(term, autoescape=True), User.email.icontains(term, autoescape=True))
        )
    users, total = paginate(database, statement, limit, offset)
    return Page(items=[UserView.from_user(user, own_profile=False) for user in users], limit=limit, offset=offset, total=total)


@router.get("/api/members/{member_id}")
def get_member(member_id: UUID, principal: SignedIn, database: Database) -> UserView:
    require_role(principal, "ADMIN", "STAFF")
    return UserView.from_user(member_by_id(database, member_id), own_profile=False)


@router.patch("/api/members/{member_id}")
def patch_member(
    member_id: UUID,
    body: MemberPatch,
    principal: SignedIn,
    database: Database,
) -> UserView:
    require_role(principal, "ADMIN")
    member = member_by_id(database, member_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(member, field, value)
    database.commit()
    return UserView.from_user(member, own_profile=False)
