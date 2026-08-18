import re
from collections.abc import Iterator

from bs4 import BeautifulSoup, NavigableString, Tag

from app.filings.schemas import ParsedSection

ANNUAL_SECTION_PATTERNS = (
    r"^item\s+1[\.:\-\s]+business$",
    r"^item\s+1a[\.:\-\s]+risk factors$",
    r"^d[\.:\-\s]+risk factors$",
    r"^item\s+4[\.:\-\s]+inform\s*ation on the company$",
    r"net sales.*products.*services",
    r"segment information",
    r"major customers?",
    r"supplier concentration",
)
INCREMENTAL_SECTION_PATTERNS = (
    r"^item\s+1[\.:\-\s]+financial statements$",
    r"^item\s+2[\.:\-\s]+management'?s discussion",
    r"^item\s+3[\.:\-\s]+quantitative and qualitative disclosures",
    r"^item\s+4[\.:\-\s]+controls and procedures$",
    r"^item\s+1a[\.:\-\s]+risk factors$",
    r"^item\s+[1-9][\.:\-\s]*\d{2}\b",
)
ANNUAL_COMPILED_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE) for pattern in ANNUAL_SECTION_PATTERNS
)
INCREMENTAL_COMPILED_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE) for pattern in INCREMENTAL_SECTION_PATTERNS
)
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def parse_research_sections(
    html: bytes,
    *,
    form: str | None = None,
    max_section_chars: int = 120_000,
    max_total_chars: int = 300_000,
) -> list[ParsedSection]:
    soup = BeautifulSoup(html, "html.parser")
    _remove_untrusted_nodes(soup)
    patterns = (
        INCREMENTAL_COMPILED_PATTERNS
        if form in {"10-Q", "8-K", "6-K"}
        else ANNUAL_COMPILED_PATTERNS
    )
    headings = [
        tag for tag in soup.find_all(True) if _matches_section(tag, patterns)
    ]
    sections: list[ParsedSection] = []
    total_chars = 0

    for heading in headings:
        if total_chars >= max_total_chars:
            break
        available = min(max_section_chars, max_total_chars - total_chars)
        text = _section_text(heading, patterns)[:available]
        if not text:
            continue
        title = _normalized_text(heading)
        ordinal = len(sections)
        sections.append(
            ParsedSection(
                heading=title,
                source_anchor=_source_anchor(heading, title, ordinal),
                ordinal=ordinal,
                text=text,
            )
        )
        total_chars += len(text)
    if sections or form not in {"10-Q", "8-K", "6-K"}:
        return sections
    text = " ".join(soup.get_text(" ", strip=True).split())[:max_total_chars]
    if not text:
        return []
    return [
        ParsedSection(
            heading=_fallback_heading(form),
            source_anchor=f"{form.lower()}-full-text",
            ordinal=0,
            text=text[:max_section_chars],
        )
    ]


def _remove_untrusted_nodes(soup: BeautifulSoup) -> None:
    for tag in reversed(
        soup.find_all(["script", "style", "noscript", "ix:hidden"])
    ):
        tag.decompose()

    hidden_tags: list[Tag] = []
    for tag in soup.find_all(True):
        style = str(tag.get("style", "")).replace(" ", "").lower()
        if (
            tag.has_attr("hidden")
            or "display:none" in style
            or "visibility:hidden" in style
        ):
            hidden_tags.append(tag)

    for tag in reversed(hidden_tags):
        tag.decompose()


def _matches_section(tag: Tag, patterns: tuple[re.Pattern[str], ...]) -> bool:
    text = _normalized_text(tag)
    if not text or len(text) > 200:
        return False
    return any(pattern.search(text) for pattern in patterns)


def _is_heading_boundary(
    tag: Tag,
    patterns: tuple[re.Pattern[str], ...],
) -> bool:
    return tag.name in HEADING_TAGS or _matches_section(tag, patterns)


def _section_text(
    heading: Tag,
    patterns: tuple[re.Pattern[str], ...],
) -> str:
    fragments: list[str] = []
    for element in _following_elements(heading):
        if isinstance(element, Tag) and _is_heading_boundary(element, patterns):
            break
        if not isinstance(element, NavigableString):
            continue
        if heading in element.parents:
            continue
        value = " ".join(str(element).split())
        if value:
            fragments.append(value)
    return " ".join(fragments)


def _following_elements(heading: Tag) -> Iterator[Tag | NavigableString]:
    yield from heading.next_elements


def _normalized_text(tag: Tag) -> str:
    return " ".join(tag.get_text(" ", strip=True).split())


def _source_anchor(heading: Tag, title: str, ordinal: int) -> str:
    existing = str(heading.get("id", "")).strip()
    if existing:
        return existing[:255]
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return f"section-{ordinal + 1}-{slug}"[:255]


def _fallback_heading(form: str) -> str:
    if form == "8-K":
        return "Current report or earnings release"
    if form == "6-K":
        return "Foreign issuer current report"
    return "Quarterly report"
