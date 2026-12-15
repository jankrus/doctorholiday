"""Password reset codes (#61): issuing a code (A34).

Who may call the operation is the role x endpoint matrix in `test_permissions.py`; this module
tests the rules of BR-25: which accounts a code can be issued for, one open code per user, and
that the code is stored only as an Argon2id hash.
"""

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from doctorholiday.models import AuditAction, AuditOutcome, PasswordResetCode, Role, User
from tests.db.conftest import ClientFactory, UserFactory
from tests.db.helpers import audit_events
from tests.db.test_users import error_code, target

URL = "/api/v1/users/password-reset-codes"
CODE_PATTERN = re.compile(r"^[a-z2-7]{5}-[a-z2-7]{5}$")


def issue(client: TestClient, user: User) -> Any:
    return client.post(URL, json={"email": user.email})


def codes(engine: Engine, user: User) -> list[PasswordResetCode]:
    with Session(engine) as session:
        return list(
            session.scalars(select(PasswordResetCode).where(PasswordResetCode.user_id == user.id))
        )


def open_codes(engine: Engine, user: User) -> list[PasswordResetCode]:
    return [row for row in codes(engine, user) if row.used_at is None]


def deactivate(engine: Engine, user: User) -> None:
    with Session(engine) as session, session.begin():
        session.execute(update(User).where(User.id == user.id).values(is_active=False))


@pytest.fixture
def admin(make_committed_user: UserFactory) -> User:
    return make_committed_user(Role.ADMIN)


@pytest.fixture
def as_admin(client_as: ClientFactory, admin: User) -> TestClient:
    return client_as(admin)


@pytest.fixture
def staff(make_committed_user: UserFactory) -> User:
    return make_committed_user(Role.STAFF)


@pytest.fixture
def as_staff(client_as: ClientFactory, staff: User) -> TestClient:
    return client_as(staff)


# ---------- A34 issue a code ----------


def test_staff_issues_a_code_for_an_active_patient(
    as_staff: TestClient, staff: User, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)

    response = issue(as_staff, patient)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"code", "expiresAt"}
    assert CODE_PATTERN.match(body["code"])
    assert "no-store" in response.headers["cache-control"]
    [row] = codes(db_engine, patient)
    assert row.expires_at == row.created_at + timedelta(minutes=15)
    assert body["expiresAt"].replace("Z", "+00:00") == row.expires_at.isoformat()
    assert row.code_hash.startswith("$argon2id$")
    assert row.code_hash != body["code"]
    assert body["code"] not in row.code_hash
    assert row.issued_by_id == staff.id
    assert row.used_at is None
    assert row.failed_attempts == 0
    [event] = audit_events(db_engine, AuditAction.PASSWORD_RESET_CODE_ISSUED, target(patient))
    assert event.outcome is AuditOutcome.SUCCESS
    assert event.actor_id == staff.id
    assert event.details is None or (
        body["code"] not in str(event.details) and patient.email not in str(event.details)
    )


@pytest.mark.parametrize("target_role", [Role.STAFF, Role.DOCTOR, Role.ADMIN])
def test_staff_gets_404_for_staff_accounts(
    as_staff: TestClient, make_committed_user: UserFactory, db_engine: Engine, target_role: Role
) -> None:
    other = make_committed_user(target_role)

    response = issue(as_staff, other)

    assert response.status_code == 404
    assert error_code(response) == "NOT_FOUND"
    assert codes(db_engine, other) == []


def test_staff_gets_404_for_the_own_account(
    as_staff: TestClient, staff: User, db_engine: Engine
) -> None:
    response = issue(as_staff, staff)

    assert response.status_code == 404
    assert codes(db_engine, staff) == []


def test_staff_gets_404_for_a_deactivated_patient(
    as_staff: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)
    deactivate(db_engine, patient)

    response = issue(as_staff, patient)

    assert response.status_code == 404
    assert error_code(response) == "NOT_FOUND"
    assert codes(db_engine, patient) == []


def test_staff_gets_404_for_an_unknown_email(as_staff: TestClient) -> None:
    response = as_staff.post(URL, json={"email": "nobody-at-all@example.com"})

    assert response.status_code == 404
    assert error_code(response) == "NOT_FOUND"


@pytest.mark.parametrize("target_role", list(Role))
def test_admin_issues_a_code_for_any_other_active_account(
    as_admin: TestClient,
    admin: User,
    make_committed_user: UserFactory,
    db_engine: Engine,
    target_role: Role,
) -> None:
    other = make_committed_user(target_role)

    response = issue(as_admin, other)

    assert response.status_code == 201
    assert CODE_PATTERN.match(response.json()["code"])
    [row] = codes(db_engine, other)
    assert row.issued_by_id == admin.id
    [event] = audit_events(db_engine, AuditAction.PASSWORD_RESET_CODE_ISSUED, target(other))
    assert event.actor_id == admin.id


def test_admin_gets_403_for_the_own_account(
    as_admin: TestClient, admin: User, db_engine: Engine
) -> None:
    response = issue(as_admin, admin)

    assert response.status_code == 403
    assert error_code(response) == "FORBIDDEN"
    assert codes(db_engine, admin) == []
    [event] = audit_events(db_engine, AuditAction.ACCESS_DENIED, target(admin))
    assert event.actor_id == admin.id
    assert event.outcome is AuditOutcome.DENIED
    assert event.details == {"operationId": "issuePasswordResetCode", "reason": "OWN_ACCOUNT"}


def test_admin_gets_403_for_the_own_account_in_other_letter_case(
    as_admin: TestClient, admin: User, db_engine: Engine
) -> None:
    response = as_admin.post(URL, json={"email": admin.email.upper()})

    assert response.status_code == 403
    assert codes(db_engine, admin) == []


def test_admin_gets_404_for_a_deactivated_or_unknown_account(
    as_admin: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    inactive = make_committed_user(Role.DOCTOR)
    deactivate(db_engine, inactive)

    assert issue(as_admin, inactive).status_code == 404
    unknown = as_admin.post(URL, json={"email": "nobody-at-all@example.com"})
    assert unknown.status_code == 404
    assert error_code(unknown) == "NOT_FOUND"
    assert codes(db_engine, inactive) == []


def test_a_new_code_replaces_the_unused_one(
    as_staff: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)

    first = issue(as_staff, patient)
    second = issue(as_staff, patient)

    assert first.status_code == second.status_code == 201
    assert first.json()["code"] != second.json()["code"]
    [row] = open_codes(db_engine, patient)
    assert row.used_at is None
    assert len(codes(db_engine, patient)) == 1


def test_a_used_code_stays_and_a_new_code_is_issued_beside_it(
    as_staff: TestClient, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)
    assert issue(as_staff, patient).status_code == 201
    with Session(db_engine) as session, session.begin():
        session.execute(
            update(PasswordResetCode)
            .where(PasswordResetCode.user_id == patient.id)
            .values(used_at=PasswordResetCode.created_at)
        )

    assert issue(as_staff, patient).status_code == 201

    assert len(codes(db_engine, patient)) == 2
    assert len(open_codes(db_engine, patient)) == 1


def test_concurrent_issues_leave_one_open_code(
    client_as: ClientFactory, make_committed_user: UserFactory, db_engine: Engine
) -> None:
    patient = make_committed_user(Role.PATIENT)
    clients = [client_as(make_committed_user(Role.STAFF)) for _ in range(2)]
    ready = threading.Barrier(2)

    def request(client: TestClient) -> int:
        ready.wait(timeout=5)
        return issue(client, patient).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(request, clients, timeout=20))

    assert results == [201, 201]
    assert len(open_codes(db_engine, patient)) == 1
