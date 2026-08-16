from dataclasses import dataclass
from decimal import Decimal

import pytest

from app.supply_chain.reverse_evidence import (
    buyer_aliases,
    extract_customer_concentration,
    trade_direction,
)


@dataclass(frozen=True)
class Section:
    heading: str
    source_anchor: str
    text: str


def risk_section(text: str) -> Section:
    return Section(heading="Item 1A. Risk Factors", source_anchor="item-1a", text=text)


def test_named_customer_concentration_is_extracted() -> None:
    sections = [
        risk_section(
            "We depend on a limited number of customers. Sales to Apple Inc. "
            "represented approximately 22% of our net revenue in fiscal 2025. "
            "The loss of this customer would harm our results."
        )
    ]

    found = extract_customer_concentration(
        sections, buyer_aliases(["Apple Inc."], "AAPL")
    )

    assert found is not None
    assert found.percent == Decimal("22")
    assert found.named_buyer is True
    assert found.source_anchor == "item-1a"
    assert "Apple Inc." in found.excerpt
    # Only the disclosure sentence is quoted, not the whole section.
    assert "limited number of customers" not in found.excerpt


def test_anonymous_disclosure_is_not_treated_as_evidence() -> None:
    sections = [
        risk_section(
            "One customer accounted for 25% of net revenue in fiscal 2025. "
            "We do not disclose the identity of this customer."
        )
    ]

    assert (
        extract_customer_concentration(
            sections, buyer_aliases(["Apple Inc."], "AAPL")
        )
        is None
    )


def test_section_without_concentration_language_yields_nothing() -> None:
    sections = [
        risk_section(
            "Apple Inc. is a well known technology company operating globally. "
            "We compete across many product categories."
        )
    ]

    assert (
        extract_customer_concentration(sections, buyer_aliases(["Apple Inc."]))
        is None
    )


def test_percentage_alone_without_customer_context_is_ignored() -> None:
    sections = [
        risk_section(
            "Research and development expense represented 12% of revenue, and "
            "Apple Inc. remains an important part of the industry."
        )
    ]

    assert (
        extract_customer_concentration(sections, buyer_aliases(["Apple Inc."]))
        is None
    )


def test_highest_percentage_named_disclosure_wins() -> None:
    sections = [
        risk_section(
            "Sales to Apple represented 12% of revenue in fiscal 2024. "
            "Sales to Apple represented 31% of revenue in fiscal 2025."
        )
    ]

    found = extract_customer_concentration(sections, buyer_aliases(["Apple Inc."]))

    assert found is not None
    assert found.percent == Decimal("31")
    assert "fiscal 2025" in found.excerpt


def test_alias_matching_ignores_legal_suffix_and_respects_word_boundary() -> None:
    aliases = buyer_aliases(["Apple Inc."], "AAPL")
    assert "Apple" in aliases
    assert "Apple Inc." in aliases

    unrelated = [
        risk_section(
            "Sales to Applebee's International accounted for 18% of net revenue."
        )
    ]
    assert extract_customer_concentration(unrelated, aliases) is None


def test_symbol_alias_matches_ticker_reference() -> None:
    sections = [
        risk_section(
            "Revenues from NVDA accounted for 15% of consolidated net sales "
            "during the period."
        )
    ]

    found = extract_customer_concentration(
        sections, buyer_aliases(["NVIDIA Corporation"], "NVDA")
    )

    assert found is not None
    assert found.percent == Decimal("15")


def test_abbreviations_do_not_truncate_the_disclosure_sentence() -> None:
    """"Inc." and "U.S." must not be read as sentence ends mid-disclosure."""
    sections = [
        risk_section(
            "Sales to Dell Technologies Inc. U.S. operations accounted for 14% "
            "of net revenue. Our remaining customers are diversified."
        )
    ]

    found = extract_customer_concentration(
        sections, buyer_aliases(["Dell Technologies Inc."])
    )

    assert found is not None
    assert found.excerpt.endswith("14% of net revenue.")
    assert "remaining customers" not in found.excerpt


def test_long_disclosure_excerpt_is_bounded() -> None:
    filler = "and includes many qualifying clauses " * 40
    sections = [
        risk_section(
            f"Sales to Apple Inc. represented 22% of net revenue {filler} in 2025."
        )
    ]

    found = extract_customer_concentration(sections, buyer_aliases(["Apple Inc."]))

    assert found is not None
    assert len(found.excerpt) <= 600


@pytest.mark.parametrize(
    ("relationship", "expected"),
    [
        ("supplies", ("source", "target")),
        ("manufactures_for", ("source", "target")),
        ("component_of", ("source", "target")),
        ("sells_to", ("source", "target")),
        ("licenses_to", ("source", "target")),
        ("platform_for", ("source", "target")),
        ("distributes_for", ("target", "source")),
        ("serves_market", None),
    ],
)
def test_trade_direction_maps_relationship_to_seller_and_buyer(
    relationship, expected
) -> None:
    assert trade_direction(relationship) == expected
