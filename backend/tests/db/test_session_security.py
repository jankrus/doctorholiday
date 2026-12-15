"""Session tokens under attack (#22; SR-01): fixation, replay, other carriers, leaks.

The lifecycle itself (flags of the cookie, rotation on a password change, timeouts) is tested in
`test_auth.py`; these are the negative cases an attacker would try.
"""

import base64
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.orm import Session

from doctorholiday.auth.sessions import COOKIE_NAME, hash_token, new_token
from doctorholiday.models import AdminBootstrap, RateLimit, RateLimitScope, Role, User, UserSession
from tests.db.conftest import UserFactory, create_session

pytestmark = pytest.mark.sr("SR-01")

PASSWORD = "correct horse battery staple"
BASE_URL = "https://testserver"


@pytest.fixture(autouse=True)
def no_leftover_limits(db_engine: Engine) -> Iterator[None]:
    """The registrations and logins here all come from one address; their counters live in the
    database, so each test starts and ends without them."""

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
def bootstrapped_admin(db_engine: Engine, make_committed_user: UserFactory) -> Iterator[User]:
    """An already bootstrapped system, so the first login here does not make anyone an admin.

    Restored afterwards, because test_seed.py expects the state of a fresh database.
    """
    with Session(db_engine) as session:
        before = session.get_one(AdminBootstrap, 1)
    admin = make_committed_user(Role.ADMIN)
    with Session(db_engine) as session, session.begin():
        session.execute(
            update(AdminBootstrap)
            .where(AdminBootstrap.id == 1)
            .values(bootstrapped=True, admin_id=admin.id, bootstrapped_at=func.now())
        )
    yield admin
    with Session(db_engine) as session, session.begin():
        session.execute(
            update(AdminBootstrap)
            .where(AdminBootstrap.id == 1)
            .values(
                bootstrapped=before.bootstrapped,
                admin_id=before.admin_id,
                bootstrapped_at=before.bootstrapped_at,
            )
        )


def browser(app: FastAPI, token: str | None = None) -> TestClient:
    client = TestClient(app, base_url=BASE_URL)
    if token is not None:
        client.cookies.set(COOKIE_NAME, token)
    return client


def register_and_login(app: FastAPI, client: TestClient) -> tuple[str, str]:
    """A new account; returns its e-mail address and the token of a fresh login."""
    email = f"session-{uuid.uuid4().hex}@example.com"
    with browser(app) as anonymous:
        registered = anonymous.post(
            "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
        )
        assert registered.status_code == 202
    response = login(client, email)
    assert response.status_code == 200
    return email, response.cookies[COOKIE_NAME]


def login(client: TestClient, email: str) -> Response:
    return client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})


def me(app: FastAPI, token: str, **request: Any) -> Response:
    with browser(app, token) as client:
        return client.get("/api/v1/auth/me", **request)


def session_with(engine: Engine, token: str) -> UserSession | None:
    with Session(engine) as session:
        return session.scalar(
            select(UserSession).where(UserSession.token_hash == hash_token(token))
        )


# ---------- Fixation: the client cannot choose the session ----------


def test_login_never_adopts_a_session_token_planted_by_the_client(
    api_app: FastAPI, db_engine: Engine
) -> None:
    planted = new_token()
    with browser(api_app, planted) as victim:
        _, issued = register_and_login(api_app, victim)

    assert issued != planted
    # The planted token never became a session, so an attacker who knows it gets nothing.
    assert session_with(db_engine, planted) is None
    assert me(api_app, planted).status_code == 401
    assert me(api_app, issued).status_code == 200


def test_every_login_gets_a_new_token_and_each_stays_valid(
    api_app: FastAPI,
) -> None:
    with browser(api_app) as first:
        email, first_token = register_and_login(api_app, first)
    with browser(api_app) as second:
        second_token = login(second, email).cookies[COOKIE_NAME]

    assert first_token != second_token
    assert me(api_app, first_token).status_code == 200
    assert me(api_app, second_token).status_code == 200


# ---------- Replay and other ways to present a token ----------


def test_the_stored_hash_is_not_a_token(
    api_app: FastAPI, db_engine: Engine, make_committed_user: UserFactory
) -> None:
    """A leaked sessions table does not log anyone in: only the SHA-256 of the token is stored."""
    token = create_session(db_engine, make_committed_user())
    stored = hash_token(token)

    forms = [
        stored.hex(),
        stored.hex().upper(),
        base64.urlsafe_b64encode(stored).decode().rstrip("="),
        base64.b64encode(stored).decode(),
    ]
    for form in forms:
        assert me(api_app, form).status_code == 401, form
    assert me(api_app, token).status_code == 200


def test_a_token_works_only_as_the_session_cookie(
    api_app: FastAPI, db_engine: Engine, make_committed_user: UserFactory
) -> None:
    """Not in a header, not in the URL: neither ends up in logs or in a referrer."""
    token = create_session(db_engine, make_committed_user())

    with browser(api_app) as client:
        for headers in (
            {"Authorization": f"Bearer {token}"},
            {"Authorization": token},
            {"X-Session-Token": token},
            {"X-Session": token},
            {"Cookie": f"dh_session={token}"},
            {"Cookie": f"__Secure-dh_session={token}"},
        ):
            assert client.get("/api/v1/auth/me", headers=headers).status_code == 401, headers
        for query in ({"session": token}, {"token": token}, {"sessionId": token}):
            # Unknown query parameters are refused (422) before they could be read at all.
            assert client.get("/api/v1/auth/me", params=query).status_code in (401, 422), query


def test_logout_ends_the_session_for_a_token_that_was_copied_before(
    api_app: FastAPI, db_engine: Engine
) -> None:
    with browser(api_app) as client:
        _, token = register_and_login(api_app, client)
        copied = token
        assert client.post("/api/v1/auth/logout").status_code == 204

    assert me(api_app, copied).status_code == 401
    assert session_with(db_engine, copied) is None


@pytest.mark.parametrize(
    "value",
    ["", " ", "x", "A" * 43, "A" * 44, "../etc/passwd", "'; DROP TABLE sessions; --", "%00"],
)
def test_a_malformed_or_unknown_cookie_is_just_no_session(api_app: FastAPI, value: str) -> None:
    response = me(api_app, value)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"
    assert "set-cookie" not in response.headers


# ---------- The token does not leak ----------


def test_the_token_is_only_ever_in_the_cookie(api_app: FastAPI) -> None:
    email = f"session-{uuid.uuid4().hex}@example.com"
    with browser(api_app) as client:
        client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
        issued = login(client, email)
        token = issued.cookies[COOKIE_NAME]
        session_info = client.get("/api/v1/auth/me")
        listed = client.get("/api/v1/appointments/me")
        # A second login while signed in is refused and sets nothing.
        second = login(client, email)

    for response in (issued, session_info, listed, second):
        assert token not in response.text
        # The login's own Set-Cookie is where the token belongs; nowhere else in the headers.
        assert token not in json.dumps(
            {k: v for k, v in response.headers.items() if k != "set-cookie"}
        )
        assert response.headers.get("cache-control") == "no-store"
    # Only the login that succeeded sets a cookie.
    assert "set-cookie" in issued.headers
    for response in (session_info, listed, second):
        assert "set-cookie" not in response.headers
    assert second.status_code == 403
