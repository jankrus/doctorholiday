"""Reading the audit log (A21, #20): ADMIN only, filters, paging, newest first, no details.

Who may call it at all is the role matrix in `test_permissions.py`. That the events themselves are
written is tested next to each action (login, booking, ...).
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from doctorholiday.models import AuditAction, AuditEvent, AuditOutcome, Role, User
from tests.db.conftest import ClientFactory, UserFactory

URL = "/api/v1/audit-events"
BASE = datetime(2031, 3, 3, 12, 0, tzinfo=UTC)


def _insert(
    engine: Engine,
    actor: User | None,
    action: AuditAction,
    outcome: AuditOutcome,
    when: datetime,
    *,
    ip: str | None = None,
    details: dict[str, str] | None = None,
) -> uuid.UUID:
    event = AuditEvent(
        actor_id=actor.id if actor else None,
        action=action,
        outcome=outcome,
        timestamp=when,
        ip=ip,
        target=f"user:{actor.id}" if actor else None,
        details=details,
    )
    with Session(engine) as session, session.begin():
        session.add(event)
        session.flush()
        return event.id


@pytest.fixture
def actor(make_committed_user: UserFactory) -> User:
    """A fresh actor per test, so a filter by actor sees only this test's events."""
    return make_committed_user(Role.PATIENT)


@pytest.fixture
def events(db_engine: Engine, actor: User) -> list[uuid.UUID]:
    # Oldest first: success, failure, logout, an anonymous failed login.
    return [
        _insert(db_engine, actor, AuditAction.LOGIN, AuditOutcome.SUCCESS, BASE, ip="203.0.113.7"),
        _insert(
            db_engine,
            actor,
            AuditAction.LOGIN,
            AuditOutcome.FAILURE,
            BASE + timedelta(minutes=1),
            details={"reason": "WRONG_PASSWORD"},
        ),
        _insert(
            db_engine, actor, AuditAction.LOGOUT, AuditOutcome.SUCCESS, BASE + timedelta(minutes=2)
        ),
        _insert(
            db_engine, None, AuditAction.LOGIN, AuditOutcome.FAILURE, BASE + timedelta(minutes=3)
        ),
    ]


def test_an_admin_lists_the_events_of_an_actor_newest_first(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    actor: User,
    events: list[uuid.UUID],
) -> None:
    response = client_as(make_committed_user(Role.ADMIN)).get(
        URL, params={"actorId": str(actor.id)}
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert (body["limit"], body["offset"], body["total"]) == (20, 0, 3)
    assert [item["id"] for item in body["items"]] == [str(i) for i in reversed(events[:3])]
    assert [item["action"] for item in body["items"]] == ["LOGOUT", "LOGIN", "LOGIN"]
    assert body["items"][2] == {
        "id": str(events[0]),
        "actorId": str(actor.id),
        "action": "LOGIN",
        "target": f"user:{actor.id}",
        "ip": "203.0.113.7",
        "timestamp": "2031-03-03T12:00:00Z",
        "outcome": "SUCCESS",
    }


def test_the_filters_combine(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    actor: User,
    events: list[uuid.UUID],
) -> None:
    admin = client_as(make_committed_user(Role.ADMIN))
    actor_filter = {"actorId": str(actor.id)}

    failed = admin.get(URL, params={**actor_filter, "action": "LOGIN", "outcome": "FAILURE"})
    assert [item["id"] for item in failed.json()["items"]] == [str(events[1])]

    window = admin.get(
        URL,
        params={
            **actor_filter,
            "from": "2031-03-03T12:01:00Z",  # inclusive
            "to": "2031-03-03T12:02:00Z",  # exclusive
        },
    )
    assert [item["id"] for item in window.json()["items"]] == [str(events[1])]
    assert window.json()["total"] == 1


def test_paging_covers_every_event_once(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    actor: User,
    events: list[uuid.UUID],
) -> None:
    admin = client_as(make_committed_user(Role.ADMIN))

    pages = [
        admin.get(URL, params={"actorId": str(actor.id), "limit": 2, "offset": offset}).json()
        for offset in (0, 2)
    ]

    assert [len(page["items"]) for page in pages] == [2, 1]
    assert {page["total"] for page in pages} == {3}
    seen = [item["id"] for page in pages for item in page["items"]]
    assert seen == [str(i) for i in reversed(events[:3])]


def test_details_and_unknown_fields_are_never_returned(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    actor: User,
    events: list[uuid.UUID],
) -> None:
    response = client_as(make_committed_user(Role.ADMIN)).get(
        URL, params={"actorId": str(actor.id)}
    )

    text = json.dumps(response.json())
    assert "details" not in text
    assert "WRONG_PASSWORD" not in text


@pytest.mark.parametrize(
    "params",
    [
        {"action": "NOT_AN_ACTION"},
        {"outcome": "MAYBE"},
        {"actorId": "not-a-uuid"},
        {"from": "2031-03-03T12:00:00"},  # no time zone
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"unknown": "x"},
    ],
)
def test_invalid_parameters_are_a_validation_error(
    client_as: ClientFactory, make_committed_user: UserFactory, params: dict[str, object]
) -> None:
    response = client_as(make_committed_user(Role.ADMIN)).get(URL, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
