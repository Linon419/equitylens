import gzip
import hashlib
import zlib
from collections.abc import Callable
from io import BytesIO

from bs4 import BeautifulSoup

HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
TEXT_TYPES = frozenset({"text/plain"})
PDF_TYPES = frozenset({"application/pdf"})


class SourceCollectionError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False) -> None:
        self.code = code
        self.retryable = retryable
        super().__init__(code)


def prepare_artifact(body: bytes) -> tuple[str, bytes, str]:
    digest = hashlib.sha256(body).hexdigest()
    compressed = gzip.compress(body, compresslevel=6, mtime=0)
    return digest, compressed, hashlib.sha256(compressed).hexdigest()


def decompress_artifact(content: bytes, *, byte_limit: int) -> bytes:
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        decoded = decoder.decompress(content, byte_limit + 1)
        if decoder.unconsumed_tail or len(decoded) > byte_limit:
            raise SourceCollectionError("SOURCE_ARTIFACT_TOO_LARGE")
        decoded += decoder.flush(byte_limit + 1 - len(decoded))
    except zlib.error:
        raise SourceCollectionError("SOURCE_ARTIFACT_INVALID") from None
    if len(decoded) > byte_limit or not decoder.eof:
        raise SourceCollectionError("SOURCE_ARTIFACT_TOO_LARGE")
    return decoded


def raise_for_status(status_code: int) -> None:
    if status_code == 429 or status_code >= 500:
        raise SourceCollectionError("SOURCE_FETCH_UNAVAILABLE", retryable=True)
    if status_code >= 400:
        raise SourceCollectionError("SOURCE_FETCH_REJECTED")


def normalized_content_type(value: str | None) -> str:
    content_type = (value or "").split(";", 1)[0].strip().casefold()
    if content_type not in HTML_TYPES | TEXT_TYPES | PDF_TYPES:
        raise SourceCollectionError("SOURCE_CONTENT_TYPE_UNSUPPORTED")
    return content_type


def decode_http_content(
    content: bytes,
    *,
    content_encoding: str,
    byte_limit: int,
    max_ratio: float,
) -> bytes:
    encoding = content_encoding.strip().casefold()
    if encoding in {"", "identity"}:
        return content
    if encoding not in {"gzip", "x-gzip", "deflate"}:
        raise SourceCollectionError("SOURCE_CONTENT_ENCODING_UNSUPPORTED")
    wrapper = 16 + zlib.MAX_WBITS if encoding in {"gzip", "x-gzip"} else zlib.MAX_WBITS
    decoder = zlib.decompressobj(wrapper)
    limit = min(byte_limit, max(int(len(content) * max_ratio), 1))
    try:
        decoded = decoder.decompress(content, limit + 1)
        if decoder.unconsumed_tail or len(decoded) > limit:
            raise SourceCollectionError("SOURCE_DECOMPRESSION_LIMIT")
        decoded += decoder.flush(limit + 1 - len(decoded))
    except zlib.error:
        raise SourceCollectionError("SOURCE_DECOMPRESSION_INVALID") from None
    if len(decoded) > limit:
        raise SourceCollectionError("SOURCE_DECOMPRESSION_LIMIT")
    return decoded


def extract_official_text(
    body: bytes,
    *,
    content_type: str,
    pdf_text_extractor: Callable[[bytes], str] | None = None,
) -> str:
    if content_type in TEXT_TYPES:
        return "\n".join(
            line.strip()
            for line in body.decode("utf-8", errors="replace").splitlines()
            if line.strip()
        )
    if content_type in PDF_TYPES:
        extractor = pdf_text_extractor or extract_pdf_text
        return extractor(body)
    if content_type not in HTML_TYPES:
        raise SourceCollectionError("SOURCE_CONTENT_TYPE_UNSUPPORTED")
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup.find_all(
        ["script", "style", "noscript", "nav", "svg", "template", "ix:hidden"]
    ):
        tag.decompose()
    block_tags = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "tr", "li", "div"]
    lines: list[str] = []
    for element in soup.find_all([*block_tags, "a"]):
        if element.name == "div" and element.find(block_tags) is not None:
            continue
        if element.name == "a" and element.find_parent(block_tags) is not None:
            continue
        value = " ".join(element.get_text(" ", strip=True).split())
        if value and (not lines or value != lines[-1]):
            lines.append(value)
    if not lines:
        fallback = " ".join(soup.get_text(" ", strip=True).split())
        if fallback:
            lines.append(fallback)
    return "\n".join(lines)


def extract_pdf_text(body: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(body))
        return "\n".join(
            text
            for page in reader.pages
            if (text := (page.extract_text() or "").strip())
        )
    except Exception:
        raise SourceCollectionError("SOURCE_PDF_PARSE_FAILED") from None
