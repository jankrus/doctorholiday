"""PUT /api/v1/settings (A20) and `setupRequired` of GET /auth/me (BR-18) against a database, #175.

Who may call it at all is also part of the role matrix in `test_permissions.py`; reading the
settings (A26) is tested in `test_directory.py`.
"""

from collections.abc import Iterator
from datetime import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from doctorholiday.models import AuditAction, AuditEvent, PracticeSettings, Role, User
from tests.db.conftest import ClientFactory, UserFactory
from tests.db.helpers import at, iso, next_monday, set_hours

URL = "/api/v1/settings"
VALID = {
    "practiceName": "Praxis am Markt",
    "cancellationDeadlineHours": 12,
    "appointmentMinutes": 30,
}
COLUMNS = ("practice_name", "cancellation_deadline_hours", "appointment_minutes", "updated_by_id")


@pytest.fixture(autouse=True)
def restore_settings(db_engine: Engine) -> Iterator[None]:
    """The settings are one row for the whole database: every test gets it back as it was."""
    with Session(db_engine) as session:
        row = session.get_one(PracticeSettings, 1)
        saved = {name: getattr(row, name) for name in COLUMNS}
    yield
    with Session(db_engine) as session, session.begin():
        session.execute(update(PracticeSettings).where(PracticeSettings.id == 1).values(**saved))


def _set_updated_by(engine: Engine, user: User | None) -> None:
    """`None` is "the practice setup is pending" (nobody saved the settings yet)."""
    with Session(engine) as session, session.begin():
        session.execute(
            update(PracticeSettings)
            .where(PracticeSettings.id == 1)
            .values(updated_by_id=None if user is None else user.id)
        )


def _settings_row(engine: Engine) -> dict[str, Any]:
    with Session(engine) as session:
        row = session.get_one(PracticeSettings, 1)
        return {name: getattr(row, name) for name in COLUMNS}


@pytest.fixture
def admin_client(client_as: ClientFactory, make_committed_user: UserFactory) -> TestClient:
    return client_as(make_committed_user(Role.ADMIN))


def test_the_admin_saves_the_settings_and_every_role_reads_them(
    admin_client: TestClient, client_as: ClientFactory, make_committed_user: UserFactory
) -> None:
    response = admin_client.put(URL, json=VALID)

    assert response.status_code == 200
    body = response.json()
    assert {key: body[key] for key in VALID} == VALID
    assert body["updatedAt"]
    assert response.headers["Cache-Control"] == "no-store"
    for role in Role:
        read = client_as(make_committed_user(role)).get(URL)
        assert {key: read.json()[key] for key in VALID} == VALID


def test_a_second_save_replaces_the_first(admin_client: TestClient) -> None:
    admin_client.put(URL, json=VALID)

    second = {
        "practiceName": "Praxis Nord",
        "cancellationDeadlineHours": 0,
        "appointmentMinutes": 5,
    }
    assert admin_client.put(URL, json=second).status_code == 200

    assert {key: admin_client.get(URL).json()[key] for key in second} == second


@pytest.mark.parametrize("role", [Role.PATIENT, Role.STAFF, Role.DOCTOR])
def test_every_other_role_is_refused_and_nothing_changes(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine, role: Role
) -> None:
    before = _settings_row(db_engine)

    response = client_as(make_committed_user(role)).put(URL, json=VALID)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert _settings_row(db_engine) == before


def test_a_session_is_required(client_as: ClientFactory) -> None:
    assert client_as(None).put(URL, json=VALID).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"practiceName": "Praxis"},
        {**VALID, "role": "ADMIN"},
        {**VALID, "practiceName": ""},
        {**VALID, "practiceName": "   "},
        {**VALID, "practiceName": "x" * 101},
        {**VALID, "practiceName": "<b>Praxis</b>"},
        {**VALID, "practiceName": "Praxis\nzwei"},
        {**VALID, "cancellationDeadlineHours": -1},
        {**VALID, "cancellationDeadlineHours": 169},
        {**VALID, "cancellationDeadlineHours": 1.5},
        {**VALID, "appointmentMinutes": 4},
        {**VALID, "appointmentMinutes": 241},
        {**VALID, "appointmentMinutes": None},
    ],
)
def test_an_invalid_body_is_rejected_and_nothing_changes(
    admin_client: TestClient, db_engine: Engine, body: dict[str, Any]
) -> None:
    before = _settings_row(db_engine)

    response = admin_client.put(URL, json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert _settings_row(db_engine) == before


def test_the_practice_name_is_trimmed(admin_client: TestClient) -> None:
    response = admin_client.put(URL, json={**VALID, "practiceName": "  Praxis am Markt  "})

    assert response.status_code == 200
    assert response.json()["practiceName"] == "Praxis am Markt"


def test_setup_is_required_for_the_admin_until_the_first_save(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    admin = make_committed_user(Role.ADMIN)
    _set_updated_by(db_engine, None)
    client = client_as(admin)

    assert client.get("/api/v1/auth/me").json()["setupRequired"] is True

    assert client.put(URL, json=VALID).status_code == 200

    assert "setupRequired" not in client.get("/api/v1/auth/me").json()
    # a later save keeps it that way
    assert client.put(URL, json={**VALID, "appointmentMinutes": 20}).status_code == 200
    assert "setupRequired" not in client.get("/api/v1/auth/me").json()


@pytest.mark.parametrize("role", [Role.PATIENT, Role.STAFF, Role.DOCTOR])
def test_setup_is_never_shown_to_another_role(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine, role: Role
) -> None:
    _set_updated_by(db_engine, None)

    body = client_as(make_committed_user(role)).get("/api/v1/auth/me").json()

    assert "setupRequired" not in body


def test_any_admin_completes_the_setup_for_all(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    first, second = make_committed_user(Role.ADMIN), make_committed_user(Role.ADMIN)
    _set_updated_by(db_engine, None)

    assert client_as(first).put(URL, json=VALID).status_code == 200

    assert "setupRequired" not in client_as(second).get("/api/v1/auth/me").json()
    assert _settings_row(db_engine)["updated_by_id"] == first.id


def test_every_save_is_audited_without_the_values(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    admin = make_committed_user(Role.ADMIN)
    _set_updated_by(db_engine, None)
    client = client_as(admin)

    client.put(URL, json=VALID)
    client.put(URL, json={**VALID, "practiceName": "Geheimer Name"})

    with Session(db_engine) as session:
        events = list(
            session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.action == AuditAction.SETTINGS_UPDATED,
                    AuditEvent.actor_id == admin.id,
                )
                .order_by(AuditEvent.timestamp, AuditEvent.id)
            )
        )
    assert [event.details for event in events] == [{"firstSetup": True}, {"firstSetup": False}]
    assert all(event.outcome.value == "SUCCESS" and event.target is None for event in events)
    assert "Geheimer Name" not in str([event.details for event in events])


def test_a_refused_request_is_not_audited_as_an_update(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)

    client_as(patient).put(URL, json=VALID)

    with Session(db_engine) as session:
        assert (
            session.scalar(
                select(AuditEvent).where(
                    AuditEvent.action == AuditAction.SETTINGS_UPDATED,
                    AuditEvent.actor_id == patient.id,
                )
            )
            is None
        )


def test_the_new_appointment_length_decides_which_times_are_offered(
    admin_client: TestClient,
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    db_engine: Engine,
) -> None:
    doctor = make_committed_user(Role.DOCTOR)
    monday = next_monday(db_engine)
    set_hours(db_engine, doctor, (1, time(9, 0), time(11, 0)))
    patient = client_as(make_committed_user())
    window = {"from": iso(at(monday, 0)), "to": iso(at(monday, 23, 59)), "doctorId": str(doctor.id)}

    def offered() -> list[str]:
        items = patient.get("/api/v1/availability", params=window).json()["items"]
        return [item["startsAt"] for item in items]

    admin_client.put(URL, json={**VALID, "appointmentMinutes": 30})
    thirty = offered()
    admin_client.put(URL, json={**VALID, "appointmentMinutes": 60})
    sixty = offered()

    assert len(thirty) == 4
    assert len(sixty) == 2
