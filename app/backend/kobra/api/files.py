"""HTTP-Endpunkte der Dateibibliothek (/api/files, Welle 4)."""

from __future__ import annotations

import asyncio
import io
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request, Response

from ..cloud import CloudCommandFailed, CloudUnavailable
from ..file_service import MAX_UPLOAD_BYTES, FileError, cloud_error

router = APIRouter(prefix="/api/files", tags=["files"])


def _library(request: Request) -> Any:
    library = getattr(request.app.state, "files", None)
    if library is None:
        raise HTTPException(
            status_code=503,
            detail="Die Dateibibliothek ist auf diesem Server nicht eingerichtet.",
        )
    return library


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


def _http_error(exc: BaseException) -> HTTPException:
    if isinstance(exc, FileError):
        return HTTPException(status_code=exc.status_code, detail=exc.message)
    status, message = cloud_error(exc)
    return HTTPException(status_code=status, detail=message)


async def _read_limited_body(request: Request, limit: int) -> bytes:
    """Liest den Body chunkweise und bricht über der Grenze sofort ab."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413, detail="Datei ist zu groß (maximal 100 MB)."
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("")
async def list_files(request: Request) -> dict[str, Any]:
    library = _library(request)
    demo = await _is_demo(request)
    files = await library.list_files()
    if demo:
        cloud = {
            "available": False,
            "state": "demo",
            "message": "Demo-Modus: Keine Cloud-Bibliothek.",
            "files": [],
            "fetched_at": None,
        }
    elif getattr(library, "cloud", None) is None:
        cloud = {
            "available": False,
            "state": "unavailable",
            "message": "Cloud nicht verfügbar.",
            "files": [],
            "fetched_at": None,
        }
    else:
        cloud = await library.cloud_list(False)
    return {"files": files, "cloud": cloud, "demo": demo}


@router.get("/cloud")
async def list_cloud_files(request: Request, refresh: int = 0) -> dict[str, Any]:
    library = _library(request)
    if await _is_demo(request):
        raise HTTPException(status_code=403, detail="Im Demo-Modus nicht verfügbar.")
    return await library.cloud_list(bool(refresh))


@router.delete("/cloud/{cloud_file_id:int}")
async def delete_cloud_file(cloud_file_id: int, request: Request) -> dict[str, Any]:
    library = _library(request)
    if await _is_demo(request):
        raise HTTPException(status_code=403, detail="Im Demo-Modus nicht verfügbar.")
    try:
        await library.cloud_delete(cloud_file_id)
    except (CloudUnavailable, CloudCommandFailed, FileError) as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "message": "Cloud-Datei gelöscht."}


@router.post("/upload")
async def upload_file(
    request: Request, response: Response, filename: str | None = None
) -> dict[str, Any]:
    library = _library(request)
    if filename is None or not str(filename).strip():
        raise HTTPException(status_code=400, detail="Dateiname fehlt.")
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413, detail="Datei ist zu groß (maximal 100 MB)."
        )
    body = await _read_limited_body(request, MAX_UPLOAD_BYTES)
    try:
        file_dict, duplicate = await library.add_upload(filename, body)
    except FileError as exc:
        raise _http_error(exc) from exc
    response.status_code = 200 if duplicate else 201
    return {"file": file_dict, "duplicate": duplicate}


@router.post("/{file_id:int}/analyze")
async def analyze_file(file_id: int, request: Request) -> dict[str, Any]:
    library = _library(request)
    try:
        return await library.analyze(file_id)
    except FileError as exc:
        raise _http_error(exc) from exc


@router.post("/{file_id:int}/cloud-upload")
async def cloud_upload_file(file_id: int, request: Request) -> dict[str, Any]:
    library = _library(request)
    if await _is_demo(request):
        raise HTTPException(status_code=403, detail="Im Demo-Modus nicht verfügbar.")
    if getattr(library, "cloud", None) is None:
        raise HTTPException(
            status_code=503, detail="Keine Verbindung zur Anycubic Cloud."
        )
    try:
        return await library.cloud_upload(file_id)
    except (CloudUnavailable, CloudCommandFailed, FileError) as exc:
        raise _http_error(exc) from exc


@router.get("/{file_id:int}/preview")
async def file_preview(file_id: int, request: Request) -> Response:
    library = _library(request)
    try:
        row = await library.get_row(file_id)
    except FileError as exc:
        raise _http_error(exc) from exc
    path = library.preview_path(row)
    if path is None or not await asyncio.to_thread(path.is_file):
        raise HTTPException(status_code=404, detail="Keine Vorschau vorhanden.")
    data = await asyncio.to_thread(path.read_bytes)
    return Response(
        content=data,
        media_type=row.get("preview_mime") or "application/octet-stream",
        headers={"Cache-Control": "no-store"},
    )


async def _qr_response(request: Request, file_id: int, kind: str) -> Response:
    library = _library(request)
    try:
        content = await library.qr_content(file_id, str(request.base_url))
    except FileError as exc:
        raise _http_error(exc) from exc

    try:
        import segno  # absichtlich erst hier: ohne QR-Bibliothek geht der Rest weiter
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


@router.put("/{file_id:int}")
async def update_file(
    file_id: int, request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    library = _library(request)
    try:
        return await library.update_file(file_id, body)
    except FileError as exc:
        raise _http_error(exc) from exc


@router.get("/{file_id:int}/qr.svg")
async def file_qr_svg(file_id: int, request: Request) -> Response:
    return await _qr_response(request, file_id, "svg")


@router.get("/{file_id:int}/qr.png")
async def file_qr_png(file_id: int, request: Request) -> Response:
    return await _qr_response(request, file_id, "png")


@router.get("/{file_id:int}")
async def get_file(file_id: int, request: Request) -> dict[str, Any]:
    library = _library(request)
    try:
        return await library.get_file(file_id)
    except FileError as exc:
        raise _http_error(exc) from exc


@router.delete("/{file_id:int}")
async def delete_file(file_id: int, request: Request) -> dict[str, Any]:
    library = _library(request)
    try:
        await library.delete_file(file_id)
    except FileError as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "message": "Datei gelöscht."}
