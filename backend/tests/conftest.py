import base64
import logging
import re
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from doctorholiday.config import Settings
from doctorholiday.main import create_app

SECURITY_REQUIREMENT = re.compile(r"^SR-(0[1-9]|1[01])$")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """A test that says which security requirement it verifies must name a real one (#22)."""
    for item in items:
        for marker in item.iter_markers("sr"):
            ids = marker.args
            if not ids or not all(
                isinstance(i, str) and SECURITY_REQUIREMENT.match(i) for i in ids
            ):
                raise pytest.UsageError(
                    f"{item.nodeid}: the sr marker takes ids like 'SR-03' (SR-01 to SR-11), "
                    f"got {ids!r}"
                )


# Dummy values for tests only. Nothing listens on port 1, so the database is unreachable.
TEST_ENV = {
    "DATABASE_URL": "postgresql+psycopg://dh:db-password-sentinel@127.0.0.1:1/doctorholiday",
    # Encoded at runtime, so no secret-looking literal sits in the repo (Gitleaks).
    "MFA_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"mfa-key-sentinel-0123456789abcde").decode(),
    "ALLOWED_ORIGINS": "https://doctorholiday.localhost",
    "PORT": "8080",
    "LOG_LEVEL": "DEBUG",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    return dict(TEST_ENV)


@pytest.fixture
def settings(env: dict[str, str]) -> Settings:
    return Settings()  # type: ignore[call-arg]


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def restore_logging() -> Iterator[None]:
    """A test that runs a command configures the root logger; undo that afterwards."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    yield
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)
