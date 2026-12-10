"""Guards against the legacy fastapi-langchain-rag template surface returning.

The template runtime (QA routes with cross-user shared chat history, password
login, PDF ingestion, async engine) was removed in the AI SDK + LangGraph
refactor. These tests keep it removed.
"""

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND_ROOT / "app"

REMOVED_PATHS = [
    "app/api/routes/qa.py",
    "app/api/routes/qa copy.py",
    "app/api/routes/login.py",
    "app/crud/user_crud.py",
    "app/config",
    "app/ingestion",
    "app/utils",
    "app/schemas/auth_schema.py",
    "app/schemas/chat_schema.py",
    "app/schemas/ingestion_schema.py",
    "app/init_db.py",
    "app/core/db.py",
]

FORBIDDEN_IMPORTS = [
    "app.schemas.ingestion_schema",
    "app.schemas.auth_schema",
    "app.crud.user_crud",
    "passlib",
    "app.utils.general_helpers",
    "app.init_db",
    "langchain_core",
    "langchain_openai",
    "langchain_community",
    "langchain.chains",
    "langchain.embeddings",
    "langchain.vectorstores",
    "create_async_engine",
    "ASYNC_DATABASE_URI",
]


def test_legacy_qa_route_is_unmounted() -> None:
    client = TestClient(create_app())

    response = client.post("/api/v1/qa/chat", json={"message": "private question"})

    assert response.status_code == 404


def test_legacy_login_route_is_unmounted() -> None:
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/login/access-token",
        data={"username": "a@example.com", "password": "secret"},
    )

    assert response.status_code == 404


def test_legacy_files_stay_deleted() -> None:
    for relative in REMOVED_PATHS:
        assert not (BACKEND_ROOT / relative).exists(), f"{relative} returned"


def test_app_has_no_forbidden_legacy_imports() -> None:
    offenders: list[str] = []
    for source in APP_ROOT.rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        for token in FORBIDDEN_IMPORTS:
            if token in text:
                offenders.append(f"{source.relative_to(BACKEND_ROOT)}: {token}")
    assert not offenders, f"forbidden legacy references: {offenders}"
