"""Practice data: active doctors (A27) and the settings (A26) for every logged-in user, the update
of the settings (A20) for the admin."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from doctorholiday.api.common import (
    DEFAULT_LIMIT,
    NO_STORE,
    CamelRequest,
    Limit,
    Offset,
    Page,
    client_ip,
)
from doctorholiday.api.responses import DoctorRef, PracticeSettings
from doctorholiday.auth.dependencies import ActiveUser, require_roles
from doctorholiday.db import DbSession
from doctorholiday.models import AuditAction, AuditOutcome, Role, User
from doctorholiday.repositories import practice_settings, users
from doctorholiday.repositories.audit import record_event
from doctorholiday.validation import PracticeName

logger = logging.getLogger(__name__)

AdminUser = Annotated[User, Depends(require_roles(Role.ADMIN))]

router = APIRouter(prefix="/api/v1", tags=["directory"])


@router.get("/doctors", operation_id="listDoctors", response_model=Page[DoctorRef])
def list_doctors(
    _user: ActiveUser, db: DbSession, limit: Limit = DEFAULT_LIMIT, offset: Offset = 0
) -> Page[DoctorRef]:
    # Every role may read this (x-roles: all four); an ACTIVE session is enough.
    doctors, total = users.page_active_doctors(db, limit=limit, offset=offset)
    return Page(limit=limit, offset=offset, total=total, items=[DoctorRef.of(d) for d in doctors])


@router.get("/settings", operation_id="getSettings", response_model=PracticeSettings)
def get_settings(_user: ActiveUser, db: DbSession) -> PracticeSettings:
    return PracticeSettings.of(practice_settings.get_practice_settings(db))


class PracticeSettingsUpdate(CamelRequest):
    practice_name: PracticeName
    cancellation_deadline_hours: Annotated[int, Field(ge=0, le=168)]
    appointment_minutes: Annotated[int, Field(ge=5, le=240)]


@router.put("/settings", operation_id="updateSettings", response_model=PracticeSettings)
def update_settings(
    body: PracticeSettingsUpdate,
    user: AdminUser,
    request: Request,
    response: Response,
    db: DbSession,
) -> PracticeSettings:
    """Replaces the single settings record (BR-18). The first save completes the practice setup."""
    row, first_save = practice_settings.update_practice_settings(
        db,
        practice_name=body.practice_name,
        cancellation_deadline_hours=body.cancellation_deadline_hours,
        appointment_minutes=body.appointment_minutes,
        updated_by_id=user.id,
    )
    # No target: the settings are one row, not an object with an ID, and the log never holds the
    # values (they are readable by every role, but the log is not the place for them).
    record_event(
        db,
        action=AuditAction.SETTINGS_UPDATED,
        outcome=AuditOutcome.SUCCESS,
        actor_id=user.id,
        ip=client_ip(request),
        details={"firstSetup": first_save},
    )
    logger.info("practice settings updated", extra={"firstSetup": first_save})
    response.headers.update(NO_STORE)
    return PracticeSettings.of(row)
