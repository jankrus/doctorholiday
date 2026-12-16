"""Password reset codes (BR-25, #61): at most one unused code per user, valid for 15 minutes.

Only the Argon2id hash of a code is stored. Times come from the database clock: `expires_at` must
equal `created_at + 15 minutes` (CHECK), and both are the transaction's `now()`.
"""

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from doctorholiday.auth.reset_codes import MAX_FAILED_ATTEMPTS, VALIDITY
from doctorholiday.models import PasswordResetCode


def replace_code(
    session: Session, *, user_id: uuid.UUID, issued_by_id: uuid.UUID, code_hash: str
) -> PasswordResetCode:
    """Delete the user's unused codes and insert a new one, valid from now for `VALIDITY`.

    The caller holds the lock on the user's row (`users.lock_existing_user`), so two issues for
    one user run one after the other and the partial unique index (one unused code per user) is
    never violated. Used codes stay, as a record.
    """
    delete_open_code(session, user_id)
    code = PasswordResetCode(
        user_id=user_id,
        issued_by_id=issued_by_id,
        code_hash=code_hash,
        expires_at=func.now() + VALIDITY,
    )
    session.add(code)
    session.flush()
    session.refresh(code)
    return code


def delete_open_code(session: Session, user_id: uuid.UUID) -> None:
    """Revoke the user's unused code, if any; used codes stay, as a record.

    Besides `replace_code`, called when the account is deactivated, deleted or its password is
    changed, so a code obtained by fraud (TH-89) does not outlive those responses. Called before
    the caller writes the credentials or deletes sessions: a redemption (`api.auth`) locks the code
    first and then writes those rows, so both take their locks in the same order and cannot
    deadlock. A redemption that waits for the code's lock finds no code once this commits.
    """
    session.execute(
        delete(PasswordResetCode).where(
            PasswordResetCode.user_id == user_id, PasswordResetCode.used_at.is_(None)
        )
    )


def lock_open_code(session: Session, user_id: uuid.UUID) -> PasswordResetCode | None:
    """The user's unused code, locked until the transaction ends (`FOR UPDATE`) and freshly read,
    so two redemptions of one code run one after the other."""
    return session.scalars(
        select(PasswordResetCode)
        .where(PasswordResetCode.user_id == user_id, PasswordResetCode.used_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()


def is_usable(code: PasswordResetCode, now: datetime) -> bool:
    """Not expired and fewer than `MAX_FAILED_ATTEMPTS` failures. `now` is the database's."""
    return code.expires_at > now and code.failed_attempts < MAX_FAILED_ATTEMPTS


def count_failure(session: Session, code: PasswordResetCode) -> None:
    """Count one failed redemption; the caller holds the lock from `lock_open_code`."""
    session.execute(
        update(PasswordResetCode)
        .where(PasswordResetCode.id == code.id)
        .values(failed_attempts=PasswordResetCode.failed_attempts + 1)
        .execution_options(synchronize_session="fetch")
    )
    session.refresh(code)


def mark_used(session: Session, code: PasswordResetCode) -> None:
    """The code is spent (single use)."""
    session.execute(
        update(PasswordResetCode)
        .where(PasswordResetCode.id == code.id)
        .values(used_at=func.now())
        .execution_options(synchronize_session="fetch")
    )
    session.refresh(code)
