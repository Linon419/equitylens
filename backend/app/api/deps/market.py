from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import Depends

from app.core.config import MarketDataProviderName, settings
from app.filings.sec_client import SecClient
from app.market_data.synthetic import SyntheticMarketDataProvider
from app.market_data.yahoo import YahooMarketDataProvider
from app.providers.market import MarketDataProvider
from app.providers.sec import SecDataProvider


def get_market_data_provider() -> MarketDataProvider:
    if settings.MARKET_DATA_PROVIDER == MarketDataProviderName.SYNTHETIC:
        return SyntheticMarketDataProvider()
    return YahooMarketDataProvider()


async def get_sec_data_provider() -> AsyncIterator[SecDataProvider]:
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        yield SecClient(
            client=client,
            user_agent=settings.SEC_USER_AGENT,
            max_filing_bytes=settings.MAX_FILING_BYTES,
        )


MarketDataProviderDep = Annotated[
    MarketDataProvider,
    Depends(get_market_data_provider),
]
SecDataProviderDep = Annotated[SecDataProvider, Depends(get_sec_data_provider)]
