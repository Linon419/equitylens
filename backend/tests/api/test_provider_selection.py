from unittest.mock import MagicMock

from app.api.deps import chat as chat_deps
from app.api.deps import market as market_deps
from app.core.config import MarketDataProviderName, settings
from app.market_data.synthetic import SyntheticMarketDataProvider


def test_synthetic_profile_selects_local_market_provider(monkeypatch) -> None:
    monkeypatch.setattr(
        settings,
        "MARKET_DATA_PROVIDER",
        MarketDataProviderName.SYNTHETIC,
    )

    provider = market_deps.get_market_data_provider()

    assert isinstance(provider, SyntheticMarketDataProvider)


def test_synthetic_profile_disables_direct_yahoo_chat_collection(monkeypatch) -> None:
    monkeypatch.setattr(
        settings,
        "MARKET_DATA_PROVIDER",
        MarketDataProviderName.SYNTHETIC,
    )

    pipeline = chat_deps.get_chat_evidence_pipeline(
        MagicMock(),
        MagicMock(),
        MagicMock(),
    )

    assert pipeline._market_analysis is None
