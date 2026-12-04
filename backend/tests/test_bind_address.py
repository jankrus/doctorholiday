"""The server binds to the configured address, loopback by default (#91)."""

import pytest

from doctorholiday import __main__ as entry_point


@pytest.fixture
def uvicorn_arguments(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> dict[str, object]:
    captured: dict[str, object] = {}
    monkeypatch.setattr(entry_point.uvicorn, "run", lambda _app, **kwargs: captured.update(kwargs))
    return captured


def test_the_default_is_loopback(
    uvicorn_arguments: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HOST", raising=False)

    assert entry_point.main() == 0

    assert uvicorn_arguments["host"] == "127.0.0.1"


def test_the_configured_address_is_used(
    uvicorn_arguments: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOST", "0.0.0.0")  # noqa: S104 - what the container image sets

    assert entry_point.main() == 0

    assert uvicorn_arguments["host"] == "0.0.0.0"  # noqa: S104


def test_the_container_image_binds_to_all_interfaces() -> None:
    from pathlib import Path

    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")

    assert "HOST=0.0.0.0" in dockerfile
