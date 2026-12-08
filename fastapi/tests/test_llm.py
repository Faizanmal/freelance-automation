import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from backend.application.services.llm import (
    FALLBACK_ORDER,
    _resolve_model,
    _retry_after_seconds,
    any_llm_configured,
    chat_completion,
    configured_providers,
)


class LLMConfigTests(unittest.TestCase):
    def test_fallback_order(self) -> None:
        self.assertEqual(
            FALLBACK_ORDER, ("groq", "nvidia", "gemini", "openai", "anthropic")
        )

    def test_retired_models_remap(self) -> None:
        self.assertEqual(_resolve_model("llama-3.3-70b-versatile"), "openai/gpt-oss-20b")
        self.assertEqual(
            _resolve_model("meta/llama-3.1-70b-instruct"),
            "nvidia/nemotron-3.5-lightning-30b-a3b",
        )
        self.assertEqual(_resolve_model("gemini-2.0-flash"), "gemini-2.5-flash-lite")
        self.assertEqual(_resolve_model("openai/gpt-oss-20b"), "openai/gpt-oss-20b")

    def test_retry_after_parses_groq_message(self) -> None:
        msg = (
            "429 for openai/gpt-oss-20b: Rate limit reached ... "
            "Please try again in 1.77s. Ne"
        )
        self.assertAlmostEqual(_retry_after_seconds(Exception(msg)), 1.77, places=2)
        self.assertAlmostEqual(
            _retry_after_seconds(Exception("try again in 105ms")), 0.25, places=2
        )
        self.assertAlmostEqual(
            _retry_after_seconds(Exception("try again in 1m3.0719")), 6.0, places=2
        )

    def test_configured_providers_respect_keys(self) -> None:
        settings = SimpleNamespace(
            groq_api_key="g",
            groq_model="llama",
            nvidia_api_key=None,
            nvidia_model="n",
            gemini_api_key="ge",
            gemini_model="gemini",
            openai_api_key=None,
            openai_model="gpt",
            anthropic_api_key="a",
            anthropic_model="claude",
        )
        with patch(
            "backend.application.services.llm.get_settings", return_value=settings
        ):
            self.assertTrue(any_llm_configured())
            self.assertEqual(configured_providers(), ["groq", "gemini", "anthropic"])


class LLMFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_daily_token_quota_falls_back_without_retry(self) -> None:
        settings = SimpleNamespace(
            groq_api_key="groq-key",
            groq_model="groq-model",
            nvidia_api_key=None,
            nvidia_model="nvidia-model",
            gemini_api_key="gemini-key",
            gemini_model="gemini-model",
            openai_api_key=None,
            openai_model="openai-model",
            anthropic_api_key=None,
            anthropic_model="anthropic-model",
        )
        provider_hosts = []

        def respond(request: httpx.Request) -> httpx.Response:
            provider_hosts.append(request.url.host)
            if request.url.host == "api.groq.com":
                return httpx.Response(
                    429, json={"error": "Rate limit reached on tokens per day (TPD)"}
                )
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "fallback response"}}]}
            )

        client_factory = httpx.AsyncClient
        transport = httpx.MockTransport(respond)

        with (
            patch(
                "backend.application.services.llm.get_settings",
                return_value=settings,
            ),
            patch(
                "backend.application.services.llm.httpx.AsyncClient",
                side_effect=lambda **kwargs: client_factory(transport=transport, **kwargs),
            ),
            patch(
                "backend.application.services.llm.asyncio.sleep",
                new=AsyncMock(),
            ) as sleep,
        ):
            result = await chat_completion(system="system", user="prompt", json_mode=True)

        self.assertEqual(result.provider, "gemini")
        self.assertEqual(result.content, "fallback response")
        self.assertEqual(provider_hosts, ["api.groq.com", "generativelanguage.googleapis.com"])
        sleep.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
