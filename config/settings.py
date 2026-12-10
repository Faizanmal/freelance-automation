from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_SERPAPI_FREELANCE_QUERY = (
    '("looking for" OR hiring OR need) (freelancer OR contractor) '
    "(python OR fastapi OR react) -course -tutorial"
)
_DEFAULT_SERPAPI_JOBS_QUERY = "python OR fastapi OR react remote developer"
_DEFAULT_SERPAPI_COMPANIES_QUERY = (
    '(careers OR "we\'re hiring" OR "open roles" OR jobs) (python OR fastapi OR react)'
)
_DEFAULT_SERPAPI_MAPS_QUERY = "software agencies OR startups hiring developers"

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Repo-root .env, then fastapi/.env (the file local uvicorn actually uses).
        # Later files override earlier ones. Real environment variables still win.
        env_file=(BASE_DIR / ".env", BASE_DIR / "fastapi" / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field("Freelance Intelligence API", alias="PROJECT_NAME")
    environment: str = Field("development", alias="APP_ENV")
    # Explicit local/dev tooling flag. Must stay false in production.
    # Gates verify_url leakage, auto-verify-without-SMTP, and /auth/dev-verify.
    debug: bool = Field(False, alias="DEBUG")
    version: str = Field("0.5.0", alias="VERSION")
    log_level: str = Field("INFO", alias="LOG_LEVEL")
    sentry_dsn: str | None = Field(None, alias="SENTRY_DSN")

    database_url: str = Field(
        "postgresql+asyncpg://postgres:postgres@localhost:5432/freelance",
        alias="DATABASE_URL",
    )
    redis_url: str = Field("redis://localhost:6379/0", alias="REDIS_URL")
    redis_optional: bool = Field(True, alias="REDIS_OPTIONAL")

    jwt_secret_key: str = Field(
        "dev-secret-change-me-must-be-at-least-32-chars-long",
        alias="JWT_SECRET_KEY",
    )
    jwt_algorithm: str = Field("HS256", alias="JWT_ALGORITHM")
    access_token_expire_minutes: int = Field(
        60 * 24, alias="ACCESS_TOKEN_EXPIRE_MINUTES"
    )
    # Refresh tokens rotate via POST /auth/refresh (HttpOnly cookie + body).
    refresh_token_expire_minutes: int = Field(
        60 * 24 * 14, alias="REFRESH_TOKEN_EXPIRE_MINUTES"
    )
    # Compose production defaults this off; open only after the release gate passes.
    public_signup_enabled: bool = Field(True, alias="PUBLIC_SIGNUP_ENABLED")
    product_event_retention_days: int = Field(0, ge=0, alias="PRODUCT_EVENT_RETENTION_DAYS")
    totp_encryption_key: str | None = Field(None, alias="TOTP_ENCRYPTION_KEY")

    cors_origins: str = Field(
        "http://localhost:3000,http://127.0.0.1:3000,https://freelance-automation-xi.vercel.app", alias="CORS_ORIGINS"
    )
    scrape_on_startup: bool = Field(False, alias="SCRAPE_ON_STARTUP")
    scrape_interval_minutes: int = Field(0, alias="SCRAPE_INTERVAL_MINUTES")
    scrape_limit: int = Field(30, alias="SCRAPE_LIMIT")
    scrape_notify_matches: bool = Field(False, alias="SCRAPE_NOTIFY_MATCHES")
    scrape_sources: str = Field(
        "serpapi_freelance,serpapi_jobs,serpapi_companies",
        alias="SCRAPE_SOURCES",
    )

    # LLM providers (fallback order: groq > nvidia > gemini > openai > anthropic)
    # Defaults track currently served free/dev-tier model IDs (as of 2026-11).
    groq_api_key: str | None = Field(None, alias="GROQ_API_KEY")
    groq_model: str = Field("openai/gpt-oss-20b", alias="GROQ_MODEL")
    nvidia_api_key: str | None = Field(None, alias="NVIDIA_API_KEY")
    nvidia_model: str = Field(
        "nvidia/nemotron-3.5-lightning-30b-a3b", alias="NVIDIA_MODEL"
    )
    gemini_api_key: str | None = Field(None, alias="GEMINI_API_KEY")
    gemini_model: str = Field("gemini-2.5-flash-lite", alias="GEMINI_MODEL")
    openai_api_key: str | None = Field(None, alias="OPENAI_API_KEY")
    openai_model: str = Field("gpt-4o-mini", alias="OPENAI_MODEL")
    anthropic_api_key: str | None = Field(None, alias="ANTHROPIC_API_KEY")
    anthropic_model: str = Field("claude-3-5-haiku-latest", alias="ANTHROPIC_MODEL")

    # Upwork official GraphQL API (OAuth 2.0)
    upwork_client_id: str | None = Field(None, alias="UPWORK_CLIENT_ID")
    upwork_client_secret: str | None = Field(None, alias="UPWORK_CLIENT_SECRET")
    upwork_redirect_uri: str = Field(
        "http://127.0.0.1:8000/integrations/upwork/callback",
        alias="UPWORK_REDIRECT_URI",
    )
    upwork_access_token: str | None = Field(None, alias="UPWORK_ACCESS_TOKEN")
    upwork_refresh_token: str | None = Field(None, alias="UPWORK_REFRESH_TOKEN")
    upwork_search_query: str = Field(
        "python OR fastapi OR react", alias="UPWORK_SEARCH_QUERY"
    )

    # Google OAuth 2.0
    google_client_id: str | None = Field(None, alias="GOOGLE_CLIENT_ID")
    google_client_secret: str | None = Field(None, alias="GOOGLE_CLIENT_SECRET")
    google_redirect_uri: str | None = Field(None, alias="GOOGLE_REDIRECT_URI")

    # GitHub OAuth 2.0
    github_client_id: str | None = Field(None, alias="GITHUB_CLIENT_ID")
    github_client_secret: str | None = Field(None, alias="GITHUB_CLIENT_SECRET")
    github_redirect_uri: str | None = Field(None, alias="GITHUB_REDIRECT_URI")

    # Freelancer.com official API
    freelancer_oauth_token: str | None = Field(None, alias="FREELANCER_OAUTH_TOKEN")
    freelancer_search_query: str = Field("python", alias="FREELANCER_SEARCH_QUERY")

    # Optional community connectors for platforms without public job-search APIs.
    apify_token: str | None = Field(None, alias="APIFY_TOKEN")
    peopleperhour_actor_id: str = Field(
        "crawlerbros/peopleperhour-scraper",
        alias="PEOPLEPERHOUR_ACTOR_ID",
    )
    peopleperhour_search_query: str = Field(
        "python",
        alias="PEOPLEPERHOUR_SEARCH_QUERY",
    )
    guru_actor_id: str = Field(
        "shahidirfan/guru-com-scraper",
        alias="GURU_ACTOR_ID",
    )
    guru_search_query: str = Field("python", alias="GURU_SEARCH_QUERY")

    # Tavily discovery (primary for freelance/jobs/companies) — https://tavily.com/
    tavily_api_key: str | None = Field(None, alias="TAVILY_API_KEY")
    tavily_search_depth: str = Field(
        "basic",
        alias="TAVILY_SEARCH_DEPTH",
        description="Tavily search_depth: basic | advanced | fast | ultra-fast",
    )

    # SerpAPI discovery (fallback for freelance/jobs/companies; primary for maps)
    serpapi_api_key: str | None = Field(None, alias="SERPAPI_API_KEY")
    serpapi_freelance_query: str = Field(
        _DEFAULT_SERPAPI_FREELANCE_QUERY,
        alias="SERPAPI_FREELANCE_QUERY",
    )
    serpapi_jobs_query: str = Field(
        _DEFAULT_SERPAPI_JOBS_QUERY,
        alias="SERPAPI_JOBS_QUERY",
    )
    # Keyword prefix only; site: batches come from serpapi_company_sites / built-in allowlist.
    serpapi_companies_query: str = Field(
        _DEFAULT_SERPAPI_COMPANIES_QUERY,
        alias="SERPAPI_COMPANIES_QUERY",
    )
    serpapi_company_sites: str = Field(
        "",
        alias="SERPAPI_COMPANY_SITES",
        description=(
            "Comma-separated company career hosts. Empty uses the built-in allowlist "
            "(company sites + low-traffic ATS tenants; high-traffic boards excluded)."
        ),
    )
    serpapi_maps_query: str = Field(
        _DEFAULT_SERPAPI_MAPS_QUERY,
        alias="SERPAPI_MAPS_QUERY",
    )
    serpapi_maps_ll: str = Field("", alias="SERPAPI_MAPS_LL")
    serpapi_location: str = Field("", alias="SERPAPI_LOCATION")
    serpapi_gl: str = Field("us", alias="SERPAPI_GL")
    serpapi_hl: str = Field("en", alias="SERPAPI_HL")

    # Reddit hiring hunter (W5 volume — official API; [Hiring] only)
    reddit_client_id: str | None = Field(None, alias="REDDIT_CLIENT_ID")
    reddit_client_secret: str | None = Field(None, alias="REDDIT_CLIENT_SECRET")
    reddit_user_agent: str = Field(
        "signaldesk:discovery:v1 (by /u/signaldesk)",
        alias="REDDIT_USER_AGENT",
    )
    reddit_subreddits: str = Field(
        "forhire,hiring",
        alias="REDDIT_SUBREDDITS",
        description="Comma-separated subreddits; only [Hiring] posts are ingested.",
    )

    # Email delivery
    email_smtp_host: str | None = Field(None, alias="EMAIL_SMTP_HOST")
    email_smtp_port: int = Field(587, alias="EMAIL_SMTP_PORT")
    email_username: str | None = Field(None, alias="EMAIL_USERNAME")
    email_password: str | None = Field(None, alias="EMAIL_PASSWORD")
    email_from: str | None = Field(None, alias="EMAIL_FROM")
    support_email: str = Field("support@signaldesk.com", alias="SUPPORT_EMAIL")
    resend_api_key: str | None = Field(None, alias="RESEND_API_KEY")

    # Stripe billing (disabled by default, regardless of credentials)
    stripe_checkout_enabled: bool = Field(False, alias="STRIPE_CHECKOUT_ENABLED")
    stripe_live_charges_enabled: bool = Field(False, alias="STRIPE_LIVE_CHARGES_ENABLED")
    stripe_secret_key: str | None = Field(None, alias="STRIPE_SECRET_KEY")
    stripe_webhook_secret: str | None = Field(None, alias="STRIPE_WEBHOOK_SECRET")
    stripe_price_pro: str | None = Field(None, alias="STRIPE_PRICE_PRO")
    stripe_success_url: str = Field(
        "http://localhost:3000/preferences?billing=success",
        alias="STRIPE_SUCCESS_URL",
    )
    stripe_cancel_url: str = Field(
        "http://localhost:3000/pricing?billing=cancel",
        alias="STRIPE_CANCEL_URL",
    )
    public_app_url: str = Field("http://localhost:3000", alias="PUBLIC_APP_URL")

    # Phase 07 ranking — weighted_v1 default; hybrid_v1 opt-in. Semantic off by default.
    match_pipeline: str = Field("weighted_v1", alias="MATCH_PIPELINE")
    match_semantic_retrieval: bool = Field(False, alias="MATCH_SEMANTIC_RETRIEVAL")

    # Phase 13 talent & employer network (marketplace foundation)
    # Feature flagged native marketplace kept private until Gate 18.
    feature_marketplace_enabled: bool = Field(False, alias="FEATURE_MARKETPLACE_ENABLED")
    marketplace_status: str = Field("private_preview", alias="MARKETPLACE_STATUS")
    marketplace_initial_segment: str = Field(
        "ai_software_automation", alias="MARKETPLACE_INITIAL_SEGMENT"
    )
    marketplace_sandbox_verification_enabled: bool = Field(
        True, alias="MARKETPLACE_SANDBOX_VERIFICATION_ENABLED"
    )

    @field_validator("debug", mode="before")
    @classmethod
    def _parse_debug_flag(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            clean = value.strip().lower()
            if clean in {"true", "1", "yes", "y", "debug", "on", "t"}:
                return True
            if clean in {"false", "0", "no", "n", "release", "prod", "production", "off", "f"}:
                return False
        return False

    @field_validator(
        "serpapi_freelance_query",
        "serpapi_jobs_query",
        "serpapi_companies_query",
        "serpapi_maps_query",
        mode="before",
    )
    @classmethod
    def _serpapi_query_nonempty(cls, value: object, info) -> object:
        """Compose often injects SERPAPI_*_QUERY= as empty; keep code defaults."""
        if isinstance(value, str) and value.strip():
            return value.strip()
        defaults = {
            "serpapi_freelance_query": _DEFAULT_SERPAPI_FREELANCE_QUERY,
            "serpapi_jobs_query": _DEFAULT_SERPAPI_JOBS_QUERY,
            "serpapi_companies_query": _DEFAULT_SERPAPI_COMPANIES_QUERY,
            "serpapi_maps_query": _DEFAULT_SERPAPI_MAPS_QUERY,
        }
        return defaults.get(info.field_name, value)

    @model_validator(mode="before")
    @classmethod
    def load_aws_secrets(cls, data: dict) -> dict:
        arn = data.get("AWS_SECRETS_MANAGER_ARN") or __import__("os").getenv(
            "AWS_SECRETS_MANAGER_ARN"
        )
        if arn:
            try:
                import json

                import boto3

                client = boto3.client(
                    "secretsmanager",
                    region_name=__import__("os").getenv("AWS_REGION", "us-east-1"),
                )
                response = client.get_secret_value(SecretId=arn)
                if "SecretString" in response:
                    secrets = json.loads(response["SecretString"])
                    for k, v in secrets.items():
                        if k not in data:
                            data[k] = v
            except (KeyError, json.JSONDecodeError) as e:
                import logging

                logging.getLogger(__name__).warning("Failed to load AWS secrets: %s", e)
        return data

    @model_validator(mode="after")
    def validate_production_settings(self) -> Settings:
        if self.environment.lower() != "production":
            return self

        if not self.totp_encryption_key:
            raise ValueError("TOTP_ENCRYPTION_KEY is required in production")
        try:
            from cryptography.fernet import Fernet

            Fernet(self.totp_encryption_key.encode("ascii"))
        except (ImportError, ValueError, UnicodeEncodeError) as exc:
            raise ValueError("TOTP_ENCRYPTION_KEY must be a valid Fernet key") from exc

        if (
            self.jwt_secret_key == "dev-secret-change-me"
            or len(self.jwt_secret_key) < 32
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be a random value of at least 32 characters in production"
            )
        if not self.cors_origin_list or "*" in self.cors_origin_list:
            raise ValueError(
                "CORS_ORIGINS must list explicit frontend origins in production"
            )
        if self.stripe_enabled and (
            self.stripe_secret_key
            and self.stripe_price_pro
            and not self.stripe_webhook_secret
        ):
            raise ValueError(
                "STRIPE_WEBHOOK_SECRET is required when Stripe is enabled in production"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @property
    def scrape_source_list(self) -> list[str]:
        return [part.strip() for part in self.scrape_sources.split(",") if part.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def allow_dev_auth_helpers(self) -> bool:
        """True only when DEBUG is on and we are not in production."""
        return bool(self.debug) and not self.is_production

    @property
    def stripe_enabled(self) -> bool:
        if not (self.stripe_checkout_enabled and self.stripe_secret_key and self.stripe_price_pro):
            return False
        # Production checkout is opt-in separately from credentials, so adding a
        # key alone can never enable a customer charge.
        if self.is_production and not self.stripe_live_charges_enabled:
            return False
        return True


@lru_cache
def get_settings() -> Settings:
    return Settings()
