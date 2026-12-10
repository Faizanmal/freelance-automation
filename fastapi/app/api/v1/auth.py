from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
import pyotp
from app.api.dependencies import get_current_user, security
from app.core.logging.logger import get_logger
from app.core.security.blocklist import blocklist
from app.core.security.totp import decrypt_totp_secret, encrypt_totp_secret
from app.core.security.github_auth import GitHubAuthService
from app.core.security.google_auth import GoogleAuthService
from app.core.security.jwt import (
    create_access_token,
    create_email_verification_token,
    create_password_reset_token,
    create_refresh_token,
    decode_access_token,
    decode_email_verification_token,
    decode_password_reset_token,
    decode_refresh_token,
)
from app.core.security.rate_limit import auth_rate_limiter, client_ip
from app.schemas.token import RefreshTokenRequest, Token
from app.schemas.user import (
    ForgotPasswordRequest,
    GitHubAuthRequest,
    GitHubAuthUrlResponse,
    GoogleAuthRequest,
    GoogleAuthUrlResponse,
    RegisterResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    Setup2FAResponse,
    UserCreate,
    UserRead,
    Verify2FARequest,
    VerifyEmailRequest,
)
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
    OAuth2PasswordRequestForm,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.services.audit import record_audit
from backend.application.services.email_service import EmailService
from backend.application.services.user_service import AccountLinkError, UserService
from backend.infrastructure.repositories.user_repository import SQLAlchemyUserRepository
from config.settings import get_settings
from database.core.session import get_db
from database.models.preference import UserPreferences
from database.models.user import User
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Request,
    Response,
    status,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

_GENERIC_RESEND_DETAIL = (
    "If that email is registered and unverified, we have sent a new verification link."
)
_GENERIC_REGISTER_DETAIL = (
    "If this email can be registered, check your inbox for next steps."
)
REFRESH_COOKIE = "sd_refresh"
optional_security = HTTPBearer(auto_error=False)


@router.get("/config")
async def get_auth_config() -> dict[str, bool]:
    """Public, non-sensitive auth options used to render signup availability."""
    return {"signup_enabled": get_settings().public_signup_enabled}


def _issue_token_pair(user_id: str, token_version: int = 0) -> Token:
    settings = get_settings()
    access_minutes = getattr(settings, "access_token_expire_minutes", 60 * 24)
    refresh_minutes = getattr(settings, "refresh_token_expire_minutes", 60 * 24 * 14)
    access_delta = timedelta(minutes=access_minutes)
    refresh_delta = timedelta(minutes=refresh_minutes)
    now = datetime.now(UTC)
    return Token(
        access_token=create_access_token(
            str(user_id), expires_delta=access_delta, token_version=token_version
        ),
        expires_at=now + access_delta,
        refresh_token=create_refresh_token(
            str(user_id), expires_delta=refresh_delta, token_version=token_version
        ),
        refresh_expires_at=now + refresh_delta,
    )


def _attach_refresh_cookie(response: Response, refresh_token: str | None) -> None:
    if not refresh_token:
        return
    settings = get_settings()
    refresh_minutes = getattr(settings, "refresh_token_expire_minutes", 60 * 24 * 14)
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=refresh_token,
        httponly=True,
        secure=bool(getattr(settings, "is_production", False)),
        samesite="none" if getattr(settings, "is_production", False) else "lax",
        max_age=refresh_minutes * 60,
        path="/",
    )


def _queue_registration_emails(
    email: str, full_name: str | None, verification_token: str
) -> None:
    """Best-effort outbound mail; never raised to the request path."""
    try:
        EmailService.send_verification_email(email, verification_token)
    except Exception:
        logger.exception("Verification email raised for %s", email)
    try:
        EmailService.send_welcome_email(email, full_name)
    except Exception:
        logger.exception("Welcome email raised for %s", email)


@router.post("/login", response_model=Token)
async def login(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    totp_code: str | None = Form(None),
) -> Token:
    await auth_rate_limiter.check(
        f"login:{client_ip(request)}", limit=20, window_seconds=60
    )
    repository = SQLAlchemyUserRepository(session)
    service = UserService(repository)
    user = await service.authenticate(form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials"
        )

    if user.is_totp_enabled:
        if not totp_code:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="TOTP_REQUIRED"
            )

        totp = pyotp.TOTP(decrypt_totp_secret(user.totp_secret))
        if not totp.verify(totp_code, valid_window=1):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid TOTP code"
            )

    tokens = _issue_token_pair(str(user.id), getattr(user, "auth_token_version", 0))
    _attach_refresh_cookie(response, tokens.refresh_token)
    await record_audit(
        session,
        action="auth.login",
        user_id=str(user.id),
        actor_ip=client_ip(request),
    )
    await session.commit()
    return tokens


@router.post(
    "/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED
)
async def register(
    request: Request,
    user_create: UserCreate,
    session: Annotated[AsyncSession, Depends(get_db)],
    background_tasks: BackgroundTasks,
) -> RegisterResponse:
    settings = get_settings()
    if not settings.public_signup_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="New account registration is currently closed.",
        )
    await auth_rate_limiter.check(
        f"register:{client_ip(request)}", limit=10, window_seconds=3600
    )
    repository = SQLAlchemyUserRepository(session)
    existing = await repository.get_by_email(user_create.email)
    if existing:
        # Anti-enumeration: identical outer response; optionally nudge unverified users.
        smtp_configured = bool(
            getattr(settings, "email_smtp_host", None)
            or getattr(settings, "resend_api_key", None)
        )
        if smtp_configured and not existing.is_verified:
            token = create_email_verification_token(existing.email)
            background_tasks.add_task(
                _queue_registration_emails,
                existing.email,
                existing.full_name,
                token,
            )
        await record_audit(
            session,
            action="auth.register_existing",
            user_id=str(existing.id),
            actor_ip=client_ip(request),
        )
        await session.commit()
        return RegisterResponse(
            detail=_GENERIC_REGISTER_DETAIL,
            created=False,
            verification_email_sent=bool(smtp_configured and not existing.is_verified),
        )

    service = UserService(repository)
    try:
        user = await service.create_user(
            email=user_create.email,
            password=user_create.password,
            full_name=user_create.full_name,
        )
        prefs = UserPreferences(
            user_id=user.id,
            keywords=["python", "fastapi", "react", "typescript"],
            exclude_keywords=[],
            sources=[],
            notification_channels=["email"],
            match_threshold=0.35,
            digest_mode=False,
            alert_email=user.email,
        )
        session.add(prefs)
        await session.commit()
        await session.refresh(user)
    except IntegrityError:
        await session.rollback()
        # Race: another request created the same email — still no enumeration.
        return RegisterResponse(detail=_GENERIC_REGISTER_DETAIL, created=False)

    verification_token = create_email_verification_token(user.email)
    smtp_configured = bool(
        getattr(settings, "email_smtp_host", None)
        or getattr(settings, "resend_api_key", None)
    )
    if smtp_configured:
        background_tasks.add_task(
            _queue_registration_emails,
            user.email,
            user.full_name,
            verification_token,
        )
        verify_sent = True
    else:
        verify_sent = False
        logger.warning(
            "SMTP not configured; verification email not queued for %s", user.email
        )

    auto_verified = False
    verify_url: str | None = None
    if not verify_sent and settings.allow_dev_auth_helpers:
        user.is_verified = True
        session.add(user)
        await session.commit()
        await session.refresh(user)
        auto_verified = True
        logger.info("Auto-verified %s (DEBUG, SMTP not configured)", user.email)
        verify_url = (
            f"{settings.public_app_url.rstrip('/')}/auth/verify?token={verification_token}"
        )

    if auto_verified:
        detail = (
            "Account created and auto-verified for local development "
            "(SMTP not configured)."
        )
    elif verify_sent:
        detail = "Account created. Check your inbox to verify email before hunting."
    else:
        detail = (
            "Account created. Email delivery is not configured on this server — "
            "use Resend verification after SMTP is set up, or contact support."
        )

    read = UserRead.model_validate(user).model_copy(
        update={
            "verification_email_sent": verify_sent,
            "auto_verified": auto_verified,
            "verify_url": verify_url if settings.allow_dev_auth_helpers else None,
            "detail": detail,
            "created": True,
        }
    )
    await record_audit(
        session,
        action="auth.register",
        user_id=str(user.id),
        actor_ip=client_ip(request),
    )
    await session.commit()
    return RegisterResponse(
        detail=detail,
        created=True,
        verification_email_sent=verify_sent,
        auto_verified=auto_verified,
        verify_url=verify_url if settings.allow_dev_auth_helpers else None,
        user=read,
    )


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    request: Request,
    payload: ForgotPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    await auth_rate_limiter.check(
        f"forgot:{client_ip(request)}", limit=5, window_seconds=3600
    )
    repository = SQLAlchemyUserRepository(session)
    user = await repository.get_by_email(payload.email)

    if user and user.is_active:
        token = create_password_reset_token(user.email)
        sent = EmailService.send_password_reset_email(user.email, token)
        if not sent:
            logger.warning("Password reset email not delivered for %s", user.email)

    # Always the same shape — do not reveal whether the account exists.
    return {
        "detail": "If that email is registered, we have sent a reset link.",
    }


@router.post("/reset-password", status_code=status.HTTP_200_OK)
async def reset_password(
    request: Request,
    payload: ResetPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    await auth_rate_limiter.check(
        f"reset:{client_ip(request)}", limit=5, window_seconds=3600
    )

    try:
        email = decode_password_reset_token(payload.token)
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    repository = SQLAlchemyUserRepository(session)
    service = UserService(repository)
    success = await service.update_password(email, payload.new_password)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Could not reset password"
        )

    EmailService.send_account_alert(
        email,
        "Your Signal Desk password was changed",
        f"Your password was just reset. If you did not do this, reset it again and contact {get_settings().support_email}.",
    )
    return {"detail": "Password has been successfully reset."}


@router.post("/verify-email", status_code=status.HTTP_200_OK)
async def verify_email(
    request: Request,
    payload: VerifyEmailRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    await auth_rate_limiter.check(
        f"verify:{client_ip(request)}", limit=10, window_seconds=3600
    )

    try:
        email = decode_email_verification_token(payload.token)
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    repository = SQLAlchemyUserRepository(session)
    service = UserService(repository)
    success = await service.verify_email(email)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Could not verify email"
        )

    return {"detail": "Email has been successfully verified."}


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
async def resend_verification(
    request: Request,
    payload: ResendVerificationRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    background_tasks: BackgroundTasks,
) -> dict[str, object]:
    # 3 per 15 minutes per IP and per email; same generic body either way.
    _resend_detail = "Please wait a few minutes before requesting another email"
    email_key = payload.email.strip().lower()
    await auth_rate_limiter.check(
        f"resend:ip:{client_ip(request)}",
        limit=3,
        window_seconds=900,
        detail=_resend_detail,
    )
    await auth_rate_limiter.check(
        f"resend:email:{email_key}",
        limit=3,
        window_seconds=900,
        detail=_resend_detail,
    )
    repository = SQLAlchemyUserRepository(session)
    user = await repository.get_by_email(payload.email)
    settings = get_settings()

    # Always the same public shape unless DEBUG helpers are explicitly enabled
    # or the caller is authenticated as that exact user.
    response: dict[str, object] = {"detail": _GENERIC_RESEND_DETAIL}

    is_self_authed = False
    try:
        headers = getattr(request, "headers", None)
        auth_header = headers.get("authorization") if hasattr(headers, "get") else None
        if isinstance(auth_header, str) and auth_header.lower().startswith("bearer "):
            jwt_payload = decode_access_token(auth_header.split(" ", 1)[1].strip())
            if user and str(jwt_payload.get("sub") or "") == str(getattr(user, "id", "")):
                is_self_authed = True
    except Exception:
        is_self_authed = False

    if user and user.is_active and user.is_verified and is_self_authed:
        return {
            "detail": "Your email is already verified.",
            "email_delivered": False,
            "auto_verified": True,
        }

    if user and user.is_active and not user.is_verified:
        token = create_email_verification_token(user.email)
        if getattr(settings, "email_smtp_host", None) or getattr(settings, "resend_api_key", None):
            if is_self_authed:
                delivered = await asyncio.to_thread(
                    EmailService.send_verification_email, user.email, token
                )
                if delivered:
                    response = {
                        "detail": f"Verification link sent to {user.email}. Check your inbox and spam folder.",
                        "email_delivered": True,
                    }
                else:
                    response = {
                        "detail": (
                            "Outbound email delivery failed (Resend/SMTP rejected or unreachable). "
                            "Tip: Sign in with Google or GitHub using this email to verify your account immediately."
                        ),
                        "email_delivered": False,
                    }
            else:
                background_tasks.add_task(
                    EmailService.send_verification_email, user.email, token
                )
        elif settings.allow_dev_auth_helpers:
            user.is_verified = True
            session.add(user)
            await session.commit()
            response = {
                "detail": "SMTP unavailable — account auto-verified for local development.",
                "email_delivered": False,
                "auto_verified": True,
                "verify_url": (
                    f"{settings.public_app_url.rstrip('/')}/auth/verify?token={token}"
                ),
            }
        else:
            logger.warning(
                "Resend verification skipped for %s — SMTP not configured", user.email
            )
            if is_self_authed:
                response = {
                    "detail": (
                        "Outbound email (Resend / SMTP) is not configured on this server. "
                        "Sign in with Google or GitHub using this email to verify your account immediately."
                    ),
                    "email_delivered": False,
                }

    return response


@router.post("/dev-verify")
async def dev_verify_current_user(
    session: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, object]:
    """Mark the signed-in user verified (DEBUG + non-production only)."""
    settings = get_settings()
    if not settings.allow_dev_auth_helpers:
        raise HTTPException(status_code=404, detail="Not found")
    if current_user.is_verified:
        return {"detail": "Already verified.", "is_verified": True}
    current_user.is_verified = True
    session.add(current_user)
    await session.commit()
    return {
        "detail": "Email marked verified for local development.",
        "is_verified": True,
    }


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(optional_security)
    ],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    origin = request.headers.get("origin")
    if isinstance(origin, str) and origin and origin not in get_settings().cors_origin_list:
        raise HTTPException(status_code=403, detail="Origin is not allowed")
    user_id: str | None = None
    if credentials:
        token = credentials.credentials
        try:
            payload = decode_access_token(token)
            user_id = payload.get("sub")
            jti = payload.get("jti")
            exp = payload.get("exp")
            if jti and exp:
                exp_time = datetime.fromtimestamp(exp, UTC)
                await blocklist.block_token(jti, exp_time)
        except jwt.InvalidTokenError:
            pass

    refresh = request.cookies.get(REFRESH_COOKIE)
    if refresh:
        try:
            r_payload = decode_refresh_token(refresh)
            rjti = r_payload.get("jti")
            rexp = r_payload.get("exp")
            if rjti and rexp:
                await blocklist.block_token(
                    rjti, datetime.fromtimestamp(rexp, UTC)
                )
        except jwt.InvalidTokenError:
            pass
    response.delete_cookie(REFRESH_COOKIE, path="/")
    await record_audit(
        session,
        action="auth.logout",
        user_id=user_id,
        actor_ip=client_ip(request),
    )
    await session.commit()


@router.post("/refresh", response_model=Token)
async def refresh_session(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
    payload: RefreshTokenRequest | None = None,
) -> Token:
    """Rotate access + refresh tokens (cookie or body)."""
    origin = request.headers.get("origin")
    if isinstance(origin, str) and origin and origin not in get_settings().cors_origin_list:
        raise HTTPException(status_code=403, detail="Origin is not allowed")
    await auth_rate_limiter.check(
        f"refresh:{client_ip(request)}", limit=60, window_seconds=60
    )
    raw = (payload.refresh_token if payload else None) or request.cookies.get(
        REFRESH_COOKIE
    )
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing refresh token"
        )
    try:
        decoded = decode_refresh_token(raw)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        ) from exc

    jti = decoded.get("jti")
    if jti and await blocklist.is_blocked(jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token revoked"
        )

    user_id = decoded["sub"]
    repository = SQLAlchemyUserRepository(session)
    user = await repository.get_by_id(user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    if int(decoded.get("ver", 0)) != int(getattr(user, "auth_token_version", 0) or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
        )

    # Rotate: block previous refresh jti
    exp = decoded.get("exp")
    if jti and exp:
        await blocklist.block_token(jti, datetime.fromtimestamp(exp, UTC))

    tokens = _issue_token_pair(str(user.id), getattr(user, "auth_token_version", 0))
    _attach_refresh_cookie(response, tokens.refresh_token)
    await record_audit(
        session,
        action="auth.refresh",
        user_id=str(user.id),
        actor_ip=client_ip(request),
    )
    await session.commit()
    return tokens


@router.post(
    "/2fa/setup", response_model=Setup2FAResponse, status_code=status.HTTP_200_OK
)
async def setup_2fa(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Setup2FAResponse:
    if user.is_totp_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="2FA is already enabled"
        )

    secret = pyotp.random_base32()
    try:
        encrypted_secret = encrypt_totp_secret(secret)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Authenticator encryption is not configured",
        ) from exc
    user.totp_secret = encrypted_secret
    await session.commit()

    totp = pyotp.TOTP(secret)
    provisioning_uri = totp.provisioning_uri(
        name=user.email, issuer_name="Freelance Intelligence"
    )

    return Setup2FAResponse(secret=secret, provisioning_uri=provisioning_uri)


@router.post("/2fa/enable", status_code=status.HTTP_200_OK)
async def enable_2fa(
    payload: Verify2FARequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    if user.is_totp_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="2FA is already enabled"
        )
    if not user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="2FA setup not initiated"
        )

    totp = pyotp.TOTP(decrypt_totp_secret(user.totp_secret))
    if not totp.verify(payload.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid TOTP code"
        )

    user.is_totp_enabled = True
    user.auth_token_version = int(getattr(user, "auth_token_version", 0) or 0) + 1
    await session.commit()

    EmailService.send_account_alert(
        user.email,
        "Two-factor authentication was enabled",
        "TOTP was just turned on for your Signal Desk account. If this was not you, reset your password.",
    )
    return {
        "detail": "2FA successfully enabled. Sign in again to refresh your session."
    }


@router.post("/2fa/disable", status_code=status.HTTP_200_OK)
async def disable_2fa(
    payload: Verify2FARequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    if not user.is_totp_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="2FA is not enabled"
        )

    totp = pyotp.TOTP(decrypt_totp_secret(user.totp_secret))
    if not totp.verify(payload.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid TOTP code"
        )

    user.is_totp_enabled = False
    user.totp_secret = None
    user.auth_token_version = int(getattr(user, "auth_token_version", 0) or 0) + 1
    await session.commit()

    EmailService.send_account_alert(
        user.email,
        "Two-factor authentication was disabled",
        "TOTP was just turned off for your Signal Desk account. If this was not you, reset your password.",
    )
    return {
        "detail": "2FA successfully disabled. Sign in again to refresh your session."
    }


@router.get("/google/url", response_model=GoogleAuthUrlResponse)
async def get_google_auth_url(
    redirect_uri: str | None = None,
) -> GoogleAuthUrlResponse:
    url, state = GoogleAuthService.get_authorization_url(redirect_uri=redirect_uri)
    return GoogleAuthUrlResponse(url=url, state=state)


@router.post("/google", response_model=Token)
async def google_auth(
    request: Request,
    response: Response,
    payload: GoogleAuthRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Token:
    await auth_rate_limiter.check(
        f"google:{client_ip(request)}", limit=20, window_seconds=60
    )

    if payload.id_token:
        google_info = await GoogleAuthService.verify_id_token(payload.id_token)
    elif payload.code:
        google_info = await GoogleAuthService.exchange_code_for_user(
            code=payload.code,
            state=payload.state,
            redirect_uri=payload.redirect_uri,
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either code or id_token must be provided.",
        )

    repository = SQLAlchemyUserRepository(session)
    service = UserService(repository)

    try:
        user, is_new = await service.authenticate_or_create_google_user(
            google_id=google_info["sub"],
            email=google_info["email"],
            full_name=google_info.get("name"),
            allow_create=get_settings().public_signup_enabled,
        )
    except AccountLinkError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=exc.message
        ) from exc

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled"
        )

    if is_new:
        prefs = UserPreferences(
            user_id=user.id,
            keywords=["python", "fastapi", "react", "typescript"],
            exclude_keywords=[],
            sources=[],
            notification_channels=["email"],
            match_threshold=0.35,
            digest_mode=False,
            alert_email=user.email,
        )
        session.add(prefs)
        await session.commit()
        await session.refresh(user)

    if user.is_totp_enabled:
        if not payload.totp_code:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="TOTP_REQUIRED"
            )
        totp = pyotp.TOTP(decrypt_totp_secret(user.totp_secret))
        if not totp.verify(payload.totp_code, valid_window=1):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid TOTP code"
            )

    tokens = _issue_token_pair(str(user.id), getattr(user, "auth_token_version", 0))
    _attach_refresh_cookie(response, tokens.refresh_token)
    await record_audit(
        session,
        action="auth.google",
        user_id=str(user.id),
        actor_ip=client_ip(request),
        meta={"is_new": is_new},
    )
    await session.commit()
    return tokens


@router.get("/github/url", response_model=GitHubAuthUrlResponse)
async def get_github_auth_url(
    redirect_uri: str | None = None,
) -> GitHubAuthUrlResponse:
    url, state = GitHubAuthService.get_authorization_url(redirect_uri=redirect_uri)
    return GitHubAuthUrlResponse(url=url, state=state)


@router.post("/github", response_model=Token)
async def github_auth(
    request: Request,
    response: Response,
    payload: GitHubAuthRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Token:
    await auth_rate_limiter.check(
        f"github:{client_ip(request)}", limit=20, window_seconds=60
    )

    github_info = await GitHubAuthService.exchange_code_for_user(
        code=payload.code,
        state=payload.state,
        redirect_uri=payload.redirect_uri,
    )

    repository = SQLAlchemyUserRepository(session)
    service = UserService(repository)

    try:
        user, is_new = await service.authenticate_or_create_github_user(
            github_id=github_info["sub"],
            email=github_info["email"],
            full_name=github_info.get("name"),
            allow_create=get_settings().public_signup_enabled,
        )
    except AccountLinkError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=exc.message
        ) from exc

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled"
        )

    if is_new:
        prefs = UserPreferences(
            user_id=user.id,
            keywords=["python", "fastapi", "react", "typescript"],
            exclude_keywords=[],
            sources=[],
            notification_channels=["email"],
            match_threshold=0.35,
            digest_mode=False,
            alert_email=user.email,
        )
        session.add(prefs)
        await session.commit()
        await session.refresh(user)

    if user.is_totp_enabled:
        if not payload.totp_code:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="TOTP_REQUIRED"
            )
        totp = pyotp.TOTP(decrypt_totp_secret(user.totp_secret))
        if not totp.verify(payload.totp_code, valid_window=1):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid TOTP code"
            )

    tokens = _issue_token_pair(str(user.id), getattr(user, "auth_token_version", 0))
    _attach_refresh_cookie(response, tokens.refresh_token)
    await record_audit(
        session,
        action="auth.github",
        user_id=str(user.id),
        actor_ip=client_ip(request),
        meta={"is_new": is_new},
    )
    await session.commit()
    return tokens
