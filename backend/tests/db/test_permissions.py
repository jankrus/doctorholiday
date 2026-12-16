"""Role x endpoint matrix of the operations built in #17, #66, #20, #175, #18, #55 and #61,
generated from `x-roles` and `x-session-states` in openapi.yaml.

- No session: `401 UNAUTHENTICATED`.
- A session that is not `ACTIVE`: `403 MFA_REQUIRED` (BR-05).
- A role outside `x-roles`: `403 FORBIDDEN`, before the body or the object is looked at.
- A role in `x-roles` passes the role check: whatever the answer (404 for the random IDs, 422 for
  the missing body, 403 ACCESS_GRANT_REQUIRED for ADMIN without a TBAC grant), it is never
  401, FORBIDDEN or MFA_REQUIRED.

Every operation with `x-session-states`, built in any ticket, is also called in all three session
states: outside its listed states it answers `403 MFA_REQUIRED`, inside them never 401, FORBIDDEN
or MFA_REQUIRED (BR-05, #21).

Object-level checks ("own only") are tested per endpoint in the other modules and for IDOR in
`test_idor.py`. That every route declares a rule at all is `tests/test_authorization.py` (#16).
"""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI

from doctorholiday.auth.policy import routes
from doctorholiday.models import Role, SessionState
from tests.contract import operations
from tests.db.conftest import ClientFactory, UserFactory

TAGS = {"schedule", "appointments", "directory"}
# Operations with an ACTIVE session outside those tags (change password A23, audit log A21, practice
# settings A20, which is tagged `admin`), and the user management of #18 (A15, A17, A18, A24, A25,
# A33), invitations (A16, #55) and the password reset code of #61 (A34).
EXTRA = {
    "changePassword",
    "listAuditEvents",
    "updateSettings",
    "listUsers",
    "changeUserRole",
    "deactivateUser",
    "reactivateUser",
    "resetUserMfa",
    "deleteOwnAccount",
    "issuePasswordResetCode",
    # The optional MFA offer of patients (A36, BR-26; #21).
    "declineMfaOffer",
    # Invitations (A16) and time-limited access to appointment data (A19, tag `admin`; #55).
    "inviteUser",
    "grantAppointmentAccess",
}

OPERATIONS = [
    (method, path, operation)
    for method, path, operation in operations()
    if TAGS & set(operation["tags"]) or operation["operationId"] in EXTRA
]
CASES = [
    pytest.param(
        method,
        path,
        role,
        role.value in operation["x-roles"],
        id=f"{operation['operationId']}-{role}",
    )
    for method, path, operation in OPERATIONS
    for role in Role
]


def _url(path: str) -> str:
    # A random ID for every path parameter; unknown objects answer 404 after the role check.
    url = path.replace("{id}", str(uuid.uuid4()))
    if path == "/api/v1/availability":
        url += "?from=2030-01-07T00:00:00Z&to=2030-01-08T00:00:00Z"
    return url


def _call(client: Any, method: str, path: str) -> Any:
    # No body: the role check runs before the body is validated.
    return client.request(method.upper(), _url(path))


@pytest.mark.parametrize(("method", "path", "role", "allowed"), CASES)
def test_the_role_matrix(
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    method: str,
    path: str,
    role: Role,
    allowed: bool,
) -> None:
    response = _call(client_as(make_committed_user(role)), method, path)

    code = response.json()["error"]["code"] if response.status_code >= 400 else None
    if allowed:
        assert response.status_code != 401
        assert code not in {"FORBIDDEN", "MFA_REQUIRED"}, response.json()
    else:
        assert response.status_code == 403
        assert code == "FORBIDDEN"


@pytest.mark.parametrize(
    ("method", "path"), [pytest.param(m, p, id=o["operationId"]) for m, p, o in OPERATIONS]
)
def test_no_session_is_401_and_an_unfinished_login_is_mfa_required(
    client_as: ClientFactory, make_committed_user: UserFactory, method: str, path: str
) -> None:
    anonymous = _call(client_as(None), method, path)
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "UNAUTHENTICATED"

    for state in (SessionState.MFA_PENDING, SessionState.MFA_ENROLLMENT_REQUIRED):
        pending = _call(client_as(make_committed_user(Role.STAFF), state), method, path)
        assert pending.status_code == 403
        assert pending.json()["error"]["code"] == "MFA_REQUIRED"


def test_every_implemented_active_session_operation_is_in_the_matrix(api_app: FastAPI) -> None:
    """Default deny (#16): an endpoint that needs an ACTIVE session cannot skip the matrix.

    A new endpoint with `x-session-states: [ACTIVE]` in the contract that is missing from `TAGS`
    fails here, so it cannot go live without its role x endpoint cases.
    """
    implemented = {
        (m, path) for route in routes(api_app) for m in route.methods or () for path in [route.path]
    }
    active_only = {
        operation["operationId"]
        for method, path, operation in operations()
        if (method.upper(), path) in implemented and operation.get("x-session-states") == ["ACTIVE"]
    }
    built = {operation["operationId"] for _, _, operation in OPERATIONS}

    assert active_only == built
    assert all(operation["x-session-states"] == ["ACTIVE"] for _, _, operation in OPERATIONS)


# ---------- Session states (BR-05, #21) ----------

STATE_CASES = [
    pytest.param(method, path, operation, state, id=f"{operation['operationId']}-{state}")
    for method, path, operation in operations()
    if "x-session-states" in operation
    for state in SessionState
]


@pytest.mark.parametrize(("method", "path", "operation", "state"), STATE_CASES)
def test_every_operation_answers_mfa_required_outside_its_session_states(
    api_app: FastAPI,
    client_as: ClientFactory,
    make_committed_user: UserFactory,
    method: str,
    path: str,
    operation: dict[str, Any],
    state: SessionState,
) -> None:
    """In MFA_PENDING only A04, A06, A22; in MFA_ENROLLMENT_REQUIRED also A05; everything else
    is `403 MFA_REQUIRED` (BR-05). Read from `x-session-states`, so a new endpoint is covered."""
    implemented = {(m, route.path) for route in routes(api_app) for m in route.methods or ()}
    if (method.upper(), path) not in implemented:
        pytest.skip("not built yet")
    # A role the operation allows, so only the session state can reject the call.
    role = Role(operation["x-roles"][0])

    response = _call(client_as(make_committed_user(role), state), method, path)

    code = response.json()["error"]["code"] if response.status_code >= 400 else None
    if state.value in operation["x-session-states"]:
        assert response.status_code != 401
        assert code not in {"FORBIDDEN", "MFA_REQUIRED"}, response.json()
    else:
        assert response.status_code == 403
        assert code == "MFA_REQUIRED"


# ---------- Practice roles without MFA (#55, BR-05) ----------

BEFORE_MFA = {"enrollMfa", "verifyMfa", "logout", "getCurrentSession"}  # A05, A04, A06, A22


@pytest.mark.parametrize("role", [Role.STAFF, Role.DOCTOR])
def test_staff_and_doctor_without_mfa_reach_only_mfa_logout_and_me(
    api_app: FastAPI, client_as: ClientFactory, make_committed_user: UserFactory, role: Role
) -> None:
    """A `STAFF` or `DOCTOR` account without MFA logs in to MFA_ENROLLMENT_REQUIRED (#21); there
    every operation the role may otherwise use is `403 MFA_REQUIRED`, except MFA enrolment and
    verification, logout and `/auth/me` (which the contract allows in that state)."""
    implemented = {(m, route.path) for route in routes(api_app) for m in route.methods or ()}
    user = make_committed_user(role)
    reachable = set()
    for method, path, operation in operations():
        if (
            (method.upper(), path) not in implemented
            or role.value not in operation["x-roles"]
            # Public operations (health probes) need no session at all.
            or "x-session-states" not in operation
        ):
            continue
        # A session of its own per call: logout ends the one it is called with.
        client = client_as(user, SessionState.MFA_ENROLLMENT_REQUIRED)
        response = _call(client, method, path)
        code = response.json()["error"]["code"] if response.status_code >= 400 else None
        if code == "MFA_REQUIRED":
            assert response.status_code == 403
        else:
            assert response.status_code != 401
            assert code != "FORBIDDEN", operation["operationId"]
            reachable.add(operation["operationId"])

    assert reachable == BEFORE_MFA
