from __future__ import annotations

from pathlib import Path

from unifood.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_settings_define_distinct_runtime_and_migration_urls() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unifood_app:test@localhost:5432/unifood",
        migration_database_url="postgresql+psycopg://unifood_migrator:test@localhost:5432/unifood",
    )
    assert "unifood_app" in settings.database_url
    assert "unifood_migrator" in settings.migration_database_url
    assert settings.database_url != settings.migration_database_url


def test_compose_runs_migrations_separately_from_api_runtime() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "  migrate:" in compose
    assert "service_completed_successfully" in compose
    assert "UNIFOOD_MIGRATION_DATABASE_URL" in compose
    assert "alembic upgrade head" not in dockerfile


def test_runtime_database_role_has_no_schema_create_privilege() -> None:
    role_sql = (ROOT / "db" / "init" / "01-runtime-role.sql").read_text(encoding="utf-8")
    assert "NOSUPERUSER" in role_sql
    assert "NOBYPASSRLS" in role_sql
    assert "NOCREATEROLE" in role_sql
    assert "GRANT CREATE, USAGE ON SCHEMA public TO unifood_app" not in role_sql


def test_only_migration_role_can_assume_legacy_runtime_owner() -> None:
    role_sql = (ROOT / "db" / "init" / "01-runtime-role.sql").read_text(encoding="utf-8")
    assert "GRANT unifood_app TO unifood_migrator WITH INHERIT TRUE, SET TRUE" in role_sql
    assert "GRANT unifood_migrator TO unifood_app" not in role_sql


def test_postgres_init_respects_configured_database_name() -> None:
    role_sql = (ROOT / "db" / "init" / "01-runtime-role.sql").read_text(encoding="utf-8")
    assert "\\getenv database_name POSTGRES_DB" in role_sql
    assert "ON DATABASE %I TO unifood_migrator" in role_sql
    assert "ON DATABASE unifood TO unifood_app" not in role_sql


def test_compose_database_urls_follow_postgres_db() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "postgres:5432/${POSTGRES_DB:-unifood}" in compose
