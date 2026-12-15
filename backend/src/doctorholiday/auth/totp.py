"""TOTP (RFC 6238) for MFA, via pyotp: SHA-1, 6 digits, 30-second steps (BR-06). No TOTP maths here.

The time is always passed in (the endpoint uses the database clock, repositories/clock.py), so
the checks are testable with a fixed clock. A code is accepted for the current step and one step
either side (clock skew), and only if its step is later than the last accepted one, so no code is
accepted twice (RFC 6238 §5.2, `credentials.totp_last_step`).
"""

import hmac
import re
from datetime import datetime

import pyotp

ISSUER = "Doctor Holiday"
DIGITS = 6
INTERVAL = 30
# 160 bits (RFC 4226 §4 recommends at least 128, 160 is the HMAC-SHA-1 block-size choice).
_SECRET_LENGTH = 32
_SKEW = (-1, 0, 1)
_CODE = re.compile(r"[0-9]{6}")


def new_secret() -> str:
    """A fresh random secret: 32 base32 characters (160 bits)."""
    return pyotp.random_base32(length=_SECRET_LENGTH)


def provisioning_uri(secret: str, account: str) -> str:
    """The `otpauth://totp/...` URI for the authenticator app's QR code."""
    return pyotp.TOTP(secret, digits=DIGITS, interval=INTERVAL).provisioning_uri(
        name=account, issuer_name=ISSUER
    )


def time_step(at: datetime) -> int:
    return int(at.timestamp()) // INTERVAL


def matching_step(secret: str, code: str, *, at: datetime, last_step: int | None) -> int | None:
    """The time step whose code equals `code`, if it is within ±1 step of `at` and later than
    `last_step`; otherwise None. Codes are compared as strings (leading zeros) in constant time,
    and all three candidates are always computed."""
    if not _CODE.fullmatch(code):
        return None
    generator = pyotp.TOTP(secret, digits=DIGITS, interval=INTERVAL)
    current = time_step(at)
    matched = None
    for offset in _SKEW:
        if hmac.compare_digest(generator.at(at, counter_offset=offset), code):
            matched = current + offset
    if matched is None or (last_step is not None and matched <= last_step):
        return None
    return matched
