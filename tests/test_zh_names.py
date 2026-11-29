from __future__ import annotations

from olfactory_map.services.zh_names import (
    ESTABLISHED_ORIGIN,
    RULE_ORIGIN,
    propose_zh_name,
    split_stereo,
)


def test_a_trade_name_beats_a_systematic_reading() -> None:
    proposal = propose_zh_name("vanillin", "4-hydroxy-3-methoxybenzaldehyde")

    assert proposal is not None
    assert proposal.zh == "香兰素"
    assert proposal.origin == ESTABLISHED_ORIGIN
    assert proposal.confidence == "high"


def test_stereo_descriptors_become_chinese_prefixes() -> None:
    assert split_stereo("(E)-2-hexenal") == (["E"], "2-hexenal")
    assert split_stereo("(2E,4E)-deca-2,4-dienal") == (["2E,4E"], "deca-2,4-dienal")
    assert split_stereo("cis-3-hexenol") == (["顺式"], "3-hexenol")
    assert split_stereo("(+)-limonene") == (["(+)"], "limonene")

    assert propose_zh_name("(E)-2-hexenal", "hex-2-enal").zh == "反式-2-己烯醛"
    assert propose_zh_name("(+)-limonene").zh == "(+)-柠檬烯"


def test_chain_names_work_in_both_spellings() -> None:
    """The index mixes trade spelling (2-hexenal) with IUPAC spelling (hex-2-enal)."""
    assert propose_zh_name("(E)-2-decenal", "(E)-dec-2-enal").zh == "反式-2-癸烯醛"
    assert propose_zh_name("(Z)-3-hexenol", "hex-3-en-1-ol").zh == "顺式-3-己烯醇"
    assert propose_zh_name("1-butanol", "butan-1-ol").zh == "1-丁醇"


def test_ester_stereo_sits_on_the_alcohol_part() -> None:
    """丁酸顺式-3-己烯酯, not 顺式-丁酸3-己烯酯."""
    proposal = propose_zh_name("(Z)-3-hexenyl butanoate", "[(Z)-hex-3-enyl] butanoate")

    assert proposal is not None
    assert proposal.zh == "丁酸顺式-3-己烯酯"
    assert proposal.origin == RULE_ORIGIN


def test_trade_esters_lose_the_alkyl_suffix() -> None:
    assert propose_zh_name("butyl acetate").zh == "乙酸丁酯"
    assert propose_zh_name("butyl benzoate").zh == "苯甲酸丁酯"


def test_rings_are_read_from_known_pieces() -> None:
    proposal = propose_zh_name("2,5-dimethyl-3-ethylpyrazine")

    assert proposal is not None
    assert proposal.zh == "2,5-二甲基-3-乙基吡嗪"
    assert proposal.confidence == "low"


def test_a_systematic_name_from_the_iupac_field_is_flagged_as_weaker() -> None:
    proposal = propose_zh_name("some upstream label", "butan-1-ol")

    assert proposal is not None
    assert proposal.zh == "1-丁醇"
    assert proposal.confidence == "low"


def test_unknown_structure_stays_unnamed() -> None:
    """Half a translation would be worse than none."""
    assert propose_zh_name("bornyl unknownate") is None
    assert propose_zh_name("10395-54-7", None) is None
    assert propose_zh_name(None, None) is None


def test_a_levorotatory_sign_is_kept() -> None:
    """(-)-carvone must not collapse to a bare hyphen."""
    proposal = propose_zh_name("(-)-carvone", None)

    assert proposal is not None
    assert proposal.zh == "(-)-香芹酮"


def test_a_bracketed_substituent_is_not_mistaken_for_stereo() -> None:
    proposal = propose_zh_name("(epoxymethylbutyl)-methylfuran")

    assert proposal is not None
    assert proposal.zh == "(环氧甲基丁基)-甲基呋喃"


def test_a_truncated_english_name_falls_back_to_the_iupac_name() -> None:
    """'2-methoxy-3' lost its tail to a comma upstream."""
    proposal = propose_zh_name("2-methoxy-3", "3-methoxy-2,5-dimethylpyrazine")

    assert proposal is not None
    assert proposal.zh == "3-甲氧基-2,5-二甲基吡嗪"
    assert proposal.confidence == "low"


def test_structure_wins_when_the_english_name_contradicts_it() -> None:
    """C19H38O2 is saturated, so the 'eno' in the English name is the error."""
    proposal = propose_zh_name("methyl octadecenoate", "methyl octadecanoate")

    assert proposal is not None
    assert proposal.zh == "十八酸甲酯"
    assert "不一致" in proposal.note


def test_a_more_specific_iupac_name_wins_over_a_vague_english_one() -> None:
    proposal = propose_zh_name("diethylmethyl pyrazine", "2,3-diethyl-5-methylpyrazine")

    assert proposal is not None
    assert proposal.zh == "2,3-二乙基-5-甲基吡嗪"
    assert "定位号" in proposal.note
