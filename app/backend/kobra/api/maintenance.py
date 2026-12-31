"""HTTP-Endpunkte für den Wartungsplaner (/api/maintenance, Welle 5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from ..maintenance import MaintenanceError, MaintenanceService

router = APIRouter(prefix="/api/maintenance", tags=["maintenance"])


def _svc(request: Request) -> MaintenanceService:
    service = getattr(request.app.state, "maintenance", None)
    if service is None:
        raise HTTPException(
            status_code=503, detail="Der Wartungsdienst ist nicht eingerichtet."
        )
    return service


def _error(exc: MaintenanceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("")
async def maintenance_overview(request: Request) -> dict[str, Any]:
    service = _svc(request)
    return await service.overview()


@router.post("/tasks", status_code=201)
async def maintenance_create_task(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.create_task(body)
    except MaintenanceError as exc:
        raise _error(exc) from exc


@router.get("/tasks/{task_id:int}")
async def maintenance_get_task(task_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.get_task(task_id)
    except MaintenanceError as exc:
        raise _error(exc) from exc


@router.put("/tasks/{task_id:int}")
async def maintenance_update_task(
    task_id: int, request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.update_task(task_id, body)
    except MaintenanceError as exc:
        raise _error(exc) from exc


@router.post("/tasks/{task_id:int}/done")
async def maintenance_mark_done(
    task_id: int,
    request: Request,
    body: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.mark_done(task_id, body or {})
    except MaintenanceError as exc:
        raise _error(exc) from exc


@router.delete("/tasks/{task_id:int}")
async def maintenance_delete_task(task_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.delete_task(task_id)
    except MaintenanceError as exc:
        raise _error(exc) from exc
