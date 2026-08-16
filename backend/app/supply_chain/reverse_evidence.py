"""Reverse triangulation: corroborate a supply-chain edge from the seller's filing.

US disclosure rules are asymmetric. A company must disclose customers that
account for 10% or more of its revenue (ASC 280, Reg S-K Item 101), but has no
matching duty to name its suppliers. So an edge that the buyer's filings only
imply can often be confirmed from the *seller's* own annual report — provided
the seller is a US filer and names the customer rather than writing
"Customer A".

This module is deterministic on purpose: concentration language is highly
formulaic, and a regex pass that errs toward silence keeps false corroboration
near zero. Recall is bounded by naming practice, which is reported honestly as
``no_disclosure`` rather than guessed at.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol

MAX_EXCERPT_CHARS = 600

_LEGAL_SUFFIXES = (
    "incorporated",
    "corporation",
    "company",
    "limited",
    "holdings",
    "group",
    "inc",
    "corp",
    "co",
    "ltd",
    "llc",
    "plc",
    "nv",
    "sa",
    "ag",
)

# A concentration sentence needs one of these cues *and* a percentage.
_CUES = (
    r"accounted\s+for",
    r"represented",
    r"comprised",
    r"largest\s+customer",
    r"major\s+customers?",
    r"significant\s+customers?",
    r"concentration\s+of\s+(?:credit\s+)?risk",
)
_CUE = re.compile("|".join(_CUES), re.IGNORECASE)
_CUSTOMER_CONTEXT = re.compile(
    r"customer|client|sales\s+to|revenues?\s+from|net\s+sales",
    re.IGNORECASE,
)
_PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:%|percent)", re.IGNORECASE)
# "Customer A", "one customer", "a single customer" — disclosed but unnamed.
_ANONYMOUS = re.compile(
    r"\b(?:customer|client)\s+[A-Z]\b|\b(?:one|two|three|a\s+single|certain)\s+"
    r"(?:customer|client)",
    re.IGNORECASE,
)
# Sentence boundary that tolerates the abbreviations dense in filings.
_ABBREVIATIONS = (
    "inc",
    "corp",
    "co",
    "ltd",
    "llc",
    "plc",
    "no",
    "u.s",
    "u.k",
    "approx",
    "dept",
    "est",
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.;])\s+(?=[A-Z(])")


class FilingSectionLike(Protocol):
    heading: str
    source_anchor: str
    text: str


@dataclass(frozen=True, slots=True)
class ConcentrationDisclosure:
    """One customer-concentration statement found in a seller's filing."""

    excerpt: str
    heading: str
    source_anchor: str
    percent: Decimal | None
    named_buyer: bool


def buyer_aliases(labels: list[str], symbol: str | None = None) -> tuple[str, ...]:
    """Name variants to look for, longest first so the fullest match wins."""
    aliases: set[str] = set()
    for label in labels:
        normalized = _collapse(label)
        if not normalized:
            continue
        aliases.add(normalized)
        stripped = _strip_legal_suffix(normalized)
        # A one-word remainder like "Apple" is a useful alias; "The" is not.
        if len(stripped) >= 3 and stripped.lower() not in {"the", "and"}:
            aliases.add(stripped)
    if symbol:
        cleaned = _collapse(symbol)
        if len(cleaned) >= 2:
            aliases.add(cleaned.upper())
    return tuple(sorted(aliases, key=len, reverse=True))


def extract_customer_concentration(
    sections: list[FilingSectionLike],
    aliases: tuple[str, ...],
) -> ConcentrationDisclosure | None:
    """Best concentration disclosure naming one of ``aliases``, else ``None``.

    Only named matches are returned: an anonymous "one customer accounted for
    25%" cannot tie the disclosure to a specific counterparty, so it is not
    evidence for this edge.
    """
    if not aliases:
        return None
    best: ConcentrationDisclosure | None = None
    for section in sections:
        for sentence in _sentences(section.text):
            if not _is_concentration_sentence(sentence):
                continue
            if not _mentions_alias(sentence, aliases):
                continue
            disclosure = ConcentrationDisclosure(
                excerpt=_excerpt(sentence),
                heading=section.heading,
                source_anchor=section.source_anchor,
                percent=_percent(sentence),
                named_buyer=True,
            )
            if _outranks(disclosure, best):
                best = disclosure
    return best


def _is_concentration_sentence(sentence: str) -> bool:
    return bool(
        _CUE.search(sentence)
        and _CUSTOMER_CONTEXT.search(sentence)
        and _PERCENT.search(sentence)
    )


def _mentions_alias(sentence: str, aliases: tuple[str, ...]) -> bool:
    for alias in aliases:
        pattern = re.compile(rf"(?<![\w]){re.escape(alias)}(?![\w])", re.IGNORECASE)
        if pattern.search(sentence):
            return True
    return False


def _outranks(
    candidate: ConcentrationDisclosure,
    incumbent: ConcentrationDisclosure | None,
) -> bool:
    if incumbent is None:
        return True
    return (candidate.percent or Decimal(0)) > (incumbent.percent or Decimal(0))


def _percent(sentence: str) -> Decimal | None:
    values: list[Decimal] = []
    for match in _PERCENT.finditer(sentence):
        try:
            values.append(Decimal(match.group(1)))
        except InvalidOperation:
            continue
    return max(values) if values else None


def _sentences(text: str) -> list[str]:
    collapsed = _collapse(text)
    if not collapsed:
        return []
    parts: list[str] = []
    for candidate in _SENTENCE_SPLIT.split(collapsed):
        if parts and _ends_with_abbreviation(parts[-1]):
            parts[-1] = f"{parts[-1]} {candidate}"
            continue
        parts.append(candidate)
    return [part for part in parts if part]


def _ends_with_abbreviation(sentence: str) -> bool:
    tail = sentence.rstrip().rstrip(".").split()
    if not tail:
        return False
    return tail[-1].lower().strip("(),") in _ABBREVIATIONS


def _excerpt(sentence: str) -> str:
    if len(sentence) <= MAX_EXCERPT_CHARS:
        return sentence
    return f"{sentence[: MAX_EXCERPT_CHARS - 1].rstrip()}…"


def _strip_legal_suffix(name: str) -> str:
    parts = name.replace(",", " ").split()
    while parts and parts[-1].lower().strip(".") in _LEGAL_SUFFIXES:
        parts.pop()
    return " ".join(parts)


def _collapse(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()

# Direction of trade per relationship type: which endpoint sells, and therefore
# whose filing must disclose the other as a customer.
_SELLER_IS_SOURCE = frozenset(
    {
        "supplies",
        "manufactures_for",
        "component_of",
        "sells_to",
        "licenses_to",
        "platform_for",
    }
)
# A distributor buys from the manufacturer it distributes for, so the trade
# direction is inverted relative to the edge.
_SELLER_IS_TARGET = frozenset({"distributes_for"})


def trade_direction(relationship_type: str) -> tuple[str, str] | None:
    """Return ``("source", "target")`` naming the seller then the buyer.

    ``None`` for relationships that cannot be corroborated this way — notably
    ``serves_market``, whose target is a market rather than a filer.
    """
    if relationship_type in _SELLER_IS_SOURCE:
        return "source", "target"
    if relationship_type in _SELLER_IS_TARGET:
        return "target", "source"
    return None
