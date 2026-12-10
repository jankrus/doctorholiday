"""Security audit log (BR-19). Append-only: the database role cannot update or delete events."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from doctorholiday.models import AuditAction, AuditEvent, AuditOutcome, IPAddress


def audit_target(kind: str, object_id: uuid.UUID) -> str:
    """Audit target in the form `<type>:<uuid>`, e.g. `appointment:…`; never personal data."""
    return f"{kind}:{object_id}"


def record_event(
    session: Session,
    *,
    action: AuditAction,
    outcome: AuditOutcome,
    actor_id: uuid.UUID | None = None,
    target: str | None = None,
    ip: IPAddress | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append an event to the request transaction.

    `details` takes allow-listed keys only (e.g. oldStartsAt/newStartsAt, BR-22); never copy
    request bodies or personal data into it.
    """
    event = AuditEvent(
        action=action,
        outcome=outcome,
        actor_id=actor_id,
        target=target,
        ip=ip,
        details=details,
    )
    session.add(event)
    session.flush()
    return event


def page_events(
    session: Session,
    *,
    limit: int,
    offset: int,
    action: AuditAction | None = None,
    actor_id: uuid.UUID | None = None,
    outcome: AuditOutcome | None = None,
    time_from: datetime | None = None,
    time_before: datetime | None = None,
) -> tuple[Sequence[AuditEvent], int]:
    """A page of events, newest first, and the total number of matches (BR-19, BR-20).

    `time_from` is inclusive, `time_before` exclusive. The ID breaks ties, so paging is stable.
    """
    conditions = []
    if action is not None:
        conditions.append(AuditEvent.action == action)
    if actor_id is not None:
        conditions.append(AuditEvent.actor_id == actor_id)
    if outcome is not None:
        conditions.append(AuditEvent.outcome == outcome)
    if time_from is not None:
        conditions.append(AuditEvent.timestamp >= time_from)
    if time_before is not None:
        conditions.append(AuditEvent.timestamp < time_before)
    total = session.scalar(select(func.count()).select_from(AuditEvent).where(*conditions)) or 0
    rows = session.scalars(
        select(AuditEvent)
        .where(*conditions)
        .order_by(AuditEvent.timestamp.desc(), AuditEvent.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return rows, total
