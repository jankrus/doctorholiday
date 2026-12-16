"""MFA recovery codes (BR-07): ten single-use codes `xxxxx-xxxxx` from the base32 alphabet
(lowercase, ~50 bits each), returned once at enrolment and stored only as Argon2id hashes, with
the same hasher as passwords: a leaked table cannot be checked cheaply."""

import secrets

from argon2.exceptions import InvalidHashError, VerificationError

from doctorholiday.auth.passwords import hasher

COUNT = 10
_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_HALF = 5


def _half() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(_HALF))


def generate() -> list[str]:
    codes: set[str] = set()
    while len(codes) < COUNT:
        codes.add(f"{_half()}-{_half()}")
    return list(codes)


def hash_code(code: str) -> str:
    return hasher.hash(code)


def verify_code(code_hash: str, code: str) -> bool:
    try:
        return hasher.verify(code_hash, code)
    except (VerificationError, InvalidHashError):
        # VerifyMismatchError is a VerificationError; an undecodable hash never matches.
        return False
