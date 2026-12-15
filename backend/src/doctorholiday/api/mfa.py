"""TOTP MFA: enrolment (A05), verification (A04) and declining the optional offer (A36)
(#21, BR-05, BR-06, BR-07, BR-26).

- `enroll` asks for the password again, like a password change (BR-15), so a stolen session
  cannot put the attacker's authenticator on the account. It creates a secret and returns it
  once; MFA stays disabled until the first valid code.
- `verify` has two uses, chosen by the session state, never by the request:
  `MFA_PENDING` completes a login with a TOTP code or a recovery code; `MFA_ENROLLMENT_REQUIRED`
  or `ACTIVE` with an unconfirmed secret confirms the enrolment with a TOTP code and returns ten
  recovery codes, exactly once, and ends every other session of the user. Every success moves the
  session to `ACTIVE` under a new token; only a completed login starts the absolute timeout anew.

The secret leaves the server exactly once, in the enrolment response, and is stored only
encrypted (auth/secret_box.py). Every code check works on the locked credential row, so a code is
never accepted twice, not even by two concurrent requests. Neither the secret nor any code is
ever logged or audited.
"""

import logging
from datetime import timedelta
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy.orm import Session

from doctorholiday.api.auth import SessionInfo, rate_limited_response, session_info
from doctorholiday.api.common import NO_STORE, client_ip
from doctorholiday.auth import recovery_codes, secret_box, totp
from doctorholiday.auth.dependencies import (
    Authenticated,
    CurrentSession,
    EnrollingSession,
    require_roles,
)
from doctorholiday.auth.passwords import verify_password
from doctorholiday.auth.rate_limiting import (
    RateLimiter,
    mfa_verification_limit,
    reauthentication_limit,
    user_key,
)
from doctorholiday.auth.secret_box import SecretBoxError
from doctorholiday.auth.sessions import hash_token, new_token, set_session_cookie
from doctorholiday.config import Settings
from doctorholiday.db import DbSession
from doctorholiday.errors import INTERNAL_MESSAGE, ApiError, ErrorCode, error_response
from doctorholiday.models import (
    AuditAction,
    AuditOutcome,
    Credential,
    RateLimitScope,
    Role,
    SessionState,
)
from doctorholiday.repositories import clock, mfa, sessions
from doctorholiday.repositories.audit import audit_target, record_event
from doctorholiday.validation import Password, RequestModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth/mfa", tags=["auth"])

# As `TotpCode` and `RecoveryCodeValue` in openapi.yaml.
TotpCode = Annotated[str, StringConstraints(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]
RecoveryCodeValue = Annotated[
    str, StringConstraints(min_length=11, max_length=11, pattern=r"^[a-z2-7]{5}-[a-z2-7]{5}$")
]

_INVALID_CODE_MESSAGE = "The code is invalid or has expired."


class MfaEnrollRequest(RequestModel):
    password: Password


class MfaEnrollResponse(BaseModel):
    secret: str
    otpauth_uri: str = Field(serialization_alias="otpauthUri")


class MfaVerifyRequest(RequestModel):
    code: TotpCode | None = None
    recovery_code: RecoveryCodeValue | None = Field(default=None, alias="recoveryCode")

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.code is None) == (self.recovery_code is None):
            raise ValueError("send either code or recoveryCode")
        return self


class MfaVerifyResponse(BaseModel):
    session: SessionInfo
    # Only on enrolment confirmation, exactly once (BR-07).
    recovery_codes: list[str] | None = Field(default=None, serialization_alias="recoveryCodes")


def _locked_credential(db: Session, authenticated: Authenticated) -> Credential:
    credential = mfa.lock_credential(db, authenticated.user.id)
    if credential is None:  # pragma: no cover - every account that can log in has one
        raise RuntimeError("credential missing for a logged-in user")
    return credential


@router.post("/enroll", operation_id="enrollMfa", response_model=MfaEnrollResponse)
def enroll(
    body: MfaEnrollRequest,
    authenticated: EnrollingSession,
    request: Request,
    response: Response,
    db: DbSession,
) -> object:
    settings: Settings = request.app.state.settings
    user = authenticated.user
    ip = client_ip(request)
    target = audit_target("user", user.id)

    def refuse(reason: str) -> None:
        record_event(
            db,
            action=AuditAction.MFA_ENROLLED,
            outcome=AuditOutcome.FAILURE,
            actor_id=user.id,
            target=target,
            ip=ip,
            details={"reason": reason},
        )

    # The same per-user limit as password change and account deletion: all three re-check the
    # password. Before the check: a locked user gets no further guesses, not even a correct one.
    limiter = RateLimiter(db, (reauthentication_limit(settings), user_key(user.id)))
    if (retry_after := limiter.retry_after()) is not None:
        refuse("RATE_LIMITED")
        logger.info("MFA enrolment rate limited", extra={"userId": str(user.id)})
        return rate_limited_response(request, retry_after)

    credential = _locked_credential(db, authenticated)
    if not verify_password(credential.password_hash, body.password.get_secret_value()):
        if locked := limiter.count():
            logger.warning("re-authentication lockout started", extra={"scopes": locked})
        refuse("WRONG_PASSWORD")
        logger.info("MFA enrolment failed: re-authentication", extra={"userId": str(user.id)})
        # Returned, not raised: raising would roll back the audit event and the counter.
        return error_response(
            request,
            status.HTTP_403_FORBIDDEN,
            ErrorCode.REAUTHENTICATION_FAILED,
            "The password is incorrect.",
        )
    limiter.reset(RateLimitScope.REAUTHENTICATION_USER)

    if credential.mfa_enabled:
        refuse("ALREADY_ENABLED")
        logger.info("MFA enrolment refused: already enabled", extra={"userId": str(user.id)})
        # Returned, not raised: raising would roll back the audit event.
        return error_response(
            request,
            status.HTTP_409_CONFLICT,
            ErrorCode.MFA_ALREADY_ENABLED,
            "Two-factor authentication is already enabled.",
        )

    secret = totp.new_secret()
    mfa.start_enrolment(
        db,
        credential,
        secret_enc=secret_box.encrypt_secret(settings.mfa_encryption_key, user.id, secret),
    )
    record_event(
        db,
        action=AuditAction.MFA_ENROLLED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=user.id,
        target=target,
        ip=ip,
        details={"stage": "STARTED"},
    )
    logger.info("MFA enrolment started", extra={"userId": str(user.id)})
    response.headers.update(NO_STORE)
    return MfaEnrollResponse(
        secret=secret, otpauth_uri=totp.provisioning_uri(secret, user.email or str(user.id))
    )


def _totp_step(settings: Settings, db: Session, credential: Credential, code: str) -> int | None:
    try:
        secret = secret_box.decrypt_secret(
            settings.mfa_encryption_key, credential.user_id, credential.mfa_secret_enc or b""
        )
    except SecretBoxError:
        # E.g. MFA_ENCRYPTION_KEY was replaced. Nothing is accepted and nothing changes.
        logger.exception(
            "MFA secret cannot be decrypted", extra={"userId": str(credential.user_id)}
        )
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR, ErrorCode.INTERNAL_ERROR, INTERNAL_MESSAGE
        ) from None
    return totp.matching_step(
        secret, code, at=clock.database_now(db), last_step=credential.totp_last_step
    )


def _matching_recovery_code(db: Session, credential: Credential, code: str) -> int | None:
    """Use up the matching unused recovery code; returns how many are left, or None."""
    unused = mfa.unused_recovery_codes(db, credential.user_id)
    for row in unused:
        if recovery_codes.verify_code(row.code_hash, code):
            return len(unused) - 1 if mfa.use_recovery_code(db, row.id) else None
    return None


@router.post(
    "/verify",
    operation_id="verifyMfa",
    response_model=MfaVerifyResponse,
    response_model_exclude_none=True,
)
def verify(
    body: MfaVerifyRequest,
    authenticated: CurrentSession,
    request: Request,
    response: Response,
    db: DbSession,
) -> object:
    settings: Settings = request.app.state.settings
    user = authenticated.user
    ip = client_ip(request)
    target = audit_target("user", user.id)
    login = authenticated.session.state is SessionState.MFA_PENDING
    action = AuditAction.MFA_VERIFIED if login else AuditAction.MFA_ENROLLED

    def audit(outcome: AuditOutcome, details: dict[str, object] | None = None) -> None:
        record_event(
            db,
            action=action,
            outcome=outcome,
            actor_id=user.id,
            target=target,
            ip=ip,
            details=details,
        )

    # Per user, before any code is checked: a locked user gets no further guesses, not even a
    # correct one, and a new login does not reset the counter (BR-03, #76).
    limiter = RateLimiter(db, (mfa_verification_limit(settings), user_key(user.id)))
    if (retry_after := limiter.retry_after()) is not None:
        audit(AuditOutcome.FAILURE, {"reason": "RATE_LIMITED"})
        logger.info("MFA verification rate limited", extra={"userId": str(user.id)})
        return rate_limited_response(request, retry_after)

    credential = _locked_credential(db, authenticated)
    # Nothing to verify: neither a confirmed nor an unconfirmed secret (BR-06), or a login that
    # waits for MFA although it was reset meanwhile.
    if credential.mfa_secret_enc is None or (login and not credential.mfa_enabled):
        audit(AuditOutcome.FAILURE, {"reason": "NOT_ENABLED"})
        logger.info("MFA verification refused: not enabled", extra={"userId": str(user.id)})
        return error_response(
            request,
            status.HTTP_409_CONFLICT,
            ErrorCode.MFA_NOT_ENABLED,
            "Two-factor authentication is not set up for this account.",
        )
    # ACTIVE with MFA already enabled: the login is complete and there is no enrolment to confirm.
    if not login and credential.mfa_enabled:
        audit(AuditOutcome.FAILURE, {"reason": "ALREADY_ENABLED"})
        logger.info("MFA verification refused: already enabled", extra={"userId": str(user.id)})
        return error_response(
            request,
            status.HTTP_409_CONFLICT,
            ErrorCode.MFA_ALREADY_ENABLED,
            "Two-factor authentication is already enabled.",
        )

    method = "TOTP" if body.code is not None else "RECOVERY_CODE"
    step: int | None = None
    remaining: int | None = None
    if body.code is not None:
        step = _totp_step(settings, db, credential, body.code)
    elif login and body.recovery_code is not None:
        # Recovery codes only complete a login (BR-07), never an enrolment.
        remaining = _matching_recovery_code(db, credential, body.recovery_code)

    if step is None and remaining is None:
        if locked := limiter.count():
            logger.warning("MFA verification lockout started", extra={"scopes": locked})
        audit(AuditOutcome.FAILURE, {"reason": "INVALID_CODE", "method": method})
        logger.info("MFA verification failed", extra={"userId": str(user.id), "method": method})
        # Returned, not raised: raising would roll back the audit event and the counter.
        return error_response(
            request, status.HTTP_400_BAD_REQUEST, ErrorCode.INVALID_MFA_CODE, _INVALID_CODE_MESSAGE
        )

    limiter.reset(RateLimitScope.MFA_VERIFICATION_USER)
    new_codes: list[str] | None = None
    # Confirmation accepts TOTP codes only, so outside a login `step` is set here.
    if not login and step is not None:
        new_codes = recovery_codes.generate()
        mfa.confirm_enrolment(
            db,
            credential,
            step=step,
            code_hashes=[recovery_codes.hash_code(code) for code in new_codes],
        )
        # Like a password change (BR-15): a session held before MFA was enabled, maybe by whoever
        # made the owner enable it, ends now. Only this one goes on, under a new token.
        sessions.delete_other_sessions(
            db, user_id=user.id, keep_token_hash=authenticated.session.token_hash
        )
        audit(AuditOutcome.SUCCESS, {"stage": "CONFIRMED"})
        logger.info("MFA enabled", extra={"userId": str(user.id)})
    elif step is not None:
        credential.totp_last_step = step
        audit(AuditOutcome.SUCCESS)
        logger.info("MFA login verified", extra={"userId": str(user.id)})
    else:
        action = AuditAction.MFA_RECOVERY_CODE_USED
        audit(AuditOutcome.SUCCESS, {"remaining": remaining})
        logger.warning(
            "MFA login with a recovery code",
            extra={"userId": str(user.id), "remaining": remaining},
        )

    token = new_token()
    if not sessions.change_state(
        db,
        old_token_hash=authenticated.session.token_hash,
        expected_state=authenticated.session.state,
        new_token_hash=hash_token(token),
        state=SessionState.ACTIVE,
        # A completed login gets the full absolute timeout, as a login without MFA does. Confirming
        # an enrolment keeps the expiry of the password login, so a late enrolment does not
        # extend the session.
        absolute_timeout=(
            timedelta(minutes=settings.session_absolute_timeout_minutes) if login else None
        ),
    ):
        # Logged out, completed by a concurrent request or expired while this one waited for the
        # locks. Raised, so the transaction rolls back: no recovery code is used up, no success is
        # audited and no cookie for a session that no longer exists is set.
        logger.info("MFA verification for a session that changed meanwhile")
        raise ApiError(status.HTTP_401_UNAUTHORIZED, ErrorCode.UNAUTHENTICATED, "Please log in.")
    set_session_cookie(response, token)
    response.headers.update(NO_STORE)
    return MfaVerifyResponse(
        session=session_info(db, SessionState.ACTIVE, user), recovery_codes=new_codes
    )


@router.post(
    "/decline",
    operation_id="declineMfaOffer",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_roles(Role.PATIENT))],
)
def decline(authenticated: CurrentSession, db: DbSession) -> Response:
    """The patient does not want MFA now (BR-26); enrolling later stays possible. Practice roles
    cannot decline (`403 FORBIDDEN`), because MFA is mandatory for them (BR-05)."""
    mfa.decline_offer(db, authenticated.user.id)
    logger.info("MFA offer declined", extra={"userId": str(authenticated.user.id)})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
