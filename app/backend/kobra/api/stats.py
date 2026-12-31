"""HTTP-Endpunkt der Druckstatistik (/api/stats, Welle 5)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from ..history import HistoryError

router = APIRouter(prefix="/api/stats", tags=["stats"])


def _service(request: Request) -> Any:
    service = getattr(request.app.state, "history", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Der Historien-Dienst ist auf diesem Server nicht eingerichtet.",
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
async def get_stats(
    request: Request, days: str | None = Query(None)
) -> dict[str, Any]:
    service = _service(request)
    days_value: int | None = None
    if days not in (None, ""):
        try:
            days_value = int(str(days).strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="Zeitraum muss zwischen 1 und 3650 Tagen liegen.",
            ) from exc
    try:
        result = await service.stats(days_value)
    except HistoryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    result["demo"] = await _is_demo(request)
    return result
