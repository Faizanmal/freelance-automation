from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any

import httpx
from app.core.logging.logger import get_logger

from config.settings import get_settings

logger = get_logger(__name__)

# Preferred order when multiple keys are configured.
FALLBACK_ORDER = ("groq", "nvidia", "gemini", "openai", "anthropic")

# Retired / 404 / 410 model IDs → currently served replacements.
# Keeps production .env with stale GROQ_MODEL / NVIDIA_MODEL / GEMINI_MODEL working
# until operators update the compose env.
_RETIRED_MODEL_ALIASES: dict[str, str] = {
    # Groq — llama-3.3-70b-versatile retired for free/dev tiers (2026-08-16)
    "llama-3.3-70b-versatile": "openai/gpt-oss-20b",
    "llama-3.1-8b-instant": "openai/gpt-oss-20b",
    "llama3-70b-8192": "openai/gpt-oss-20b",
    "llama3-8b-8192": "openai/gpt-oss-20b",
    "mixtral-8x7b-32768": "openai/gpt-oss-20b",
    "gemma2-9b-it": "openai/gpt-oss-20b",
    # NVIDIA NIM — Llama 3.1/3.3 family EOL (410 Gone)
    "meta/llama-3.1-70b-instruct": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "meta/llama-3.1-8b-instruct": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "meta/llama-3.3-70b-instruct": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/llama-3.1-nemotron-70b-instruct": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/llama-3.3-70b-instruct": "nvidia/nemotron-3.5-lightning-30b-a3b",
    # Gemini — 2.0 flash IDs no longer served on OpenAI-compat endpoint
    "gemini-2.0-flash": "gemini-2.5-flash-lite",
    "gemini-2.0-flash-001": "gemini-2.5-flash-lite",
    "gemini-1.5-flash": "gemini-2.5-flash-lite",
    "gemini-1.5-pro": "gemini-2.5-flash-lite",
}


@dataclass(slots=True)
class LLMResult:
    content: str
    provider: str
    model: str


class LLMError(RuntimeError):
    """Raised when no configured provider succeeds."""


def _resolve_model(model: str) -> str:
    resolved = _RETIRED_MODEL_ALIASES.get(model.strip(), model.strip())
    if resolved != model:
        logger.info("LLM remapped retired model %s → %s", model, resolved)
    return resolved


def _retry_after_seconds(exc: BaseException, *, default: float = 2.0) -> float:
    """Parse provider 429 retry hints; cap so scrapes don't stall."""
    text = str(exc)
    compound = re.search(
        r"try again in\s+(\d+)m(?:(\d+(?:\.\d+)?)s?)?\b",
        text,
        re.IGNORECASE,
    )
    if compound:
        seconds = int(compound.group(1)) * 60 + float(compound.group(2) or 0)
        return max(0.25, min(seconds, 6.0))
    match = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s)?", text, re.IGNORECASE)
    if match:
        value = float(match.group(1))
        unit = (match.group(2) or "s").lower()
        seconds = value / 1000.0 if unit == "ms" else value
        return max(0.25, min(seconds, 6.0))
    if isinstance(exc, httpx.HTTPStatusError):
        header = exc.response.headers.get("retry-after") if exc.response else None
        if header:
            try:
                return max(0.25, min(float(header), 6.0))
            except ValueError:
                pass
    return default


def _is_rate_limited(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        if exc.response.status_code == 429:
            return True
    return "429" in str(exc) or "rate limit" in str(exc).lower()


def _is_daily_token_limit(exc: BaseException) -> bool:
    return "tokens per day" in str(exc).lower()


async def chat_completion(
    *,
    system: str,
    user: str,
    temperature: float = 0.4,
    json_mode: bool = False,
    timeout: float = 45.0,
) -> LLMResult:
    """Try providers in FALLBACK_ORDER; skip those without an API key.

    Retry transient rate limits once. Skip providers whose daily quota is exhausted.
    """
    settings = get_settings()
    errors: list[str] = []

    for name in FALLBACK_ORDER:
        config = _provider_config(settings, name)
        if not config:
            continue
        model = _resolve_model(config["model"])
        for attempt in range(2):
            try:
                content = await _call_provider(
                    name=name,
                    api_key=config["api_key"],
                    model=model,
                    base_url=config.get("base_url"),
                    system=system,
                    user=user,
                    temperature=temperature,
                    json_mode=json_mode,
                    timeout=timeout,
                )
                if content and content.strip():
                    logger.info("LLM success via %s (%s)", name, model)
                    return LLMResult(
                        content=content.strip(), provider=name, model=model
                    )
                errors.append(f"{name}: empty_response")
                break
            except (
                httpx.HTTPError,
                TimeoutError,
                ValueError,
                RuntimeError,
                OSError,
            ) as exc:
                rate_limited = _is_rate_limited(exc)
                if rate_limited and _is_daily_token_limit(exc):
                    logger.warning(
                        "LLM provider %s exhausted its daily token quota; falling back",
                        name,
                    )
                    errors.append(f"{name}: daily token quota exhausted")
                    break
                if rate_limited and attempt == 0:
                    wait = _retry_after_seconds(exc)
                    logger.warning(
                        "LLM provider %s rate-limited; retrying in %.2fs", name, wait
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.warning("LLM provider %s failed: %s", name, exc)
                errors.append(f"{name}: {exc}")
                break

    raise LLMError(
        "All LLM providers failed or unconfigured: "
        + "; ".join(errors or ["none configured"])
    )


def any_llm_configured() -> bool:
    settings = get_settings()
    return any(_provider_config(settings, name) for name in FALLBACK_ORDER)


def configured_providers() -> list[str]:
    settings = get_settings()
    return [name for name in FALLBACK_ORDER if _provider_config(settings, name)]


def _provider_config(settings: Any, name: str) -> dict[str, str] | None:
    if name == "groq":
        key = settings.groq_api_key
        if not key:
            return None
        return {
            "api_key": key,
            "model": settings.groq_model,
            "base_url": "https://api.groq.com/openai/v1",
        }
    if name == "nvidia":
        key = settings.nvidia_api_key
        if not key:
            return None
        return {
            "api_key": key,
            "model": settings.nvidia_model,
            "base_url": "https://integrate.api.nvidia.com/v1",
        }
    if name == "gemini":
        key = settings.gemini_api_key
        if not key:
            return None
        return {
            "api_key": key,
            "model": settings.gemini_model,
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        }
    if name == "openai":
        key = settings.openai_api_key
        if not key:
            return None
        return {
            "api_key": key,
            "model": settings.openai_model,
            "base_url": "https://api.openai.com/v1",
        }
    if name == "anthropic":
        key = settings.anthropic_api_key
        if not key:
            return None
        return {
            "api_key": key,
            "model": settings.anthropic_model,
        }
    return None


async def _call_provider(
    *,
    name: str,
    api_key: str,
    model: str,
    base_url: str | None,
    system: str,
    user: str,
    temperature: float,
    json_mode: bool,
    timeout: float,
) -> str:
    if name == "anthropic":
        return await _call_anthropic(
            api_key=api_key,
            model=model,
            system=system,
            user=user,
            temperature=temperature,
            json_mode=json_mode,
            timeout=timeout,
        )
    assert base_url is not None
    return await _call_openai_compatible(
        name=name,
        base_url=base_url,
        api_key=api_key,
        model=model,
        system=system,
        user=user,
        temperature=temperature,
        json_mode=json_mode,
        timeout=timeout,
    )


async def _call_openai_compatible(
    *,
    name: str,
    base_url: str,
    api_key: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    json_mode: bool,
    timeout: float,
) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": 2048,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
        payload["messages"][0]["content"] = (
            system + " Respond with a single JSON object only."
        )
    # Nemotron 3.x reasoning models burn max_tokens on thinking unless disabled.
    if name == "nvidia" and "nemotron" in model.lower():
        payload["chat_template_kwargs"] = {"enable_thinking": False}

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        # Some OpenAI-compatible APIs reject response_format; retry without it.
        if json_mode and response.status_code in {400, 422}:
            payload.pop("response_format", None)
            response = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        if response.status_code >= 400:
            detail = (response.text or "")[:240]
            raise httpx.HTTPStatusError(
                f"{response.status_code} for {model}: {detail}",
                request=response.request,
                response=response,
            )
        data = response.json()
    return str(data["choices"][0]["message"]["content"] or "")


async def _call_anthropic(
    *,
    api_key: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    json_mode: bool,
    timeout: float,
) -> str:
    system_text = system
    if json_mode:
        system_text += " Respond with a single JSON object only."
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 2048,
                "temperature": temperature,
                "system": system_text,
                "messages": [{"role": "user", "content": user}],
            },
        )
        response.raise_for_status()
        data = response.json()
    parts = data.get("content") or []
    texts = [str(part.get("text") or "") for part in parts if isinstance(part, dict)]
    return "".join(texts)
