"""Odour thresholds and exposure limits, so a device can size its sensitivity.

Two numbers per compound: what a nose needs to notice it, and what a worker may
breathe. ``ratio`` is the first divided by the second -- above one, the smell arrives
too late to be a warning.
"""

from __future__ import annotations

from fastapi import APIRouter

from ...services import thresholds
from ..schemas import ThresholdGroupOut, ThresholdOut

router = APIRouter(prefix="/thresholds", tags=["thresholds"])


def _out(reading: thresholds.Reading) -> ThresholdOut:
    return ThresholdOut(
        cas=reading.cas,
        odour_ppm=reading.odour,
        odour_bound=reading.odour_bound or None,
        odour_text=reading.odour_text or None,
        limit_ppm=reading.limit,
        limit_text=reading.limit_text or None,
        ratio=reading.ratio,
        verdict=reading.verdict,
        source_url=reading.odour_url or reading.limit_url or None,
    )


@router.get("", response_model=list[ThresholdGroupOut], summary="Smell threshold versus TWA")
def list_thresholds() -> list[ThresholdGroupOut]:
    readings = thresholds.load()
    counts = thresholds.counts(readings)
    return [
        ThresholdGroupOut(
            verdict=group.verdict,
            label=group.label,
            count=group.count,
            readings=[_out(reading) for reading in group.readings],
        )
        for group in thresholds.grouped(readings)
    ] + [
        # The compounds that only have one of the two numbers: no verdict, still data.
        ThresholdGroupOut(
            verdict="unpaired",
            label="只有一个数",
            count=counts["odour_only"] + counts["limit_only"],
            readings=[
                _out(reading) for reading in thresholds.load().values() if reading.ratio is None
            ],
        )
    ]
