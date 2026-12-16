"""User management for the admin (#18): list users (A15), change the role (A17), deactivate (A18),
reactivate (A33) and reset another user's MFA (A25); and issuing password reset codes (A34, #61)
for staff and admins.

Rules: BR-13 (deleted accounts count as nonexistent: `404`), BR-15 and the role assignment rules
in roles-and-permissions.md (last-admin protection, no promotion of `PATIENT` accounts), BR-16
(MFA reset). Role change, deactivation and MFA reset delete all sessions of the target at once;
if admins act on their own account, they are logged out too.

`require_roles` checks the caller's role when the request starts, without a lock. Every change
here therefore starts with `_lock_admins`, which locks the active admins and re-checks the caller
under that lock, so an admin demoted or deactivated meanwhile cannot finish a pending action.

Refusals by a business rule (`409`) are returned, not raised, so their audit event is kept.
Invitations (A16, BR-14, #55) are created here and accepted in `api/auth.py` (A02).

A password reset code (A34, BR-25) is issued by `STAFF` for active patients and by `ADMIN` for any
other active account; for everything else the answer is `404`, so staff cannot probe the staff
accounts. It is the one operation here that staff may call: admins take `_lock_admins`, staff
take `_lock_staff`, so both are re-checked under a lock. Deactivation revokes an open code.
"""

import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse

from doctorholiday.api.common import (
    DEFAULT_LIMIT,
    NO_STORE,
    CamelRequest,
    Limit,
    Offset,
    Page,
    ResponseModel,
    UtcDatetime,
    client_ip,
)
from doctorholiday.auth import reset_codes
from doctorholiday.auth.dependencies import AccessDeniedError, DenialReason, require_roles
from doctorholiday.auth.sessions import clear_session_cookie, hash_token, new_token
from doctorholiday.db import DbSession
from doctorholiday.errors import ErrorCode, error_response, not_found
from doctorholiday.models import AuditAction, AuditOutcome, Role
from doctorholiday.models import User as UserRow
from doctorholiday.repositories import invitations, sessions, users
from doctorholiday.repositories import reset_codes as reset_code_rows
from doctorholiday.repositories.audit import audit_target, record_event
from doctorholiday.repositories.errors import OpenInvitationExistsError
from doctorholiday.validation import DisplayName, Email, ResetCode

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/users", tags=["users"])

AdminUser = Annotated[UserRow, Depends(require_roles(Role.ADMIN))]
IssuerUser = Annotated[UserRow, Depends(require_roles(Role.STAFF, Role.ADMIN))]

# Filters of the list (`role`, `isActive` in openapi.yaml).
RoleFilter = Annotated[Role | None, Query(alias="role")]
ActiveFilter = Annotated[bool | None, Query(alias="isActive")]

# `PracticeRole` in openapi.yaml: `PATIENT` is never assigned (role assignment rule 2), so it fails
# validation with `422` like any other value outside the enum.
PracticeRole = Literal["STAFF", "DOCTOR", "ADMIN"]


class User(ResponseModel):
    """`User` in openapi.yaml. Never carries password hash, MFA secret or recovery codes."""

    id: uuid.UUID
    email: str
    display_name: str | None = None
    role: Role
    is_active: bool
    mfa_enabled: bool
    created_at: UtcDatetime

    @classmethod
    def of(cls, row: UserRow, *, mfa_enabled: bool) -> "User":
        return cls(
            id=row.id,
            # Deleted accounts, the only ones without an e-mail, are never returned.
            email=row.email or "",
            display_name=row.display_name,
            role=row.role,
            is_active=row.is_active,
            mfa_enabled=mfa_enabled,
            created_at=row.created_at,
        )


class RoleChangeRequest(CamelRequest):
    role: PracticeRole


class InvitationCreateRequest(CamelRequest):
    email: Email
    role: PracticeRole
    display_name: DisplayName


class InvitationCreated(ResponseModel):
    """`InvitationCreated` in openapi.yaml: the only place the token is ever shown."""

    id: uuid.UUID
    email: str
    role: Role
    token: str
    expires_at: UtcDatetime


class PasswordResetCodeRequest(CamelRequest):
    email: Email


class PasswordResetCodeIssued(ResponseModel):
    """`PasswordResetCodeIssued` in openapi.yaml: the only time the code is ever shown."""

    code: ResetCode
    expires_at: UtcDatetime


_MESSAGES = {
    ErrorCode.LAST_ADMIN: "The last active admin can be neither demoted nor deactivated.",
    ErrorCode.ROLE_CHANGE_NOT_ALLOWED: "The role of a patient account cannot be changed.",
    ErrorCode.CONFLICT: "The account is already in this state.",
    ErrorCode.MFA_NOT_ENABLED: "This account has no two-factor authentication to reset.",
}


def _lock_admins(db: DbSession, admin: UserRow) -> set[uuid.UUID]:
    """Lock the rows of all active admins (`users.lock_active_admins`) and return their IDs, or
    `403` if the caller is no longer one of them.

    Another admin may have demoted or deactivated the caller while this request waited for the
    locks; that change has also deleted the caller's sessions. Audited as `ACCESS_DENIED` with
    `reason: NOT_ADMIN`. Called first by every change, so all of them take their locks in the
    same order (the admins by ID, then the target) and two of them cannot deadlock.
    """
    admins = users.lock_active_admins(db)
    if admin.id not in admins:
        logger.info("caller is no longer an active admin", extra={"userId": str(admin.id)})
        raise AccessDeniedError(admin.id, reason=DenialReason.NOT_ADMIN)
    return admins


def _lock_staff(db: DbSession, staff: UserRow) -> None:
    """Lock the caller's own row and re-check it, or `403` if they are no longer active `STAFF`.

    The counterpart of `_lock_admins` for the staff side of A34: an admin who deactivates or
    demotes the caller locks the same row, so a request that already passed `require_roles` either
    finishes before that change or sees it here. Audited as `ACCESS_DENIED` with
    `reason: NOT_STAFF`. Taken before the target's lock; no operation locks a patient and then a
    staff row, so this order cannot deadlock.
    """
    row = users.lock_existing_user(db, staff.id)
    if row is None or not row.is_active or row.role is not Role.STAFF:
        logger.info("caller is no longer active staff", extra={"userId": str(staff.id)})
        raise AccessDeniedError(staff.id, reason=DenialReason.NOT_STAFF)


def _refuse(
    db: DbSession,
    request: Request,
    *,
    admin: UserRow,
    action: AuditAction,
    target_id: uuid.UUID,
    code: ErrorCode,
) -> JSONResponse:
    """`409` for a business rule, audited as a failure of `action` with the code as reason."""
    record_event(
        db,
        action=action,
        outcome=AuditOutcome.FAILURE,
        actor_id=admin.id,
        target=audit_target("user", target_id),
        ip=client_ip(request),
        details={"reason": code.value},
    )
    logger.info("user management refused", extra={"action": action, "reason": code})
    return error_response(request, status.HTTP_409_CONFLICT, code, _MESSAGES[code])


def _done(
    db: DbSession,
    request: Request,
    response: Response,
    *,
    admin: UserRow,
    action: AuditAction,
    target: UserRow,
    details: dict[str, str] | None = None,
) -> User:
    record_event(
        db,
        action=action,
        outcome=AuditOutcome.SUCCESS,
        actor_id=admin.id,
        target=audit_target("user", target.id),
        ip=client_ip(request),
        details=details,
    )
    logger.info("user management action", extra={"action": action, "userId": str(target.id)})
    response.headers.update(NO_STORE)
    return User.of(target, mfa_enabled=users.is_mfa_enabled(db, target.id))


def _revoke_invitations_of(db: DbSession, target: UserRow) -> None:
    """An admin who is demoted or deactivated loses their open invitations for good (BR-14), so
    an invitation made while the account was compromised does not come back with the account."""
    revoked = invitations.revoke_by_inviter(db, target.id)
    if revoked:
        logger.info("invitations revoked", extra={"userId": str(target.id), "count": revoked})


def _end_sessions(db: DbSession, response: Response, *, admin: UserRow, target: UserRow) -> None:
    """Delete every session of the target (role assignment rule 5). If that includes the caller's
    own, the response clears the cookie as well."""
    sessions.delete_all_sessions(db, user_id=target.id)
    if target.id == admin.id:
        clear_session_cookie(response)


@router.get(
    "",
    operation_id="listUsers",
    response_model=Page[User],
    response_model_exclude_none=True,
)
def list_users(
    _admin: AdminUser,
    response: Response,
    db: DbSession,
    role: RoleFilter = None,
    is_active: ActiveFilter = None,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> Page[User]:
    rows, total = users.page_users(db, limit=limit, offset=offset, role=role, is_active=is_active)
    response.headers.update(NO_STORE)
    return Page(
        limit=limit,
        offset=offset,
        total=total,
        items=[User.of(row, mfa_enabled=mfa_enabled) for row, mfa_enabled in rows],
    )


@router.patch(
    "/{id}/role",
    operation_id="changeUserRole",
    response_model=User,
    response_model_exclude_none=True,
)
def change_role(
    id: uuid.UUID,  # path parameter name of the contract
    body: RoleChangeRequest,
    admin: AdminUser,
    request: Request,
    response: Response,
    db: DbSession,
) -> object:
    admins = _lock_admins(db, admin)
    target = users.lock_existing_user(db, id)
    if target is None:
        raise not_found()
    new_role = Role(body.role)
    refusal = None
    if target.role is Role.PATIENT:
        # Patient and staff identities stay separate (role assignment rule 2).
        refusal = ErrorCode.ROLE_CHANGE_NOT_ALLOWED
    elif target.role is new_role:
        refusal = ErrorCode.CONFLICT
    elif admins == {target.id}:
        # The only active admin, and the new role is not ADMIN (it differs from the current one).
        refusal = ErrorCode.LAST_ADMIN
    if refusal is not None:
        return _refuse(
            db,
            request,
            admin=admin,
            action=AuditAction.ROLE_CHANGED,
            target_id=target.id,
            code=refusal,
        )

    old_role = target.role
    target.role = new_role
    db.flush()
    if old_role is Role.ADMIN:
        _revoke_invitations_of(db, target)
    _end_sessions(db, response, admin=admin, target=target)
    return _done(
        db,
        request,
        response,
        admin=admin,
        action=AuditAction.ROLE_CHANGED,
        target=target,
        details={"oldRole": old_role.value, "newRole": new_role.value},
    )


@router.post(
    "/{id}/deactivate",
    operation_id="deactivateUser",
    response_model=User,
    response_model_exclude_none=True,
)
def deactivate_user(
    id: uuid.UUID,  # path parameter name of the contract
    admin: AdminUser,
    request: Request,
    response: Response,
    db: DbSession,
) -> object:
    admins = _lock_admins(db, admin)
    target = users.lock_existing_user(db, id)
    if target is None:
        raise not_found()
    refusal = None
    if not target.is_active:
        refusal = ErrorCode.CONFLICT
    elif admins == {target.id}:
        refusal = ErrorCode.LAST_ADMIN
    if refusal is not None:
        return _refuse(
            db,
            request,
            admin=admin,
            action=AuditAction.USER_DEACTIVATED,
            target_id=target.id,
            code=refusal,
        )

    target.is_active = False
    db.flush()
    # Before the sessions, for the lock order of `reset_code_rows.delete_open_code`. Without it, a
    # reactivation within 15 minutes would make the code work again.
    reset_code_rows.delete_open_code(db, target.id)
    if target.role is Role.ADMIN:
        _revoke_invitations_of(db, target)
    _end_sessions(db, response, admin=admin, target=target)
    return _done(
        db, request, response, admin=admin, action=AuditAction.USER_DEACTIVATED, target=target
    )


@router.post(
    "/{id}/reactivate",
    operation_id="reactivateUser",
    response_model=User,
    response_model_exclude_none=True,
)
def reactivate_user(
    id: uuid.UUID,  # path parameter name of the contract
    admin: AdminUser,
    request: Request,
    response: Response,
    db: DbSession,
) -> object:
    _lock_admins(db, admin)
    target = users.lock_existing_user(db, id)
    if target is None:
        raise not_found()
    if target.is_active:
        return _refuse(
            db,
            request,
            admin=admin,
            action=AuditAction.USER_REACTIVATED,
            target_id=target.id,
            code=ErrorCode.CONFLICT,
        )
    # Role, password and MFA were never touched by the deactivation; no session is restored.
    target.is_active = True
    db.flush()
    return _done(
        db, request, response, admin=admin, action=AuditAction.USER_REACTIVATED, target=target
    )


@router.post(
    "/{id}/mfa/reset",
    operation_id="resetUserMfa",
    status_code=status.HTTP_204_NO_CONTENT,
)
def reset_mfa(id: uuid.UUID, admin: AdminUser, request: Request, db: DbSession) -> Response:
    if id == admin.id:
        # Never the own account, so a stolen admin session cannot replace the admin's second
        # factor (BR-16).
        logger.info("own MFA reset refused", extra={"userId": str(admin.id)})
        raise AccessDeniedError(
            admin.id, reason=DenialReason.OWN_ACCOUNT, target=audit_target("user", admin.id)
        )
    _lock_admins(db, admin)
    target = users.lock_existing_user(db, id)
    if target is None:
        raise not_found()
    if not users.has_mfa_data(db, target.id):
        return _refuse(
            db,
            request,
            admin=admin,
            action=AuditAction.MFA_RESET,
            target_id=target.id,
            code=ErrorCode.MFA_NOT_ENABLED,
        )

    users.reset_mfa(db, target.id)
    sessions.delete_all_sessions(db, user_id=target.id)
    record_event(
        db,
        action=AuditAction.MFA_RESET,
        outcome=AuditOutcome.SUCCESS,
        actor_id=admin.id,
        target=audit_target("user", target.id),
        ip=client_ip(request),
    )
    logger.info("MFA reset", extra={"userId": str(target.id)})
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)


# ---------- Invitations (A16, BR-14, #55) ----------


def _refuse_invitation(
    db: DbSession, request: Request, *, admin: UserRow, reason: str
) -> JSONResponse:
    """`409 CONFLICT` for an invitation, audited without the e-mail (no target exists yet)."""
    record_event(
        db,
        action=AuditAction.INVITATION_CREATED,
        outcome=AuditOutcome.FAILURE,
        actor_id=admin.id,
        ip=client_ip(request),
        details={"reason": reason},
    )
    logger.info("invitation refused", extra={"reason": reason})
    return error_response(
        request,
        status.HTTP_409_CONFLICT,
        ErrorCode.CONFLICT,
        "An account or an invitation with this e-mail address exists.",
    )


@router.post(
    "/invitations",
    operation_id="inviteUser",
    status_code=status.HTTP_201_CREATED,
    response_model=InvitationCreated,
)
def invite_user(
    body: InvitationCreateRequest,
    admin: AdminUser,
    request: Request,
    response: Response,
    db: DbSession,
) -> object:
    """Invite a practice member (BR-14). A new invitation for an e-mail replaces its open one, so
    a lost token or a wrong role is fixed by inviting again. The token is returned exactly once and
    only its SHA-256 hash is stored."""
    _lock_admins(db, admin)
    if users.get_user_by_email(db, body.email) is not None:
        # Any account, also a deactivated one: patient and staff identities stay separate.
        return _refuse_invitation(db, request, admin=admin, reason="EMAIL_TAKEN")
    replaced = invitations.revoke_open(db, body.email)
    token = new_token()
    try:
        invitation = invitations.create_invitation(
            db,
            email=body.email,
            role=Role(body.role),
            display_name=body.display_name,
            token_hash=hash_token(token),
            invited_by_id=admin.id,
        )
    except OpenInvitationExistsError:
        # A concurrent invitation for the same e-mail committed first.
        return _refuse_invitation(db, request, admin=admin, reason="OPEN_INVITATION_RACE")
    record_event(
        db,
        action=AuditAction.INVITATION_CREATED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=admin.id,
        target=audit_target("invitation", invitation.id),
        ip=client_ip(request),
        details={"role": invitation.role.value, "replaced": replaced},
    )
    logger.info(
        "invitation created",
        extra={"invitationId": str(invitation.id), "role": invitation.role, "replaced": replaced},
    )
    response.headers.update(NO_STORE)
    return InvitationCreated(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        token=token,
        expires_at=invitation.expires_at,
    )


@router.post(
    "/password-reset-codes",
    operation_id="issuePasswordResetCode",
    status_code=status.HTTP_201_CREATED,
    response_model=PasswordResetCodeIssued,
)
def issue_password_reset_code(
    body: PasswordResetCodeRequest,
    issuer: IssuerUser,
    request: Request,
    response: Response,
    db: DbSession,
) -> PasswordResetCodeIssued:
    found = users.get_user_by_email(db, body.email)
    if issuer.role is Role.ADMIN:
        if found is not None and found.id == issuer.id:
            # An admin cannot set a password for the own account with a code, so a stolen admin
            # session cannot take over the admin's own account. It can still issue codes for
            # other accounts, admins included (BR-25); that risk is part of TH-05.
            logger.info("own password reset code refused", extra={"userId": str(issuer.id)})
            raise AccessDeniedError(
                issuer.id, reason=DenialReason.OWN_ACCOUNT, target=audit_target("user", issuer.id)
            )
        _lock_admins(db, issuer)
    else:
        _lock_staff(db, issuer)
    # The row is read again under its lock: role or state may have changed while this waited.
    target = users.lock_existing_user(db, found.id) if found is not None else None
    if (
        target is None
        or not target.is_active
        or (issuer.role is Role.STAFF and target.role is not Role.PATIENT)
    ):
        raise not_found()

    code = reset_codes.generate()
    row = reset_code_rows.replace_code(
        db,
        user_id=target.id,
        issued_by_id=issuer.id,
        code_hash=reset_codes.hash_code(code),
    )
    record_event(
        db,
        action=AuditAction.PASSWORD_RESET_CODE_ISSUED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=issuer.id,
        target=audit_target("user", target.id),
        ip=client_ip(request),
    )
    logger.info("password reset code issued", extra={"userId": str(target.id)})
    response.headers.update(NO_STORE)
    return PasswordResetCodeIssued(code=code, expires_at=row.expires_at)
