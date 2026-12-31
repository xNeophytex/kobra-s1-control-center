"""HTTP-Endpunkte für Vorlagen (/api/templates, Welle 5)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/templates", tags=["templates"])


def _service(request: Request) -> Any:
    service = getattr(request.app.state, "templates", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Der Vorlagendienst ist auf diesem Server nicht eingerichtet.",
        )
    return service


async def _is_demo(request: Request) -> bool:
    controller = getattr(request.app.state, "controller", None)
    if controller is None:
        return False
    checker = getattr(controller, "demo_mode_enabled", None)
    if checker is None:
        return False
    try:
        result = checker()
        if asyncio.iscoroutine(result):
            result = await result
        return bool(result)
    except Exception:
        return False


@router.get("")
async def templates_overview(request: Request) -> dict[str, Any]:
    service = _service(request)
    overview = await service.overview()
    overview["demo"] = await _is_demo(request)
    return overview
