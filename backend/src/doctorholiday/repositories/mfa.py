"""MFA data of a user: TOTP secret, replay state and recovery codes (#21, BR-06, BR-07).

Every change works on the credential row locked with `lock_credential`, so two concurrent
requests of the same user cannot both accept one code or both confirm an enrolment.
"""

import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from doctorholiday.models import Credential, RecoveryCode, User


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


def confirm_enrolment(
    session: Session, credential: Credential, *, step: int, code_hashes: list[str]
) -> None:
    """Enable MFA with the step of the first valid code, and replace the recovery codes."""
    credential.mfa_enabled = True
    credential.totp_last_step = step
    session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == credential.user_id))
    session.add_all(RecoveryCode(user_id=credential.user_id, code_hash=h) for h in code_hashes)
    session.flush()


def unused_recovery_codes(session: Session, user_id: uuid.UUID) -> list[RecoveryCode]:
    return list(
        session.scalars(
            select(RecoveryCode).where(
                RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None)
            )
        )
    )


def use_recovery_code(session: Session, code_id: uuid.UUID) -> bool:
    """Mark the code used; False if it was used in the meantime (single use, BR-07)."""
    used = session.execute(
        update(RecoveryCode)
        .where(RecoveryCode.id == code_id, RecoveryCode.used_at.is_(None))
        .values(used_at=func.now())
        .returning(RecoveryCode.id)
    ).first()
    return used is not None


def decline_offer(session: Session, user_id: uuid.UUID) -> None:
    """Record that the patient declined the optional MFA offer (BR-26). Keeps the first time, so
    repeating the call changes nothing."""
    session.execute(
        update(User)
        .where(User.id == user_id, User.mfa_offer_declined_at.is_(None))
        .values(mfa_offer_declined_at=func.now())
    )
