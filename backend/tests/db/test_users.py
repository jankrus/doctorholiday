"""User management (#18): list users (A15), change role (A17), deactivate (A18), reactivate (A33),
reset another user's MFA (A25) and delete the own patient account (A24).

Who may call which operation is the role x endpoint matrix in `test_permissions.py`; this module
tests the rules: BR-13, BR-15, BR-16 and the role assignment rules in roles-and-permissions.md.
"""

import logging
import random
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from doctorholiday.auth.passwords import hash_password
from doctorholiday.auth.sessions import COOKIE_NAME
from doctorholiday.models import (
    AdminBootstrap,
    AppointmentStatus,
    AuditAction,
    AuditEvent,
    AuditOutcome,
    Credential,
    RecoveryCode,
    Role,
    User,
    UserSession,
)
from doctorholiday.repositories import users
from doctorholiday.repositories.users import create_user
from tests import contract
from tests.db.conftest import ClientFactory, UserFactory, database_now
from tests.db.helpers import audit_events, book, get_appointment, wait_until_waiting_for_locks

PASSWORD = "correct horse battery staple"
MFA_SECRET = b"encrypted-totp-secret-for-tests"
USER_FIELDS = {"id", "email", "displayName", "role", "isActive", "mfaEnabled", "createdAt"}


# ---------- Helpers ----------


def target(user: User) -> str:
    return f"user:{user.id}"


def reload(engine: Engine, user: User) -> User:
    with Session(engine) as session:
        return session.get_one(User, user.id)


def session_count(engine: Engine, user: User) -> int:
    with Session(engine) as session:
        return session.scalar(
            select(func.count()).select_from(UserSession).where(UserSession.user_id == user.id)
        )


def logged_in(client: TestClient) -> bool:
    return client.get("/api/v1/auth/me").status_code == 200


def set_mfa(engine: Engine, user: User, *, enabled: bool, recovery_codes: int = 0) -> None:
    """MFA data as the enrolment (#21) would leave it: a secret, confirmed or not, and codes."""
    with Session(engine) as session, session.begin():
        session.execute(
            update(Credential)
            .where(Credential.user_id == user.id)
            .values(mfa_secret_enc=MFA_SECRET, mfa_enabled=enabled, totp_last_step=1)
        )
        for _ in range(recovery_codes):
            session.add(RecoveryCode(user_id=user.id, code_hash=f"$argon2id$code-{uuid.uuid4()}"))


def credential(engine: Engine, user: User) -> Credential | None:
    with Session(engine) as session:
        return session.get(Credential, user.id)


def recovery_code_count(engine: Engine, user: User) -> int:
    with Session(engine) as session:
        return session.scalar(
            select(func.count()).select_from(RecoveryCode).where(RecoveryCode.user_id == user.id)
        )


@contextmanager
def only_active_admins(engine: Engine, *admins: User) -> Iterator[None]:
    """Every other admin of the shared test database deactivated for the duration of a test, so
    the last-admin rule (BR-15) can be tested. Restored afterwards."""
    keep = {admin.id for admin in admins}
    with Session(engine) as session, session.begin():
        others = session.scalars(
            update(User)
            .where(User.role == Role.ADMIN, User.is_active.is_(True), User.id.not_in(keep))
            .values(is_active=False)
            .returning(User.id)
        ).all()
    try:
        yield
    finally:
        with Session(engine) as session, session.begin():
            session.execute(update(User).where(User.id.in_(others)).values(is_active=True))


def change_role(client: TestClient, user: User, role: str) -> Any:
    return client.patch(f"/api/v1/users/{user.id}/role", json={"role": role})


def error_code(response: Any) -> str:
    return response.json()["error"]["code"]


@pytest.fixture
def admin(make_committed_user: UserFactory) -> User:
    return make_committed_user(Role.ADMIN)


@pytest.fixture
def as_admin(client_as: ClientFactory, admin: User) -> TestClient:
    return client_as(admin)


@pytest.fixture
def bootstrapped(db_engine: Engine, admin: User) -> Iterator[None]:
    """The first-admin bootstrap is done, so a login in these tests never becomes ADMIN (#15).
    Restored afterwards, because test_seed.py expects the state of a fresh database."""
    with Session(db_engine) as session:
        before = session.get_one(AdminBootstrap, 1)
    with Session(db_engine) as session, session.begin():
        session.execute(
            update(AdminBootstrap)
            .where(AdminBootstrap.id == 1)
            .values(bootstrapped=True, admin_id=admin.id, bootstrapped_at=func.now())
        )
    yield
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


@pytest.fixture
def make_user_with_password(db_engine: Engine) -> UserFactory:
    """A committed user whose password is PASSWORD (a real Argon2id hash), for real logins."""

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


@pytest.fixture
def login_client(api_app: FastAPI) -> Iterator[TestClient]:
    """A client without a session and with an IP of its own, so login limits of other tests
    never apply."""
    ip = f"10.{random.randrange(256)}.{random.randrange(256)}.{random.randrange(1, 255)}"  # noqa: S311
    with TestClient(api_app, base_url="https://testserver", client=(ip, 50000)) as client:
        yield contract.install(client)


def log_in(client: TestClient, user: User) -> Any:
    return client.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})


# ---------- A15 list users ----------


def test_the_list_has_the_contract_fields_only_and_is_not_cached(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    staff = make_committed_user(Role.STAFF)
    set_mfa(db_engine, staff, enabled=True, recovery_codes=2)

    response = as_admin.get("/api/v1/users", params={"role": "STAFF", "limit": 100})

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert body["limit"] == 100
    assert body["offset"] == 0
    assert all(set(item) <= USER_FIELDS for item in body["items"])
    assert all(item["role"] == "STAFF" for item in body["items"])
    # No password hash, MFA secret or recovery code anywhere in the response.
    assert "argon2" not in response.text
    assert MFA_SECRET.decode() not in response.text


def _all_pages(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = client.get("/api/v1/users", params={**params, "limit": 100, "offset": offset})
        assert page.status_code == 200
        items += page.json()["items"]
        offset += 100
        if offset >= page.json()["total"]:
            return items


def test_the_list_filters_by_role_and_state_sorted_by_creation(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    first = make_committed_user(Role.DOCTOR)
    second = make_committed_user(Role.DOCTOR)
    inactive = make_committed_user(Role.DOCTOR)
    with Session(db_engine) as session, session.begin():
        session.execute(update(User).where(User.id == inactive.id).values(is_active=False))
    staff = make_committed_user(Role.STAFF)
    set_mfa(db_engine, second, enabled=True)

    active = _all_pages(as_admin, role="DOCTOR", isActive="true")
    ids = [item["id"] for item in active]
    assert str(first.id) in ids
    assert ids.index(str(first.id)) < ids.index(str(second.id))
    assert str(inactive.id) not in ids
    assert str(staff.id) not in ids
    created = [item["createdAt"] for item in active]
    assert created == sorted(created)
    by_id = {item["id"]: item for item in active}
    assert by_id[str(first.id)]["mfaEnabled"] is False
    assert by_id[str(second.id)]["mfaEnabled"] is True
    assert by_id[str(first.id)]["email"] == first.email

    inactive_ids = [item["id"] for item in _all_pages(as_admin, role="DOCTOR", isActive="false")]
    assert str(inactive.id) in inactive_ids
    assert str(first.id) not in inactive_ids


@pytest.mark.parametrize("params", [{"role": "NURSE"}, {"isActive": "maybe"}, {"limit": 101}])
def test_invalid_list_filters_are_rejected(as_admin: TestClient, params: dict[str, Any]) -> None:
    response = as_admin.get("/api/v1/users", params=params)

    assert response.status_code == 422
    assert error_code(response) == "VALIDATION_ERROR"


# ---------- A17 change role ----------


def test_a_role_change_ends_every_session_of_the_user(
    as_admin: TestClient,
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    admin: User,
    db_engine: Engine,
) -> None:
    staff = make_committed_user(Role.STAFF)
    staff_client = client_as(staff)
    client_as(staff)  # a second device
    assert logged_in(staff_client)

    response = change_role(as_admin, staff, "DOCTOR")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json()) <= USER_FIELDS
    assert response.json()["role"] == "DOCTOR"
    assert reload(db_engine, staff).role is Role.DOCTOR
    assert not logged_in(staff_client)
    assert session_count(db_engine, staff) == 0
    assert logged_in(as_admin)
    [event] = audit_events(db_engine, AuditAction.ROLE_CHANGED, target(staff))
    assert event.actor_id == admin.id
    assert event.outcome is AuditOutcome.SUCCESS
    assert event.details == {"oldRole": "STAFF", "newRole": "DOCTOR"}


def test_a_patient_is_never_promoted(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)

    response = change_role(as_admin, patient, "STAFF")

    assert response.status_code == 409
    assert error_code(response) == "ROLE_CHANGE_NOT_ALLOWED"
    assert reload(db_engine, patient).role is Role.PATIENT
    [event] = audit_events(db_engine, AuditAction.ROLE_CHANGED, target(patient))
    assert event.outcome is AuditOutcome.FAILURE
    assert event.details == {"reason": "ROLE_CHANGE_NOT_ALLOWED"}


@pytest.mark.parametrize(
    "body", [{"role": "PATIENT"}, {"role": "admin"}, {}, {"role": "STAFF", "isActive": True}]
)
def test_patient_and_unknown_roles_are_invalid(
    as_admin: TestClient, make_committed_user: UserFactory, body: dict[str, Any]
) -> None:
    staff = make_committed_user(Role.STAFF)

    response = as_admin.patch(f"/api/v1/users/{staff.id}/role", json=body)

    assert response.status_code == 422
    assert error_code(response) == "VALIDATION_ERROR"


def test_the_same_role_again_is_a_conflict(
    as_admin: TestClient, client_as: ClientFactory, make_committed_user: UserFactory
) -> None:
    doctor = make_committed_user(Role.DOCTOR)
    doctor_client = client_as(doctor)

    response = change_role(as_admin, doctor, "DOCTOR")

    assert response.status_code == 409
    assert error_code(response) == "CONFLICT"
    assert logged_in(doctor_client)


def test_a_deactivated_account_can_get_another_role(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    staff = make_committed_user(Role.STAFF)
    assert as_admin.post(f"/api/v1/users/{staff.id}/deactivate").status_code == 200

    response = change_role(as_admin, staff, "DOCTOR")

    assert response.status_code == 200
    assert response.json()["isActive"] is False
    assert reload(db_engine, staff).role is Role.DOCTOR


# ---------- Last admin (BR-15) ----------


def test_the_last_active_admin_can_be_neither_demoted_nor_deactivated(
    as_admin: TestClient, admin: User, db_engine: Engine
) -> None:
    with only_active_admins(db_engine, admin):
        demoted = change_role(as_admin, admin, "STAFF")
        deactivated = as_admin.post(f"/api/v1/users/{admin.id}/deactivate")

    assert demoted.status_code == 409
    assert error_code(demoted) == "LAST_ADMIN"
    assert deactivated.status_code == 409
    assert error_code(deactivated) == "LAST_ADMIN"
    assert reload(db_engine, admin).role is Role.ADMIN
    assert reload(db_engine, admin).is_active
    assert logged_in(as_admin)
    reasons = [
        event.details
        for action in (AuditAction.ROLE_CHANGED, AuditAction.USER_DEACTIVATED)
        for event in audit_events(db_engine, action, target(admin))
    ]
    assert reasons == [{"reason": "LAST_ADMIN"}] * 2


def test_an_inactive_admin_does_not_count(
    as_admin: TestClient, admin: User, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    other = make_committed_user(Role.ADMIN)
    with only_active_admins(db_engine, admin, other):
        assert as_admin.post(f"/api/v1/users/{other.id}/deactivate").status_code == 200

        response = change_role(as_admin, admin, "STAFF")

    assert response.status_code == 409
    assert error_code(response) == "LAST_ADMIN"


def test_an_admin_can_demote_themselves_if_another_admin_remains(
    as_admin: TestClient, admin: User, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    other = make_committed_user(Role.ADMIN)
    with only_active_admins(db_engine, admin, other):
        response = change_role(as_admin, admin, "STAFF")

    assert response.status_code == 200
    assert response.json()["role"] == "STAFF"
    # Logged out: the own session is gone and the cookie is cleared.
    assert COOKIE_NAME in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert session_count(db_engine, admin) == 0


def test_an_admin_can_deactivate_themselves_if_another_admin_remains(
    as_admin: TestClient, admin: User, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    other = make_committed_user(Role.ADMIN)
    with only_active_admins(db_engine, admin, other):
        response = as_admin.post(f"/api/v1/users/{admin.id}/deactivate")

    assert response.status_code == 200
    assert response.json()["isActive"] is False
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert session_count(db_engine, admin) == 0


@pytest.mark.parametrize("second", ["demote", "deactivate"])
def test_two_concurrent_requests_cannot_remove_the_last_admin(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine, second: str
) -> None:
    """Two admins each remove one admin at the same time: the first transaction demotes admin A
    and holds its locks; admin B's own request waits for them, then sees only itself left."""
    admin_a = make_committed_user(Role.ADMIN)
    admin_b = make_committed_user(Role.ADMIN)
    client_b = client_as(admin_b)

    with only_active_admins(db_engine, admin_a, admin_b):
        first = Session(db_engine)
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            first.begin()
            assert users.lock_active_admins(first) == {admin_a.id, admin_b.id}
            row = users.lock_existing_user(first, admin_a.id)
            assert row is not None
            row.role = Role.STAFF
            first.flush()

            if second == "demote":
                pending = pool.submit(change_role, client_b, admin_b, "STAFF")
            else:
                pending = pool.submit(client_b.post, f"/api/v1/users/{admin_b.id}/deactivate")
            wait_until_waiting_for_locks(db_engine)
            first.commit()
            response = pending.result(timeout=10)
        finally:
            # On any failure, release the locks before waiting for the request, or it never ends.
            first.close()
            pool.shutdown(wait=True)

        with Session(db_engine) as session:
            admins = session.scalars(
                select(User.id).where(User.role == Role.ADMIN, User.is_active.is_(True))
            ).all()

    assert response.status_code == 409
    assert error_code(response) == "LAST_ADMIN"
    assert admins == [admin_b.id]


def test_concurrent_mutual_demotions_leave_exactly_one_admin(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    """Two admins demote each other at the same moment, through the API (no deadlock either)."""
    admin_a = make_committed_user(Role.ADMIN)
    admin_b = make_committed_user(Role.ADMIN)
    client_a, client_b = client_as(admin_a), client_as(admin_b)
    ready = threading.Barrier(2)

    def demote(client: TestClient, other: User) -> int:
        ready.wait(timeout=5)
        return change_role(client, other, "DOCTOR").status_code

    with only_active_admins(db_engine, admin_a, admin_b):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(pool.map(demote, [client_a, client_b], [admin_b, admin_a], timeout=10))
        with Session(db_engine) as session:
            admins = session.scalars(
                select(User.id).where(User.role == Role.ADMIN, User.is_active.is_(True))
            ).all()

    assert len(admins) == 1
    # The winner demoted the other one and deleted their sessions, so the loser either got 401
    # (it had not authenticated yet) or 403 (it was no longer an admin once it had the locks).
    assert results[0] == 200
    assert results[1] in {401, 403}


def _pending_admin_action(client: TestClient, action: str, user: User) -> Any:
    if action == "promote":
        return change_role(client, user, "ADMIN")
    if action == "mfa/reset":
        return client.post(f"/api/v1/users/{user.id}/mfa/reset")
    return client.post(f"/api/v1/users/{user.id}/{action}")


@pytest.mark.parametrize("action", ["promote", "deactivate", "reactivate", "mfa/reset"])
def test_an_admin_demoted_meanwhile_cannot_finish_a_pending_action(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine, action: str
) -> None:
    """Admin A's request has passed the role check and waits for the admin locks while another
    transaction demotes A. Once that commits, A's request must not act with the lost role."""
    admin_a = make_committed_user(Role.ADMIN)
    admin_b = make_committed_user(Role.ADMIN)
    staff = make_committed_user(Role.STAFF)
    if action == "reactivate":
        with Session(db_engine) as session, session.begin():
            session.execute(update(User).where(User.id == staff.id).values(is_active=False))
    if action == "mfa/reset":
        set_mfa(db_engine, staff, enabled=True, recovery_codes=1)
    client_a = client_as(admin_a)
    before = reload(db_engine, staff)

    with only_active_admins(db_engine, admin_a, admin_b):
        first = Session(db_engine)
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            first.begin()
            assert users.lock_active_admins(first) == {admin_a.id, admin_b.id}
            row = users.lock_existing_user(first, admin_a.id)
            assert row is not None
            row.role = Role.STAFF
            first.flush()

            pending = pool.submit(_pending_admin_action, client_a, action, staff)
            wait_until_waiting_for_locks(db_engine)
            first.commit()
            response = pending.result(timeout=10)
        finally:
            first.close()
            pool.shutdown(wait=True)

    assert response.status_code == 403
    assert error_code(response) == "FORBIDDEN"
    after = reload(db_engine, staff)
    assert (after.role, after.is_active) == (before.role, before.is_active)
    if action == "mfa/reset":
        assert credential(db_engine, staff).mfa_enabled is True  # type: ignore[union-attr]
        assert recovery_code_count(db_engine, staff) == 1
    with Session(db_engine) as session:
        [event] = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == AuditAction.ACCESS_DENIED, AuditEvent.actor_id == admin_a.id
            )
        ).all()
    assert event.outcome is AuditOutcome.DENIED
    assert event.details is not None
    assert event.details["reason"] == "NOT_ADMIN"


# ---------- A18 deactivate, A33 reactivate ----------


def test_deactivation_ends_sessions_and_reactivation_restores_role_and_password(
    as_admin: TestClient,
    login_client: TestClient,
    make_user_with_password: UserFactory,
    bootstrapped: None,
    db_engine: Engine,
) -> None:
    doctor = make_user_with_password(Role.DOCTOR)
    assert log_in(login_client, doctor).status_code == 200
    old_cookie = login_client.cookies[COOKIE_NAME]

    deactivated = as_admin.post(f"/api/v1/users/{doctor.id}/deactivate")

    assert deactivated.status_code == 200
    assert deactivated.headers["Cache-Control"] == "no-store"
    assert deactivated.json()["isActive"] is False
    assert not logged_in(login_client)
    assert session_count(db_engine, doctor) == 0
    login_client.cookies.clear()
    assert log_in(login_client, doctor).status_code == 401

    reactivated = as_admin.post(f"/api/v1/users/{doctor.id}/reactivate")

    assert reactivated.status_code == 200
    assert reactivated.headers["Cache-Control"] == "no-store"
    assert reactivated.json()["isActive"] is True
    assert reactivated.json()["role"] == "DOCTOR"
    # No session comes back ...
    login_client.cookies.set(COOKIE_NAME, old_cookie)
    assert not logged_in(login_client)
    login_client.cookies.clear()
    # ... but the old password works again, with the old role.
    login = log_in(login_client, doctor)
    assert login.status_code == 200
    # A doctor without MFA must enrol first (BR-05); the role is the old one.
    assert login.json() == {"state": "MFA_ENROLLMENT_REQUIRED"}
    with Session(db_engine) as session:
        assert session.get_one(User, doctor.id).role is Role.DOCTOR
    for action in (AuditAction.USER_DEACTIVATED, AuditAction.USER_REACTIVATED):
        [event] = audit_events(db_engine, action, target(doctor))
        assert event.outcome is AuditOutcome.SUCCESS


def test_reactivation_keeps_mfa(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    staff = make_committed_user(Role.STAFF)
    set_mfa(db_engine, staff, enabled=True, recovery_codes=3)
    as_admin.post(f"/api/v1/users/{staff.id}/deactivate")

    response = as_admin.post(f"/api/v1/users/{staff.id}/reactivate")

    assert response.json()["mfaEnabled"] is True
    assert recovery_code_count(db_engine, staff) == 3


def test_reactivating_an_active_and_deactivating_an_inactive_account_are_conflicts(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    staff = make_committed_user(Role.STAFF)

    reactivated = as_admin.post(f"/api/v1/users/{staff.id}/reactivate")
    as_admin.post(f"/api/v1/users/{staff.id}/deactivate")
    deactivated_again = as_admin.post(f"/api/v1/users/{staff.id}/deactivate")

    assert reactivated.status_code == 409
    assert error_code(reactivated) == "CONFLICT"
    assert deactivated_again.status_code == 409
    assert error_code(deactivated_again) == "CONFLICT"
    [event] = audit_events(db_engine, AuditAction.USER_REACTIVATED, target(staff))
    assert event.details == {"reason": "CONFLICT"}


def test_a_patient_can_be_deactivated(
    as_admin: TestClient, client_as: ClientFactory, make_committed_user: UserFactory
) -> None:
    patient = make_committed_user(Role.PATIENT)
    patient_client = client_as(patient)

    response = as_admin.post(f"/api/v1/users/{patient.id}/deactivate")

    assert response.status_code == 200
    assert not logged_in(patient_client)


# ---------- A25 reset MFA ----------


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "unconfirmed"])
def test_an_mfa_reset_deletes_secret_recovery_codes_and_sessions(
    as_admin: TestClient,
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    admin: User,
    db_engine: Engine,
    enabled: bool,
) -> None:
    staff = make_committed_user(Role.STAFF)
    set_mfa(db_engine, staff, enabled=enabled, recovery_codes=10 if enabled else 0)
    staff_client = client_as(staff)

    response = as_admin.post(f"/api/v1/users/{staff.id}/mfa/reset")

    assert response.status_code == 204
    row = credential(db_engine, staff)
    assert row is not None
    assert row.mfa_secret_enc is None
    assert row.mfa_enabled is False
    assert row.totp_last_step is None
    assert row.password_hash.startswith("$argon2id$")  # the password stays
    assert recovery_code_count(db_engine, staff) == 0
    assert not logged_in(staff_client)
    assert reload(db_engine, staff).role is Role.STAFF
    [event] = audit_events(db_engine, AuditAction.MFA_RESET, target(staff))
    assert event.actor_id == admin.id
    assert event.outcome is AuditOutcome.SUCCESS


def test_an_mfa_reset_without_mfa_is_a_conflict(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)

    response = as_admin.post(f"/api/v1/users/{patient.id}/mfa/reset")

    assert response.status_code == 409
    assert error_code(response) == "MFA_NOT_ENABLED"
    [event] = audit_events(db_engine, AuditAction.MFA_RESET, target(patient))
    assert event.outcome is AuditOutcome.FAILURE


def test_an_admin_cannot_reset_their_own_mfa(
    as_admin: TestClient, admin: User, db_engine: Engine
) -> None:
    set_mfa(db_engine, admin, enabled=True, recovery_codes=1)

    response = as_admin.post(f"/api/v1/users/{admin.id}/mfa/reset")

    assert response.status_code == 403
    assert error_code(response) == "FORBIDDEN"
    assert credential(db_engine, admin).mfa_enabled is True  # type: ignore[union-attr]
    assert logged_in(as_admin)
    [event] = audit_events(db_engine, AuditAction.ACCESS_DENIED, target(admin))
    assert event.actor_id == admin.id
    assert event.outcome is AuditOutcome.DENIED
    assert event.details == {"operationId": "resetUserMfa", "reason": "OWN_ACCOUNT"}


# ---------- Unknown and deleted accounts ----------


def _admin_actions(client: TestClient, user_id: object) -> list[Any]:
    return [
        client.patch(f"/api/v1/users/{user_id}/role", json={"role": "STAFF"}),
        client.post(f"/api/v1/users/{user_id}/deactivate"),
        client.post(f"/api/v1/users/{user_id}/reactivate"),
        client.post(f"/api/v1/users/{user_id}/mfa/reset"),
    ]


def test_unknown_ids_are_not_found(as_admin: TestClient) -> None:
    for response in _admin_actions(as_admin, uuid.uuid4()):
        assert response.status_code == 404
        assert error_code(response) == "NOT_FOUND"


# ---------- A24 delete own account ----------


def test_a_wrong_password_leaves_the_account_unchanged(
    client_as: ClientFactory, make_user_with_password: UserFactory, db_engine: Engine
) -> None:
    patient = make_user_with_password(Role.PATIENT)
    client = client_as(patient)

    response = client.post("/api/v1/auth/account/delete", json={"password": "wrong password"})

    assert response.status_code == 403
    assert error_code(response) == "REAUTHENTICATION_FAILED"
    row = reload(db_engine, patient)
    assert row.email == patient.email
    assert row.is_active
    assert row.deleted_at is None
    assert credential(db_engine, patient) is not None
    assert logged_in(client)
    [event] = audit_events(db_engine, AuditAction.ACCOUNT_DELETED, target(patient))
    assert event.outcome is AuditOutcome.FAILURE
    assert event.details == {"reason": "WRONG_PASSWORD"}


def test_repeated_wrong_passwords_are_rate_limited(
    client_as: ClientFactory, make_user_with_password: UserFactory
) -> None:
    patient = make_user_with_password(Role.PATIENT)
    client = client_as(patient)

    for _ in range(5):
        client.post("/api/v1/auth/account/delete", json={"password": "wrong password"})
    response = client.post("/api/v1/auth/account/delete", json={"password": PASSWORD})

    assert response.status_code == 429
    assert error_code(response) == "RATE_LIMITED"
    assert logged_in(client)


def test_deleting_the_own_account_erases_it(
    client_as: ClientFactory,
    as_admin: TestClient,
    make_user_with_password: UserFactory,
    make_committed_user: UserFactory,
    db_engine: Engine,
) -> None:
    patient = make_user_with_password(Role.PATIENT)
    set_mfa(db_engine, patient, enabled=True, recovery_codes=10)
    doctor = make_committed_user(Role.DOCTOR)
    now = database_now(db_engine)
    past = book(db_engine, doctor, patient, now - timedelta(days=7))
    future = book(db_engine, doctor, patient, now + timedelta(days=7))
    client = client_as(patient)
    other_device = client_as(patient)

    response = client.post("/api/v1/auth/account/delete", json={"password": PASSWORD})

    assert response.status_code == 204
    assert response.headers["Cache-Control"] == "no-store"
    assert "Max-Age=0" in response.headers["set-cookie"]
    row = reload(db_engine, patient)
    assert row.email is None
    assert row.display_name is None
    assert row.is_active is False
    assert row.deleted_at is not None
    assert credential(db_engine, patient) is None
    assert recovery_code_count(db_engine, patient) == 0
    assert session_count(db_engine, patient) == 0
    assert not logged_in(other_device)

    # Future appointments are cancelled, past ones stay and keep only the pseudonymous ID.
    cancelled = get_appointment(db_engine, future.id)
    assert cancelled.status is AppointmentStatus.CANCELLED
    assert cancelled.cancelled_by_id == patient.id
    assert get_appointment(db_engine, past.id).status is AppointmentStatus.BOOKED
    staff_view = client_as(make_committed_user(Role.STAFF)).get(
        "/api/v1/appointments", params={"doctorId": str(doctor.id)}
    )
    patients = {item["id"]: item["patient"] for item in staff_view.json()["items"]}
    assert patients[str(past.id)] == {"id": str(patient.id), "deleted": True}

    # A deleted account counts as nonexistent for every admin action and the list.
    for admin_response in _admin_actions(as_admin, patient.id):
        assert admin_response.status_code == 404
    listed = [item["id"] for item in _all_pages(as_admin, role="PATIENT", isActive="false")]
    assert str(patient.id) not in listed

    [deleted] = audit_events(db_engine, AuditAction.ACCOUNT_DELETED, target(patient))
    assert deleted.actor_id == patient.id
    assert deleted.outcome is AuditOutcome.SUCCESS
    [cancellation] = audit_events(
        db_engine, AuditAction.APPOINTMENT_CANCELLED, f"appointment:{future.id}"
    )
    assert cancellation.details == {"reason": "ACCOUNT_DELETED"}


def test_a_deleted_account_cannot_log_in_with_the_old_password(
    client_as: ClientFactory,
    login_client: TestClient,
    make_user_with_password: UserFactory,
    bootstrapped: None,
) -> None:
    patient = make_user_with_password(Role.PATIENT)
    assert (
        client_as(patient)
        .post("/api/v1/auth/account/delete", json={"password": PASSWORD})
        .status_code
        == 204
    )

    assert log_in(login_client, patient).status_code == 401


def test_a_booking_for_a_patient_deleted_meanwhile_is_refused(
    make_committed_user: UserFactory, db_engine: Engine
) -> None:
    """The booking reads the patient before it locks the row; the lock re-checks it (BR-13)."""
    patient = make_committed_user(Role.PATIENT)
    with Session(db_engine) as session, session.begin():
        session.execute(
            update(User)
            .where(User.id == patient.id)
            .values(email=None, display_name=None, is_active=False, deleted_at=func.now())
        )

    with Session(db_engine) as session, session.begin():
        assert users.lock_user(session, patient.id) is False
        assert users.lock_user(session, make_committed_user(Role.PATIENT).id) is True


# ---------- Denials and logs ----------


def test_a_role_denial_is_audited_as_access_denied(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    staff = make_committed_user(Role.STAFF)

    response = client_as(staff).get("/api/v1/users")

    assert response.status_code == 403
    with Session(db_engine) as session:
        [event] = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == AuditAction.ACCESS_DENIED, AuditEvent.actor_id == staff.id
            )
        ).all()
    assert event.outcome is AuditOutcome.DENIED
    assert event.details == {"operationId": "listUsers"}


def test_a_flood_of_role_denials_is_audited_and_leaves_the_database_usable(
    client_as: ClientFactory,
    as_admin: TestClient,
    make_committed_user: UserFactory,
    db_engine: Engine,
) -> None:
    """More parallel denied requests than the connection pool holds (5 + 10): each is audited,
    and an admin's request in the middle of the flood still works. The denial is audited only
    after the request transaction has given its connection back, so no request waits for a
    second connection while holding one (#18 review)."""
    patient = make_committed_user(Role.PATIENT)
    flood = [client_as(patient) for _ in range(30)]
    start = threading.Barrier(len(flood) + 1)

    def denied(client: TestClient) -> int:
        start.wait(timeout=10)
        return client.get("/api/v1/users").status_code

    def admin_request() -> int:
        start.wait(timeout=10)
        time.sleep(0.05)
        return as_admin.get("/api/v1/users").status_code

    with ThreadPoolExecutor(max_workers=len(flood) + 1) as pool:
        admin_result = pool.submit(admin_request)
        results = list(pool.map(denied, flood, timeout=30))

    assert results == [403] * len(flood)
    assert admin_result.result(timeout=10) == 200
    with Session(db_engine) as session:
        audited = session.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.action == AuditAction.ACCESS_DENIED, AuditEvent.actor_id == patient.id
            )
        )
    assert audited == len(flood)


def test_no_log_line_contains_a_password_hash_or_mfa_data(
    as_admin: TestClient,
    client_as: ClientFactory,
    make_user_with_password: UserFactory,
    make_committed_user: UserFactory,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    staff = make_committed_user(Role.STAFF)
    set_mfa(db_engine, staff, enabled=True, recovery_codes=1)
    patient = make_user_with_password(Role.PATIENT)
    password_hash = credential(db_engine, patient).password_hash  # type: ignore[union-attr]

    with caplog.at_level(logging.DEBUG):
        as_admin.get("/api/v1/users")
        change_role(as_admin, staff, "DOCTOR")
        as_admin.post(f"/api/v1/users/{staff.id}/mfa/reset")
        as_admin.post(f"/api/v1/users/{staff.id}/deactivate")
        as_admin.post(f"/api/v1/users/{staff.id}/reactivate")
        patient_client = client_as(patient)
        patient_client.post("/api/v1/auth/account/delete", json={"password": "wrong password"})
        patient_client.post("/api/v1/auth/account/delete", json={"password": PASSWORD})

    logged = "\n".join(str(record.__dict__) for record in caplog.records)
    assert "argon2" not in logged
    assert password_hash not in logged
    assert PASSWORD not in logged
    assert MFA_SECRET.decode() not in logged
