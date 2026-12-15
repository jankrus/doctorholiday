"""Invitations of practice members (#55, BR-14): an admin creates one (A16), the invited person
accepts it (A02). Against a real database; every response is checked against openapi.yaml."""

import re
import uuid
from datetime import datetime, timedelta
from functools import partial
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from doctorholiday.auth.sessions import hash_token
from doctorholiday.models import AuditAction, AuditEvent, AuditOutcome, Invitation, Role, User
from tests.db.conftest import ClientFactory, UserFactory
from tests.db.helpers import audit_events, together

TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")


def new_email(prefix: str = "invited") -> str:
    return f"{prefix}-{uuid.uuid4().hex}@example.com"


def invite(
    client: TestClient, email: str | None = None, role: str = "DOCTOR", **extra: Any
) -> Response:
    body = {"email": email or new_email(), "role": role, "displayName": "Dr. Test", **extra}
    return client.post("/api/v1/users/invitations", json=body)


def invitation_row(engine: Engine, invitation_id: object) -> Invitation:
    with Session(engine) as session:
        return session.get_one(Invitation, invitation_id)


def invitations_for(engine: Engine, email: str) -> list[Invitation]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(Invitation).where(Invitation.email == email).order_by(Invitation.created_at)
            )
        )


def events_of(engine: Engine, actor: User, action: AuditAction) -> list[AuditEvent]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(AuditEvent)
                .where(AuditEvent.actor_id == actor.id, AuditEvent.action == action)
                .order_by(AuditEvent.timestamp, AuditEvent.id)
            )
        )


def error_code(response: Response) -> str:
    return response.json()["error"]["code"]


@pytest.fixture
def admin(make_committed_user: UserFactory) -> User:
    return make_committed_user(Role.ADMIN)


@pytest.fixture
def admin_client(client_as: ClientFactory, admin: User) -> TestClient:
    return client_as(admin)


# ---------- Create an invitation (A16) ----------


def test_admin_invites_and_gets_the_token_once(admin_client: TestClient, db_engine: Engine) -> None:
    email = new_email()

    response = invite(admin_client, email)

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == email
    assert body["role"] == "DOCTOR"
    assert TOKEN.fullmatch(body["token"])
    assert "no-store" in response.headers["cache-control"]
    row = invitation_row(db_engine, body["id"])
    assert row.token_hash == hash_token(body["token"])
    assert row.expires_at - row.created_at == timedelta(hours=72)
    assert datetime.fromisoformat(body["expiresAt"]) == row.expires_at
    assert row.display_name == "Dr. Test"
    assert row.accepted_at is None
    assert row.revoked_at is None
    stored = " ".join(str(getattr(row, column.name)) for column in Invitation.__table__.columns)
    assert body["token"] not in stored


def test_invitation_is_audited_without_token_or_email(
    admin_client: TestClient, admin: User, db_engine: Engine
) -> None:
    email = new_email()
    body = invite(admin_client, email).json()

    [event] = audit_events(db_engine, AuditAction.INVITATION_CREATED, f"invitation:{body['id']}")

    assert event.outcome is AuditOutcome.SUCCESS
    assert event.actor_id == admin.id
    assert event.details == {"role": "DOCTOR", "replaced": 0}
    assert body["token"] not in str(event.details)
    assert email not in f"{event.details} {event.target}"


@pytest.mark.parametrize("taken_by", ["patient", "deactivated-staff", "upper-case"])
def test_an_email_with_an_account_is_409(
    admin_client: TestClient,
    admin: User,
    make_committed_user: UserFactory,
    db_engine: Engine,
    taken_by: str,
) -> None:
    existing = make_committed_user(Role.STAFF if taken_by == "deactivated-staff" else Role.PATIENT)
    if taken_by == "deactivated-staff":
        with Session(db_engine) as session, session.begin():
            session.execute(update(User).where(User.id == existing.id).values(is_active=False))
    email = existing.email.upper() if taken_by == "upper-case" else existing.email

    response = invite(admin_client, email, role="STAFF")

    assert response.status_code == 409
    assert error_code(response) == "CONFLICT"
    assert invitations_for(db_engine, existing.email) == []
    [event] = events_of(db_engine, admin, AuditAction.INVITATION_CREATED)
    assert event.outcome is AuditOutcome.FAILURE
    assert event.details == {"reason": "EMAIL_TAKEN"}


def test_a_new_invitation_replaces_the_open_one(
    admin_client: TestClient, db_engine: Engine
) -> None:
    email = new_email()
    first = invite(admin_client, email)
    second = invite(admin_client, email.upper(), role="STAFF")

    assert (first.status_code, second.status_code) == (201, 201)
    old, new = invitations_for(db_engine, email)
    assert str(old.id) == first.json()["id"]
    assert old.revoked_at is not None
    assert new.revoked_at is None
    assert new.role is Role.STAFF
    [event] = audit_events(
        db_engine, AuditAction.INVITATION_CREATED, f"invitation:{second.json()['id']}"
    )
    assert event.details == {"role": "STAFF", "replaced": 1}


@pytest.mark.parametrize("role", ["PATIENT", "doctor", None])
def test_role_must_be_a_practice_role(
    admin_client: TestClient, db_engine: Engine, role: str | None
) -> None:
    email = new_email()
    body: dict[str, Any] = {"email": email, "displayName": "Dr. Test"}
    if role is not None:
        body["role"] = role

    response = admin_client.post("/api/v1/users/invitations", json=body)

    assert response.status_code == 422
    assert invitations_for(db_engine, email) == []


def test_concurrent_invitations_to_one_email_leave_one_open(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    clients = [client_as(make_committed_user(Role.ADMIN)) for _ in range(2)]
    for _ in range(10):
        email = new_email()

        responses = together([partial(invite, client, email) for client in clients])

        statuses = {response.status_code for response in responses}
        assert statuses <= {201, 409}
        assert 201 in statuses
        open_ones = [
            row
            for row in invitations_for(db_engine, email)
            if row.revoked_at is None and row.accepted_at is None
        ]
        assert len(open_ones) == 1
