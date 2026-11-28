from __future__ import annotations

import pytest

from olfactory_map.services.curve import fit_power_law


def test_recovers_exact_power_law() -> None:
    points = [(c, 0.4 * c**0.5) for c in (1.0, 10.0, 100.0, 1000.0)]
    fit = fit_power_law(points)

    assert fit.a == pytest.approx(0.4)
    assert fit.b == pytest.approx(0.5)
    assert fit.r2 == pytest.approx(1.0)
    assert fit.n_points == 4
    assert fit.predict(25.0) == pytest.approx(0.4 * 25.0**0.5)


def test_averages_repeated_concentrations() -> None:
    fit = fit_power_law([(1.0, 1.0), (1.0, 3.0), (100.0, 10.0 * 2.0)])
    assert fit.n_points == 3
    # Log-space regression on (1, 2) and (100, 20): slope 0.5, intercept ln(2).
    assert fit.b == pytest.approx(0.5)
    assert fit.a == pytest.approx(2.0)


def test_ignores_non_positive_and_reports_noisy_fit() -> None:
    fit = fit_power_law([(1.0, 1.0), (10.0, 5.0), (100.0, 9.0), (-1.0, 5.0), (10.0, -2.0)])
    assert fit.n_points == 3
    assert 0.0 < fit.r2 < 1.0


def test_requires_two_distinct_concentrations() -> None:
    with pytest.raises(ValueError):
        fit_power_law([(1.0, 0.5)])
    with pytest.raises(ValueError):
        fit_power_law([(1.0, 0.5), (1.0, 0.6)])


def test_predict_rejects_non_positive_concentration() -> None:
    fit = fit_power_law([(1.0, 1.0), (10.0, 2.0)])
    with pytest.raises(ValueError):
        fit.predict(0.0)
