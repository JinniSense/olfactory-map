"""How these molecules can be measured, as a list for a device rather than a reader.

The index has no response curves: those need a cartridge of standard gas and a bench,
and nobody has run them here. What it does have is the instrument knowledge from
public datasheets and standard methods -- which class answers for a molecule, over
what span, and what else sets it off.
"""

from __future__ import annotations

from fastapi import APIRouter

from ...services import detection
from ..schemas import DetectionGroupOut, DetectionMethodOut

router = APIRouter(prefix="/detection", tags=["detection"])


def method_out(method: detection.Method) -> DetectionMethodOut:
    return DetectionMethodOut(
        cas=method.cas,
        principle=method.principle,
        device=method.device,
        span=method.span,
        resolution=method.resolution,
        interference=method.interference,
        note=method.note,
        reference=method.reference or None,
    )


@router.get(
    "",
    response_model=list[DetectionGroupOut],
    summary="Which instrument class answers for which molecule",
)
def list_detection() -> list[DetectionGroupOut]:
    return [
        DetectionGroupOut(
            principle=group.principle,
            count=group.count,
            molecules=group.molecules,
            methods=[method_out(method) for method in group.methods],
        )
        for group in detection.by_principle(detection.load())
    ]
