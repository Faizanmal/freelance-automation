from __future__ import annotations

from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.services.notification_service import (
    NotificationPayload,
    NotificationResult,
    NotificationService,
)
from sqlalchemy import select
from database.models.notification import NotificationDelivery, NotificationRecord


class PersistentNotificationService:
    """Wraps the in-memory dispatcher and writes durable history."""

    def __init__(
        self, session: AsyncSession, dispatcher: NotificationService | None = None
    ) -> None:
        self.session = session
        self.dispatcher = dispatcher or NotificationService()

    async def send(
        self, payload: NotificationPayload, *, job_id: int | None = None
    ) -> dict[str, object]:
        public_id = str(uuid4())
        event_type = str(
            (payload.metadata or {}).get(
                "event_type", "digest" if payload.digest else "lead_match"
            )
        )
        group_key = (payload.metadata or {}).get("group_key")

        record = None
        if group_key:
            existing = await self.session.execute(
                select(NotificationRecord).where(
                    NotificationRecord.user_id == payload.user_id,
                    NotificationRecord.event_type == event_type,
                    NotificationRecord.group_key == group_key,
                )
            )
            record = existing.scalars().first()

        if record is None:
            record = NotificationRecord(
                public_id=public_id,
                user_id=payload.user_id,
                title=payload.title,
                body=payload.body,
                channels=[channel.value for channel in payload.channels],
                priority=payload.priority.value,
                digest=payload.digest,
                ai_summary=payload.ai_summary,
                status="sending",
                job_id=job_id,
                metadata_json=payload.metadata or {},
                is_read=False,
                event_type=event_type,
                group_key=group_key,
            )
            self.session.add(record)
        else:
            record.title = payload.title
            record.body = payload.body
            record.channels = [channel.value for channel in payload.channels]
            record.priority = payload.priority.value
            record.digest = payload.digest
            record.ai_summary = payload.ai_summary
            record.status = "sending"
            record.job_id = job_id
            record.metadata_json = payload.metadata or {}
        await self.session.flush()

        try:
            results = await self.dispatcher.dispatch(payload)
        except Exception as exc:
            results = [
                NotificationResult(
                    channel=channel,
                    delivered=False,
                    error=f"dispatcher_exception:{type(exc).__name__}",
                )
                for channel in payload.channels
            ]
        delivered_count = 0
        failed_count = 0
        for result in results:
            if result.delivered:
                delivered_count += 1
            else:
                failed_count += 1
            self.session.add(
                NotificationDelivery(
                    notification_id=record.id,
                    channel=result.channel.value,
                    delivered=result.delivered,
                    message_id=result.message_id,
                    error=result.error,
                )
            )

        if delivered_count and failed_count:
            record.status = "partial"
        elif delivered_count:
            record.status = "delivered"
        else:
            record.status = "failed"
        await self.session.commit()
        await self.session.refresh(record)

        return {
            "id": record.id,
            "public_id": record.public_id,
            "status": record.status,
            "delivered_count": delivered_count,
            "failed_count": failed_count,
            "results": [_result_dict(result) for result in results],
        }


def _result_dict(result: NotificationResult) -> dict[str, object]:
    return {
        "channel": result.channel.value,
        "delivered": result.delivered,
        "message_id": result.message_id,
        "error": result.error,
    }
