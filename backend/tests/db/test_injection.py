"""Hostile input in every free-text field and every identifier (#22; SR-03, SR-04).

A list of classic payloads (SQL injection, markup and script, template syntax, control characters,
header injection, path traversal, format strings, direction overrides, very long values) is sent
through every free-text field of the implemented request bodies and through every path and query
parameter. For each answer:

- it is never a 5xx: the input is either accepted as data or refused with a 4xx;
- it carries no database or framework internals (error text of the driver, a traceback);
- an error body never repeats what was sent;
- it is JSON, and sets no cookie that the payload asked for.

Where the payload is accepted, it is stored and returned exactly as sent (parameterised queries,
no escaping or interpretation), and after every test the set of tables is the one it was before.
The responses are also checked against the contract by the `client_as` fixture.
"""

import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import time, timedelta
from typing import Any
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from httpx2 import Response
from sqlalchemy import Engine, delete, inspect, select, update
from sqlalchemy.orm import Session

from doctorholiday.config import Settings
from doctorholiday.main import create_app
from doctorholiday.models import (
    Appointment,
    PracticeSettings,
    RateLimit,
    RateLimitScope,
    Role,
    User,
)
from tests import contract
from tests.db.conftest import ClientFactory, UserFactory
from tests.db.helpers import at, every_day, iso, new_guest, next_monday, set_hours

pytestmark = pytest.mark.sr("SR-03", "SR-04")

PASSWORD = "correct horse battery staple"

PAYLOADS: dict[str, str] = {
    "sql-quote": "' OR '1'='1",
    "sql-drop": "'; DROP TABLE users; --",
    "sql-union": "x' UNION SELECT password_hash FROM credentials --",
    "sql-double-quote": '" OR ""="',
    "sql-comment": "admin'--",
    "sql-stacked": "1; SELECT pg_sleep(10)",
    "script": "<script>alert(1)</script>",
    "image-handler": '"><img src=x onerror=alert(1)>',
    "javascript-url": "javascript:alert(document.cookie)",
    "template": "{{7*7}} ${7*7} #{7*7}",
    "null-byte": "a\x00b",
    "header-injection": "a\r\nSet-Cookie: pwned=1",
    "path-traversal": "../../../../etc/passwd",
    "format-string": "%s%s%s%n",
    "direction-override": "a‮b",
    "zero-width": "a​b",
    "emoji": "\U0001f600" * 20,
    "json": '{"role":"ADMIN"}',
    "newlines": "\n\n\n",
    "very-long": "A" * 5000,
}
PAYLOAD_IDS = list(PAYLOADS)

# What must never reach a client: the text of the driver, the ORM or the interpreter.
LEAK_MARKERS = (
    "traceback",
    "sqlstate",
    "psycopg",
    "sqlalchemy",
    "syntax error at",
    'relation "',
    "pg_catalog",
    "internal server error",
    "stack trace",
)


@pytest.fixture
def api_app(env: dict[str, str], db_url: str, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The app with limits so high that no payload is answered with `429` instead of a verdict."""
    monkeypatch.setenv("DATABASE_URL", db_url)
    for name in ("LOGIN_MAX_FAILURES_PER_IP", "LOGIN_MAX_FAILURES_PER_ACCOUNT"):
        monkeypatch.setenv(name, "1000" if name.endswith("IP") else "100")
    monkeypatch.setenv("REGISTRATION_MAX_PER_IP", "1000")
    return create_app(Settings())  # type: ignore[call-arg]


@pytest.fixture(autouse=True)
def no_leftover_limits(db_engine: Engine) -> Iterator[None]:
    """The per-IP counters live in the database, and every test here comes from the same address."""

    def clear() -> None:
        with Session(db_engine) as session, session.begin():
            session.execute(
                delete(RateLimit).where(
                    RateLimit.scope.in_([RateLimitScope.LOGIN_IP, RateLimitScope.REGISTRATION_IP])
                )
            )

    clear()
    yield
    clear()


@pytest.fixture(autouse=True)
def the_schema_survives(db_engine: Engine) -> Iterator[None]:
    before = set(inspect(db_engine).get_table_names())
    yield
    assert set(inspect(db_engine).get_table_names()) == before


def assert_safe(response: Response, payload: str) -> None:
    assert response.status_code < 500, f"{response.status_code}: {response.text[:200]}"
    text = response.text.lower()
    for marker in LEAK_MARKERS:
        assert marker not in text, f"{marker!r} in the answer"
    if response.status_code >= 400:
        assert payload not in response.text
        assert json.dumps(payload)[1:-1] not in response.text
    if response.content:
        assert response.headers["content-type"].startswith("application/json")
    assert "pwned" not in response.headers.get("set-cookie", "")
    assert "pwned" not in "".join(response.headers.values())


def unique_email() -> str:
    return f"hostile-{uuid.uuid4().hex}@example.com"


def user_row(engine: Engine, email: str) -> User | None:
    with Session(engine) as session:
        return session.scalar(select(User).where(User.email == email))


# ---------- Registration and login ----------


@pytest.mark.parametrize("field", ["email", "password", "displayName"])
@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_registration_treats_every_field_as_data(
    client_as: ClientFactory, db_engine: Engine, field: str, name: str
) -> None:
    payload = PAYLOADS[name]
    body = {"email": unique_email(), "password": PASSWORD, "displayName": "Erika Mustermann"}
    body[field] = payload

    response = client_as(None).post("/api/v1/auth/register", json=body)

    assert_safe(response, payload)
    if field == "email":
        # None of the payloads is an e-mail address, and no account appears for it.
        assert response.status_code == 422
    if field == "displayName" and response.status_code == 202:
        # Accepted: stored exactly as sent (trimmed), not interpreted.
        row = user_row(db_engine, body["email"])
        assert row is not None
        assert row.display_name == payload.strip()


@pytest.mark.parametrize("field", ["email", "password"])
@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_login_treats_every_field_as_data(client_as: ClientFactory, field: str, name: str) -> None:
    payload = PAYLOADS[name]
    body = {"email": unique_email(), "password": PASSWORD}
    body[field] = payload

    response = client_as(None).post("/api/v1/auth/login", json=body)

    assert_safe(response, payload)
    assert response.status_code in (401, 422)
    assert "set-cookie" not in response.headers


# ---------- Password change and account deletion ----------


@pytest.mark.parametrize("field", ["currentPassword", "newPassword"])
@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_password_change_treats_every_field_as_data(
    client_as: ClientFactory, make_committed_user: UserFactory, field: str, name: str
) -> None:
    payload = PAYLOADS[name]
    body = {"currentPassword": "not the password", "newPassword": PASSWORD + " 2"}
    body[field] = payload

    response = client_as(make_committed_user()).post("/api/v1/auth/password", json=body)

    assert_safe(response, payload)
    # The current password is wrong in every case, so nothing is ever changed.
    assert response.status_code in (403, 422)


@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_account_deletion_treats_the_password_as_data(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine, name: str
) -> None:
    payload = PAYLOADS[name]
    user = make_committed_user()

    response = client_as(user).post("/api/v1/auth/account/delete", json={"password": payload})

    assert_safe(response, payload)
    assert response.status_code in (403, 422)
    assert user_row(db_engine, user.email or "") is not None


# ---------- Booking for a patient or a guest ----------


@pytest.fixture
def staff_booking(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> Callable[..., Response]:
    """`book(**extra)`: staff books the next free quarter hour of a doctor who works every day."""
    doctor = make_committed_user(Role.DOCTOR)
    set_hours(db_engine, doctor, *every_day(time(6), time(22)))
    client = client_as(make_committed_user(Role.STAFF))
    first = next_monday(db_engine)
    counter = iter(range(7 * 64))

    def book(**extra: Any) -> Response:
        slot = next(counter)
        day, quarter = divmod(slot, 64)
        starts_at = at(first + timedelta(days=day), 6, 0) + timedelta(minutes=15 * quarter)
        body = {
            "doctorId": str(doctor.id),
            "startsAt": iso(starts_at),
            "reason": "CHECKUP",
            **extra,
        }
        return client.post("/api/v1/appointments", json=body)

    return book


@pytest.mark.parametrize("field", ["guest.name", "guest.phone", "patientEmail"])
@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_booking_treats_every_contact_field_as_data(
    staff_booking: Any, db_engine: Engine, field: str, name: str
) -> None:
    payload = PAYLOADS[name]
    if field == "patientEmail":
        response = staff_booking(patientEmail=payload)
    else:
        guest = new_guest()
        guest[field.split(".")[1]] = payload
        response = staff_booking(guest=guest)

    assert_safe(response, payload)
    if field != "guest.name":
        # A phone number has a strict shape and a payload is no e-mail address.
        assert response.status_code in (404, 422)
    if field == "guest.name" and response.status_code == 201:
        with Session(db_engine) as session:
            row = session.get_one(Appointment, uuid.UUID(response.json()["id"]))
        assert row.guest_name == payload.strip()


# ---------- Practice settings ----------


@pytest.fixture
def restore_practice_name(db_engine: Engine) -> Iterator[None]:
    with Session(db_engine) as session:
        name = session.get_one(PracticeSettings, 1).practice_name
    yield
    with Session(db_engine) as session, session.begin():
        session.execute(
            update(PracticeSettings).where(PracticeSettings.id == 1).values(practice_name=name)
        )


@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_the_practice_name_is_data(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    restore_practice_name: None,
    name: str,
) -> None:
    payload = PAYLOADS[name]
    admin = client_as(make_committed_user(Role.ADMIN))
    body = {"practiceName": payload, "cancellationDeadlineHours": 24, "appointmentMinutes": 15}

    response = admin.put("/api/v1/settings", json=body)

    assert_safe(response, payload)
    if response.status_code == 200:
        assert admin.get("/api/v1/settings").json()["practiceName"] == payload.strip()


# ---------- Identifiers in paths and in the query ----------


def _id_routes(app: FastAPI) -> list[tuple[str, str]]:
    # Routes of included routers as they are served (`app.routes` holds only wrappers for them).
    routes = []
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if isinstance(route, APIRoute) and "{" in route.path and route.path.startswith("/api/"):
            for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
                routes.append((method, route.path))
    return routes


def test_there_are_routes_with_identifiers(api_app: FastAPI) -> None:
    # The sweep below must not become empty by accident.
    assert len(_id_routes(api_app)) >= 8


@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_no_payload_is_a_valid_identifier_in_a_path(
    api_app: FastAPI, client_as: ClientFactory, make_committed_user: UserFactory, name: str
) -> None:
    payload = PAYLOADS[name]
    admin = client_as(make_committed_user(Role.ADMIN))

    for method, template in _id_routes(api_app):
        url = re.sub(r"\{[^}]+\}", quote(payload, safe=""), template)
        body = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
        response = admin.request(method, url, **body)

        assert_safe(response, payload)
        assert response.status_code in (400, 403, 404, 405, 415, 422), f"{method} {template}"


def _query_parameters() -> list[tuple[str, str, Role]]:
    """(path, parameter, a role that may call the operation) of every query parameter."""
    shared = contract.spec()["components"].get("parameters", {})
    found = []
    for method, path, operation in contract.operations():
        if method != "get":
            continue
        for parameter in operation.get("parameters", []):
            if "$ref" in parameter:
                parameter = shared[parameter["$ref"].split("/")[-1]]
            if parameter.get("in") == "query":
                roles = [r for r in operation.get("x-roles", []) if r != "ANONYMOUS"]
                found.append((path, parameter["name"], Role(roles[0])))
    return found


def test_there_are_query_parameters_in_the_contract() -> None:
    assert len(_query_parameters()) >= 8


@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_no_payload_is_a_valid_query_value(
    client_as: ClientFactory, make_committed_user: UserFactory, name: str
) -> None:
    payload = PAYLOADS[name]
    clients: dict[Role, Any] = {}

    for template, parameter, role in _query_parameters():
        if "{" in template:
            continue  # the identifiers of these paths are swept above
        # A role that may call the operation, so that the parameter is judged, not the caller.
        if role not in clients:
            clients[role] = client_as(make_committed_user(role))
        response = clients[role].get(template, params={parameter: payload})

        assert_safe(response, payload)
        # Every query parameter of the contract is typed (identifier, enumeration, date or number).
        assert response.status_code in (400, 422), f"GET {template}?{parameter}"
