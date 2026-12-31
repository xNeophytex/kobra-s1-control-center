"""HTTP-Endpunkte der Kamera-Signalisierung (/api/camera)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..camera.manager import CameraError

router = APIRouter(prefix="/api/camera", tags=["camera"])


class CameraSessionBody(BaseModel):
    offer_sdp: str = Field(min_length=1, max_length=200_000)
    session_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class CandidateIn(BaseModel):
    candidate: str = Field(min_length=1, max_length=4096)
    sdpMid: str | None = Field(default=None, max_length=256)
    sdpMLineIndex: int | None = Field(default=None, ge=0, le=64)


class CandidateBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    candidate: CandidateIn


def _manager(request: Request) -> Any:
    manager = getattr(request.app.state, "camera", None)
    if manager is None:
        raise HTTPException(
            status_code=503, detail="Die Kamera ist auf diesem Server nicht eingerichtet."
        )
    return manager


def _http_error(exc: CameraError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/status")
async def camera_status(request: Request) -> dict[str, Any]:
    manager = _manager(request)
    try:
        return await manager.status()
    except CameraError as exc:
        raise _http_error(exc) from exc


@router.post("/session")
async def camera_start(body: CameraSessionBody, request: Request) -> dict[str, Any]:
    manager = _manager(request)
    try:
        return await manager.start_session(body.offer_sdp, body.session_id)
    except CameraError as exc:
        raise _http_error(exc) from exc


@router.post("/candidates")
async def camera_candidate(body: CandidateBody, request: Request) -> dict[str, bool]:
    manager = _manager(request)
    try:
        await manager.add_candidate(
            body.session_id,
            {
                "candidate": body.candidate.candidate,
                "sdpMid": body.candidate.sdpMid,
                "sdpMLineIndex": body.candidate.sdpMLineIndex,
            },
        )
    except CameraError as exc:
        raise _http_error(exc) from exc
    return {"ok": True}


@router.delete("/session")
async def camera_stop(request: Request) -> dict[str, bool]:
    manager = _manager(request)
    try:
        await manager.stop_session("user")
    except CameraError as exc:
        raise _http_error(exc) from exc
    return {"ok": True}
