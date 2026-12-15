"""MFA building blocks without a database (#21): TOTP checks with a fixed clock, the AES-GCM
secret box and the recovery codes."""

import base64
import re
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest
from pydantic import SecretStr

from doctorholiday.auth import recovery_codes, secret_box, totp
from doctorholiday.auth.secret_box import SecretBoxError

T = datetime(2030, 1, 7, 12, 0, 15, tzinfo=UTC)
KEY = SecretStr(base64.urlsafe_b64encode(b"k" * 32).decode())
OTHER_KEY = SecretStr(base64.urlsafe_b64encode(b"o" * 32).decode())
USER = uuid.uuid4()


def code(secret: str, at: datetime) -> str:
    return pyotp.TOTP(secret).at(at)


# ---------- TOTP ----------


def test_new_secret_is_160_bits_base32() -> None:
    secret = totp.new_secret()

    assert re.fullmatch("[A-Z2-7]{32}", secret)
    assert len(base64.b32decode(secret)) == 20
    assert totp.new_secret() != secret


def test_provisioning_uri_parameters() -> None:
    secret = totp.new_secret()
    uri = totp.provisioning_uri(secret, "someone@example.com")

    parsed = urlparse(uri)
    query = parse_qs(parsed.query)
    assert uri.startswith("otpauth://totp/")
    assert len(uri) <= 512
    assert "someone%40example.com" in parsed.path or "someone@example.com" in parsed.path
    assert query["secret"] == [secret]
    assert query["issuer"] == ["Doctor Holiday"]
    assert query.get("algorithm", ["SHA1"]) == ["SHA1"]
    assert query.get("digits", ["6"]) == ["6"]
    assert query.get("period", ["30"]) == ["30"]


def test_time_step_is_thirty_seconds() -> None:
    assert totp.time_step(T) == int(T.timestamp()) // 30
    assert totp.time_step(T + timedelta(seconds=30)) == totp.time_step(T) + 1


def test_current_code_is_accepted() -> None:
    secret = totp.new_secret()

    assert totp.matching_step(secret, code(secret, T), at=T, last_step=None) == totp.time_step(T)


@pytest.mark.parametrize("offset", [-1, 1])
def test_one_step_skew_is_accepted(offset: int) -> None:
    secret = totp.new_secret()
    other = code(secret, T + timedelta(seconds=30 * offset))

    assert totp.matching_step(secret, other, at=T, last_step=None) == totp.time_step(T) + offset


def test_code_from_two_steps_ago_is_rejected() -> None:
    secret = totp.new_secret()

    assert (
        totp.matching_step(secret, code(secret, T - timedelta(seconds=60)), at=T, last_step=None)
        is None
    )


def test_step_not_after_last_step_is_rejected() -> None:
    secret = totp.new_secret()
    step = totp.time_step(T)

    assert totp.matching_step(secret, code(secret, T), at=T, last_step=step) is None
    assert (
        totp.matching_step(secret, code(secret, T - timedelta(seconds=30)), at=T, last_step=step)
        is None
    )
    next_code = code(secret, T + timedelta(seconds=30))
    assert totp.matching_step(secret, next_code, at=T, last_step=step) == step + 1


def test_code_with_leading_zero_is_accepted() -> None:
    for _ in range(500):
        secret = totp.new_secret()
        if code(secret, T).startswith("0"):
            break
    else:  # pragma: no cover - p(no leading zero in 500 tries) = 0.9**500
        pytest.fail("no code with a leading zero found")

    assert totp.matching_step(secret, code(secret, T), at=T, last_step=None) == totp.time_step(T)


@pytest.mark.parametrize("value", ["", "12345", "1234567", "abcdef", " 12345", "١٢٣٤٥٦"])
def test_malformed_code_is_rejected(value: str) -> None:
    assert totp.matching_step(totp.new_secret(), value, at=T, last_step=None) is None


def test_wrong_code_is_rejected() -> None:
    secret = totp.new_secret()
    right = code(secret, T)
    wrong = f"{(int(right) + 1) % 1_000_000:06d}"

    assert totp.matching_step(secret, wrong, at=T, last_step=None) is None


# ---------- Secret box (AES-256-GCM) ----------


def test_secret_box_round_trip() -> None:
    secret = totp.new_secret()

    assert (
        secret_box.decrypt_secret(KEY, USER, secret_box.encrypt_secret(KEY, USER, secret)) == secret
    )


def test_nonce_differs_per_encryption() -> None:
    secret = totp.new_secret()
    first = secret_box.encrypt_secret(KEY, USER, secret)
    second = secret_box.encrypt_secret(KEY, USER, secret)

    assert first != second
    assert first[0] == second[0] == 1
    assert first[1:13] != second[1:13]


def test_tampered_blob_fails() -> None:
    blob = bytearray(secret_box.encrypt_secret(KEY, USER, totp.new_secret()))
    blob[-1] ^= 1

    with pytest.raises(SecretBoxError):
        secret_box.decrypt_secret(KEY, USER, bytes(blob))


def test_other_user_id_fails() -> None:
    blob = secret_box.encrypt_secret(KEY, USER, totp.new_secret())

    with pytest.raises(SecretBoxError):
        secret_box.decrypt_secret(KEY, uuid.uuid4(), blob)


def test_other_key_fails() -> None:
    blob = secret_box.encrypt_secret(KEY, USER, totp.new_secret())

    with pytest.raises(SecretBoxError):
        secret_box.decrypt_secret(OTHER_KEY, USER, blob)


@pytest.mark.parametrize("blob", [b"", b"\x01", b"\x02" + b"\0" * 40])
def test_malformed_blob_fails(blob: bytes) -> None:
    with pytest.raises(SecretBoxError):
        secret_box.decrypt_secret(KEY, USER, blob)


def test_blob_does_not_contain_the_secret() -> None:
    secret = totp.new_secret()
    blob = secret_box.encrypt_secret(KEY, USER, secret)

    assert secret.encode() not in blob
    assert base64.b32decode(secret) not in blob


def test_decryption_error_does_not_carry_the_key_or_blob() -> None:
    blob = secret_box.encrypt_secret(KEY, USER, totp.new_secret())

    with pytest.raises(SecretBoxError) as raised:
        secret_box.decrypt_secret(OTHER_KEY, USER, blob)

    assert str(raised.value) == "MFA secret cannot be decrypted"


# ---------- Recovery codes ----------


def test_recovery_codes_format_and_uniqueness() -> None:
    codes = recovery_codes.generate()

    assert len(codes) == recovery_codes.COUNT == 10
    assert all(re.fullmatch("[a-z2-7]{5}-[a-z2-7]{5}", c) for c in codes)
    assert len(set(codes)) == 10


def test_recovery_code_hash_is_argon2id_and_verifies() -> None:
    first, other = recovery_codes.generate()[:2]
    code_hash = recovery_codes.hash_code(first)

    assert code_hash.startswith("$argon2id$")
    assert first not in code_hash
    assert recovery_codes.verify_code(code_hash, first)
    assert not recovery_codes.verify_code(code_hash, other)


def test_recovery_code_against_an_invalid_hash_is_false() -> None:
    assert not recovery_codes.verify_code("not-a-hash", recovery_codes.generate()[0])
