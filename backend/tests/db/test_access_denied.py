"""Authorisation denials are audited as `ACCESS_DENIED` (BR-19, #100).

Every denial writes exactly one event with outcome `DENIED`, the caller as actor, the target if
known and `details` with allow-listed keys only; the response is the same as without the audit,
and the request's own writes are still rolled back. Which denials count:

- role check (`403 FORBIDDEN`), `403 MFA_REQUIRED`, `403 ACCESS_GRANT_REQUIRED` (TBAC);
- the `404` of an own-only check (patient appointments, a doctor's schedule and absences), with
  `reason` `FOREIGN_OBJECT` for someone else's object and `UNKNOWN_OBJECT` for an ID that does not
  exist, so an IDOR attempt is told apart from a typo while both answer the same;
- a patient booking for someone else (`403 FORBIDDEN`, `reason: BOOK_FOR_OTHERS`).
"""

import threading
import uuid
from collections.abc import Iterator
from datetime import date, time, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from doctorholiday.auth.dependencies import AccessDeniedError, DenialReason
from doctorholiday.auth.sessions import COOKIE_NAME
from doctorholiday.config import Settings
from doctorholiday.db import DbSession
from doctorholiday.main import create_app
from doctorholiday.models import (
    Absence,
    Appointment,
    AppointmentStatus,
    AuditAction,
    AuditEvent,
    AuditOutcome,
    Role,
    SessionState,
    User,
)
from doctorholiday.repositories.audit import record_event
from tests import contract
from tests.db.conftest import ClientFactory, UserFactory, create_session
from tests.db.helpers import (
    add_absence,
    at,
    audit_events,
    book,
    get_appointment,
    iso,
    new_guest,
    next_monday,
    set_hours,
)

ALLOWED_DETAIL_KEYS = {"operationId", "reason"}


@pytest.fixture
def monday(db_engine: Engine) -> date:
    return next_monday(db_engine)


@pytest.fixture
def doctor(make_committed_user: UserFactory, db_engine: Engine) -> User:
    doctor = make_committed_user(Role.DOCTOR)
    set_hours(db_engine, doctor, (1, time(8), time(12)))
    return doctor


def denials(engine: Engine, actor: User) -> list[AuditEvent]:
    """The `ACCESS_DENIED` events of `actor`, oldest first; each one checked for the fields every
    denial must have and for allow-listed `details` keys only."""
    with Session(engine) as session:
        events = list(
            session.scalars(
                select(AuditEvent)
                .where(AuditEvent.action == AuditAction.ACCESS_DENIED)
                .where(AuditEvent.actor_id == actor.id)
                .order_by(AuditEvent.timestamp, AuditEvent.id)
            )
        )
    for event in events:
        assert event.outcome is AuditOutcome.DENIED
        assert event.details is not None
        assert set(event.details) <= ALLOWED_DETAIL_KEYS
    return events


def error(response: Any) -> dict[str, str]:
    """The error body without the per-request `requestId`."""
    body = dict(response.json()["error"])
    body.pop("requestId")
    return body


NOT_FOUND = {"code": "NOT_FOUND", "message": "Not found."}


# --- role, MFA and the request transaction -------------------------------------------------------


def test_a_patient_calling_a_practice_only_endpoint_is_audited(
    api_app: FastAPI, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user()
    ip = "192.0.2.41"
    with TestClient(api_app, base_url="https://testserver", client=(ip, 50000)) as client:
        client.cookies.set(COOKIE_NAME, create_session(db_engine, patient))
        response = contract.install(client).get("/api/v1/appointments")

    assert response.status_code == 403
    assert error(response) == {"code": "FORBIDDEN", "message": "You are not allowed to do this."}
    [event] = denials(db_engine, patient)
    assert event.target is None
    assert str(event.ip) == ip
    assert event.details == {"operationId": "listAppointments"}


@pytest.mark.parametrize("state", [SessionState.MFA_PENDING, SessionState.MFA_ENROLLMENT_REQUIRED])
def test_an_unfinished_login_is_audited_as_mfa_required(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    db_engine: Engine,
    state: SessionState,
) -> None:
    patient = make_committed_user()

    response = client_as(patient, state).get("/api/v1/appointments/me")

    assert response.status_code == 403
    assert error(response) == {
        "code": "MFA_REQUIRED",
        "message": "Please complete the two-factor authentication first.",
    }
    [event] = denials(db_engine, patient)
    assert event.target is None
    assert event.details == {"operationId": "listMyAppointments", "reason": "MFA_REQUIRED"}


def test_enrolling_from_an_unfinished_login_is_audited_as_mfa_required(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    """`EnrollingSession` denies `MFA_PENDING` the same way as `ActiveUser` does (#21, #100)."""
    staff = make_committed_user(Role.STAFF)

    response = client_as(staff, SessionState.MFA_PENDING).post(
        "/api/v1/auth/mfa/enroll", json={"password": "irrelevant-password"}
    )

    assert response.status_code == 403
    assert error(response)["code"] == "MFA_REQUIRED"
    [event] = denials(db_engine, staff)
    assert event.details == {"operationId": "enrollMfa", "reason": "MFA_REQUIRED"}


@pytest.fixture
def denying_client(
    env: dict[str, str], db_url: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """An app with a test route that writes in the request transaction, then is denied."""
    monkeypatch.setenv("DATABASE_URL", db_url)
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]

    @app.post("/test/deny")
    def write_then_deny(session: DbSession, actor: uuid.UUID, written: str, denied: str) -> None:
        record_event(
            session, action=AuditAction.LOGIN, outcome=AuditOutcome.SUCCESS, target=written
        )
        raise AccessDeniedError(actor, reason=DenialReason.FOREIGN_OBJECT, target=denied)

    with TestClient(app) as test_client:
        yield test_client


def test_a_denied_request_is_rolled_back_and_only_the_denial_is_kept(
    denying_client: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    user = make_committed_user()
    written, denied = f"user:{uuid.uuid4()}", f"appointment:{uuid.uuid4()}"

    response = denying_client.post(
        "/test/deny", params={"actor": str(user.id), "written": written, "denied": denied}
    )

    assert response.status_code == 403
    with Session(db_engine) as session:
        assert session.scalars(select(AuditEvent).where(AuditEvent.target == written)).all() == []
    [event] = denials(db_engine, user)
    assert event.target == denied
    assert event.details == {"operationId": "unknown", "reason": "FOREIGN_OBJECT"}


# --- appointments --------------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["cancel", "reschedule"])
def test_a_patient_acting_on_a_foreign_appointment_is_audited_and_changes_nothing(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    doctor: User,
    monday: date,
    db_engine: Engine,
    action: str,
) -> None:
    patient_a, patient_b = make_committed_user(), make_committed_user()
    foreign = book(db_engine, doctor, patient_b, at(monday, 8))
    unknown = uuid.uuid4()
    body = {"startsAt": iso(at(monday, 9))} if action == "reschedule" else None
    client = client_as(patient_a)

    foreign_response = client.post(f"/api/v1/appointments/{foreign.id}/{action}", json=body)
    unknown_response = client.post(f"/api/v1/appointments/{unknown}/{action}", json=body)

    # Same answer for both, so IDs still cannot be probed.
    assert foreign_response.status_code == unknown_response.status_code == 404
    assert error(foreign_response) == error(unknown_response) == NOT_FOUND
    first, second = denials(db_engine, patient_a)
    assert first.target == f"appointment:{foreign.id}"
    assert first.details is not None
    assert first.details["reason"] == "FOREIGN_OBJECT"
    assert second.target == f"appointment:{unknown}"
    assert second.details is not None
    assert second.details["reason"] == "UNKNOWN_OBJECT"
    after = get_appointment(db_engine, foreign.id)
    assert (after.status, after.starts_at) == (AppointmentStatus.BOOKED, foreign.starts_at)
    target = f"appointment:{foreign.id}"
    assert audit_events(db_engine, AuditAction.APPOINTMENT_CANCELLED, target) == []
    assert audit_events(db_engine, AuditAction.APPOINTMENT_RESCHEDULED, target) == []


@pytest.mark.parametrize("action", ["cancel", "reschedule"])
def test_a_patient_gets_the_foreign_404_without_waiting_for_the_practices_lock(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    doctor: User,
    monday: date,
    db_engine: Engine,
    action: str,
) -> None:
    """Ownership is checked before `FOR UPDATE`: a foreign appointment that the practice holds
    locked answers as fast as an unknown ID, so the delay does not show that it exists (#215)."""
    patient_a, patient_b = make_committed_user(), make_committed_user()
    foreign = book(db_engine, doctor, patient_b, at(monday, 8))
    body = {"startsAt": iso(at(monday, 9))} if action == "reschedule" else None
    client = client_as(patient_a)
    responses: list[Any] = []

    with Session(db_engine) as practice, practice.begin():
        # The practice is rescheduling the appointment: its row stays locked until the end.
        practice.execute(select(Appointment).where(Appointment.id == foreign.id).with_for_update())
        request = threading.Thread(
            target=lambda: responses.append(
                client.post(f"/api/v1/appointments/{foreign.id}/{action}", json=body)
            )
        )
        request.start()
        request.join(timeout=5)
        answered_while_locked = not request.is_alive()
    request.join()

    assert answered_while_locked
    [response] = responses
    assert response.status_code == 404
    assert error(response) == NOT_FOUND
    [event] = denials(db_engine, patient_a)
    assert (event.details or {})["reason"] == "FOREIGN_OBJECT"


def test_practice_roles_get_no_denial_for_an_unknown_appointment(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    """Staff may cancel any appointment: an unknown ID is a plain `404`, not a denial."""
    staff = make_committed_user(Role.STAFF)

    response = client_as(staff).post(f"/api/v1/appointments/{uuid.uuid4()}/cancel")

    assert response.status_code == 404
    assert denials(db_engine, staff) == []


GRANT_REQUIRED = {
    "code": "ACCESS_GRANT_REQUIRED",
    "message": "Please unlock access to appointment data first.",
}


def test_an_admin_without_a_grant_listing_appointments_is_audited(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    doctor: User,
    monday: date,
    db_engine: Engine,
) -> None:
    admin = make_committed_user(Role.ADMIN)
    book(db_engine, doctor, make_committed_user(), at(monday, 8))

    response = client_as(admin).get("/api/v1/appointments")

    assert response.status_code == 403
    assert error(response) == GRANT_REQUIRED
    [event] = denials(db_engine, admin)
    assert event.target is None
    assert event.details == {"operationId": "listAppointments", "reason": "ACCESS_GRANT_REQUIRED"}


def test_an_admin_without_a_grant_cancelling_is_audited_and_changes_nothing(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    doctor: User,
    monday: date,
    db_engine: Engine,
) -> None:
    admin = make_committed_user(Role.ADMIN)
    appointment = book(db_engine, doctor, make_committed_user(), at(monday, 8))

    response = client_as(admin).post(f"/api/v1/appointments/{appointment.id}/cancel")

    assert response.status_code == 403
    assert error(response) == GRANT_REQUIRED
    [event] = denials(db_engine, admin)
    assert event.target == f"appointment:{appointment.id}"
    assert event.details == {"operationId": "cancelAppointment", "reason": "ACCESS_GRANT_REQUIRED"}
    assert get_appointment(db_engine, appointment.id).status is AppointmentStatus.BOOKED


def _all_text(event: AuditEvent) -> str:
    return " ".join(
        str(value) for value in (event.actor_id, event.target, event.ip, event.details)
    ).lower()


def test_a_patient_booking_for_someone_else_is_audited_without_personal_data(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    doctor: User,
    monday: date,
    db_engine: Engine,
) -> None:
    patient, other = make_committed_user(), make_committed_user()
    guest = new_guest()
    client = client_as(patient)
    base = {"doctorId": str(doctor.id), "startsAt": iso(at(monday, 8)), "reason": "CHECKUP"}

    for extra in ({"patientEmail": other.email}, {"guest": guest}):
        response = client.post("/api/v1/appointments", json=base | extra)
        assert response.status_code == 403
        assert error(response) == {
            "code": "FORBIDDEN",
            "message": "You are not allowed to do this.",
        }

    events = denials(db_engine, patient)
    assert len(events) == 2
    for event in events:
        assert event.target is None
        assert event.details == {"operationId": "bookAppointment", "reason": "BOOK_FOR_OTHERS"}
        text = _all_text(event)
        for personal in (other.email, other.display_name, guest["name"], guest["phone"]):
            assert personal.lower() not in text
    with Session(db_engine) as session:
        booked = session.scalar(
            select(func.count()).select_from(Appointment).where(Appointment.doctor_id == doctor.id)
        )
    assert booked == 0


# --- schedule ------------------------------------------------------------------------------------


def test_a_doctor_opening_another_doctors_schedule_is_audited_once_per_request(
    client_as: ClientFactory, make_committed_user: UserFactory, doctor: User, db_engine: Engine
) -> None:
    other = make_committed_user(Role.DOCTOR)
    unknown = uuid.uuid4()
    client = client_as(other)

    assert client.get(f"/api/v1/doctors/{other.id}/schedule").status_code == 200
    responses = [
        client.get(f"/api/v1/doctors/{doctor.id}/schedule"),
        client.get(f"/api/v1/doctors/{doctor.id}/schedule"),
        client.get(f"/api/v1/doctors/{unknown}/schedule"),
    ]

    assert all(response.status_code == 404 for response in responses)
    assert all(error(response) == NOT_FOUND for response in responses)
    events = denials(db_engine, other)
    assert [(event.target, (event.details or {})["reason"]) for event in events] == [
        (f"user:{doctor.id}", "FOREIGN_OBJECT"),
        (f"user:{doctor.id}", "FOREIGN_OBJECT"),
        (f"user:{unknown}", "UNKNOWN_OBJECT"),
    ]
    assert all((e.details or {})["operationId"] == "getDoctorSchedule" for e in events)


def test_a_doctor_probing_any_existing_account_is_logged_as_foreign(
    client_as: ClientFactory, make_committed_user: UserFactory, doctor: User, db_engine: Engine
) -> None:
    """Every existing account counts as foreign, not only active doctors: a probe of a real
    patient, staff or deactivated doctor ID must not look like a typo in the audit log (#215)."""
    retired = make_committed_user(Role.DOCTOR)
    with Session(db_engine) as session, session.begin():
        session.get_one(User, retired.id).is_active = False
    others = [make_committed_user(), make_committed_user(Role.STAFF), retired]
    client = client_as(doctor)

    responses = [client.get(f"/api/v1/doctors/{other.id}/schedule") for other in others]

    assert all(response.status_code == 404 for response in responses)
    assert all(error(response) == NOT_FOUND for response in responses)
    assert [(e.target, (e.details or {})["reason"]) for e in denials(db_engine, doctor)] == [
        (f"user:{other.id}", "FOREIGN_OBJECT") for other in others
    ]


def test_a_doctor_deleting_another_doctors_absence_is_audited_and_changes_nothing(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    doctor: User,
    monday: date,
    db_engine: Engine,
) -> None:
    other = make_committed_user(Role.DOCTOR)
    absence = add_absence(db_engine, doctor, at(monday, 8), at(monday, 8) + timedelta(hours=1))
    unknown = uuid.uuid4()
    client = client_as(other)

    foreign_response = client.delete(f"/api/v1/absences/{absence.id}")
    unknown_response = client.delete(f"/api/v1/absences/{unknown}")

    assert foreign_response.status_code == unknown_response.status_code == 404
    assert error(foreign_response) == error(unknown_response) == NOT_FOUND
    events = denials(db_engine, other)
    assert [(event.target, event.details) for event in events] == [
        (f"absence:{absence.id}", {"operationId": "deleteAbsence", "reason": "FOREIGN_OBJECT"}),
        (f"absence:{unknown}", {"operationId": "deleteAbsence", "reason": "UNKNOWN_OBJECT"}),
    ]
    with Session(db_engine) as session:
        assert session.get(Absence, absence.id) is not None


def test_staff_get_no_denial_for_an_unknown_absence(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    staff = make_committed_user(Role.STAFF)

    response = client_as(staff).delete(f"/api/v1/absences/{uuid.uuid4()}")

    assert response.status_code == 404
    assert denials(db_engine, staff) == []
