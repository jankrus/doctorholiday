"""TOTP MFA against a real database (#21): session states at login, enrolment, verification,
recovery codes, the MFA rate limit (#76) and the optional offer for patients (BR-26).

Every response is checked against openapi.yaml (tests/contract.py).
"""

import base64
import logging
import random
import re
import secrets
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from typing import Any

import pyotp
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import SecretStr
from sqlalchemy import Engine, select, update
from sqlalchemy import text as sql
from sqlalchemy.orm import Session

from doctorholiday.auth import secret_box, totp
from doctorholiday.auth.passwords import hash_password
from doctorholiday.auth.sessions import COOKIE_NAME
from doctorholiday.config import Settings
from doctorholiday.models import (
    AuditAction,
    AuditEvent,
    AuditOutcome,
    Credential,
    RateLimitScope,
    RecoveryCode,
    Role,
    SessionState,
    User,
)
from doctorholiday.repositories import mfa as mfa_repo
from doctorholiday.repositories.users import create_user
from tests import contract
from tests.db.conftest import ClientFactory as SessionClientFactory
from tests.db.conftest import database_now
from tests.db.helpers import wait_until_waiting_for_locks
from tests.db.test_auth import (  # noqa: F401 - fixtures: every login keeps its role
    assert_rate_limited,
    audit_events,
    bootstrapped_admin,
    change_session,
    counter_row,
    move_counter_back,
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


def enroll(client: TestClient, password: str = PASSWORD) -> Response:
    return client.post("/api/v1/auth/mfa/enroll", json={"password": password})


def enrol(client: TestClient) -> dict[str, str]:
    response = enroll(client)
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


V007 = Path(__file__).parents[2] / "migrations" / "V007__end_practice_sessions_without_mfa.sql"


def test_migration_ends_practice_sessions_from_before_mfa(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    """Sessions created before #21 never went through `login_state`: a practice account without
    MFA must not keep an `ACTIVE` one (BR-05, #207 review). Everything else stays."""
    staff, admin = make_user(Role.STAFF), make_user(Role.ADMIN)
    doctor, patient = make_user(Role.DOCTOR), make_user(Role.PATIENT)
    enable_mfa(db_engine, settings, doctor)
    ended = [client_as(staff), client_as(admin)]
    kept = [
        client_as(doctor),
        client_as(patient),
        client_as(staff, SessionState.MFA_ENROLLMENT_REQUIRED),
    ]

    with Session(db_engine) as session, session.begin():
        session.execute(sql(V007.read_text(encoding="utf-8")))

    for client in ended:
        assert session_row(db_engine, client.cookies[COOKIE_NAME]) is None
    for client in kept:
        assert session_row(db_engine, client.cookies[COOKIE_NAME]) is not None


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

    response = enroll(client_as(user))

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

    response = enroll(client_as(user, SessionState.MFA_PENDING))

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

    response = enroll(client)

    assert COOKIE_NAME not in response.cookies
    assert client.cookies[COOKIE_NAME] == cookie
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_ENROLLMENT_REQUIRED"}


WRONG_PASSWORD = "not the password at all"


@pytest.mark.parametrize(
    ("role", "state"),
    [(Role.STAFF, SessionState.MFA_ENROLLMENT_REQUIRED), (Role.PATIENT, SessionState.ACTIVE)],
)
def test_enrol_with_a_wrong_password_is_refused(
    client_as: SessionClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    role: Role,
    state: SessionState,
) -> None:
    """A stolen session cannot put the attacker's authenticator on the account (#207 review)."""
    user = make_user(role)

    response = enroll(client_as(user, state), WRONG_PASSWORD)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "REAUTHENTICATION_FAILED"
    assert credential_of(db_engine, user).mfa_secret_enc is None
    [event] = audit_events(db_engine, AuditAction.MFA_ENROLLED, user)
    assert (event.outcome, event.actor_id, event.details) == (
        AuditOutcome.FAILURE,
        user.id,
        {"reason": "WRONG_PASSWORD"},
    )


def test_enrol_without_a_password_is_422(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.STAFF)

    response = client_as(user, SessionState.MFA_ENROLLMENT_REQUIRED).post("/api/v1/auth/mfa/enroll")

    assert response.status_code == 422
    assert credential_of(db_engine, user).mfa_secret_enc is None


def test_wrong_enrol_passwords_share_the_reauthentication_limit(
    client: TestClient, make_user: UserFactory, db_engine: Engine
) -> None:
    """The same per-user limit as password change and account deletion (BR-03)."""
    user = make_user(Role.PATIENT)
    login_as(client, user)
    for _ in range(3):
        assert enroll(client, WRONG_PASSWORD).status_code == 403
    for _ in range(2):
        wrong = {"currentPassword": WRONG_PASSWORD, "newPassword": f"{PASSWORD} and more"}
        assert client.post("/api/v1/auth/password", json=wrong).status_code == 403

    # Locked: not even the right password gets through, and nothing is stored.
    assert_rate_limited(enroll(client), timedelta(minutes=15))
    assert credential_of(db_engine, user).mfa_secret_enc is None
    events = audit_events(db_engine, AuditAction.MFA_ENROLLED, user)
    assert events[-1].details == {"reason": "RATE_LIMITED"}


# ---------- Verification (A04, BR-05, BR-07) ----------


def verify(client: TestClient, **body: str) -> Response:
    return client.post("/api/v1/auth/mfa/verify", json=body)


def recovery_code_rows(engine: Engine, user: User) -> list[RecoveryCode]:
    with Session(engine) as session:
        return list(session.scalars(select(RecoveryCode).where(RecoveryCode.user_id == user.id)))


def confirm_enrolment_response(client: TestClient, engine: Engine) -> dict[str, Any]:
    """Enrol and confirm through the API; returns the verify response plus the secret."""
    secret = enrol(client)["secret"]
    response = verify(client, code=code_now(engine, secret))
    assert response.status_code == 200, response.json()
    return {**response.json(), "secret": secret}


def confirm_enrolment(client: TestClient, engine: Engine) -> tuple[str, list[str]]:
    """Enrol and confirm through the API; returns the secret and the recovery codes."""
    body = confirm_enrolment_response(client, engine)
    return body["secret"], body["recoveryCodes"]


def pending_client(new_client: ClientFactory, user: User) -> TestClient:
    client = new_client()
    assert login_as(client, user).json() == {"state": "MFA_PENDING"}
    return client


def test_staff_enrols_and_confirms(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.STAFF)
    client = new_client()
    login_as(client, user)
    secret = enrol(client)["secret"]

    response = verify(client, code=code_now(db_engine, secret))

    assert response.status_code == 200
    body = response.json()
    assert body["session"]["state"] == "ACTIVE"
    assert body["session"]["user"]["mfaEnabled"] is True
    assert len(body["recoveryCodes"]) == 10
    assert client.get("/api/v1/auth/me").json()["user"]["mfaEnabled"] is True
    assert client.get("/api/v1/appointments").status_code == 200
    rows = recovery_code_rows(db_engine, user)
    assert len(rows) == 10
    assert all(row.code_hash.startswith("$argon2id$") for row in rows)
    assert not {row.code_hash for row in rows} & set(body["recoveryCodes"])
    credential = credential_of(db_engine, user)
    assert credential.mfa_enabled is True
    assert credential.totp_last_step is not None
    [_started, confirmed] = audit_events(db_engine, AuditAction.MFA_ENROLLED, user)
    assert (confirmed.outcome, confirmed.details) == (AuditOutcome.SUCCESS, {"stage": "CONFIRMED"})


def test_patient_enrols_optionally_from_active(
    client: TestClient, make_user: UserFactory, db_engine: Engine
) -> None:
    login_as(client, make_user(Role.PATIENT))

    _, codes = confirm_enrolment(client, db_engine)

    me = client.get("/api/v1/auth/me").json()
    assert me["state"] == "ACTIVE"
    assert me["user"]["mfaEnabled"] is True
    assert "mfaOfferPending" not in me["user"]
    assert len(codes) == 10


def test_login_with_totp(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.DOCTOR)
    secret = enable_mfa(db_engine, settings, user)
    client = pending_client(new_client, user)

    response = verify(client, code=code_now(db_engine, secret))

    assert response.status_code == 200
    assert response.json()["session"]["state"] == "ACTIVE"
    assert response.json()["session"]["user"]["id"] == str(user.id)
    assert "recoveryCodes" not in response.json()
    [event] = audit_events(db_engine, AuditAction.MFA_VERIFIED, user)
    assert (event.outcome, event.actor_id, event.details) == (AuditOutcome.SUCCESS, user.id, None)


def test_verified_session_gets_the_normal_absolute_timeout(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)
    secret = enable_mfa(db_engine, settings, user)
    client = pending_client(new_client, user)

    verify(client, code=code_now(db_engine, secret))

    row = session_row(db_engine, client.cookies[COOKIE_NAME])
    assert row is not None
    assert row.state is SessionState.ACTIVE
    remaining = row.expires_at - database_now(db_engine)
    assert remaining > timedelta(minutes=settings.session_absolute_timeout_minutes - 1)


def test_session_id_changes_on_every_state_change(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.STAFF)
    client = new_client()
    login_as(client, user)
    enrolling = client.cookies[COOKIE_NAME]

    secret, _ = confirm_enrolment(client, db_engine)
    active = client.cookies[COOKIE_NAME]
    assert active != enrolling
    stale = new_client()
    stale.cookies.set(COOKIE_NAME, enrolling)
    assert stale.get("/api/v1/auth/me").status_code == 401

    assert client.post("/api/v1/auth/logout").status_code == 204
    client = pending_client(new_client, user)
    pending = client.cookies[COOKIE_NAME]
    assert verify(client, code=code_now(db_engine, secret, steps=1)).status_code == 200
    assert client.cookies[COOKIE_NAME] != pending
    stale.cookies.set(COOKIE_NAME, pending)
    assert stale.get("/api/v1/auth/me").status_code == 401


def test_confirmation_in_active_rotates_the_session(
    client: TestClient, make_user: UserFactory, db_engine: Engine
) -> None:
    login_as(client, make_user(Role.PATIENT))
    before = client.cookies[COOKIE_NAME]

    confirm_enrolment(client, db_engine)

    assert client.cookies[COOKIE_NAME] != before


@pytest.mark.parametrize("role", [Role.PATIENT, Role.STAFF])
def test_confirmation_ends_every_other_session(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine, role: Role
) -> None:
    """Like a password change (BR-15): a session held before MFA was enabled, e.g. by whoever
    made the owner enable it, is gone (#207 review)."""
    user = make_user(role)
    client, other = new_client(), new_client()
    login_as(client, user)
    login_as(other, user)

    confirm_enrolment(client, db_engine)

    assert other.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me").json()["state"] == "ACTIVE"


def test_login_verification_keeps_the_other_sessions(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.DOCTOR)
    secret = enable_mfa(db_engine, settings, user)
    first, second = pending_client(new_client, user), pending_client(new_client, user)
    assert verify(first, code=code_now(db_engine, secret)).status_code == 200

    assert verify(second, code=code_now(db_engine, secret, steps=1)).status_code == 200

    assert first.get("/api/v1/auth/me").json()["state"] == "ACTIVE"


@pytest.mark.parametrize(
    ("role", "state"),
    [(Role.PATIENT, SessionState.ACTIVE), (Role.STAFF, SessionState.MFA_ENROLLMENT_REQUIRED)],
)
def test_confirmation_keeps_the_absolute_expiry_of_the_login(
    new_client: ClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    role: Role,
    state: SessionState,
) -> None:
    """The absolute timeout counts from the password login; enrolling late in the session does
    not extend it (#207 review). Only `MFA_PENDING → ACTIVE` starts it anew."""
    client = new_client()
    login_as(client, make_user(role))
    token = client.cookies[COOKIE_NAME]
    row = session_row(db_engine, token)
    assert row is not None
    assert row.state is state
    # As if the login was 7 h 50 min ago: 10 minutes are left.
    expires_at = database_now(db_engine) + timedelta(minutes=10)
    change_session(
        db_engine, token, created_at=expires_at - timedelta(hours=8), expires_at=expires_at
    )

    confirm_enrolment(client, db_engine)

    after = session_row(db_engine, client.cookies[COOKIE_NAME])
    assert after is not None
    assert after.state is SessionState.ACTIVE
    assert after.expires_at == expires_at


def test_wrong_code_is_400_and_session_stays_pending(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)
    secret = enable_mfa(db_engine, settings, user)
    client = pending_client(new_client, user)
    right = code_now(db_engine, secret)
    wrong = f"{(int(right) + 1) % 1_000_000:06d}"

    response = verify(client, code=wrong)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MFA_CODE"
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_PENDING"}
    [event] = audit_events(db_engine, AuditAction.MFA_VERIFIED, user)
    assert (event.outcome, event.details) == (
        AuditOutcome.FAILURE,
        {"reason": "INVALID_CODE", "method": "TOTP"},
    )


def test_wrong_confirmation_code_keeps_mfa_disabled(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.STAFF)
    client = client_as(user, SessionState.MFA_ENROLLMENT_REQUIRED)
    secret = enrol(client)["secret"]

    response = verify(client, code=code_now(db_engine, secret, steps=-2))

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MFA_CODE"
    assert credential_of(db_engine, user).mfa_enabled is False
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_ENROLLMENT_REQUIRED"}
    events = audit_events(db_engine, AuditAction.MFA_ENROLLED, user)
    assert (events[-1].outcome, events[-1].details) == (
        AuditOutcome.FAILURE,
        {"reason": "INVALID_CODE", "method": "TOTP"},
    )


def test_reused_code_is_rejected(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)
    secret = enable_mfa(db_engine, settings, user)
    code = code_now(db_engine, secret)
    assert verify(pending_client(new_client, user), code=code).status_code == 200

    response = verify(pending_client(new_client, user), code=code)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MFA_CODE"


def test_confirmation_code_cannot_be_reused_at_login(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.STAFF)
    client = new_client()
    login_as(client, user)
    secret = enrol(client)["secret"]
    code = code_now(db_engine, secret)
    assert verify(client, code=code).status_code == 200

    response = verify(pending_client(new_client, user), code=code)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MFA_CODE"


@pytest.mark.parametrize("role", [Role.STAFF, Role.PATIENT])
def test_unconfirmed_enrolment_survives_logout(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine, role: Role
) -> None:
    user = make_user(role)
    client = new_client()
    login_as(client, user)
    secret = enrol(client)["secret"]
    assert client.post("/api/v1/auth/logout").status_code == 204

    client = new_client()
    expected = "ACTIVE" if role is Role.PATIENT else "MFA_ENROLLMENT_REQUIRED"
    assert login_as(client, user).json()["state"] == expected

    # The stored secret can still be confirmed, or replaced by a new enrolment.
    response = verify(client, code=code_now(db_engine, secret))
    assert response.status_code == 200
    assert response.json()["session"]["state"] == "ACTIVE"


def test_concurrent_verifications_accept_one_code_once(
    api_app: FastAPI,
    new_client: ClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    settings: Settings,
) -> None:
    user = make_user(Role.STAFF)
    secret = enable_mfa(db_engine, settings, user)
    clients = [pending_client(new_client, user) for _ in range(2)]
    code = code_now(db_engine, secret)

    # Hold the credential row, so both requests are inside the endpoint before either checks.
    with Session(db_engine) as blocker, blocker.begin():
        blocker.execute(select(Credential).where(Credential.user_id == user.id).with_for_update())
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(verify, c, code=code) for c in clients]
            wait_until_waiting_for_locks(db_engine, 2)
            blocker.rollback()
            statuses = sorted(f.result().status_code for f in futures)

    assert statuses == [200, 400]


def test_recovery_code_works_exactly_once(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.ADMIN)
    client = new_client()
    login_as(client, user)
    _, codes = confirm_enrolment(client, db_engine)

    response = verify(pending_client(new_client, user), recoveryCode=codes[3])

    assert response.status_code == 200
    assert response.json()["session"]["state"] == "ACTIVE"
    assert "recoveryCodes" not in response.json()
    used = [row for row in recovery_code_rows(db_engine, user) if row.used_at is not None]
    assert len(used) == 1
    [event] = audit_events(db_engine, AuditAction.MFA_RECOVERY_CODE_USED, user)
    assert (event.outcome, event.details) == (AuditOutcome.SUCCESS, {"remaining": 9})

    again = verify(pending_client(new_client, user), recoveryCode=codes[3])
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "INVALID_MFA_CODE"
    other = verify(pending_client(new_client, user), recoveryCode=codes[4])
    assert other.status_code == 200


def _end_session(engine: Engine, token: str, how: str) -> None:
    """What a concurrent request did to the session while this verify waited for the locks."""
    row = session_row(engine, token)
    assert row is not None
    if how == "logged_out":
        change_session(engine, token, token_hash=secrets.token_bytes(32))  # gone for this token
    elif how == "rotated_by_another_tab":
        change_session(engine, token, token_hash=secrets.token_bytes(32), state=SessionState.ACTIVE)
    else:  # expired: the password was entered more than five minutes ago
        shift = row.expires_at - row.created_at + timedelta(seconds=1)
        change_session(
            engine, token, created_at=row.created_at - shift, expires_at=row.expires_at - shift
        )


@pytest.mark.parametrize("how", ["logged_out", "rotated_by_another_tab", "expired"])
def test_verify_does_not_complete_a_session_that_changed_meanwhile(
    how: str,
    new_client: ClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = make_user(Role.ADMIN)
    client = new_client()
    login_as(client, user)
    _, codes = confirm_enrolment(client, db_engine)
    pending = pending_client(new_client, user)
    token = pending.cookies[COOKIE_NAME]

    lock_credential = mfa_repo.lock_credential

    def lock_after_the_session_changed(db: Session, user_id: uuid.UUID) -> Credential | None:
        _end_session(db_engine, token, how)
        return lock_credential(db, user_id)

    monkeypatch.setattr(mfa_repo, "lock_credential", lock_after_the_session_changed)
    response = verify(pending, recoveryCode=codes[0])

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"
    assert "set-cookie" not in response.headers
    # Rolled back: the recovery code is still unused and no success was audited.
    assert all(row.used_at is None for row in recovery_code_rows(db_engine, user))
    assert audit_events(db_engine, AuditAction.MFA_RECOVERY_CODE_USED, user) == []


def test_recovery_code_outside_login_is_rejected(
    client: TestClient, make_user: UserFactory, db_engine: Engine
) -> None:
    """ACTIVE with an unconfirmed secret: recovery codes only complete a login (BR-07)."""
    user = make_user(Role.PATIENT)
    login_as(client, user)
    enrol(client)

    response = verify(client, recoveryCode="abcde-fghij")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MFA_CODE"
    assert credential_of(db_engine, user).mfa_enabled is False


def test_recovery_code_in_active_with_mfa_enabled_is_409(
    new_client: ClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.PATIENT)
    client = new_client()
    login_as(client, user)
    _, codes = confirm_enrolment(client, db_engine)

    response = verify(client, recoveryCode=codes[0])

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MFA_ALREADY_ENABLED"
    assert all(row.used_at is None for row in recovery_code_rows(db_engine, user))


def test_recovery_code_in_enrolment_is_400(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.STAFF)
    client = client_as(user, SessionState.MFA_ENROLLMENT_REQUIRED)
    enrol(client)

    response = verify(client, recoveryCode="abcde-fghij")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MFA_CODE"
    assert credential_of(db_engine, user).mfa_enabled is False


def test_verify_without_secret_is_409_mfa_not_enabled(
    client_as: SessionClientFactory, make_user: UserFactory
) -> None:
    for user, state in (
        (make_user(Role.PATIENT), SessionState.ACTIVE),
        (make_user(Role.STAFF), SessionState.MFA_ENROLLMENT_REQUIRED),
    ):
        response = verify(client_as(user, state), code="123456")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "MFA_NOT_ENABLED"


def test_verify_with_mfa_enabled_in_active_is_409(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.STAFF)
    secret = enable_mfa(db_engine, settings, user)

    response = verify(client_as(user), code=code_now(db_engine, secret))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MFA_ALREADY_ENABLED"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"code": "123456", "recoveryCode": "abcde-fghij"},
        {"code": "12345"},
        {"code": 123456},
        {"recoveryCode": "ABCDE-FGHIJ"},
        {"code": "123456", "extra": "x"},
    ],
)
def test_verify_body_needs_exactly_one_valid_field(
    client_as: SessionClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    settings: Settings,
    body: dict[str, object],
) -> None:
    user = make_user(Role.STAFF)
    enable_mfa(db_engine, settings, user)

    response = client_as(user, SessionState.MFA_PENDING).post("/api/v1/auth/mfa/verify", json=body)

    assert response.status_code == 422


def contains_code(text: str, code: str) -> bool:
    """The 6-digit code as a number of its own: log records are full of long numbers (`created`,
    `thread`, `process` …) that would otherwise contain a random code now and then."""
    return re.search(rf"(?<![\d.]){code}(?!\d)", text) is not None


def test_secret_encrypted_with_another_key_fails_generically(
    new_client: ClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    user = make_user(Role.STAFF)
    other_key = Settings.model_construct(
        mfa_encryption_key=SecretStr(base64.urlsafe_b64encode(b"x" * 32).decode())
    )
    secret = enable_mfa(db_engine, other_key, user)
    client = pending_client(new_client, user)
    code = code_now(db_engine, secret)

    with caplog.at_level(logging.DEBUG):
        response = verify(client, code=code)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_PENDING"}
    text = " ".join(str(record.__dict__) for record in caplog.records)
    assert secret not in text
    assert not contains_code(text, code)


def test_mfa_audit_and_logs_never_contain_secrets(
    new_client: ClientFactory,
    make_user: UserFactory,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    user = make_user(Role.STAFF)
    with caplog.at_level(logging.DEBUG):
        client = new_client()
        login_as(client, user)
        secret = enrol(client)["secret"]
        first = code_now(db_engine, secret)
        assert verify(client, code=first).status_code == 200
        codes = enroll(client)  # 409, audited
        client.post("/api/v1/auth/logout")
        pending = pending_client(new_client, user)
        verify(pending, code=first)  # reused, 400
        verify(pending, recoveryCode="aaaaa-aaaaa")  # wrong, 400

    assert codes.status_code == 409
    logged = " ".join(str(record.__dict__) for record in caplog.records)
    with Session(db_engine) as session:
        details = " ".join(
            str(event.details)
            for event in session.scalars(
                select(AuditEvent).where(AuditEvent.target == f"user:{user.id}")
            )
        )
    for text in (logged, details):
        assert secret not in text
        assert not contains_code(text, first)
        assert "aaaaa-aaaaa" not in text
        assert PASSWORD not in text


# ---------- Rate limit (BR-03, #76) ----------

MFA_LOCKOUT = timedelta(minutes=15)


def wrong_code(engine: Engine, secret: str) -> str:
    return f"{(int(code_now(engine, secret)) + 500_000) % 1_000_000:06d}"


def fail_mfa(client: TestClient, engine: Engine, secret: str, times: int) -> list[Response]:
    return [verify(client, code=wrong_code(engine, secret)) for _ in range(times)]


@pytest.fixture
def mfa_user(make_user: UserFactory, db_engine: Engine, settings: Settings) -> tuple[User, str]:
    user = make_user(Role.STAFF)
    return user, enable_mfa(db_engine, settings, user)


def test_sixth_wrong_code_is_429_with_retry_after(
    new_client: ClientFactory, db_engine: Engine, mfa_user: tuple[User, str]
) -> None:
    user, secret = mfa_user
    client = pending_client(new_client, user)

    responses = fail_mfa(client, db_engine, secret, 6)

    assert [r.status_code for r in responses[:5]] == [400] * 5
    assert_rate_limited(responses[5], MFA_LOCKOUT)


def test_correct_code_is_429_while_locked(
    new_client: ClientFactory, db_engine: Engine, mfa_user: tuple[User, str]
) -> None:
    user, secret = mfa_user
    client = pending_client(new_client, user)
    fail_mfa(client, db_engine, secret, 5)

    response = verify(client, code=code_now(db_engine, secret))

    assert_rate_limited(response, MFA_LOCKOUT)
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_PENDING"}
    assert credential_of(db_engine, user).totp_last_step is None


def test_logout_and_login_do_not_reset_the_mfa_counter(
    new_client: ClientFactory, db_engine: Engine, mfa_user: tuple[User, str]
) -> None:
    user, secret = mfa_user
    first = pending_client(new_client, user)
    fail_mfa(first, db_engine, secret, 4)
    assert first.post("/api/v1/auth/logout").status_code == 204

    second = pending_client(new_client, user)
    responses = fail_mfa(second, db_engine, secret, 2)

    assert responses[0].status_code == 400
    assert_rate_limited(responses[1], MFA_LOCKOUT)


def test_success_resets_the_mfa_counter(
    new_client: ClientFactory, db_engine: Engine, mfa_user: tuple[User, str]
) -> None:
    user, secret = mfa_user
    client = pending_client(new_client, user)
    fail_mfa(client, db_engine, secret, 4)
    assert verify(client, code=code_now(db_engine, secret)).status_code == 200

    assert counter_row(db_engine, str(user.id), RateLimitScope.MFA_VERIFICATION_USER) is None


def test_mfa_lockout_ends_after_the_lockout_time(
    new_client: ClientFactory, db_engine: Engine, mfa_user: tuple[User, str]
) -> None:
    user, secret = mfa_user
    client = pending_client(new_client, user)
    fail_mfa(client, db_engine, secret, 5)
    assert_rate_limited(verify(client, code=code_now(db_engine, secret)), MFA_LOCKOUT)

    move_counter_back(db_engine, str(user.id), MFA_LOCKOUT, RateLimitScope.MFA_VERIFICATION_USER)

    assert verify(client, code=code_now(db_engine, secret)).status_code == 200


def test_wrong_recovery_codes_count_too(
    new_client: ClientFactory, db_engine: Engine, mfa_user: tuple[User, str]
) -> None:
    user, _ = mfa_user
    client = pending_client(new_client, user)

    responses = [verify(client, recoveryCode="aaaaa-aaaaa") for _ in range(6)]

    assert [r.status_code for r in responses[:5]] == [400] * 5
    assert_rate_limited(responses[5], MFA_LOCKOUT)


def test_409_answers_are_not_counted(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.PATIENT)
    client = client_as(user)

    statuses = {verify(client, code="123456").status_code for _ in range(7)}

    assert statuses == {409}
    # The limiter keeps a row per key; nothing was counted on it.
    counter = counter_row(db_engine, str(user.id), RateLimitScope.MFA_VERIFICATION_USER)
    assert counter is None or (counter.attempts, counter.locked_until) == (0, None)


def test_rate_limited_verification_is_audited_without_the_code(
    new_client: ClientFactory, db_engine: Engine, mfa_user: tuple[User, str]
) -> None:
    user, secret = mfa_user
    client = pending_client(new_client, user)
    fail_mfa(client, db_engine, secret, 5)
    code = code_now(db_engine, secret)

    verify(client, code=code)

    events = audit_events(db_engine, AuditAction.MFA_VERIFIED, user)
    assert len(events) == 6
    assert (events[-1].outcome, events[-1].details) == (
        AuditOutcome.FAILURE,
        {"reason": "RATE_LIMITED"},
    )
    assert code not in str([event.details for event in events])


# ---------- Optional MFA offer for patients (BR-26) ----------


def decline(client: TestClient) -> Response:
    return client.post("/api/v1/auth/mfa/decline")


def declined_at(engine: Engine, user: User) -> object:
    with Session(engine) as session:
        return session.get_one(User, user.id).mfa_offer_declined_at


def test_new_patient_has_mfa_offer_pending(client: TestClient, make_user: UserFactory) -> None:
    response = login_as(client, make_user(Role.PATIENT))

    assert response.json()["user"]["mfaOfferPending"] is True
    assert client.get("/api/v1/auth/me").json()["user"]["mfaOfferPending"] is True


def test_offer_ends_after_enrolment(
    client: TestClient, make_user: UserFactory, db_engine: Engine
) -> None:
    login_as(client, make_user(Role.PATIENT))

    response = confirm_enrolment_response(client, db_engine)

    assert "mfaOfferPending" not in response["session"]["user"]
    assert "mfaOfferPending" not in client.get("/api/v1/auth/me").json()["user"]


def test_offer_survives_an_unconfirmed_enrolment(
    new_client: ClientFactory, make_user: UserFactory
) -> None:
    user = make_user(Role.PATIENT)
    client = new_client()
    login_as(client, user)
    enrol(client)
    client.post("/api/v1/auth/logout")

    client = new_client()
    login_as(client, user)

    assert client.get("/api/v1/auth/me").json()["user"]["mfaOfferPending"] is True


def test_decline_is_204_and_idempotent(
    client: TestClient, make_user: UserFactory, db_engine: Engine
) -> None:
    user = make_user(Role.PATIENT)
    login_as(client, user)

    first = decline(client)
    when = declined_at(db_engine, user)
    second = decline(client)

    assert (first.status_code, second.status_code) == (204, 204)
    assert when is not None
    assert declined_at(db_engine, user) == when
    assert "mfaOfferPending" not in client.get("/api/v1/auth/me").json()["user"]


@pytest.mark.parametrize("role", PRACTICE_ROLES)
def test_practice_roles_cannot_decline(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, role: Role
) -> None:
    user = make_user(role)

    response = decline(client_as(user))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert declined_at(db_engine, user) is None


def test_decline_before_mfa_is_done_is_mfa_required(
    client_as: SessionClientFactory, make_user: UserFactory, db_engine: Engine, settings: Settings
) -> None:
    user = make_user(Role.PATIENT)
    enable_mfa(db_engine, settings, user)

    response = decline(client_as(user, SessionState.MFA_PENDING))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "MFA_REQUIRED"


def test_declined_patient_can_still_enrol(
    client: TestClient, make_user: UserFactory, db_engine: Engine
) -> None:
    login_as(client, make_user(Role.PATIENT))
    assert decline(client).status_code == 204

    _, codes = confirm_enrolment(client, db_engine)

    assert len(codes) == 10
    assert client.get("/api/v1/auth/me").json()["user"]["mfaEnabled"] is True


@pytest.mark.parametrize("role", PRACTICE_ROLES)
def test_practice_roles_never_get_mfa_offer_pending(
    client_as: SessionClientFactory, make_user: UserFactory, role: Role
) -> None:
    me = client_as(make_user(role)).get("/api/v1/auth/me").json()

    assert me["state"] == "ACTIVE"
    assert "mfaOfferPending" not in me["user"]
