from __future__ import annotations

import csv
import io
from pathlib import Path

from sqlalchemy import select

from olfactory_map.models import Molecule, MoleculeName
from olfactory_map.services.zh_names import (
    ESTABLISHED_ORIGIN,
    RULE_ORIGIN,
    SOURCE_ORIGIN,
    ZhNameProposal,
    _alias_cell,
    _known_aliases,
    _render_epoxy_enal,
    _split_aliases,
    find_name_collisions,
    find_shared_names,
    import_review_sheet,
    merge_reviewed_sheet,
    propose_zh_name,
    read_review_sheet,
    read_reviewed_cells,
    split_stereo,
    write_zh_name_sheet,
)


def test_a_para_trade_name_does_not_take_a_second_locant() -> None:
    """茴香醛 already means the para isomer; 对-茴香醛 is written by nobody."""
    proposal = propose_zh_name("p-anisaldehyde", "4-methoxybenzaldehyde")

    assert proposal is not None
    assert proposal.zh == "茴香醛"
    assert proposal.origin == ESTABLISHED_ORIGIN


def test_a_meta_isomer_does_not_borrow_the_para_trade_name() -> None:
    proposal = propose_zh_name("m-anisaldehyde", "3-methoxybenzaldehyde")

    assert proposal is None or proposal.zh != "茴香醛"


def test_the_sheet_says_where_each_name_came_from(session, tmp_path) -> None:
    """A reviewer must be able to tell a checked name from a constructed one."""
    session.add_all(
        [
            Molecule(
                cas="123-11-5",
                preferred_name="p-anisaldehyde",
                iupac_name="4-methoxybenzaldehyde",
                formula="C8H8O2",
            ),
            Molecule(
                cas="13109-70-1",
                preferred_name="bornyl butyrate",
                iupac_name="[(1S,2R,4S)-1,7,7-trimethyl-2-bicyclo[2.2.1]heptanyl] butanoate",
                formula="C14H24O2",
            ),
            Molecule(
                cas="121-33-5",
                preferred_name="vanillin",
                iupac_name="4-hydroxy-3-methoxybenzaldehyde",
                formula="C8H8O3",
            ),
        ]
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    rows = {row["cas"]: row for row in csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))}

    assert rows["123-11-5"]["provenance"] == "维基/ChemicalBook"
    assert rows["13109-70-1"]["provenance"] == "构造"
    assert rows["121-33-5"]["provenance"] == "未核"


def test_a_source_that_names_only_the_parent_marks_the_prefix_as_ours(session, tmp_path) -> None:
    """Wikipedia has 香芹醇 (CAS 99-48-9); 顺式-香芹醇 for 1197-06-4 is our step."""
    session.add(
        Molecule(
            cas="1197-06-4",
            preferred_name="(Z)-carveol",
            iupac_name="(1R,5R)-2-methyl-5-prop-1-en-2-ylcyclohex-2-en-1-ol",
            formula="C10H16O",
        )
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert row["suggested_zh"] == "顺式-香芹醇"
    assert row["provenance"] == "维基/构造"


def test_only_the_cells_the_reviewer_touched_are_taken(tmp_path) -> None:
    """The baseline is their starting sheet, so my later changes are not 'edits'."""
    baseline = tmp_path / "baseline.csv"
    baseline.write_text(
        '"cas","suggested_zh","alias_zh","provenance"\n'
        '"111-11-1","甲名","","未核"\n'
        '"222-22-2","乙名","","未核"\n',
        encoding="utf-8-sig",
    )
    hand = tmp_path / "hand.csv"
    hand.write_text(
        '"cas","suggested_zh","alias_zh","provenance"\n'
        # untouched row: same as the baseline
        '"111-11-1","甲名","","未核"\n'
        # reviewer corrected the name, added an alias and marked the source
        '"222-22-2","乙名改","别名甲、别名乙","维基"\n',
        encoding="utf-8-sig",
    )
    reviewed = tmp_path / "reviewed.csv"

    stats = merge_reviewed_sheet(hand, baseline, reviewed)

    assert (stats.rows, stats.changed) == (1, 3)
    cells = read_reviewed_cells(reviewed)
    assert "111-11-1" not in cells
    assert cells["222-22-2"] == {
        "suggested_zh": "乙名改",
        "alias_zh": "别名甲、别名乙",
        "provenance": "维基",
    }


def test_a_cleared_cell_goes_back_to_the_proposal(tmp_path) -> None:
    baseline = tmp_path / "baseline.csv"
    baseline.write_text(
        '"cas","suggested_zh","provenance"\n"222-22-2","乙名改","维基"\n',
        encoding="utf-8-sig",
    )
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","suggested_zh","alias_zh","provenance"\n"222-22-2","乙名改","","维基"\n',
        encoding="utf-8-sig",
    )
    hand = tmp_path / "hand.csv"
    hand.write_text(
        '"cas","suggested_zh","provenance"\n"222-22-2","","维基"\n',
        encoding="utf-8-sig",
    )

    stats = merge_reviewed_sheet(hand, baseline, reviewed)

    assert stats.cleared == 1
    assert read_reviewed_cells(reviewed) == {"222-22-2": {"provenance": "维基"}}


def test_a_row_outside_the_baseline_is_counted_not_merged(tmp_path) -> None:
    baseline = tmp_path / "baseline.csv"
    baseline.write_text('"cas","suggested_zh"\n"111-11-1","甲名"\n', encoding="utf-8-sig")
    hand = tmp_path / "hand.csv"
    hand.write_text('"cas","suggested_zh"\n"999-99-9","外来名"\n', encoding="utf-8-sig")

    stats = merge_reviewed_sheet(hand, baseline, tmp_path / "reviewed.csv")

    assert stats.unknown_cas == 1
    assert stats.rows == 0


def test_the_baseline_can_come_from_git(tmp_path) -> None:
    """The file on disk is the reviewer's copy, so compare against the commit."""
    hand = tmp_path / "hand.csv"
    hand.write_text(
        '"cas","suggested_zh"\n"111-11-1","乙名改"\n',
        encoding="utf-8-sig",
    )

    stats = merge_reviewed_sheet(hand, "HEAD:docs/zh-names.csv", tmp_path / "reviewed.csv")

    # 111-11-1 is not a row of the committed index, so nothing is invented for it.
    assert stats.changed == 0


def test_a_regeneration_keeps_what_the_reviewer_settled(session, tmp_path) -> None:
    """Proofreading work must survive `zh-names` being run again."""
    session.add(
        Molecule(
            cas="112-61-8",
            preferred_name="methyl octadecanoate",
            iupac_name="methyl octadecanoate",
            formula="C19H38O2",
        )
    )
    session.flush()
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","suggested_zh","alias_zh","provenance"\n"112-61-8","","硬脂酸甲酯","ChemicalBook"\n',
        encoding="utf-8-sig",
    )

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=reviewed)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    # Blank cells in the overlay mean "not reviewed", so the proposal stands.
    assert row["suggested_zh"] == "十八酸甲酯"
    assert row["alias_zh"] == "硬脂酸甲酯"
    assert row["provenance"] == "ChemicalBook"


def test_a_reviewed_name_beats_the_proposal(session, tmp_path) -> None:
    session.add(Molecule(cas="100-52-7", preferred_name="benzaldehyde", formula="C7H6O"))
    session.flush()
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","suggested_zh","alias_zh","provenance"\n"100-52-7","安息香醛","","维基"\n',
        encoding="utf-8-sig",
    )

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=reviewed)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert row["suggested_zh"] == "安息香醛"
    assert row["provenance"] == "维基"


def test_a_reviewed_row_is_high_unless_the_reviewer_rates_it_down(session, tmp_path) -> None:
    """A checked row is 人工拟定; a name kept despite a known gap can still be medium."""
    session.add(Molecule(cas="2463-53-8", preferred_name="(E)-2-nonenal", formula="C9H16O"))
    session.add(Molecule(cas="100-52-7", preferred_name="benzaldehyde", formula="C7H6O"))
    session.flush()
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","suggested_zh","alias_zh","provenance","note","confidence"\n'
        '"2463-53-8","2-壬烯醛","","ChemicalBook/化源网","","medium"\n'
        '"100-52-7","安息香醛","","维基","",""\n',
        encoding="utf-8-sig",
    )

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=reviewed)
    rows = {row["cas"]: row for row in csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))}

    assert (rows["2463-53-8"]["method"], rows["2463-53-8"]["confidence"]) == (
        "人工拟定",
        "medium",
    )
    assert (rows["100-52-7"]["method"], rows["100-52-7"]["confidence"]) == ("人工拟定", "high")


def test_a_missing_overlay_file_is_simply_ignored(session, tmp_path) -> None:
    session.add(Molecule(cas="100-52-7", preferred_name="benzaldehyde", formula="C7H6O"))
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=tmp_path / "absent.csv")
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert row["suggested_zh"] == "苯甲醛"


def test_a_source_backed_name_retires_the_iupac_only_note(session, tmp_path) -> None:
    """The reviewer found a Chinese name, so "only the IUPAC name was available" is stale."""
    session.add(
        Molecule(
            cas="27538-10-9",
            preferred_name="homofuraneol",
            iupac_name="2-ethyl-4-hydroxy-5-methylfuran-3-one",
            formula="C7H10O3",
        )
    )
    session.flush()
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","suggested_zh","provenance"\n"27538-10-9","2-乙基-4-羟基-5-甲基-3(2H)-呋喃酮","化源网"\n',
        encoding="utf-8-sig",
    )

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=reviewed)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert "仅有 IUPAC 名可用" not in row["note"]


def test_a_provenance_alone_also_retires_the_iupac_only_note(session, tmp_path) -> None:
    """Recording the source is itself the check, even when the reviewer kept our name."""
    session.add(
        Molecule(cas="290-37-9", preferred_name="290-37-9", iupac_name="pyrazine", formula="C4H4N2")
    )
    session.flush()
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","alias_zh","provenance"\n"290-37-9","对二氮杂苯","ChemicalBook"\n',
        encoding="utf-8-sig",
    )

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=reviewed)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert "仅有 IUPAC 名可用" not in row["note"]


def test_our_own_derivation_keeps_the_iupac_only_note(session, tmp_path) -> None:
    session.add(
        Molecule(cas="290-37-9", preferred_name="290-37-9", iupac_name="pyrazine", formula="C4H4N2")
    )
    session.flush()
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","provenance"\n"290-37-9","构造"\n',
        encoding="utf-8-sig",
    )

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=reviewed)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert "仅有 IUPAC 名可用" in row["note"]


def test_a_capital_greek_letter_in_a_name_is_lowered(session, tmp_path) -> None:
    """Sources print Α/Β/Γ; a capital Greek letter is never part of the name."""
    session.add(Molecule(cas="6125-24-2", preferred_name="2-nitroethylbenzene", formula="C8H9NO2"))
    session.flush()
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","suggested_zh","alias_zh"\n"6125-24-2","Β-硝基苯乙烷","Α-硝基苯乙烷"\n',
        encoding="utf-8-sig",
    )

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet, reviewed=reviewed)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert row["suggested_zh"] == "β-硝基苯乙烷"
    assert row["alias_zh"] == "α-硝基苯乙烷"


def test_a_row_no_rule_could_name_takes_the_source_name(session, tmp_path) -> None:
    """ChemicalBook's 中文名称 stands in where the rules give up, but only at medium."""
    proposal = propose_zh_name(
        "1-terpinen-4-ol",
        "4-methyl-1-propan-2-ylcyclohex-3-en-1-ol",
        cas="562-74-3",
    )

    assert proposal is not None
    assert (proposal.zh, proposal.origin, proposal.confidence) == (
        "4-萜烯醇",
        SOURCE_ORIGIN,
        "medium",
    )

    session.add(
        Molecule(
            cas="562-74-3",
            preferred_name="1-terpinen-4-ol",
            iupac_name="4-methyl-1-propan-2-ylcyclohex-3-en-1-ol",
            formula="C10H18O",
        )
    )
    session.flush()
    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert (row["method"], row["confidence"], row["provenance"]) == (
        "源站核对",
        "medium",
        "ChemicalBook",
    )


def test_a_hydroperoxide_keeps_its_peroxy_oxygen() -> None:
    """3-hydroperoxyoct-1-ene is -OOH, not -OH: 过氧氢基, never a bare 羟基."""
    proposal = propose_zh_name("octenhydroperoxide", "3-hydroperoxyoct-1-ene")

    assert proposal is not None
    assert proposal.zh == "3-过氧氢基-1-辛烯"
    assert proposal.origin == RULE_ORIGIN


def test_a_name_no_source_carries_is_marked_as_ours() -> None:
    """These 51 names are this project's own derivation, and the sheet has to say so."""
    proposal = propose_zh_name(
        "germacrene D", "(1E,6E,8S)-1-methyl-5-methylidene-...", cas="23986-74-5"
    )

    assert proposal is not None
    assert proposal.zh == "大根香叶烯 D"
    assert proposal.origin == RULE_ORIGIN
    assert "无源站可核" in proposal.note


def test_a_derived_name_can_contradict_its_own_row_and_says_why() -> None:
    """4955-29-7 is called pinocarveol upstream but its formula is the acetate."""
    proposal = propose_zh_name("pinocarveol", "...", cas="4955-29-7")

    assert proposal is not None
    assert proposal.zh == "乙酸松香芹酯"
    assert "按结构取名" in proposal.note


def test_a_row_with_no_source_name_says_so_instead_of_looking_pending(session, tmp_path) -> None:
    """The rows settled as nameless carry that decision, so the sheet is not a to-do."""
    session.add(
        Molecule(
            cas="9999-99-8",
            preferred_name="unobtainium ether",
            iupac_name="",
            formula="",
        )
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert row["suggested_zh"] == ""
    assert "都没有中文名" in row["note"]


def test_a_source_name_does_not_lend_its_geometry_to_another_isomer(session, tmp_path) -> None:
    """31983-27-4 is the (2Z) nitrile; ChemicalBook prints (E) for it."""
    session.add(
        Molecule(
            cas="31983-27-4",
            preferred_name="31983-27-4",
            iupac_name="(2Z)-3,7-dimethylocta-2,6-dienenitrile",
            formula="C10H15N",
        )
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text("utf-8-sig")))))

    assert row["suggested_zh"] == "3,7-二甲基-2,6-辛二烯腈"
    assert "(2Z)" in row["note"]


def test_a_locant_less_name_does_not_name_the_wrong_ester() -> None:
    """Flavornet's "octyl acetate" row is the 2-isomer (2051-50-5), not the 1-isomer."""
    assert propose_zh_name("octyl acetate", "octan-2-yl acetate", cas="2051-50-5").zh == (
        "乙酸-2-辛酯"
    )
    # The plain trade name still applies where the structure is the 1-isomer.
    assert propose_zh_name("octyl acetate", "octyl acetate", cas="112-14-1").zh == "乙酸辛酯"


def test_a_comma_inside_a_number_does_not_split_an_alias() -> None:
    """1,8-桉树脑 is one name; the comma is a locant separator, not a delimiter."""
    assert _split_aliases("桉叶油素、1,8-桉树脑") == ["桉叶油素", "1,8-桉树脑"]
    assert _split_aliases("甲,乙；丙") == ["甲", "乙", "丙"]
    # What a reviewer writes to say the row has no other name.
    assert _split_aliases("-") == []
    assert _split_aliases("无") == []


def test_a_greek_locant_list_is_one_alias() -> None:
    """α,α-二甲基 and α,4-二甲基 are single locant lists, not two aliases."""
    assert _split_aliases("4-乙基-α,α-二甲基苯丙醛") == ["4-乙基-α,α-二甲基苯丙醛"]
    assert _split_aliases("α,4-二甲基苯丙醛、海风醛") == ["α,4-二甲基苯丙醛", "海风醛"]


def test_an_ester_is_acid_then_alcohol_never_the_english_order() -> None:
    """English says alcohol first; Chinese says acid first."""
    assert propose_zh_name("isopropyl hexanoate").zh == "己酸异丙酯"
    assert propose_zh_name("hexyl methylbutyrate", "hexyl 2-methylbutanoate").zh == "2-甲基丁酸己酯"
    assert propose_zh_name("x", "octan-3-yl acetate").zh == "乙酸-3-辛酯"
    # Double esters and ringed alcohols are out of reach and stay unnamed.
    assert propose_zh_name("diethyl malonate", "diethyl propanedioate") is None


def test_a_lactone_is_named_for_its_total_chain_not_its_substituent() -> None:
    """5-butyloxolan-2-one is the γ-lactone of the 8-carbon acid, so γ-辛内酯."""
    assert propose_zh_name("γ-octalactone", "5-butyloxolan-2-one").zh == "γ-辛内酯"
    assert propose_zh_name("δ-undecalactone", "6-hexyloxan-2-one").zh == "δ-十一内酯"
    assert propose_zh_name("4-hexanolide", "5-ethyloxolan-2-one").zh == "γ-己内酯"
    # A substituent on the ring makes it no longer a plain γ/δ-内酯.
    assert propose_zh_name("x", "4-methyl-5-pentyloxolan-2-one") is None


def test_a_hydrate_keeps_the_word_hydrate() -> None:
    """sabinene hydrate is C10H18O -- water bound in the molecule, not a process."""
    assert propose_zh_name("trans-sabinene hydrate").zh == "反式-水合香桧烯"
    assert propose_zh_name("α-fenchyl alcohol").zh == "α-葑醇"


def test_bornyl_esters_read_as_acid_plus_borneol() -> None:
    """丁酸龙脑酯, not 丁酸龙脑基酯: the trade-ester rule drops the 基.

    This name is composed by the rule rather than copied from a catalogue, so it
    must not claim the confidence an attested trade name gets.
    """
    proposal = propose_zh_name("bornyl butyrate")
    assert proposal is not None
    assert proposal.zh == "丁酸龙脑酯"
    assert proposal.origin == RULE_ORIGIN
    assert proposal.confidence == "medium"
    assert propose_zh_name("isobornyl formate").zh == "甲酸异龙脑酯"
    assert propose_zh_name("bornyl isovalerate").zh == "异戊酸龙脑酯"


def test_ionone_is_a_parent_name_with_the_greek_as_prefix() -> None:
    """α-/β-ionone share one base; the formal spelling is 紫罗兰酮."""
    assert propose_zh_name("α-ionone").zh == "α-紫罗兰酮"
    assert propose_zh_name("beta-ionone").zh == "β-紫罗兰酮"


def test_ionone_rows_carry_every_spelling_in_circulation(session, tmp_path) -> None:
    session.add(
        Molecule(
            cas="127-41-3",
            preferred_name="α-ionone",
            iupac_name="(E)-4-(2,6,6-trimethylcyclohex-2-en-1-yl)but-3-en-2-one",
            formula="C13H20O",
        )
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text(encoding="utf-8-sig")))))

    assert row["suggested_zh"] == "α-紫罗兰酮"
    assert row["alias_zh"] == "甲位紫罗兰酮、紫罗酮、香堇酮"


def test_a_terpene_family_takes_its_greek_prefix() -> None:
    """zh.wikipedia's C15H24 index ties each name to a CAS; the prefix rides along."""
    assert propose_zh_name("α-copaene").zh == "α-古巴烯"
    assert propose_zh_name("β-selinene").zh == "β-芹子烯"
    assert propose_zh_name("δ-3-carene").zh == "δ-3-蒈烯"
    assert propose_zh_name("(E)-α-bergamotene").zh == "反式-α-香柑油烯"


def test_a_terpene_row_offers_the_second_spelling_as_alias(session, tmp_path) -> None:
    session.add(
        Molecule(
            cas="3856-25-5",
            preferred_name="α-copaene",
            iupac_name="(1R,2S,6S,7S,8S)-1,3-dimethyl-8-propan-2-yltricyclo[4.4.0.02,7]dec-3-ene",
            formula="C15H24",
        )
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text(encoding="utf-8-sig")))))

    assert row["suggested_zh"] == "α-古巴烯"
    assert row["alias_zh"] == "胡椒烯"


def test_an_epi_prefix_keeps_its_locant() -> None:
    """10-epi-γ-eudesmol is 10-表-γ-桉叶醇, not a lost "epi" or a bare γ-桉叶醇."""
    assert propose_zh_name("10-epi-γ-eudesmol").zh == "10-表-γ-桉叶醇"
    assert propose_zh_name("7-epi-alpha-eudesmol").zh == "7-表-α-桉叶醇"
    assert split_stereo("10-epi-γ-eudesmol") == (["10-表-", "γ"], "eudesmol")


def test_a_family_name_yields_to_the_isomer_its_cas_names() -> None:
    """Flavornet calls 123123-38-6 just "eudesmol"; the CAS is 7-epi-alpha."""
    proposal = propose_zh_name("eudesmol", None, cas="123123-38-6")

    assert proposal is not None
    assert proposal.zh == "7-表-α-桉叶醇"
    assert proposal.origin == ESTABLISHED_ORIGIN
    # The family name still applies to a row with no CAS to settle it.
    plain = propose_zh_name("eudesmol", None)
    assert plain is not None and plain.zh == "桉叶醇"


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


def test_a_retained_radical_is_not_spelled_out() -> None:
    """香叶/芳樟/香茅/橙花叔/肉桂 carry their own geometry, so no 反式 is stacked on."""
    assert propose_zh_name("x", "[(2E)-3,7-dimethylocta-2,6-dienyl] formate").zh == "甲酸香叶酯"
    assert propose_zh_name("linalyl valerate", "3,7-dimethylocta-1,6-dien-3-yl pentanoate").zh == (
        "戊酸芳樟酯"
    )
    assert propose_zh_name("citronellyl butyrate", "3,7-dimethyloct-6-enyl butanoate").zh == (
        "丁酸香茅酯"
    )
    assert propose_zh_name("x", "[(6E)-3,7,11-trimethyldodeca-1,6,10-trien-3-yl] acetate").zh == (
        "乙酸橙花叔酯"
    )
    assert propose_zh_name("x", "[(E)-3-phenylprop-2-enyl] formate").zh == "甲酸肉桂酯"
    assert propose_zh_name("x", "prop-2-enyl heptanoate").zh == "庚酸烯丙酯"


def test_bracketed_esters_keep_the_stereo_on_the_alcohol() -> None:
    """The IUPAC spelling brackets the radical, and the (E)/(Z) sits inside it."""
    assert propose_zh_name("x", "[(Z)-hex-3-enyl] acetate").zh == "乙酸顺式-3-己烯酯"
    assert propose_zh_name("x", "[(E)-hex-2-enyl] formate").zh == "甲酸反式-2-己烯酯"
    assert propose_zh_name("x", "[(Z)-hex-3-enyl] 2-methylbutanoate").zh == (
        "2-甲基丁酸顺式-3-己烯酯"
    )
    # A ringed radical still cannot be read, bracketed or not.
    assert propose_zh_name("x", "[(1S,3R,5S)-3-bicyclo[3.1.1]heptanyl] acetate") is None


def test_a_dash_in_the_alias_cell_means_none_not_undecided() -> None:
    """A cleared alias cell would otherwise read as "ask again" and come back."""
    assert _alias_cell("冰片基丁酸酯、丁酸冰片酯", "-") == ""
    assert _alias_cell("冰片基丁酸酯、丁酸冰片酯", "") == "冰片基丁酸酯、丁酸冰片酯"


def test_an_alias_is_dropped_once_it_becomes_the_name() -> None:
    """2-癸烯醛 was an alias; after a rename it must not appear twice on the row."""
    assert _alias_cell("反式-2-癸烯醛、2-癸烯醛", "", "反式-2-癸烯醛") == "2-癸烯醛"


def test_a_name_is_never_listed_as_its_own_alias() -> None:
    proposal = ZhNameProposal("冰片基丁酸酯", ESTABLISHED_ORIGIN, "high")

    aliases = _known_aliases("13109-70-1", "bornyl butyrate", proposal)

    assert aliases == "丁酸冰片酯"


def test_a_rule_name_still_gets_its_trade_spelling_as_an_alias() -> None:
    """乙酸叶醇酯 belongs to hexenyl acetate even though no catalogue named the row."""
    proposal = propose_zh_name("hexenyl acetate", "[(Z)-hex-3-enyl] acetate")

    assert proposal is not None
    assert proposal.zh == "乙酸顺式-3-己烯酯"
    assert _known_aliases("3681-71-8", "hexenyl acetate", proposal) == "乙酸叶醇酯、乙酸-3-己烯酯"


def test_a_substituted_chain_keeps_every_locant() -> None:
    """The fragment table used to drop them (甲基丁酮 for 3-methylbutan-2-one)."""
    assert propose_zh_name("citronellal", "3,7-dimethyloct-6-enal").zh == "香茅醛"
    assert propose_zh_name("x", "3,7-dimethyloctan-1-ol").zh == "3,7-二甲基-1-辛醇"
    assert propose_zh_name("x", "4-methylpent-3-en-2-one").zh == "4-甲基-3-戊烯-2-酮"
    assert propose_zh_name("x", "3-methylbutan-2-one").zh == "3-甲基-2-丁酮"
    # A bare parent needs no separator; a locanted one does (3,7-二甲基-6-辛烯醛).
    assert propose_zh_name("x", "2-methylundecanal").zh == "2-甲基十一醛"
    assert propose_zh_name("x", "6,10,14-trimethylpentadecan-2-one").zh == "6,10,14-三甲基-2-十五酮"
    assert propose_zh_name("x", "oct-1-ene").zh == "1-辛烯"
    assert propose_zh_name("x", "decanedioic acid").zh == "癸二酸"
    # Multi-character numerals need 碳, or 十一二烯 reads as "eleven diene".
    assert propose_zh_name("x", "(5E)-6,10-dimethylundeca-5,9-dien-2-one").zh == (
        "(5E)-6,10-二甲基-5,9-十一碳二烯-2-酮"
    )
    # A ring parent is still out of reach.
    assert propose_zh_name("x", "1-methylcyclohexene") is None


def test_an_ester_named_from_the_acid_side() -> None:
    """IUPAC writes ethyl (E)-oct-2-enoate; Chinese again says the acid first."""
    assert propose_zh_name("x", "ethyl (E)-oct-2-enoate").zh == "反式-2-辛烯酸乙酯"
    assert propose_zh_name("x", "methyl (2E)-3,7-dimethylocta-2,6-dienoate").zh == (
        "反式-3,7-二甲基-2,6-辛二烯酸甲酯"
    )
    # A stereocentre on the acid is refused rather than silently dropped.
    assert propose_zh_name("x", "ethyl (2S)-2-methylbutanoate") is None


def test_aromatic_and_terpene_radicals_keep_their_trade_names() -> None:
    """苯乙 alone means the 2-isomer, so the 1-isomer has to keep its locant."""
    assert propose_zh_name("x", "2-phenylethyl acetate").zh == "乙酸苯乙酯"
    assert propose_zh_name("x", "1-phenylethyl acetate").zh == "乙酸-1-苯乙酯"
    assert propose_zh_name("x", "benzyl propanoate").zh == "丙酸苄酯"
    assert propose_zh_name("carvyl acetate").zh == "乙酸香芹酯"
    assert propose_zh_name("isopulegyl acetate").zh == "乙酸异蒲勒酯"
    assert propose_zh_name("x", "3-sulfanylhexyl acetate").zh == "乙酸-3-巯基己酯"


def test_an_epoxy_enal_keeps_the_ring_locants() -> None:
    """epoxy-2-nonenal is the 4,5-epoxide; 环氧-2-壬烯醛 does not say where it sits."""
    assert _render_epoxy_enal("epoxy-2-nonenal") == "4,5-环氧-2-壬烯醛"
    assert _render_epoxy_enal("epoxy-2-undecenal") == "4,5-环氧-2-十一烯醛"
    # The ring is two and three positions past the double bond, whatever it is.
    assert _render_epoxy_enal("epoxy-3-nonenal") == "5,6-环氧-3-壬烯醛"
    assert _render_epoxy_enal("epoxy-2-nonanol") is None
    assert propose_zh_name("epoxy-2-nonenal", "(E)-3-(3-butyloxiran-2-yl)prop-2-enal").zh == (
        "4,5-环氧-2-壬烯醛"
    )


def test_rings_are_read_from_known_pieces() -> None:
    proposal = propose_zh_name("2,5-dimethyl-3-ethylpyrazine")

    assert proposal is not None
    assert proposal.zh == "2,5-二甲基-3-乙基吡嗪"
    assert proposal.confidence == "low"


def test_a_systematic_name_from_the_iupac_field_carries_a_note() -> None:
    proposal = propose_zh_name("some upstream label", "butan-1-ol")

    assert proposal is not None
    assert proposal.zh == "1-丁醇"
    assert proposal.confidence == "medium"
    assert "IUPAC" in proposal.note


def test_an_industry_name_is_high_wherever_it_was_found() -> None:
    """己酸 is an industry name whether it came from 'caproic acid' or the structure."""
    from_english = propose_zh_name("caproic acid", "hexanoic acid")
    from_iupac_only = propose_zh_name("111-14-8", "hexanoic acid")

    assert from_english is not None and from_iupac_only is not None
    assert (from_english.zh, from_english.confidence) == ("己酸", "high")
    assert (from_iupac_only.zh, from_iupac_only.confidence) == ("己酸", "high")


def test_confidence_never_contradicts_the_method_column(session, tmp_path) -> None:
    """A reviewer reading 'method=人工拟定, confidence=low' sees a bug, not nuance."""
    session.add_all(
        [
            Molecule(cas="121-33-5", preferred_name="vanillin"),
            Molecule(cas="142-62-1", preferred_name="caproic acid", iupac_name="hexanoic acid"),
            Molecule(cas="111-14-8", preferred_name="111-14-8", iupac_name="heptanoic acid"),
            Molecule(cas="123-38-6", preferred_name="propanal"),
            Molecule(cas="123-32-0", preferred_name="2,5-dimethylpyrazine"),
        ]
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    rows = list(csv.DictReader(io.StringIO(sheet.read_text(encoding="utf-8-sig"))))

    pairs = {(row["method"], row["confidence"]) for row in rows if row["method"]}
    assert ("人工拟定", "low") not in pairs
    assert ("人工拟定", "medium") not in pairs
    assert ("规则推导", "high") not in pairs


def test_a_greek_letter_stays_with_the_name_it_belongs_to() -> None:
    """α-pinene's Greek letter is part of the trade name, not a prefix we add."""
    assert propose_zh_name("alpha-pinene").zh == "α-蒎烯"
    # And a Greek letter that is not part of the trade name is added in front.
    assert propose_zh_name("β-farnesene").zh == "β-金合欢烯"


def test_several_e_z_designators_become_chinese_words() -> None:
    """(E,E) reads 反式,反式-; locanted designators keep their locants."""
    assert propose_zh_name("(E,E)-farnesyl acetate").zh == "反式,反式-乙酸金合欢酯"
    assert propose_zh_name("(2E,4E)-deca-2,4-dienal").zh == "(2E,4E)-2,4-癸二烯醛"
    assert propose_zh_name("(Z,Z)-something", None) is None


def test_more_specific_stereo_comes_from_the_structure() -> None:
    """106-28-5 is called '(E)-farnesol' but is (2E,6E): one 反式 loses a bond."""
    proposal = propose_zh_name("(E)-farnesol", "(2E,6E)-3,7,11-trimethyldodeca-2,6,10-trien-1-ol")

    assert proposal is not None
    assert proposal.zh == "(2E,6E)-金合欢醇"
    assert "IUPAC" in proposal.note


def test_a_less_specific_structure_does_not_downgrade_the_label() -> None:
    """(E)-2-hexenal with a stereo-free IUPAC name keeps the 反式."""
    proposal = propose_zh_name("(E)-2-hexenal", "hex-2-enal")

    assert proposal is not None
    assert proposal.zh == "反式-2-己烯醛"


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


def test_one_chinese_name_for_two_molecules_is_reported(session) -> None:
    """A name shared by two structures is a duplicate or a translation mistake."""
    session.add_all(
        [
            Molecule(cas="103-37-7", preferred_name="benzyl butanoate", formula="C11H14O2"),
            Molecule(cas="120-51-4", preferred_name="benzyl butanoate", formula="C14H12O2"),
        ]
    )
    session.flush()

    collisions = find_name_collisions(session)

    assert list(collisions) == ["丁酸苄酯"]
    assert {cas for cas, _ in collisions["丁酸苄酯"]} == {"103-37-7", "120-51-4"}


def test_two_different_esters_do_not_collide(session) -> None:
    """Benzyl butanoate is 丁酸苄酯; benzyl benzoate is 苯甲酸苄酯 -- different molecules."""
    session.add_all(
        [
            Molecule(cas="103-37-7", preferred_name="benzyl butanoate", formula="C11H14O2"),
            Molecule(cas="120-51-4", preferred_name="benzyl benzoate", formula="C14H12O2"),
        ]
    )
    session.flush()

    assert find_name_collisions(session) == {}
    assert propose_zh_name("benzyl butanoate").zh == "丁酸苄酯"
    assert propose_zh_name("benzyl benzoate").zh == "苯甲酸苄酯"


def test_the_sheet_reports_collisions(session, tmp_path) -> None:
    session.add_all(
        [
            Molecule(cas="103-37-7", preferred_name="benzyl butanoate"),
            Molecule(cas="120-51-4", preferred_name="benzyl butanoate"),
        ]
    )
    session.flush()

    summary = write_zh_name_sheet(session, tmp_path / "sheet.csv")

    assert summary.collisions == 1


def test_a_name_a_second_row_only_carries_as_alias_is_reported_apart(session, tmp_path) -> None:
    """A shared alias is a different finding from a shared preferred name."""
    session.add_all(
        [
            Molecule(cas="103-37-7", preferred_name="benzyl butanoate", formula="C11H14O2"),
            Molecule(cas="120-51-4", preferred_name="benzyl benzoate", formula="C14H12O2"),
        ]
    )
    session.flush()
    decided = {"120-51-4": {"alias_zh": "丁酸苄酯"}}

    shared = find_shared_names(session, decided)

    assert [(cas, role) for cas, _formula, role in shared["丁酸苄酯"]] == [
        ("103-37-7", "正名"),
        ("120-51-4", "别名"),
    ]
    assert find_name_collisions(session, decided) == {}
    reviewed = tmp_path / "reviewed.csv"
    reviewed.write_text(
        '"cas","alias_zh"\n"120-51-4","丁酸苄酯"\n',
        encoding="utf-8-sig",
    )
    summary = write_zh_name_sheet(session, tmp_path / "sheet.csv", reviewed=reviewed)

    assert (summary.collisions, summary.shared_aliases) == (0, 1)


def test_a_reviewer_decided_name_is_checked_for_collisions(session) -> None:
    """The reviewer's name is the one that reaches the database, so it is the one checked."""
    session.add_all(
        [
            Molecule(cas="103-37-7", preferred_name="benzyl butanoate"),
            Molecule(cas="120-51-4", preferred_name="benzyl benzoate"),
        ]
    )
    session.flush()

    collisions = find_name_collisions(session, {"120-51-4": {"suggested_zh": "丁酸苄酯"}})

    assert list(collisions) == ["丁酸苄酯"]


def test_the_two_furanone_isomers_share_the_soy_sauce_trade_name(session, tmp_path) -> None:
    """27538-09-6 and 27538-10-9 are the positional isomers behind FEMA NO. 3623."""
    session.add_all(
        [
            Molecule(
                cas="27538-09-6",
                preferred_name="methyl furaneol",
                iupac_name="5-ethyl-4-hydroxy-2-methylfuran-3-one",
                formula="C7H10O3",
            ),
            Molecule(
                cas="27538-10-9",
                preferred_name="homofuraneol",
                iupac_name="2-ethyl-4-hydroxy-5-methylfuran-3-one",
                formula="C7H10O3",
            ),
        ]
    )
    session.flush()

    shared = find_shared_names(session)

    assert {cas for cas, _formula, _role in shared["酱油酮"]} == {"27538-09-6", "27538-10-9"}
    assert find_name_collisions(session) == {}
    assert write_zh_name_sheet(session, tmp_path / "sheet.csv").shared_aliases == 1


def test_the_sheet_quotes_fields_that_contain_spaces_or_commas(session, tmp_path) -> None:
    """A spreadsheet that splits on spaces must not split 'phenyl cyanide'."""
    session.add(
        Molecule(
            cas="100-47-0",
            preferred_name="phenyl cyanide",
            iupac_name="benzonitrile",
            formula="C7H5N",
        )
    )
    session.add(
        Molecule(
            cas="18138-04-0",
            preferred_name="diethylmethyl pyrazine",
            iupac_name="2,3-diethyl-5-methylpyrazine",
            formula="C9H14N2",
        )
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    text = sheet.read_text(encoding="utf-8-sig")

    assert '"phenyl cyanide"' in text
    assert '"2,3-diethyl-5-methylpyrazine"' in text
    rows = list(csv.DictReader(io.StringIO(text)))
    by_cas = {row["cas"]: row for row in rows}
    assert by_cas["100-47-0"]["en_name"] == "phenyl cyanide"
    assert by_cas["18138-04-0"]["iupac_name"] == "2,3-diethyl-5-methylpyrazine"


def test_the_sheet_names_the_isomer_and_keeps_the_family_name_as_alias(session, tmp_path) -> None:
    session.add(
        Molecule(
            cas="123123-38-6",
            preferred_name="eudesmol",
            iupac_name=(
                "2-[(2S,4aR,8aR)-4a,8-dimethyl-2,3,4,5,6,8a-hexahydro-1H-naphthalen-2-yl]"
                "propan-2-ol"
            ),
            formula="C15H26O",
        )
    )
    session.flush()

    sheet = tmp_path / "sheet.csv"
    write_zh_name_sheet(session, sheet)
    row = next(iter(csv.DictReader(io.StringIO(sheet.read_text(encoding="utf-8-sig")))))

    assert row["suggested_zh"] == "7-表-α-桉叶醇"
    assert row["alias_zh"] == "桉叶醇"
    assert "eudesmol 是全族通名" in row["note"]


def _reviewed_sheet(tmp_path: Path, rows: list[dict[str, str]], *, encoding: str) -> Path:
    path = tmp_path / "reviewed.csv"
    fields = ["cas", "en_name", "suggested_zh", "alias_zh", "note"]
    with path.open("w", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})
    return path


def test_a_reviewed_sheet_reaches_the_database(session, tmp_path) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin"))
    session.flush()

    sheet = _reviewed_sheet(
        tmp_path,
        [{"cas": "121-33-5", "en_name": "vanillin", "suggested_zh": "香兰素", "note": ""}],
        encoding="utf-8-sig",
    )
    stats = import_review_sheet(session, read_review_sheet(sheet))

    assert (stats.imported, stats.blank) == (1, 0)
    name = session.scalar(select(MoleculeName))
    assert name is not None
    assert (name.text, name.lang, name.source) == ("香兰素", "zh", "review")
    # The upstream English name is what upstream said; it is never overwritten.
    assert session.scalar(select(Molecule.preferred_name)) == "vanillin"


def test_a_sheet_saved_in_the_system_code_page_still_reads(session, tmp_path) -> None:
    """LibreOffice on a Chinese Windows writes GBK unless told otherwise."""
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin"))
    session.flush()
    sheet = _reviewed_sheet(
        tmp_path,
        [{"cas": "121-33-5", "en_name": "vanillin", "suggested_zh": "香兰素", "note": ""}],
        encoding="gb18030",
    )

    stats = import_review_sheet(session, read_review_sheet(sheet))

    assert stats.imported == 1
    assert session.scalar(select(MoleculeName.text)) == "香兰素"


def test_blank_cells_mean_unverified_not_unnamed(session, tmp_path) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin"))
    session.flush()
    sheet = _reviewed_sheet(
        tmp_path,
        [{"cas": "121-33-5", "en_name": "vanillin", "suggested_zh": "", "note": "待定"}],
        encoding="utf-8-sig",
    )

    stats = import_review_sheet(session, read_review_sheet(sheet))

    assert (stats.blank, stats.imported) == (1, 0)
    assert session.scalar(select(MoleculeName)) is None


def test_a_second_pass_updates_instead_of_duplicating(session, tmp_path) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin"))
    session.flush()
    first = _reviewed_sheet(
        tmp_path,
        [{"cas": "121-33-5", "en_name": "vanillin", "suggested_zh": "香兰素", "note": ""}],
        encoding="utf-8-sig",
    )
    import_review_sheet(session, read_review_sheet(first))

    corrected = tmp_path / "corrected.csv"
    corrected.write_text(
        '"cas","en_name","suggested_zh","note"\n"121-33-5","vanillin","香草醛","复核改用惯用名"\n',
        encoding="utf-8-sig",
    )
    stats = import_review_sheet(session, read_review_sheet(corrected))

    assert (stats.updated, stats.imported) == (1, 0)
    assert len(session.scalars(select(MoleculeName)).all()) == 1
    assert session.scalar(select(MoleculeName.text)) == "香草醛"


def test_unknown_and_duplicate_rows_are_counted_not_imported(session, tmp_path) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin"))
    session.flush()
    sheet = _reviewed_sheet(
        tmp_path,
        [
            {"cas": "9999-99-8", "en_name": "x", "suggested_zh": "不存在", "note": ""},
            {"cas": "121-33-5", "en_name": "vanillin", "suggested_zh": "香兰素", "note": ""},
            {"cas": "121-33-5", "en_name": "vanillin", "suggested_zh": "香兰素", "note": ""},
        ],
        encoding="utf-8-sig",
    )

    stats = import_review_sheet(session, read_review_sheet(sheet))

    assert (stats.unknown_cas, stats.duplicates, stats.imported) == (1, 1, 1)


def test_aliases_are_stored_beside_the_preferred_name(session, tmp_path) -> None:
    """法尼醇 is a real alternative for 金合欢醇; it must be storable."""
    session.add(Molecule(cas="106-28-5", preferred_name="(E)-farnesol"))
    session.flush()
    sheet = _reviewed_sheet(
        tmp_path,
        [
            {
                "cas": "106-28-5",
                "en_name": "(E)-farnesol",
                "suggested_zh": "金合欢醇",
                "alias_zh": "法尼醇；法呢醇",
                "note": "",
            }
        ],
        encoding="utf-8-sig",
    )

    stats = import_review_sheet(session, read_review_sheet(sheet))

    assert (stats.imported, stats.aliases_added) == (1, 2)
    rows = session.scalars(select(MoleculeName).order_by(MoleculeName.text)).all()
    assert {row.text for row in rows} == {"金合欢醇", "法尼醇", "法呢醇"}
    assert [row.text for row in rows if row.is_preferred] == ["金合欢醇"]


def test_importing_twice_does_not_duplicate_aliases(session, tmp_path) -> None:
    session.add(Molecule(cas="106-28-5", preferred_name="(E)-farnesol"))
    session.flush()
    sheet = _reviewed_sheet(
        tmp_path,
        [
            {
                "cas": "106-28-5",
                "en_name": "x",
                "suggested_zh": "金合欢醇",
                "alias_zh": "法尼醇",
                "note": "",
            }
        ],
        encoding="utf-8-sig",
    )

    import_review_sheet(session, read_review_sheet(sheet))
    again = import_review_sheet(session, read_review_sheet(sheet))

    assert (again.imported, again.aliases_added) == (0, 0)
    assert len(session.scalars(select(MoleculeName)).all()) == 2


def test_a_changed_note_is_imported_even_when_the_name_stayed(session, tmp_path) -> None:
    """The note explains the name; improving it without renaming must still land."""
    session.add(Molecule(cas="106-28-5", preferred_name="(E)-farnesol"))
    session.flush()
    first = _reviewed_sheet(
        tmp_path,
        [{"cas": "106-28-5", "suggested_zh": "金合欢醇", "note": "维基这么叫"}],
        encoding="utf-8-sig",
    )
    import_review_sheet(session, read_review_sheet(first))
    second = _reviewed_sheet(
        tmp_path,
        [{"cas": "106-28-5", "suggested_zh": "金合欢醇", "note": "维基与 ChemicalBook 都这么叫"}],
        encoding="utf-8-sig",
    )

    import_review_sheet(session, read_review_sheet(second))

    stored = session.scalar(select(MoleculeName).where(MoleculeName.is_preferred.is_(True)))
    assert stored is not None
    assert stored.note == "维基与 ChemicalBook 都这么叫"


def test_changing_the_preferred_name_keeps_the_aliases_the_sheet_lists(session, tmp_path) -> None:
    session.add(Molecule(cas="106-28-5", preferred_name="(E)-farnesol"))
    session.flush()
    first = _reviewed_sheet(
        tmp_path,
        [{"cas": "106-28-5", "en_name": "x", "suggested_zh": "金合欢醇", "note": ""}],
        encoding="utf-8-sig",
    )
    import_review_sheet(session, read_review_sheet(first))
    session.add(
        MoleculeName(molecule_id=1, lang="zh", text="法尼醇", source="review", is_preferred=False)
    )
    session.flush()

    corrected = tmp_path / "corrected.csv"
    corrected.write_text(
        '"cas","en_name","suggested_zh","alias_zh","note"\n"106-28-5","x","法呢醇","法尼醇",""\n',
        encoding="utf-8-sig",
    )
    stats = import_review_sheet(session, read_review_sheet(corrected))

    assert stats.updated == 1
    rows = session.scalars(select(MoleculeName)).all()
    assert [row.text for row in rows if row.is_preferred] == ["法呢醇"]
    assert "法尼醇" in {row.text for row in rows if not row.is_preferred}


def test_clearing_an_alias_takes_it_out_of_the_database(session, tmp_path) -> None:
    """甲酸芳樟醇 was wrong; a cell cleared to empty must delete the row, not keep it."""
    session.add(Molecule(cas="115-99-1", preferred_name="linalyl formate"))
    session.flush()
    first = tmp_path / "first.csv"
    first.write_text(
        '"cas","en_name","suggested_zh","alias_zh","note"\n'
        '"115-99-1","linalyl formate","甲酸芳樟酯","甲酸芳樟醇",""\n',
        encoding="utf-8-sig",
    )
    import_review_sheet(session, read_review_sheet(first))

    cleared = tmp_path / "cleared.csv"
    cleared.write_text(
        '"cas","en_name","suggested_zh","alias_zh","note"\n'
        '"115-99-1","linalyl formate","甲酸芳樟酯","",""\n',
        encoding="utf-8-sig",
    )
    stats = import_review_sheet(session, read_review_sheet(cleared))

    assert stats.aliases_removed == 1
    assert [row.text for row in session.scalars(select(MoleculeName)).all()] == ["甲酸芳樟酯"]


def test_promoting_an_existing_alias_does_not_duplicate_the_text(session, tmp_path) -> None:
    """Renaming 金合欢醇 to 法尼醇 must reuse the alias row, not add a twin."""
    session.add(Molecule(cas="106-28-5", preferred_name="(E)-farnesol"))
    session.flush()
    first = _reviewed_sheet(
        tmp_path,
        [
            {
                "cas": "106-28-5",
                "en_name": "x",
                "suggested_zh": "金合欢醇",
                "alias_zh": "法尼醇",
                "note": "",
            }
        ],
        encoding="utf-8-sig",
    )
    import_review_sheet(session, read_review_sheet(first))

    corrected = tmp_path / "corrected.csv"
    corrected.write_text(
        '"cas","en_name","suggested_zh","alias_zh","note"\n"106-28-5","x","法尼醇","",""\n',
        encoding="utf-8-sig",
    )
    stats = import_review_sheet(session, read_review_sheet(corrected))

    assert stats.updated == 1
    rows = session.scalars(select(MoleculeName)).all()
    assert [row.text for row in rows] == ["法尼醇"]
    assert rows[0].is_preferred


def test_a_dry_run_changes_nothing(session, tmp_path) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin"))
    session.flush()
    sheet = _reviewed_sheet(
        tmp_path,
        [{"cas": "121-33-5", "en_name": "vanillin", "suggested_zh": "香兰素", "note": ""}],
        encoding="utf-8-sig",
    )

    stats = import_review_sheet(session, read_review_sheet(sheet), dry_run=True)

    assert stats.imported == 1
    assert session.scalar(select(MoleculeName)) is None
