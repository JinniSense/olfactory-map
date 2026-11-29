"""Scrape OlfactionBase's OR-odorant pair table.

OlfactionBase (Sharma et al., Nucleic Acids Res. 2022) publishes a paginated HTML
table of receptor–odorant pairs. The odorant column is a **CAS number**, which is
exactly the key this project indexes on, so the pairs align onto our molecules
without any fuzzy matching.

We keep only the pair facts (CAS, receptor, organism, UniProt, GenBank, evidence
link) and never copy the site's descriptive prose.
"""

from __future__ import annotations

import csv
import html as html_lib
import io
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..services.cas import extract_cas
from ..services.http import fetch_text

PAIRS_URL = "https://olfactionbase.com/or-odorant-pairs"
ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.DOTALL | re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
MODAL_RE = re.compile(r"openModal\(\s*(\d+)\s*,\s*(\d+)\s*\)", re.IGNORECASE)
PAGE_LINK_RE = re.compile(r"\?page=(\d+)")

CSV_COLUMNS = ["cas", "receptor", "organism", "cid", "uniprot", "genbank", "evidence_ref"]


@dataclass(frozen=True, slots=True)
class RawReceptorPair:
    cas: str
    receptor: str
    organism: str | None = None
    cid: int | None = None
    uniprot: str | None = None
    genbank: str | None = None
    evidence_ref: str | None = None


@dataclass(slots=True)
class PairFetchResult:
    pages: int = 0
    rows: int = 0
    skipped: int = 0
    failed_pages: list[int] = field(default_factory=list)


def _text(fragment: str) -> str:
    return " ".join(html_lib.unescape(TAG_RE.sub(" ", fragment)).split())


def parse_pairs_page(page: str) -> list[RawReceptorPair]:
    """Parse one page of the pairs table."""
    pairs: list[RawReceptorPair] = []
    for row in ROW_RE.findall(page):
        cells = CELL_RE.findall(row)
        if len(cells) < 7:
            continue
        cas = extract_cas(_text(cells[1]))
        receptor = _text(cells[3])
        if cas is None or not receptor:
            continue
        modal = MODAL_RE.search(cells[7]) if len(cells) > 7 else None
        pairs.append(
            RawReceptorPair(
                cas=cas,
                receptor=receptor,
                organism=_text(cells[6]) or None,
                cid=_to_int(_text(cells[2])),
                uniprot=_text(cells[4]) or None,
                genbank=_text(cells[5]) or None,
                evidence_ref=f"olfactionbase:{modal.group(1)}:{modal.group(2)}" if modal else None,
            )
        )
    return pairs


def parse_page_count(page: str) -> int:
    """Highest ``?page=N`` link on the page (1 when there is no pagination)."""
    numbers = [int(n) for n in PAGE_LINK_RE.findall(page)]
    return max(numbers) if numbers else 1


def fetch_pairs(
    *,
    max_pages: int | None = None,
    delay: float = 0.5,
    fetch: Callable[[str], str] | None = None,
) -> tuple[str, PairFetchResult]:
    """Download the pair table page by page and return ``(csv_text, result)``."""
    get = fetch or fetch_text
    first_page = get(PAIRS_URL)
    total_pages = parse_page_count(first_page)
    if max_pages is not None:
        total_pages = min(total_pages, max_pages)

    result = PairFetchResult()
    pairs: list[RawReceptorPair] = []
    for page_number in range(1, total_pages + 1):
        if page_number > 1:
            time.sleep(delay)
        try:
            page = first_page if page_number == 1 else get(f"{PAIRS_URL}?page={page_number}")
        except Exception:  # one broken page must not abort the crawl
            result.failed_pages.append(page_number)
            continue
        result.pages += 1
        page_pairs = parse_pairs_page(page)
        if not page_pairs:
            result.failed_pages.append(page_number)
        pairs.extend(page_pairs)

    result.rows = len(pairs)
    return render_pairs_csv(pairs), result


def render_pairs_csv(pairs: list[RawReceptorPair]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for pair in pairs:
        writer.writerow(
            [
                pair.cas,
                pair.receptor,
                pair.organism or "",
                "" if pair.cid is None else pair.cid,
                pair.uniprot or "",
                pair.genbank or "",
                pair.evidence_ref or "",
            ]
        )
    return buffer.getvalue()


def parse_pairs_csv(text: str) -> list[RawReceptorPair]:
    """Read the CSV produced by :func:`render_pairs_csv` (or hand-curated rows)."""
    pairs: list[RawReceptorPair] = []
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    for row in reader:
        cas = extract_cas(row.get("cas"))
        receptor = (row.get("receptor") or "").strip()
        if cas is None or not receptor:
            continue
        pairs.append(
            RawReceptorPair(
                cas=cas,
                receptor=receptor,
                organism=(row.get("organism") or "").strip() or None,
                cid=_to_int(row.get("cid") or ""),
                uniprot=(row.get("uniprot") or "").strip() or None,
                genbank=(row.get("genbank") or "").strip() or None,
                evidence_ref=(row.get("evidence_ref") or "").strip() or None,
            )
        )
    return pairs


def _to_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
