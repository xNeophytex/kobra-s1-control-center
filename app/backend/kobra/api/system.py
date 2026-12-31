"""System-Endpunkte: Health und aktueller Druckerzustand."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .. import VERSION
from ..controller import utc_now_iso
from ..schemas import HealthResponse, PrinterState

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(version=VERSION, time=utc_now_iso())


@router.get("/status", response_model=PrinterState)
async def status(request: Request) -> PrinterState:
    return await request.app.state.controller.get_state()
