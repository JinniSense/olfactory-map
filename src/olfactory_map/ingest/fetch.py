"""Download helpers for sites without an export format.

Flavornet is a 2004 static site: the CAS index table lives in ``cas.html`` and each
odorant's percepts live on ``info/<cas>.html``. We download exactly those two page
types, at a polite rate, and emit a TSV the regular ingest pipeline can consume.
The downloaded pages are not committed (``data/raw/`` is gitignored).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..services.http import fetch_text
from .flavornet_html import (
    merge_index_and_info,
    parse_odorant_index,
    parse_odorant_info,
    render_tsv,
)

FLAVORNET_INDEX_URL = "https://www.flavornet.org/cas.html"
FLAVORNET_INFO_URL = "https://www.flavornet.org/info/{cas}.html"


@dataclass(slots=True)
class FetchResult:
    rows: int = 0
    detail_pages: int = 0
    failed: list[str] = field(default_factory=list)


def fetch_flavornet(
    *,
    limit: int | None = None,
    delay: float = 0.5,
    fetch: Callable[[str], str] | None = None,
) -> tuple[str, FetchResult]:
    """Return ``(tsv_document, result)`` for the Flavornet data set.

    ``limit`` caps the number of odorants, which keeps exploratory runs short.
    ``fetch`` is injectable so the whole flow can be tested offline.
    """
    get = fetch or fetch_text
    rows = parse_odorant_index(get(FLAVORNET_INDEX_URL))
    if limit is not None:
        rows = rows[:limit]

    result = FetchResult(rows=len(rows))
    infos = {}
    for position, row in enumerate(rows):
        if row.cas is None:
            continue
        if position:
            time.sleep(delay)
        try:
            info = parse_odorant_info(get(FLAVORNET_INFO_URL.format(cas=row.cas)))
        except Exception:  # one broken page must not abort the whole fetch
            result.failed.append(row.cas)
            continue
        if info is None:
            result.failed.append(row.cas)
            continue
        infos[info.cas] = info

    result.detail_pages = len(infos)
    return render_tsv(merge_index_and_info(rows, infos)), result
