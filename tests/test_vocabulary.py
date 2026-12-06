from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.models import Descriptor, DescriptorConcept
from olfactory_map.services.vocabulary import (
    find_near_duplicate_terms,
    seed_vocabulary,
    suggest_gap_concepts,
    term_zh,
)


def _concept_id(session: Session, slug: str) -> int:
    concept_id = session.scalar(select(DescriptorConcept.id).where(DescriptorConcept.slug == slug))
    assert concept_id is not None
    return int(concept_id)


def test_a_misspelt_term_is_offered_the_concept_it_looks_like(session: Session) -> None:
    seed_vocabulary(session)
    session.add(Descriptor(lang="en", text="flowry", normalized="flowry", concept_id=None))
    session.flush()

    suggestions = suggest_gap_concepts(session)

    gap = next(item for item in suggestions if item.term == "flowry")
    assert gap.lang == "en"
    assert gap.candidates[0].concept_slug == "floral"
    assert 0.7 <= gap.candidates[0].score < 1.0


def test_an_unrelated_term_gets_no_suggestion(session: Session) -> None:
    """Nothing is better than a confidently wrong mapping."""
    seed_vocabulary(session)
    session.add(Descriptor(lang="en", text="zqxjv", normalized="zqxjv", concept_id=None))
    session.flush()

    assert [item.term for item in suggest_gap_concepts(session)] == []


def test_language_orders_the_comparison(session: Session) -> None:
    """A Chinese gap is matched against Chinese terms, not against 'flower'."""
    seed_vocabulary(session)
    session.add(Descriptor(lang="zh", text="花香味儿", normalized="花香味儿", concept_id=None))
    session.flush()

    gap = suggest_gap_concepts(session)[0]

    assert gap.lang == "zh"
    assert gap.candidates[0].concept_slug == "floral"


def test_terms_in_different_concepts_that_read_alike_are_reported(session: Session) -> None:
    """Two spellings of one idea split every search in half."""
    seed_vocabulary(session)
    session.add(
        Descriptor(
            lang="en",
            text="greens",
            normalized="greens",
            concept_id=_concept_id(session, "vegetal"),
        )
    )
    session.flush()

    pairs = {(item.term, item.other_term) for item in find_near_duplicate_terms(session)}

    assert ("green", "greens") in pairs


def test_two_aliases_of_one_concept_are_not_a_duplicate(session: Session) -> None:
    """Near-identical spellings inside one concept are just aliases."""
    seed_vocabulary(session)
    vegetal = _concept_id(session, "vegetal")
    session.add_all(
        [
            Descriptor(lang="en", text="greens", normalized="greens", concept_id=vegetal),
            Descriptor(lang="en", text="greenss", normalized="greenss", concept_id=vegetal),
        ]
    )
    session.flush()

    pairs = {(item.term, item.other_term) for item in find_near_duplicate_terms(session)}

    assert ("greens", "greenss") not in pairs


def test_a_term_gets_its_own_chinese_word_not_the_concept_name() -> None:
    """``paint`` is 油漆味; 化学 is the concept it is filed under, not a translation."""
    assert term_zh("paint") == "油漆味"
    assert term_zh("Pungent") == "刺鼻"
    assert term_zh("not-a-word-we-know") is None
    assert term_zh(None) is None
