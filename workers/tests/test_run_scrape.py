import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from workers.run_scrape import cycle


class RunScrapeTests(unittest.IsolatedAsyncioTestCase):
    async def test_cycle_success(self) -> None:
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"total_fetched": 10}
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch(
            "workers.run_scrape.httpx.AsyncClient", return_value=mock_client
        ) as mock_client_factory:
            result = await cycle(
                api="http://test",
                sources=["remoteok"],
                limit=10,
                notify=False,
                token="fake",
            )

        mock_client_factory.assert_called_once_with(timeout=180.0)
        mock_client.post.assert_awaited_once_with(
            "http://test/jobs/scrape",
            json={"sources": ["remoteok"], "limit": 10, "notify_matches": False},
            headers={"Authorization": "Bearer fake"},
        )
        self.assertEqual(result["total_fetched"], 10)


if __name__ == "__main__":
    unittest.main()
