from typing import Any, Protocol

from app.providers.sec import FilingContent, FilingReference


class OfficialSourceDiscoveryProvider(Protocol):
    async def get_submissions(self, cik: str) -> dict[str, Any]: ...

    async def download_official_filing(
        self,
        filing: FilingReference,
        *,
        max_bytes: int,
    ) -> FilingContent: ...
