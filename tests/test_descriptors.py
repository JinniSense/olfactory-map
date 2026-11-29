from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.models import Descriptor, DescriptorConcept
from olfactory_map.services.descriptors import detect_lang, normalize_term, split_terms
from olfactory_map.services.vocabulary import (
    VocabConcept,
    build_term_index,
    load_vocab,
    seed_vocabulary,
)


def test_normalize_term_folds_width_case_and_punctuation() -> None:
    assert normalize_term("  Ｆｌｏｒａｌ， ") == "floral"
    assert normalize_term("花香。") == "花香"
    assert normalize_term("  sweet   creamy ") == "sweet creamy"


def test_split_terms_handles_cjk_and_ascii_separators() -> None:
    assert split_terms("citrus, lemon; orange、甜香 / 青草") == [
        "citrus",
        "lemon",
        "orange",
        "甜香",
        "青草",
    ]
    assert split_terms("sweet and creamy") == ["sweet", "creamy"]
    assert split_terms("floral, Floral") == ["floral"]
    # Flavornet separates some percepts with a period and a space.
    assert split_terms("apple. rose") == ["apple", "rose"]


def test_detect_lang() -> None:
    assert detect_lang("花香") == "zh"
    assert detect_lang("floral") == "en"


def test_term_index_pairs_zh_and_en_aliases() -> None:
    index = build_term_index()
    assert index[("zh", "花香")] == "floral"
    assert index[("en", "flowery")] == "floral"
    assert index[("zh", "香草")] == "vanilla"
    assert index[("en", "rose")] == "floral"
    assert index[("en", "onion")] == "garlic"


def test_term_index_rejects_the_same_alias_in_two_concepts() -> None:
    clashing = (
        VocabConcept(slug="floral", category="花香", terms={"en": ("rose",)}),
        VocabConcept(slug="fruity", category="果香", terms={"en": ("rose",)}),
    )

    with pytest.raises(ValueError, match="claimed by both"):
        build_term_index(clashing)


def test_seed_vocabulary_is_idempotent(session: Session) -> None:
    first = seed_vocabulary(session)
    second = seed_vocabulary(session)

    assert first.concepts_created == len(load_vocab())
    assert first.descriptors_created > 0
    assert second.concepts_created == 0
    assert second.descriptors_created == 0

    floral = session.scalar(select(DescriptorConcept).where(DescriptorConcept.slug == "floral"))
    assert floral is not None
    assert floral.category == "花香"
    terms = {descriptor.text for descriptor in floral.descriptors}
    assert {"花香", "floral"} <= terms

    # Every descriptor belongs to exactly one concept and one language.
    pairs = session.execute(select(Descriptor.lang, Descriptor.normalized)).all()
    assert len(pairs) == len(set(pairs))
