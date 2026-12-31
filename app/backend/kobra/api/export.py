"""Export-Endpunkte: JSON, Spulen-CSV, Historie-CSV (Welle 5)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from .. import VERSION
from ..exports import build_history_csv, build_json_export, build_spools_csv

router = APIRouter(prefix="/api/export", tags=["export"])


def _db(request: Request) -> Any:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise HTTPException(
            status_code=503,
            detail="Die Datenbank ist auf diesem Server nicht eingerichtet.",
        )
    return db


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


@router.get("/json")
async def export_json(request: Request) -> Response:
    db = _db(request)
    payload = await build_json_export(db, version=VERSION)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    filename = f"kobra-export-{_stamp()}.json"
    return Response(
        content=text.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/spools.csv")
async def export_spools_csv(request: Request) -> Response:
    db = _db(request)
    text = await build_spools_csv(db)
    filename = f"spulen-{_stamp()}.csv"
    return Response(
        content=text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/history.csv")
async def export_history_csv(request: Request) -> Response:
    db = _db(request)
    text = await build_history_csv(db)
    filename = f"druckhistorie-{_stamp()}.csv"
    return Response(
        content=text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
