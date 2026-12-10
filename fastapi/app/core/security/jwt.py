from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt

from config.settings import get_settings

settings = get_settings()


def create_access_token(
    subject: str,
    expires_delta: timedelta | None = None,
    *,
    token_version: int = 0,
) -> str:
    expires = datetime.now(UTC) + (
        expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    )
    payload = {
        "sub": str(subject),
        "exp": expires,
        "iat": datetime.now(UTC),
        "jti": str(uuid.uuid4()),
        "typ": "access",
        "ver": token_version,
    }
    token = jwt.encode(
        payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )
    return token


def create_refresh_token(
    subject: str,
    expires_delta: timedelta | None = None,
    *,
    token_version: int = 0,
) -> str:
    """Longer-lived refresh token; rotate on each /auth/refresh."""
    minutes = getattr(settings, "refresh_token_expire_minutes", 60 * 24 * 14)
    expires = datetime.now(UTC) + (expires_delta or timedelta(minutes=minutes))
    payload = {
        "sub": str(subject),
        "exp": expires,
        "iat": datetime.now(UTC),
        "jti": str(uuid.uuid4()),
        "typ": "refresh",
        "ver": token_version,
    }
    return jwt.encode(
        payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )


def decode_access_token(token: str) -> dict[str, str]:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
        subject = payload.get("sub")
        if subject is None:
            raise jwt.InvalidTokenError("Missing subject")
        # Reject refresh tokens presented as access credentials.
        if payload.get("typ") == "refresh":
            raise jwt.InvalidTokenError("Refresh token cannot be used as access token")
        return payload
    except jwt.InvalidTokenError as exc:
        raise jwt.InvalidTokenError("Could not validate credentials") from exc


def decode_refresh_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
        if payload.get("typ") != "refresh":
            raise jwt.InvalidTokenError("Invalid token type")
        if not payload.get("sub") or not payload.get("jti"):
            raise jwt.InvalidTokenError("Missing subject or jti")
        return payload
    except jwt.InvalidTokenError as exc:
        raise jwt.InvalidTokenError("Invalid or expired refresh token") from exc


def create_password_reset_token(email: str) -> str:
    expires = datetime.now(UTC) + timedelta(minutes=15)
    payload = {
        "sub": email,
        "exp": expires,
        "iat": datetime.now(UTC),
        "scope": "password_reset",
    }
    return jwt.encode(
        payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )


def decode_password_reset_token(token: str) -> str:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
        if payload.get("scope") != "password_reset":
            raise jwt.InvalidTokenError("Invalid token scope")
        email = payload.get("sub")
        if not email:
            raise jwt.InvalidTokenError("Missing subject")
        return email
    except jwt.InvalidTokenError as exc:
        raise jwt.InvalidTokenError("Invalid or expired password reset token") from exc


def create_email_verification_token(email: str) -> str:
    expires = datetime.now(UTC) + timedelta(hours=24)
    payload = {
        "sub": email,
        "exp": expires,
        "iat": datetime.now(UTC),
        "scope": "email_verification",
    }
    return jwt.encode(
        payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )


def decode_email_verification_token(token: str) -> str:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
        if payload.get("scope") != "email_verification":
            raise jwt.InvalidTokenError("Invalid token scope")
        email = payload.get("sub")
        if not email:
            raise jwt.InvalidTokenError("Missing subject")
        return email
    except jwt.InvalidTokenError as exc:
        raise jwt.InvalidTokenError(
            "Invalid or expired email verification token"
        ) from exc


def create_email_unsubscribe_token(user_id: str) -> str:
    """Create a scoped link token for confirming email opt-out without login."""
    expires = datetime.now(UTC) + timedelta(days=30)
    payload = {
        "sub": str(user_id),
        "exp": expires,
        "iat": datetime.now(UTC),
        "scope": "email_unsubscribe",
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_email_unsubscribe_token(token: str) -> str:
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
        if payload.get("scope") != "email_unsubscribe":
            raise jwt.InvalidTokenError("Invalid token scope")
        user_id = payload.get("sub")
        if not user_id:
            raise jwt.InvalidTokenError("Missing subject")
        return str(user_id)
    except jwt.InvalidTokenError as exc:
        raise jwt.InvalidTokenError(
            "Invalid or expired email unsubscribe token"
        ) from exc
