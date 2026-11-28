"""Sensor response curve fitting.

Metal-oxide (MOS) sensors follow the empirical power law

    response = a * concentration_ppm ** b

which becomes a straight line in log/log space, so ordinary least squares in that
space gives both parameters without pulling in numpy/scipy.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PowerLawFit:
    """Result of :func:`fit_power_law`."""

    a: float
    b: float
    r2: float
    n_points: int

    def predict(self, concentration_ppm: float) -> float:
        """Predicted sensor response at ``concentration_ppm``."""
        if concentration_ppm <= 0:
            raise ValueError("concentration must be positive")
        return self.a * concentration_ppm**self.b


def fit_power_law(points: Iterable[tuple[float, float]]) -> PowerLawFit:
    """Fit ``response = a * concentration ** b`` to ``(concentration, response)`` pairs.

    Non-positive values are ignored; repeated concentrations are averaged. At
    least two distinct concentrations with a positive response are required.
    """
    samples: dict[float, list[float]] = {}
    for concentration, response in points:
        if concentration > 0 and response > 0:
            samples.setdefault(float(concentration), []).append(float(response))

    if len(samples) < 2:
        raise ValueError("need at least two distinct positive concentrations")

    pairs = [(math.log(c), math.log(sum(values) / len(values))) for c, values in samples.items()]
    n = len(pairs)
    mean_x = sum(x for x, _ in pairs) / n
    mean_y = sum(y for _, y in pairs) / n
    sxx = sum((x - mean_x) ** 2 for x, _ in pairs)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x

    ss_tot = sum((y - mean_y) ** 2 for _, y in pairs)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in pairs)
    r2 = 1.0 if ss_tot == 0 else 1.0 - ss_res / ss_tot

    return PowerLawFit(
        a=math.exp(intercept),
        b=slope,
        r2=r2,
        n_points=sum(len(values) for values in samples.values()),
    )
