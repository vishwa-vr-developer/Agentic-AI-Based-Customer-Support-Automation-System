"""Unauthenticated probes. Not under ``/api/v1`` and not wrapped in the envelope."""

from __future__ import annotations

from fastapi import APIRouter, Response

from app import __version__
from app.api.dependencies import ContainerDep
from app.schemas.api import HealthOut

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("", response_model=HealthOut, summary="Overall status")
def health(container: ContainerDep):
    """Always 200 while the process answers; `status` is `ok` or `degraded`."""
    ready, checks = container.readiness()
    return HealthOut(status="ok" if ready else "degraded", checks=checks, version=__version__)


@router.get("/live", response_model=HealthOut, summary="Is the process alive?",
            response_model_exclude_defaults=True)
def live():
    return HealthOut(status="alive")


@router.get("/ready", response_model=HealthOut, summary="Can it serve requests?",
            responses={503: {"model": HealthOut}}, response_model_exclude_none=True)
def ready(container: ContainerDep, response: Response):
    """503 unless PostgreSQL, pgvector and an up-to-date schema are available."""
    is_ready, checks = container.readiness()
    response.status_code = 200 if is_ready else 503
    return HealthOut(status="ready" if is_ready else "not_ready", checks=checks)
