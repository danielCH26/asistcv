"""
Configuration management using pydantic-settings.

NOTE on list-type env vars (cors_origins, etc.): pydantic-settings parses
env vars as JSON for list types, BEFORE any field validator runs.
So `CORS_ORIGINS` must be set as a JSON array string:
  CORS_ORIGINS='["http://localhost:5173","http://localhost:8000"]'
NOT as CSV. The default below is used when the env var is not set.
"""
from functools import lru_cache
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Built-in fallback for the JWT signing key. It is a literal published in this
# repo's git history, so it must never end up signing a real access token:
# `Settings` refuses to validate while it is the resolved value (see the
# `_reject_default_jwt_secret` model validator). Named as a constant so the
# value is defined in exactly one place and the guard can compare against it
# without duplicating the literal.
DEFAULT_JWT_SECRET = "dev-secret-change-in-production"

# Startup error surfaced when JWT_SECRET is missing or still the default. It
# names the variable and the one command that fixes it.
JWT_SECRET_ERROR = (
    "JWT_SECRET must be set to a secret value; the built-in development default is not "
    "acceptable. Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    app_name: str = "eptus Backend"
    environment: str = Field(default="development", validation_alias="APP_ENV")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")
    cors_origins: list[str] = Field(
        default=["http://localhost:5173", "http://localhost:8000"],
    )
    api_prefix: str = "/v1"
    database_url: str = "postgresql://asistcv:asistcv@localhost:5433/asistcv"
    llm_provider: str = Field(default="mock", validation_alias="LLM_PROVIDER")
    backend_api_key: str | None = Field(default=None, validation_alias="BACKEND_API_KEY")

    # Groq configuration
    groq_api_key: str | None = Field(default=None, validation_alias="GROQ_API_KEY")
    groq_model: str = Field(default="qwen/qwen3.8-27b", validation_alias="GROQ_MODEL")

    # Embedding provider configuration (used by composite factory path)
    embedding_provider: str = Field(
        default="gemini",
        validation_alias="EMBEDDING_PROVIDER",
        description="Embedding provider: gemini (AI Studio free tier), huggingface (Inference API), or mock",
    )

    # HuggingFace configuration
    huggingface_api_key: str | None = Field(
        default=None, validation_alias="HUGGINGFACE_API_KEY"
    )
    hf_embedding_model: str = Field(
        default="BAAI/bge-m3", validation_alias="HF_EMBEDDING_MODEL"
    )

    # Gemini embedding configuration
    gemini_api_key: str | None = Field(
        default=None, validation_alias="GEMINI_API_KEY"
    )
    gemini_embedding_model: str = Field(
        default="gemini-embedding-001", validation_alias="GEMINI_EMBEDDING_MODEL"
    )

    @property
    def resolved_embedding_model(self) -> str:
        """Model identifier the ACTIVE embedding provider produces.

        On-demand re-embedding (match, retrieval cache keys) compares this
        against stored `embedding_model` markers: a mismatch or NULL vector
        triggers regeneration with the current provider. Keep in sync with
        the model each provider actually returns (mock.py hardcodes its
        marker, huggingface_provider uses hf_embedding_model,
        gemini_provider uses gemini_embedding_model).
        """
        provider = (self.embedding_provider or "gemini").lower()
        if provider == "huggingface":
            return self.hf_embedding_model
        if provider == "gemini":
            return self.gemini_embedding_model
        if provider == "mock":
            return "mock-embedding-v1"
        return self.gemini_embedding_model

    # Retrieval configuration (PR-C, issue #16)
    retrieval_size_threshold_chars: int = Field(
        default=3000, validation_alias="RETRIEVAL_SIZE_THRESHOLD_CHARS"
    )
    retrieval_top_k: int = Field(default=8, validation_alias="RETRIEVAL_TOP_K")
    retrieval_fragment_target_chars: int = Field(
        default=500, validation_alias="RETRIEVAL_FRAGMENT_TARGET_CHARS"
    )

    # JWT configuration
    jwt_secret: str = Field(default=DEFAULT_JWT_SECRET, validation_alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", validation_alias="JWT_ALGORITHM")
    jwt_access_ttl: int = Field(default=900, validation_alias="JWT_ACCESS_TTL")  # 15 minutes
    jwt_refresh_ttl: int = Field(default=2592000, validation_alias="JWT_REFRESH_TTL")  # 30 days

    # Retention window for the ``users_refresh_tokens`` sweeper
    # (POST /internal/auth/refresh-tokens/cleanup). Consumed/revoked rows
    # are audit evidence, not active state: they only prove that a
    # rotation or a reuse-detection revocation happened. 90 days keeps a
    # full quarter of session history for incident response while
    # bounding the table. Active rows (never consumed, never revoked) are
    # never touched, so this can never shorten a live session.
    refresh_token_retention_days: int = Field(
        default=90, validation_alias="REFRESH_TOKEN_RETENTION_DAYS"
    )

    # Audit configuration (PR3)
    audit_cleanup_token: str | None = Field(default=None, validation_alias="AUDIT_CLEANUP_TOKEN")

    # CV -> JD adaptation kill-switch (Sprint 3, Slice A PR1).
    # PR2 will wire ``require_adaptation_enabled`` to POST /v1/adaptations
    # so flipping this env var to ``False`` short-circuits the endpoint
    # with a 503 ``FEATURE_DISABLED`` response without redeploying.
    adaptation_enabled: bool = Field(default=False, validation_alias="ADAPTATION_ENABLED")

    # Stripe billing configuration (PR5)
    stripe_secret_key: str | None = Field(default=None, validation_alias="STRIPE_SECRET_KEY")
    stripe_webhook_secret: str | None = Field(default=None, validation_alias="STRIPE_WEBHOOK_SECRET")
    frontend_url: str = Field(default="http://localhost:5173", validation_alias="FRONTEND_URL")

    # Stripe price IDs for plans
    stripe_price_job_seeker_monthly: str = Field(
        default="price_job_seeker_monthly", validation_alias="STRIPE_PRICE_JOB_SEEKER_MONTHLY"
    )
    stripe_price_recruiter_starter: str = Field(
        default="price_recruiter_starter", validation_alias="STRIPE_PRICE_RECRUITER_STARTER"
    )
    stripe_price_recruiter_business: str = Field(
        default="price_recruiter_business", validation_alias="STRIPE_PRICE_RECRUITER_BUSINESS"
    )
    stripe_price_recruiter_agency: str = Field(
        default="price_recruiter_agency", validation_alias="STRIPE_PRICE_RECRUITER_AGENCY"
    )

    # Billing provider switch (feat/pasarela-pagos-56)
    # Valid values: "mock" (dev/local), "stripe", "lemon_squeezy", "mercadopago", "wompi"
    # All providers can be configured simultaneously. The active provider is used as fallback
    # when the user doesn't specify one. The system tries providers in order until one works.
    # Default: wompi — es la pasarela activa en producción y la que cobra en
    # la moneda del catálogo (hoy COP). Lemon Squeezy cerró los registros de
    # tiendas nuevas (Stripe la compró: deja de procesar pagos el 31 de marzo
    # de 2027), así que queda como código legado hasta que haya una pasarela
    # que cobre en dólares.
    billing_provider_active: str = Field(
        default="wompi",
        validation_alias="BILLING_PROVIDER_ACTIVE",
        description="Preferred billing provider (fallback): mock | stripe | lemon_squeezy | mercadopago | wompi",
    )

    # Lemon Squeezy — stub fields, validated and functional in slice 2
    lemon_squeezy_api_key: str | None = Field(
        default=None, validation_alias="LEMON_SQUEEZY_API_KEY"
    )
    lemon_squeezy_store_id: str | None = Field(
        default=None, validation_alias="LEMON_SQUEEZY_STORE_ID"
    )
    lemon_squeezy_webhook_secret: str | None = Field(
        default=None, validation_alias="LEMON_SQUEEZY_WEBHOOK_SECRET"
    )
    lemon_squeezy_signature_header: str = Field(
        default="X-Signature",
        validation_alias="LEMON_SQUEEZY_SIGNATURE_HEADER",
        description="HTTP header LS sends with webhook payloads (default X-Signature)",
    )
    # LS variant IDs per plan (configure in your LS dashboard)
    lemon_squeezy_variant_job_seeker_monthly: str | None = Field(
        default=None, validation_alias="LEMON_SQUEEZY_VARIANT_JOB_SEEKER_MONTHLY"
    )
    lemon_squeezy_variant_recruiter_starter: str | None = Field(
        default=None, validation_alias="LEMON_SQUEEZY_VARIANT_RECRUITER_STARTER"
    )
    lemon_squeezy_variant_recruiter_business: str | None = Field(
        default=None, validation_alias="LEMON_SQUEEZY_VARIANT_RECRUITER_BUSINESS"
    )
    lemon_squeezy_variant_recruiter_agency: str | None = Field(
        default=None, validation_alias="LEMON_SQUEEZY_VARIANT_RECRUITER_AGENCY"
    )
    lemon_squeezy_test_mode: bool = Field(
        default=True,
        validation_alias="LEMON_SQUEEZY_TEST_MODE",
        description="Use LS test-mode checkouts (default true; flip false only with live keys)",
    )

    # Mercado Pago — provider operativo (slice 3)
    mercadopago_access_token: str | None = Field(
        default=None, validation_alias="MERCADOPAGO_ACCESS_TOKEN"
    )
    mercadopago_public_key: str | None = Field(
        default=None, validation_alias="MERCADOPAGO_PUBLIC_KEY"
    )
    mercadopago_webhook_secret: str | None = Field(
        default=None, validation_alias="MERCADOPAGO_WEBHOOK_SECRET"
    )
    mercadopago_notification_url: str | None = Field(
        default=None,
        validation_alias="MERCADOPAGO_NOTIFICATION_URL",
        description=(
            "URL publica del backend donde Mercado Pago notifica los pagos. "
            "Sin esto el checkout se crea pero la suscripcion nunca se activa."
        ),
    )
    mercadopago_api_url: str = Field(
        default="https://api.mercadopago.com",
        validation_alias="MERCADOPAGO_API_URL",
        description="Base de la API de Mercado Pago (solo para pruebas contra un stub local).",
    )
    mercadopago_test_mode: bool = Field(
        default=True,
        validation_alias="MERCADOPAGO_TEST_MODE",
        description="Use Mercado Pago sandbox (default true; flip false for production)",
    )

    # Wompi — Bancolombia payment gateway for Colombia (COP)
    wompi_private_key: str | None = Field(
        default=None, validation_alias="WOMPI_PRIVATE_KEY"
    )
    wompi_public_key: str | None = Field(
        default=None, validation_alias="WOMPI_PUBLIC_KEY"
    )
    wompi_webhook_secret: str | None = Field(
        default=None, validation_alias="WOMPI_WEBHOOK_SECRET"
    )
    wompi_integrity_key: str | None = Field(
        default=None, validation_alias="WOMPI_INTEGRITY_KEY"
    )
    wompi_acceptance_token: str | None = Field(
        default=None, validation_alias="WOMPI_ACCEPTANCE_TOKEN"
    )
    wompi_test_mode: bool = Field(
        default=True,
        validation_alias="WOMPI_TEST_MODE",
        description="Use Wompi sandbox (default true; flip false for production)",
    )

    # Offer search configuration (issue #55)
    offer_search_provider: str = Field(default="tavily", validation_alias="OFFER_SEARCH_PROVIDER")
    tavily_api_key: str | None = Field(default=None, validation_alias="TAVILY_API_KEY")
    offer_search_max_results: int = Field(default=10, validation_alias="OFFER_SEARCH_MAX_RESULTS")
    offer_search_min_score: int = Field(
        default=40, validation_alias="OFFER_SEARCH_MIN_SCORE",
        description="Minimum cosine-similarity score (0-100) for a found offer to persist",
    )
    # Comma-separated list of domains to restrict Tavily search to.
    # QA showed Tavily returns portal listing pages instead of individual offers,
    # so we restrict to known job board domains by default. The ATS boards
    # (Greenhouse, Lever, Ashby, Workable) are the ones where the company
    # itself publishes the vacancy — the product only surfaces offers that
    # come from a company, so those domains go first.
    offer_search_include_domains: str | None = Field(
        default=(
            "boards.greenhouse.io,jobs.lever.co,jobs.ashbyhq.com,apply.workable.com,"
            "linkedin.com,indeed.com,computrabajo.com.co,occtalent.com,"
            "remoteok.com,weworkremotely.com"
        ),
        validation_alias="OFFER_SEARCH_INCLUDE_DOMAINS",
        description="Comma-separated domains to restrict job search to (empty = open web)",
    )
    # LLM query refinement: use LLM to generate a targeted search query
    # instead of the simple skills-template (default True).
    offer_search_llm_query: bool = Field(
        default=True,
        validation_alias="OFFER_SEARCH_LLM_QUERY",
        description="Use LLM to refine search query before Tavily call",
    )
    # Check that the offer link actually opens a live vacancy before storing
    # it. QA on production (2026-12-15) found that 0 of 24 stored links led
    # to a vacancy: portals bounce anonymous clients to their homepage and
    # boards answer 404 for closed postings.
    offer_search_verify_links: bool = Field(
        default=True,
        validation_alias="OFFER_SEARCH_VERIFY_LINKS",
        description="Verify the offer URL opens a live vacancy before persisting it",
    )
    # LLM result classification: keep only the vacancies a COMPANY publishes
    # and extract which company publishes each one (default True).
    offer_search_llm_classify: bool = Field(
        default=True,
        validation_alias="OFFER_SEARCH_LLM_CLASSIFY",
        description="Use LLM to keep only company-published vacancies and extract the company",
    )

    # Email delivery (offer notifications via email_service).
    # ``resend`` is the only provider that actually sends today; ``sendgrid``
    # and ``smtp`` are reserved names so the next branch in email_service is
    # a straight diff, not a refactor. ``resend_api_key=None`` triggers a
    # graceful warning-and-skip in the service so the rest of the request
    # keeps working in dev — the token still gets persisted and the link is
    # visible in the logs.
    email_provider: str = Field(default="resend", validation_alias="EMAIL_PROVIDER")

    # Clerk authentication (passwordless email codes — feat/clerk-auth-migration S1).
    # ``clerk_publishable_key`` activates Clerk auth: when set, the backend
    # verifies Clerk session JWTs (RS256, signed by Clerk's JWKS) in addition
    # to the legacy HS256 JWT and API key paths.
    clerk_publishable_key: str | None = Field(
        default=None, validation_alias="CLERK_PUBLISHABLE_KEY"
    )
    # ``clerk_secret_key`` enables auto-provisioning: when a Clerk token is
    # presented but no local user with that clerk_id exists, the backend
    # fetches the user profile from api.clerk.com and creates a local row.
    clerk_secret_key: str | None = Field(
        default=None, validation_alias="CLERK_SECRET_KEY"
    )
    # ``clerk_webhook_signing_secret`` is for S2 webhook handling; reserved
    # for now but stored so the field is wired and backwards-compatible.
    clerk_webhook_signing_secret: str | None = Field(
        default=None, validation_alias="CLERK_WEBHOOK_SIGNING_SECRET"
    )
    # ``clerk_authorized_parties`` restricts the azp claim in Clerk tokens.
    # Comma-separated string; empty / None falls back to ``frontend_url``.
    # If the resulting list is empty, the azp check is skipped.
    clerk_authorized_parties: str | None = Field(
        default=None, validation_alias="CLERK_AUTHORIZED_PARTIES"
    )
    resend_api_key: str | None = Field(default=None, validation_alias="RESEND_API_KEY")
    email_from: str = Field(
        default="eptus <noreply@eptus.com>", validation_alias="EMAIL_FROM"
    )
    email_verification_ttl_seconds: int = Field(
        default=86400,  # 24h
        validation_alias="EMAIL_VERIFICATION_TTL_SECONDS",
    )
    brevo_api_key: str | None = Field(default=None, validation_alias="BREVO_API_KEY")
    email_code_ttl_seconds: int = Field(
        default=600,  # 10 minutes
        validation_alias="EMAIL_CODE_TTL_SECONDS",
    )
    email_code_max_attempts: int = Field(
        default=5,
        validation_alias="EMAIL_CODE_MAX_ATTEMPTS",
    )
    email_code_length: int = Field(
        default=6,
        validation_alias="EMAIL_CODE_LENGTH",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        # Los campos con `validation_alias` (TAVILY_API_KEY, APP_ENV…) se leen
        # del entorno por su alias, pero sin esto pydantic-settings IGNORA el
        # kwarg con el nombre del campo al construir `Settings(tavily_api_key=…)`:
        # el valor se quedaba en None y el catch-up de ofertas se convertía en
        # un no-op silencioso. Con `populate_by_name` el kwarg vuelve a mandar.
        populate_by_name=True,
    )

    @model_validator(mode="after")
    def _reject_default_jwt_secret(self) -> Self:
        """Fail closed when the JWT signing key is still the published default.

        A token signed with `DEFAULT_JWT_SECRET` can be forged by anyone who
        has read this repository, so the process must refuse to start rather
        than hand out authentic-looking access tokens. This mirrors how
        `BACKEND_API_KEY` behaves in `app/main.py` when it is absent.

        `mode="after"` is deliberate. `BaseSettings` resolves env vars, the
        dotenv file and init kwargs into the model *before* model validators
        run, so this guard observes the production value (JWT_SECRET injected
        by the platform), not just the field default. A `mode="before"` or
        field-level check would miss it.

        There is no development exemption on purpose: an unset APP_ENV would
        itself read as "development" and silently defeat the guard.

        The check strips before comparing and also rejects a value that is
        empty once stripped. A whitespace-only secret ("   ") is not the
        published default, so an equality test alone would accept it — but it
        is just as forgeable, since anyone can sign with it.
        """
        if not self.jwt_secret.strip() or self.jwt_secret == DEFAULT_JWT_SECRET:
            raise ValueError(JWT_SECRET_ERROR)
        return self


@lru_cache
def get_settings() -> Settings:
    """Get cached settings singleton."""
    return Settings()
