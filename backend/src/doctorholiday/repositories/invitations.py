"""Invitations of practice members (BR-14, #55).

An invitation is open while it is neither accepted nor revoked; a new invitation for the same
e-mail revokes the open one. The partial unique index `invitations_one_open_per_email` (V008) lets
at most one stay open, also for concurrent requests. Rows are never deleted.
"""

import uuid
from datetime import timedelta

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from doctorholiday.db import violated_constraint
from doctorholiday.models import Invitation, Role
from doctorholiday.repositories.errors import OpenInvitationExistsError

# Must match `invitations_expiry_check` (V002).
INVITATION_VALIDITY = timedelta(hours=72)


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
