"""Normalization helpers for odor descriptor terms.

Upstream sources write descriptors as free text (``"citrus, lemon; sweet"``,
``"花香、甜香"``). We split, trim, case-fold and full-width-fold them before storing,
so ``Floral`` / ``floral`` / ``Ｆｌｏｒａｌ`` collapse onto one ``Descriptor`` row.
"""

from __future__ import annotations

import re
import unicodedata

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_SPLIT_RE = re.compile(r"[,;，；、/|｜·•]+|\.\s+")
_AND_RE = re.compile(r"\s+(?:and|&)\s+", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_TRIM_CHARS = " \t\r\n.,;:!?，。；：、!！?？()（）[]【】\"'“”‘’"


def detect_lang(text: str) -> str:
    """``"zh"`` when the term contains CJK characters, ``"en"`` otherwise."""
    return "zh" if _CJK_RE.search(text) else "en"


def normalize_term(text: str) -> str:
    """Canonical lookup form: NFKC, lowercase, trimmed, single-spaced."""
    value = unicodedata.normalize("NFKC", text).strip().lower()
    value = value.strip(_TRIM_CHARS)
    return _WHITESPACE_RE.sub(" ", value)


def split_terms(raw: str) -> list[str]:
    """Split a free-text descriptor field into trimmed, de-duplicated terms.

    Terms keep their original casing/punctuation-free shape; normalization happens
    when they are stored or looked up.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for chunk in _SPLIT_RE.split(raw or ""):
        for part in _AND_RE.split(chunk):
            term = part.strip(_TRIM_CHARS).strip()
            key = normalize_term(term)
            if not key or key in seen:
                continue
            seen.add(key)
            terms.append(term)
    return terms
