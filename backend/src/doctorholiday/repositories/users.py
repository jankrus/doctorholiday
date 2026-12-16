"""Users and their credentials; doctors and patients as the schedule and bookings need them."""

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from doctorholiday.db import violated_constraint
from doctorholiday.models import Credential, RecoveryCode, Role, User
from doctorholiday.repositories.errors import EmailAlreadyRegisteredError


def create_user(
    session: Session, *, email: str, display_name: str | None, role: Role, password_hash: str
) -> User:
    """Insert a user with its credentials. `password_hash` must already be an Argon2id hash."""
    user = User(email=email, display_name=display_name, role=role)
    try:
        with session.begin_nested():
            session.add(user)
            session.flush()
            session.add(Credential(user_id=user.id, password_hash=password_hash))
            session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == "users_email_key":
            raise EmailAlreadyRegisteredError from None
        raise
    return user


def get_user(session: Session, user_id: uuid.UUID) -> User | None:
    return session.get(User, user_id)


def get_user_by_email(session: Session, email: str) -> User | None:
    # citext column: the comparison is case-insensitive. Deleted users have no e-mail (BR-13).
    return session.scalars(select(User).where(User.email == email)).one_or_none()


def set_password_hash(session: Session, user_id: uuid.UUID, password_hash: str) -> None:
    """Replace the user's password hash (must already be Argon2id) and stamp the change."""
    session.execute(
        update(Credential)
        .where(Credential.user_id == user_id)
        .values(password_hash=password_hash, password_changed_at=func.now())
    )


def get_credential(session: Session, user_id: uuid.UUID) -> Credential | None:
    """For the auth module only."""
    return session.get(Credential, user_id)


def _active_doctor_clause() -> tuple[ColumnElement[bool], ...]:
    return (User.role == Role.DOCTOR, User.is_active.is_(True), User.deleted_at.is_(None))


def get_active_doctor(session: Session, doctor_id: uuid.UUID, *, lock: bool = False) -> User | None:
    """The user if it is an active, not deleted `DOCTOR` (BR-08, BR-09, BR-12), else None.

    `lock=True` serialises the writes that depend on the doctor's schedule and bookings
    (`FOR NO KEY UPDATE` until the transaction ends): bookings, reschedulings, absences and
    working hours of one doctor then run one after the other, so a check before a write (e.g. "no
    booked appointment in this absence") cannot be invalidated by a concurrent write, and
    conflicting inserts on the exclusion constraints never deadlock (#74). It does not block the
    `FOR KEY SHARE` locks that foreign key checks take on the same row.
    """
    statement = select(User).where(User.id == doctor_id, *_active_doctor_clause())
    if lock:
        statement = statement.with_for_update(key_share=True)
    return session.scalars(statement.execution_options(populate_existing=True)).one_or_none()


def list_active_doctors(session: Session, *, doctor_id: uuid.UUID | None = None) -> Sequence[User]:
    """Active doctors sorted by display name, optionally only one."""
    statement = select(User).where(*_active_doctor_clause())
    if doctor_id is not None:
        statement = statement.where(User.id == doctor_id)
    return session.scalars(statement.order_by(User.display_name, User.id)).all()


def page_active_doctors(session: Session, *, limit: int, offset: int) -> tuple[Sequence[User], int]:
    """A page of active doctors sorted by display name, and their total count."""
    total = session.scalar(select(func.count()).select_from(User).where(*_active_doctor_clause()))
    items = session.scalars(
        select(User)
        .where(*_active_doctor_clause())
        .order_by(User.display_name, User.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return items, total or 0


def get_users(session: Session, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, User]:
    """Users by ID in one query, e.g. the doctors and patients of a page of appointments."""
    ids = set(user_ids)
    if not ids:
        return {}
    return {user.id: user for user in session.scalars(select(User).where(User.id.in_(ids)))}


def get_active_patient_by_email(session: Session, email: str) -> User | None:
    """The active `PATIENT` with this e-mail, for bookings by staff (BR-09); else None."""
    return session.scalars(
        select(User).where(
            User.email == email,
            User.role == Role.PATIENT,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    ).one_or_none()


def lock_user(session: Session, user_id: uuid.UUID) -> bool:
    """Lock the user's row until the transaction ends (`FOR NO KEY UPDATE`), e.g. so concurrent
    bookings of one patient cannot both pass the open-appointment limit (BR-09).

    True if the user is still active and not deleted once the lock is held. A deactivation or
    account deletion (BR-13) that committed while this waited is seen here, so no booking is made
    for an account that is gone; the row is then not locked, and the caller should give up.
    """
    return (
        session.scalar(
            select(User.id)
            .where(User.id == user_id, User.is_active.is_(True), User.deleted_at.is_(None))
            .with_for_update(key_share=True)
        )
        is not None
    )


# ---------- User management (A15, A17, A18, A24, A25, A33; #18) ----------


def page_users(
    session: Session,
    *,
    limit: int,
    offset: int,
    role: Role | None = None,
    is_active: bool | None = None,
) -> tuple[Sequence[tuple[User, bool]], int]:
    """A page of users that are not deleted, oldest first, each with whether MFA is enabled, and
    the total number of matches (A15, BR-20).

    Only the `mfa_enabled` column of `credentials` is read; password hash, MFA secret and recovery
    codes are never loaded (requirements.md, Credential).
    """
    conditions: list[ColumnElement[bool]] = [User.deleted_at.is_(None)]
    if role is not None:
        conditions.append(User.role == role)
    if is_active is not None:
        conditions.append(User.is_active.is_(is_active))
    total = session.scalar(select(func.count()).select_from(User).where(*conditions)) or 0
    rows = session.execute(
        select(User, func.coalesce(Credential.mfa_enabled, False))
        .outerjoin(Credential, Credential.user_id == User.id)
        .where(*conditions)
        .order_by(User.created_at, User.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return [(user, mfa_enabled) for user, mfa_enabled in rows], total


def is_mfa_enabled(session: Session, user_id: uuid.UUID) -> bool:
    """Whether the user has confirmed MFA; reads that one column only."""
    return bool(session.scalar(select(Credential.mfa_enabled).where(Credential.user_id == user_id)))


def lock_existing_user(session: Session, user_id: uuid.UUID) -> User | None:
    """The user, locked until the transaction ends (`FOR NO KEY UPDATE`) and freshly read, or None
    if it does not exist or was deleted: deleted accounts count as nonexistent (BR-13)."""
    return session.scalars(
        select(User)
        .where(User.id == user_id, User.deleted_at.is_(None))
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).one_or_none()


def lock_active_admin(session: Session, user_id: uuid.UUID, *, shared: bool = False) -> bool:
    """Lock the user's row until the transaction ends if it is an active, not deleted `ADMIN`;
    True if so.

    `shared=False` takes `FOR NO KEY UPDATE`, e.g. before creating a TBAC grant (#55), so two
    requests of one admin run one after the other. `shared=True` takes `FOR SHARE`, e.g. while an
    invitation of this admin is accepted: a concurrent role change or deactivation (which takes
    `FOR NO KEY UPDATE`) then either commits first and is seen here, or waits for this transaction.
    """
    statement = select(User.id).where(
        User.id == user_id,
        User.role == Role.ADMIN,
        User.is_active.is_(True),
        User.deleted_at.is_(None),
    )
    statement = (
        statement.with_for_update(read=True)
        if shared
        else statement.with_for_update(key_share=True)
    )
    return session.scalar(statement) is not None


def lock_active_admins(session: Session) -> set[uuid.UUID]:
    """The IDs of all active admins, their rows locked until the transaction ends (BR-15).

    Every user management change (role change, deactivation, reactivation, MFA reset, and the
    admin-issued password reset code, A34) calls it before locking its target, so all of them take
    their locks in the same order (admins by ID, then the target) and two of them cannot deadlock.
    A request that waits here re-reads the rows once the other one commits: an admin demoted or
    deactivated in the meantime no longer counts, so concurrent requests cannot remove the last
    active admin, and a caller who lost the role meanwhile is no longer in the result
    (`api.users._lock_admins` refuses them).
    """
    return set(
        session.scalars(
            select(User.id)
            .where(User.role == Role.ADMIN, User.is_active.is_(True), User.deleted_at.is_(None))
            .order_by(User.id)
            .with_for_update(key_share=True)
        )
    )


def has_mfa_data(session: Session, user_id: uuid.UUID) -> bool:
    """Whether the user has MFA enabled or an unconfirmed secret from an unfinished enrolment."""
    return bool(
        session.scalar(
            select(func.count())
            .select_from(Credential)
            .where(Credential.user_id == user_id, Credential.mfa_secret_enc.is_not(None))
        )
    )


def reset_mfa(session: Session, user_id: uuid.UUID) -> None:
    """Delete the TOTP secret and the recovery codes of the user (BR-16)."""
    session.execute(
        update(Credential)
        .where(Credential.user_id == user_id)
        .values(mfa_secret_enc=None, mfa_enabled=False, totp_last_step=None)
    )
    session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user_id))


def erase_user(session: Session, user: User) -> None:
    """Erase the account's personal data and credentials (BR-13): e-mail and display name, the
    credential row (password hash, MFA secret) and the recovery codes. The account is deactivated
    and marked deleted; the row stays, so past appointments and audit events keep its ID."""
    session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    session.execute(delete(Credential).where(Credential.user_id == user.id))
    user.email = None
    user.display_name = None
    user.is_active = False
    user.deleted_at = func.now()
    session.flush()
