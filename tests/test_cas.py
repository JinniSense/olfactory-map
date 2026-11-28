from __future__ import annotations

import pytest

from olfactory_map.services.cas import (
    cas_check_digit,
    extract_all_cas,
    extract_cas,
    is_valid_cas,
)


@pytest.mark.parametrize(
    "cas",
    ["7732-18-5", "64-17-5", "121-33-5", "138-86-3", "50-00-0"],
)
def test_valid_cas_numbers(cas: str) -> None:
    assert is_valid_cas(cas)
    assert extract_cas(cas) == cas


@pytest.mark.parametrize("cas", ["121-33-4", "64-17-6", "9999-99-8", "12345-67-8"])
def test_bad_check_digit_is_rejected(cas: str) -> None:
    assert not is_valid_cas(cas)
    assert extract_cas(cas) is None


def test_non_cas_values_are_rejected() -> None:
    assert extract_cas("vanillin") is None
    assert extract_cas("") is None
    assert extract_cas(None) is None


def test_check_digit_algorithm() -> None:
    assert cas_check_digit("773218") == 5
    assert cas_check_digit("6417") == 5


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" 7732 - 18 - 5 ", "7732-18-5"),
        ("CAS 121-33-5 (vanillin)", "121-33-5"),
        ("CAS号：64-17-5；乙醇", "64-17-5"),
        ("Ｆｌａｖｏｒ 138-86-3", "138-86-3"),
    ],
)
def test_extract_from_messy_fields(raw: str, expected: str) -> None:
    assert extract_cas(raw) == expected


def test_extract_all_dedupes_in_order() -> None:
    raw = "7732-18-5; 64-17-5, 7732-18-5"
    assert extract_all_cas(raw) == ["7732-18-5", "64-17-5"]
