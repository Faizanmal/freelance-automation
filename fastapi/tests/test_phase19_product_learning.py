"""Privacy and event-contract checks for Phase 19 analytics."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.ops import _product_event_cell
from app.api.v1.telemetry import (
    ClientErrorIn,
    ProductEventBatch,
    ProductEventIn,
    record_product_events,
)
from app.product_events import PRODUCT_EVENT_NAMES
from config.settings import Settings
from database.core.base import Base
from database.models.audit import UserConsent
from database.models.product_event import ProductEvent
from database.models.user import User
from workers.jobs.tasks import _purge_expired_product_events


def test_event_dictionary_is_bounded_and_covers_reported_outcomes():
    assert "external_apply_clicked" in PRODUCT_EVENT_NAMES
    assert "application_confirmed" in PRODUCT_EVENT_NAMES
    assert "cash_received_self_reported" in PRODUCT_EVENT_NAMES
    assert "native_project_response_recorded" in PRODUCT_EVENT_NAMES
    assert "native_dispute_filed" in PRODUCT_EVENT_NAMES


def test_event_payload_rejects_free_form_or_private_fields():
    with pytest.raises(ValidationError):
        ProductEventIn(
            event_key=uuid4(), event_name="hunt_completed",
            occurred_at=datetime.now(timezone.utc), prompt="private prompt text",
        )
    with pytest.raises(ValidationError):
        ProductEventIn(
            event_key=uuid4(), event_name="arbitrary_event",
            occurred_at=datetime.now(timezone.utc),
        )


def test_events_are_deduplicated_by_client_generated_key_contract():
    event_id = uuid4()
    batch = ProductEventBatch(events=[
        {"event_key": str(event_id), "event_name": "lead_saved", "occurred_at": datetime.now(timezone.utc)}
    ])
    assert batch.events[0].event_key == event_id


@pytest.mark.asyncio
async def test_product_events_apply_retention_consent_and_retry_rules(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    settings = SimpleNamespace(
        is_production=True, environment="production", product_event_retention_days=0
    )
    monkeypatch.setattr("app.api.v1.telemetry.get_settings", lambda: settings)
    monkeypatch.setattr("config.settings.get_settings", lambda: settings)
    monkeypatch.setattr("database.core.session.get_session", sessions)
    monkeypatch.setattr("app.api.v1.telemetry.auth_rate_limiter.check", AsyncMock())
    monkeypatch.setattr("app.api.v1.telemetry.client_ip", lambda _request: "127.0.0.1")

    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda connection: Base.metadata.create_all(
                    connection, tables=[User.__table__, UserConsent.__table__, ProductEvent.__table__]
                )
            )
        async with sessions() as session:
            user = User(email="activity@example.test", hashed_password="unused")
            session.add(user)
            await session.flush()
            consent = UserConsent(user_id=user.id, purpose="analytics", granted=True)
            session.add(consent)
            await session.commit()

            event = ProductEventIn(
                event_key=uuid4(), event_name="lead_saved", occurred_at=datetime.now(timezone.utc)
            )
            second_event = event.model_copy(update={"event_key": uuid4()})
            batch = ProductEventBatch(events=[event, event, second_event])
            request = MagicMock()
            blocked = await record_product_events(request, batch, user, session)
            assert blocked["accepted"] == 0
            assert blocked["environment"] == "retention_not_configured"

            settings.product_event_retention_days = 30
            assert await record_product_events(request, batch, user, session) == {
                "accepted": 2, "duplicates": 1, "environment": "production"
            }
            assert await record_product_events(request, batch, user, session) == {
                "accepted": 0, "duplicates": 3, "environment": "production"
            }

            consent.granted = False
            await session.commit()
            revoked = await record_product_events(request, batch, user, session)
            assert revoked == {"accepted": 0, "duplicates": 0, "environment": "consent_required"}

            await session.execute(
                update(ProductEvent)
                .where(ProductEvent.event_key == str(event.event_key))
                .values(received_at=datetime.now(timezone.utc) - timedelta(days=31))
            )
            await session.commit()
            assert await _purge_expired_product_events() == 1
            assert await _purge_expired_product_events() == 0
            remaining = await session.scalars(select(ProductEvent.event_key))
            assert remaining.all() == [str(second_event.event_key)]
    finally:
        await engine.dispose()


def test_product_learning_cells_show_unknown_and_suppress_small_cohorts():
    assert _product_event_cell(0, 0) == {
        "events": None, "people": None, "status": "no_observations"
    }
    assert _product_event_cell(6, 6)["status"] == "suppressed_small_cohort"
    assert _product_event_cell(16, 12) == {
        "events": 16, "people": 12, "status": "measured"
    }


def test_client_error_telemetry_cannot_accept_raw_exception_content():
    assert ClientErrorIn(kind="runtime_error").kind == "runtime_error"
    with pytest.raises(ValidationError):
        ClientErrorIn(kind="runtime_error", message="private user input")
    with pytest.raises(ValidationError):
        ClientErrorIn(kind="runtime_error", stack="token or private data")


def test_production_billing_is_off_even_when_credentials_exist_without_explicit_gates():
    settings = Settings(
        _env_file=None,
        APP_ENV="production",
        JWT_SECRET_KEY="x" * 40,
        TOTP_ENCRYPTION_KEY="MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
        CORS_ORIGINS="https://example.test",
        STRIPE_SECRET_KEY="sk_live_placeholder",
        STRIPE_PRICE_PRO="price_placeholder",
        STRIPE_WEBHOOK_SECRET="whsec_placeholder",
        STRIPE_CHECKOUT_ENABLED=True,
    )
    assert settings.stripe_enabled is False

    approved = Settings(
        _env_file=None,
        APP_ENV="production",
        JWT_SECRET_KEY="x" * 40,
        TOTP_ENCRYPTION_KEY="MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
        CORS_ORIGINS="https://example.test",
        STRIPE_SECRET_KEY="sk_live_placeholder",
        STRIPE_PRICE_PRO="price_placeholder",
        STRIPE_WEBHOOK_SECRET="whsec_placeholder",
        STRIPE_CHECKOUT_ENABLED=True,
        STRIPE_LIVE_CHARGES_ENABLED=True,
    )
    assert approved.stripe_enabled is True
