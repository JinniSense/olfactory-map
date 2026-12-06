"""SQLAlchemy models for the cross-source odor index.

Molecule identity is anchored on the CAS registry number. Every upstream source
(TGSC, Flavornet, OlfactionBase, ...) contributes :class:`SourceRecord` rows that
are aligned onto the same :class:`Molecule` through that key, which is what makes
the "one molecule, many databases" query possible.

Around the molecule sit three kinds of evidence:

* :class:`Descriptor` — bilingual odor descriptors (zh / en), grouped into
  :class:`DescriptorConcept` rows so that "花香" and "floral" answer the same query.
* :class:`ReceptorActivity` — receptor response measurements (EC50 / efficacy).
* :class:`SensorResponsePoint` / :class:`SensorResponseCurve` — raw e-nose
  measurements and the power-law fit derived from them.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy import (
    text as sa_text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative base shared by every model and by ``init_db``."""


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Molecule(TimestampMixin, Base):
    """A chemical entity, uniquely identified by its CAS registry number."""

    __tablename__ = "molecules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cas: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    preferred_name: Mapped[str] = mapped_column(String(256), index=True)
    iupac_name: Mapped[str | None] = mapped_column(String(512))
    formula: Mapped[str | None] = mapped_column(String(128))
    molecular_weight: Mapped[float | None] = mapped_column(Float)
    smiles: Mapped[str | None] = mapped_column(String(1024))
    inchi_key: Mapped[str | None] = mapped_column(String(64), index=True)

    descriptor_links: Mapped[list[MoleculeDescriptor]] = relationship(
        back_populates="molecule",
        cascade="all, delete-orphan",
        order_by="MoleculeDescriptor.rank",
    )
    source_records: Mapped[list[SourceRecord]] = relationship(back_populates="molecule")
    receptor_activities: Mapped[list[ReceptorActivity]] = relationship(
        back_populates="molecule", cascade="all, delete-orphan"
    )
    sensor_points: Mapped[list[SensorResponsePoint]] = relationship(
        back_populates="molecule", cascade="all, delete-orphan"
    )
    sensor_curves: Mapped[list[SensorResponseCurve]] = relationship(
        back_populates="molecule", cascade="all, delete-orphan"
    )
    cas_aliases: Mapped[list[MoleculeCas]] = relationship(
        back_populates="molecule", cascade="all, delete-orphan"
    )
    names: Mapped[list[MoleculeName]] = relationship(
        back_populates="molecule", cascade="all, delete-orphan"
    )
    industry_links: Mapped[list[MoleculeIndustry]] = relationship(
        back_populates="molecule", cascade="all, delete-orphan"
    )


class Industry(TimestampMixin, Base):
    """An industry whose processes release characteristic odours.

    Industries are an axis over molecules, not a source: HSDB says what a compound
    smells like, this says where a person runs into it (mine shaft, plating line,
    printing press). One molecule can belong to several industries and to several
    process steps within one.
    """

    __tablename__ = "industries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name_zh: Mapped[str] = mapped_column(String(128))
    name_en: Mapped[str | None] = mapped_column(String(128))
    summary: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)

    molecule_links: Mapped[list[MoleculeIndustry]] = relationship(
        back_populates="industry", cascade="all, delete-orphan"
    )


class MoleculeIndustry(TimestampMixin, Base):
    """One molecule, in one industry, at one process step."""

    __tablename__ = "molecule_industries"
    __table_args__ = (
        UniqueConstraint("molecule_id", "industry_id", "role", name="uq_molecule_industry_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    molecule_id: Mapped[int] = mapped_column(
        ForeignKey("molecules.id", ondelete="CASCADE"), index=True
    )
    industry_id: Mapped[int] = mapped_column(
        ForeignKey("industries.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(128), default="")
    note: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0)

    molecule: Mapped[Molecule] = relationship(back_populates="industry_links")
    industry: Mapped[Industry] = relationship(back_populates="molecule_links")


class MoleculeCas(TimestampMixin, Base):
    """Additional CAS numbers that denote the same substance.

    PubChem registers some compounds twice (same InChIKey, two CAS numbers). The
    merge step keeps one molecule and records the other CAS here, so lookups by
    either number land on the same record while the numbers themselves stay
    traceable.
    """

    __tablename__ = "molecule_cas_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    molecule_id: Mapped[int] = mapped_column(
        ForeignKey("molecules.id", ondelete="CASCADE"), index=True
    )
    cas: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    note: Mapped[str | None] = mapped_column(String(256))

    molecule: Mapped[Molecule] = relationship(back_populates="cas_aliases")


class MoleculeName(TimestampMixin, Base):
    """A molecule's name in one language, kept apart from the upstream name.

    ``molecules.preferred_name`` is what upstream said, and stays that way. A
    Chinese name is this project's own translation, so it lives here with its
    provenance: it can be shown next to the upstream name, replaced, or dropped
    without ever making a translation look like an upstream fact.

    One molecule can carry several names in a language -- 金合欢醇 and 法尼醇 both
    denote farnesol -- with exactly one of them marked ``is_preferred``. A partial
    unique index enforces that, so "two preferred names" is impossible rather than
    merely discouraged.
    """

    __tablename__ = "molecule_names"
    __table_args__ = (
        # The same text twice on one molecule is always a mistake.
        UniqueConstraint("molecule_id", "lang", "text", name="uq_molecule_name_text"),
        Index(
            "uq_molecule_name_preferred",
            "molecule_id",
            "lang",
            unique=True,
            sqlite_where=sa_text("is_preferred = 1"),
            postgresql_where=sa_text("is_preferred"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    molecule_id: Mapped[int] = mapped_column(
        ForeignKey("molecules.id", ondelete="CASCADE"), index=True
    )
    lang: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(String(256), index=True)
    source: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(512))
    is_preferred: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    molecule: Mapped[Molecule] = relationship(back_populates="names")


class Source(TimestampMixin, Base):
    """An upstream database or measurement campaign we index."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256))
    url: Mapped[str | None] = mapped_column(String(512))
    license_note: Mapped[str | None] = mapped_column(String(512))

    records: Mapped[list[SourceRecord]] = relationship(back_populates="source")


class SourceRecord(TimestampMixin, Base):
    """One ingested row from one upstream source, aligned to a molecule."""

    __tablename__ = "source_records"
    __table_args__ = (UniqueConstraint("source_id", "external_id", name="uq_source_record_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(256))
    raw_name: Mapped[str | None] = mapped_column(String(256))
    raw_cas: Mapped[str | None] = mapped_column(String(64))
    molecule_id: Mapped[int | None] = mapped_column(
        ForeignKey("molecules.id", ondelete="SET NULL"), index=True
    )
    match_method: Mapped[str] = mapped_column(String(16), default="unmatched")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    source: Mapped[Source] = relationship(back_populates="records")
    molecule: Mapped[Molecule | None] = relationship(back_populates="source_records")


class DescriptorConcept(TimestampMixin, Base):
    """A language-independent odor concept (e.g. ``floral`` / 花香)."""

    __tablename__ = "descriptor_concepts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    category: Mapped[str | None] = mapped_column(String(32))

    descriptors: Mapped[list[Descriptor]] = relationship(back_populates="concept")


class Descriptor(TimestampMixin, Base):
    """A single language-specific descriptor term ("floral", "花香")."""

    __tablename__ = "descriptors"
    __table_args__ = (UniqueConstraint("lang", "normalized", name="uq_descriptor_lang_normalized"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    concept_id: Mapped[int | None] = mapped_column(
        ForeignKey("descriptor_concepts.id", ondelete="SET NULL"), index=True
    )
    lang: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(String(64))
    normalized: Mapped[str] = mapped_column(String(64), index=True)

    concept: Mapped[DescriptorConcept | None] = relationship(back_populates="descriptors")
    molecule_links: Mapped[list[MoleculeDescriptor]] = relationship(back_populates="descriptor")


class MoleculeDescriptor(TimestampMixin, Base):
    """Evidence that a molecule smells of a descriptor, as stated by a source."""

    __tablename__ = "molecule_descriptors"
    __table_args__ = (
        UniqueConstraint(
            "molecule_id", "descriptor_id", "source_id", name="uq_molecule_descriptor_source"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    molecule_id: Mapped[int] = mapped_column(
        ForeignKey("molecules.id", ondelete="CASCADE"), index=True
    )
    descriptor_id: Mapped[int] = mapped_column(
        ForeignKey("descriptors.id", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), index=True
    )
    rank: Mapped[int | None] = mapped_column(Integer)
    weight: Mapped[float] = mapped_column(Float, default=1.0)

    molecule: Mapped[Molecule] = relationship(back_populates="descriptor_links")
    descriptor: Mapped[Descriptor] = relationship(back_populates="molecule_links")
    source: Mapped[Source | None] = relationship()


class NameResolution(TimestampMixin, Base):
    """Human adjudication of an ambiguous upstream name.

    Some sources reuse one word for different substances ("butanol" is both
    1-butanol and 2-butanol on Flavornet). Auto-merging those would corrupt the
    index, so each ``(raw_name, source)`` pair is resolved by hand into a CAS
    number and a canonical preferred name. A NULL ``source_id`` means the entry
    applies to every source.
    """

    __tablename__ = "name_resolutions"
    __table_args__ = (
        UniqueConstraint("raw_name_key", "source_id", "cas", name="uq_name_resolution"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    raw_name: Mapped[str] = mapped_column(String(256))
    raw_name_key: Mapped[str] = mapped_column(String(256), index=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), index=True
    )
    cas: Mapped[str] = mapped_column(String(32), index=True)
    preferred_name: Mapped[str] = mapped_column(String(256))

    source: Mapped[Source | None] = relationship()


class Receptor(TimestampMixin, Base):
    """An olfactory receptor (mostly human ``OR`` genes, but not only)."""

    __tablename__ = "receptors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(256))
    family: Mapped[str | None] = mapped_column(String(32))
    species: Mapped[str] = mapped_column(String(64), default="Homo sapiens")

    activities: Mapped[list[ReceptorActivity]] = relationship(back_populates="receptor")


class ReceptorActivity(TimestampMixin, Base):
    """A molecule/receptor measurement from one assay."""

    __tablename__ = "receptor_activities"
    __table_args__ = (
        UniqueConstraint("molecule_id", "receptor_id", "assay", name="uq_receptor_activity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    molecule_id: Mapped[int] = mapped_column(
        ForeignKey("molecules.id", ondelete="CASCADE"), index=True
    )
    receptor_id: Mapped[int] = mapped_column(
        ForeignKey("receptors.id", ondelete="CASCADE"), index=True
    )
    assay: Mapped[str] = mapped_column(String(64), default="cAMP")
    ec50_um: Mapped[float | None] = mapped_column(Float)
    efficacy: Mapped[float | None] = mapped_column(Float)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), index=True
    )

    molecule: Mapped[Molecule] = relationship(back_populates="receptor_activities")
    receptor: Mapped[Receptor] = relationship(back_populates="activities")
    source: Mapped[Source | None] = relationship()


class Sensor(TimestampMixin, Base):
    """One channel of one measuring instrument (e-nose, GC-O port, ...)."""

    __tablename__ = "sensors"
    __table_args__ = (UniqueConstraint("device", "channel", name="uq_sensor_device_channel"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(32))
    sensor_type: Mapped[str] = mapped_column(String(32), default="MOS")
    notes: Mapped[str | None] = mapped_column(String(512))

    points: Mapped[list[SensorResponsePoint]] = relationship(
        back_populates="sensor", cascade="all, delete-orphan"
    )
    curves: Mapped[list[SensorResponseCurve]] = relationship(
        back_populates="sensor", cascade="all, delete-orphan"
    )


class SensorResponsePoint(TimestampMixin, Base):
    """A single measured sensor response at a known analyte concentration."""

    __tablename__ = "sensor_response_points"
    __table_args__ = (
        UniqueConstraint("sensor_id", "molecule_id", "concentration_ppm", name="uq_sensor_point"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensors.id", ondelete="CASCADE"), index=True)
    molecule_id: Mapped[int] = mapped_column(
        ForeignKey("molecules.id", ondelete="CASCADE"), index=True
    )
    concentration_ppm: Mapped[float] = mapped_column(Float)
    response: Mapped[float] = mapped_column(Float)
    temperature_c: Mapped[float | None] = mapped_column(Float)
    humidity_pct: Mapped[float | None] = mapped_column(Float)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), index=True
    )

    sensor: Mapped[Sensor] = relationship(back_populates="points")
    molecule: Mapped[Molecule] = relationship(back_populates="sensor_points")
    source: Mapped[Source | None] = relationship()


class SensorResponseCurve(TimestampMixin, Base):
    """A fitted response curve (currently always the power law ``r = a * c**b``)."""

    __tablename__ = "sensor_response_curves"
    __table_args__ = (
        UniqueConstraint("sensor_id", "molecule_id", "model", name="uq_sensor_curve"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensors.id", ondelete="CASCADE"), index=True)
    molecule_id: Mapped[int] = mapped_column(
        ForeignKey("molecules.id", ondelete="CASCADE"), index=True
    )
    model: Mapped[str] = mapped_column(String(32), default="power_law")
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    r2: Mapped[float] = mapped_column(Float, default=0.0)
    n_points: Mapped[int] = mapped_column(Integer, default=0)

    sensor: Mapped[Sensor] = relationship(back_populates="curves")
    molecule: Mapped[Molecule] = relationship(back_populates="sensor_curves")
