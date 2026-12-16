"""Time-limited admin access to appointment data (TBAC, BR-17, #55).

An admin creates a grant (A19); A10 and A12 check for an active one on every request. A grant
expires after 30 minutes on the database clock. Its `APPOINTMENT_ACCESS_EXPIRED` audit event is
written lazily by `log_expired`, which requests that commit call (`/auth/me`, A19, A10/A12).
"""

import uuid
from datetime import UTC, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from doctorholiday.db import violated_constraint
from doctorholiday.models import AccessPurpose, AdminAccessGrant, AuditAction, AuditOutcome
from doctorholiday.repositories.audit import audit_target, record_event
from doctorholiday.repositories.errors import AccessGrantActiveError

# Must match `admin_access_grants_expiry_check` (V002).
GRANT_DURATION = timedelta(minutes=30)


def active_grant(session: Session, admin_id: uuid.UUID) -> AdminAccessGrant | None:
    """The admin's grant that is active now (database clock), if any; at most one exists
    (`admin_access_grants_no_overlap`)."""
    return session.scalars(
        select(AdminAccessGrant).where(
            AdminAccessGrant.admin_id == admin_id,
            AdminAccessGrant.created_at <= func.now(),
            AdminAccessGrant.expires_at > func.now(),
        )
    ).one_or_none()


def create_grant(
    session: Session, *, admin_id: uuid.UUID, purpose: AccessPurpose
) -> AdminAccessGrant:
    """A grant from now for 30 minutes. The caller holds the admin's row lock, so concurrent
    requests of one admin never reach the exclusion constraint together (#74); if it fires
    anyway, `AccessGrantActiveError`."""
    grant = AdminAccessGrant(
        admin_id=admin_id, purpose=purpose, expires_at=func.now() + GRANT_DURATION
    )
    try:
        with session.begin_nested():
            session.add(grant)
            session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == "admin_access_grants_no_overlap":
            raise AccessGrantActiveError from None
        raise
    session.refresh(grant)
    return grant


def log_expired(session: Session, *, limit: int = 100) -> int:
    """Write the `APPOINTMENT_ACCESS_EXPIRED` event of up to `limit` expired grants whose event is
    not written yet, and mark them; returns how many.

    `FOR UPDATE SKIP LOCKED` and `expiry_logged_at` make sure each event is written exactly once,
    also by concurrent requests in several pods: a grant another transaction is logging is
    skipped. The event's timestamp is when it was written; `details.expiresAt` is the real end.
    """
    expired = session.scalars(
        select(AdminAccessGrant)
        .where(
            AdminAccessGrant.expires_at <= func.now(),
            AdminAccessGrant.expiry_logged_at.is_(None),
        )
        .order_by(AdminAccessGrant.expires_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    for grant in expired:
        record_event(
            session,
            action=AuditAction.APPOINTMENT_ACCESS_EXPIRED,
            outcome=AuditOutcome.SUCCESS,
            actor_id=grant.admin_id,
            target=audit_target("admin_access_grant", grant.id),
            details={"expiresAt": grant.expires_at.astimezone(UTC).isoformat()},
        )
        grant.expiry_logged_at = func.now()
    session.flush()
    return len(expired)
