from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from .accounts import account_by_role, account_page, create_account, patch_account, reset_account_password
from .auth import SignedIn, require_role
from .database import Database, Limit, Offset
from .schemas import AdminResetPasswordBody, CounterAccountBody, MemberPatch, Page, UserView


router = APIRouter(prefix="/api/staff")


@router.get("")
def list_staff(
    principal: SignedIn,
    database: Database,
    q: Annotated[str | None, Query(max_length=254)] = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[UserView]:
    require_role(principal, "ADMIN")
    return account_page(database, "STAFF", q, limit, offset)


@router.post("", status_code=201)
def create_staff(body: CounterAccountBody, principal: SignedIn, database: Database) -> UserView:
    require_role(principal, "ADMIN")
    return UserView.from_user(create_account(database, body, "STAFF", temporary_password=True), own_profile=False)


@router.patch("/{staff_id}")
def patch_staff(
    staff_id: UUID,
    body: MemberPatch,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> UserView:
    require_role(principal, "ADMIN")
    user = account_by_role(database, staff_id, "STAFF", lock=True)
    patch_account(database, user, body, audit_actor=principal, correlation_id=request.state.correlation_id)
    return UserView.from_user(user, own_profile=False)


@router.post("/{staff_id}/reset-password")
def reset_staff_password(
    staff_id: UUID,
    body: AdminResetPasswordBody,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> UserView:
    require_role(principal, "ADMIN")
    user = account_by_role(database, staff_id, "STAFF", lock=True)
    reset_account_password(database, user, body, principal, request.state.correlation_id)
    return UserView.from_user(user, own_profile=False)
