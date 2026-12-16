"""Password reset codes (#61, #78): issuing a code (A34) and redeeming it (A35).

Who may call the operations is the role x endpoint matrix in `test_permissions.py`; this module
tests the rules of BR-25: which accounts a code can be issued for, one open code per user, that
the code is stored only as an Argon2id hash, and that redeeming it sets a new password once,
fails identically for every cause and is rate limited per IP (BR-03).
"""

import ipaddress
import logging
import random
import re
import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import timedelta
from typing import Any, NamedTuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, func, or_, select, update
from sqlalchemy.orm import Session

from doctorholiday.auth import passwords, reset_codes
from doctorholiday.auth.sessions import COOKIE_NAME
from doctorholiday.config import Settings
from doctorholiday.logs import JsonFormatter
from doctorholiday.models import (
    AuditAction,
    AuditEvent,
    AuditOutcome,
    Credential,
    PasswordResetCode,
    RateLimitScope,
    Role,
    User,
)
from doctorholiday.repositories import users
from tests import contract
from tests.db.conftest import ClientFactory, UserFactory, create_session
from tests.db.helpers import audit_events, wait_until_waiting_for_locks
from tests.db.test_auth import (
    PASSWORD,
    assert_rate_limited,
    bootstrapped_admin,  # noqa: F401  # autouse: a login in a test must not bootstrap an admin
    change_session,
    counter_row,
    login,
    move_counter_back,
)
from tests.db.test_users import (
    credential,
    error_code,
    recovery_code_count,
    session_count,
    set_mfa,
    target,
)

URL = "/api/v1/users/password-reset-codes"
RESET_URL = "/api/v1/auth/password-reset"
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


@pytest.mark.parametrize("change", ["deactivated", "demoted"])
def test_staff_deactivated_or_demoted_meanwhile_cannot_finish_an_issue(
    as_staff: TestClient,
    staff: User,
    make_committed_user: UserFactory,
    db_engine: Engine,
    change: str,
) -> None:
    """The staff member's request has passed the role check and waits for the lock on their own
    row while an admin deactivates or demotes them. Once that commits, no code is issued: a just
    revoked employee cannot take over a patient account."""
    patient = make_committed_user(Role.PATIENT)
    first = Session(db_engine)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        first.begin()
        row = users.lock_existing_user(first, staff.id)
        assert row is not None
        if change == "deactivated":
            row.is_active = False
        else:
            row.role = Role.DOCTOR
        first.flush()

        pending = pool.submit(issue, as_staff, patient)
        wait_until_waiting_for_locks(db_engine)
        first.commit()
        response = pending.result(timeout=10)
    finally:
        first.close()
        pool.shutdown(wait=True)

    assert response.status_code == 403
    assert error_code(response) == "FORBIDDEN"
    assert codes(db_engine, patient) == []
    with Session(db_engine) as session:
        [event] = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == AuditAction.ACCESS_DENIED, AuditEvent.actor_id == staff.id
            )
        ).all()
    assert event.outcome is AuditOutcome.DENIED
    assert event.details is not None
    assert event.details["reason"] == "NOT_STAFF"


# ---------- A35 redeem a code ----------

OLD_PASSWORD = PASSWORD
NEW_PASSWORD = "violet harbour lantern quartz"
OTHER_PASSWORD = "copper meadow sparrow thunder"
COMMON_PASSWORD = "passwordpassword"
LOCKOUT = timedelta(minutes=15)
FAILURE_LIMIT = 10


def random_ip() -> str:
    return f"10.{random.randrange(256)}.{random.randrange(256)}.{random.randrange(1, 255)}"  # noqa: S311


@pytest.fixture
def anon(api_app: FastAPI) -> Iterator[Callable[..., TestClient]]:
    """`anon()`: a client without a session and with an IP of its own, so the failures of one test
    never hit the per-IP limit of another. `anon(ip)` picks the IP. Responses are checked against
    the contract."""
    with ExitStack() as stack:

        def factory(ip: str | None = None) -> TestClient:
            client = TestClient(
                api_app, base_url="https://testserver", client=(ip or random_ip(), 1)
            )
            return contract.install(stack.enter_context(client))

        yield factory


@pytest.fixture
def patient(make_committed_user: UserFactory, db_engine: Engine) -> User:
    """A patient with a real password, so the tests can log in."""
    user = make_committed_user(Role.PATIENT)
    set_password(db_engine, user, OLD_PASSWORD)
    return user


def set_password(engine: Engine, user: User, password: str) -> None:
    with Session(engine) as session, session.begin():
        session.execute(
            update(Credential)
            .where(Credential.user_id == user.id)
            .values(password_hash=passwords.hash_password(password))
        )


def redeem(
    client: TestClient,
    email: str,
    code: str,
    password: str = NEW_PASSWORD,
) -> Response:
    return client.post(RESET_URL, json={"email": email, "code": code, "newPassword": password})


def wrong_code(code: str) -> str:
    other = reset_codes.generate()
    return other if other != code else wrong_code(code)


def issue_code(as_staff: TestClient, user: User) -> str:
    response = issue(as_staff, user)
    assert response.status_code == 201
    return response.json()["code"]


def expire(engine: Engine, user: User) -> None:
    """Let 15 minutes pass for the user's unused code: both times move together (CHECK)."""
    with Session(engine) as session, session.begin():
        session.execute(
            update(PasswordResetCode)
            .where(PasswordResetCode.user_id == user.id, PasswordResetCode.used_at.is_(None))
            .values(
                created_at=PasswordResetCode.created_at - reset_codes.VALIDITY,
                expires_at=PasswordResetCode.expires_at - reset_codes.VALIDITY,
            )
        )


def failed_attempts(engine: Engine, user: User) -> int:
    [row] = open_codes(engine, user)
    return row.failed_attempts


def reset_events(engine: Engine, ip: str) -> list[AuditEvent]:
    """The `PASSWORD_RESET` events of requests from `ip`, oldest first."""
    with Session(engine) as session:
        return list(
            session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.action == AuditAction.PASSWORD_RESET,
                    AuditEvent.ip == ipaddress.ip_address(ip),
                )
                .order_by(AuditEvent.timestamp)
            )
        )


def ip_of(client: TestClient) -> str:
    assert client._transport.client is not None  # type: ignore[attr-defined]
    return client._transport.client[0]  # type: ignore[attr-defined]


def without_request_id(response: Response) -> dict[str, Any]:
    body = response.json()
    body["error"] = {key: value for key, value in body["error"].items() if key != "requestId"}
    return body


def can_log_in(client: TestClient, user: User, password: str) -> bool:
    response = login(client, user.email, password)
    if response.status_code == 200:
        client.post("/api/v1/auth/logout")
    return response.status_code == 200


def test_a_code_resets_the_password_once(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    code = issue_code(as_staff, patient)
    before = credential(db_engine, patient)
    assert before is not None
    client = anon()

    response = redeem(client, patient.email, code)

    assert response.status_code == 204
    assert response.content == b""
    assert "no-store" in response.headers["cache-control"]
    assert can_log_in(anon(), patient, NEW_PASSWORD)
    assert not can_log_in(anon(), patient, OLD_PASSWORD)
    after = credential(db_engine, patient)
    assert after is not None
    assert after.password_hash != before.password_hash
    assert after.password_hash.startswith("$argon2id$")
    assert after.password_changed_at is not None
    assert before.password_changed_at is None or after.password_changed_at > (
        before.password_changed_at
    )
    [row] = codes(db_engine, patient)
    assert row.used_at is not None
    [event] = reset_events(db_engine, ip_of(client))
    assert event.outcome is AuditOutcome.SUCCESS
    assert event.actor_id == patient.id
    assert event.target == target(patient)
    assert event.details is None

    again = redeem(client, patient.email, code, OTHER_PASSWORD)

    assert again.status_code == 400
    assert error_code(again) == "INVALID_RESET_CODE"
    assert can_log_in(anon(), patient, NEW_PASSWORD)


def test_a_code_expires_after_15_minutes(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    code = issue_code(as_staff, patient)
    assert code
    expire(db_engine, patient)

    response = redeem(anon(), patient.email, code)

    assert response.status_code == 400
    assert error_code(response) == "INVALID_RESET_CODE"
    assert can_log_in(anon(), patient, OLD_PASSWORD)
    [row] = codes(db_engine, patient)
    assert row.used_at is None


def test_a_code_dies_after_5_wrong_attempts(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    code = issue_code(as_staff, patient)
    client = anon()
    for _ in range(5):
        assert redeem(client, patient.email, wrong_code(code)).status_code == 400
    assert failed_attempts(db_engine, patient) == 5

    response = redeem(client, patient.email, code)

    assert response.status_code == 400
    assert error_code(response) == "INVALID_RESET_CODE"
    assert failed_attempts(db_engine, patient) == 5
    assert can_log_in(anon(), patient, OLD_PASSWORD)
    # A new code from the practice works again.
    assert redeem(client, patient.email, issue_code(as_staff, patient)).status_code == 204


def test_a_newer_code_invalidates_the_older_one(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User
) -> None:
    older = issue_code(as_staff, patient)
    newer = issue_code(as_staff, patient)
    client = anon()

    assert redeem(client, patient.email, older).status_code == 400
    assert redeem(client, patient.email, newer).status_code == 204


def test_deactivation_revokes_the_open_code(
    anon: Callable[..., TestClient],
    as_staff: TestClient,
    as_admin: TestClient,
    patient: User,
    db_engine: Engine,
) -> None:
    """A code obtained by fraud (TH-89) does not outlive the deactivation, even if the account is
    reactivated within the 15 minutes."""
    code = issue_code(as_staff, patient)

    assert as_admin.post(f"/api/v1/users/{patient.id}/deactivate").status_code == 200
    assert open_codes(db_engine, patient) == []
    assert as_admin.post(f"/api/v1/users/{patient.id}/reactivate").status_code == 200

    assert redeem(anon(), patient.email, code).status_code == 400
    assert can_log_in(anon(), patient, OLD_PASSWORD)


def test_a_password_change_revokes_the_open_code(
    anon: Callable[..., TestClient],
    client_as: ClientFactory,
    as_staff: TestClient,
    patient: User,
    db_engine: Engine,
) -> None:
    code = issue_code(as_staff, patient)

    changed = client_as(patient).post(
        "/api/v1/auth/password",
        json={"currentPassword": OLD_PASSWORD, "newPassword": OTHER_PASSWORD},
    )

    assert changed.status_code == 204
    assert open_codes(db_engine, patient) == []
    assert redeem(anon(), patient.email, code).status_code == 400
    assert can_log_in(anon(), patient, OTHER_PASSWORD)


def test_deleting_the_account_deletes_the_open_code(
    client_as: ClientFactory, as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    issue_code(as_staff, patient)

    deleted = client_as(patient).post("/api/v1/auth/account/delete", json={"password": PASSWORD})

    assert deleted.status_code == 204
    assert open_codes(db_engine, patient) == []


class Failure(NamedTuple):
    reason: str
    user: User | None
    client: TestClient
    attempt: Callable[[], Response]


@pytest.fixture
def failures(
    anon: Callable[..., TestClient],
    as_staff: TestClient,
    make_committed_user: UserFactory,
    db_engine: Engine,
) -> list[Failure]:
    """One prepared failing request per cause: the setup is done, `attempt()` is the request."""
    result: list[Failure] = []

    def add(reason: str, user: User | None, email: str, code: str) -> None:
        client = anon()
        result.append(Failure(reason, user, client, lambda: redeem(client, email, code)))

    add("UNKNOWN_ACCOUNT", None, unknown_email(), reset_codes.generate())

    user = make_committed_user(Role.PATIENT)
    add("WRONG_CODE", user, user.email, wrong_code(issue_code(as_staff, user)))

    user = make_committed_user(Role.PATIENT)
    code = issue_code(as_staff, user)
    expire(db_engine, user)
    add("EXPIRED", user, user.email, code)

    user = make_committed_user(Role.PATIENT)
    code = issue_code(as_staff, user)
    assert redeem(anon(), user.email, code).status_code == 204
    add("NO_CODE", user, user.email, code)  # used up: no unused code is left

    user = make_committed_user(Role.PATIENT)
    code = issue_code(as_staff, user)
    for _ in range(5):
        assert redeem(anon(), user.email, wrong_code(code)).status_code == 400
    add("ATTEMPTS_EXCEEDED", user, user.email, code)

    user = make_committed_user(Role.PATIENT)
    code = issue_code(as_staff, user)
    deactivate(db_engine, user)
    add("INACTIVE", user, user.email, code)

    user = make_committed_user(Role.PATIENT)
    add("NO_CODE", user, user.email, reset_codes.generate())
    return result


def test_every_failure_answers_identically(failures: list[Failure], db_engine: Engine) -> None:
    responses = [(failure, failure.attempt()) for failure in failures]

    first = responses[0][1]
    assert first.status_code == 400
    assert error_code(first) == "INVALID_RESET_CODE"
    assert first.json()["error"]["message"] == "The reset code is invalid or has expired."
    for failure, response in responses:
        assert response.status_code == first.status_code, failure.reason
        assert without_request_id(response) == without_request_id(first), failure.reason
        assert response.headers.keys() == first.headers.keys(), failure.reason
        assert response.headers["cache-control"] == first.headers["cache-control"]
        assert "set-cookie" not in response.headers
        event = reset_events(db_engine, ip_of(failure.client))[-1]
        assert event.outcome is AuditOutcome.FAILURE
        assert event.details == {"reason": failure.reason}
        assert event.target == (target(failure.user) if failure.user else None)
        assert event.actor_id is None


def test_every_failure_verifies_one_argon2_hash(
    failures: list[Failure], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    verify_code, verify_dummy = reset_codes.verify_code, passwords.verify_dummy

    def counting_verify_code(code_hash: str, code: str) -> bool:
        calls.append("code")
        return verify_code(code_hash, code)

    def counting_verify_dummy(password: str) -> None:
        calls.append("dummy")
        verify_dummy(password)

    monkeypatch.setattr(reset_codes, "verify_code", counting_verify_code)
    monkeypatch.setattr("doctorholiday.api.auth.verify_dummy", counting_verify_dummy)

    for failure in failures:
        calls.clear()
        assert failure.attempt().status_code == 400
        assert len(calls) == 1, f"{failure.reason}: {calls}"


def test_a_failure_with_a_usable_code_is_counted_and_others_are_not(
    failures: list[Failure], db_engine: Engine
) -> None:
    for failure in failures:
        failure.attempt()
        if failure.user is None or failure.reason in {"NO_CODE"}:
            continue
        [row] = open_codes(db_engine, failure.user)
        expected = {"WRONG_CODE": 1, "INACTIVE": 1, "EXPIRED": 0, "ATTEMPTS_EXCEEDED": 5}
        assert row.failed_attempts == expected[failure.reason], failure.reason


def test_a_reset_ends_every_session_and_does_not_log_in(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    create_session(db_engine, patient)
    create_session(db_engine, patient)
    assert session_count(db_engine, patient) == 2

    response = redeem(anon(), patient.email, issue_code(as_staff, patient))

    assert response.status_code == 204
    assert session_count(db_engine, patient) == 0
    for header in response.headers.get_list("set-cookie"):
        assert header.startswith(f"{COOKIE_NAME}=;")  # only clears a stale cookie
        assert "Max-Age=0" in header
    assert not response.cookies.get(COOKIE_NAME)


def test_a_reset_leaves_mfa_untouched(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    """The reset replaces the password only: the second factor stays, so the next login with the
    new password still has to pass MFA (BR-25)."""
    set_mfa(db_engine, patient, enabled=True, recovery_codes=3)
    before = credential(db_engine, patient)
    assert before is not None

    response = redeem(anon(), patient.email, issue_code(as_staff, patient))

    assert response.status_code == 204
    after = credential(db_engine, patient)
    assert after is not None
    assert after.mfa_enabled is True
    assert after.mfa_secret_enc == before.mfa_secret_enc
    assert after.totp_last_step == before.totp_last_step
    assert recovery_code_count(db_engine, patient) == 3

    client = anon()
    response = login(client, patient.email, NEW_PASSWORD)
    assert response.status_code == 200
    assert response.json() == {"state": "MFA_PENDING"}
    assert client.get("/api/v1/auth/me").json() == {"state": "MFA_PENDING"}


def test_a_valid_session_is_forbidden_and_an_expired_cookie_is_not(
    anon: Callable[..., TestClient],
    client_as: ClientFactory,
    as_staff: TestClient,
    patient: User,
    db_engine: Engine,
    settings: Settings,
) -> None:
    code = issue_code(as_staff, patient)
    logged_in_client = client_as(patient)

    forbidden = redeem(logged_in_client, patient.email, code)

    assert forbidden.status_code == 403
    assert error_code(forbidden) == "FORBIDDEN"
    assert failed_attempts(db_engine, patient) == 0
    [row] = open_codes(db_engine, patient)
    assert row.used_at is None

    token = create_session(db_engine, patient)
    idle = timedelta(minutes=settings.session_idle_timeout_minutes)
    change_session(db_engine, token, last_seen_at=func.now() - idle - timedelta(seconds=1))
    stale = anon()
    stale.cookies.set(COOKIE_NAME, token)
    assert stale.get("/api/v1/auth/me").status_code == 401

    assert redeem(stale, patient.email, code).status_code == 204


def test_concurrent_redemptions_succeed_once(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    code = issue_code(as_staff, patient)
    # Different IPs, so the requests do not wait for each other's rate-limit counter: only the
    # row lock on the code makes one of them lose.
    clients = [anon(), anon()]
    passwords_ = [NEW_PASSWORD, OTHER_PASSWORD]
    ready = threading.Barrier(2)

    def request(index: int) -> Response:
        ready.wait(timeout=5)
        return redeem(clients[index], patient.email, code, passwords_[index])

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(request, range(2), timeout=30))

    assert sorted(response.status_code for response in results) == [204, 400]
    winner = next(i for i, response in enumerate(results) if response.status_code == 204)
    loser = 1 - winner
    assert error_code(results[loser]) == "INVALID_RESET_CODE"
    assert can_log_in(anon(), patient, passwords_[winner])
    assert not can_log_in(anon(), patient, passwords_[loser])
    assert open_codes(db_engine, patient) == []


@pytest.mark.parametrize("typed", [str.upper, lambda code: code.replace("-", " "), str.title])
def test_a_code_typed_wrongly_is_a_validation_error_and_not_an_attempt(
    anon: Callable[..., TestClient],
    as_staff: TestClient,
    patient: User,
    db_engine: Engine,
    typed: Callable[[str], str],
) -> None:
    code = issue_code(as_staff, patient)
    client = anon()

    response = redeem(client, patient.email, typed(code))

    assert response.status_code == 422
    assert error_code(response) == "VALIDATION_ERROR"
    assert failed_attempts(db_engine, patient) == 0
    counter = counter_row(db_engine, ip_of(client), RateLimitScope.PASSWORD_RESET_IP)
    assert counter is None or counter.attempts == 0
    assert redeem(client, patient.email, code).status_code == 204


def test_a_common_password_keeps_the_code(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    code = issue_code(as_staff, patient)
    client = anon()

    response = redeem(client, patient.email, code, COMMON_PASSWORD)

    assert response.status_code == 422
    assert error_code(response) == "PASSWORD_TOO_COMMON"
    assert failed_attempts(db_engine, patient) == 0
    assert can_log_in(anon(), patient, OLD_PASSWORD)
    counter = counter_row(db_engine, ip_of(client), RateLimitScope.PASSWORD_RESET_IP)
    assert counter is None or counter.attempts == 0

    assert redeem(client, patient.email, code, NEW_PASSWORD).status_code == 204
    assert can_log_in(anon(), patient, NEW_PASSWORD)


def test_a_common_password_is_not_revealed_without_a_valid_code(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User
) -> None:
    code = issue_code(as_staff, patient)

    response = redeem(anon(), patient.email, wrong_code(code), COMMON_PASSWORD)

    assert response.status_code == 400
    assert error_code(response) == "INVALID_RESET_CODE"


def test_a_password_with_the_own_email_is_too_common(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User
) -> None:
    response = redeem(anon(), patient.email, issue_code(as_staff, patient), patient.email)

    assert response.status_code == 422
    assert error_code(response) == "PASSWORD_TOO_COMMON"


# ---------- #78 rate limit per IP ----------


def unknown_email() -> str:
    return f"nobody-{uuid.uuid4().hex}@example.com"


def fail_times(client: TestClient, email: str, times: int) -> list[Response]:
    return [redeem(client, email, reset_codes.generate()) for _ in range(times)]


def test_the_eleventh_failure_from_one_ip_is_rate_limited(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    code = issue_code(as_staff, patient)
    client = anon()

    # The failures go to an unknown e-mail, so the patient's own code stays alive and untouched.
    failed = fail_times(client, unknown_email(), FAILURE_LIMIT)

    assert [response.status_code for response in failed] == [400] * FAILURE_LIMIT
    assert failed_attempts(db_engine, patient) == 0
    # Locked means locked: the live, correct code is not even checked.
    locked = redeem(client, patient.email, code)
    assert_rate_limited(locked, LOCKOUT)
    assert failed_attempts(db_engine, patient) == 0  # not touched by the locked request
    assert len(open_codes(db_engine, patient)) == 1  # not used up
    assert can_log_in(anon(), patient, OLD_PASSWORD)
    assert not can_log_in(anon(), patient, NEW_PASSWORD)
    assert_rate_limited(redeem(client, patient.email, wrong_code(code)), LOCKOUT)


def test_a_success_does_not_reset_the_ip_counter(
    anon: Callable[..., TestClient],
    as_staff: TestClient,
    make_committed_user: UserFactory,
    db_engine: Engine,
) -> None:
    client = anon()
    fail_times(client, unknown_email(), 3)
    user = make_committed_user(Role.PATIENT)

    assert redeem(client, user.email, issue_code(as_staff, user)).status_code == 204

    counter = counter_row(db_engine, ip_of(client), RateLimitScope.PASSWORD_RESET_IP)
    assert counter is not None
    assert counter.attempts == 3


def test_unknown_and_known_emails_count_the_same(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    issue_code(as_staff, patient)
    known, unknown = anon(), anon()
    nobody = unknown_email()
    fail_times(known, patient.email, FAILURE_LIMIT)
    fail_times(unknown, nobody, FAILURE_LIMIT)

    known_response = redeem(known, patient.email, reset_codes.generate())
    unknown_response = redeem(unknown, nobody, reset_codes.generate())

    assert_rate_limited(known_response, LOCKOUT)
    assert_rate_limited(unknown_response, LOCKOUT)
    assert without_request_id(known_response) == without_request_id(unknown_response)
    counters = [
        counter_row(db_engine, ip_of(client), RateLimitScope.PASSWORD_RESET_IP)
        for client in (known, unknown)
    ]
    assert [counter.attempts for counter in counters if counter] == [FAILURE_LIMIT] * 2


def test_another_ip_is_not_affected(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User
) -> None:
    code = issue_code(as_staff, patient)
    first, second = anon(), anon()
    fail_times(first, unknown_email(), FAILURE_LIMIT)
    assert_rate_limited(redeem(first, patient.email, code), LOCKOUT)

    assert redeem(second, patient.email, code).status_code == 204


def test_the_lockout_ends_after_the_lockout_time(
    anon: Callable[..., TestClient], as_staff: TestClient, patient: User, db_engine: Engine
) -> None:
    code = issue_code(as_staff, patient)
    client = anon()
    ip = ip_of(client)
    fail_times(client, unknown_email(), FAILURE_LIMIT)
    assert_rate_limited(redeem(client, patient.email, code), LOCKOUT)

    move_counter_back(
        db_engine, ip, LOCKOUT - timedelta(minutes=1), RateLimitScope.PASSWORD_RESET_IP
    )
    assert_rate_limited(redeem(client, patient.email, code), timedelta(minutes=1))

    move_counter_back(db_engine, ip, timedelta(minutes=2), RateLimitScope.PASSWORD_RESET_IP)
    assert redeem(client, patient.email, code).status_code == 204


def test_rate_limited_reset_is_audited(
    anon: Callable[..., TestClient], patient: User, db_engine: Engine
) -> None:
    client = anon()
    fail_times(client, patient.email, FAILURE_LIMIT)

    assert_rate_limited(redeem(client, patient.email, reset_codes.generate()), LOCKOUT)

    event = reset_events(db_engine, ip_of(client))[-1]
    assert event.outcome is AuditOutcome.FAILURE
    assert event.details == {"reason": "RATE_LIMITED"}
    assert event.target is None
    assert event.actor_id is None


# ---------- secrets ----------


def test_secrets_never_appear_in_logs_audit_or_responses(
    anon: Callable[..., TestClient],
    as_staff: TestClient,
    patient: User,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    unknown = unknown_email()
    issued = issue(as_staff, patient)
    code = issued.json()["code"]
    wrong = wrong_code(code)
    client = anon()
    # Every kind of answer: wrong, unknown account, too common, validation, locked and success.
    responses = [
        redeem(client, patient.email, wrong, OTHER_PASSWORD),
        redeem(client, unknown, wrong, OTHER_PASSWORD),
        redeem(client, patient.email, code, COMMON_PASSWORD),
        redeem(client, patient.email, code.upper(), OTHER_PASSWORD),
        redeem(client, patient.email, code, NEW_PASSWORD),
    ]
    locked_client = anon()
    fail_times(locked_client, patient.email, FAILURE_LIMIT)
    responses.append(redeem(locked_client, patient.email, wrong, OTHER_PASSWORD))
    assert [response.status_code for response in responses] == [400, 400, 422, 422, 204, 429]

    stored = credential(db_engine, patient)
    assert stored is not None
    secrets = [
        code,
        wrong,
        patient.email,
        unknown,
        NEW_PASSWORD,
        OTHER_PASSWORD,
        COMMON_PASSWORD,
        stored.password_hash,
        stored.password_hash.rsplit("$", 1)[-1],  # the digest alone
    ]
    [row] = codes(db_engine, patient)
    secrets += [row.code_hash, row.code_hash.rsplit("$", 1)[-1]]

    formatter = JsonFormatter()
    log_text = "\n".join(formatter.format(record) for record in caplog.records)
    assert "password reset" in log_text  # the capture works
    with Session(db_engine) as session:
        events = session.scalars(
            select(AuditEvent).where(
                or_(
                    AuditEvent.target == target(patient),
                    AuditEvent.ip.in_(
                        [ipaddress.ip_address(ip_of(c)) for c in (client, locked_client)]
                    ),
                )
            )
        ).all()
    audit_text = "\n".join(f"{event.target} {event.details}" for event in events)
    # The issue, wrong code, unknown account and success of `client`, the failures and the lock.
    assert len(events) == 1 + 3 + FAILURE_LIMIT + 1
    for secret in secrets:
        assert secret not in log_text
        assert secret not in audit_text
        for response in responses:
            assert secret not in response.text
            assert secret not in str(response.headers)
    # The issuing response is the one place that shows the code, and it holds nothing else.
    assert code in issued.text
    assert patient.email not in issued.text
