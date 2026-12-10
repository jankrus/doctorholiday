"""The client IP behind the ingress reaches the rate limits and the audit log (#75).

The backend sits behind a proxy whose address is the peer of every request. With the proxy in
`TRUSTED_PROXIES`, two clients behind it get separate per-IP counters and the audit events carry
the real address; a forged `X-Forwarded-For` of a client changes nothing.
"""

import random
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from doctorholiday.config import Settings
from doctorholiday.main import create_app
from doctorholiday.models import AuditAction, AuditEvent, RateLimitScope
from tests.db.test_auth import WRONG, counter_row, login, register


def _ip() -> str:
    return f"10.{random.randrange(256)}.{random.randrange(256)}.{random.randrange(1, 255)}"  # noqa: S311


@pytest.fixture
def proxy() -> str:
    return f"192.168.{random.randrange(256)}.{random.randrange(1, 255)}"  # noqa: S311


@pytest.fixture
def app(env: dict[str, str], db_url: str, monkeypatch: pytest.MonkeyPatch, proxy: str) -> FastAPI:
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("TRUSTED_PROXIES", "192.168.0.0/16")
    return create_app(Settings())  # type: ignore[call-arg]


def _behind_proxy(app: FastAPI, proxy: str, client_address: str) -> TestClient:
    """A client whose requests reach the backend from the proxy, with the address appended."""
    client = TestClient(app, base_url="https://testserver", client=(proxy, 50000))
    client.headers["X-Forwarded-For"] = client_address
    return client


def test_two_clients_behind_the_proxy_have_separate_ip_counters(
    app: FastAPI, proxy: str, db_engine: Engine
) -> None:
    first, second = _ip(), _ip()
    email = f"patient-{uuid.uuid4().hex}@example.com"

    with (
        _behind_proxy(app, proxy, first) as client_a,
        _behind_proxy(app, proxy, second) as client_b,
    ):
        login(client_a, email, WRONG)
        login(client_a, email, WRONG)
        login(client_b, email, WRONG)

    counter_a = counter_row(db_engine, first, RateLimitScope.LOGIN_IP)
    counter_b = counter_row(db_engine, second, RateLimitScope.LOGIN_IP)
    assert counter_a is not None
    assert counter_a.attempts == 2
    assert counter_b is not None
    assert counter_b.attempts == 1
    assert counter_row(db_engine, proxy, RateLimitScope.LOGIN_IP) is None


def test_a_forged_left_most_address_neither_counts_nor_shields(
    app: FastAPI, proxy: str, db_engine: Engine
) -> None:
    real, forged = _ip(), _ip()
    email = f"patient-{uuid.uuid4().hex}@example.com"

    # The client claims `forged`; the ingress appends the address it really saw.
    with _behind_proxy(app, proxy, f"{forged}, {real}") as client:
        login(client, email, WRONG)

    counter = counter_row(db_engine, real, RateLimitScope.LOGIN_IP)
    assert counter is not None
    assert counter.attempts == 1
    assert counter_row(db_engine, forged, RateLimitScope.LOGIN_IP) is None


def test_the_audit_log_records_the_real_address(
    app: FastAPI, proxy: str, db_engine: Engine
) -> None:
    real = _ip()
    email = f"patient-{uuid.uuid4().hex}@example.com"

    with _behind_proxy(app, proxy, real) as client:
        assert register(client, email).status_code == 202

    with Session(db_engine) as session:
        addresses = {
            str(event.ip)
            for event in session.scalars(
                select(AuditEvent).where(AuditEvent.action == AuditAction.USER_REGISTERED)
            )
            if str(event.ip) in (real, proxy)
        }
    assert addresses == {real}


def test_a_client_that_is_not_a_trusted_proxy_cannot_choose_its_address(
    app: FastAPI, db_engine: Engine
) -> None:
    peer, claimed = _ip(), _ip()  # 10.x is outside the trusted 192.168.0.0/16
    email = f"patient-{uuid.uuid4().hex}@example.com"

    with _behind_proxy(app, peer, claimed) as client:
        login(client, email, WRONG)

    counter = counter_row(db_engine, peer, RateLimitScope.LOGIN_IP)
    assert counter is not None
    assert counter.attempts == 1
    assert counter_row(db_engine, claimed, RateLimitScope.LOGIN_IP) is None
