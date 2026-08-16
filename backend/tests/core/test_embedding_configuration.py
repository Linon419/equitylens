import pytest
from pydantic import ValidationError

from app.core.config import Settings

BASE = {
    "SECRET_KEY_ACCESS_API": "x" * 32,
    "DATABASE_URL": "postgresql://app:app@localhost:5432/equitylens",
    "OPENAI_API_KEY": "openai-key",
    "OPENAI_ORGANIZATION": "openai-organization",
    "FIRST_SUPERUSER": "admin@example.com",
    "FIRST_SUPERUSER_PASSWORD": "test-password",
    "GOOGLE_CLIENT_ID": "test-google-client-id",
    "FRONTEND_URL": "http://localhost:3000",
    "SEC_USER_AGENT": "EquityLens test admin@example.com",
    "GUEST_SIGNING_SECRET": "g" * 32,
    "QUOTA_HASH_SECRET": "q" * 32,
    "INTERNAL_JOB_SECRET": "i" * 32,
    "REDIS_URL": "redis://localhost:6379/0",
    "S3_ENDPOINT_URL": "http://localhost:9000",
    "S3_BUCKET": "filings",
    "S3_ACCESS_KEY_ID": "test-access-key",
    "S3_SECRET_ACCESS_KEY": "test-secret-key",
    "DEPLOYMENT_TARGET": "docker",
    "OBJECT_STORAGE_PROVIDER": "s3",
    "JOB_BACKEND": "rq",
    "DOCUMENT_PARSER": "local",
}


def build_settings(**overrides: object) -> Settings:
    values = {**BASE, **overrides}
    return Settings(_env_file=None, **values)


def test_embedding_settings_fall_back_to_openai() -> None:
    settings = build_settings(OPENAI_BASE_URL="https://openai.example/v1/")

    assert settings.CHAT_EMBEDDING_API_KEY_VALUE == "openai-key"
    assert settings.CHAT_EMBEDDING_BASE_URL_VALUE == "https://openai.example/v1"
    assert (
        settings.CHAT_EMBEDDING_ORGANIZATION_VALUE == "openai-organization"
    )


def test_embedding_settings_override_openai_independently() -> None:
    settings = build_settings(
        OPENAI_BASE_URL="https://openai.example/v1",
        CHAT_EMBEDDING_API_KEY="embedding-key",
        CHAT_EMBEDDING_BASE_URL="https://embedding.example/v1/",
        CHAT_EMBEDDING_ORGANIZATION="embedding-organization",
    )

    assert settings.CHAT_EMBEDDING_API_KEY_VALUE == "embedding-key"
    assert settings.CHAT_EMBEDDING_BASE_URL_VALUE == "https://embedding.example/v1"
    assert (
        settings.CHAT_EMBEDDING_ORGANIZATION_VALUE == "embedding-organization"
    )


def test_blank_embedding_settings_use_openai_fallback() -> None:
    settings = build_settings(
        OPENAI_BASE_URL="https://openai.example/v1",
        CHAT_EMBEDDING_API_KEY="",
        CHAT_EMBEDDING_BASE_URL="",
        CHAT_EMBEDDING_ORGANIZATION="",
    )

    assert settings.CHAT_EMBEDDING_API_KEY is None
    assert settings.CHAT_EMBEDDING_BASE_URL is None
    assert settings.CHAT_EMBEDDING_ORGANIZATION is None
    assert settings.CHAT_EMBEDDING_API_KEY_VALUE == "openai-key"
    assert settings.CHAT_EMBEDDING_BASE_URL_VALUE == "https://openai.example/v1"
    assert (
        settings.CHAT_EMBEDDING_ORGANIZATION_VALUE == "openai-organization"
    )


@pytest.mark.parametrize(
    "value",
    ["embedding.example/v1", "ftp://embedding.example/v1", "https://user:pass@embedding.example/v1"],
)
def test_embedding_base_url_requires_absolute_http_urls(value: str) -> None:
    with pytest.raises(ValidationError, match="CHAT_EMBEDDING_BASE_URL"):
        build_settings(CHAT_EMBEDDING_BASE_URL=value)
