"""Time-limited admin access to appointment data (TBAC, BR-17, #55): the grant (A19), its effect on
A10 and A12, its expiry in `/auth/me` and in the audit log. Time is the database clock; tests move
a grant into the past instead of waiting."""

import uuid
from datetime import datetime, timedelta
from functools import partial

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from doctorholiday.models import AdminAccessGrant, AuditAction, AuditEvent, AuditOutcome, Role, User
from tests.db.conftest import ClientFactory, UserFactory
from tests.db.helpers import at, audit_events, book, next_monday, together

GRANT = "/api/v1/admin/appointment-access"


def grant(client: TestClient, purpose: str = "SUPPORT_REQUEST") -> Response:
    return client.post(GRANT, json={"purpose": purpose})


def shift_grant(engine: Engine, grant_id: object, minutes: int) -> None:
    """Move the grant `minutes` into the past, as if that much time had passed."""
    with Session(engine) as session, session.begin():
        session.execute(
            update(AdminAccessGrant)
            .where(AdminAccessGrant.id == grant_id)
            .values(
                created_at=AdminAccessGrant.created_at - timedelta(minutes=minutes),
                expires_at=AdminAccessGrant.expires_at - timedelta(minutes=minutes),
            )
        )


def grant_row(engine: Engine, grant_id: object) -> AdminAccessGrant:
    with Session(engine) as session:
        return session.get_one(AdminAccessGrant, grant_id)


def grants_of(engine: Engine, admin: User) -> list[AdminAccessGrant]:
    with Session(engine) as session:
        return list(
            session.scalars(select(AdminAccessGrant).where(AdminAccessGrant.admin_id == admin.id))
        )


def target(grant_id: object) -> str:
    return f"admin_access_grant:{grant_id}"


@pytest.fixture
def admin(make_committed_user: UserFactory) -> User:
    return make_committed_user(Role.ADMIN)


@pytest.fixture
def admin_client(client_as: ClientFactory, admin: User) -> TestClient:
    return client_as(admin)


def test_admin_gets_a_30_minute_grant(
    admin_client: TestClient, admin: User, db_engine: Engine
) -> None:
    response = grant(admin_client, "INCIDENT_RESPONSE")

    assert response.status_code == 201
    body = response.json()
    assert body["purpose"] == "INCIDENT_RESPONSE"
    created, expires = (datetime.fromisoformat(body[key]) for key in ("createdAt", "expiresAt"))
    assert expires - created == timedelta(minutes=30)
    assert grant_row(db_engine, body["id"]).admin_id == admin.id
    [event] = audit_events(db_engine, AuditAction.APPOINTMENT_ACCESS_GRANTED, target(body["id"]))
    assert event.outcome is AuditOutcome.SUCCESS
    assert event.actor_id == admin.id
    assert event.details == {"purpose": "INCIDENT_RESPONSE"}


def test_a10_and_a12_need_an_active_grant(
    admin_client: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    doctor = make_committed_user(Role.DOCTOR)
    monday = next_monday(db_engine)
    first, second = (
        book(db_engine, doctor, make_committed_user(), at(monday, hour)) for hour in (8, 9)
    )

    def denied(response: Response) -> bool:
        return response.status_code == 403 and response.json()["error"]["code"] == (
            "ACCESS_GRANT_REQUIRED"
        )

    assert denied(admin_client.get("/api/v1/appointments"))
    assert denied(admin_client.post(f"/api/v1/appointments/{first.id}/cancel"))

    granted = grant(admin_client).json()
    assert admin_client.get("/api/v1/appointments").status_code == 200
    assert admin_client.post(f"/api/v1/appointments/{first.id}/cancel").status_code == 200

    shift_grant(db_engine, granted["id"], 30)
    assert denied(admin_client.get("/api/v1/appointments"))
    assert denied(admin_client.post(f"/api/v1/appointments/{second.id}/cancel"))


def test_a_second_grant_while_active_is_409(
    admin_client: TestClient, admin: User, db_engine: Engine
) -> None:
    assert grant(admin_client).status_code == 201

    response = grant(admin_client, "AUDIT")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ACCESS_GRANT_ACTIVE"
    assert len(grants_of(db_engine, admin)) == 1
    with Session(db_engine) as session:
        failures = session.scalars(
            select(AuditEvent).where(
                AuditEvent.actor_id == admin.id,
                AuditEvent.action == AuditAction.APPOINTMENT_ACCESS_GRANTED,
                AuditEvent.outcome == AuditOutcome.FAILURE,
            )
        ).all()
    assert [event.details for event in failures] == [{"reason": "ACCESS_GRANT_ACTIVE"}]


def test_a_new_grant_right_after_expiry_works(
    admin_client: TestClient, admin: User, db_engine: Engine
) -> None:
    old = grant(admin_client).json()
    shift_grant(db_engine, old["id"], 30)

    assert grant(admin_client).status_code == 201
    assert len(audit_events(db_engine, AuditAction.APPOINTMENT_ACCESS_EXPIRED, target(old["id"])))
    assert len(grants_of(db_engine, admin)) == 2


def test_concurrent_grants_of_one_admin_give_one_grant(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    for _ in range(10):
        admin = make_committed_user(Role.ADMIN)
        clients = [client_as(admin), client_as(admin)]

        responses = together([partial(grant, client) for client in clients])

        assert sorted(response.status_code for response in responses) == [201, 409]
        assert len(grants_of(db_engine, admin)) == 1


def test_me_shows_the_expiry_of_the_active_grant(
    admin_client: TestClient,
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    db_engine: Engine,
) -> None:
    def until(client: TestClient) -> str | None:
        response = client.get("/api/v1/auth/me")
        assert response.status_code == 200
        return response.json().get("appointmentAccessUntil")

    assert until(admin_client) is None
    granted = grant(admin_client).json()
    assert until(admin_client) == granted["expiresAt"]
    assert until(client_as(make_committed_user(Role.STAFF))) is None
    shift_grant(db_engine, granted["id"], 30)
    assert until(admin_client) is None


def test_expiry_is_audited_exactly_once(
    admin_client: TestClient,
    admin: User,
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    db_engine: Engine,
) -> None:
    granted = grant(admin_client).json()
    shift_grant(db_engine, granted["id"], 30)
    others = [client_as(make_committed_user(role)) for role in (Role.PATIENT, Role.STAFF)]

    together([partial(client.get, "/api/v1/auth/me") for client in others])
    others[0].get("/api/v1/auth/me")

    [event] = audit_events(db_engine, AuditAction.APPOINTMENT_ACCESS_EXPIRED, target(granted["id"]))
    row = grant_row(db_engine, granted["id"])
    assert event.outcome is AuditOutcome.SUCCESS
    assert event.actor_id == admin.id
    assert event.ip is None
    assert datetime.fromisoformat(event.details["expiresAt"]) == row.expires_at
    assert row.expiry_logged_at is not None


def test_a_deactivated_admin_cannot_create_a_grant(
    admin_client: TestClient, admin: User, db_engine: Engine
) -> None:
    with Session(db_engine) as session, session.begin():
        session.execute(update(User).where(User.id == admin.id).values(is_active=False))

    response = grant(admin_client)

    assert response.status_code in {401, 403}
    assert grants_of(db_engine, admin) == []


@pytest.mark.parametrize(
    "body", [{"purpose": "OTHER"}, {}, {"purpose": "AUDIT", "x": uuid.uuid4().hex}]
)
def test_purpose_must_be_known(
    admin_client: TestClient, admin: User, db_engine: Engine, body: dict[str, str]
) -> None:
    assert admin_client.post(GRANT, json=body).status_code == 422
    assert grants_of(db_engine, admin) == []
