"""TOTP MFA: enrolment (A05) (#21).

The secret leaves the server exactly once, in the enrolment response, and is stored only
encrypted (auth/secret_box.py). Neither the secret nor any code is ever logged or audited.
"""

import logging

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from doctorholiday.api.common import NO_STORE, client_ip
from doctorholiday.auth import secret_box, totp
from doctorholiday.auth.dependencies import EnrollingSession
from doctorholiday.config import Settings
from doctorholiday.db import DbSession
from doctorholiday.errors import ErrorCode, error_response
from doctorholiday.models import AuditAction, AuditOutcome
from doctorholiday.repositories import mfa
from doctorholiday.repositories.audit import audit_target, record_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth/mfa", tags=["auth"])


class MfaEnrollResponse(BaseModel):
    secret: str
    otpauth_uri: str = Field(serialization_alias="otpauthUri")


@router.post("/enroll", operation_id="enrollMfa", response_model=MfaEnrollResponse)
def enroll(
    authenticated: EnrollingSession, request: Request, response: Response, db: DbSession
) -> object:
    settings: Settings = request.app.state.settings
    user = authenticated.user
    ip = client_ip(request)
    target = audit_target("user", user.id)
    credential = mfa.lock_credential(db, user.id)
    if credential is None:  # pragma: no cover - every account that can log in has one
        raise RuntimeError("credential missing for a logged-in user")
    if credential.mfa_enabled:
        record_event(
            db,
            action=AuditAction.MFA_ENROLLED,
            outcome=AuditOutcome.FAILURE,
            actor_id=user.id,
            target=target,
            ip=ip,
            details={"reason": "ALREADY_ENABLED"},
        )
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
