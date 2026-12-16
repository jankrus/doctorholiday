"""Register, accept an invitation, login, logout, the current session, password change, reset with
a code and deletion of the own patient account (A01, A02, A03, A06, A22, A23, A24, A35).

The first successful login while no admin exists becomes ADMIN (#15). Login starts the session in
the state BR-05 demands (MFA_PENDING, MFA_ENROLLMENT_REQUIRED or ACTIVE); the MFA endpoints are in
api/mfa.py (#21). Invited practice members accept their invitation here (A02, BR-14, #55); the
admin creates it in api/users.py (A16).
"""

import logging
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from doctorholiday.api.common import NO_STORE, CamelRequest, UtcDatetime, client_ip
from doctorholiday.auth import reset_codes
from doctorholiday.auth.dependencies import (
    ActiveUser,
    CurrentSession,
    reject_session,
    require_roles,
)
from doctorholiday.auth.mfa import login_state, offer_pending
from doctorholiday.auth.passwords import (
    hash_password,
    is_common_password,
    verify_dummy,
    verify_password,
)
from doctorholiday.auth.rate_limiting import (
    RateLimiter,
    account_key,
    invitation_acceptance_limit,
    ip_key,
    login_limits,
    password_reset_limit,
    reauthentication_limit,
    registration_limit,
    user_key,
)
from doctorholiday.auth.sessions import (
    clear_session_cookie,
    hash_token,
    new_token,
    set_session_cookie,
    token_from_cookie,
)
from doctorholiday.config import Settings
from doctorholiday.db import DbSession
from doctorholiday.errors import ErrorCode, error_response, not_found
from doctorholiday.models import (
    AuditAction,
    AuditOutcome,
    RateLimitScope,
    Role,
    SessionState,
    User,
)
from doctorholiday.repositories import (
    access_grants,
    admin_bootstrap,
    appointments,
    clock,
    invitations,
    practice_settings,
    sessions,
    users,
)
from doctorholiday.repositories import reset_codes as reset_code_rows
from doctorholiday.repositories.audit import audit_target, record_event
from doctorholiday.repositories.errors import EmailAlreadyRegisteredError
from doctorholiday.validation import (
    DisplayName,
    Email,
    InvitationToken,
    NewPassword,
    Password,
    RequestModel,
    ResetCode,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterRequest(RequestModel):
    email: Email
    password: NewPassword
    display_name: DisplayName | None = Field(default=None, alias="displayName")


class InvitationAcceptRequest(RequestModel):
    # No `role` and no `email`: both come from the invitation; extra="forbid" rejects them (BR-14).
    token: InvitationToken = Field(repr=False)
    password: NewPassword


class LoginRequest(RequestModel):
    email: Email
    password: Password


class PasswordChangeRequest(RequestModel):
    current_password: Password = Field(alias="currentPassword")
    new_password: NewPassword = Field(alias="newPassword")


class PasswordResetRequest(CamelRequest):
    email: Email
    # A code in another form (upper case, with a space) is a `422` before anything is looked up,
    # so it counts as no attempt.
    code: ResetCode
    new_password: NewPassword


class AccountDeleteRequest(RequestModel):
    password: Password


PatientUser = Annotated[User, Depends(require_roles(Role.PATIENT))]


class CurrentUser(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None = Field(default=None, serialization_alias="displayName")
    role: Role
    mfa_enabled: bool = Field(serialization_alias="mfaEnabled")
    # `PATIENT` only, and only `True`: the client offers the optional enrolment (BR-26).
    mfa_offer_pending: bool | None = Field(default=None, serialization_alias="mfaOfferPending")


class SessionInfo(BaseModel):
    state: SessionState
    # Only in ACTIVE (BR-05).
    user: CurrentUser | None = None
    # `ADMIN` in ACTIVE only, and only while a TBAC grant is active: its expiry (BR-17).
    appointment_access_until: UtcDatetime | None = Field(
        default=None, serialization_alias="appointmentAccessUntil"
    )
    # `ADMIN` in ACTIVE only, and only while the practice settings were never saved (BR-18): the
    # frontend then shows the setup page.
    setup_required: bool | None = Field(default=None, serialization_alias="setupRequired")


def rate_limited_response(request: Request, retry_after: int) -> Response:
    # Returned, not raised, like a failed login: raising would roll back the audit event.
    return error_response(
        request,
        status.HTTP_429_TOO_MANY_REQUESTS,
        ErrorCode.RATE_LIMITED,
        "Too many attempts. Please try again later.",
        headers={"Retry-After": str(retry_after)},
    )


def session_info(db: Session, state: SessionState, user: User) -> SessionInfo:
    if state is not SessionState.ACTIVE:
        return SessionInfo(state=state)
    credential = users.get_credential(db, user.id)
    mfa_enabled = credential is not None and credential.mfa_enabled
    grant = access_grants.active_grant(db, user.id) if user.role is Role.ADMIN else None
    return SessionInfo(
        state=state,
        appointment_access_until=grant.expires_at if grant else None,
        setup_required=(
            True if user.role is Role.ADMIN and practice_settings.setup_pending(db) else None
        ),
        user=CurrentUser(
            id=user.id,
            email=user.email or "",
            display_name=user.display_name,
            role=user.role,
            mfa_enabled=mfa_enabled,
            mfa_offer_pending=True if offer_pending(user, mfa_enabled=mfa_enabled) else None,
        ),
    )


@router.post(
    "/register",
    operation_id="register",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(reject_session)],
)
def register(body: RegisterRequest, request: Request, db: DbSession) -> Response:
    settings: Settings = request.app.state.settings
    ip = client_ip(request)
    # Every request counts, whatever the e-mail, so the limit reveals no accounts either.
    limiter = RateLimiter(db, (registration_limit(settings), ip_key(ip)))
    if (retry_after := limiter.retry_after()) is not None:
        record_event(
            db,
            action=AuditAction.USER_REGISTERED,
            outcome=AuditOutcome.FAILURE,
            ip=ip,
            details={"reason": "RATE_LIMITED"},
        )
        logger.info("registration rate limited")
        return rate_limited_response(request, retry_after)
    if limiter.count():
        logger.warning("registration lockout started")

    password = body.password.get_secret_value()
    # Returned, not raised, so the attempt still counts against the limit. Independent of whether
    # the e-mail is taken, so it reveals no accounts.
    if is_common_password(password, email=body.email):
        logger.info("registration with a common password rejected")
        return error_response(
            request,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            ErrorCode.PASSWORD_TOO_COMMON,
            "This password is too common. Please choose another one.",
        )

    # Hashed before the insert, so a taken e-mail costs the same time as a new account (BR-02).
    password_hash = hash_password(password)
    try:
        user = users.create_user(
            db,
            email=body.email,
            display_name=body.display_name,
            # Always a patient (BR-02); a `role` in the request is rejected by extra="forbid".
            role=Role.PATIENT,
            password_hash=password_hash,
        )
    except EmailAlreadyRegisteredError:
        existing = users.get_user_by_email(db, body.email)
        record_event(
            db,
            action=AuditAction.USER_REGISTERED,
            outcome=AuditOutcome.FAILURE,
            target=audit_target("user", existing.id) if existing else None,
            ip=ip,
            details={"reason": "EMAIL_TAKEN"},
        )
        logger.info("registration with a taken e-mail ignored")
    else:
        record_event(
            db,
            action=AuditAction.USER_REGISTERED,
            outcome=AuditOutcome.SUCCESS,
            actor_id=user.id,
            target=audit_target("user", user.id),
            ip=ip,
        )
        logger.info("user registered", extra={"userId": str(user.id), "role": user.role})
    # The same answer in both cases, so the endpoint cannot be used to find accounts.
    return Response(status_code=status.HTTP_202_ACCEPTED)


INVALID_INVITATION_MESSAGE = "This invitation is invalid or has expired."


@router.post(
    "/invitations/accept",
    operation_id="acceptInvitation",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(reject_session)],
)
def accept_invitation(body: InvitationAcceptRequest, request: Request, db: DbSession) -> Response:
    """Create the invited account with e-mail, role and display name from the invitation (BR-14).

    Every invalid token (unknown, used, replaced, expired, or its admin no longer an active admin)
    gets the same `400`, counted per client IP (#77); the audit event keeps the reason. `409` (the
    e-mail got an account meanwhile) and `422` need a valid token and are not counted, so neither
    hashes the password. Refusals are returned, not raised, so their audit event and the counter
    are kept. Does not log in.
    """
    settings: Settings = request.app.state.settings
    ip = client_ip(request)
    limiter = RateLimiter(db, (invitation_acceptance_limit(settings), ip_key(ip)))
    # Before the token is looked up or a password hashed.
    if (retry_after := limiter.retry_after()) is not None:
        record_event(
            db,
            action=AuditAction.INVITATION_ACCEPTED,
            outcome=AuditOutcome.FAILURE,
            ip=ip,
            details={"reason": "RATE_LIMITED"},
        )
        logger.info("invitation acceptance rate limited")
        return rate_limited_response(request, retry_after)

    invitation, inviter_active = invitations.lock_for_acceptance(db, hash_token(body.token))
    refusal = invitations.refusal(db, invitation, inviter_active=inviter_active)
    if refusal is not None or invitation is None:
        if limiter.count():
            logger.warning("invitation acceptance lockout started")
        record_event(
            db,
            action=AuditAction.INVITATION_ACCEPTED,
            outcome=AuditOutcome.FAILURE,
            target=audit_target("invitation", invitation.id) if invitation else None,
            ip=ip,
            details={"reason": refusal},
        )
        logger.info("invalid invitation token", extra={"reason": refusal})
        return error_response(
            request,
            status.HTTP_400_BAD_REQUEST,
            ErrorCode.INVALID_INVITATION,
            INVALID_INVITATION_MESSAGE,
        )

    def refuse(code: ErrorCode, status_code: int, message: str, reason: str) -> Response:
        record_event(
            db,
            action=AuditAction.INVITATION_ACCEPTED,
            outcome=AuditOutcome.FAILURE,
            target=audit_target("invitation", invitation.id),
            ip=ip,
            details={"reason": reason},
        )
        logger.info("invitation acceptance refused", extra={"reason": reason})
        return error_response(request, status_code, code, message)

    def email_taken() -> Response:
        # Patient and staff identities stay separate: the invitation stays unused (BR-14).
        return refuse(
            ErrorCode.CONFLICT,
            status.HTTP_409_CONFLICT,
            "An account with this e-mail address exists. Please ask the practice for a new "
            "invitation to another address.",
            "EMAIL_TAKEN",
        )

    # Before the hash: a 409 is not counted, so it must cost no Argon2id hash, or one valid token
    # for a taken e-mail would buy unlimited hashes. The insert still catches a concurrent account.
    if users.get_user_by_email(db, invitation.email) is not None:
        return email_taken()
    password = body.password.get_secret_value()
    if is_common_password(password, email=invitation.email):
        return refuse(
            ErrorCode.PASSWORD_TOO_COMMON,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This password is too common. Please choose another one.",
            "PASSWORD_TOO_COMMON",
        )
    try:
        user = users.create_user(
            db,
            email=invitation.email,
            display_name=invitation.display_name,
            role=invitation.role,
            password_hash=hash_password(password),
        )
    except EmailAlreadyRegisteredError:
        return email_taken()
    invitations.mark_accepted(db, invitation, user.id)
    record_event(
        db,
        action=AuditAction.INVITATION_ACCEPTED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=user.id,
        target=audit_target("user", user.id),
        ip=ip,
        details={"invitationId": str(invitation.id), "role": user.role.value},
    )
    logger.info(
        "invitation accepted",
        extra={"userId": str(user.id), "invitationId": str(invitation.id), "role": user.role},
    )
    return Response(status_code=status.HTTP_201_CREATED)


@router.post(
    "/login",
    operation_id="login",
    response_model=SessionInfo,
    response_model_exclude_none=True,
    dependencies=[Depends(reject_session)],
)
def login(body: LoginRequest, request: Request, response: Response, db: DbSession) -> object:
    settings: Settings = request.app.state.settings
    ip = client_ip(request)
    ip_limit, account_limit = login_limits(settings)
    limiter = RateLimiter(db, (ip_limit, ip_key(ip)), (account_limit, account_key(body.email)))
    user = users.get_user_by_email(db, body.email)
    # Before the password check: a locked key gets no further guesses, not even a correct one.
    if (retry_after := limiter.retry_after()) is not None:
        record_event(
            db,
            action=AuditAction.LOGIN,
            outcome=AuditOutcome.FAILURE,
            target=audit_target("user", user.id) if user else None,
            ip=ip,
            details={"reason": "RATE_LIMITED"},
        )
        logger.info("login rate limited")
        return rate_limited_response(request, retry_after)

    password = body.password.get_secret_value()
    if user is None:
        verify_dummy(password)
        failure = "UNKNOWN_ACCOUNT"
    else:
        credential = users.get_credential(db, user.id)
        if credential is None:
            verify_dummy(password)
            failure = "UNKNOWN_ACCOUNT"
        # The password is checked first, so an inactive account takes as long as an active one.
        elif not verify_password(credential.password_hash, password):
            failure = "WRONG_PASSWORD"
        elif not user.is_active or user.deleted_at is not None:
            failure = "INACTIVE"
        else:
            failure = None

    if failure is not None:
        # Every cause counts, so the counters cannot tell an inactive account from a wrong
        # password either.
        if locked := limiter.count():
            logger.warning("login lockout started", extra={"scopes": locked})
        record_event(
            db,
            action=AuditAction.LOGIN,
            outcome=AuditOutcome.FAILURE,
            target=audit_target("user", user.id) if user else None,
            ip=ip,
            details={"reason": failure},
        )
        logger.info("login failed", extra={"reason": failure})
        # Returned, not raised: raising would roll back the audit event. Identical for every
        # cause (BR-03).
        return error_response(
            request,
            status.HTTP_401_UNAUTHORIZED,
            ErrorCode.INVALID_CREDENTIALS,
            "E-mail or password is incorrect.",
        )

    # Only the e-mail counter: resetting the IP counter would let one known account reset it.
    limiter.reset(RateLimitScope.LOGIN_ACCOUNT)
    # A cookie sent along here is no valid session (reject_session), but may name an expired one.
    # It is deleted and never reused: the new session always gets a fresh token (session fixation).
    if (old_token := token_from_cookie(request)) is not None:
        sessions.delete_session(db, token_hash=hash_token(old_token))

    # Only here, after every check passed: a failed, inactive or rate-limited login never
    # bootstraps. Before the session is created, so it already carries the new role.
    if admin_bootstrap.promote_if_first_admin(db, user):
        record_event(
            db,
            action=AuditAction.ADMIN_BOOTSTRAPPED,
            outcome=AuditOutcome.SUCCESS,
            actor_id=user.id,
            target=audit_target("user", user.id),
            ip=ip,
        )
        logger.warning("first admin bootstrapped", extra={"userId": str(user.id)})

    token = new_token()
    # After the bootstrap, so a new admin must enrol MFA before anything else (BR-05). The
    # password alone only reaches MFA_PENDING once MFA is enabled, and that session is short.
    state = login_state(user.role, mfa_enabled=credential.mfa_enabled)
    timeout = (
        settings.session_mfa_pending_timeout_minutes
        if state is SessionState.MFA_PENDING
        else settings.session_absolute_timeout_minutes
    )
    sessions.create_session(
        db,
        token_hash=hash_token(token),
        user_id=user.id,
        state=state,
        absolute_timeout=timedelta(minutes=timeout),
    )
    record_event(
        db,
        action=AuditAction.LOGIN,
        outcome=AuditOutcome.SUCCESS,
        actor_id=user.id,
        target=audit_target("user", user.id),
        ip=ip,
    )
    logger.info("login succeeded", extra={"userId": str(user.id)})
    set_session_cookie(response, token)
    response.headers.update(NO_STORE)
    return session_info(db, state, user)


@router.post("/logout", operation_id="logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(authenticated: CurrentSession, request: Request, db: DbSession) -> Response:
    sessions.delete_session(db, token_hash=authenticated.session.token_hash)
    record_event(
        db,
        action=AuditAction.LOGOUT,
        outcome=AuditOutcome.SUCCESS,
        actor_id=authenticated.user.id,
        target=audit_target("user", authenticated.user.id),
        ip=client_ip(request),
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)
    clear_session_cookie(response)
    return response


@router.get(
    "/me",
    operation_id="getCurrentSession",
    response_model=SessionInfo,
    response_model_exclude_none=True,
)
def me(authenticated: CurrentSession, response: Response, db: DbSession) -> SessionInfo:
    # The frontend calls /me on every page load, so expired TBAC grants get their audit event
    # soon even without a job (BR-17).
    access_grants.log_expired(db)
    response.headers.update(NO_STORE)
    return session_info(db, authenticated.session.state, authenticated.user)


@router.post("/password", operation_id="changePassword", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: PasswordChangeRequest,
    user: ActiveUser,
    authenticated: CurrentSession,
    request: Request,
    db: DbSession,
) -> Response:
    settings: Settings = request.app.state.settings
    ip = client_ip(request)
    target = audit_target("user", user.id)
    limiter = RateLimiter(db, (reauthentication_limit(settings), user_key(user.id)))
    # Before the password check: a locked user gets no further guesses, not even a correct one.
    if (retry_after := limiter.retry_after()) is not None:
        record_event(
            db,
            action=AuditAction.PASSWORD_CHANGED,
            outcome=AuditOutcome.FAILURE,
            actor_id=user.id,
            target=target,
            ip=ip,
            details={"reason": "RATE_LIMITED"},
        )
        logger.info("password change rate limited", extra={"userId": str(user.id)})
        return rate_limited_response(request, retry_after)

    credential = users.get_credential(db, user.id)
    if credential is None or not verify_password(
        credential.password_hash, body.current_password.get_secret_value()
    ):
        if locked := limiter.count():
            logger.warning("re-authentication lockout started", extra={"scopes": locked})
        record_event(
            db,
            action=AuditAction.PASSWORD_CHANGED,
            outcome=AuditOutcome.FAILURE,
            actor_id=user.id,
            target=target,
            ip=ip,
            details={"reason": "WRONG_PASSWORD"},
        )
        logger.info("password change failed: re-authentication", extra={"userId": str(user.id)})
        # Returned, not raised: raising would roll back the audit event and the counter.
        return error_response(
            request,
            status.HTTP_403_FORBIDDEN,
            ErrorCode.REAUTHENTICATION_FAILED,
            "The current password is incorrect.",
        )
    limiter.reset(RateLimitScope.REAUTHENTICATION_USER)

    # After the re-authentication, so only the account's owner learns that a password is rejected.
    new_password = body.new_password.get_secret_value()
    if is_common_password(new_password, email=user.email or ""):
        logger.info("password change with a common password rejected")
        return error_response(
            request,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            ErrorCode.PASSWORD_TOO_COMMON,
            "This password is too common. Please choose another one.",
        )

    # One transaction: open reset code revoked, new hash, all other sessions gone, current session
    # under a new token, so a session fixed or stolen before the change, or a code obtained by
    # fraud (TH-89), is useless (BR-05, BR-15). The code goes first, for the lock order of
    # `reset_code_rows.delete_open_code`.
    reset_code_rows.delete_open_code(db, user.id)
    users.set_password_hash(db, user.id, hash_password(new_password))
    old_token_hash = authenticated.session.token_hash
    sessions.delete_other_sessions(db, user_id=user.id, keep_token_hash=old_token_hash)
    token = new_token()
    sessions.rotate_token(db, old_token_hash=old_token_hash, new_token_hash=hash_token(token))
    record_event(
        db,
        action=AuditAction.PASSWORD_CHANGED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=user.id,
        target=target,
        ip=ip,
    )
    logger.info("password changed", extra={"userId": str(user.id)})
    response = Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)
    set_session_cookie(response, token)
    return response


@router.post(
    "/password-reset",
    operation_id="resetPassword",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(reject_session)],
)
def reset_password(body: PasswordResetRequest, request: Request, db: DbSession) -> Response:
    """Set a new password with a code the practice issued (A35, BR-25).

    Anonymous, so the threats are account enumeration and guessing the code. Every failure is the
    same `400` after the same expensive work: one Argon2id verify, against the stored code hash if
    a usable code exists and against a dummy hash otherwise. The database work still differs a
    little (no code lookup for an unknown e-mail, a counter update for a wrong code); next to the
    verify that is too small to measure with the few samples the IP limit allows. Failures count
    against the IP limit (#78) and are returned, not raised, so the audit event and the counters
    are kept.
    """
    settings: Settings = request.app.state.settings
    ip = client_ip(request)
    limiter = RateLimiter(db, (password_reset_limit(settings), ip_key(ip)))
    # Before any lookup: a locked IP learns nothing, not even whether the code was right.
    if (retry_after := limiter.retry_after()) is not None:
        record_event(
            db,
            action=AuditAction.PASSWORD_RESET,
            outcome=AuditOutcome.FAILURE,
            ip=ip,
            details={"reason": "RATE_LIMITED"},
        )
        logger.info("password reset rate limited")
        return rate_limited_response(request, retry_after)

    user = users.get_user_by_email(db, body.email)
    # The row lock makes two redemptions of one code run one after the other: the second one
    # finds the code used and fails.
    code = reset_code_rows.lock_open_code(db, user.id) if user else None
    now = clock.database_now(db)
    usable = code is not None and reset_code_rows.is_usable(code, now)

    matches = False
    if code is not None and usable:
        matches = reset_codes.verify_code(code.code_hash, body.code)
    else:
        verify_dummy(body.code)

    failure: str | None
    if user is None:
        failure = "UNKNOWN_ACCOUNT"
    elif code is None:
        failure = "NO_CODE"
    elif not usable:
        failure = "EXPIRED" if code.expires_at <= now else "ATTEMPTS_EXCEEDED"
    elif not matches:
        failure = "WRONG_CODE"
    # After the code, like the password at login, so an inactive account costs the same work.
    elif not user.is_active or user.deleted_at is not None:
        failure = "INACTIVE"
    else:
        failure = None

    if failure is not None or user is None or code is None:  # the last two only narrow types
        if code is not None and usable:
            reset_code_rows.count_failure(db, code)
        if locked := limiter.count():
            logger.warning("password reset lockout started", extra={"scopes": locked})
        record_event(
            db,
            action=AuditAction.PASSWORD_RESET,
            outcome=AuditOutcome.FAILURE,
            target=audit_target("user", user.id) if user else None,
            ip=ip,
            details={"reason": failure},
        )
        logger.info("password reset failed", extra={"reason": failure})
        return error_response(
            request,
            status.HTTP_400_BAD_REQUEST,
            ErrorCode.INVALID_RESET_CODE,
            "The reset code is invalid or has expired.",
        )

    # Only after a valid code, so only its holder learns that a password is rejected, and the code
    # stays usable. Not counted: the holder has the code.
    new_password = body.new_password.get_secret_value()
    if is_common_password(new_password, email=user.email or ""):
        logger.info("password reset with a common password rejected")
        return error_response(
            request,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            ErrorCode.PASSWORD_TOO_COMMON,
            "This password is too common. Please choose another one.",
        )

    # One transaction: new hash, code spent, every session gone (BR-15). MFA stays as it is, and
    # nobody is logged in: a reset code alone never gets past MFA. The IP counter is not reset,
    # like at login.
    users.set_password_hash(db, user.id, hash_password(new_password))
    reset_code_rows.mark_used(db, code)
    sessions.delete_all_sessions(db, user_id=user.id)
    record_event(
        db,
        action=AuditAction.PASSWORD_RESET,
        outcome=AuditOutcome.SUCCESS,
        actor_id=user.id,
        target=audit_target("user", user.id),
        ip=ip,
    )
    logger.info("password reset", extra={"userId": str(user.id)})
    response = Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)
    # An expired cookie may still be in the browser; it is no session (reject_session).
    clear_session_cookie(response)
    return response


@router.post(
    "/account/delete", operation_id="deleteOwnAccount", status_code=status.HTTP_204_NO_CONTENT
)
def delete_own_account(
    body: AccountDeleteRequest, user: PatientUser, request: Request, db: DbSession
) -> Response:
    """Erase the patient's own account (BR-13, GDPR Art. 17). Staff accounts are deactivated by an
    admin instead (A18), so only `PATIENT` may call this."""
    settings: Settings = request.app.state.settings
    ip = client_ip(request)
    target = audit_target("user", user.id)
    # The same per-user limit as the password change: both re-authenticate with the password.
    limiter = RateLimiter(db, (reauthentication_limit(settings), user_key(user.id)))
    if (retry_after := limiter.retry_after()) is not None:
        record_event(
            db,
            action=AuditAction.ACCOUNT_DELETED,
            outcome=AuditOutcome.FAILURE,
            actor_id=user.id,
            target=target,
            ip=ip,
            details={"reason": "RATE_LIMITED"},
        )
        logger.info("account deletion rate limited", extra={"userId": str(user.id)})
        return rate_limited_response(request, retry_after)

    credential = users.get_credential(db, user.id)
    if credential is None or not verify_password(
        credential.password_hash, body.password.get_secret_value()
    ):
        if locked := limiter.count():
            logger.warning("re-authentication lockout started", extra={"scopes": locked})
        record_event(
            db,
            action=AuditAction.ACCOUNT_DELETED,
            outcome=AuditOutcome.FAILURE,
            actor_id=user.id,
            target=target,
            ip=ip,
            details={"reason": "WRONG_PASSWORD"},
        )
        logger.info("account deletion failed: re-authentication", extra={"userId": str(user.id)})
        # Returned, not raised: raising would roll back the audit event and the counter.
        return error_response(
            request,
            status.HTTP_403_FORBIDDEN,
            ErrorCode.REAUTHENTICATION_FAILED,
            "The password is incorrect.",
        )
    limiter.reset(RateLimitScope.REAUTHENTICATION_USER)

    # One transaction. The row lock makes a concurrent booking for this patient wait and then see
    # the deleted account (users.lock_user), so no new appointment escapes the cancellation.
    row = users.lock_existing_user(db, user.id)
    if row is None:  # pragma: no cover - the session check above saw the account a moment ago
        raise not_found()
    # An open reset code is a credential too; first, for the lock order of `delete_open_code`.
    reset_code_rows.delete_open_code(db, user.id)
    for appointment_id in appointments.cancel_future_for_patient(db, user.id):
        record_event(
            db,
            action=AuditAction.APPOINTMENT_CANCELLED,
            outcome=AuditOutcome.SUCCESS,
            actor_id=user.id,
            target=audit_target("appointment", appointment_id),
            ip=ip,
            details={"reason": "ACCOUNT_DELETED"},
        )
    users.erase_user(db, row)
    sessions.delete_all_sessions(db, user_id=user.id)
    record_event(
        db,
        action=AuditAction.ACCOUNT_DELETED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=user.id,
        target=target,
        ip=ip,
    )
    logger.info("account deleted", extra={"userId": str(user.id)})
    response = Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)
    clear_session_cookie(response)
    return response
