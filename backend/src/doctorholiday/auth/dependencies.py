"""Who is calling: session cookie → token hash → valid session row → active user.

- `CurrentSession`: any session state; for `/auth/me` and `/auth/logout` (BR-05).
- `ActiveUser`: the user of an `ACTIVE` session; every other endpoint that needs a login uses
  this one (e.g. bookings, #17). Other states get `403 MFA_REQUIRED`, audited.
- `require_roles(...)`: an `ActiveUser` whose role is one of the given ones, else `403 FORBIDDEN`
  (RBAC, `x-roles` in openapi.yaml), audited. Object-level checks ("own only") stay in the
  endpoint, which answers `404` for foreign objects through `hidden_object`, audited.

Every authorisation denial is raised as `AccessDeniedError` and audited as `ACCESS_DENIED` (BR-19,
#100) by its handler `audit_access_denied`.
- `reject_session`: for register and login, which only callers without a session may use.
- `public`: for the probes, which need no login.
- `EnrollingSession`: a session in `MFA_ENROLLMENT_REQUIRED` or `ACTIVE`; for the MFA enrolment
  (A05, #21). `MFA_PENDING` gets `403 MFA_REQUIRED`, audited.

Default deny (#16): every dependency above carries its allowed roles in `AUTHZ_ATTRIBUTE`.
`doctorholiday.auth.policy` reads them from the route table and refuses to start the app if a
route has none, so a new endpoint without an explicit rule never goes live. The session
dependencies also carry their allowed session states in `SESSION_STATES_ATTRIBUTE` (BR-05); the
tests compare them with `x-session-states` in openapi.yaml.
"""

import enum
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from doctorholiday.api.common import client_ip
from doctorholiday.auth.sessions import hash_token, token_from_cookie
from doctorholiday.config import Settings
from doctorholiday.db import DbSession
from doctorholiday.errors import (
    FORBIDDEN_MESSAGE,
    NOT_FOUND_MESSAGE,
    ApiError,
    ErrorCode,
    error_response,
)
from doctorholiday.models import AuditAction, AuditOutcome, Role, SessionState, User, UserSession
from doctorholiday.repositories import sessions, users
from doctorholiday.repositories.audit import audit_target, record_event

logger = logging.getLogger(__name__)

# The roles a dependency lets through; `ANONYMOUS` stands for a request without a session.
AUTHZ_ATTRIBUTE = "authz_roles"
# The session states a dependency lets through (BR-05); absent on routes without a session.
SESSION_STATES_ATTRIBUTE = "session_states"
ANONYMOUS = "ANONYMOUS"
_LOGGED_IN = frozenset(role.value for role in Role)
_ALL_STATES = frozenset(state.value for state in SessionState)
_ACTIVE = frozenset({SessionState.ACTIVE.value})
_ENROLLING = frozenset({SessionState.MFA_ENROLLMENT_REQUIRED.value, SessionState.ACTIVE.value})

_MFA_REQUIRED_MESSAGE = "Please complete the two-factor authentication first."


def _marked[F: Callable[..., object]](
    function: F, roles: frozenset[str], states: frozenset[str] | None = None
) -> F:
    setattr(function, AUTHZ_ATTRIBUTE, roles)
    if states is not None:
        setattr(function, SESSION_STATES_ATTRIBUTE, states)
    return function


@dataclass(frozen=True)
class Authenticated:
    session: UserSession
    user: User


def _authenticate(request: Request, db: Session) -> Authenticated | None:
    token = token_from_cookie(request)
    if token is None:
        return None
    settings: Settings = request.app.state.settings
    # Check and refresh in a short transaction of their own, committed at once: the refresh locks
    # the session row, and held until the request ends, that lock would deadlock with an admin
    # action that deletes this user's sessions while the request waits for one of its locks, e.g.
    # two admins demoting each other (#18). A failed request still counts as activity.
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    with session_factory() as refresh, refresh.begin():
        user_session = sessions.refresh_session(
            refresh,
            token_hash=hash_token(token),
            idle_timeout=timedelta(minutes=settings.session_idle_timeout_minutes),
        )
    if user_session is None:
        return None
    user = users.get_user(db, user_session.user_id)
    # A deactivated or deleted account loses its sessions immediately, not only at the next login.
    if user is None or not user.is_active or user.deleted_at is not None:
        return None
    return Authenticated(session=user_session, user=user)


def _require_session(request: Request, db: DbSession) -> Authenticated:
    authenticated = _authenticate(request, db)
    if authenticated is None:
        raise ApiError(status.HTTP_401_UNAUTHORIZED, ErrorCode.UNAUTHENTICATED, "Please log in.")
    return authenticated


_marked(_require_session, _LOGGED_IN, _ALL_STATES)
CurrentSession = Annotated[Authenticated, Depends(_require_session)]


class DenialReason(enum.StrEnum):
    """`details.reason` of an `ACCESS_DENIED` event; a role denial has none (allow-list, BR-19)."""

    NOT_ADMIN = "NOT_ADMIN"  # demoted or deactivated while the request waited (#18)
    NOT_STAFF = "NOT_STAFF"  # the same for a STAFF caller issuing a reset code (#61)
    OWN_ACCOUNT = "OWN_ACCOUNT"  # an admin resetting their own MFA or issuing their own reset code
    MFA_REQUIRED = "MFA_REQUIRED"  # session not ACTIVE yet
    ACCESS_GRANT_REQUIRED = "ACCESS_GRANT_REQUIRED"  # ADMIN without a TBAC grant (BR-17)
    FOREIGN_OBJECT = "FOREIGN_OBJECT"  # someone else's object behind an own-only check (IDOR)
    UNKNOWN_OBJECT = "UNKNOWN_OBJECT"  # an ID that does not exist, same own-only check
    BOOK_FOR_OTHERS = "BOOK_FOR_OTHERS"  # a PATIENT naming another patient or a guest


class AccessDeniedError(ApiError):
    """An authorisation denial, audited as `ACCESS_DENIED` (BR-19) by `audit_access_denied`.

    `403 FORBIDDEN` unless another answer is given; the response is the same as without the audit.
    Carries IDs only, never database rows: by the time the handler runs, the request transaction
    is rolled back and its session closed. `reason` and `target` are optional details.
    """

    def __init__(
        self,
        actor_id: uuid.UUID,
        *,
        reason: DenialReason | None = None,
        target: str | None = None,
        status_code: int = status.HTTP_403_FORBIDDEN,
        code: ErrorCode = ErrorCode.FORBIDDEN,
        message: str = FORBIDDEN_MESSAGE,
    ) -> None:
        super().__init__(status_code, code, message)
        self.actor_id = actor_id
        self.reason = reason
        self.target = target


def hidden_object(
    actor_id: uuid.UUID, *, kind: str, object_id: uuid.UUID, exists: bool
) -> AccessDeniedError:
    """`404 NOT_FOUND` of an own-only check, exactly like `errors.not_found()`, but audited.

    Someone else's object (`exists`) is `FOREIGN_OBJECT`, an ID that does not exist
    `UNKNOWN_OBJECT`: both answer the same and both write an event (so neither is slower), and the
    log still tells an IDOR attempt from a typo. Only for callers restricted to their own objects;
    for a role that may see every object, an unknown ID is a plain `not_found()`.
    """
    return AccessDeniedError(
        actor_id,
        reason=DenialReason.FOREIGN_OBJECT if exists else DenialReason.UNKNOWN_OBJECT,
        target=audit_target(kind, object_id),
        status_code=status.HTTP_404_NOT_FOUND,
        code=ErrorCode.NOT_FOUND,
        message=NOT_FOUND_MESSAGE,
    )


def _require_states(authenticated: Authenticated, allowed: frozenset[str]) -> None:
    if authenticated.session.state.value not in allowed:
        raise AccessDeniedError(
            authenticated.user.id,
            reason=DenialReason.MFA_REQUIRED,
            code=ErrorCode.MFA_REQUIRED,
            message=_MFA_REQUIRED_MESSAGE,
        )


def _require_active_user(authenticated: CurrentSession) -> User:
    _require_states(authenticated, _ACTIVE)
    return authenticated.user


_marked(_require_active_user, _LOGGED_IN, _ACTIVE)
ActiveUser = Annotated[User, Depends(_require_active_user)]


def _require_enrolling_session(authenticated: CurrentSession) -> Authenticated:
    _require_states(authenticated, _ENROLLING)
    return authenticated


_marked(_require_enrolling_session, _LOGGED_IN, _ENROLLING)
EnrollingSession = Annotated[Authenticated, Depends(_require_enrolling_session)]


def audit_access_denied(request: Request, exc: AccessDeniedError) -> JSONResponse:
    """Exception handler for `AccessDeniedError`: write the event, then answer as the error says.

    It runs once the request transaction (DbSession, scope="function") has been rolled back and
    its connection returned to the pool, so the event outlives the rollback and a denied request
    never holds two connections at once: a flood of denied requests cannot exhaust the pool and
    lose the events (#18 review). A plain `def`, so Starlette runs it in the thread pool. The
    details name the operation (and the reason, if any), never the body. If the event cannot be
    written, the failure is logged and the request is denied all the same.
    """
    route = request.scope.get("route")
    details = {"operationId": getattr(route, "operation_id", None) or "unknown"}
    if exc.reason is not None:
        details["reason"] = exc.reason.value
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    try:
        with session_factory() as session, session.begin():
            record_event(
                session,
                action=AuditAction.ACCESS_DENIED,
                outcome=AuditOutcome.DENIED,
                actor_id=exc.actor_id,
                target=exc.target,
                ip=client_ip(request),
                details=details,
            )
    except SQLAlchemyError:
        logger.exception("access denial not audited", extra={"userId": str(exc.actor_id)})
    return error_response(request, exc.status_code, exc.code, exc.message)


def require_roles(*allowed: Role) -> Callable[..., User]:
    """Dependency: the active user if their role is allowed, else `403 FORBIDDEN`, audited.

    The role comes from the database row of the session's user, never from the request.
    """
    roles = frozenset(allowed)

    def dependency(user: ActiveUser) -> User:
        if user.role not in roles:
            logger.info("role not allowed", extra={"userId": str(user.id), "role": user.role})
            raise AccessDeniedError(user.id)
        return user

    return _marked(dependency, frozenset(role.value for role in roles))


def reject_session(request: Request, db: DbSession) -> None:
    if _authenticate(request, db) is not None:
        raise ApiError(status.HTTP_403_FORBIDDEN, ErrorCode.FORBIDDEN, "You are already logged in.")


_marked(reject_session, frozenset({ANONYMOUS}))


def public() -> None:
    """Dependency: an explicit "no login needed" (the probes). Anyone may call the route."""


_marked(public, frozenset({ANONYMOUS}) | _LOGGED_IN)
