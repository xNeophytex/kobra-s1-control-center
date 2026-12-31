"""Filament-API (Welle 4): Spulenlager, Slots, QR-Codes, Düsenzähler."""

from __future__ import annotations

import io
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import Response

from ..filament import FilamentError, FilamentService

router = APIRouter(prefix="/api/filament", tags=["filament"])


def _svc(request: Request) -> FilamentService:
    service = getattr(request.app.state, "filament", None)
    if service is None:
        raise HTTPException(
            status_code=503, detail="Der Filament-Dienst ist nicht eingerichtet."
        )
    return service


def _error(exc: FilamentError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/overview")
async def filament_overview(request: Request) -> dict[str, Any]:
    service = _svc(request)
    return await service.overview()


@router.post("/spools", status_code=201)
async def filament_create_spool(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.create_spool(body)
    except FilamentError as exc:
        raise _error(exc) from exc


@router.get("/spools/{spool_id}")
async def filament_get_spool(spool_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.detail(spool_id)
    except FilamentError as exc:
        raise _error(exc) from exc


@router.put("/spools/{spool_id}")
async def filament_update_spool(
    spool_id: int, request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.update_spool(spool_id, body)
    except FilamentError as exc:
        raise _error(exc) from exc


@router.delete("/spools/{spool_id}")
async def filament_delete_spool(spool_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.delete_spool(spool_id)
    except FilamentError as exc:
        raise _error(exc) from exc


@router.post("/spools/{spool_id}/remaining")
async def filament_set_remaining(
    spool_id: int, request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    if "remaining_g" not in body:
        raise HTTPException(status_code=400, detail="remaining_g fehlt.")
    try:
        return await service.set_remaining(spool_id, body.get("remaining_g"))
    except FilamentError as exc:
        raise _error(exc) from exc


@router.post("/spools/{spool_id}/dry")
async def filament_dry_spool(
    spool_id: int,
    request: Request,
    body: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.dry_spool(spool_id, body or {})
    except FilamentError as exc:
        raise _error(exc) from exc


@router.post("/spools/{spool_id}/usage", status_code=201)
async def filament_add_usage(
    spool_id: int, request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.add_manual_usage(spool_id, body)
    except FilamentError as exc:
        raise _error(exc) from exc


async def _qr_response(request: Request, spool_id: int, kind: str) -> Response:
    service = _svc(request)
    try:
        content = await service.qr_content(spool_id, str(request.base_url))
    except FilamentError as exc:
        raise _error(exc) from exc

    try:
        import segno  # absichtlich erst hier: Demo/CRUD geht auch ohne QR
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=503,
            detail="QR-Code-Erzeugung ist nicht verfügbar.",
        ) from exc

    try:
        qr = segno.make(content, error="m")
        buffer = io.BytesIO()
        if kind == "svg":
            qr.save(buffer, kind="svg", scale=4, border=2, xmldecl=False)
            media_type = "image/svg+xml"
        else:
            qr.save(buffer, kind="png", scale=6, border=2)
            media_type = "image/png"
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=503, detail="QR-Code-Erzeugung ist nicht verfügbar."
        ) from exc
    return Response(
        content=buffer.getvalue(),
        media_type=media_type,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/spools/{spool_id}/qr.svg")
async def filament_qr_svg(spool_id: int, request: Request) -> Response:
    return await _qr_response(request, spool_id, "svg")


@router.get("/spools/{spool_id}/qr.png")
async def filament_qr_png(spool_id: int, request: Request) -> Response:
    return await _qr_response(request, spool_id, "png")


@router.put("/slots/{slot}")
async def filament_assign_slot(
    slot: int, request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    if "spool_id" not in body:
        raise HTTPException(status_code=400, detail="spool_id fehlt.")
    try:
        return await service.assign_slot(slot, body.get("spool_id"))
    except FilamentError as exc:
        raise _error(exc) from exc


@router.get("/nozzle")
async def filament_get_nozzle(request: Request) -> dict[str, Any]:
    service = _svc(request)
    return await service.nozzle_info()


@router.put("/nozzle")
async def filament_update_nozzle(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.update_nozzle(body)
    except FilamentError as exc:
        raise _error(exc) from exc


@router.post("/nozzle/reset")
async def filament_reset_nozzle(
    request: Request, body: dict[str, Any] | None = Body(default=None)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.reset_nozzle(body or {})
    except FilamentError as exc:
        raise _error(exc) from exc


@router.get("/jobs")
async def filament_jobs(
    request: Request, limit: int = Query(default=20, ge=1, le=200)
) -> dict[str, Any]:
    service = _svc(request)
    return {"jobs": await service.list_jobs(limit)}


@router.get("/usage")
async def filament_usage(
    request: Request, limit: int = Query(default=50, ge=1, le=500)
) -> dict[str, Any]:
    service = _svc(request)
    return {"usage": await service.list_usage(limit)}
