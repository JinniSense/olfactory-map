"""Pydantic response models for the public API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class DescriptorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lang: str = Field(examples=["zh", "en"])
    text: str
    normalized: str
    concept_slug: str | None = None
    category: str | None = None


class MoleculeDescriptorOut(DescriptorOut):
    """A descriptor attached to a molecule, with the sources that asserted it."""

    sources: list[str] = Field(default_factory=list)


class ConceptOut(BaseModel):
    slug: str
    category: str | None
    descriptors: list[DescriptorOut]


class SourceOut(BaseModel):
    slug: str
    name: str
    url: str | None = None
    license_note: str | None = None


class OdourNeighbourOut(BaseModel):
    """One molecule that shares this one's odour words."""

    cas: str
    preferred_name: str
    score: float = Field(
        description="cosine similarity over idf-weighted odour concepts, 0..1",
        ge=0.0,
        le=1.0,
        examples=[0.9],
    )
    structure_similarity: float | None = Field(
        default=None,
        description="Tanimoto similarity of the two structures, 0..1 -- often near zero",
    )
    shared_concepts: list[str] = Field(
        default_factory=list, description="concept slugs both molecules carry"
    )


class SourceRefOut(BaseModel):
    source: str
    external_id: str
    match_method: str = Field(examples=["cas", "name", "unmatched"])
    raw_name: str | None = None
    raw_cas: str | None = None


class HazardOut(BaseModel):
    """What a record says about how this molecule hurts people, when it says anything.

    Today only the odourless-gas layer carries it: a substance nobody can smell needs
    the danger stated, because neither a nose nor a flavour library will mention it.
    """

    label: str = Field(examples=["有毒", "窒息", "易燃·窒息"])
    note: str = Field(default="", examples=["NIOSH REL TWA 25 ppm，IDLH 1200 ppm"])


class RecipeComponentOut(BaseModel):
    cas: str
    name: str
    role: str = Field(examples=["主调", "和声", "底色"])
    note: str = Field(default="", description="What this molecule contributes to the smell")


class RecipeOut(BaseModel):
    """One composite smell: a name people use, and the molecules behind it."""

    slug: str
    name_zh: str
    summary: str = Field(default="", description="Where the smell comes from, in one paragraph")
    reference: str = Field(default="", description="The study or record the components rest on")
    components: list[RecipeComponentOut] = Field(default_factory=list)


class ThresholdOut(BaseModel):
    """Two HSDB numbers and the ratio between them."""

    cas: str
    odour_ppm: float | None = Field(default=None, description="HSDB odour threshold, in ppm")
    odour_bound: str | None = Field(
        default=None, description='"gt" when the source only says "no odour up to X"'
    )
    odour_text: str | None = Field(default=None, description="The HSDB sentence, verbatim")
    limit_ppm: float | None = Field(default=None, description="ACGIH 8-hour TWA, in ppm")
    limit_text: str | None = None
    ratio: float | None = Field(
        default=None, description="odour / limit; above 1 the smell arrives after the limit"
    )
    verdict: str | None = Field(default=None, examples=["warns", "borderline", "late"])
    source_url: str | None = None


class ThresholdGroupOut(BaseModel):
    verdict: str = Field(examples=["late", "borderline", "warns", "unpaired"])
    label: str
    count: int
    readings: list[ThresholdOut] = Field(default_factory=list)


class DetectionMethodOut(BaseModel):
    """One instrument class that answers for a molecule, as its datasheet states it."""

    cas: str
    principle: str = Field(examples=["电化学", "NDIR（红外吸收）", "PID（光离子）"])
    device: str = Field(default="", description="Typical commercial parts, e.g. Alphasense CO-A4")
    span: str = Field(default="", description="Concentration span of the class")
    resolution: str = Field(default="", description="What the class can resolve, roughly")
    interference: str = Field(
        default="", description="What else sets it off — often the real limit"
    )
    note: str = Field(default="", description="Why this channel, and what it cannot tell apart")
    reference: str | None = Field(default=None, description="Datasheet or standard method")


class DetectionGroupOut(BaseModel):
    principle: str
    count: int
    molecules: int
    methods: list[DetectionMethodOut] = Field(default_factory=list)


class HazardEntryOut(BaseModel):
    cas: str
    name: str
    zh_name: str | None = None
    formula: str | None = None
    hazard: str = Field(examples=["有毒", "窒息"])
    note: str = Field(default="", description="Why it hurts, and at what occupational limit")
    url: str | None = Field(default=None, description="Public record the row cites")
    industries: list[str] = Field(
        default_factory=list, description="Process steps where this substance is met"
    )


class HazardGroupOut(BaseModel):
    """One hazard label and every odourless molecule it applies to."""

    label: str = Field(examples=["剧毒", "有毒", "窒息"])
    count: int
    entries: list[HazardEntryOut] = Field(default_factory=list)


class ReceptorActivityOut(BaseModel):
    receptor: str
    receptor_name: str | None = None
    family: str | None = None
    assay: str
    ec50_um: float | None = None
    efficacy: float | None = None
    source: str | None = None


class ReceptorOut(BaseModel):
    symbol: str
    name: str | None = None
    family: str | None = None
    species: str
    activities: int


class ReceptorSpectrumReadingOut(BaseModel):
    concept: str = Field(examples=["fruity"])
    category: str | None = Field(default=None, examples=["果香"])
    ligands: int = Field(description="Ligands of this receptor carrying the concept")
    share: float = Field(description="Share of the receptor's described ligands")
    lift: float = Field(
        description="Share divided by the concept's share of the whole index; 1 means average"
    )


class ReceptorSpectrumOut(BaseModel):
    """What the molecules activating one receptor smell of."""

    symbol: str
    family: str | None = None
    species: str
    ligands: int = Field(description="Molecules reported to activate this receptor")
    described: int = Field(description="Of those, how many carry an odour concept")
    readings: list[ReceptorSpectrumReadingOut] = Field(default_factory=list)


class ReceptorActivityDetailOut(BaseModel):
    receptor: str
    cas: str
    molecule: str
    assay: str
    ec50_um: float | None = None
    source: str | None = None


class SensorCurveOut(BaseModel):
    device: str
    channel: str
    sensor_type: str
    cas: str
    model: str
    params: dict[str, float | str]
    r2: float
    n_points: int


class SensorOut(BaseModel):
    device: str
    channel: str
    sensor_type: str
    points: int
    curves: int


class MoleculeSummaryOut(BaseModel):
    cas: str
    preferred_name: str
    formula: str | None = None
    descriptors_zh: list[str] = Field(default_factory=list)
    descriptors_en: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


class MoleculePageOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[MoleculeSummaryOut]


class MoleculeDetailOut(MoleculeSummaryOut):
    iupac_name: str | None = None
    molecular_weight: float | None = None
    smiles: str | None = None
    inchi_key: str | None = None
    zh_name: str | None = Field(
        default=None,
        description="Chinese name supplied by this project (not an upstream fact)",
    )
    en_name: str | None = Field(
        default=None,
        description=(
            "English name supplied by this project where upstream recorded only the CAS "
            "(PubChem's own name for the compound)"
        ),
    )
    cas_aliases: list[str] = Field(
        default_factory=list,
        description="Other CAS numbers that denote the same substance (merged registrations)",
    )
    descriptors: list[MoleculeDescriptorOut] = Field(default_factory=list)
    external_refs: list[SourceRefOut] = Field(default_factory=list)
    hazard: HazardOut | None = Field(
        default=None,
        description="Recorded hazard (odourless but toxic, asphyxiating…), if any record states it",
    )
    detection: list[DetectionMethodOut] = Field(
        default_factory=list,
        description="Instrument classes that can measure it (datasheets, not measurements)",
    )
    receptor_activities: list[ReceptorActivityOut] = Field(default_factory=list)
    sensor_curves: list[SensorCurveOut] = Field(default_factory=list)


class NameResolutionOut(BaseModel):
    """A human-adjudicated mapping from an ambiguous upstream name to a CAS."""

    raw_name: str
    source: str | None = None
    cas: str
    preferred_name: str


class SourceCoverageOut(BaseModel):
    slug: str
    name: str
    records: int
    matched: int
    unmatched: int


class StatsOut(BaseModel):
    molecules: int
    source_records: int
    unmatched_records: int
    multi_source_molecules: int
    cas_aliases: int
    descriptors: int
    concepts: int
    sensors: int
    sensor_points: int
    sensor_curves: int
    receptors: int
    receptor_activities: int
    sources: list[SourceCoverageOut] = Field(default_factory=list)
