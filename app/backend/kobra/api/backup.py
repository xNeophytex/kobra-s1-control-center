"""HTTP-Endpunkte für Backups (/api/backup, Welle 5)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse

from ..backup import BackupError

logger = logging.getLogger("kobra.api.backup")

router = APIRouter(prefix="/api/backup", tags=["backup"])


def _service(request: Request) -> Any:
    service = getattr(request.app.state, "backup", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Der Backup-Dienst ist auf diesem Server nicht eingerichtet.",
        )
    return service


def _http_error(exc: BackupError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("")
async def backup_overview(request: Request) -> dict[str, Any]:
    service = _service(request)
    return await service.overview()


@router.post("", status_code=201)
async def create_backup(request: Request) -> dict[str, Any]:
    service = _service(request)
    try:
        backup = await service.create_backup("manual")
    except BackupError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:
        logger.error("Manuelles Backup fehlgeschlagen: %s", type(exc).__name__)
        raise HTTPException(
            status_code=500, detail="Backup konnte nicht erstellt werden."
        ) from exc
    overview = await service.overview()
    return {"backup": backup, "overview": overview}


@router.put("/settings")
async def update_backup_settings(
    request: Request, payload: dict[str, Any] = Body(default_factory=dict)
) -> dict[str, Any]:
    service = _service(request)
    try:
        await service.update_settings(payload)
    except BackupError as exc:
        raise _http_error(exc) from exc
    return await service.overview()


@router.get("/{name}/download")
async def download_backup(name: str, request: Request) -> FileResponse:
    service = _service(request)
    try:
        path = service.resolve_backup_path(name)
    except BackupError as exc:
        raise _http_error(exc) from exc
    return FileResponse(
        path=str(path),
        media_type="application/zip",
        filename=name,
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/{name}")
async def delete_backup(name: str, request: Request) -> dict[str, Any]:
    service = _service(request)
    try:
        result = await service.delete_backup(name)
    except BackupError as exc:
        raise _http_error(exc) from exc
    overview = await service.overview()
    return {
        "ok": True,
        "message": result.get("message", "Backup gelöscht."),
        "overview": overview,
    }


@router.post("/{name}/restore")
async def restore_backup(
    name: str, request: Request, payload: dict[str, Any] = Body(default_factory=dict)
) -> dict[str, Any]:
    service = _service(request)
    if payload.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="Bitte Wiederherstellung bestätigen.")
    hooks = getattr(request.app.state, "restore_hooks", None)
    before = None
    after = None
    if isinstance(hooks, dict):
        before = hooks.get("before")
        after = hooks.get("after")
    try:
        return await service.restore_backup(
            name, before_restore=before, after_restore=after
        )
    except BackupError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:
        logger.error("Wiederherstellung fehlgeschlagen: %s", type(exc).__name__)
        raise HTTPException(
            status_code=500, detail="Wiederherstellung fehlgeschlagen."
        ) from exc
