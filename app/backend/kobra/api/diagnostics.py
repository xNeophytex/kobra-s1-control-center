"""Diagnose-Endpunkte: Systemstatus, Kamera, letzte Fehler und Log-Ansicht."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..logbuffer import buffer_size, get_entries

router = APIRouter(prefix="/api", tags=["diagnostics"])

ALLOWED_LOG_LEVELS = ("warning", "error", "info", "all")


def _read_cpu() -> dict[str, Any]:
    result: dict[str, Any] = {
        "load_1m": None,
        "load_5m": None,
        "load_15m": None,
        "cores": os.cpu_count(),
    }
    try:
        raw = Path("/proc/loadavg").read_text(encoding="utf-8").strip().split()
        result["load_1m"] = float(raw[0])
        result["load_5m"] = float(raw[1])
        result["load_15m"] = float(raw[2])
    except (OSError, ValueError, IndexError):
        pass
    return result


def _read_memory() -> dict[str, Any]:
    result: dict[str, Any] = {"total_bytes": None, "available_bytes": None}
    try:
        lines = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
    except OSError:
        return result
    values: dict[str, int] = {}
    for line in lines:
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        parts = rest.strip().split()
        if not parts:
            continue
        try:
            values[key.strip()] = int(parts[0]) * 1024
        except ValueError:
            continue
    result["total_bytes"] = values.get("MemTotal")
    result["available_bytes"] = values.get("MemAvailable")
    return result


def _read_disk(settings: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"total_bytes": None, "used_bytes": None, "free_bytes": None}
    if settings is None:
        return result
    try:
        usage = shutil.disk_usage(str(settings.data_dir))
        result["total_bytes"] = int(usage.total)
        result["used_bytes"] = int(usage.used)
        result["free_bytes"] = int(usage.free)
    except OSError:
        pass
    return result


def _read_uploads(settings: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"file_count": 0, "size_bytes": 0}
    if settings is None:
        return result
    uploads_dir = Path(settings.uploads_dir)
    try:
        entries = list(uploads_dir.iterdir())
    except OSError:
        return result
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            result["file_count"] += 1
            result["size_bytes"] += int(entry.stat().st_size)
        except OSError:
            continue
    return result


async def _read_camera(camera: Any, demo: bool) -> dict[str, Any]:
    result: dict[str, Any] = {
        "state": "unavailable",
        "available": None,
        "streaming": None,
        "push_state": None,
        "session_active": False,
        "transport": None,
        "started_at": None,
        "error": None,
    }
    if camera is None:
        return result
    try:
        status = await camera.status()
    except Exception as exc:
        error_name = type(exc).__name__
        result["state"] = "error"
        result["error"] = f"Kamerastatus konnte nicht gelesen werden ({error_name})."
        return result
    if not isinstance(status, dict):
        status = {}
    session = status.get("session")
    session_active = False
    transport = None
    started_at = None
    if isinstance(session, dict):
        session_active = bool(session.get("active"))
        transport = session.get("transport")
        started_at = session.get("started_at")
    available = status.get("available")
    result.update(
        {
            "available": available,
            "streaming": status.get("streaming"),
            "push_state": status.get("push_state"),
            "session_active": session_active,
            "transport": transport,
            "started_at": started_at,
        }
    )
    if demo:
        result["state"] = "demo"
    elif session_active:
        result["state"] = "active"
    elif available is False:
        result["state"] = "unavailable"
    else:
        result["state"] = "idle"
    return result


async def _build_diagnostics(request: Request) -> dict[str, Any]:
    state = request.app.state
    controller = getattr(state, "controller", None)
    if controller is None:
        raise HTTPException(
            status_code=503,
            detail="Die Diagnose ist auf diesem Server nicht eingerichtet.",
        )
    response = await controller.diagnostics()
    if hasattr(response, "model_dump"):
        base: dict[str, Any] = response.model_dump(mode="json")
    else:
        base = dict(response)
    settings = getattr(state, "settings", None)
    camera = getattr(state, "camera", None)
    demo = bool(base.get("demo_mode"))

    printer_state = await controller.get_state()
    printer = {
        "source": printer_state.source,
        "status": printer_state.status,
        "online": printer_state.online,
    }
    last_data_update = printer_state.connection.last_update
    try:
        last_errors = get_entries(limit=5, level="warning")
    except Exception:
        last_errors = []

    base.update(
        {
            "cpu": _read_cpu(),
            "memory": _read_memory(),
            "disk": _read_disk(settings),
            "uploads": _read_uploads(settings),
            "camera": await _read_camera(camera, demo),
            "printer": printer,
            "last_data_update": last_data_update,
            "last_errors": last_errors,
        }
    )
    return base


@router.get("/diagnostics")
async def diagnostics(request: Request) -> dict[str, Any]:
    return await _build_diagnostics(request)


@router.get("/diagnostics/logs")
async def diagnostics_logs(level: str = "warning", limit: int = 100) -> dict[str, Any]:
    normalized = str(level or "").strip().lower()
    if normalized not in ALLOWED_LOG_LEVELS:
        raise HTTPException(status_code=400, detail="Ungültige Log-Stufe.")
    if limit < 1 or limit > 300:
        raise HTTPException(
            status_code=400, detail="Limit muss zwischen 1 und 300 liegen."
        )
    entries = get_entries(limit=limit, level=normalized)
    return {
        "entries": entries,
        "count": len(entries),
        "buffer_size": buffer_size(),
        "level": normalized,
        "note": "Nur Meldungen seit Serverstart. Tokens und Passwörter werden nicht angezeigt.",
    }
