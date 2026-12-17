"""Invitations of practice members (#55, BR-14): an admin creates one (A16), the invited person
accepts it (A02). Against a real database; every response is checked against openapi.yaml."""

import logging
import random
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, literal, select, text, update
from sqlalchemy.orm import Session

from doctorholiday.api import auth as auth_api
from doctorholiday.auth.sessions import hash_token, new_token
from doctorholiday.models import (
    AuditAction,
    AuditEvent,
    AuditOutcome,
    Invitation,
    RateLimitScope,
    Role,
    SessionState,
    User,
)
from doctorholiday.repositories import invitations
from doctorholiday.repositories.users import create_user
from tests import contract
from tests.db.conftest import DUMMY_PASSWORD_HASH, ClientFactory, UserFactory
from tests.db.helpers import audit_events, together
from tests.db.test_auth import (  # noqa: F401 - fixture: logins keep their role
    assert_rate_limited,
    bootstrapped_admin,
    counter_row,
    move_counter_back,
)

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


# ---------- Accept an invitation (A02) ----------

PASSWORD = "correct horse battery staple"
ACCEPT = "/api/v1/auth/invitations/accept"
LOCKOUT = timedelta(minutes=15)
INVALID = {"code": "INVALID_INVITATION", "message": "This invitation is invalid or has expired."}


@pytest.fixture
def ip() -> str:
    """The client IP of this test's guests, so the IP limit of one test never affects another."""
    return f"10.{random.randrange(256)}.{random.randrange(256)}.{random.randrange(1, 255)}"  # noqa: S311


@pytest.fixture
def new_client(api_app: FastAPI, ip: str) -> Iterator[Callable[[], TestClient]]:
    """Clients without a session, all from `ip`."""
    with ExitStack() as stack:
        yield lambda: contract.install(
            stack.enter_context(
                TestClient(api_app, base_url="https://testserver", client=(ip, 50000))
            )
        )


@pytest.fixture
def guest(new_client: Callable[[], TestClient]) -> TestClient:
    return new_client()


def accept(client: TestClient, token: str, password: str = PASSWORD, **extra: Any) -> Response:
    return client.post(ACCEPT, json={"token": token, "password": password, **extra})


def invited(admin_client: TestClient, role: str = "DOCTOR") -> dict[str, Any]:
    response = invite(admin_client, role=role)
    assert response.status_code == 201, response.json()
    return response.json()


def shift_invitation(engine: Engine, invitation_id: object, by: timedelta) -> None:
    with Session(engine) as session, session.begin():
        session.execute(
            update(Invitation)
            .where(Invitation.id == invitation_id)
            .values(created_at=Invitation.created_at - by, expires_at=Invitation.expires_at - by)
        )


def set_user(engine: Engine, user: User, **values: object) -> None:
    with Session(engine) as session, session.begin():
        session.execute(update(User).where(User.id == user.id).values(**values))


def account(engine: Engine, email: str) -> User | None:
    with Session(engine) as session:
        return session.scalars(select(User).where(User.email == email)).one_or_none()


def acceptance_events(engine: Engine, invitation_id: object) -> list[AuditEvent]:
    return audit_events(engine, AuditAction.INVITATION_ACCEPTED, f"invitation:{invitation_id}")


def test_a_token_works_exactly_once(
    admin_client: TestClient, guest: TestClient, db_engine: Engine
) -> None:
    invitation = invited(admin_client)

    first = accept(guest, invitation["token"])

    assert first.status_code == 201
    assert first.content == b""
    assert "set-cookie" not in first.headers
    user = account(db_engine, invitation["email"])
    assert user is not None
    assert (user.role, user.display_name) == (Role.DOCTOR, "Dr. Test")
    row = invitation_row(db_engine, invitation["id"])
    assert row.accepted_at is not None
    assert row.user_id == user.id
    [event] = audit_events(db_engine, AuditAction.INVITATION_ACCEPTED, f"user:{user.id}")
    assert event.outcome is AuditOutcome.SUCCESS
    assert event.actor_id == user.id
    assert event.details == {"invitationId": invitation["id"], "role": "DOCTOR"}

    second = accept(guest, invitation["token"])

    assert second.status_code == 400
    assert second.json()["error"]["code"] == "INVALID_INVITATION"


def test_a_token_fails_after_72_hours(
    admin_client: TestClient, guest: TestClient, db_engine: Engine
) -> None:
    almost, expired = invited(admin_client), invited(admin_client)
    shift_invitation(db_engine, almost["id"], timedelta(hours=71, minutes=59))
    shift_invitation(db_engine, expired["id"], timedelta(hours=72))

    assert accept(guest, expired["token"]).status_code == 400
    assert accept(guest, almost["token"]).status_code == 201


@pytest.mark.parametrize("role", ["ADMIN", "PATIENT", "DOCTOR"])
def test_a_role_in_the_body_is_rejected(
    admin_client: TestClient, guest: TestClient, db_engine: Engine, role: str
) -> None:
    invitation = invited(admin_client, role="STAFF")

    response = accept(guest, invitation["token"], role=role)

    assert response.status_code == 422
    assert invitation_row(db_engine, invitation["id"]).accepted_at is None
    assert account(db_engine, invitation["email"]) is None


def test_every_invalid_token_gets_the_same_answer(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    guest: TestClient,
    db_engine: Engine,
    ip: str,
) -> None:
    admin, demoted, deactivated = (make_committed_user(Role.ADMIN) for _ in range(3))
    used = invited(client_as(admin))
    assert accept(guest, used["token"]).status_code == 201
    revoked = invited(client_as(admin))
    invite(client_as(admin), revoked["email"])
    expired = invited(client_as(admin))
    shift_invitation(db_engine, expired["id"], timedelta(hours=72))
    of_demoted = invited(client_as(demoted))
    set_user(db_engine, demoted, role=Role.STAFF)
    of_deactivated = invited(client_as(deactivated))
    set_user(db_engine, deactivated, is_active=False)
    cases = {
        "UNKNOWN": (None, new_token()),
        "USED": (used["id"], used["token"]),
        "REVOKED": (revoked["id"], revoked["token"]),
        "EXPIRED": (expired["id"], expired["token"]),
        "INVITER_INACTIVE": (of_demoted["id"], of_demoted["token"]),
        "INVITER_GONE": (of_deactivated["id"], of_deactivated["token"]),
    }

    for reason, (invitation_id, token) in cases.items():
        response = accept(guest, token)

        assert response.status_code == 400, reason
        assert {k: v for k, v in response.json()["error"].items() if k != "requestId"} == INVALID
        if invitation_id is not None:
            expected = "INVITER_INACTIVE" if reason == "INVITER_GONE" else reason
            [*_, event] = acceptance_events(db_engine, invitation_id)
            assert event.outcome is AuditOutcome.FAILURE
            assert event.details == {"reason": expected}
    with Session(db_engine) as session:
        unknown = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == AuditAction.INVITATION_ACCEPTED,
                AuditEvent.target.is_(None),
                AuditEvent.ip == ip,
            )
        ).all()
    assert [event.details for event in unknown] == [{"reason": "UNKNOWN"}]


def test_an_email_taken_meanwhile_is_409_and_keeps_the_invitation(
    admin_client: TestClient, guest: TestClient, db_engine: Engine
) -> None:
    invitation = invited(admin_client)
    with Session(db_engine) as session, session.begin():
        create_user(
            session,
            email=invitation["email"],
            display_name=None,
            role=Role.PATIENT,
            password_hash=DUMMY_PASSWORD_HASH,
        )

    response = accept(guest, invitation["token"])

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"
    assert invitation_row(db_engine, invitation["id"]).accepted_at is None
    [event] = acceptance_events(db_engine, invitation["id"])
    assert event.details == {"reason": "EMAIL_TAKEN"}


def test_a_taken_email_is_409_without_hashing_the_password(
    admin_client: TestClient, guest: TestClient, db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 409 is not counted (#77), so it must not cost an Argon2id hash: else one valid token for
    a taken e-mail would buy unlimited hashes for 72 hours."""
    invitation = invited(admin_client)
    with Session(db_engine) as session, session.begin():
        create_user(
            session,
            email=invitation["email"],
            display_name=None,
            role=Role.PATIENT,
            password_hash=DUMMY_PASSWORD_HASH,
        )
    hashed: list[object] = []
    monkeypatch.setattr(auth_api, "hash_password", lambda password: hashed.append(password))

    for _ in range(3):
        assert accept(guest, invitation["token"]).status_code == 409

    assert hashed == []


def test_the_validity_is_72_hours_across_a_daylight_saving_change(db_engine: Engine) -> None:
    """`invitations_expiry_check` (V002) wants exactly 72 hours, whatever the session time zone:
    '3 days' would be 71 hours across the change to summer time in Berlin (28 March 2027)."""
    start = datetime(2027, 3, 26, 12, tzinfo=UTC)
    with Session(db_engine) as session, session.begin():
        session.execute(text("SET LOCAL timezone TO 'Europe/Berlin'"))
        end = session.scalars(select(literal(start) + invitations.INVITATION_VALIDITY)).one()

    assert end - start == timedelta(hours=72)


def test_a_common_password_is_422(
    admin_client: TestClient, guest: TestClient, db_engine: Engine
) -> None:
    invitation = invited(admin_client)

    response = accept(guest, invitation["token"], f"{invitation['email'].upper()} is mine")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PASSWORD_TOO_COMMON"
    assert invitation_row(db_engine, invitation["id"]).accepted_at is None


@pytest.mark.parametrize("state", list(SessionState))
def test_with_a_session_it_is_403(
    admin_client: TestClient,
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    db_engine: Engine,
    state: SessionState,
) -> None:
    invitation = invited(admin_client)

    response = accept(client_as(make_committed_user(Role.PATIENT), state), invitation["token"])

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert invitation_row(db_engine, invitation["id"]).accepted_at is None


@pytest.mark.usefixtures("bootstrapped_admin")
def test_the_new_account_must_enrol_mfa(admin_client: TestClient, guest: TestClient) -> None:
    invitation = invited(admin_client, role="STAFF")
    assert accept(guest, invitation["token"]).status_code == 201

    response = guest.post(
        "/api/v1/auth/login", json={"email": invitation["email"], "password": PASSWORD}
    )

    assert response.status_code == 200
    assert response.json() == {"state": "MFA_ENROLLMENT_REQUIRED"}


def test_concurrent_accepts_create_one_account(
    admin_client: TestClient, api_app: FastAPI, db_engine: Engine
) -> None:
    # Two IPs, so the per-IP rate-limit row does not already serialise the two requests: only
    # the lock on the invitation does.
    with ExitStack() as stack:
        clients = [
            contract.install(
                stack.enter_context(
                    TestClient(api_app, base_url="https://testserver", client=(f"10.254.{n}.1", 1))
                )
            )
            for n in range(2)
        ]
        _accept_concurrently(clients, admin_client, db_engine)


def _accept_concurrently(
    clients: list[TestClient], admin_client: TestClient, db_engine: Engine
) -> None:
    for _ in range(10):
        invitation = invited(admin_client)

        responses = together([partial(accept, client, invitation["token"]) for client in clients])

        assert sorted(response.status_code for response in responses) == [201, 400]
        assert account(db_engine, invitation["email"]) is not None


def test_no_token_or_password_in_audit_or_logs(
    admin_client: TestClient,
    guest: TestClient,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    invitation = invited(admin_client)
    wrong = new_token()
    with caplog.at_level(logging.DEBUG):
        accept(guest, wrong)
        accept(guest, invitation["token"])

    with Session(db_engine) as session:
        events = session.scalars(
            select(AuditEvent).where(AuditEvent.action == AuditAction.INVITATION_ACCEPTED)
        ).all()
    recorded = caplog.text + " ".join(f"{event.details} {event.target}" for event in events)
    for secret in (invitation["token"], wrong, PASSWORD):
        assert secret not in recorded


# ---------- Rate limit of the acceptance (#77, BR-03) ----------


def test_eleventh_failure_is_429_with_retry_after(
    admin_client: TestClient, guest: TestClient, db_engine: Engine, ip: str
) -> None:
    invitation = invited(admin_client)
    for _ in range(10):
        assert accept(guest, new_token()).status_code == 400

    assert_rate_limited(accept(guest, new_token()), LOCKOUT)
    assert_rate_limited(accept(guest, invitation["token"]), LOCKOUT)
    assert invitation_row(db_engine, invitation["id"]).accepted_at is None
    with Session(db_engine) as session:
        limited = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == AuditAction.INVITATION_ACCEPTED,
                AuditEvent.ip == ip,
                AuditEvent.details["reason"].astext == "RATE_LIMITED",
            )
        ).all()
    assert len(limited) == 2


def test_another_ip_is_not_affected(
    admin_client: TestClient, guest: TestClient, api_app: FastAPI
) -> None:
    invitation = invited(admin_client)
    for _ in range(11):
        accept(guest, new_token())

    with TestClient(api_app, base_url="https://testserver", client=("10.255.0.1", 1)) as other:
        assert accept(other, invitation["token"]).status_code == 201


def test_the_lockout_ends(
    admin_client: TestClient, guest: TestClient, db_engine: Engine, ip: str
) -> None:
    invitation = invited(admin_client)
    for _ in range(11):
        accept(guest, new_token())

    move_counter_back(db_engine, ip, LOCKOUT, RateLimitScope.INVITATION_ACCEPTANCE_IP)

    assert accept(guest, invitation["token"]).status_code == 201


def test_409_and_422_do_not_count(
    admin_client: TestClient, guest: TestClient, db_engine: Engine, ip: str
) -> None:
    taken = invited(admin_client)
    with Session(db_engine) as session, session.begin():
        create_user(
            session,
            email=taken["email"],
            display_name=None,
            role=Role.PATIENT,
            password_hash=DUMMY_PASSWORD_HASH,
        )
    common = invited(admin_client)
    for _ in range(5):
        assert accept(guest, taken["token"]).status_code == 409
        assert accept(guest, common["token"], f"{common['email']} is mine").status_code == 422

    counter = counter_row(db_engine, ip, RateLimitScope.INVITATION_ACCEPTANCE_IP)
    assert counter is not None
    assert counter.attempts == 0
    assert accept(guest, common["token"]).status_code == 201


def test_a_malformed_token_is_422_and_does_not_count(
    guest: TestClient, db_engine: Engine, ip: str
) -> None:
    response = accept(guest, new_token()[:42])

    assert response.status_code == 422
    assert counter_row(db_engine, ip, RateLimitScope.INVITATION_ACCEPTANCE_IP) is None


def test_accepting_while_the_email_is_invited_again_never_deadlocks(
    admin_client: TestClient, guest: TestClient, db_engine: Engine, ip: str
) -> None:
    """Acceptance locks the inviter, then the invitation, like a new invitation (the admins, then
    the e-mail's invitations): either the account wins and the new invitation is `409`, or the
    new invitation wins and the old token is `400`; never a deadlock (`500`). Every `400` counts
    against the IP limit, so each round starts after the lockout window."""
    for _ in range(20):
        move_counter_back(db_engine, ip, LOCKOUT, RateLimitScope.INVITATION_ACCEPTANCE_IP)
        invitation = invited(admin_client)

        accepted, again = together(
            [
                partial(accept, guest, invitation["token"]),
                partial(invite, admin_client, invitation["email"]),
            ]
        )

        assert (accepted.status_code, again.status_code) in {(201, 409), (400, 201)}


@pytest.mark.parametrize("how", ["demoted-and-promoted", "deactivated-and-reactivated"])
def test_an_invitation_stays_void_when_its_admin_comes_back(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    guest: TestClient,
    db_engine: Engine,
    how: str,
) -> None:
    """Demoting or deactivating an admin revokes their open invitations for good: one made while
    the account was compromised does not work again after the admin is reinstated (BR-14)."""
    inviter, other = make_committed_user(Role.ADMIN), make_committed_user(Role.ADMIN)
    invitation = invited(client_as(inviter), role="ADMIN")
    manager = client_as(other)
    if how == "demoted-and-promoted":
        steps = [("patch", "role", {"role": "STAFF"}), ("patch", "role", {"role": "ADMIN"})]
    else:
        steps = [("post", "deactivate", None), ("post", "reactivate", None)]
    for method, action, body in steps:
        response = manager.request(
            method.upper(), f"/api/v1/users/{inviter.id}/{action}", json=body
        )
        assert response.status_code == 200, response.json()

    assert accept(guest, invitation["token"]).status_code == 400
    assert invitation_row(db_engine, invitation["id"]).revoked_at is not None
    [*_, event] = acceptance_events(db_engine, invitation["id"])
    assert event.details == {"reason": "REVOKED"}
