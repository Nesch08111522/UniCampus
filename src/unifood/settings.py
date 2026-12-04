from __future__ import annotations

from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="UNIFOOD_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    env: Literal["development", "test", "production"] = "development"
    secret_key: SecretStr = SecretStr("replace-with-a-random-secret-before-use")
    database_url: str = (
        "postgresql+psycopg://unifood_app:local-app-change-me@127.0.0.1:5432/unifood"
    )
    migration_database_url: str = (
        "postgresql+psycopg://unifood_migrator:local-migration-change-me@127.0.0.1:5432/unifood"
    )
    cookie_secure: bool = False
    session_hours: int = 8
    demo_seed: bool = False

    @model_validator(mode="after")
    def validate_runtime_secrets(self) -> Settings:
        secret = self.secret_key.get_secret_value()
        if self.env == "production":
            if len(secret) < 32 or secret == "replace-with-a-random-secret-before-use":
                raise ValueError("UNIFOOD_SECRET_KEY debe ser una clave aleatoria de 32+ caracteres.")
            if not self.cookie_secure:
                raise ValueError("UNIFOOD_COOKIE_SECURE debe ser true en producción.")
        if self.session_hours < 1 or self.session_hours > 24:
            raise ValueError("UNIFOOD_SESSION_HOURS debe estar entre 1 y 24.")
        if not self.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("UNIFOOD_DATABASE_URL debe usar PostgreSQL con psycopg 3.")
        if not self.migration_database_url.startswith("postgresql+psycopg://"):
            raise ValueError("UNIFOOD_MIGRATION_DATABASE_URL debe usar PostgreSQL con psycopg 3.")
        return self


settings = Settings()
