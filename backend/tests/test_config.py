import base64

import pytest

from doctorholiday.config import ConfigError, LogLevel, load_settings

REQUIRED = ["DATABASE_URL", "MFA_ENCRYPTION_KEY", "ALLOWED_ORIGINS"]


def test_loads_valid_environment(env: dict[str, str]) -> None:
    settings = load_settings()

    assert settings.port == 8080
    assert settings.log_level is LogLevel.DEBUG
    assert settings.allowed_origins == ["https://doctorholiday.localhost"]


def test_defaults(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PORT")
    monkeypatch.delenv("LOG_LEVEL")

    settings = load_settings()

    assert settings.trusted_proxies == []
    assert settings.host == "127.0.0.1"
    assert settings.port == 8080
    assert settings.log_level is LogLevel.INFO
    assert settings.session_idle_timeout_minutes == 30
    assert settings.session_absolute_timeout_minutes == 480
    assert settings.session_mfa_pending_timeout_minutes == 5
    assert settings.mfa_max_failures_per_user == 5
    assert settings.mfa_failure_window_minutes == 15
    assert settings.mfa_lockout_minutes == 15
    assert settings.login_max_failures_per_account == 5
    assert settings.login_max_failures_per_ip == 20
    assert settings.login_failure_window_minutes == 15
    assert settings.login_lockout_minutes == 15
    assert settings.registration_max_per_ip == 10
    assert settings.registration_window_minutes == 60
    assert settings.invitation_max_failures_per_ip == 10
    assert settings.invitation_failure_window_minutes == 15
    assert settings.invitation_lockout_minutes == 15
    assert settings.password_reset_max_failures_per_ip == 10
    assert settings.password_reset_window_minutes == 15
    assert settings.password_reset_lockout_minutes == 15


def test_secrets_are_masked_in_repr(env: dict[str, str]) -> None:
    text = repr(load_settings())

    assert env["MFA_ENCRYPTION_KEY"] not in text
    assert "db-password-sentinel" not in text


@pytest.mark.parametrize("name", REQUIRED)
def test_missing_required_variable(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.delenv(name)

    with pytest.raises(ConfigError) as exc_info:
        load_settings()

    assert exc_info.value.errors == [f"{name}: is missing"]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATABASE_URL", "mysql://dh:invalid-secret-sentinel@db/doctorholiday"),
        ("MFA_ENCRYPTION_KEY", "invalid-secret-sentinel"),
        # Valid base64, but 23 instead of 32 bytes.
        ("MFA_ENCRYPTION_KEY", base64.urlsafe_b64encode(b"invalid-secret-sentinel").decode()),
        ("ALLOWED_ORIGINS", "*"),
        ("ALLOWED_ORIGINS", "https://*.example.org"),
        ("ALLOWED_ORIGINS", "https://doctorholiday.localhost/app"),
        ("ALLOWED_ORIGINS", "https://user:invalid-secret-sentinel@example.org"),
        ("ALLOWED_ORIGINS", "doctorholiday.localhost"),
        ("ALLOWED_ORIGINS", " , "),
        ("TRUSTED_PROXIES", "invalid-secret-sentinel"),
        ("TRUSTED_PROXIES", "0.0.0.0/0"),
        ("TRUSTED_PROXIES", "::/0"),
        ("TRUSTED_PROXIES", "10.0.0.0/8, invalid-secret-sentinel"),
        ("HOST", "invalid-secret-sentinel"),
        ("HOST", "0.0.0.0/0"),
        ("HOST", "localhost"),
        ("PORT", "80"),
        ("PORT", "invalid-secret-sentinel"),
        ("LOG_LEVEL", "TRACE"),
        ("SESSION_IDLE_TIMEOUT_MINUTES", "0"),
        ("SESSION_IDLE_TIMEOUT_MINUTES", "1441"),
        ("SESSION_ABSOLUTE_TIMEOUT_MINUTES", "10081"),
        # Shorter than the default idle timeout of 30 minutes.
        ("SESSION_ABSOLUTE_TIMEOUT_MINUTES", "29"),
        # MFA_PENDING lasts at most 5 minutes (#21).
        ("SESSION_MFA_PENDING_TIMEOUT_MINUTES", "0"),
        ("SESSION_MFA_PENDING_TIMEOUT_MINUTES", "6"),
        ("MFA_MAX_FAILURES_PER_USER", "0"),
        ("MFA_MAX_FAILURES_PER_USER", "101"),
        ("MFA_FAILURE_WINDOW_MINUTES", "1441"),
        ("MFA_LOCKOUT_MINUTES", "0"),
        # Invitation acceptance (#77).
        ("INVITATION_MAX_FAILURES_PER_IP", "0"),
        ("INVITATION_MAX_FAILURES_PER_IP", "1001"),
        ("INVITATION_FAILURE_WINDOW_MINUTES", "1441"),
        ("INVITATION_LOCKOUT_MINUTES", "0"),
        ("INVITATION_LOCKOUT_MINUTES", "1441"),
    ],
)
def test_invalid_value_is_named_but_not_echoed(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ConfigError) as exc_info:
        load_settings()

    errors = exc_info.value.errors
    assert len(errors) == 1
    assert errors[0].startswith(f"{name}: ")
    assert "invalid-secret-sentinel" not in str(errors)
    assert value not in str(errors)


def test_multiple_origins_are_split_and_normalised(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.example.org/, http://localhost:5173")

    assert load_settings().allowed_origins == ["https://a.example.org", "http://localhost:5173"]


def test_trusted_proxies_are_parsed(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUSTED_PROXIES", "192.168.0.0/16, 10.1.2.3 ,fd00::/8")

    assert [str(network) for network in load_settings().trusted_proxies] == [
        "192.168.0.0/16",
        "10.1.2.3/32",
        "fd00::/8",
    ]


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.1", "192.168.1.20", "::1", "::"])  # noqa: S104 - values of the setting, nothing binds here
def test_a_valid_host_is_accepted(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    monkeypatch.setenv("HOST", host)

    assert load_settings().host == host
