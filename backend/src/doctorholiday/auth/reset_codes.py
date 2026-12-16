"""One-time password reset codes issued by the practice (BR-25, #61).

A staff member or admin issues a code by phone or in person; the user redeems it once, within
`VALIDITY`, to set a new password. The code is generated from the CSPRNG and stored only as an
Argon2id hash, the same hasher as passwords (`auth.passwords`).
"""

import secrets
from datetime import timedelta

from doctorholiday.auth.passwords import hash_password, verify_password

VALIDITY = timedelta(minutes=15)
MAX_FAILED_ATTEMPTS = 5

_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"


def generate() -> str:
    """A code in the form `xxxxx-xxxxx` (lowercase base32 alphabet, about 50 bits)."""
    part = "".join(secrets.choice(_ALPHABET) for _ in range(5))
    other = "".join(secrets.choice(_ALPHABET) for _ in range(5))
    return f"{part}-{other}"


def hash_code(code: str) -> str:
    return hash_password(code)


def verify_code(code_hash: str, code: str) -> bool:
    return verify_password(code_hash, code)
