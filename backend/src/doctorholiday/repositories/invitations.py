"""Invitations of practice members (BR-14, #55).

An invitation is open while it is neither accepted nor revoked; a new invitation for the same
e-mail revokes the open one. The partial unique index `invitations_one_open_per_email` (V008) lets
at most one stay open, also for concurrent requests. Rows are never deleted.
"""

import enum
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from doctorholiday.db import violated_constraint
from doctorholiday.models import Invitation, Role
from doctorholiday.repositories import clock, users
from doctorholiday.repositories.errors import OpenInvitationExistsError

# Must match `invitations_expiry_check` (V002): 72 hours, built in SQL. A `timedelta` would go out
# as '3 days', which PostgreSQL adds by the calendar of the session time zone: 71 or 73 hours
# across a daylight-saving change, and the check fails.
INVITATION_VALIDITY = func.make_interval(0, 0, 0, 0, 72)  # years, months, weeks, days, hours


def revoke_open(session: Session, email: str) -> int:
    """Revoke every invitation of the e-mail that is neither accepted nor revoked (expired ones
    included, so the unique index lets a new one in); returns how many."""
    result = session.execute(
        update(Invitation)
        .where(
            Invitation.email == email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )
    return result.rowcount


def revoke_by_inviter(session: Session, inviter_id: uuid.UUID) -> int:
    """Revoke every open invitation the admin created, when the admin is demoted or deactivated
    (BR-14): the invitations stay void even if the admin is reinstated later. Called under the
    user-management locks (admins, then the target), so the order is admins, target, invitations,
    as when an invitation is created; returns how many."""
    result = session.execute(
        update(Invitation)
        .where(
            Invitation.invited_by_id == inviter_id,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )
    return result.rowcount


def create_invitation(
    session: Session,
    *,
    email: str,
    role: Role,
    display_name: str,
    token_hash: bytes,
    invited_by_id: uuid.UUID,
) -> Invitation:
    """Insert an open invitation valid for 72 hours (database clock). Raises
    `OpenInvitationExistsError` if the e-mail already has an open one, e.g. from a concurrent
    request."""
    invitation = Invitation(
        email=email,
        role=role,
        display_name=display_name,
        token_hash=token_hash,
        invited_by_id=invited_by_id,
        expires_at=func.now() + INVITATION_VALIDITY,
    )
    try:
        with session.begin_nested():
            session.add(invitation)
            session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == "invitations_one_open_per_email":
            raise OpenInvitationExistsError from None
        raise
    session.refresh(invitation)
    return invitation


class InvitationRefusal(enum.StrEnum):
    """Why a token cannot be accepted; only for the audit log, the client sees one answer."""

    UNKNOWN = "UNKNOWN"
    USED = "USED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"
    INVITER_INACTIVE = "INVITER_INACTIVE"


def lock_for_acceptance(session: Session, token_hash: bytes) -> tuple[Invitation | None, bool]:
    """The invitation with this token hash, locked until the transaction ends (`FOR UPDATE`), and
    whether its inviting admin is still an active admin (#55).

    The inviter's row is share-locked first (`users.lock_active_admin(shared=True)`), then the
    invitation: the same order as creating an invitation (all admins, then the invitations of the
    e-mail), so accepting while the e-mail is invited again cannot deadlock. The share lock makes a
    concurrent demotion or deactivation of the inviter either commit first and be seen here, or
    wait until the account exists. Two acceptances of one token run one after the other.
    """
    found = session.scalars(select(Invitation).where(Invitation.token_hash == token_hash))
    invitation = found.one_or_none()
    if invitation is None:
        return None, False
    inviter_active = users.lock_active_admin(session, invitation.invited_by_id, shared=True)
    locked = session.scalars(
        select(Invitation)
        .where(Invitation.id == invitation.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    return locked, inviter_active


def refusal(
    session: Session, invitation: Invitation | None, *, inviter_active: bool
) -> InvitationRefusal | None:
    """None if the locked invitation can be accepted now, else the reason."""
    if invitation is None:
        return InvitationRefusal.UNKNOWN
    if invitation.accepted_at is not None:
        return InvitationRefusal.USED
    if invitation.revoked_at is not None:
        return InvitationRefusal.REVOKED
    if invitation.expires_at <= clock.database_now(session):
        return InvitationRefusal.EXPIRED
    if not inviter_active:
        return InvitationRefusal.INVITER_INACTIVE
    return None


def mark_accepted(session: Session, invitation: Invitation, user_id: uuid.UUID) -> None:
    invitation.accepted_at = func.now()
    invitation.user_id = user_id
    session.flush()
