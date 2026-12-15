"""TOTP MFA against a real database (#21): session states at login, enrolment, verification,
recovery codes, the MFA rate limit (#76) and the optional offer for patients (BR-26).

Every response is checked against openapi.yaml (tests/contract.py).
"""

import base64
import random
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import timedelta

import pyotp
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, update
from sqlalchemy.orm import Session

from doctorholiday.auth import secret_box, totp
from doctorholiday.auth.passwords import hash_password
from doctorholiday.auth.sessions import COOKIE_NAME
from doctorholiday.config import Settings
from doctorholiday.models import AuditAction, AuditOutcome, Credential, Role, SessionState, User
from doctorholiday.repositories.users import create_user
from tests import contract
from tests.db.conftest import ClientFactory as SessionClientFactory
from tests.db.conftest import database_now
from tests.db.test_auth import (  # noqa: F401 - fixtures: every login keeps its role
    audit_events,
    bootstrapped_admin,
    change_session,
    register,
    session_row,
    unbootstrapped,
    user_by_email,
)

PASSWORD = "correct horse battery staple"
PRACTICE_ROLES = [Role.STAFF, Role.DOCTOR, Role.ADMIN]
ClientFactory = Callable[[], TestClient]
UserFactory = Callable[..., User]


@pytest.fixture
def new_client(api_app: FastAPI) -> Iterator[ClientFactory]:
    """Clients without a session, one IP per test, so other tests' login limits never apply."""
    ip = f"10.{random.randrange(256)}.{random.randrange(256)}.{random.randrange(1, 255)}"  # noqa: S311
    with ExitStack() as stack:
        yield lambda: contract.install(
            stack.enter_context(
                TestClient(api_app, base_url="https://testserver", client=(ip, 50000))
            )
        )


@pytest.fixture
def client(new_client: ClientFactory) -> TestClient:
    return new_client()


@pytest.fixture
def settings(api_app: FastAPI) -> Settings:
    return api_app.state.settings


@pytest.fixture
def make_user(db_engine: Engine) -> UserFactory:
    """A committed user whose password is PASSWORD, for real logins."""

    def factory(role: Role = Role.PATIENT) -> User:
        with Session(db_engine, expire_on_commit=False) as session, session.begin():
            return create_user(
                session,
                email=f"{role.lower()}-{uuid.uuid4().hex}@example.com",
                display_name=f"Test {role.lower()}",
                role=role,
                password_hash=hash_password(PASSWORD),
            )

    return factory


def login_as(client: TestClient, user: User) -> Response:
    return client.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})


def enable_mfa(engine: Engine, settings: Settings, user: User) -> str:
    """MFA as a confirmed enrolment leaves it; returns the base32 secret."""
    secret = totp.new_secret()
    blob = secret_box.encrypt_secret(settings.mfa_encryption_key, user.id, secret)
    with Session(engine) as session, session.begin():
        session.execute(
            update(Credential)
            .where(Credential.user_id == user.id)
            .values(mfa_secret_enc=blob, mfa_enabled=True, totp_last_step=None)
        )
    return secret


def credential_of(engine: Engine, user: User) -> Credential:
    with Session(engine) as session:
        return session.get_one(Credential, user.id)


def enrol(client: TestClient) -> dict[str, str]:
    response = client.post("/api/v1/auth/mfa/enroll")
    assert response.status_code == 200, response.json()
    return response.json()


def code_now(engine: Engine, secret: str, *, steps: int = 0) -> str:
    """The code for the database's current time step, optionally `steps` away."""
    return pyotp.TOTP(secret).at(database_now(engine) + timedelta(seconds=30 * steps))


# ---------- Login picks the session state (BR-05) ----------


def test_patient_without_mfa_logs_in_active(client: TestClient, make_user: UserFactory) -> None:
    response = login_as(client, make_user(Role.PATIENT))

    assert response.status_code == 200
    assert response.json()["state"] == "ACTIVE"
    assert response.json()["user"]["role"] == "PATIENT"


@pytest.mark.parametrize("role", list(Role))
def test_user_with_mfa_logs_in_pending_without_user(
    client: TestClient,
    make_user: UserFactory,
    db_engine: Engine,
    settings: Settings,
    role: Role,
) -> None:
    user = make_user(role)
    enable_mfa(db_engine, settings, user)

    response = login_as(client, user)

    assert response.status_code == 200
    assert response.json() == {"state": "MFA_PENDING"}
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_PENDING"}


@pytest.mark.parametrize("role", PRACTICE_ROLES)
def test_practice_roles_without_mfa_must_enrol(
    client: TestClient, make_user: UserFactory, role: Role
) -> None:
    response = login_as(client, make_user(role))

    assert response.status_code == 200
    assert response.json() == {"state": "MFA_ENROLLMENT_REQUIRED"}
    other = client.get("/api/v1/appointments")
    assert other.status_code == 403
    assert other.json()["error"]["code"] == "MFA_REQUIRED"


@pytest.mark.usefixtures("unbootstrapped")
def test_first_admin_bootstrap_must_enrol(client: TestClient, db_engine: Engine) -> None:
    email = f"first-{uuid.uuid4().hex}@example.com"
    assert register(client, email).status_code == 202

    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})

    assert response.status_code == 200
    assert response.json() == {"state": "MFA_ENROLLMENT_REQUIRED"}
    user = user_by_email(db_engine, email)
    assert user is not None
    assert user.role is Role.ADMIN


def test_mfa_pending_session_expires_after_five_minutes(
    client: TestClient, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)
    enable_mfa(db_engine, settings, user)
    token = login_as(client, user).cookies[COOKIE_NAME]

    row = session_row(db_engine, token)
    assert row is not None
    assert row.expires_at - row.created_at <= timedelta(minutes=5)

    # As if the password was entered five minutes and a second ago.
    shift = row.expires_at - row.created_at + timedelta(seconds=1)
    change_session(
        db_engine, token, created_at=row.created_at - shift, expires_at=row.expires_at - shift
    )
    assert client.get("/api/v1/auth/me").status_code == 401


def test_active_session_keeps_the_normal_absolute_timeout(
    client: TestClient, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    token = login_as(client, make_user(Role.PATIENT)).cookies[COOKIE_NAME]

    row = session_row(db_engine, token)
    assert row is not None
    assert row.expires_at - row.created_at == timedelta(
        minutes=settings.session_absolute_timeout_minutes
    )


@pytest.mark.parametrize("role", [Role.STAFF, Role.DOCTOR])
def test_staff_must_enrol_again_after_admin_mfa_reset(
    new_client: ClientFactory,
    client_as: SessionClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    settings: Settings,
    role: Role,
) -> None:
    user = make_user(role)
    enable_mfa(db_engine, settings, user)
    assert login_as(new_client(), user).json() == {"state": "MFA_PENDING"}

    admin = make_user(Role.ADMIN)
    reset = client_as(admin).post(f"/api/v1/users/{user.id}/mfa/reset")
    assert reset.status_code == 204

    assert login_as(new_client(), user).json() == {"state": "MFA_ENROLLMENT_REQUIRED"}


# ---------- Enrolment (A05, BR-06) ----------


@pytest.mark.parametrize(
    ("role", "state"),
    [
        (Role.STAFF, SessionState.MFA_ENROLLMENT_REQUIRED),
        (Role.ADMIN, SessionState.MFA_ENROLLMENT_REQUIRED),
        (Role.PATIENT, SessionState.ACTIVE),
    ],
)
def test_enrol_returns_secret_and_uri(
    client_as: SessionClientFactory, make_user: UserFactory, role: Role, state: SessionState
) -> None:
    user = make_user(role)

    body = enrol(client_as(user, state))

    assert set(body) == {"secret", "otpauthUri"}
    assert len(body["secret"]) == 32
    assert body["otpauthUri"].startswith("otpauth://totp/")
    assert f"secret={body['secret']}" in body["otpauthUri"]
    assert user.email is not None
    assert user.email.split("@")[0] in body["otpauthUri"]
    assert "issuer=Doctor%20Holiday" in body["otpauthUri"]


def test_enrol_stores_only_ciphertext(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)

    secret = enrol(client_as(user, SessionState.MFA_ENROLLMENT_REQUIRED))["secret"]

    credential = credential_of(db_engine, user)
    assert credential.mfa_enabled is False
    assert credential.mfa_secret_enc is not None
    assert secret.encode() not in credential.mfa_secret_enc
    assert base64.b32decode(secret) not in credential.mfa_secret_enc
    stored = secret_box.decrypt_secret(
        settings.mfa_encryption_key, user.id, credential.mfa_secret_enc
    )
    assert stored == secret


def test_enrol_again_replaces_the_unconfirmed_secret(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.DOCTOR)
    client = client_as(user, SessionState.MFA_ENROLLMENT_REQUIRED)

    first = enrol(client)["secret"]
    second = enrol(client)["secret"]

    assert first != second
    blob = credential_of(db_engine, user).mfa_secret_enc
    assert blob is not None
    assert secret_box.decrypt_secret(settings.mfa_encryption_key, user.id, blob) == second


def test_enrol_with_mfa_enabled_is_409(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)
    secret = enable_mfa(db_engine, settings, user)

    response = client_as(user).post("/api/v1/auth/mfa/enroll")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MFA_ALREADY_ENABLED"
    blob = credential_of(db_engine, user).mfa_secret_enc
    assert blob is not None
    assert secret_box.decrypt_secret(settings.mfa_encryption_key, user.id, blob) == secret
    [event] = audit_events(db_engine, AuditAction.MFA_ENROLLED, user)
    assert (event.outcome, event.actor_id, event.details) == (
        AuditOutcome.FAILURE,
        user.id,
        {"reason": "ALREADY_ENABLED"},
    )


def test_enrol_in_mfa_pending_is_mfa_required(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)
    enable_mfa(db_engine, settings, user)

    response = client_as(user, SessionState.MFA_PENDING).post("/api/v1/auth/mfa/enroll")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "MFA_REQUIRED"


def test_enrol_is_audited_without_the_secret(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.STAFF)

    secret = enrol(client_as(user, SessionState.MFA_ENROLLMENT_REQUIRED))["secret"]

    [event] = audit_events(db_engine, AuditAction.MFA_ENROLLED, user)
    assert (event.outcome, event.actor_id, event.details) == (
        AuditOutcome.SUCCESS,
        user.id,
        {"stage": "STARTED"},
    )
    assert secret not in str(event.details)


def test_enrol_does_not_change_the_session(
    client_as: SessionClientFactory, make_user: UserFactory
) -> None:
    client = client_as(make_user(Role.STAFF), SessionState.MFA_ENROLLMENT_REQUIRED)
    cookie = client.cookies[COOKIE_NAME]

    response = client.post("/api/v1/auth/mfa/enroll")

    assert COOKIE_NAME not in response.cookies
    assert client.cookies[COOKIE_NAME] == cookie
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_ENROLLMENT_REQUIRED"}
