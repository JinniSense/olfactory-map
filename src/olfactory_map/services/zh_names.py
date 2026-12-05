"""Propose Chinese names for molecules that only carry an English one.

A Chinese molecule name is a chemistry claim, so nothing here is applied
automatically: it produces proposals for a human to proofread. Two sources, in
order of trust:

1. an established name for a common odorant (香兰素, 柠檬烯, 芳樟醇…);
2. a rule-based reading of a regular chain name (hex-2-enal → 2-己烯醛), which
   is where most of the long tail sits.

Anything else stays unnamed rather than guessed.
"""

from __future__ import annotations

import csv
import io
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Molecule, MoleculeName

ESTABLISHED_ORIGIN = "established"
RULE_ORIGIN = "rule"
SOURCE_ORIGIN = "source"

# Established Chinese names, keyed by the English name without stereo prefixes.
# Only names used by the flavour and fragrance trade are listed: a systematic
# reading of an obscure compound is a different (and weaker) kind of claim.
ESTABLISHED: dict[str, str] = {
    # alcohols and phenols
    "ethanol": "乙醇",
    "benzyl alcohol": "苯甲醇",
    "phenylethyl alcohol": "苯乙醇",
    "2-phenylethanol": "苯乙醇",
    "geraniol": "香叶醇",
    "nerol": "橙花醇",
    "linalool": "芳樟醇",
    "citronellol": "香茅醇",
    "citronellal": "香茅醛",
    "nerolidol": "橙花叔醇",
    "farnesol": "金合欢醇",
    "α-terpineol": "α-松油醇",
    "terpinen-4-ol": "松油烯-4-醇",
    "menthol": "薄荷醇",
    "borneol": "龙脑",
    "isoborneol": "异龙脑",
    "eugenol": "丁香酚",
    "isoeugenol": "异丁香酚",
    "guaiacol": "愈创木酚",
    "4-vinylguaiacol": "4-乙烯基愈创木酚",
    "thymol": "百里香酚",
    "carvacrol": "香芹酚",
    "3-hexenol": "3-己烯醇",
    "2-hexenol": "2-己烯醇",
    "1-octen-3-ol": "1-辛烯-3-醇",
    "acetoin": "乙偶姻",
    "2-methyl-1-butanol": "2-甲基-1-丁醇",
    # aldehydes
    "benzaldehyde": "苯甲醛",
    "cinnamaldehyde": "肉桂醛",
    "phenylacetaldehyde": "苯乙醛",
    "phenylethanal": "苯乙醛",
    "hydrocinnamic alcohol": "3-苯丙醇",
    "eudesmol": "桉叶醇",
    "styrene": "苯乙烯",
    "phenyl cyanide": "苯甲腈",
    "benzonitrile": "苯甲腈",
    "acetophenone": "苯乙酮",
    "salicylaldehyde": "水杨醛",
    "cinnamyl alcohol": "肉桂醇",
    "cinnamyl acetate": "乙酸肉桂酯",
    "benzyl butanoate": "丁酸苄酯",
    "benzyl butyrate": "丁酸苄酯",
    "benzyl salicylate": "水杨酸苄酯",
    "methyl octadecanoate": "十八酸甲酯",
    "methyl stearate": "十八酸甲酯",
    "ethyl octadecanoate": "十八酸乙酯",
    "ethyl stearate": "十八酸乙酯",
    "phenylacetic acid": "苯乙酸",
    "benzoic acid": "苯甲酸",
    "salicylic acid": "水杨酸",
    "oleic acid": "油酸",
    "linoleic acid": "亚油酸",
    "palmitic acid": "十六酸",
    "stearic acid": "十八酸",
    "myristic acid": "十四酸",
    "lauric acid": "十二酸",
    "heptanoic acid": "庚酸",
    "nonanoic acid": "壬酸",
    "isobutyraldehyde": "异丁醛",
    "propionaldehyde": "丙醛",
    "butyraldehyde": "丁醛",
    "lauryl alcohol": "十二醇",
    "citronellyl acetate": "乙酸香茅酯",
    "neryl acetate": "乙酸橙花酯",
    "bornyl acetate": "乙酸龙脑酯",
    "terpinyl acetate": "乙酸松油酯",
    "hexyl acetate": "乙酸己酯",
    "octyl acetate": "乙酸辛酯",
    "propyl acetate": "乙酸丙酯",
    "geranyl butyrate": "丁酸香叶酯",
    "amyl butyrate": "丁酸戊酯",
    "eugenyl acetate": "乙酸丁香酚酯",
    "filbertone": "榛子酮",
    "vanillin": "香兰素",
    "ethylvanillin": "乙基香兰素",
    "ethyl vanillin": "乙基香兰素",
    "anisaldehyde": "茴香醛",
    "heliotropin": "洋茉莉醛",
    "piperonal": "洋茉莉醛",
    "hexanal": "己醛",
    "heptanal": "庚醛",
    "octanal": "辛醛",
    "nonanal": "壬醛",
    "decanal": "癸醛",
    "undecanal": "十一醛",
    "dodecanal": "十二醛",
    "furfural": "糠醛",
    "5-methylfurfural": "5-甲基糠醛",
    "methional": "3-甲硫基丙醛",
    "3-methylbutanal": "3-甲基丁醛",
    "2-methylbutanal": "2-甲基丁醛",
    # ketones
    "2-heptanone": "2-庚酮",
    "2-nonanone": "2-壬酮",
    "2-undecanone": "2-十一酮",
    "2-tridecanone": "2-十三酮",
    "β-damascone": "β-大马酮",
    "β-damascenone": "β-大马酮",
    "nootkatone": "圆柚酮",
    "carvone": "香芹酮",
    "menthone": "薄荷酮",
    "camphor": "樟脑",
    "raspberry ketone": "覆盆子酮",
    "diacetyl": "双乙酰",
    "2,3-butanedione": "双乙酰",
    "mesityl oxide": "异丙叉丙酮",
    "cyclohexanone": "环己酮",
    "safranal": "藏红花醛",
    "cuminaldehyde": "枯茗醛",
    "vanillic acid": "香草酸",
    "furaneol": "呋喃酮",
    "maltol": "麦芽酚",
    "ethyl maltol": "乙基麦芽酚",
    "theaspirane": "茶螺烷",
    # esters and lactones
    "ethyl acetate": "乙酸乙酯",
    "ethyl formate": "甲酸乙酯",
    "ethyl butanoate": "丁酸乙酯",
    "ethyl butyrate": "丁酸乙酯",
    "ethyl hexanoate": "己酸乙酯",
    "ethyl octanoate": "辛酸乙酯",
    "ethyl decanoate": "癸酸乙酯",
    "ethyl lactate": "乳酸乙酯",
    "methyl butanoate": "丁酸甲酯",
    "butyl butanoate": "丁酸丁酯",
    "isoamyl acetate": "乙酸异戊酯",
    "amyl acetate": "乙酸戊酯",
    "benzyl acetate": "乙酸苄酯",
    "phenylethyl acetate": "乙酸苯乙酯",
    "linalyl acetate": "乙酸芳樟酯",
    "geranyl acetate": "乙酸香叶酯",
    "farnesyl acetate": "乙酸金合欢酯",
    "methyl salicylate": "水杨酸甲酯",
    "methyl anthranilate": "邻氨基苯甲酸甲酯",
    "methyl cinnamate": "肉桂酸甲酯",
    "ethyl cinnamate": "肉桂酸乙酯",
    "methyl jasmonate": "茉莉酸甲酯",
    "diethyl succinate": "丁二酸二乙酯",
    "γ-nonalactone": "γ-壬内酯",
    "γ-decalactone": "γ-癸内酯",
    "δ-decalactone": "δ-癸内酯",
    "γ-butyrolactone": "γ-丁内酯",
    "whiskey lactone": "威士忌内酯",
    "oak lactone": "橡木内酯",
    "coumarin": "香豆素",
    "sotolon": "索托隆",
    # terpenes and other hydrocarbons
    "limonene": "柠檬烯",
    "α-phellandrene": "α-水芹烯",
    "α-pinene": "α-蒎烯",
    "β-pinene": "β-蒎烯",
    "camphene": "莰烯",
    "myrcene": "月桂烯",
    "ocimene": "罗勒烯",
    "α-terpinene": "α-松油烯",
    "γ-terpinene": "γ-松油烯",
    "caryophyllene": "石竹烯",
    "humulene": "葎草烯",
    "α-bisabolene": "α-红没药烯",
    "β-bisabolene": "β-红没药烯",
    "farnesene": "金合欢烯",
    "elemene": "榄香烯",
    "cadinene": "杜松烯",
    "valencene": "巴伦西亚橘烯",
    "cubenol": "古巴醇",
    "patchoulol": "广藿香醇",
    # Terpenes named on zh.wikipedia's chemical-formula index pages (C15H24,
    # C15H26O, C10H16, C10H18O), where each name is tied to a CAS that matches the
    # rows in this index. Names that page does not carry stay unlisted on purpose.
    "cubebene": "荜澄茄油烯",
    "copaene": "古巴烯",
    "gurjunene": "古芸烯",
    "selinene": "芹子烯",
    "guaiene": "愈创木烯",
    "cadinol": "杜松醇",
    "zingiberene": "姜烯",
    # Parents that only ever turn up in trace-amount research, written from the
    # conventions the rest of this table follows rather than read off a source page:
    # none of 化源网, ChemicalBook, ChemBK or Wikipedia carries a Chinese name for the
    # 51 rows these unlock, so they stay 未核 until someone checks one. The Chinese
    # trade does use them (大根香叶烯 D, α-木罗烯), the point is that no page here
    # proves it.
    "muurolene": "木罗烯",
    "germacrene": "大根香叶烯",
    "calamenene": "白菖烯",
    "p-menthene": "对薄荷烯",
    "myrtenal": "桃金娘烯醛",
    "piperitol": "胡椒醇",
    "pinocarveol": "松香芹醇",
    "pinenol": "蒎烯醇",
    "piperitone": "胡椒酮",
    "linden ether": "椴树醚",
    "fucoserratene": "墨角藻烯",
    "asaricin": "细辛素",
    "pyrrolizine": "吡咯嗪",
    "bergamotene": "香柑油烯",
    "curcumene": "姜黄烯",
    "carene": "蒈烯",
    "3-carene": "3-蒈烯",
    "thujene": "崖柏烯",
    "sabinene": "香桧烯",
    "sabinene hydrate": "水合香桧烯",
    "cyclocitral": "环柠檬醛",
    "fenchyl alcohol": "葑醇",
    "carveol": "香芹醇",
    "terpineol": "松油醇",
    # The Greek letter is a prefix here, not part of the name: α-/β-ionone are
    # 紫罗兰酮's two isomers. ChemicalBook carries the same CAS under two product
    # names -- "alpha-紫罗酮" and "α-紫罗兰酮", with one identical synonym list --
    # so both are trade spellings; the formal one is preferred and the short one
    # rides along as an alias, together with 香堇酮 (zh.wikipedia's title, since Ion
    # is 香堇菜 and 紫罗兰 is a mistranslation of it).
    "ionone": "紫罗兰酮",
    # sulfur, nitrogen, and the classic "off" notes
    "dimethyl sulfide": "二甲基硫醚",
    "dimethyl disulfide": "二甲基二硫醚",
    "dimethyl trisulfide": "二甲基三硫醚",
    "methanethiol": "甲硫醇",
    "2-furanmethanethiol": "糠基硫醇",
    "indole": "吲哚",
    "skatole": "粪臭素",
    "3-methylindole": "粪臭素",
    "geosmin": "土臭素",
    "2-methylisoborneol": "2-甲基异莰醇",
    # zh.wikipedia titles 1,8-cineole 桉叶油醇; the trade spelling 桉叶油素 and the
    # page's own 1,8-桉树脑 ride along as aliases (see ESTABLISHED_ALIASES).
    "cineole": "桉叶油醇",
    "1,8-cineole": "桉叶油醇",
    "eucalyptol": "桉叶油醇",
    "rose oxide": "玫瑰醚",
    "linalool oxide": "芳樟醇氧化物",
    # zh.wikipedia has both of these as articles (莳萝醚, 葡萄酒内酯).
    "dill ether": "莳萝醚",
    "wine lactone": "葡萄酒内酯",
    # acids
    "acetic acid": "乙酸",
    "butanoic acid": "丁酸",
    "butyric acid": "丁酸",
    "hexanoic acid": "己酸",
    "octanoic acid": "辛酸",
    "decanoic acid": "癸酸",
    "dodecanoic acid": "十二酸",
    "lactic acid": "乳酸",
    "3-methylbutanoic acid": "异戊酸",
    "2-methylbutanoic acid": "2-甲基丁酸",
    "cinnamic acid": "肉桂酸",
    # anise, wood, and assorted
    "anethole": "茴香脑",
    "estragole": "草蒿脑",
    "safrole": "黄樟素",
    "methyl eugenol": "甲基丁香酚",
    "elemicin": "榄香素",
    "myristicin": "肉豆蔻醚",
}

# Trade names that already mean the para isomer, so a p-/4- locant must not be
# stacked on top of them: "p-anisaldehyde" is 茴香醛, never 对-茴香醛 or 对-大茴香醛
# (no source writes either). Any other locant names a different isomer, which this
# name does not cover, so the trade name is refused there.
_SELF_LOCATED = frozenset({"anisaldehyde", "anisyl alcohol", "anethole"})

# Alternative Chinese names a source spells out for the same molecule. Handed to
# the reviewer as a starting point, never applied without them: the sheet keeps an
# `alias_zh` column and `zh-names-import` writes whatever survives proofreading.
ESTABLISHED_ALIASES: dict[str, tuple[str, ...]] = {
    # zh.wikipedia (茴香醛) and ChemicalBook both list these beside the trade name.
    "anisaldehyde": ("大茴香醛", "对甲氧基苯甲醛", "4-甲氧基苯甲醛"),
    # The C15H24 index page carries two spellings for each of these.
    "copaene": ("胡椒烯",),
    "selinene": ("蛇床烯",),
    "guaiene": ("愈创烯",),
    # 紫罗兰酮 is the formal spelling; these are the other two in circulation.
    "ionone": ("紫罗酮", "香堇酮"),
    "cineole": ("桉叶油素", "1,8-桉树脑"),
    "1,8-cineole": ("桉叶油素", "1,8-桉树脑"),
    "eucalyptol": ("桉叶油素", "1,8-桉树脑"),
    # Trade spellings the fragrance trade uses beside the systematic ester name.
    "hexenyl acetate": ("乙酸叶醇酯", "乙酸-3-己烯酯"),
    "(z)-3-hexenyl-2-methylbutanoate": ("2-甲基丁酸叶醇酯",),
    "geranyl isovalerate": ("异戊酸香叶酯",),
    "linalyl isovalerate": ("异戊酸芳樟酯",),
    "citronellyl isobutyrate": ("异丁酸香茅酯",),
    # The systematic spelling of a retained trade name, kept so a search for either
    # form finds the row.
    "citronellal": ("3,7-二甲基-6-辛烯醛",),
    "mesityl oxide": ("4-甲基-3-戊烯-2-酮", "甲基异丙烯基酮"),
    "cuminaldehyde": ("对异丙基苯甲醛", "枯醛"),
    "safranal": ("2,6,6-三甲基环己-1,3-二烯-1-甲醛",),
    "vanillic acid": ("4-羟基-3-甲氧基苯甲酸",),
}


@lru_cache(maxsize=1)
def _english_index() -> dict[str, frozenset[str]]:
    """Chinese name -> the English names this project's own table spells for it.

    Built by inversion because the direction varies: several English names share one
    Chinese one (紫罗兰酮 covers ionone and its α/β isomers), and the reverse lookup is
    what lets a source's spelling be checked against a name already trusted here.
    """
    index: dict[str, set[str]] = {}
    for english, chinese in ESTABLISHED.items():
        index.setdefault(chinese, set()).add(english)
    for english, aliases in ESTABLISHED_ALIASES.items():
        for alias in aliases:
            index.setdefault(alias, set()).add(english)
    return {chinese: frozenset(names) for chinese, names in index.items()}


def english_names_for(chinese: str | None) -> frozenset[str]:
    """The English names behind a Chinese name, empty when the table has none."""
    if not chinese:
        return frozenset()
    return _english_index().get(chinese.strip(), frozenset())


# Where each name was actually checked. Keys are the English name exactly as the row
# carries it, because a source that documents 香芹醇 does not document 顺式-香芹醇:
# when only the parent is on the page, the stereo prefix in front of it is our own
# step, and the row reads "维基/构造". Rule-derived rows say 构造 by definition;
# established names missing here say 未核 -- written from knowledge, not yet checked.
PROVENANCE: dict[str, str] = {
    # whole names, checked against the source named
    "farnesol": "GB 2760",
    "farnesene": "GB 2760",
    "farnesyl acetate": "GB 2760",
    "p-anisaldehyde": "维基/ChemicalBook",
    "α-ionone": "维基/ChemicalBook",
    "ionone": "维基/ChemicalBook",
    "eudesmol": "维基",
    "α-cubebene": "维基",
    "β-cubebene": "维基",
    "α-copaene": "维基",
    "β-selinene": "维基",
    "γ-selinene": "维基",
    "α-guaiene": "维基",
    "β-guaiene": "维基",
    "α-cadinol": "维基",
    "α-zingiberene": "维基",
    "(E)-α-bergamotene": "维基",
    "α-curcumene": "维基",
    "β-carene": "维基",
    "α-thujene": "维基",
    "β-cyclocitral": "维基",
    "β-terpineol": "维基",
    "humulene": "维基",
    "caryophyllene": "维基",
    "elemene": "维基",
    "patchoulol": "维基",
    "valencene": "维基",
    "α-pinene": "维基",
    "β-pinene": "维基",
    "α-terpinene": "维基",
    "γ-terpinene": "维基",
    "α-terpineol": "维基",
    "dill ether": "维基",
    "wine lactone": "维基",
    # parents only: these pages name 香芹醇, 水合香桧烯 and the like without the
    # stereo the row's own English name carries
    "carveol": "维基",
    "sabinene hydrate": "维基",
    "carene": "维基",
    "3-carene": "维基",
    "gurjunene": "维基",
    "cadinene": "维基",
    "fenchyl alcohol": "维基",
    "terpineol": "维基",
    # zh.wikipedia has a page (or a redirect) for each of these trade names.
    "citronellal": "维基",
    "cyclohexanone": "维基",
    "cuminaldehyde": "维基",
    "safranal": "维基",
    "mesityl oxide": "维基",
    # 香草酸 follows 香草醛 by the same 醛/酸 pair, so it is composed, not quoted.
    "vanillic acid": "构造",
}
DEFAULT_PROVENANCE = "未核"

# The cells a reviewer decides; everything else on the sheet is ours to compute.
_REVIEWED_FIELDS = ("suggested_zh", "alias_zh", "provenance", "note", "confidence")
_TIERS = ("high", "medium", "low")

# Where the CAS, not the upstream name, settled what the record is (see _CAS_NAMES).
_CAS_PROVENANCE: dict[str, str] = {
    "123123-38-6": "PubChem",
}

_CHAINS = {
    "meth": "甲",
    "eth": "乙",
    "prop": "丙",
    "but": "丁",
    "pent": "戊",
    "hex": "己",
    "hept": "庚",
    "oct": "辛",
    "non": "壬",
    "dec": "癸",
    "undec": "十一",
    "dodec": "十二",
    "tridec": "十三",
    "tetradec": "十四",
    "pentadec": "十五",
    "hexadec": "十六",
    "heptadec": "十七",
    "octadec": "十八",
}
_ROOT_ALTS = "|".join(sorted(_CHAINS, key=len, reverse=True))
_ROOT = f"(?P<root>{_ROOT_ALTS})"

# Locants keep their numbers, which is how Chinese flavour chemistry writes these
# names (2-己烯醛, not 己-2-烯醛). Both the trade spelling (2-hexenal) and the
# IUPAC spelling (hex-2-enal) appear in the index.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(rf"^(?P<a>\d+),(?P<b>\d+)-(?P<root>{_ROOT_ALTS})dienal$"), "{a},{b}-{root}二烯醛"),
    (
        re.compile(rf"^(?P<root>{_ROOT_ALTS})a-(?P<a>\d+),(?P<b>\d+)-dienal$"),
        "{a},{b}-{root}二烯醛",
    ),
    (re.compile(rf"^(?P<a>\d+)-(?P<root>{_ROOT_ALTS})enal$"), "{a}-{root}烯醛"),
    (re.compile(rf"^(?P<root>{_ROOT_ALTS})-(?P<a>\d+)-enal$"), "{a}-{root}烯醛"),
    (re.compile(rf"^(?P<a>\d+)-(?P<root>{_ROOT_ALTS})enol$"), "{a}-{root}烯醇"),
    (
        re.compile(rf"^(?P<root>{_ROOT_ALTS})-(?P<a>\d+)-en-(?P<b>\d+)-ol$"),
        "{a}-{root}烯-{b}-醇",
    ),
    (re.compile(rf"^(?P<a>\d+)-(?P<root>{_ROOT_ALTS})anol$"), "{a}-{root}醇"),
    (re.compile(rf"^(?P<root>{_ROOT_ALTS})an-(?P<a>\d+)-ol$"), "{a}-{root}醇"),
    (
        re.compile(rf"^(?P<p>\d+)-methyl(?P<root>{_ROOT_ALTS})an-(?P<a>\d+)-ol$"),
        "{p}-甲基-{a}-{root}醇",
    ),
    (re.compile(rf"^(?P<root>{_ROOT_ALTS})anal$"), "{root}醛"),
    (re.compile(rf"^(?P<a>\d+)-(?P<root>{_ROOT_ALTS})anone$"), "{a}-{root}酮"),
    (re.compile(rf"^(?P<root>{_ROOT_ALTS})an-(?P<a>\d+)-one$"), "{a}-{root}酮"),
    (re.compile(rf"^(?P<root>{_ROOT_ALTS})anoic acid$"), "{root}酸"),
    (re.compile(rf"^(?P<a>\d+)-(?P<root>{_ROOT_ALTS})enoic acid$"), "{a}-{root}烯酸"),
    (re.compile(rf"^(?P<root>{_ROOT_ALTS})-(?P<a>\d+)-enoic acid$"), "{a}-{root}烯酸"),
    (
        re.compile(rf"^(?P<a>\d+)-(?P<alkyl>{_ROOT_ALTS})enyl (?P<root>{_ROOT_ALTS})anoate$"),
        "{root}酸{stereo}{a}-{alkyl}烯酯",
    ),
    (
        re.compile(rf"^(?P<alkyl>{_ROOT_ALTS})yl (?P<root>{_ROOT_ALTS})anoate$"),
        "{root}酸{stereo}{alkyl}酯",
    ),
    (
        re.compile(rf"^(?P<alkyl>{_ROOT_ALTS})yl (?P<root>{_ROOT_ALTS})enoate$"),
        "{root}烯酸{stereo}{alkyl}酯",
    ),
)

# Trade-style esters: "butyl acetate" → 乙酸丁酯, where the acid keeps its common
# name instead of an "-oate" ending.
_ESTER_ACIDS = {
    "acetate": "乙酸",
    "formate": "甲酸",
    "propionate": "丙酸",
    "butyrate": "丁酸",
    "isobutyrate": "异丁酸",
    "valerate": "戊酸",
    "isovalerate": "异戊酸",
    "benzoate": "苯甲酸",
    "phenylacetate": "苯乙酸",
    "cinnamate": "肉桂酸",
    "salicylate": "水杨酸",
    "lactate": "乳酸",
    "tiglate": "惕各酸",
    "crotonate": "巴豆酸",
    "octadecanoate": "十八酸",
    "stearate": "十八酸",
    "octadecenoate": "十八烯酸",
    "hexadecanoate": "十六酸",
    "palmitate": "十六酸",
    "tetradecanoate": "十四酸",
    "myristate": "十四酸",
    "dodecanoate": "十二酸",
    "laurate": "十二酸",
    "nonanoate": "壬酸",
    "heptanoate": "庚酸",
    "pentanoate": "戊酸",
}
_TRADE_ESTER = re.compile(r"^(?P<alkyl>[a-z][a-z-]*)yl (?P<acid>[a-z]+)$")

# γ-/δ-lactones: 5-butyloxolan-2-one is the γ-lactone of the 8-carbon acid, i.e.
# γ-辛内酯. The ring contributes four carbons for γ (five for δ), the side chain
# the rest -- so the Chinese name needs the total, not the substituent.
_LACTONE = re.compile(r"^(?P<loc>[56])-(?P<alkyl>[a-z]+)ox(?:olan|an)-2-one$")
_ALKYL_CARBONS = {
    "methyl": 1,
    "ethyl": 2,
    "propyl": 3,
    "butyl": 4,
    "pentyl": 5,
    "hexyl": 6,
    "heptyl": 7,
    "octyl": 8,
    "nonyl": 9,
    "decyl": 10,
}
_LACTONE_NUMERALS = {
    5: "戊",
    6: "己",
    7: "庚",
    8: "辛",
    9: "壬",
    10: "癸",
    11: "十一",
    12: "十二",
    13: "十三",
    14: "十四",
}


def _render_lactone(name: str, stereo: str) -> str | None:
    match = _LACTONE.match(name)
    if match is None:
        return None
    carbons = _ALKYL_CARBONS.get(match.group("alkyl"))
    if carbons is None:
        return None
    ring = 4 if match.group("loc") == "5" else 5
    numeral = _LACTONE_NUMERALS.get(carbons + ring)
    if numeral is None:
        return None
    prefix = "γ" if ring == 4 else "δ"
    return f"{stereo}{prefix}-{numeral}内酯"


_LEADING = re.compile(
    r"^\s*(?:\((?P<sign>[+\-±])\)-|\((?P<desig>[^()]+)\)-|(?P<cis>cis|trans)-"
    r"|(?:(?P<epi_locant>\d+[a-z]?(?:,\d+[a-z]?)*)-)?(?P<epi>epi)-"
    r"|(?P<greek>alpha|beta|gamma|delta|epsilon|omega|[α-ω])-"
    r"|(?P<locant>[pom])-|(?P<normal>n)-)",
    re.IGNORECASE,
)

_GREEK: dict[str, str] = {
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "omega": "ω",
}


def _greek(token: str) -> str:
    return _GREEK.get(token.lower(), token)


_LOCANTS = {"p": "对-", "o": "邻-", "m": "间-"}


def _is_stereo_designator(text: str) -> bool:
    """True for (E), (2E,4E), (R), (2S,4aR,8aR) -- not for (epoxymethylbutyl)."""
    core = re.sub(r"[0-9,\sab]", "", text)
    return bool(core) and set(core.upper()) <= {"E", "Z", "R", "S"}


# Fallback for names built only from known pieces (2,5-dimethylpyrazine →
# 2,5-二甲基吡嗪). Substitution is all-or-nothing: if any Latin letters survive,
# the name is left unnamed rather than half-translated.
_FRAGMENTS: tuple[tuple[str, str], ...] = tuple(
    sorted(
        {
            # multipliers, then substituents
            "dimethyl": "二甲基",
            "trimethyl": "三甲基",
            "tetramethyl": "四甲基",
            "diethyl": "二乙基",
            "methyl": "甲基",
            "ethyl": "乙基",
            "propyl": "丙基",
            "butyl": "丁基",
            "pentyl": "戊基",
            "hexyl": "己基",
            "isopropyl": "异丙基",
            "isobutyl": "异丁基",
            "tert-butyl": "叔丁基",
            "sec-butyl": "仲丁基",
            # Bornyl esters read 某酸龙脑酯: the -yl becomes 龙脑, not 龙脑基, which
            # the trade-ester rule handles by dropping the trailing 基.
            "isobornyl": "异龙脑基",
            "bornyl": "龙脑基",
            # Terpene alcohols whose Chinese names the fragrance trade fixed long ago.
            "dihydrocarvyl": "二氢香芹基",
            "carvyl": "香芹基",
            "isopulegyl": "异蒲勒基",
            "dihydroterpinyl": "二氢松油基",
            "terpinyl": "松油基",
            "menthyl": "薄荷基",
            "phenethyl": "苯乙基",
            "methoxy": "甲氧基",
            "ethoxy": "乙氧基",
            "hydroxy": "羟基",
            "oxo": "氧代",
            "amino": "氨基",
            "chloro": "氯",
            "fluoro": "氟",
            "bromo": "溴",
            "iodo": "碘",
            "nitro": "硝基",
            "mercapto": "巯基",
            "sulfanyl": "硫基",
            "methylthio": "甲硫基",
            "acetyl": "乙酰基",
            "formyl": "甲酰基",
            "vinyl": "乙烯基",
            "ethenyl": "乙烯基",
            "propenyl": "丙烯基",
            "isopropenyl": "异丙烯基",
            "phenyl": "苯基",
            "benzyl": "苄基",
            # rings
            "pyrazine": "吡嗪",
            "pyrazin": "吡嗪",
            "pyridine": "吡啶",
            "pyridin": "吡啶",
            "pyrimidine": "嘧啶",
            "pyrimidin": "嘧啶",
            "pyrrolidine": "吡咯烷",
            "tetrahydropyridine": "四氢吡啶",
            "tetrahydropyridin": "四氢吡啶",
            "dihydropyridine": "二氢吡啶",
            "dihydropyridin": "二氢吡啶",
            "tetrahydropyran": "四氢吡喃",
            "oxirane": "环氧乙烷",
            "ethanone": "乙酮",
            "thiazole": "噻唑",
            "thiazol": "噻唑",
            "oxazole": "噁唑",
            "oxazol": "噁唑",
            "imidazole": "咪唑",
            "imidazol": "咪唑",
            "indole": "吲哚",
            "indol": "吲哚",
            "yl": "基",
            "pyrroline": "吡咯啉",
            "pyrrole": "吡咯",
            "furan": "呋喃",
            "thiophene": "噻吩",
            "terpinene": "松油烯",
            "phellandrene": "水芹烯",
            "quinoline": "喹啉",
            "naphthalene": "萘",
            "benzene": "苯",
            "anisole": "苯甲醚",
            "phenol": "酚",
            "aniline": "苯胺",
            "toluene": "甲苯",
            # functional groups
            "anisaldehyde": "大茴香醛",
            "benzaldehyde": "苯甲醛",
            "cinnamaldehyde": "肉桂醛",
            "acetaldehyde": "乙醛",
            "ethanal": "乙醛",
            "aldehyde": "醛",
            "anone": "酮",
            "one": "酮",
            "ol": "醇",
            "oxide": "氧化物",
            "disulfide": "二硫醚",
            "trisulfide": "三硫醚",
            "sulfide": "硫醚",
            "thiol": "硫醇",
            "lactone": "内酯",
            "ether": "醚",
            "amine": "胺",
            "nitrile": "腈",
            **{f"{root}ane": f"{zh}烷" for root, zh in _CHAINS.items()},
            **{f"{root}ene": f"{zh}烯" for root, zh in _CHAINS.items()},
            **{f"{root}anal": f"{zh}醛" for root, zh in _CHAINS.items()},
            **{f"{root}enal": f"{zh}烯醛" for root, zh in _CHAINS.items()},
            **{f"{root}enol": f"{zh}烯醇" for root, zh in _CHAINS.items()},
            **{f"{root}anol": f"{zh}醇" for root, zh in _CHAINS.items()},
            **{f"{root}anone": f"{zh}酮" for root, zh in _CHAINS.items()},
            "epoxy": "环氧",
        }.items(),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
)


@dataclass(frozen=True, slots=True)
class ZhNameProposal:
    """One suggested Chinese name, and how it was produced."""

    zh: str
    origin: str
    confidence: str
    note: str = ""


def split_stereo(name: str) -> tuple[list[str], str]:
    """Split leading stereo descriptors off an English molecule name."""
    descriptors: list[str] = []
    rest = name.strip()
    while True:
        match = _LEADING.match(rest)
        if not match:
            break
        designators = match.group("desig")
        if designators is not None and not _is_stereo_designator(designators):
            # A leading bracketed substituent, not a stereo descriptor: leave it
            # in the name so the fragment pass can translate it.
            break
        rest = rest[match.end() :].strip()
        sign = match.group("sign")
        designators = match.group("desig")
        cis = match.group("cis")
        epi = match.group("epi")
        epi_locant = match.group("epi_locant")
        greek = match.group("greek")
        locant = match.group("locant")
        normal = match.group("normal")
        if designators:
            descriptors.append(
                designators.upper() if designators.lower() in {"e", "z"} else designators
            )
        elif sign:
            descriptors.append(f"({sign})")
        elif cis:
            descriptors.append("顺式" if cis.lower() == "cis" else "反式")
        elif epi:
            # 10-epi-γ-eudesmol is 10-表-γ-桉叶醇: "epi" flips one centre and keeps
            # the locant in front of it, the way Chinese names write it.
            descriptors.append(f"{epi_locant}-表-" if epi_locant else "表-")
        elif greek:
            descriptors.append(_greek(greek))
        elif locant:
            descriptors.append(_LOCANTS[locant.lower()])
        elif normal:
            descriptors.append("正-")
    return descriptors, rest


_EZ_TOKENS = re.compile(r"^\d*[EZ](?:,\d*[EZ])*$")


def _is_ez_designators(descriptor: str) -> bool:
    return bool(_EZ_TOKENS.match(descriptor.upper()))


def _ez_chinese(descriptor: str) -> str:
    """(2E,4E) stays as locants; (E,E) becomes 反式,反式 -- both are Chinese usage."""
    tokens = [token.strip().upper() for token in descriptor.split(",")]
    locanted = any(token[:-1].isdigit() for token in tokens)
    if locanted:
        return "(" + ",".join(tokens) + ")-"
    words = ["反式" if token.endswith("E") else "顺式" for token in tokens]
    return ",".join(words) + "-"


def _stereo_prefix(descriptors: list[str]) -> str:
    parts: list[str] = []
    for descriptor in descriptors:
        if descriptor in {"E", "Z"} or _is_ez_designators(descriptor):
            parts.append(_ez_chinese(descriptor))
        elif descriptor in {"顺式", "反式"} or descriptor in _GREEK.values():
            parts.append(f"{descriptor}-")
        elif descriptor.startswith("(") and descriptor.endswith(")"):
            # (±) and (R)-style descriptors are already complete.
            parts.append(f"{descriptor}-")
        elif descriptor.endswith("-"):
            parts.append(descriptor)
        else:
            parts.append(f"({descriptor})-")
    return "".join(parts)


def _ez_letters(descriptors: list[str]) -> list[str]:
    letters: list[str] = []
    for descriptor in descriptors:
        for token in descriptor.upper().split(","):
            if token and token[-1] in {"E", "Z"}:
                letters.append(token[-1])
    return letters


def _stereo_upgrade(english: str, iupac: str) -> list[str] | None:
    """Take the IUPAC stereo when it is more specific than the English label.

    The index calls 106-28-5 "(E)-farnesol" while its structure is (2E,6E): two
    double bonds, both trans. Naming that 反式-金合欢醇 loses one of them, so the
    structure wins here the same way it does for the base name.
    """
    english_stereo, _ = split_stereo(english)
    iupac_stereo, _ = split_stereo(iupac)
    english_letters = _ez_letters(english_stereo)
    iupac_letters = _ez_letters(iupac_stereo)
    if not english_letters or not iupac_letters:
        return None
    if len(iupac_letters) <= len(english_letters):
        return None
    remaining = list(iupac_letters)
    for letter in english_letters:
        if letter in remaining:
            remaining.remove(letter)
        else:
            return None
    return iupac_stereo


def _translate_fragments(name: str) -> str | None:
    """Translate a name made only of known pieces, or give up.

    Leftover Latin letters mean the name has structure this table does not cover;
    returning half a translation would be worse than returning nothing.
    """
    text = name
    for fragment, zh in _FRAGMENTS:
        if fragment in text:
            text = text.replace(fragment, zh)
    if re.search(r"[A-Za-z]", text) or text == name:
        return None
    return text


def _render_epoxy_enal(name: str) -> str | None:
    """``epoxy-2-nonenal`` is (E)-4,5-epoxy-(E)-2-nonenal, not just 环氧-2-壬烯醛.

    The epoxide always sits two and three positions past the double bond, so the
    locants are computable: non-2-enal is C1(CHO)=C2-C3=C4-C5, and the ring closes
    across C4-C5. Dropping them, which the fragment table did, named a family
    without saying where the oxygen was.
    """
    match = _EPOXY_ENAL.match(name)
    if match is None:
        return None
    root = _CHAINS.get(match.group("root"))
    if root is None:
        return None
    locant = int(match.group("loc"))
    return f"{locant + 2},{locant + 3}-环氧-{locant}-{root}烯醛"


_EPOXY_ENAL = re.compile(rf"^epoxy-(?P<loc>\d+)-(?P<root>{_ROOT_ALTS})enal$")


def _render_rule(name: str, stereo: str) -> str | None:
    """Read a regular chain name; ``{stereo}`` in a template places the prefix."""
    epoxy = _render_epoxy_enal(name)
    if epoxy:
        return f"{stereo}{epoxy}"

    for pattern, template in _RULES:
        match = pattern.match(name)
        if match is None:
            continue
        fields = {
            key: _CHAINS.get(value, value) if value is not None else ""
            for key, value in match.groupdict().items()
        }
        if "{stereo}" in template:
            return template.format(stereo=stereo, **fields)
        return f"{stereo}{template.format(**fields)}"

    trade = _TRADE_ESTER.match(name)
    if trade is not None:
        acid = _ESTER_ACIDS.get(trade.group("acid"))
        alkyl = _translate_fragments(f"{trade.group('alkyl')}yl")
        if acid and alkyl:
            return f"{acid}{stereo}{alkyl.removesuffix('基')}酯"
    chain = _render_chain_name(name)
    if chain:
        return f"{stereo}{chain}"
    return None


# Substituted open chains: 3,7-dimethyloct-6-enal is 3,7-二甲基-6-辛烯醛. The
# locants stay in front of the part they modify, which is how the flavour trade
# writes these (2-己烯醛), and every piece has to be a word this table knows.
_CHAIN_SUBSTITUENTS = {
    "methylidene": "亚甲基",
    "isopropyl": "异丙基",
    "tert-butyl": "叔丁基",
    "sec-butyl": "仲丁基",
    "methyl": "甲基",
    "ethyl": "乙基",
    "propyl": "丙基",
    "butyl": "丁基",
    "pentyl": "戊基",
    "hexyl": "己基",
    "methoxy": "甲氧基",
    "ethoxy": "乙氧基",
    "hydroxy": "羟基",
    # -OOH: 过氧氢基 is the Chinese for hydroperoxy; the peroxy oxygen is what makes
    # it different from a plain 羟基 and it must not be dropped.
    "hydroperoxy": "过氧氢基",
    "sulfanyl": "巯基",
    "methylsulfanyl": "甲硫基",
    "isothiocyanato": "异硫氰基",
    "amino": "氨基",
    "oxo": "氧代",
    "ethenyl": "乙烯基",
}
_SUB_PREFIX = re.compile(
    r"^(?P<locs>\d+(?:,\d+)*)-(?P<mult>di|tri|tetra)?(?P<sub>"
    + "|".join(sorted(_CHAIN_SUBSTITUENTS, key=len, reverse=True))
    + r")-?"
)
_SUB_MULTIPLIER = {None: 1, "di": 2, "tri": 3, "tetra": 4}
_SUB_MULTIPLIER_ZH = {None: "", "di": "二", "tri": "三", "tetra": "四"}
_CHAIN_PARENT = re.compile(
    r"^(?P<root>[a-z]+?)(?:an|a)?"
    r"(?:-(?P<dlocs>\d+(?:,\d+)*)-(?P<unsat>dien|en|yn))?"
    r"(?:-(?P<floc>\d+))?-?"
    r"(?P<suffix>edioic acid|dioic acid|oic acid|one|ol|al|e)$"
)
_UNSAT_ZH = {"dien": "二烯", "en": "烯", "yn": "炔"}
_SUFFIX_ZH = {
    "edioic acid": "二酸",
    "dioic acid": "二酸",
    "oic acid": "酸",
    "one": "酮",
    "ol": "醇",
    "al": "醛",
    "e": "",
}


def _render_chain_name(name: str) -> str | None:
    """Read one substituted straight chain, or give up.

    Only names that actually carry a substituent come through here; the
    unsubstituted skeletons are already covered by ``_RULES``. Everything else --
    rings, ethers, several functional groups -- is refused rather than guessed.
    """
    rest = name
    pieces: list[str] = []
    while True:
        prefix = _SUB_PREFIX.match(rest)
        if prefix is None:
            break
        locs = prefix.group("locs").split(",")
        if len(locs) != _SUB_MULTIPLIER[prefix.group("mult")]:
            return None
        pieces.append(
            f"{prefix.group('locs')}-"
            f"{_SUB_MULTIPLIER_ZH[prefix.group('mult')]}{_CHAIN_SUBSTITUENTS[prefix.group('sub')]}"
        )
        rest = rest[prefix.end() :]
    parent = _CHAIN_PARENT.match(rest)
    if parent is None:
        return None
    root = _CHAINS.get(parent.group("root"))
    if root is None:
        return None
    unsat = parent.group("unsat")
    floc = parent.group("floc")
    suffix = parent.group("suffix")
    if not unsat and ((suffix == "e" and not pieces) or len(parent.group("dlocs") or "")):
        # A bare -e with no substituent is a plain alkane, which ``_RULES`` already
        # names; a double-bond locant with no 烯 has nothing to hang on. Neither is
        # read here. A substituted alkane (1-isothiocyanato-4-methylsulfanylbutane)
        # is a real name, so it does come through.
        return None
    if unsat:
        # 十一碳二烯, not 十一二烯: a multi-character numeral needs 碳 to stay
        # readable, the way 十一醛 becomes 十一碳烯醛 in the fuller names.
        carbon = "碳" if len(root) > 1 else ""
        pieces.append(f"{parent.group('dlocs')}-{root}{carbon}{_UNSAT_ZH[unsat]}")
        if floc:
            pieces.append(f"{floc}-{_SUFFIX_ZH[suffix]}")
            return _join_chain(pieces)
    elif floc and suffix in {"ol", "one"}:
        # 1-辛醇 puts the -ol locant before the parent; the alkene spelling keeps
        # it after (3-己烯-1-醇), which is what the sheet already uses.
        pieces.append(f"{floc}-{root}")
    elif floc:
        return None
    else:
        # A substituted alkane keeps its 烷: 1-异硫氰基-4-甲硫基丁烷, not …丁.
        pieces.append(f"{root}烷" if suffix == "e" else root)
    return _join_chain(pieces) + _SUFFIX_ZH[suffix]


def _join_chain(pieces: list[str]) -> str:
    """A bare parent takes the substituents directly (3,5,5-三甲基己醛);
    a locanted one needs the separator (3,7-二甲基-6-辛烯醛)."""
    if len(pieces) == 1:
        return pieces[0]
    head = "-".join(pieces[:-1])
    tail = pieces[-1]
    return f"{head}-{tail}" if tail[:1].isdigit() else f"{head}{tail}"


_ESTER_NAME = re.compile(r"^(?:\[(?P<wrapped>.+?)\]|(?P<plain>[a-z0-9,-]+)) (?P<acid>[a-z0-9,-]+)$")
_ALKAN_LYL = re.compile(r"^(?P<root>[a-z]+)an-(?P<loc>\d+)-yl$")
_SUBSTITUTED_ACID = re.compile(
    r"^(?P<loc>\d+)-(?P<sub>methyl|ethyl|propyl|hydroxy|methoxy|amino|sulfanyl|oxo)"
    r"(?P<acid>[a-z]+oate)$"
)
_SUBSTITUENTS = {
    "methyl": "甲基",
    "ethyl": "乙基",
    "propyl": "丙基",
    "hydroxy": "羟基",
    "methoxy": "甲氧基",
    "amino": "氨基",
    "sulfanyl": "巯基",
    "oxo": "氧代",
}


def _acid_chinese(word: str) -> str | None:
    known = _ESTER_ACIDS.get(word)
    if known:
        return known
    chain = re.match(r"^(?P<root>[a-z]+)anoate$", word)
    if chain is not None and chain.group("root") in _CHAINS:
        return f"{_CHAINS[chain.group('root')]}酸"
    substituted = _SUBSTITUTED_ACID.match(word)
    if substituted is not None:
        base = _acid_chinese(substituted.group("acid"))
        if base:
            return f"{substituted.group('loc')}-{_SUBSTITUENTS[substituted.group('sub')]}{base}"
    # 3,7-dimethylocta-2,6-dienoate is the dimethyl ester of 3,7-dimethylocta-2,6-
    # dienoic acid, so the same composer reads it once the ending is spelled out.
    if word.endswith("oate"):
        composed = _render_chain_name(f"{word[:-4]}oic acid")
        if composed:
            return composed
    return None


_RETAINED_RADICALS = {
    "3,7-dimethylocta-2,6-dienyl": "香叶",
    "3,7-dimethylocta-1,6-dien-3-yl": "芳樟",
    "3,7-dimethyloct-6-enyl": "香茅",
    "3,7,11-trimethyldodeca-1,6,10-trien-3-yl": "橙花叔",
    "3-phenylprop-2-enyl": "肉桂",
    "isopropyl": "异丙",
    "isobutyl": "异丁",
    "sec-butyl": "仲丁",
    "tert-butyl": "叔丁",
    "propan-2-yl": "异丙",
    "prop-2-enyl": "烯丙",
    "prop-2-en-1-yl": "烯丙",
    # Aromatic radicals keep the locant the trade name leaves out: 苯乙 alone means
    # the 2-isomer, so the 1-isomer has to say 1-苯乙.
    "benzyl": "苄",
    "2-phenylethyl": "苯乙",
    "1-phenylethyl": "1-苯乙",
    "3-phenylpropyl": "3-苯丙",
    "(4-methoxyphenyl)methyl": "4-甲氧基苄",
    "2-phenoxyethyl": "2-苯氧乙",
    # 异戊酯 / 异丁酯 are the names the trade uses for the iso pair.
    "3-methylbutyl": "异戊",
    "2-methylpropyl": "异丁",
    "2-methylbutyl": "2-甲基丁",
    "3-methylbut-2-enyl": "异戊烯",
}


def _alcohol_chinese(word: str) -> str | None:
    """The alkyl part of an ester name, already reduced to what precedes 酯."""
    if word in _RETAINED_RADICALS:
        return _RETAINED_RADICALS[word]
    alkenyl = re.match(r"^(?P<root>[a-z]+)-(?P<loc>\d+)-enyl$", word)
    if alkenyl is not None and alkenyl.group("root") in _CHAINS:
        return f"{alkenyl.group('loc')}-{_CHAINS[alkenyl.group('root')]}烯"
    branched = _ALKAN_LYL.match(word)
    if branched is not None and branched.group("root") in _CHAINS:
        return f"{branched.group('loc')}-{_CHAINS[branched.group('root')]}"
    # One substituent on a plain chain: 3-sulfanylhexyl is 3-巯基己, so
    # 3-mercaptohexyl acetate reads 乙酸-3-巯基己酯.
    substituted = re.match(r"^(?P<loc>\d+)-(?P<rest>[a-z]+)yl$", word)
    if substituted is not None:
        rest = substituted.group("rest")
        for sub, zh in _SUBSTITUENTS.items():
            root = rest[len(sub) :]
            if rest.startswith(sub) and root in _CHAINS:
                return f"{substituted.group('loc')}-{zh}{_CHAINS[root]}"
    if word.endswith("yl") and word[:-2] in _CHAINS:
        return _CHAINS[word[:-2]]
    return None


def _render_ester(name: str, stereo: str) -> str | None:
    """<alcohol> <acid> in English is <acid><alcohol>酯 in Chinese.

    Only the parts we can read with certainty are taken: a plain, simply branched or
    retained radical on one side (香叶, 芳樟, 香茅, 橙花叔, 肉桂), a straight or
    methyl/ethyl/hydroxy-substituted acid on the other. Bracketed radicals are read
    after the brackets are stripped, and a single (E)/(Z) in front of a plain chain
    becomes 反式/顺式 -- a retained name already implies its own stereo.
    """
    match = _ESTER_NAME.match(name)
    if match is None:
        return _render_alkyl_ester(name, stereo)
    acid = _acid_chinese(match.group("acid"))
    if not acid:
        return None
    alcohol_word = match.group("wrapped") or match.group("plain")
    descriptor = re.match(
        r"^\((?P<designators>[0-9ez,]+)\)-(?P<rest>.+)$", alcohol_word, re.IGNORECASE
    )
    stereo_zh = ""
    rest = alcohol_word
    if descriptor is not None:
        rest = descriptor.group("rest")
        tokens = descriptor.group("designators").upper().split(",")
        if len(tokens) == 1 and tokens[0][-1] in {"E", "Z"}:
            stereo_zh = "反式" if tokens[0][-1] == "E" else "顺式"
    alcohol = _alcohol_chinese(rest)
    if not alcohol:
        return None
    if rest in _RETAINED_RADICALS:
        # 香叶 already means the (2E) radical; adding 反式 would be redundant.
        stereo_zh = ""
    # 乙酸-3-辛酯: a locant needs a separator, a plain radical does not (乙酸己酯).
    separator = "-" if alcohol[:1].isdigit() else ""
    return f"{acid}{stereo}{stereo_zh}{separator}{alcohol}酯"


# "methyl 3,7-dimethylocta-2,6-dienoate" names the ester from the acid side, the
# same way an IUPAC name does. Only the six simple alkyl groups are read here, and
# a stereocentre on the acid (2S) is refused rather than silently dropped.
_ALKYL_ESTER = re.compile(
    r"^(?P<alkyl>methyl|ethyl|propyl|isopropyl|butyl|pentyl|hexyl) (?P<acid>\S+)$"
)
_ALKYL_ESTER_ZH = {
    "methyl": "甲",
    "ethyl": "乙",
    "propyl": "丙",
    "isopropyl": "异丙",
    "butyl": "丁",
    "pentyl": "戊",
    "hexyl": "己",
}


def _render_alkyl_ester(name: str, stereo: str) -> str | None:
    match = _ALKYL_ESTER.match(name)
    if match is None:
        return None
    acid_word = match.group("acid")
    lead = ""
    descriptor = re.match(
        r"^\((?P<designators>[0-9ez,]+)\)-(?P<rest>.+)$", acid_word, re.IGNORECASE
    )
    if descriptor is not None:
        tokens = descriptor.group("designators").upper().split(",")
        if len(tokens) != 1 or tokens[0][-1] not in {"E", "Z"}:
            return None
        lead = "反式" if tokens[0][-1] == "E" else "顺式"
        acid_word = descriptor.group("rest")
    acid = _acid_chinese(acid_word)
    if not acid:
        return None
    prefix = f"{lead}-" if lead else ""
    return f"{prefix}{acid}{stereo}{_ALKYL_ESTER_ZH[match.group('alkyl')]}酯"


def _tidy(text: str) -> str:
    """Chinese molecule names carry no spaces; the English source often does."""
    return re.sub(r"\s+", "", text)


_TRUNCATED = re.compile(r"-\d+$")
_GREEK_ONLY = re.compile(r"^(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|-|un)$", re.IGNORECASE)
_UNSATURATED = re.compile(r"(?:ene|eno|enyl|enol|enal|yne|yno)")

# Upstream English names that are known to misdescribe their own record. The
# reviewer's sheet flagged these; the note travels with the row instead of the
# name being silently trusted.
_NAME_CONFLICTS: dict[str, str] = {
    "112-61-8": "英文名多写 eno（分子式 C19H38O2 是饱和的十八酸甲酯），按 IUPAC 取名",
    "112-17-4": (
        "上游英文名写的是 decyl alcohol（癸醇），但该 CAS 的 IUPAC 是 decyl acetate；"
        "按结构取名，并把它当作上游命名错误"
    ),
    "2051-50-5": (
        "上游英文名 octyl（默认 1-位）与本 CAS 的 octan-2-yl 不一致：PubChem 记为 "
        "1-methylheptyl acetate / sec-octyl acetate，按结构取名；1-辛酯是 112-14-1。"
        "octyl acetate 本身无定位号，故不从通用名表取「乙酸辛酯」"
    ),
    "29837-12-5": (
        "PubChem 把该 CAS 指向 C8H4 的多环化合物，与 cadinadiene（C15 倍半萜）不符，需人工判定"
    ),
    "123123-38-6": (
        "英文名 eudesmol 是全族通名（α/β/γ 各有 CAS），该 CAS 实为 7-表-α-桉叶醇，"
        "即 (−)-7-epi-α-eudesmol（PubChem CID 12304196）"
    ),
    "14575-74-7": (
        "ChemicalBook 给该 CAS 的中文名是「(±)-α-二甲醇」，是机器直译出来的错误名；"
        "葑醇的正名（CAS 1632-73-1）对应 fenchol，此处按英文名取 α-葑醇"
    ),
    "1629-60-3": (
        "ChemicalBook、ChemBK、化源网、盖德化工网都把这个 CAS 叫「1-己酮」，"
        "按系统命名是 1-己烯-3-酮；「1-己酮」留作异名以便按来源检索"
    ),
    "21284-22-0": (
        "cubenol 没有可核的中文正名，源上的「荜澄茄油烯醇」查不到依据；此处按 PubChem 的 "
        "IUPAC 名逐级生成（六氢-1H-萘-4a-醇），俗名留作别名"
    ),
    "27538-09-6": (
        "与 27538-10-9 是位置异构体（同为 C7H10O3），行业共用 FEMA NO. 3623 与「酱油酮」"
        "一名。本行是 5-乙基-2-甲基体（PubChem 别名 shoyu furanone），另一行才是 "
        "homofuraneol / HEMF，两者按结构分别取名"
    ),
    "27538-10-9": (
        "酱油的关键香气成分 HEMF（4-羟基-2-乙基-5-甲基-3(2H)-呋喃酮）。与 27538-09-6 是"
        "位置异构体，行业共用 FEMA NO. 3623 与「酱油酮」一名，故两行都收该别名"
    ),
}

# Where the CAS itself settles what the record is, because the upstream name is a
# family name. The note above still travels with the row, so the mismatch stays
# visible instead of being quietly repaired.
_CAS_NAMES: dict[str, str] = {
    "123123-38-6": "7-表-α-桉叶醇",
    # "octyl acetate" carries no locant, but this CAS is the 2-isomer; the plain
    # trade name would name the wrong compound.
    "2051-50-5": "乙酸-2-辛酯",
}

# Names nobody else has: the 51 rows upstream left without a name are mostly trace
# sesquiterpenes and hydroperoxides, and none of ChemicalBook, 化源网, ChemBK or
# Wikipedia carries a Chinese name for them (their "中文名" fields hold the English
# name, or the page is about a different compound -- 胡椒醇 there is piperonyl
# alcohol, not piperitol). So these were written out by hand from the English name
# and the structure, and they say so: 规则推导, with a note pointing at the lack of a
# source. Two of them contradict their own row and the note says why.
_DERIVED_NAMES: dict[str, tuple[str, str]] = {
    "114791-16-1": (
        "3,8-二甲基-5-异丙基-2,4a,5,6,7,8-六氢萘-2-醇",
        "上游名 cadina-1 被截断，按 IUPAC 结构推导",
    ),
    "1197-15-5": ("1,3-对薄荷二烯-7-醛", ""),
    "131092-10-9": ("二甲氧基甲苯", "上游名未给取代位置，按族名直译"),
    "13837-75-7": ("顺式-柠檬烯环氧化物", ""),
    "13955-48-1": ("环氧对薄荷烯", ""),
    "14009-71-3": ("顺式-芳樟醇吡喃氧化物", ""),
    "15456-69-6": ("顺-6-十二烯-γ-内酯", ""),
    "18368-95-1": ("对薄荷三烯", ""),
    "18675-35-9": ("异二氢香芹醇", ""),
    "19888-33-6": ("葎草烯氧化物", ""),
    "2313-01-1": ("5-乙基-3H-呋喃-2-酮", ""),
    "23986-74-5": ("大根香叶烯 D", ""),
    "24703-35-3": ("双环大根香叶烯", ""),
    "26548-78-7": ("2-甲基四氢呋喃-3-硫醇", ""),
    "27576-03-0": ("对,α-二甲基苯乙烯", ""),
    "28839-13-6": ("乙酸对薄荷-1-烯-9-酯", ""),
    "29790-29-2": ("氧代-β-紫罗兰酮", ""),
    "29837-12-5": ("杜松二烯", "该 CAS 结构为 C8H4，与上游给的 C15H24 不符，名字只对应上游名"),
    "32495-14-0": ("对薄荷二烯氢过氧化物", ""),
    "359794-78-8": ("1,5-辛二烯酮", "上游名未给酮基位置，按族名直译"),
    "3792-53-8": ("顺式-二氢香芹酮", ""),
    "39647-11-5": ("二氢表茉莉酮酸甲酯", ""),
    "465-31-6": ("水合莰烯", ""),
    "4955-29-7": (
        "乙酸松香芹酯",
        "上游名写 pinocarveol，但该 CAS 的分子式与 IUPAC 名都是乙酸酯，按结构取名",
    ),
    "4959-35-7": ("反式-柠檬烯环氧化物", ""),
    "55041-85-5": ("乙酰吡咯嗪", ""),
    "56747-96-7": ("石竹烯醇", ""),
    "57461-21-9": ("(E)-4-(2,3,6-三甲基苯基)丁-3-烯-2-酮", ""),
    "58334-55-7": ("姜烯醇", ""),
    "58615-39-7": ("异胡椒酮", ""),
    "619-62-5": ("对-2-薄荷烯-1-醇", ""),
    "65128-99-6": ("5-甲基-5H-环戊并吡嗪", ""),
    "70286-20-3": ("1-(4-甲基环己-3-烯-1-基)乙酮", ""),
    "73744-93-1": ("倍半水芹烯", ""),
    "77026-83-6": ("2-氢过氧基-1-亚甲基-4-异丙烯基环己烷", ""),
    "77026-84-7": ("(2S,4S)-2-氢过氧基-1-亚甲基-4-异丙烯基环己烷", ""),
    "81018-77-1": ("(Z)-4-(2,3,6-三甲基苯基)丁-3-烯-2-酮", ""),
    "92760-25-3": ("2,3-脱氢-1,8-桉叶油醇", ""),
    "94268-57-2": ("2-氢过氧基-1-甲基-4-异丙烯基环己-1-烯", ""),
    "95722-42-2": ("表茉莉酮酸甲酯", ""),
    "95908-33-1": ("羟基白菖烯", ""),
}
_DERIVED_NOTE = "英文名拼不出中文名，按结构与命名惯例推导，无源站可核"

_SOURCE_RESOURCE = "zh_source_names.csv"
_SOURCE_PROVENANCE = "ChemicalBook"
_WIKI_PROVENANCE = "维基"
_SOURCES_ZH = "ChemicalBook／化源网／维基"


@lru_cache(maxsize=1)
def _source_names() -> dict[str, tuple[str, str]]:
    """Chinese names read off a source page, for rows no rule could reach, as
    ``cas -> (name, provenance)``.

    Harvested from ChemicalBook, 化源网 and Wikipedia, and kept only where the page's
    own formula matched the one we hold -- that check is what marked 29837-12-5 (a
    C8H4 record the sites file as C15H24) as unusable. They stop at ``medium``
    because the pages do sometimes describe a different compound outright:
    5704-20-1 had been filled with 邻氨基苯乙酮, which is C8H9NO. A person still has
    to look.
    """
    try:
        text = (
            resources.files("olfactory_map.data")
            .joinpath(_SOURCE_RESOURCE)
            .read_text(encoding="utf-8")
        )
    except (FileNotFoundError, ModuleNotFoundError):
        return {}
    names: dict[str, tuple[str, str]] = {}
    for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        cas = (row.get("cas_number") or "").strip()
        name = (row.get("zh_name") or "").strip()
        if cas and name:
            names[cas] = (name, (row.get("source") or _SOURCE_PROVENANCE).strip())
    return names


# Names the sources give that same molecule; written to the sheet's `alias_zh`.
_CAS_ALIASES: dict[str, tuple[str, ...]] = {
    "123123-38-6": ("桉叶醇",),
    # ChemicalBook lists 甲位紫罗兰酮 (alpha-position) beside the trade name.
    "127-41-3": ("甲位紫罗兰酮",),
    # 冰片 is the everyday name for 龙脑, so Hxchem files this ester as
    # 冰片基丁酸酯. The row's own name comes from the rule (丁酸 + 龙脑 + 酯),
    # not from a catalogue, so the alternative spellings live here by CAS.
    "13109-70-1": ("冰片基丁酸酯", "丁酸冰片酯"),
    # PubChem lists sec-octyl acetate for this CAS beside 1-methylheptyl acetate;
    # 仲- is the Chinese for sec-, so the trade spelling is worth keeping.
    "2051-50-5": ("乙酸仲辛酯",),
    # The upstream English name of this row is the CAS itself, so the trade
    # spelling of leaf formate has nowhere else to attach.
    "33467-73-1": ("甲酸叶醇酯",),
    # The two furanones are the positional isomers that FEMA NO. 3623 covers, and
    # the trade name 酱油酮 is used for both; PubChem files shoyu furanone under the
    # 5-ethyl one and HEMF under the 2-ethyl one.
    "27538-09-6": ("酱油酮",),
    "27538-10-9": ("酱油酮", "HEMF"),
}

# Source pages that name a geometry the structure does not have. A formula check
# cannot catch this -- both isomers of an alkene are the same C10H15N -- so the
# conflicting prefix is dropped and the note says why; the CAS still pins the row.
_GEOMETRY_CONFLICTS: dict[str, str] = {
    "31983-27-4": (
        "ChemicalBook 的中文名写成 (E)-，但 PubChem CID 1551245 与库内 IUPAC 都是 (2Z)，"
        "两边分子式相同、只差构型，故去掉构型前缀"
    ),
}


def _looks_truncated(name: str) -> bool:
    """A name ending in a bare locant was cut off by a comma somewhere upstream."""
    return bool(_TRUNCATED.search(name.strip())) or bool(_GREEK_ONLY.match(name.strip()))


def _has_locants(name: str) -> bool:
    return bool(re.search(r"\d", name))


def _is_unsaturated(name: str) -> bool:
    return bool(_UNSATURATED.search(name.lower()))


def _propose_from(name: str | None, *, established_only: bool = False) -> ZhNameProposal | None:
    if not name or not name.strip():
        return None
    descriptors, rest = split_stereo(name)
    base = rest.lower()
    if not base:
        return None
    greek = [item for item in descriptors if item in _GREEK.values()]
    others = [item for item in descriptors if item not in _GREEK.values()]
    prefix = _stereo_prefix(others)

    established = ESTABLISHED.get(base)
    if established is not None and base in _SELF_LOCATED:
        if [item for item in others if item != "对-"]:
            # 茴香醛 is the para isomer; "m-anisaldehyde" is a different molecule and
            # must not borrow the name.
            established = None
        else:
            prefix = ""
    if established is None and greek:
        # A Greek letter can be part of the trade name itself (α-ionone), in which
        # case stripping it and looking up "ionone" would lose the name entirely.
        named_with_greek = ESTABLISHED.get(f"{greek[0]}-{base}")
        if named_with_greek is not None:
            trailing = _stereo_prefix(greek[1:])
            return ZhNameProposal(
                f"{prefix}{trailing}{named_with_greek}", ESTABLISHED_ORIGIN, "high"
            )
    if established:
        return ZhNameProposal(
            f"{prefix}{_stereo_prefix(greek)}{established}", ESTABLISHED_ORIGIN, "high"
        )
    if established_only:
        return None

    greek_prefix = _stereo_prefix(greek)
    lactone = _render_lactone(base, prefix + greek_prefix)
    if lactone:
        return ZhNameProposal(_tidy(lactone), RULE_ORIGIN, "medium")

    ruled = _render_rule(base, prefix + greek_prefix)
    if ruled:
        return ZhNameProposal(_tidy(ruled), RULE_ORIGIN, "medium")

    ester = _render_ester(base, prefix + greek_prefix)
    if ester:
        return ZhNameProposal(_tidy(ester), RULE_ORIGIN, "medium")

    pieces = _translate_fragments(base)
    if pieces:
        return ZhNameProposal(_tidy(f"{prefix}{greek_prefix}{pieces}"), RULE_ORIGIN, "low")
    return None


def _tier(proposal: ZhNameProposal) -> str:
    """Confidence describes how solid the *name* is, not the row's data quality.

    An industry name is ``high`` wherever it was found; a single rule gives
    ``medium``; a name stitched together from fragments is ``low``. Data problems
    (a truncated or contradictory English name) belong in ``note`` -- mixing the
    two made ``method`` and ``confidence`` disagree, so 人工拟定 with ``low`` looked
    like a contradiction.
    """
    if proposal.origin == ESTABLISHED_ORIGIN:
        return "high"
    return proposal.confidence


def propose_zh_name(
    preferred_name: str | None, iupac_name: str | None = None, *, cas: str | None = None
) -> ZhNameProposal | None:
    """Suggest a Chinese name, or ``None`` when there is nothing to stand on.

    The English name wins when it is an established trade name. Otherwise the
    IUPAC name is trusted over it where the two disagree, because the IUPAC string
    is derived from the structure while the English name is typed by a human
    somewhere upstream -- and upstream names are sometimes truncated or wrong.

    ``cas`` only settles the rows whose upstream name is a family name; see
    ``_CAS_NAMES``.
    """
    settled = _CAS_NAMES.get(cas) if cas else None
    if settled is not None:
        return ZhNameProposal(settled, ESTABLISHED_ORIGIN, "high")

    sourced = _source_names().get(cas) if cas else None
    if sourced is not None:
        name, source = sourced
        if source == _WIKI_PROVENANCE:
            # Wikipedia has no per-CAS page; the article is matched by the CAS it quotes.
            note = "规则给不出名字，取自维基条目（正文出现本 CAS），待人工复核"
        else:
            # The formula check only means something where we hold a structure; the
            # two essential oils have none, so the note must not claim one.
            checked = "（该页分子式与库内一致）" if iupac_name else ""
            note = f"规则给不出名字，取自{source}的 CAS 页面{checked}，待人工复核"
        return ZhNameProposal(name, SOURCE_ORIGIN, "medium", note)

    derived = _DERIVED_NAMES.get(cas) if cas else None
    if derived is not None:
        name, note = derived
        return ZhNameProposal(name, RULE_ORIGIN, "medium", note or _DERIVED_NOTE)

    english = preferred_name.strip() if preferred_name and preferred_name.strip() else ""
    iupac = iupac_name.strip() if iupac_name and iupac_name.strip() else ""

    upgraded = _stereo_upgrade(english, iupac)
    if upgraded is not None:
        # Re-run the English name with the structure's stereo descriptors, so an
        # under-specified label cannot drop one of the molecule's double bonds.
        _unused, english_rest = split_stereo(english)
        rebuilt = _propose_from(f"{_stereo_prefix(upgraded)}{english_rest}")
        if rebuilt is not None:
            return ZhNameProposal(
                rebuilt.zh, rebuilt.origin, _tier(rebuilt), "立体构型按 IUPAC 名补全"
            )

    trade_name = _propose_from(english, established_only=True)
    if trade_name is not None:
        return trade_name

    note = ""
    from_english = None if _looks_truncated(english) else _propose_from(english)
    from_iupac = _propose_from(iupac)

    if from_english and from_iupac and from_english.zh != from_iupac.zh:
        # The structure is more specific, or contradicts the label: follow it.
        if _has_locants(iupac) and not _has_locants(english):
            note = "英文名没有定位号，按 IUPAC 取名"
        elif _is_unsaturated(english) != _is_unsaturated(iupac):
            note = "英文名与结构不一致，按 IUPAC 取名"
        if note:
            return ZhNameProposal(from_iupac.zh, from_iupac.origin, _tier(from_iupac), note)

    if from_english is not None:
        confidence = _tier(from_english)
        if not english or _looks_truncated(english):
            confidence = "low"
        return ZhNameProposal(from_english.zh, from_english.origin, confidence)

    if from_iupac is not None:
        # The English name was missing or unusable, so the systematic name carried
        # the translation. The note says so; the tier still reflects the name.
        return ZhNameProposal(from_iupac.zh, from_iupac.origin, _tier(from_iupac), _IUPAC_ONLY_NOTE)
    return None


_CONFIDENCE_ORDER = {"high": 0, "medium": 1, "low": 2, "": 3}
_METHODS = {
    ESTABLISHED_ORIGIN: "人工拟定",
    RULE_ORIGIN: "规则推导",
    SOURCE_ORIGIN: "源站核对",
}

# Spreadsheets on a Chinese Windows save CSV as the system code page unless told
# otherwise, so a returned sheet is often GBK rather than UTF-8.
_SHEET_ENCODINGS = ("utf-8-sig", "gb18030")

REVIEW_SOURCE = "review"


@dataclass(slots=True)
class ReviewImportStats:
    """What a reviewed sheet contributed."""

    rows: int = 0
    imported: int = 0
    updated: int = 0
    unchanged: int = 0
    blank: int = 0
    unknown_cas: int = 0
    duplicates: int = 0
    aliases_added: int = 0
    aliases_removed: int = 0


@dataclass(slots=True)
class ReviewMergeStats:
    """What a returned sheet added to the durable overlay."""

    rows: int = 0
    changed: int = 0
    cleared: int = 0
    unknown_cas: int = 0


def read_sheet_reference(source: str) -> list[dict[str, str]]:
    """Read a sheet from a path, or from a git revision like ``HEAD:docs/x.csv``.

    The reviewer keeps the sheet open in a spreadsheet and saves over it, so the file
    on disk is already their edited copy by the time we look. Comparing against the
    committed revision is what makes "what did they change?" answerable.
    """
    path = Path(source)
    if path.exists():
        return read_review_sheet(path)
    if ":" in source:
        revision, _, name = source.partition(":")
        result = subprocess.run(
            ["git", "show", f"{revision}:{name}"],
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            return read_review_sheet_text(result.stdout.decode("utf-8-sig"))
    raise FileNotFoundError(f"no such sheet: {source}")


def read_review_sheet(path: Path) -> list[dict[str, str]]:
    """Read a reviewed sheet, whichever encoding the spreadsheet wrote."""
    last_error: UnicodeDecodeError | None = None
    for encoding in _SHEET_ENCODINGS:
        try:
            text = path.read_text(encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        return read_review_sheet_text(text)
    raise ValueError(
        f"{path} is not readable as any of {', '.join(_SHEET_ENCODINGS)}"
    ) from last_error


def read_review_sheet_text(text: str) -> list[dict[str, str]]:
    """Parse sheet text into stripped rows, dropping the BOM and stray spaces."""
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    return [
        {(key or "").strip(): (value or "").strip() for key, value in row.items()} for row in rows
    ]


# A comma inside a locant list is part of the name (1,8-桉树脑, α,α-二甲基, α,4-二甲基),
# not a separator between aliases.
_ALIAS_SPLIT = re.compile(r"[;；、，/|]+|(?<![0-9α-ωΑ-Ω]),(?![0-9α-ωΑ-Ω])")

# What a reviewer writes in `alias_zh` to say "this molecule has no other name".
# Without it a cleared cell reads as "still undecided" and the proposal comes back.
_NO_ALIAS_CELL = frozenset({"-", "—", "无", "none", "n/a"})


def _split_aliases(value: str | None) -> list[str]:
    if not value or value.strip().lower() in _NO_ALIAS_CELL:
        return []
    return [part.strip() for part in _ALIAS_SPLIT.split(value) if part.strip()]


def import_review_sheet(
    session: Session, rows: Sequence[Mapping[str, str]], *, dry_run: bool = False
) -> ReviewImportStats:
    """Store proofread Chinese names on ``molecule_names``.

    Only rows the reviewer left a name in are taken; a blank cell means "still
    unverified", not "no name". The upstream ``preferred_name`` is never touched.

    An optional ``alias_zh`` column carries alternative names (法尼醇 for
    金合欢醇); they are stored unmarked, so exactly one name per molecule stays
    preferred.
    """
    stats = ReviewImportStats(rows=len(rows))
    known = dict(session.execute(select(Molecule.cas, Molecule.id)).all())
    existing = {
        (name.molecule_id, name.text): name
        for name in session.scalars(select(MoleculeName).where(MoleculeName.lang == "zh"))
    }
    preferred = {name.molecule_id: name for name in existing.values() if name.is_preferred}
    aliases: dict[int, set[str]] = {}
    seen: set[str] = set()

    for row in rows:
        cas = (row.get("cas") or "").strip()
        name = (row.get("suggested_zh") or row.get("reviewed_zh") or "").strip()
        if not name:
            stats.blank += 1
            continue
        if cas in seen:
            stats.duplicates += 1
            continue
        seen.add(cas)
        molecule_id = known.get(cas)
        if molecule_id is None:
            stats.unknown_cas += 1
            continue
        note = (row.get("note") or "").strip() or None
        current = preferred.get(molecule_id)
        if current is None:
            stats.imported += 1
            if not dry_run:
                record = MoleculeName(
                    molecule_id=molecule_id,
                    lang="zh",
                    text=name,
                    source=REVIEW_SOURCE,
                    note=note,
                    is_preferred=True,
                )
                session.add(record)
                existing[(molecule_id, name)] = record
                preferred[molecule_id] = record
        elif current.text != name:
            stats.updated += 1
            if not dry_run:
                existing.pop((molecule_id, current.text), None)
                sibling = existing.pop((molecule_id, name), None)
                if sibling is None:
                    current.text = name
                    current.note = note
                    current.source = REVIEW_SOURCE
                    existing[(molecule_id, name)] = current
                else:
                    # The reviewer promoted a name we already hold as an alias.
                    # Retitle nothing: mark that row preferred and drop the old one,
                    # so the same text never appears twice on one molecule.
                    session.delete(current)
                    session.flush()
                    sibling.is_preferred = True
                    sibling.note = note
                    sibling.source = REVIEW_SOURCE
                    existing[(molecule_id, name)] = sibling
                    preferred[molecule_id] = sibling
        else:
            stats.unchanged += 1
            # The name stayed, but the note explaining it may have been improved;
            # the sheet is where that note lives, so the stored copy follows it.
            if not dry_run and current.note != note:
                current.note = note

        for alias in _split_aliases(row.get("alias_zh")):
            if alias == name or (molecule_id, alias) in existing:
                continue
            stats.aliases_added += 1
            if not dry_run:
                record = MoleculeName(
                    molecule_id=molecule_id,
                    lang="zh",
                    text=alias,
                    source=REVIEW_SOURCE,
                    note=None,
                    is_preferred=False,
                )
                session.add(record)
                existing[(molecule_id, alias)] = record
        aliases[molecule_id] = set(_split_aliases(row.get("alias_zh")))

    # A cleared alias cell means "this name was wrong" (甲酸芳樟醇 for 甲酸芳樟酯),
    # so the row has to lose it; an import that only ever adds keeps the mistake.
    for molecule_id, wanted in aliases.items():
        for key, record in list(existing.items()):
            if (
                key[0] == molecule_id
                and not record.is_preferred
                and record.source == REVIEW_SOURCE
                and key[1] not in wanted
            ):
                deleted = session.get(MoleculeName, record.id)
                if deleted is not None:
                    stats.aliases_removed += 1
                    if not dry_run:
                        session.delete(deleted)
                    existing.pop(key, None)

    if not dry_run:
        session.flush()
    return stats


def _provenance(cas: str, preferred_name: str | None, proposal: ZhNameProposal | None) -> str:
    """Where the suggested name came from: a source, the rule, or both."""
    if proposal is None:
        return ""
    if proposal.origin == SOURCE_ORIGIN:
        return _source_names().get(cas, ("", _SOURCE_PROVENANCE))[1]
    if proposal.origin == RULE_ORIGIN:
        return "构造"
    settled = _CAS_PROVENANCE.get(cas)
    if settled:
        return settled
    if not preferred_name:
        return DEFAULT_PROVENANCE
    source = PROVENANCE.get(preferred_name.strip())
    if source:
        return source
    _descriptors, base = split_stereo(preferred_name)
    parent = PROVENANCE.get(base.lower())
    if not parent:
        return DEFAULT_PROVENANCE
    trade_name = ESTABLISHED.get(base.lower())
    if trade_name and len(proposal.zh) > len(trade_name) and proposal.zh.endswith(trade_name):
        # The parent is on the source page; 顺式- in front of it is our own step.
        return f"{parent}/构造"
    return parent


def _names_a_source(settled: dict[str, str]) -> bool:
    """Did the reviewer say where the name came from, beyond "we derived it"?

    Provenance alone counts: recording ChemicalBook for a rule-derived name means the
    reviewer checked it against that page, so "only the IUPAC name was available" is
    no longer true. ``构造`` is our own derivation and says nothing about a source.
    """
    parts = {part.strip() for part in (settled.get("provenance") or "").split("/") if part.strip()}
    return bool(parts) and parts != {_OWN_DERIVATION}


def _row_note(
    molecule: Molecule,
    proposal: ZhNameProposal | None,
    *,
    named_by_source: bool = False,
    has_name: bool = True,
) -> str:
    """Why this row needs a second look, beyond the naming itself.

    ``named_by_source`` means the reviewer recorded where the name came from, which
    retires the note saying only the IUPAC name was available. ``has_name`` is False
    for the rows that are settled as nameless, so the sheet says so instead of
    looking unfinished.
    """
    notes: list[str] = []
    known = _NAME_CONFLICTS.get(molecule.cas)
    if known:
        notes.append(known)
    geometry = _GEOMETRY_CONFLICTS.get(molecule.cas)
    if geometry:
        notes.append(geometry)
    if molecule.preferred_name == molecule.cas:
        notes.append("上游没有给英文名（en 列就是 CAS）")
    elif molecule.preferred_name and _looks_truncated(molecule.preferred_name):
        notes.append("上游英文名被截断（逗号切断），已改用 IUPAC 名取名")
    if not molecule.formula and not molecule.iupac_name:
        notes.append("PubChem 无记录（可能是混合物或未登记物质）")
    if proposal is not None and proposal.note:
        stale = named_by_source and proposal.note == _IUPAC_ONLY_NOTE
        if not stale:
            notes.append(proposal.note)
    if not has_name:
        notes.append(f"{_SOURCES_ZH} 都没有中文名，页面按英文名显示")
    return "；".join(dict.fromkeys(notes))


@dataclass(slots=True)
class SheetSummary:
    """Counts for the generated sheet, printed so nobody has to recount by hand."""

    rows: int = 0
    suggested: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    collisions: int = 0
    shared_aliases: int = 0

    def describe(self) -> str:
        blank = self.rows - self.suggested
        return (
            f"rows={self.rows} suggested={self.suggested} "
            f"high={self.high} medium={self.medium} low={self.low} blank={blank} "
            f"collisions={self.collisions} shared_aliases={self.shared_aliases}"
        )


_NAME_ROLE = "正名"
_ALIAS_ROLE = "别名"
_IUPAC_ONLY_NOTE = "仅有 IUPAC 名可用"
_OWN_DERIVATION = "构造"

# Sources print α/β/γ in capitals often enough that it lands in the reviewer's paste.
# A capital Greek letter never belongs in a Chinese chemical name.
_GREEK_CAPITALS = str.maketrans("ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ", "αβγδεζηθικλμνξοπρστυφχψω")


def _normalize_greek(text: str) -> str:
    return text.translate(_GREEK_CAPITALS)


def find_shared_names(
    session: Session, decided: dict[str, dict[str, str]] | None = None
) -> dict[str, list[tuple[str, str, str]]]:
    """Every Chinese name the sheet would attach to more than one molecule.

    Each entry is ``(cas, formula, role)``, where the role says whether the name is
    that row's own name (正名) or one it merely also carries (别名). Checking the
    names the sheet carries -- aliases included -- is the point: a shared alias is
    how 酱油酮 ended up on two rows without anyone noticing.
    """
    return _shared_names(_resolved_rows(session, decided or {}))


def find_name_collisions(
    session: Session, decided: dict[str, dict[str, str]] | None = None
) -> dict[str, list[tuple[str, str]]]:
    """Chinese names that two different molecules both claim as their own.

    One name for two structures is either a duplicate registration the merge step
    has not seen (different InChIKey, so it never will) or a translation mistake.
    Either way a human has to look, so this is reported rather than applied.
    """
    shared = find_shared_names(session, decided)
    return {
        name: [(cas, formula) for cas, formula, role in entries if role == _NAME_ROLE]
        for name, entries in shared.items()
        if _own_name_count(entries) > 1
    }


def _own_name_count(entries: list[tuple[str, str, str]]) -> int:
    return sum(1 for entry in entries if entry[2] == _NAME_ROLE)


def _shared_names(
    rows: list[tuple[Molecule, ZhNameProposal | None, _NameRow]],
) -> dict[str, list[tuple[str, str, str]]]:
    """Names carried by more than one molecule, in the order the sheet lists them."""
    carried: dict[str, list[tuple[str, str, str]]] = {}
    for _molecule, _proposal, row in rows:
        if row.name:
            carried.setdefault(row.name, []).append((row.cas, row.formula, _NAME_ROLE))
        for alias in row.aliases:
            carried.setdefault(alias, []).append((row.cas, row.formula, _ALIAS_ROLE))
    return {
        name: entries
        for name, entries in carried.items()
        if len({cas for cas, _formula, _role in entries}) > 1
    }


def _known_aliases(cas: str, preferred_name: str | None, proposal: ZhNameProposal | None) -> str:
    """Documented alternatives for this exact row, or nothing.

    Only when the row really carries that name: an alias list belongs to 茴香醛, not
    to whatever an isomer ended up being called. A CAS-keyed list is the more
    specific one (甲位紫罗兰酮 is only the alpha row's name) and comes first.
    """
    if proposal is None:
        return ""
    names: list[str] = []
    settled = _CAS_ALIASES.get(cas)
    if settled:
        ruling = _CAS_NAMES.get(cas)
        if ruling is None or proposal.zh == ruling:
            names.extend(settled)
    if preferred_name:
        # A rule-derived name has no ESTABLISHED entry to hang an alias on, so the
        # row's own English spelling is checked as well (乙酸叶醇酯 for hexenyl acetate).
        names.extend(ESTABLISHED_ALIASES.get(preferred_name.strip().lower(), ()))
        _descriptors, base = split_stereo(preferred_name)
        established = ESTABLISHED.get(base.lower(), "\0")
        if proposal.zh.endswith(established):
            names.extend(ESTABLISHED_ALIASES.get(base.lower(), ()))
    unique = [name for name in dict.fromkeys(names) if name != proposal.zh]
    return "、".join(unique)


def merge_reviewed_sheet(hand: Path, baseline: str | Path, reviewed: Path) -> ReviewMergeStats:
    """Fold the cells a reviewer changed into the durable overlay.

    ``baseline`` is the sheet they were given; anything in ``hand`` that differs from
    it is their decision, and only those cells move. That is what keeps my later
    changes to the proposals from being mistaken for their edits -- or overwritten
    by them.
    """
    stats = ReviewMergeStats()
    baseline_by_cas = {
        row["cas"]: row for row in read_sheet_reference(str(baseline)) if row.get("cas")
    }
    existing = read_reviewed_cells(reviewed)
    for row in read_review_sheet(hand):
        cas = row.get("cas", "")
        if not cas:
            continue
        was = baseline_by_cas.get(cas)
        if was is None:
            stats.unknown_cas += 1
            continue
        for field in _REVIEWED_FIELDS:
            now = row.get(field, "")
            before = was.get(field, "")
            if now == before:
                continue
            cells = existing.setdefault(cas, {})
            if now:
                cells[field] = now
                stats.changed += 1
            elif cells.pop(field, None) is not None:
                # A cleared cell goes back to the proposal, and the reviewer is told
                # so: silently dropping a correction would be worse than asking.
                stats.cleared += 1
        if not existing.get(cas):
            existing.pop(cas, None)

    stats.rows = len(existing)
    reviewed.parent.mkdir(parents=True, exist_ok=True)
    with reviewed.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["cas", *_REVIEWED_FIELDS], quoting=csv.QUOTE_ALL
        )
        writer.writeheader()
        for cas in sorted(existing):
            writer.writerow({"cas": cas, **existing[cas]})
    return stats


def read_reviewed_cells(path: Path) -> dict[str, dict[str, str]]:
    """Cells a reviewer already settled, keyed by CAS, blanks dropped.

    Regenerating the sheet used to overwrite proofreading work, so the reviewer's
    answers live here instead: a small file that survives regeneration and stays
    readable in git history.
    """
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        cells: dict[str, dict[str, str]] = {}
        for row in csv.DictReader(handle):
            cas = (row.get("cas") or "").strip()
            if not cas:
                continue
            decided = {
                field: value.strip()
                for field in _REVIEWED_FIELDS
                if (value := (row.get(field) or "").strip())
            }
            if decided:
                cells[cas] = decided
        return cells


def _merge_aliases(*groups: str) -> str:
    names: list[str] = []
    for group in groups:
        names.extend(part.strip() for part in _ALIAS_SPLIT.split(group) if part.strip())
    return "、".join(dict.fromkeys(names))


def _alias_cell(computed: str, decided: str, name: str = "") -> str:
    """The sheet's alias cell. A reviewer's "-" means "none", not "ask again".

    A name is never listed as its own alias: the reviewer may fill an alias that a
    later correction also promoted to the preferred name.
    """
    if decided.strip().lower() in _NO_ALIAS_CELL:
        return ""
    merged = _merge_aliases(computed, decided)
    if not name:
        return merged
    kept = [
        alias for alias in _ALIAS_SPLIT.split(merged) if alias.strip() and alias.strip() != name
    ]
    return "、".join(dict.fromkeys(part.strip() for part in kept))


@dataclass(slots=True)
class _NameRow:
    """One line of the review sheet, resolved once so every reader agrees on it."""

    cas: str
    formula: str
    name: str
    aliases: tuple[str, ...]
    method: str
    tier: str
    provenance: str
    note: str
    reviewed: bool


def _alias_list(alias_cell: str, name: str) -> tuple[str, ...]:
    """The row's aliases: Greek capitals lowered, and never the row's own name."""
    unique = dict.fromkeys(
        _normalize_greek(part.strip()) for part in _ALIAS_SPLIT.split(alias_cell) if part.strip()
    )
    return tuple(alias for alias in unique if alias != name)


def _resolve_name_row(
    molecule: Molecule, proposal: ZhNameProposal | None, settled: dict[str, str]
) -> _NameRow:
    """The sheet's cells for one row: the reviewer's decisions win over proposals."""
    final_name = _normalize_greek(settled.get("suggested_zh") or (proposal.zh if proposal else ""))
    # A human looked at this row and said so (a name, an alias, a source, a note).
    # That beats "a rule composed it", even when the wording is ours. They may still
    # rate the row down (a name kept for a reason, a stereo prefix the source never
    # spelled out); their tier wins.
    tier = settled.get("confidence", "").strip().lower()
    if tier not in _TIERS:
        tier = "high" if settled else (proposal.confidence if proposal else "")
    alias_cell = _alias_cell(
        _known_aliases(molecule.cas, molecule.preferred_name, proposal),
        settled.get("alias_zh", ""),
        final_name,
    )
    return _NameRow(
        cas=molecule.cas,
        formula=molecule.formula or "?",
        name=final_name,
        aliases=_alias_list(alias_cell, final_name),
        method="人工拟定" if settled else (_METHODS.get(proposal.origin, "") if proposal else ""),
        tier=tier,
        provenance=settled.get("provenance")
        or _provenance(molecule.cas, molecule.preferred_name, proposal),
        note=settled.get("note")
        or _row_note(
            molecule,
            proposal,
            named_by_source=_names_a_source(settled),
            has_name=bool(final_name),
        ),
        reviewed=bool(settled),
    )


def _resolved_rows(
    session: Session, decided: dict[str, dict[str, str]]
) -> list[tuple[Molecule, ZhNameProposal | None, _NameRow]]:
    rows: list[tuple[Molecule, ZhNameProposal | None, _NameRow]] = []
    for molecule in session.scalars(select(Molecule)):
        proposal = propose_zh_name(molecule.preferred_name, molecule.iupac_name, cas=molecule.cas)
        settled = decided.get(molecule.cas, {})
        rows.append((molecule, proposal, _resolve_name_row(molecule, proposal, settled)))
    return rows


def write_zh_name_sheet(
    session: Session, path: Path, *, reviewed: Path | None = None
) -> SheetSummary:
    """Write one row per molecule for proofreading.

    Sorted best proposal first, so the reviewer sees what is already solid before
    the machine-derived tail. The returned counts are the only place these numbers
    come from: they were hand-copied into the docs once and were wrong.

    ``reviewed`` carries cells a reviewer already settled; they win over anything
    this function would propose, so a regeneration never throws proofreading away.
    """
    decided = read_reviewed_cells(reviewed) if reviewed else {}
    rows = _resolved_rows(session, decided)
    rows.sort(
        key=lambda item: (
            _CONFIDENCE_ORDER[item[1].confidence if item[1] else ""],
            item[0].cas,
        )
    )
    shared = _shared_names(rows)
    collisions = sum(1 for entries in shared.values() if _own_name_count(entries) > 1)

    path.parent.mkdir(parents=True, exist_ok=True)
    summary = SheetSummary(
        rows=len(rows),
        collisions=collisions,
        shared_aliases=len(shared) - collisions,
    )
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        # Quote every field: spreadsheet import dialogs guess the separator, and an
        # unquoted space inside a name ("phenyl cyanide") is enough to split a row.
        writer = csv.writer(handle, quoting=csv.QUOTE_ALL)
        writer.writerow(
            [
                "cas",
                "en_name",
                "iupac_name",
                "formula",
                "suggested_zh",
                "alias_zh",
                "method",
                "confidence",
                "provenance",
                "note",
            ]
        )
        for molecule, _proposal, row in rows:
            if row.name:
                summary.suggested += 1
                if row.tier == "high":
                    summary.high += 1
                elif row.tier == "medium":
                    summary.medium += 1
                elif row.tier == "low":
                    summary.low += 1
            writer.writerow(
                [
                    molecule.cas,
                    molecule.preferred_name or "",
                    molecule.iupac_name or "",
                    molecule.formula or "",
                    row.name,
                    "、".join(row.aliases),
                    row.method,
                    row.tier,
                    row.provenance,
                    row.note,
                ]
            )
    return summary
