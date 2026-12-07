"""Adapters that turn upstream exports into normalized ingest rows.

Adapters never fetch or mirror an upstream database: they read an export file the
operator obtained under that site's terms and produce ``RawRecord`` /
``RawSensorPoint`` rows. CAS alignment happens later, in ``pipeline``.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar

from ..services.cas import extract_cas, is_provisional
from ..services.descriptors import split_terms
from .flavornet_html import FlavornetInfo, parse_odorant_index, parse_odorant_info
from .olfactionbase_pairs import RawReceptorPair, parse_pairs_csv
from .pubchem_odor import descriptor_terms


@dataclass(frozen=True, slots=True)
class RawRecord:
    """One odor record parsed from an upstream export."""

    source_slug: str
    external_id: str
    name: str
    cas: str | None = None
    descriptors: tuple[str, ...] = ()
    payload: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RawSensorPoint:
    """One sensor measurement parsed from a lab export."""

    source_slug: str
    device: str
    channel: str
    sensor_type: str
    cas: str | None
    name: str | None
    concentration_ppm: float
    response: float
    temperature_c: float | None = None
    humidity_pct: float | None = None


_HEADER_CLEAN_RE = re.compile(r"[^\w\u4e00-\u9fff]+")


def normalize_header(header: str) -> str:
    """``"CAS No."`` -> ``"cas_no"``, ``"气味"`` -> ``"气味"``."""
    text = unicodedata.normalize("NFKC", header).strip().lower()
    return _HEADER_CLEAN_RE.sub("_", text).strip("_")


def pick_field(row: Mapping[str, str], aliases: Mapping[str, tuple[str, ...]], name: str) -> str:
    """Return the first non-empty value for ``name`` among its column aliases."""
    for alias in aliases.get(name, ()):
        value = row.get(normalize_header(alias))
        if value:
            return value
    return ""


def read_rows(text: str, delimiter: str) -> list[dict[str, str]]:
    """Parse CSV/TSV into dicts keyed by normalized header names."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=delimiter)
    return [
        {
            normalize_header(key): (value or "").strip()
            for key, value in raw_row.items()
            if key is not None
        }
        for raw_row in reader
    ]


class SourceAdapter(ABC):
    """A parser for one source's export format."""

    slug: ClassVar[str]
    name: ClassVar[str]
    url: ClassVar[str | None] = None
    license_note: ClassVar[str | None] = None

    @abstractmethod
    def parse(self, text: str) -> list[RawRecord]:
        """Parse an odor export into records."""

    def parse_sensor_points(self, text: str) -> list[RawSensorPoint]:
        raise NotImplementedError(f"source '{self.slug}' carries odor records, not sensor data")

    def parse_pairs(self, text: str) -> list[RawReceptorPair]:
        raise NotImplementedError(f"source '{self.slug}' carries odor records, not receptor pairs")


class CsvOdorAdapter(SourceAdapter):
    """Tolerant CSV/TSV parser driven by per-field column aliases."""

    delimiter: ClassVar[str] = ","
    field_aliases: ClassVar[Mapping[str, tuple[str, ...]]] = {
        "cas": ("cas", "cas_no", "cas_number", "casrn", "cas_rn", "cas号", "cas登录号"),
        "name": ("name", "odorant", "compound", "chemical", "molecule", "名称", "分子名"),
        "descriptors": (
            "descriptors",
            "odor_descriptors",
            "odor",
            "odour",
            "odor_description",
            "气味",
            "气味描述",
            "香气描述",
        ),
    }

    def parse(self, text: str) -> list[RawRecord]:
        records: list[RawRecord] = []
        for index, row in enumerate(read_rows(text, self.delimiter), start=1):
            raw_cas = pick_field(row, self.field_aliases, "cas").strip()
            # A CSV may carry a provisional key ("cid<CID>") where the registry number
            # is missing; that must survive, or the row loses its identity entirely.
            cas = (
                raw_cas.lower() if is_provisional(raw_cas) else extract_cas(raw_cas)
            ) or extract_cas(pick_field(row, self.field_aliases, "name"))
            name = pick_field(row, self.field_aliases, "name") or cas or ""
            if not name and not cas:
                continue
            records.append(
                RawRecord(
                    source_slug=self.slug,
                    external_id=cas or f"{name}#{index}",
                    name=name,
                    cas=cas,
                    descriptors=tuple(
                        split_terms(pick_field(row, self.field_aliases, "descriptors"))
                    ),
                    payload=row,
                )
            )
        return records


def _record_from_info(info: FlavornetInfo) -> RawRecord:
    return RawRecord(
        source_slug="flavornet",
        external_id=info.cas,
        name=info.name,
        cas=info.cas,
        descriptors=info.percepts,
        payload={
            "synonyms": info.synonyms or "",
            "molecular_weight": "" if info.molecular_weight is None else str(info.molecular_weight),
        },
    )


class FlavornetAdapter(CsvOdorAdapter):
    """Flavornet accepts either its own HTML pages or a TSV built from them."""

    slug = "flavornet"
    name = "Flavornet"
    url = "https://www.flavornet.org"
    license_note = "科研用途；下载与再分发前请确认站点现行条款，本项目不镜像其数据。"
    delimiter = "\t"

    def parse(self, text: str) -> list[RawRecord]:
        lowered = text[:2000].lower()
        if "<html" not in lowered and "<table" not in lowered:
            return super().parse(text)
        if "percepts" in text.lower():
            info = parse_odorant_info(text)
            return [_record_from_info(info)] if info else []
        return [
            RawRecord(
                source_slug=self.slug,
                external_id=row.cas,
                name=row.primary_name or row.cas,
                cas=row.cas,
                payload={
                    "aliases": ", ".join(row.names),
                    "molecular_weight": ""
                    if row.molecular_weight is None
                    else str(row.molecular_weight),
                },
            )
            for row in parse_odorant_index(text)
            if row.cas
        ]


class TgscAdapter(CsvOdorAdapter):
    slug = "tgsc"
    name = "TGSC (The Good Scents Company)"
    url = "https://www.thegoodscentscompany.com"
    license_note = "仅通过 CAS 对齐索引；请遵守 TGSC 使用条款，不整库复制。"
    delimiter = ","


class OlfactionBaseAdapter(CsvOdorAdapter):
    slug = "olfactionbase"
    name = "OlfactionBase"
    license_note = "仅通过 CAS 对齐索引；请遵守上游数据的使用条款。"

    def parse_pairs(self, text: str) -> list[RawReceptorPair]:
        """Parse the OR–odorant pair CSV produced by ``fetch olfactionbase``."""
        return parse_pairs_csv(text)


class ZhSupplementAdapter(CsvOdorAdapter):
    """Project-authored Chinese descriptor supplement, keyed by CAS.

    Kept as its own source so that curating 中文描述 never overwrites the upstream
    record of the same CAS in TGSC/Flavornet.
    """

    slug = "zh_supplement"
    name = "嗅图中英描述词表（自建）"
    license_note = "本项目自建词表，随仓库以 Apache-2.0 发布。"


class CuratedOdorAdapter(CsvOdorAdapter):
    """Project-curated odorants the natural-flavour sources never cover.

    The data lives in the repository (``data/curated_odorants.csv``) so that every
    descriptor stays traceable to the cited public record. Kept as its own source
    so a curated row never overwrites an upstream record of the same CAS.
    """

    slug = "curated"
    name = "嗅图补录（卤代 / 含硒 / 含磷气味物质，自建）"
    license_note = "本项目自建清单，数据随仓库以 CC BY 4.0 发布；每条记录带公开条目链接。"


class HazardGasAdapter(CsvOdorAdapter):
    """Colourless, odourless gases that nonetheless hurt or kill people.

    A nose gives no warning about these, so an e-nose is the only cheap way to notice
    them -- which is exactly why the index keeps them, as a layer of their own, with
    the hazard and the occupational limit written next to the molecule. The rows live
    in ``data/hazardous_gases.csv`` and always carry ``odorless`` as the descriptor.
    """

    slug = "hazard_gas"
    name = "无味危险气体（电子鼻应监测，自建）"
    license_note = (
        "本项目自建清单，数据随仓库以 CC BY 4.0 发布；"
        "每条记录带 PubChem 条目链接与危害说明，限值以 NIOSH/ACGIH 公开资料为准。"
    )


class PubChemOdorAdapter(CsvOdorAdapter):
    """Odorants PubChem documents an odour for, harvested by ``fetch pubchem-odor``.

    The annotations come from HSDB and friends: US-government public-domain records,
    unlike the flavour libraries whose terms restrict redistribution. Its own source
    keeps industrial odours separable from food flavours -- the index page can filter
    on the source, and a reader can tell which layer a molecule came from.
    """

    slug = "pubchem_odor"
    name = "PubChem「Odor」注释（HSDB，公有领域）"
    url = "https://pubchem.ncbi.nlm.nih.gov/"
    license_note = (
        "气味注释来自 HSDB（美国国家医学图书馆）等公有领域来源，经 PubChem 抓取；"
        "逐行带化合物条目链接，不再分发上游原始记录。"
    )

    def parse(self, text: str) -> list[RawRecord]:
        """Re-derive the words from the quoted smell, not from the cached column.

        The CSV carries a ``descriptors`` column so a human can see what was matched,
        but the vocabulary keeps growing: reading the sentence again on every ingest
        means a new alias (``suffocating`` -> pungent) applies without re-harvesting.

        The record key is the PubChem CID, not the CAS: several CIDs can describe the
        same substance (PubChem keeps one record per stereoisomer), and keying by CAS
        would collapse them into a single row.
        """
        records = super().parse(text)
        return [
            replace(
                record,
                external_id=f"cid{record.payload['cid']}",
                descriptors=descriptor_terms(str(record.payload.get("smell") or "")),
            )
            for record in records
            if record.payload.get("cid")
        ]


class FemaAdapter(CsvOdorAdapter):
    """FEMA's own flavour profile per substance, as PubChem carries it.

    FEMA -- the Flavor and Extract Manufacturers Association -- publishes a short,
    standardised descriptor list for every flavouring substance ("Cocoa, Coffee,
    Green, Mocha, Roast"). PubChem mirrors it under its own heading, which is where
    ``fema-profiles`` harvests it: the pyrazines, furans and thiols of roasted food
    are exactly the molecules the flavour libraries describe with one word.

    Like ``pubchem_odor``, the row keeps the verbatim profile and re-derives the
    terms on every ingest, so a vocabulary alias added later applies without
    re-harvesting. Its own source slug keeps the layer separable in the UI.
    """

    slug = "fema"
    name = "FEMA 风味档案（经 PubChem 转载）"
    url = "https://www.femaflavor.org/flavor-library"
    license_note = (
        "描述词来自 FEMA Flavor Ingredient Library，经 PubChem 的「FEMA Flavor Profile」段转载；"
        "每条只取几个术语并保留原文与条目链接，不整库复制。"
    )

    def parse(self, text: str) -> list[RawRecord]:
        records = super().parse(text)
        return [
            replace(
                record,
                external_id=f"cid{record.payload['cid']}",
                descriptors=descriptor_terms(str(record.payload.get("profile") or "")),
            )
            for record in records
            if record.payload.get("cid")
        ]


_SENSOR_ALIASES: Mapping[str, tuple[str, ...]] = {
    "device": ("device", "instrument", "machine", "设备", "仪器"),
    "channel": ("channel", "sensor_channel", "port", "通道", "传感器"),
    "sensor_type": ("sensor_type", "type", "sensor_kind", "传感器类型"),
    "cas": ("cas", "cas_no", "cas_number", "cas号"),
    "name": ("name", "analyte", "compound", "分子名", "分析物"),
    "concentration_ppm": (
        "concentration_ppm",
        "concentration",
        "ppm",
        "concentration_ppmv",
        "浓度",
    ),
    "response": ("response", "delta_r", "delta_r_r0", "响应", "响应值"),
    "temperature_c": ("temperature_c", "temperature", "temp_c", "温度"),
    "humidity_pct": ("humidity_pct", "humidity", "rh", "湿度"),
}


class CsvSensorAdapter(SourceAdapter):
    """CSV export of e-nose measurements (one row per concentration step)."""

    slug = "sensor_csv"
    name = "实验室传感器响应 CSV"
    delimiter: ClassVar[str] = ","

    def parse(self, text: str) -> list[RawRecord]:
        raise NotImplementedError(
            f"source '{self.slug}' carries sensor data; use parse_sensor_points"
        )

    def parse_sensor_points(self, text: str) -> list[RawSensorPoint]:
        points: list[RawSensorPoint] = []
        for index, row in enumerate(read_rows(text, self.delimiter), start=1):
            device = pick_field(row, _SENSOR_ALIASES, "device")
            response = _to_float(pick_field(row, _SENSOR_ALIASES, "response"))
            concentration = _to_float(pick_field(row, _SENSOR_ALIASES, "concentration_ppm"))
            if not device or response is None or concentration is None:
                continue
            name = pick_field(row, _SENSOR_ALIASES, "name") or None
            points.append(
                RawSensorPoint(
                    source_slug=self.slug,
                    device=device,
                    channel=pick_field(row, _SENSOR_ALIASES, "channel") or str(index),
                    sensor_type=pick_field(row, _SENSOR_ALIASES, "sensor_type") or "MOS",
                    cas=extract_cas(pick_field(row, _SENSOR_ALIASES, "cas")) or extract_cas(name),
                    name=name,
                    concentration_ppm=concentration,
                    response=response,
                    temperature_c=_to_float(pick_field(row, _SENSOR_ALIASES, "temperature_c")),
                    humidity_pct=_to_float(pick_field(row, _SENSOR_ALIASES, "humidity_pct")),
                )
            )
        return points


def _to_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


ADAPTERS: dict[str, SourceAdapter] = {
    adapter.slug: adapter
    for adapter in (
        FlavornetAdapter(),
        TgscAdapter(),
        OlfactionBaseAdapter(),
        ZhSupplementAdapter(),
        CuratedOdorAdapter(),
        HazardGasAdapter(),
        PubChemOdorAdapter(),
        FemaAdapter(),
        CsvSensorAdapter(),
    )
}


def get_adapter(slug: str) -> SourceAdapter:
    try:
        return ADAPTERS[slug]
    except KeyError:
        available = ", ".join(sorted(ADAPTERS))
        raise KeyError(f"unknown source '{slug}' (available: {available})") from None


def adapter_metadata() -> list[dict[str, Any]]:
    """Describe every registered adapter (used by ``GET /sources``)."""
    return [
        {
            "slug": adapter.slug,
            "name": adapter.name,
            "url": adapter.url,
            "license_note": adapter.license_note,
        }
        for adapter in ADAPTERS.values()
    ]
