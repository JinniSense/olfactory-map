"""Parsers for Flavornet's HTML pages.

The site (2004, frames based) publishes no export format. Two pages matter:

* ``cas.html`` — a table of ``CAS | MW | alias names`` with a link to each
  odorant's info page;
* ``info/<cas>.html`` — the odorant detail, whose ``Percepts:`` line carries the
  sensory descriptors.

Only those fields are extracted. The detail pages' reference lists are ignored on
purpose: they are third-party bibliographies, not index data.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from html.parser import HTMLParser

from ..services.cas import extract_cas
from ..services.descriptors import split_terms

_TAG_RE = re.compile(r"<[^>]+>")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TITLE_RE = re.compile(r"<p\s+class=[\"']?title[\"']?>(.*?)</p>", re.IGNORECASE | re.DOTALL)
_TITLE2_RE = re.compile(r"<span\s+class=[\"']?title2[\"']?>(.*?)</span>", re.IGNORECASE | re.DOTALL)
_CAS_LINE_RE = re.compile(r"<p\s+class=[\"']?cas[\"']?>(.*?)</p>", re.IGNORECASE | re.DOTALL)
_PERCEPTS_RE = re.compile(r"<p[^>]*>\s*Percepts\s*:\s*(.*?)</p>", re.IGNORECASE | re.DOTALL)
_MW_RE = re.compile(r"MW\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class OdorantRow:
    """One row of ``cas.html``."""

    cas: str | None
    molecular_weight: float | None
    names: tuple[str, ...]

    @property
    def primary_name(self) -> str:
        return self.names[0] if self.names else ""


@dataclass(frozen=True, slots=True)
class FlavornetInfo:
    """What we keep from ``info/<cas>.html``."""

    cas: str
    name: str
    synonyms: str | None
    molecular_weight: float | None
    percepts: tuple[str, ...]


def _text(fragment: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub(" ", fragment)).split())


class _IndexParser(HTMLParser):
    """Collect ``<td class=cs|m|o>`` cells of the CAS index table."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[OdorantRow] = []
        self._cell_class: str | None = None
        self._cell_parts: list[str] = []
        self._in_odorant_link = False
        self._link_parts: list[str] = []
        self._cas = ""
        self._mw = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._cas = ""
            self._mw = ""
            self._link_parts = []
        elif tag == "td":
            self._cell_class = dict(attrs).get("class")
            self._cell_parts = []
        elif tag == "a" and self._cell_class == "o":
            self._in_odorant_link = True
            self._link_parts = []

    def handle_data(self, data: str) -> None:
        if self._cell_class is None:
            return
        self._cell_parts.append(data)
        if self._in_odorant_link:
            self._link_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._in_odorant_link = False
        elif tag == "td":
            text = " ".join("".join(self._cell_parts).split())
            if self._cell_class == "cs":
                self._cas = text
            elif self._cell_class == "m":
                self._mw = text
            self._cell_class = None
            self._cell_parts = []
        elif tag == "tr":
            names = tuple(part.strip() for part in "".join(self._link_parts).split(","))
            names = tuple(name for name in names if name)
            cas = extract_cas(self._cas)
            if cas is None and not names:
                return
            mw = _to_float(self._mw)
            self.rows.append(OdorantRow(cas=cas, molecular_weight=mw, names=names))


def parse_odorant_index(page: str) -> list[OdorantRow]:
    """Parse ``cas.html`` into one row per odorant."""
    parser = _IndexParser()
    parser.feed(page)
    parser.close()
    return parser.rows


def parse_odorant_info(page: str) -> FlavornetInfo | None:
    """Parse ``info/<cas>.html``; returns ``None`` when the page carries no CAS."""
    title = _TITLE_RE.search(page)
    title_html = title.group(1) if title else ""
    title_text = _text(title_html)

    cas_line_match = _CAS_LINE_RE.search(page)
    cas_line = _text(cas_line_match.group(1)) if cas_line_match else ""
    cas = extract_cas(cas_line) or extract_cas(title_text)
    if cas is None:
        return None

    synonyms_match = _TITLE2_RE.search(title_html)
    synonyms = _text(synonyms_match.group(1)) if synonyms_match else None
    name_html = _BR_RE.split(title_html, maxsplit=1)[0]
    name = _text(name_html) or synonyms or cas

    percepts_match = _PERCEPTS_RE.search(page)
    percepts = tuple(split_terms(_text(percepts_match.group(1)))) if percepts_match else ()

    mw_match = _MW_RE.search(cas_line)
    return FlavornetInfo(
        cas=cas,
        name=name,
        synonyms=synonyms,
        molecular_weight=_to_float(mw_match.group(1)) if mw_match else None,
        percepts=percepts,
    )


def merge_index_and_info(
    rows: list[OdorantRow], infos: Mapping[str, FlavornetInfo]
) -> list[FlavornetInfo]:
    """Join the index rows with their detail pages, filling gaps from either side."""
    merged: list[FlavornetInfo] = []
    for row in rows:
        if row.cas is None:
            continue
        info = infos.get(row.cas)
        if info is None:
            merged.append(
                FlavornetInfo(
                    cas=row.cas,
                    name=row.primary_name or row.cas,
                    synonyms=None,
                    molecular_weight=row.molecular_weight,
                    percepts=(),
                )
            )
            continue
        merged.append(
            FlavornetInfo(
                cas=row.cas,
                # The detail page title is a single curated name; the index anchor
                # is a comma-separated alias list that splits names like
                # "2,5-dimethyl-3-ethylpyrazine" in half.
                name=info.name or row.primary_name or row.cas,
                synonyms=info.synonyms,
                molecular_weight=info.molecular_weight or row.molecular_weight,
                percepts=info.percepts,
            )
        )
    return merged


def render_tsv(infos: list[FlavornetInfo]) -> str:
    """Serialize to the TSV columns the ``flavornet`` adapter understands."""
    lines = ["cas\tname\tsynonyms\tmolecular_weight\todor_descriptors"]
    for info in infos:
        lines.append(
            "\t".join(
                (
                    info.cas,
                    info.name,
                    info.synonyms or "",
                    "" if info.molecular_weight is None else f"{info.molecular_weight:g}",
                    ", ".join(info.percepts),
                )
            )
        )
    return "\n".join(lines) + "\n"


def _to_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
