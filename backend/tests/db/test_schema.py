"""The ORM models mirror the migrated schema, and the application role has least privilege."""

import secrets
from datetime import timedelta

import pytest
from sqlalchemy import Engine, delete, func, insert, inspect, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from doctorholiday.db import violated_constraint
from doctorholiday.models import (
    Appointment,
    AuditEvent,
    Base,
    Invitation,
    PracticeSettings,
    Role,
    User,
)
from tests.db.conftest import UserFactory


def test_every_table_has_a_model(db_engine: Engine) -> None:
    tables = set(inspect(db_engine).get_table_names()) - {"schema_migrations"}
    assert tables == set(Base.metadata.tables)


@pytest.mark.parametrize("table", sorted(Base.metadata.tables))
def test_model_columns_match_the_table(db_engine: Engine, table: str) -> None:
    model = Base.metadata.tables[table]
    columns = {column["name"]: column for column in inspect(db_engine).get_columns(table)}

    assert set(columns) == set(model.columns.keys())
    for column in model.columns:
        reflected = columns[column.name]
        assert reflected["nullable"] == column.nullable, f"{table}.{column.name} nullability"
        assert (reflected["default"] is not None) == (column.server_default is not None), (
            f"{table}.{column.name} default"
        )


@pytest.mark.parametrize("table", sorted(Base.metadata.tables))
def test_model_foreign_keys_match_the_table(db_engine: Engine, table: str) -> None:
    reflected = {
        (tuple(fk["constrained_columns"]), fk["referred_table"], fk["options"].get("ondelete"))
        for fk in inspect(db_engine).get_foreign_keys(table)
    }
    model = {
        ((fk.parent.name,), fk.column.table.name, fk.ondelete)
        for fk in Base.metadata.tables[table].foreign_keys
    }
    assert reflected == model


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(update(AuditEvent).values(outcome="SUCCESS"), id="update-audit-events"),
        pytest.param(delete(AuditEvent), id="delete-audit-events"),
        pytest.param(delete(User), id="delete-users"),
        pytest.param(delete(Appointment), id="delete-appointments"),
        pytest.param(
            insert(PracticeSettings).values(id=2, practice_name="x"), id="insert-practice-settings"
        ),
        pytest.param(delete(PracticeSettings), id="delete-practice-settings"),
        pytest.param(text("SELECT version FROM schema_migrations"), id="read-schema-migrations"),
        pytest.param(text("CREATE TABLE intruder (id int)"), id="create-table"),
        pytest.param(text("TRUNCATE appointments"), id="truncate"),
    ],
)
def test_application_role_is_refused(db_session: Session, statement: object) -> None:
    with pytest.raises(ProgrammingError) as exc_info:
        db_session.execute(statement)  # type: ignore[call-overload]
    assert exc_info.value.orig.sqlstate == "42501"  # type: ignore[union-attr]  # insufficient_privilege


# ---------- Invitations (V008, #55) ----------


def _invitation(session: Session, inviter: User, email: str, **values: object) -> Invitation:
    invitation = Invitation(
        email=email,
        role=Role.DOCTOR,
        display_name="Dr. Test",
        token_hash=secrets.token_bytes(32),
        invited_by_id=inviter.id,
        expires_at=func.now() + timedelta(hours=72),
        **values,
    )
    session.add(invitation)
    session.flush()
    return invitation


def _violation(session: Session, inviter: User, email: str, **values: object) -> str | None:
    with pytest.raises(IntegrityError) as exc_info, session.begin_nested():
        _invitation(session, inviter, email, **values)
    return violated_constraint(exc_info.value)


def test_an_invitation_is_either_accepted_or_revoked(
    db_session: Session, make_user: UserFactory
) -> None:
    admin, user = make_user(Role.ADMIN), make_user(Role.DOCTOR)
    both = {"accepted_at": func.now(), "user_id": user.id, "revoked_at": func.now()}

    assert _violation(db_session, admin, "both@example.com", **both) == "invitations_revoked_check"


def test_one_open_invitation_per_email(db_session: Session, make_user: UserFactory) -> None:
    admin = make_user(Role.ADMIN)
    first = _invitation(db_session, admin, "open@example.com")

    assert _violation(db_session, admin, "Open@Example.com") == "invitations_one_open_per_email"

    first.revoked_at = func.now()
    db_session.flush()
    _invitation(db_session, admin, "Open@Example.com")
