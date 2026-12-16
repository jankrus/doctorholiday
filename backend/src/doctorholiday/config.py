"""Application settings, loaded only from environment variables (AGENTS.md rule 1).

The process fails fast at startup if a variable is missing or invalid. Error messages name the
variable and the problem, never the value, because the value may be a secret.
"""

import base64
import binascii
import re
from enum import StrEnum
from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_FERNET_KEY = re.compile(r"^[A-Za-z0-9_-]{43}=$")


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class DatabaseSettings(BaseSettings):
    """What the one-off jobs (`doctorholiday.jobs`) need: the database and the log level, no
    other secrets (AGENTS.md rule 6). The API's `Settings` extend it."""

    # No env_file: in the cluster the variables come from Kubernetes Secrets, locally from
    # `uv run --env-file .env` (see backend/README.md).
    model_config = SettingsConfigDict(frozen=True, extra="ignore")

    database_url: SecretStr
    log_level: LogLevel = LogLevel.INFO

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("must start with postgresql+psycopg://")
        return value


class Settings(DatabaseSettings):
    mfa_encryption_key: SecretStr
    allowed_origins: Annotated[list[str], NoDecode]
    # The address the server binds to (#91). Loopback by default, so a developer's laptop does not
    # serve the API to the network; the container sets HOST=0.0.0.0 (backend/Dockerfile) because
    # the pod network and the NetworkPolicies are the boundary there.
    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1024, le=65535)
    # Proxies whose X-Forwarded-For is trusted (#75): IP addresses or CIDR ranges, never a wildcard.
    # Empty (the default): no proxy is trusted and the client IP is the direct peer. In the cluster
    # this is the pod network, which only the ingress controller may reach (NetworkPolicy, #41).
    trusted_proxies: Annotated[list[IPv4Network | IPv6Network], NoDecode] = []
    # Login sessions (#14): ended after this long without a request (idle) and at the latest this
    # long after the login (absolute), whatever the activity.
    session_idle_timeout_minutes: int = Field(default=30, ge=1, le=1440)
    session_absolute_timeout_minutes: int = Field(default=480, ge=1, le=10080)
    # A login that still waits for its MFA code (MFA_PENDING) ends this long after the password at
    # the latest (#21): a stolen password gets only a short window to guess codes in.
    session_mfa_pending_timeout_minutes: int = Field(default=5, ge=1, le=5)
    # Rate limiting (BR-03, auth/rate_limiting.py). Login: this many failed logins per e-mail
    # address or per client IP within the window lock that key for the lockout time. The IP limit
    # is higher because a practice or household shares one IP behind NAT.
    login_max_failures_per_account: int = Field(default=5, ge=1, le=100)
    login_max_failures_per_ip: int = Field(default=20, ge=1, le=1000)
    login_failure_window_minutes: int = Field(default=15, ge=1, le=1440)
    login_lockout_minutes: int = Field(default=15, ge=1, le=1440)
    # Registration: this many requests per client IP within the window lock that IP until the
    # window has passed once more.
    registration_max_per_ip: int = Field(default=10, ge=1, le=1000)
    registration_window_minutes: int = Field(default=60, ge=1, le=1440)
    # Re-authentication (password change, account deletion): this many wrong passwords per user
    # within the window lock that user's re-authentication for the lockout time.
    reauth_max_failures_per_user: int = Field(default=5, ge=1, le=100)
    reauth_window_minutes: int = Field(default=15, ge=1, le=1440)
    reauth_lockout_minutes: int = Field(default=15, ge=1, le=1440)
    # MFA verification (#21, #76): this many wrong TOTP or recovery codes per user within the window
    # lock that user's MFA verification for the lockout time. Per user, not per session, so a new
    # login does not reset the counter.
    mfa_max_failures_per_user: int = Field(default=5, ge=1, le=100)
    mfa_failure_window_minutes: int = Field(default=15, ge=1, le=1440)
    mfa_lockout_minutes: int = Field(default=15, ge=1, le=1440)
    # Invitation acceptance (#77): this many invalid tokens per client IP within the window lock
    # that IP for the lockout time.
    invitation_max_failures_per_ip: int = Field(default=10, ge=1, le=1000)
    invitation_failure_window_minutes: int = Field(default=15, ge=1, le=1440)
    invitation_lockout_minutes: int = Field(default=15, ge=1, le=1440)

    # Password reset with a code (A35): this many failed redemptions per client IP within the
    # window lock that IP for the lockout time.
    password_reset_max_failures_per_ip: int = Field(default=10, ge=1, le=1000)
    password_reset_window_minutes: int = Field(default=15, ge=1, le=1440)
    password_reset_lockout_minutes: int = Field(default=15, ge=1, le=1440)

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _parse_trusted_proxies(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        networks = []
        for entry in (part.strip() for part in value.split(",") if part.strip()):
            try:
                network = ip_network(entry, strict=False)
            except ValueError:
                raise ValueError(
                    "must be a comma-separated list of IP addresses or CIDR ranges"
                ) from None
            if network.prefixlen == 0:
                raise ValueError(
                    "must not trust every address (a range with prefix length 0 is a wildcard)"
                )
            networks.append(network)
        return networks

    @field_validator("host")
    @classmethod
    def _check_host(cls, value: str) -> str:
        try:
            ip_address(value)
        except ValueError:
            raise ValueError("must be an IPv4 or IPv6 address") from None
        return value

    @field_validator("mfa_encryption_key")
    @classmethod
    def _check_mfa_encryption_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        try:
            valid = bool(_FERNET_KEY.match(raw)) and len(base64.urlsafe_b64decode(raw)) == 32
        except (binascii.Error, ValueError):
            valid = False
        if not valid:
            raise ValueError("must be 32 random bytes, base64url-encoded with padding (44 chars)")
        return value

    @field_validator("session_absolute_timeout_minutes")
    @classmethod
    def _check_absolute_timeout(cls, value: int, info: ValidationInfo) -> int:
        idle = info.data.get("session_idle_timeout_minutes")  # absent if itself invalid
        if idle is not None and value < idle:
            raise ValueError("must not be shorter than SESSION_IDLE_TIMEOUT_MINUTES")
        return value

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("allowed_origins")
    @classmethod
    def _check_origins(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("must contain at least one origin")
        for origin in value:
            parts = urlsplit(origin)
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or "*" in origin
                or parts.username is not None
                or parts.path not in ("", "/")
                or parts.query
                or parts.fragment
            ):
                raise ValueError("must be a comma-separated list of http(s)://host[:port] origins")
        return [origin.rstrip("/") for origin in value]


class ConfigError(Exception):
    """Invalid configuration. `errors` is safe to log: variable names and reasons only."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("invalid configuration")
        self.errors = errors


def load_settings() -> Settings:
    """The API's settings."""
    return _load(Settings)


def load_database_settings() -> DatabaseSettings:
    """A job's settings: `DATABASE_URL` and `LOG_LEVEL` only."""
    return _load(DatabaseSettings)


def _load[T: DatabaseSettings](cls: type[T]) -> T:
    try:
        return cls()  # type: ignore[call-arg]  # fields are filled from the environment
    except ValidationError as exc:
        # Only `loc` and `msg`: pydantic's default string form also contains the input value.
        errors = [
            f"{str(error['loc'][0]).upper()}: "
            + ("is missing" if error["type"] == "missing" else error["msg"])
            for error in exc.errors(include_input=False, include_url=False)
        ]
        raise ConfigError(errors) from None
