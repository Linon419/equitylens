import asyncio
from copy import deepcopy
from datetime import UTC, datetime

import httpx
import pytest
from sqlmodel import Session, select

from app.core.errors import DomainError
from app.filings.mapper import latest_10k
from app.filings.sec_client import SecClient
from app.filings.service import (
    download_latest_10k,
    download_latest_annual_filing,
    download_latest_filing_evidence,
)
from app.models.company_model import Company
from app.models.research_model import FilingArtifact, FilingSection
from app.providers.sec import FilingContent


class FilingProvider:
    def __init__(
        self,
        submissions: dict,
        body: bytes,
        content_type: str = "text/html; charset=utf-8",
    ) -> None:
        self.submissions = submissions
        self.body = body
        self.content_type = content_type
        self.download_calls = 0

    async def get_submissions(self, cik: str) -> dict:
        return self.submissions

    async def download_filing(self, filing) -> FilingContent:
        self.download_calls += 1
        return FilingContent(
            body=self.body,
            content_type=self.content_type,
            source_url=filing.source_url,
        )


@pytest.mark.asyncio
async def test_download_latest_10k_persists_and_reuses_artifact(
    filing_session: Session,
    filing_company: Company,
    submissions: dict,
    filing_html: bytes,
) -> None:
    provider = FilingProvider(submissions, filing_html)
    now = datetime(2026, 7, 13, 12, tzinfo=UTC)

    first = await download_latest_10k(
        filing_session,
        filing_company,
        provider,
        now=now,
    )
    second = await download_latest_10k(
        filing_session,
        filing_company,
        provider,
        now=now,
    )

    assert first.filing.id == second.filing.id
    assert first.artifact.sha256 == first.filing.content_hash
    assert provider.download_calls == 1
    assert len(filing_session.exec(select(FilingArtifact)).all()) == 1
    assert len(filing_session.exec(select(FilingSection)).all()) == 3


@pytest.mark.asyncio
async def test_download_latest_10k_rejects_non_html_content(
    filing_session: Session,
    filing_company: Company,
    submissions: dict,
) -> None:
    provider = FilingProvider(
        submissions,
        b"%PDF-1.7",
        content_type="application/pdf",
    )

    with pytest.raises(DomainError) as error:
        await download_latest_10k(
            filing_session,
            filing_company,
            provider,
        )

    assert error.value.code == "FILING_CONTENT_INVALID"


@pytest.mark.asyncio
async def test_download_latest_annual_filing_persists_20_f(
    filing_session: Session,
    filing_company: Company,
    submissions: dict,
    filing_html: bytes,
) -> None:
    foreign_issuer = deepcopy(submissions)
    recent = foreign_issuer["filings"]["recent"]
    latest_index = recent["accessionNumber"].index("0000320193-25-000079")
    recent["form"][latest_index] = "20-F"
    provider = FilingProvider(foreign_issuer, filing_html)

    stored = await download_latest_annual_filing(
        filing_session,
        filing_company,
        provider,
    )

    assert stored.filing.form == "20-F"
    assert stored.sections


def test_fixture_reference_is_current(submissions: dict) -> None:
    assert latest_10k("0000320193", submissions).report_date == "2025-09-27"


@pytest.mark.asyncio
async def test_sec_client_streams_with_size_limit(submissions: dict) -> None:
    filing = latest_10k("0000320193", submissions)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["user-agent"] == "EquityLens test admin@example.com"
        return httpx.Response(
            200,
            content=b"x" * 101,
            headers={"content-type": "text/html"},
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sec = SecClient(
            client,
            "EquityLens test admin@example.com",
            max_filing_bytes=100,
        )
        with pytest.raises(DomainError) as error:
            await sec.download_filing(filing)

    assert error.value.code == "FILING_TOO_LARGE"


@pytest.mark.asyncio
async def test_sec_client_official_download_uses_run_specific_limit(
    submissions: dict,
) -> None:
    filing = latest_10k("0000320193", submissions)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x" * 51,
            headers={"content-type": "text/html"},
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sec = SecClient(
            client,
            "EquityLens test admin@example.com",
            max_filing_bytes=100,
        )
        with pytest.raises(DomainError) as error:
            await sec.download_official_filing(filing, max_bytes=50)

    assert error.value.code == "FILING_TOO_LARGE"


@pytest.mark.asyncio
async def test_sec_client_downloads_earnings_release_exhibit() -> None:
    filing = latest_10k(
        "0000320193",
        {
            "filings": {
                "recent": {
                    "accessionNumber": ["0000320193-26-000001"],
                    "filingDate": ["2026-01-30"],
                    "reportDate": ["2026-01-30"],
                    "form": ["10-K"],
                    "primaryDocument": ["primary.htm"],
                }
            }
        },
    )
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("-index.html"):
            return httpx.Response(
                200,
                content=b"""
                <table class="tableFile"><tr>
                  <td>2</td><td>Press release</td>
                  <td><a href="ex99-1.htm">ex99-1.htm</a></td>
                  <td>EX-99.1</td>
                </tr></table>
                """,
                headers={"content-type": "text/html"},
                request=request,
            )
        return httpx.Response(
            200,
            content=b"<html><p>Quarterly earnings release</p></html>",
            headers={"content-type": "text/html"},
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        content = await SecClient(
            client,
            "EquityLens test admin@example.com",
        ).download_earnings_release(filing, max_bytes=1_000_000)

    assert requests[-1].url.path.endswith("/ex99-1.htm")
    assert b"Quarterly earnings release" in content.body


class EvidenceFilingProvider(FilingProvider):
    async def download_earnings_release(self, filing, *, max_bytes: int):
        del max_bytes
        self.download_calls += 1
        return FilingContent(
            body=b"<html><h1>Results</h1><p>Revenue grew 15 percent.</p></html>",
            content_type="text/html",
            source_url=filing.source_url.rsplit("/", 1)[0] + "/ex99-1.htm",
        )


class ConcurrentEvidenceFilingProvider(EvidenceFilingProvider):
    def __init__(self, submissions: dict, body: bytes) -> None:
        super().__init__(submissions, body)
        self.active_downloads = 0
        self.max_active_downloads = 0

    async def _track_download(self, callback, filing):
        self.active_downloads += 1
        self.max_active_downloads = max(
            self.max_active_downloads,
            self.active_downloads,
        )
        try:
            await asyncio.sleep(0.01)
            return await callback(filing)
        finally:
            self.active_downloads -= 1

    async def download_filing(self, filing) -> FilingContent:
        return await self._track_download(super().download_filing, filing)

    async def download_earnings_release(
        self,
        filing,
        *,
        max_bytes: int,
    ) -> FilingContent:
        parent_download = super().download_earnings_release
        return await self._track_download(
            lambda item: parent_download(item, max_bytes=max_bytes),
            filing,
        )


@pytest.mark.asyncio
async def test_filing_evidence_persists_annual_quarterly_and_latest_release(
    filing_session: Session,
    filing_company: Company,
) -> None:
    payload = {
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000320193-26-000003",
                    "0000320193-26-000002",
                    "0000320193-25-000001",
                ],
                "filingDate": ["2026-05-01", "2026-04-25", "2025-10-31"],
                "reportDate": ["2026-03-31", "2026-04-25", "2025-09-27"],
                "form": ["10-Q", "8-K", "10-K"],
                "primaryDocument": ["quarter.htm", "current.htm", "annual.htm"],
                "items": ["", "2.02,9.01", ""],
            }
        }
    }
    provider = EvidenceFilingProvider(
        payload,
        b"<html><h1>Item 1. Business</h1><p>Core business.</p></html>",
    )

    stored = await download_latest_filing_evidence(
        filing_session,
        filing_company,
        provider,
    )

    assert [item.filing.form for item in stored] == ["10-K", "8-K", "10-Q"]
    release = next(item for item in stored if item.filing.form == "8-K")
    assert release.filing.primary_document == "ex99-1.htm"
    assert release.sections[0].heading == "Current report or earnings release"


@pytest.mark.asyncio
async def test_filing_evidence_downloads_missing_filings_concurrently_and_reuses_cache(
    filing_session: Session,
    filing_company: Company,
) -> None:
    payload = {
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000320193-26-000003",
                    "0000320193-26-000002",
                    "0000320193-25-000001",
                ],
                "filingDate": ["2026-05-01", "2026-04-25", "2025-10-31"],
                "reportDate": ["2026-03-31", "2026-04-25", "2025-09-27"],
                "form": ["10-Q", "8-K", "10-K"],
                "primaryDocument": ["quarter.htm", "current.htm", "annual.htm"],
                "items": ["", "2.02,9.01", ""],
            }
        }
    }
    provider = ConcurrentEvidenceFilingProvider(
        payload,
        b"<html><h1>Item 1. Business</h1><p>Core business.</p></html>",
    )

    first = await download_latest_filing_evidence(
        filing_session,
        filing_company,
        provider,
    )
    calls_after_first = provider.download_calls
    second = await download_latest_filing_evidence(
        filing_session,
        filing_company,
        provider,
    )

    assert provider.max_active_downloads > 1
    assert provider.max_active_downloads <= 3
    assert [item.filing.form for item in first] == ["10-K", "8-K", "10-Q"]
    assert [item.filing.accession_number for item in second] == [
        item.filing.accession_number for item in first
    ]
    assert provider.download_calls == calls_after_first
