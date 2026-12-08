"""Account delete must clear child rows before removing the user."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

from sqlalchemy.sql.dml import Delete

from backend.infrastructure.repositories.user_repository import SQLAlchemyUserRepository


class UserDeleteTests(unittest.IsolatedAsyncioTestCase):
    async def test_delete_clears_owned_rows_before_user(self) -> None:
        session = AsyncMock()
        # First execute: select notification ids; remaining: deletes.
        notification_result = MagicMock()
        notification_result.scalars.return_value.all.return_value = [11, 12]
        session.execute = AsyncMock(return_value=notification_result)
        session.delete = AsyncMock()
        session.commit = AsyncMock()

        repo = SQLAlchemyUserRepository(session)
        user = SimpleNamespace(id="user-1")

        await repo.delete(user)  # type: ignore[arg-type]

        session.delete.assert_awaited_once_with(user)
        session.commit.assert_awaited_once()

        tables = [
            args.args[0].table.name
            for args in session.execute.await_args_list
            if isinstance(args.args[0], Delete)
        ]
        self.assertCountEqual(tables, [
            "notification_deliveries",
            "notifications",
            "notification_outbox",
            "digest_sent_jobs",
            "user_lead_actions",
            "job_applications",
            "user_preferences",
            "product_events",
            "user_consents",
        ])
        self.assertEqual(session.mock_calls[-2:], [call.delete(user), call.commit()])


if __name__ == "__main__":
    unittest.main()
