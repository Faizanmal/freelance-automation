from __future__ import annotations

from typing import Annotated

import jwt
from app.core.security.blocklist import blocklist
from app.core.security.jwt import decode_access_token
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.repositories.user_repository import SQLAlchemyUserRepository
from database.core.session import get_db
from database.models.user import User
from fastapi import Depends, HTTPException, Security, status

security = HTTPBearer()


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Security(security)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    token = credentials.credentials
    try:
        payload = decode_access_token(token)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
        ) from exc

    jti = payload.get("jti")
    if jti and await blocklist.is_blocked(jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has been revoked"
        )
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
        )

    repository = SQLAlchemyUserRepository(session)
    user = await repository.get_by_id(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    if int(payload.get("ver", 0)) != int(getattr(user, "auth_token_version", 0) or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication session has been revoked",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Inactive user"
        )
    return user


async def get_current_active_superuser(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The user doesn't have enough privileges",
        )
    return current_user


def require_roles(*roles: str):
    """Server-side role gate (account_role). Superusers always pass."""

    async def _checker(
        current_user: Annotated[User, Depends(get_current_user)],
    ) -> User:
        if current_user.is_superuser:
            return current_user
        role = (getattr(current_user, "account_role", None) or "freelancer").lower()
        allowed = {r.lower() for r in roles}
        if role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient role for this action",
            )
        return current_user

    return _checker


async def rate_limit_api(user: Annotated[User, Depends(get_current_user)]) -> User:
    from app.core.security.rate_limit import api_rate_limiter

    from backend.application.services.billing import is_pro

    limit = 600 if is_pro(user) else 100
    await api_rate_limiter.check(f"api:{user.id}", limit=limit, window_seconds=3600)
    return user
