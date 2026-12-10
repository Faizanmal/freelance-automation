from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.core.base import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    email: Mapped[str] = mapped_column(
        String(256), unique=True, nullable=False, index=True
    )
    full_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    timezone: Mapped[str | None] = mapped_column(
        String(64), nullable=True, default="UTC"
    )
    locale: Mapped[str | None] = mapped_column(String(16), nullable=True, default="en")
    hashed_password: Mapped[str] = mapped_column(String(256), nullable=False)
    google_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    github_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_superuser: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    auth_token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Product role: freelancer (default desk user), client (future hiring), staff (ops).
    # is_superuser remains the admin elevation gate; staff is not automatically superuser.
    account_role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="freelancer", server_default="freelancer"
    )
    # Public talent discovery is opt-in later; default private.
    profile_visibility: Mapped[str] = mapped_column(
        String(32), nullable=False, default="private", server_default="private"
    )
    totp_secret: Mapped[str | None] = mapped_column(String(256), nullable=True)
    is_totp_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    plan: Mapped[str] = mapped_column(String(32), nullable=False, default="free")
    subscription_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="inactive"
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )

    preferences = relationship(
        "UserPreferences",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    lead_actions = relationship(
        "UserLeadAction",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
