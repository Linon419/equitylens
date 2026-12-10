from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import pytest
from sqlmodel import select

from app.chat.rag.indexing import FilingIndexService, LangChainEmbeddingProvider
from app.core.errors import DomainError
from app.models.chat_model import FilingChunk
from app.models.research_model import Filing, FilingSection
from tests.chat.test_chunker import WhitespaceCodec, token_text

NOW = datetime(2026, 7, 15, 10, tzinfo=UTC)


@dataclass
class FakeEmbeddingProvider:
    model_id: str = "text-embedding-3-small"
    dimensions: int = 1_536
    batches: list[list[str]] = field(default_factory=list)
    returned_dimensions: int | None = None

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.batches.append(texts)
        dimensions = self.returned_dimensions or self.dimensions
        return [[float(index + 1)] * dimensions for index, _text in enumerate(texts)]

    async def embed_query(self, text: str) -> list[float]:
        return [1.0] * self.dimensions


@dataclass
class RecordingLangChainEmbeddings:
    document_calls: list[tuple[list[str], dict]] = field(default_factory=list)
    query_calls: list[tuple[str, dict]] = field(default_factory=list)

    async def aembed_documents(self, texts: list[str], **kwargs) -> list[list[float]]:
        self.document_calls.append((texts, kwargs))
        return [[0.1] * 2_048 for _text in texts]

    async def aembed_query(self, text: str, **kwargs) -> list[float]:
        self.query_calls.append((text, kwargs))
        return [0.1] * 2_048


@pytest.mark.asyncio
async def test_nvidia_embedding_provider_marks_passages_and_queries() -> None:
    model = RecordingLangChainEmbeddings()
    provider = LangChainEmbeddingProvider(
        model,
        model_id="nvidia/nemotron-3-embed-1b",
        dimensions=2_048,
    )

    await provider.embed_documents(["filing passage"])
    await provider.embed_query("revenue query")

    assert model.document_calls == [
        (
            ["filing passage"],
            {"extra_body": {"input_type": "passage", "truncate": "END"}},
        )
    ]
    assert model.query_calls == [
        (
            "revenue query",
            {"extra_body": {"input_type": "query", "truncate": "END"}},
        )
    ]


def add_filing(
    session,
    *,
    accession: str,
    filed_at: date,
    sections: list[tuple[str, str]],
    form: str = "10-K",
) -> Filing:
    filing = Filing(
        company_id=1,
        accession_number=accession,
        form=form,
        fiscal_period="FY2025",
        filed_at=filed_at,
        report_date=filed_at,
        primary_document="aapl.htm",
        source_url=f"https://www.sec.gov/{accession}",
    )
    session.add(filing)
    session.flush()
    for ordinal, (heading, text) in enumerate(sections):
        session.add(
            FilingSection(
                filing_id=filing.id,
                heading=heading,
                source_anchor=f"section-{ordinal}",
                ordinal=ordinal,
                text=text,
            )
        )
    session.commit()
    return filing


def service(session, embeddings: FakeEmbeddingProvider) -> FilingIndexService:
    return FilingIndexService(
        session,
        embeddings,
        token_codec=WhitespaceCodec(),
        chunk_schema_version="filing-chunk.v1",
        target_tokens=10,
        overlap_tokens=2,
        minimum_final_tokens=3,
        now=NOW,
    )


@pytest.mark.asyncio
async def test_indexing_is_idempotent_and_uses_latest_10k(chat_session) -> None:
    add_filing(
        chat_session,
        accession="0000320193-24-000001",
        filed_at=date(2024, 9, 28),
        sections=[("Old business", token_text(12))],
    )
    latest = add_filing(
        chat_session,
        accession="0000320193-25-000001",
        filed_at=date(2025, 9, 27),
        sections=[
            ("Business", token_text(18)),
            ("Risk factors", token_text(7)),
        ],
    )
    embeddings = FakeEmbeddingProvider()
    indexer = service(chat_session, embeddings)

    first = await indexer.index_latest(company_id=1)
    first_rows = list(
        chat_session.exec(
            select(FilingChunk)
            .where(FilingChunk.filing_id == latest.id)
            .order_by(FilingChunk.section_id, FilingChunk.ordinal)
        ).all()
    )
    first_ids = [row.id for row in first_rows]
    second = await indexer.index_latest(company_id=1)
    second_ids = [
        row.id
        for row in chat_session.exec(
            select(FilingChunk)
            .where(FilingChunk.filing_id == latest.id)
            .order_by(FilingChunk.section_id, FilingChunk.ordinal)
        ).all()
    ]

    assert first.filing_id == latest.id
    assert first.indexed_sections == 2
    assert first.reused_sections == 0
    assert first.chunk_count == 3
    assert second.indexed_sections == 0
    assert second.reused_sections == 2
    assert second_ids == first_ids
    assert len(embeddings.batches) == 1
    assert all(row.embedding_model == embeddings.model_id for row in first_rows)


@pytest.mark.asyncio
async def test_indexing_uses_a_newer_20_f(chat_session) -> None:
    add_filing(
        chat_session,
        accession="0001577552-25-000001",
        filed_at=date(2025, 6, 26),
        sections=[("Older annual report", token_text(8))],
    )
    latest = add_filing(
        chat_session,
        accession="0001577552-26-000001",
        filed_at=date(2026, 5, 20),
        form="20-F",
        sections=[("Item 4. Information on the Company", token_text(12))],
    )

    result = await service(chat_session, FakeEmbeddingProvider()).index_latest(
        company_id=1,
    )

    assert result.filing_id == latest.id


@pytest.mark.asyncio
async def test_indexing_batches_annual_and_incremental_filings(chat_session) -> None:
    annual = add_filing(
        chat_session,
        accession="0000320193-25-000001",
        filed_at=date(2025, 10, 31),
        sections=[("Business", token_text(8))],
    )
    quarterly = add_filing(
        chat_session,
        accession="0000320193-26-000002",
        filed_at=date(2026, 5, 1),
        form="10-Q",
        sections=[("Management discussion", token_text(8))],
    )
    current = add_filing(
        chat_session,
        accession="0000320193-26-000003",
        filed_at=date(2026, 5, 10),
        form="8-K",
        sections=[("Earnings release", token_text(8))],
    )
    embeddings = FakeEmbeddingProvider()

    result = await service(chat_session, embeddings).index_latest(company_id=1)
    rows = list(chat_session.exec(select(FilingChunk)).all())

    assert result.filing_id == annual.id
    assert result.indexed_sections == 3
    assert {row.filing_id for row in rows} == {annual.id, quarterly.id, current.id}
    assert len(embeddings.batches) == 1


@pytest.mark.asyncio
async def test_changed_section_replaces_only_its_versioned_chunks(chat_session) -> None:
    filing = add_filing(
        chat_session,
        accession="0000320193-25-000001",
        filed_at=date(2025, 9, 27),
        sections=[("Business", token_text(18)), ("Risk factors", token_text(7))],
    )
    embeddings = FakeEmbeddingProvider()
    indexer = service(chat_session, embeddings)
    await indexer.index_latest(company_id=1)
    rows = list(
        chat_session.exec(
            select(FilingChunk)
            .where(FilingChunk.filing_id == filing.id)
            .order_by(FilingChunk.section_id, FilingChunk.ordinal)
        ).all()
    )
    stable_section_id = chat_session.exec(
        select(FilingSection.id).where(FilingSection.heading == "Risk factors")
    ).one()
    stable_ids = [row.id for row in rows if row.section_id == stable_section_id]
    changed_section = chat_session.exec(
        select(FilingSection).where(FilingSection.heading == "Business")
    ).one()
    changed_section.text = token_text(25)
    chat_session.add(changed_section)
    chat_session.commit()

    result = await indexer.index_latest(company_id=1)
    current = list(
        chat_session.exec(
            select(FilingChunk).where(FilingChunk.filing_id == filing.id)
        ).all()
    )

    assert result.indexed_sections == 1
    assert result.reused_sections == 1
    current_stable_ids = [
        row.id for row in current if row.section_id == stable_section_id
    ]
    assert current_stable_ids == stable_ids
    assert len(embeddings.batches) == 2


@pytest.mark.asyncio
async def test_invalid_embedding_batch_keeps_previous_chunks(chat_session) -> None:
    filing = add_filing(
        chat_session,
        accession="0000320193-25-000001",
        filed_at=date(2025, 9, 27),
        sections=[("Business", token_text(18))],
    )
    embeddings = FakeEmbeddingProvider()
    indexer = service(chat_session, embeddings)
    await indexer.index_latest(company_id=1)
    original_ids = [
        row.id
        for row in chat_session.exec(
            select(FilingChunk).where(FilingChunk.filing_id == filing.id)
        ).all()
    ]
    section = chat_session.exec(select(FilingSection)).one()
    section.text = token_text(25)
    chat_session.add(section)
    chat_session.commit()
    embeddings.returned_dimensions = 10

    with pytest.raises(ValueError, match="embedding dimensions"):
        await indexer.index_latest(company_id=1)
    current_ids = [
        row.id
        for row in chat_session.exec(
            select(FilingChunk).where(FilingChunk.filing_id == filing.id)
        ).all()
    ]

    assert current_ids == original_ids


@pytest.mark.asyncio
async def test_indexing_requires_latest_filing_sections(chat_session) -> None:
    embeddings = FakeEmbeddingProvider()
    indexer = service(chat_session, embeddings)

    with pytest.raises(DomainError) as missing_filing:
        await indexer.index_latest(company_id=1)
    assert missing_filing.value.code == "FILING_NOT_FOUND"

    add_filing(
        chat_session,
        accession="0000320193-25-000001",
        filed_at=date(2025, 9, 27),
        sections=[],
    )
    with pytest.raises(DomainError) as missing_sections:
        await indexer.index_latest(company_id=1)
    assert missing_sections.value.code == "CHAT_FILING_SECTIONS_MISSING"
