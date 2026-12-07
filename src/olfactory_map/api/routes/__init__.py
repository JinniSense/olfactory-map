"""API routers."""

from __future__ import annotations

from fastapi import APIRouter

from . import (
    descriptors,
    detection,
    hazards,
    molecules,
    receptors,
    recipes,
    resolutions,
    sensors,
    sources,
    stats,
    thresholds_api,
)

api_router = APIRouter()
api_router.include_router(molecules.router)
api_router.include_router(detection.router)
api_router.include_router(thresholds_api.router)
api_router.include_router(recipes.router)
api_router.include_router(hazards.router)
api_router.include_router(descriptors.router)
api_router.include_router(receptors.router)
api_router.include_router(resolutions.router)
api_router.include_router(sensors.router)
api_router.include_router(sources.router)
api_router.include_router(stats.router)

__all__ = ["api_router"]
