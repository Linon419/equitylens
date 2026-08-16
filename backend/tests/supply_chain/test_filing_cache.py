import gzip
import hashlib
from datetime import date

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.models.company_model import Company
from app.models.research_model import Filing, FilingSection
from app.supply_chain.artifacts import InMemoryGraphArtifactStore
from app.supply_chain.filing_cache import build_cached_filing_source


@pytest.mark.anyio
async def test_builds_bounded_graph_source_from_parsed_filing_sections() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        company = Company(
            symbol="MU",
            cik="0000723125",
            name="Micron Technology, Inc.",
            exchange="Nasdaq",
        )
        session.add(company)
        session.flush()
        filing = Filing(
            company_id=company.id,
            accession_number="0000723125-25-000028",
            form="10-K",
            fiscal_period="FY2025",
            filed_at=date(2025, 10, 3),
            report_date=date(2025, 8, 28),
            primary_document="mu-20250828.htm",
            source_url=(
                "https://www.sec.gov/Archives/edgar/data/723125/"
                "000072312525000028/mu-20250828.htm"
            ),
            content_hash="a" * 64,
        )
        session.add(filing)
        session.flush()
        session.add_all(
            [
                FilingSection(
                    filing_id=filing.id,
                    heading="Item 1. Business",
                    source_anchor="item-1",
                    ordinal=0,
                    text="supplier evidence " * 20,
                ),
                FilingSection(
                    filing_id=filing.id,
                    heading="Item 1A. Risk Factors",
                    source_anchor="item-1a",
                    ordinal=1,
                    text="customer evidence " * 20,
                ),
            ]
        )
        session.commit()
        store = InMemoryGraphArtifactStore()

        source = await build_cached_filing_source(
            session,
            store,
            company=company,
            max_chars=240,
        )

        assert source is not None
        assert len(source.body_text) <= 240
        assert "Item 1. Business" in source.body_text
        assert "Item 1A. Risk Factors" in source.body_text
        assert source.content_hash == hashlib.sha256(
            source.body_text.encode()
        ).hexdigest()
        compressed = await store.get(artifact_key=source.artifact_key)
        assert gzip.decompress(compressed).decode() == source.body_text
