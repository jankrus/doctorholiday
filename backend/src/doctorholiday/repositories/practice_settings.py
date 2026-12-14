"""The single practice settings row (id = 1, created by migration V003; BR-18).

`updated_by_id` is NULL until an admin saved the settings once: that is "the practice setup is
pending" (`setupRequired` of `GET /auth/me`).
"""

import uuid

from sqlalchemy import func
from sqlalchemy.orm import Session

from doctorholiday.models import PracticeSettings


def get_practice_settings(session: Session, *, lock: bool = False) -> PracticeSettings:
    return session.get_one(PracticeSettings, 1, with_for_update=lock)


def setup_pending(session: Session) -> bool:
    """True while no admin has saved the settings yet (BR-18)."""
    return get_practice_settings(session).updated_by_id is None


def update_practice_settings(
    session: Session,
    *,
    practice_name: str,
    cancellation_deadline_hours: int,
    appointment_minutes: int,
    updated_by_id: uuid.UUID,
) -> tuple[PracticeSettings, bool]:
    """Replace the settings and return the row and whether this was the first save.

    The row is locked first, so two admins saving at the same moment are applied one after the
    other and only one of them sees `first_save`.
    """
    row = get_practice_settings(session, lock=True)
    first_save = row.updated_by_id is None
    row.practice_name = practice_name
    row.cancellation_deadline_hours = cancellation_deadline_hours
    row.appointment_minutes = appointment_minutes
    row.updated_by_id = updated_by_id
    row.updated_at = func.now()
    session.flush()
    session.refresh(row)  # the database clock is the one that counts
    return row, first_save
