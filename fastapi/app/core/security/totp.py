from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from config.settings import get_settings

_PREFIX = "fernet:v1:"


def _fernet() -> Fernet:
    key = get_settings().totp_encryption_key
    if not key:
        raise RuntimeError(
            "TOTP_ENCRYPTION_KEY is required to protect authenticator secrets"
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("TOTP_ENCRYPTION_KEY must be a valid Fernet key") from exc


def encrypt_totp_secret(secret: str) -> str:
    token = _fernet().encrypt(secret.encode("utf-8")).decode("ascii")
    return f"{_PREFIX}{token}"


def decrypt_totp_secret(value: str) -> str:
    if not value.startswith(_PREFIX):
        # Legacy values are encrypted during API startup before requests are served.
        return value
    try:
        return (
            _fernet()
            .decrypt(value[len(_PREFIX) :].encode("ascii"))
            .decode("utf-8")
        )
    except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("Stored authenticator secret cannot be decrypted") from exc


def is_encrypted_totp_secret(value: str) -> bool:
    return value.startswith(_PREFIX)
