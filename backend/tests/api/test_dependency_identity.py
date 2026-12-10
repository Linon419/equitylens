from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.api import deps
from app.api.deps import auth as auth_deps
from app.api.deps import chat as chat_deps
from app.api.deps import jobs as jobs_deps
from app.chat.schemas import (
    ChatReadiness,
    ContextSelection,
    ReadinessResource,
    StructuredContextPack,
)
from app.main import create_app
from app.models.company_model import Company
from app.quota.service import RequestPrincipal


def test_deps_facade_reexports_exact_defining_callables() -> None:
    assert deps.get_db is auth_deps.get_db
    assert deps.get_job_backend is jobs_deps.get_job_backend
    assert deps.get_chat_context_provider is chat_deps.get_chat_context_provider


def test_dependency_overrides_hit_routes_through_facade() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(symbol="AAPL", cik="0000320193", name="Apple Inc."))
        session.commit()

    def override_db() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    @dataclass
    class RecordingContextProvider:
        calls: list[dict[str, Any]] = field(default_factory=list)

        async def resolve(
            self,
            *,
            company: Company,
            selections: list[ContextSelection],
            locale: str,
        ) -> StructuredContextPack:
            self.calls.append(
                {
                    "symbol": company.symbol,
                    "selections": selections,
                    "locale": locale,
                }
            )
            ready = ReadinessResource(state="ready", action=None)
            return StructuredContextPack(
                items=[],
                evidence=[],
                readiness=ChatReadiness(
                    company_symbol=company.symbol,
                    intelligence=ready,
                    filing_text=ready,
                    filing_index=ready,
                    supply_chain_graph=ready,
                    web_recency=ready,
                ),
                gaps=[],
            )

    provider = RecordingContextProvider()
    app = create_app()
    app.dependency_overrides[deps.get_db] = override_db
    app.dependency_overrides[deps.get_chat_context_provider] = lambda: provider
    app.dependency_overrides[deps.get_agent_principal] = (
        lambda: RequestPrincipal.guest("identity-guest", "127.0.0.1")
    )

    with TestClient(app) as client:
        response = client.get("/api/v1/companies/AAPL/chat-readiness?locale=en-US")

    assert response.status_code == 200
    assert response.json()["company_symbol"] == "AAPL"
    assert provider.calls == [{"symbol": "AAPL", "selections": [], "locale": "en-US"}]
