"""Admin actions outside the user management: unlock appointment data for 30 minutes (A19, BR-17,
#55). The practice settings (A20, tag `admin`) are in api/directory.py.

`require_roles` checks the role when the request starts, without a lock. The grant therefore locks
the admin's own row first and re-checks under that lock that the caller is still an active admin
(a demotion or deactivation that committed meanwhile is seen). The lock also serialises two
requests of one admin, so the second gets `409 ACCESS_GRANT_ACTIVE` instead of a deadlock on the
exclusion constraint (#74).
"""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from doctorholiday.api.common import CamelRequest, ResponseModel, UtcDatetime, client_ip
from doctorholiday.auth.dependencies import AccessDeniedError, require_roles
from doctorholiday.db import DbSession
from doctorholiday.errors import ErrorCode, error_response
from doctorholiday.models import AccessPurpose, AuditAction, AuditOutcome, Role, User
from doctorholiday.repositories import access_grants, users
from doctorholiday.repositories.audit import audit_target, record_event
from doctorholiday.repositories.errors import AccessGrantActiveError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

AdminUser = Annotated[User, Depends(require_roles(Role.ADMIN))]


class AppointmentAccessRequest(CamelRequest):
    purpose: AccessPurpose


class AppointmentAccessGrant(ResponseModel):
    id: uuid.UUID
    purpose: AccessPurpose
    created_at: UtcDatetime
    expires_at: UtcDatetime


@router.post(
    "/appointment-access",
    operation_id="grantAppointmentAccess",
    status_code=status.HTTP_201_CREATED,
    response_model=AppointmentAccessGrant,
)
def grant_appointment_access(
    body: AppointmentAccessRequest, admin: AdminUser, request: Request, db: DbSession
) -> object:
    if not users.lock_active_admin(db, admin.id):
        logger.info("caller is no longer an active admin", extra={"userId": str(admin.id)})
        raise AccessDeniedError(admin.id, reason="NOT_ADMIN")
    access_grants.log_expired(db)
    ip = client_ip(request)
    try:
        if access_grants.active_grant(db, admin.id) is not None:
            raise AccessGrantActiveError
        grant = access_grants.create_grant(db, admin_id=admin.id, purpose=body.purpose)
    except AccessGrantActiveError:
        # Returned, not raised, so the audit event is kept.
        record_event(
            db,
            action=AuditAction.APPOINTMENT_ACCESS_GRANTED,
            outcome=AuditOutcome.FAILURE,
            actor_id=admin.id,
            ip=ip,
            details={"reason": ErrorCode.ACCESS_GRANT_ACTIVE.value},
        )
        logger.info("appointment access already granted")
        return error_response(
            request,
            status.HTTP_409_CONFLICT,
            ErrorCode.ACCESS_GRANT_ACTIVE,
            "Access to appointment data is already unlocked.",
        )
    record_event(
        db,
        action=AuditAction.APPOINTMENT_ACCESS_GRANTED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=admin.id,
        target=audit_target("admin_access_grant", grant.id),
        ip=ip,
        details={"purpose": grant.purpose.value},
    )
    logger.info(
        "appointment access granted",
        extra={"grantId": str(grant.id), "purpose": grant.purpose},
    )
    return AppointmentAccessGrant(
        id=grant.id,
        purpose=grant.purpose,
        created_at=grant.created_at,
        expires_at=grant.expires_at,
    )
