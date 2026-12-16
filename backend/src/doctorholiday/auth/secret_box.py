"""Encryption of the TOTP secret at rest (#21, BR-06): AES-256-GCM from `cryptography`.

Stored format (`credentials.mfa_secret_enc`): version byte 0x01, a random 96-bit nonce per
encryption, then ciphertext and the 128-bit tag. The user ID is the associated data, so a
ciphertext copied into another user's row does not decrypt. The key is `MFA_ENCRYPTION_KEY`
(32 random bytes, base64url, validated at startup by config.py); the version byte leaves room for
a key rotation later.
"""

import base64
import binascii
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

_VERSION = b"\x01"
_NONCE_BYTES = 12


class SecretBoxError(Exception):
    """The stored secret cannot be decrypted. Carries no key, ciphertext or plaintext."""

    def __init__(self) -> None:
        super().__init__("MFA secret cannot be decrypted")


def _cipher(key: SecretStr) -> AESGCM:
    return AESGCM(base64.urlsafe_b64decode(key.get_secret_value()))


def encrypt_secret(key: SecretStr, user_id: uuid.UUID, secret: str) -> bytes:
    nonce = os.urandom(_NONCE_BYTES)
    return _VERSION + nonce + _cipher(key).encrypt(nonce, secret.encode("ascii"), user_id.bytes)


def decrypt_secret(key: SecretStr, user_id: uuid.UUID, blob: bytes) -> str:
    if len(blob) <= 1 + _NONCE_BYTES or blob[:1] != _VERSION:
        raise SecretBoxError
    nonce, ciphertext = blob[1 : 1 + _NONCE_BYTES], blob[1 + _NONCE_BYTES :]
    try:
        return _cipher(key).decrypt(nonce, ciphertext, user_id.bytes).decode("ascii")
    except (InvalidTag, ValueError, binascii.Error):
        raise SecretBoxError from None
