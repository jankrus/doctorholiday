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
#
# Each sweep calls the operation as a role that the contract allows and sends a valid request in
# every other respect, so that the identifier or the parameter under test is the only thing that
# can be wrong. A baseline test proves that: a valid value is not refused for another reason.

# A valid body for the operations with an identifier in the path that take one.
VALID_BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("POST", "/api/v1/appointments/{id}/reschedule"): {"startsAt": "2030-01-07T08:00:00Z"},
    ("PUT", "/api/v1/doctors/{id}/working-hours"): {"entries": []},
    ("PATCH", "/api/v1/users/{id}/role"): {"role": "STAFF"},
}
REQUIRED_QUERY_VALUES = {"from": "2030-01-07T00:00:00Z", "to": "2030-01-08T00:00:00Z"}


def _served(app: FastAPI) -> set[tuple[str, str]]:
    """(method, path template) of the routes as served (`app.routes` holds only wrappers)."""
    served = set()
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if isinstance(route, APIRoute) and route.path.startswith("/api/"):
            for method in (route.methods or set()) - {"HEAD", "OPTIONS"}:
                served.add((method, route.path))
    return served


def _first_role(operation: dict[str, Any]) -> Role:
    return Role(next(role for role in operation["x-roles"] if role != "ANONYMOUS"))


def _id_operations(app: FastAPI) -> list[tuple[str, str, Role]]:
    """(method, path template, a role that may call it) of the served operations with an id."""
    served = _served(app)
    return [
        (method.upper(), path, _first_role(operation))
        for method, path, operation in contract.operations()
        if "{" in path and (method.upper(), path) in served
    ]


def _call(
    clients: dict[Role, Any], factory: Any, maker: Any, role: Role, method: str, url: str, body: Any
) -> Response:
    if role not in clients:
        clients[role] = factory(maker(role))
    return clients[role].request(method, url, **({} if body is None else {"json": body}))


def test_the_identifier_sweep_covers_the_operations_it_should(api_app: FastAPI) -> None:
    operations = _id_operations(api_app)

    assert len(operations) >= 7
    # Every operation with a body has a valid one, or the sweep would test the body, not the id.
    for method, path, _ in operations:
        if method in ("POST", "PUT", "PATCH"):
            declared = contract.spec()["paths"][path][method.lower()].get("requestBody")
            assert (method, path) in VALID_BODIES or declared is None, (
                f"no valid body for {method} {path}"
            )


def test_a_valid_but_unknown_identifier_is_a_plain_404_in_every_sweep_route(
    api_app: FastAPI, client_as: ClientFactory, make_committed_user: UserFactory
) -> None:
    """The baseline: role and body are fine and the id is a valid UUID, so only the object is gone."""
    clients: dict[Role, Any] = {}
    for method, template, role in _id_operations(api_app):
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), template)
        response = _call(
            clients,
            client_as,
            make_committed_user,
            role,
            method,
            url,
            VALID_BODIES.get((method, template)),
        )

        assert response.status_code == 404, f"{method} {template}: {response.status_code}"


@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_no_payload_is_a_valid_identifier_in_a_path(
    api_app: FastAPI, client_as: ClientFactory, make_committed_user: UserFactory, name: str
) -> None:
    payload = PAYLOADS[name]
    # A payload with a slash is routed nowhere (404); every other one is not a UUID (422). Neither
    # is a match: if a path parameter became a plain string, the answer would be a 404 (object).
    expected = 404 if "/" in payload else 422
    clients: dict[Role, Any] = {}

    for method, template, role in _id_operations(api_app):
        url = re.sub(r"\{[^}]+\}", quote(payload, safe=""), template)
        response = _call(
            clients,
            client_as,
            make_committed_user,
            role,
            method,
            url,
            VALID_BODIES.get((method, template)),
        )

        assert_safe(response, payload)
        assert response.status_code == expected, f"{method} {template}: {response.status_code}"


def _query_operations() -> list[tuple[str, Role, dict[str, str], list[str]]]:
    """(path, a role that may call it, required parameters with valid values, every parameter)."""
    shared = contract.spec()["components"].get("parameters", {})
    found = []
    for method, path, operation in contract.operations():
        if method != "get" or "{" in path:
            continue
        required: dict[str, str] = {}
        names: list[str] = []
        for parameter in operation.get("parameters", []):
            if "$ref" in parameter:
                parameter = shared[parameter["$ref"].split("/")[-1]]
            if parameter.get("in") != "query":
                continue
            names.append(parameter["name"])
            if parameter.get("required"):
                # A new required parameter needs a valid value here, or the baseline test fails.
                required[parameter["name"]] = REQUIRED_QUERY_VALUES[parameter["name"]]
        if names:
            found.append((path, _first_role(operation), required, names))
    return found


def test_the_query_sweep_covers_the_parameters_of_the_contract() -> None:
    assert sum(len(names) for _, _, _, names in _query_operations()) >= 20


def test_the_required_parameters_alone_make_a_valid_request(
    client_as: ClientFactory, make_committed_user: UserFactory
) -> None:
    """The baseline: with valid values for the required parameters the answer is 200."""
    clients: dict[Role, Any] = {}
    for path, role, required, _ in _query_operations():
        response = _call(
            clients,
            client_as,
            make_committed_user,
            role,
            "GET",
            path + "?" + "&".join(f"{k}={quote(v)}" for k, v in required.items()),
            None,
        )

        assert response.status_code == 200, f"GET {path}: {response.status_code}"


@pytest.mark.parametrize("name", PAYLOAD_IDS)
def test_no_payload_is_a_valid_query_value(
    client_as: ClientFactory, make_committed_user: UserFactory, name: str
) -> None:
    payload = PAYLOADS[name]
    clients: dict[Role, Any] = {}

    for path, role, required, names in _query_operations():
        for parameter in names:
            # The other required parameters are valid, so the one under test is the only wrong one.
            params = {**required, parameter: payload}
            if role not in clients:
                clients[role] = client_as(make_committed_user(role))
            response = clients[role].get(path, params=params)

            assert_safe(response, payload)
            # Every query parameter of the contract is typed (id, enumeration, date or number).
            assert response.status_code == 422, f"GET {path}?{parameter}: {response.status_code}"
