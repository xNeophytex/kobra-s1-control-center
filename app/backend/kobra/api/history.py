"""HTTP-Endpunkte der Druckhistorie (/api/history, Welle 5)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from ..history import HistoryError

router = APIRouter(prefix="/api/history", tags=["history"])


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


def _http_error(exc: HistoryError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("")
async def list_history(
    request: Request,
    limit: int = Query(50),
    offset: int = Query(0),
    status: str | None = Query(None),
    q: str | None = Query(None),
) -> dict[str, Any]:
    service = _service(request)
    try:
        result = await service.list_entries(
            limit=limit, offset=offset, status=status, q=q
        )
    except HistoryError as exc:
        raise _http_error(exc) from exc
    result["demo"] = await _is_demo(request)
    return result


@router.get("/{entry_id:int}")
async def get_history_entry(entry_id: int, request: Request) -> dict[str, Any]:
    service = _service(request)
    try:
        return await service.get_entry(entry_id)
    except HistoryError as exc:
        raise _http_error(exc) from exc


@router.put("/{entry_id:int}")
async def update_history_entry(entry_id: int, request: Request) -> dict[str, Any]:
    service = _service(request)
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="note fehlt.") from exc
    if not isinstance(payload, dict) or "note" not in payload:
        raise HTTPException(status_code=400, detail="note fehlt.")
    try:
        return await service.set_note(entry_id, payload.get("note"))
    except HistoryError as exc:
        raise _http_error(exc) from exc


@router.post("/{entry_id:int}/repeat", status_code=201)
async def repeat_history_entry(entry_id: int, request: Request) -> dict[str, Any]:
    service = _service(request)
    try:
        return await service.repeat(entry_id)
    except HistoryError as exc:
        raise _http_error(exc) from exc
