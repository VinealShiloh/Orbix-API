# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Configuration Management
Centralized settings using Pydantic Settings
"""

from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator, model_validator


# Known-weak values that must never boot in production.
_WEAK_SECRET_VALUES = {
    "",
    "dev-secret-key-change-in-production",
    "dev-encryption-key-change-in-production",
    "CHANGE_ME",
    "CHANGE_ME_generate_with_secrets_token_urlsafe",
}


class Settings(BaseSettings):
    """Application Settings loaded from environment variables"""
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )
    
    # Platform Database
    platform_db_host: str = Field(default="localhost")
    platform_db_port: int = Field(default=5432)
    platform_db_name: str = Field(default="orbixapi_db")
    platform_db_user: str = Field(default="postgres")
    platform_db_password: str = Field(default="postgres")

    # ─── RLS — separate role for user-scoped queries ──────────────────────
    # When set, get_request_engine() connects as this role (which lacks
    # BYPASSRLS). Falls back to platform_db_user/password when unset, so the
    # behavior is identical to the bypass role until env is flipped.
    # Migration 015 creates the `orbix_app` role and the matching policies.
    platform_db_app_user: str = Field(default="")
    platform_db_app_password: str = Field(default="")

    @property
    def database_url(self) -> str:
        """Build PostgreSQL connection URL for the bypass (owner) role."""
        return (
            f"postgresql://{self.platform_db_user}:{self.platform_db_password}"
            f"@{self.platform_db_host}:{self.platform_db_port}/{self.platform_db_name}"
        )

    @property
    def request_database_url(self) -> str:
        """
        Connection URL for the per-request (RLS-enforced) role.

        When `platform_db_app_user` is unset, falls back to the bypass role
        — behavior identical to today. The env-flip commit (C) will set the
        new user/password to activate RLS enforcement.
        """
        user = self.platform_db_app_user or self.platform_db_user
        pw   = self.platform_db_app_password or self.platform_db_password
        return (
            f"postgresql://{user}:{pw}"
            f"@{self.platform_db_host}:{self.platform_db_port}/{self.platform_db_name}"
        )
    
    # Security — no defaults. Production boot refuses weak/empty values (see validator below).
    session_secret_key: str = Field(default="")
    db_encryption_key: str = Field(default="")
    db_encryption_salt: str = Field(default="")  # optional; deployment-unique recommended
    
    # Application
    environment: str = Field(default="development")
    debug: bool = Field(default=True)
    app_host: str = Field(default="0.0.0.0")
    app_port: int = Field(default=8000)
    app_name: str = Field(default="OrbixAPI")

    # ── SSRF guard ───────────────────────────────────────────────────────────
    # When False (default), user-supplied DB hosts (POST /connections/add,
    # /connect, test endpoints) that resolve to loopback / RFC1918 / link-local
    # / cloud-metadata IPs are rejected. Self-hosted operators pointing OrbixAPI
    # at an internal DB on the same VPC set ORBIX_ALLOW_PRIVATE_DB_HOSTS=true
    # to opt out. See app/core/ssrf_guard.py for the block-list.
    allow_private_db_hosts: bool = Field(default=False, validation_alias="ORBIX_ALLOW_PRIVATE_DB_HOSTS")

    # CORS
    allowed_origins: str = Field(default="http://localhost:8000")
    
    @property
    def allowed_origins_list(self) -> List[str]:
        """Parse comma-separated origins"""
        return [origin.strip() for origin in self.allowed_origins.split(",")]
    
    # Public base URL — used to build links in transactional emails.
    app_url: str = Field(default="http://localhost:8000")

    # Email (Resend.com — https://resend.com/api-keys)
    resend_api_key: str = Field(default="")
    from_email: str = Field(default="noreply@mail.orbixapi.com")  # all transactional emails
    from_email_info: str = Field(default="info@mail.orbixapi.com") # reserved for future use

    # Demo Database (optional — leave blank to disable auto-connect on signup)
    demo_db_host: str = Field(default="")
    demo_db_port: int = Field(default=5432)
    demo_db_name: str = Field(default="railway")
    demo_db_user: str = Field(default="")
    demo_db_password: str = Field(default="")

    # ─── Redis (snapshot cache for scheduled queries) ────────────────────────
    # Railway injects REDIS_URL automatically when a Redis service is
    # attached. REDIS_PRIVATE_URL is the internal network variant — faster
    # for app-to-Redis hops inside the same Railway project. Local dev
    # falls back to localhost.
    #
    # When Redis is unreachable the app keeps serving from the live DB
    # (no caching) — see app/core/redis_client.py graceful-degrade path.
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        validation_alias="REDIS_URL",
    )

    # Rate Limiting
    rate_limit_login: str = Field(default="5/minute")
    rate_limit_signup: str = Field(default="3/minute")
    rate_limit_api_default: str = Field(default="100/minute")
    
    # Database Pool
    db_pool_size: int = Field(default=10)
    db_max_overflow: int = Field(default=20)
    db_pool_timeout: int = Field(default=30)
    db_pool_recycle: int = Field(default=3600)

    # Hard ceiling on one query against a USER's database, in seconds. Each
    # driver turns this into its dialect's own statement timeout, applied by
    # the database server, so a slow query is cancelled rather than holding a
    # worker. 0 disables it (the pre-2026-12-18 behaviour).
    query_timeout_seconds: int = Field(default=30)
    
    # Logging
    log_level: str = Field(default="INFO")
    log_to_file: bool = Field(default=False)
    log_file: str = Field(default="logs/app.log")

    # Error Monitoring (Sentry — optional; init is a no-op when DSN is empty)
    sentry_dsn: str = Field(default="")
    sentry_traces_sample_rate: float = Field(default=0.0)
    
    @field_validator("demo_db_port", mode="before")
    @classmethod
    def blank_port_means_default(cls, v):
        """
        `.env.example` ships DEMO_DB_PORT= blank, because the demo database is
        optional and the file tells you to blank it out to disable the feature.
        An empty string in .env overrides the default and fails int parsing, so
        the documented quickstart would not boot at all. Treat blank as unset.
        """
        return 5432 if v == "" else v

    @field_validator("environment")
    @classmethod
    def validate_environment(cls, v: str) -> str:
        allowed = ["development", "staging", "production"]
        if v.lower() not in allowed:
            raise ValueError(f"Environment must be one of {allowed}")
        return v.lower()
    
    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        allowed = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        if v.upper() not in allowed:
            raise ValueError(f"Log level must be one of {allowed}")
        return v.upper()

    def is_production(self) -> bool:
        """Check if running in production"""
        return self.environment == "production"

    def is_development(self) -> bool:
        """Check if running in development"""
        return self.environment == "development"

    @model_validator(mode="after")
    def _reject_weak_secrets_in_production(self) -> "Settings":
        """
        Hard fail on boot in production if secrets are missing or match known-weak
        defaults. In development we warn (stdout) but allow the app to run.
        """
        offenders: list[str] = []
        if self.session_secret_key in _WEAK_SECRET_VALUES or len(self.session_secret_key) < 32:
            offenders.append("SESSION_SECRET_KEY")
        if self.db_encryption_key in _WEAK_SECRET_VALUES or len(self.db_encryption_key) < 32:
            offenders.append("DB_ENCRYPTION_KEY")
        if not self.db_encryption_salt:
            offenders.append("DB_ENCRYPTION_SALT")

        if not offenders:
            return self

        message = (
            f"Insecure/missing secrets: {', '.join(offenders)}. "
            "Generate with: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
        )
        if self.environment == "production":
            raise ValueError(message)
        print(f"[config] WARNING — {message}")
        return self


# Global settings instance
settings = Settings()


def get_settings() -> Settings:
    """Get application settings"""
    return settings