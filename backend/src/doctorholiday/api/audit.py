"""Reading the audit log (A21, FR-28): ADMIN only, filtered and paginated, newest first.

Events are written where the audited action happens (`repositories.audit.record_event`); this
router only reads. The details column is not part of the contract and is never returned.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from pydantic import AwareDatetime

from doctorholiday.api.common import (
    DEFAULT_LIMIT,
    NO_STORE,
    Limit,
    Offset,
    Page,
    ResponseModel,
    UtcDatetime,
)
from doctorholiday.auth.dependencies import require_roles
from doctorholiday.db import DbSession
from doctorholiday.models import AuditAction, AuditOutcome, Role, User
from doctorholiday.models import AuditEvent as AuditEventRow
from doctorholiday.repositories import audit

router = APIRouter(prefix="/api/v1", tags=["admin"])

AdminUser = Annotated[User, Depends(require_roles(Role.ADMIN))]

# Filters of the list (`action`, `actorId`, `outcome`, `From`, `To` in openapi.yaml).
ActionFilter = Annotated[AuditAction | None, Query(alias="action")]
ActorFilter = Annotated[uuid.UUID | None, Query(alias="actorId")]
OutcomeFilter = Annotated[AuditOutcome | None, Query(alias="outcome")]
FromFilter = Annotated[AwareDatetime | None, Query(alias="from")]
ToFilter = Annotated[AwareDatetime | None, Query(alias="to")]


class AuditEvent(ResponseModel):
    id: uuid.UUID
    actor_id: uuid.UUID | None = None
    action: AuditAction
    target: str | None = None
    ip: str | None = None
    timestamp: UtcDatetime
    outcome: AuditOutcome

    @classmethod
    def of(cls, row: AuditEventRow) -> "AuditEvent":
        return cls(
            id=row.id,
            actor_id=row.actor_id,
            action=row.action,
            target=row.target,
            ip=str(row.ip) if row.ip is not None else None,
            timestamp=row.timestamp,
            outcome=row.outcome,
        )


@router.get(
    "/audit-events",
    operation_id="listAuditEvents",
    response_model=Page[AuditEvent],
    response_model_exclude_none=True,
)
def list_audit_events(
    _admin: AdminUser,
    response: Response,
    db: DbSession,
    action: ActionFilter = None,
    actor_id: ActorFilter = None,
    outcome: OutcomeFilter = None,
    from_: FromFilter = None,
    to: ToFilter = None,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> Page[AuditEvent]:
    rows, total = audit.page_events(
        db,
        limit=limit,
        offset=offset,
        action=action,
        actor_id=actor_id,
        outcome=outcome,
        time_from=from_,
        time_before=to,
    )
    response.headers.update(NO_STORE)
    return Page(limit=limit, offset=offset, total=total, items=[AuditEvent.of(row) for row in rows])
