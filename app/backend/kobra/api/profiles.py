"""HTTP-Endpunkte für Materialprofile (/api/profiles, Welle 5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from ..profiles import ProfileError, ProfileService

router = APIRouter(prefix="/api/profiles", tags=["profiles"])


def _svc(request: Request) -> ProfileService:
    service = getattr(request.app.state, "profiles", None)
    if service is None:
        raise HTTPException(
            status_code=503, detail="Der Profildienst ist nicht eingerichtet."
        )
    return service


def _error(exc: ProfileError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("")
async def profiles_list(request: Request) -> dict[str, Any]:
    service = _svc(request)
    return await service.list_profiles()


@router.post("", status_code=201)
async def profiles_create(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.create_profile(body)
    except ProfileError as exc:
        raise _error(exc) from exc


@router.get("/{profile_id:int}")
async def profiles_get(profile_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.get_profile(profile_id)
    except ProfileError as exc:
        raise _error(exc) from exc


@router.put("/{profile_id:int}")
async def profiles_update(
    profile_id: int, request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.update_profile(profile_id, body)
    except ProfileError as exc:
        raise _error(exc) from exc


@router.delete("/{profile_id:int}")
async def profiles_delete(profile_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.delete_profile(profile_id)
    except ProfileError as exc:
        raise _error(exc) from exc


@router.post("/{profile_id:int}/reset")
async def profiles_reset(profile_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.reset_profile(profile_id)
    except ProfileError as exc:
        raise _error(exc) from exc
