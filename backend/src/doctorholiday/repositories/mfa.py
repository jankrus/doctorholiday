"""MFA data of a user: TOTP secret, replay state and recovery codes (#21, BR-06, BR-07).

Every change works on the credential row locked with `lock_credential`, so two concurrent
requests of the same user cannot both accept one code or both confirm an enrolment.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from doctorholiday.models import Credential


def lock_credential(session: Session, user_id: uuid.UUID) -> Credential | None:
    """The credential row, locked until the request transaction ends (`SELECT … FOR UPDATE`)."""
    return session.scalars(
        select(Credential).where(Credential.user_id == user_id).with_for_update()
    ).one_or_none()


def start_enrolment(session: Session, credential: Credential, *, secret_enc: bytes) -> None:
    """Store a new, not yet confirmed secret; it replaces an earlier unconfirmed one."""
    credential.mfa_secret_enc = secret_enc
    credential.mfa_enabled = False
    credential.totp_last_step = None
    session.flush()
