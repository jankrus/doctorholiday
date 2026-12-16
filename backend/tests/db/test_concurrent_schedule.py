"""#74: concurrent writes on a doctor's schedule end in a documented result, never a mix or a 500.

Every write that depends on a doctor's schedule or bookings locks the doctor's `users` row first
(docs/architecture/database.md, "Concurrency"). These tests send the conflicting requests at the
same moment through the API, in separate connections that commit for real, many times over.
"""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, time, timedelta
from functools import partial
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from doctorholiday.models import Absence, Appointment, Role, WorkingHours
from tests.db.conftest import ClientFactory, UserFactory
from tests.db.helpers import at, iso, next_monday, set_hours

ROUNDS = 10

MORNINGS = [{"weekday": day, "startTime": "08:00", "endTime": "12:00"} for day in range(1, 6)]
AFTERNOONS = [{"weekday": day, "startTime": "13:00", "endTime": "15:00"} for day in range(1, 6)] + [
    {"weekday": day, "startTime": "15:00", "endTime": "18:00"} for day in range(1, 6)
]


def _together(calls: list[Callable[[], Any]]) -> list[Any]:
    """Run the calls at the same moment, each in its own thread (and connection)."""
    ready = threading.Barrier(len(calls))

    def run(call: Callable[[], Any]) -> Any:
        ready.wait(timeout=5)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))


def _stored_hours(engine: Engine, doctor_id: Any) -> set[tuple[int, str, str]]:
    with Session(engine) as session:
        rows = session.scalars(select(WorkingHours).where(WorkingHours.doctor_id == doctor_id))
        return {
            (row.weekday, row.start_time.strftime("%H:%M"), row.end_time.strftime("%H:%M"))
            for row in rows
        }


def _as_set(entries: list[dict[str, Any]]) -> set[tuple[int, str, str]]:
    return {(e["weekday"], e["startTime"], e["endTime"]) for e in entries}


def test_two_simultaneous_working_hours_puts_leave_one_complete_schedule(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    """Both replacements succeed one after the other; the result is one of the two schedules
    in full, never a mix of both and never a 500 (BR-08)."""
    for _ in range(ROUNDS):
        doctor = make_committed_user(Role.DOCTOR)
        clients: list[TestClient] = [client_as(make_committed_user(Role.STAFF)) for _ in range(2)]
        url = f"/api/v1/doctors/{doctor.id}/working-hours"

        responses = _together(
            [
                partial(clients[0].put, url, json={"entries": MORNINGS}),
                partial(clients[1].put, url, json={"entries": AFTERNOONS}),
            ]
        )

        assert [r.status_code for r in responses] == [200, 200]
        assert _stored_hours(db_engine, doctor.id) in (_as_set(MORNINGS), _as_set(AFTERNOONS))


@pytest.fixture
def monday(db_engine: Engine) -> date:
    return next_monday(db_engine)


def test_a_booking_and_an_absence_over_the_same_time_never_both_succeed(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine, monday: date
) -> None:
    """Either the booking wins (the absence is refused with ABSENCE_HAS_APPOINTMENTS) or the
    absence wins (the booking is refused with TIME_NOT_AVAILABLE); never both, never a 500."""
    for _ in range(ROUNDS):
        doctor = make_committed_user(Role.DOCTOR)
        set_hours(db_engine, doctor, (1, time(8), time(10)))
        patient_client = client_as(make_committed_user())
        doctor_client = client_as(doctor)
        starts_at = at(monday, 8)
        booking = {"doctorId": str(doctor.id), "startsAt": iso(starts_at), "reason": "CHECKUP"}
        absence = {"startsAt": iso(starts_at), "endsAt": iso(starts_at + timedelta(hours=1))}

        booked, blocked = _together(
            [
                partial(patient_client.post, "/api/v1/appointments", json=booking),
                partial(doctor_client.post, "/api/v1/absences", json=absence),
            ]
        )

        result = (
            booked.status_code,
            booked.json()["error"]["code"] if booked.status_code == 409 else None,
            blocked.status_code,
            blocked.json()["error"]["code"] if blocked.status_code == 409 else None,
        )
        assert result in {
            (201, None, 409, "ABSENCE_HAS_APPOINTMENTS"),
            (409, "TIME_NOT_AVAILABLE", 201, None),
        }
        with Session(db_engine) as session:
            appointments = session.scalars(
                select(Appointment).where(Appointment.doctor_id == doctor.id)
            ).all()
            absences = session.scalars(select(Absence).where(Absence.doctor_id == doctor.id)).all()
        assert len(appointments) + len(absences) == 1
