"""Login sessions. Rows hold only the SHA-256 of the token (doctorholiday.auth.sessions).

Timeouts are compared with the database's `now()`, so there is a single clock for creating,
checking and refreshing a session.
"""

import uuid
from datetime import timedelta

from sqlalchemy import delete, func, update
from sqlalchemy.orm import Session

from doctorholiday.models import SessionState, UserSession


def create_session(
    session: Session,
    *,
    token_hash: bytes,
    user_id: uuid.UUID,
    state: SessionState,
    absolute_timeout: timedelta,
) -> UserSession:
    user_session = UserSession(
        token_hash=token_hash,
        user_id=user_id,
        state=state,
        expires_at=func.now() + absolute_timeout,
    )
    session.add(user_session)
    session.flush()
    return user_session


def refresh_session(
    session: Session, *, token_hash: bytes, idle_timeout: timedelta
) -> UserSession | None:
    """The session with this token if it has neither reached its absolute expiry nor been idle
    for `idle_timeout`; marks it as used now. None for unknown or timed-out sessions.

    Check and refresh are one statement, so a session cannot time out in between.
    """
    return session.scalars(
        update(UserSession)
        .where(
            UserSession.token_hash == token_hash,
            UserSession.expires_at > func.now(),
            UserSession.last_seen_at > func.now() - idle_timeout,
        )
        .values(last_seen_at=func.now())
        .returning(UserSession)
    ).one_or_none()


def delete_other_sessions(session: Session, *, user_id: uuid.UUID, keep_token_hash: bytes) -> None:
    """Delete every session of the user except the one with this token (BR-15)."""
    session.execute(
        delete(UserSession).where(
            UserSession.user_id == user_id, UserSession.token_hash != keep_token_hash
        )
    )


def delete_all_sessions(session: Session, *, user_id: uuid.UUID) -> None:
    """Delete every session of the user, e.g. after a role change or deactivation (BR-15)."""
    session.execute(delete(UserSession).where(UserSession.user_id == user_id))


def rotate_token(session: Session, *, old_token_hash: bytes, new_token_hash: bytes) -> None:
    """Give the session a new token, so the old cookie value stops working (BR-05)."""
    session.execute(
        update(UserSession)
        .where(UserSession.token_hash == old_token_hash)
        .values(token_hash=new_token_hash)
    )


def delete_session(session: Session, *, token_hash: bytes) -> None:
    """Delete the session with this token, whether or not it has timed out."""
    session.execute(delete(UserSession).where(UserSession.token_hash == token_hash))


def change_state(
    session: Session,
    *,
    old_token_hash: bytes,
    expected_state: SessionState,
    new_token_hash: bytes,
    state: SessionState,
    absolute_timeout: timedelta | None = None,
) -> bool:
    """Move the session from `expected_state` to `state` under a new token, in one statement
    (BR-05: the session ID is rotated on every state change, so a token fixed or seen before the
    MFA step is useless afterwards). With `absolute_timeout` the absolute expiry starts anew from
    now; without it the session keeps the expiry its login gave it.

    A compare-and-swap: returns False, changing nothing, if the session was meanwhile logged out,
    rotated by a concurrent request or has expired, so the caller can roll back what it did."""
    values: dict[str, object] = {"token_hash": new_token_hash, "state": state}
    if absolute_timeout is not None:
        values["expires_at"] = func.now() + absolute_timeout
    changed = session.execute(
        update(UserSession)
        .where(
            UserSession.token_hash == old_token_hash,
            UserSession.state == expected_state,
            UserSession.expires_at > func.now(),
        )
        .values(values)
        .returning(UserSession.id)
    ).first()
    return changed is not None
