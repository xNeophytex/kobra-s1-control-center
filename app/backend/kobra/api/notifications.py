"""HTTP-Endpunkte der Benachrichtigungen (/api/notifications, Welle 5)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request

from ..notifications import NotificationError

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def _svc(request: Request) -> Any:
    service = getattr(request.app.state, "notifications", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Der Benachrichtigungsdienst ist nicht eingerichtet.",
        )
    return service


def _error(exc: NotificationError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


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
async def list_notifications(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    unread_only: bool = Query(False),
) -> dict[str, Any]:
    service = _svc(request)
    try:
        result = await service.list(
            limit=limit, offset=offset, unread_only=bool(unread_only)
        )
    except NotificationError as exc:
        raise _error(exc) from exc
    result["demo"] = await _is_demo(request)
    return result


@router.post("/read-all")
async def mark_all_read(request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.mark_all_read()
    except NotificationError as exc:
        raise _error(exc) from exc


@router.get("/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.get_settings()
    except NotificationError as exc:
        raise _error(exc) from exc


@router.put("/settings")
async def update_settings(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.update_settings(body)
    except NotificationError as exc:
        raise _error(exc) from exc


@router.post("/test")
async def send_test(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    service = _svc(request)
    channel = body.get("channel") if isinstance(body, dict) else None
    try:
        return await service.send_test(channel)  # type: ignore[arg-type]
    except NotificationError as exc:
        raise _error(exc) from exc


@router.post("/{notification_id:int}/read")
async def mark_read(notification_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.mark_read(notification_id)
    except NotificationError as exc:
        raise _error(exc) from exc


@router.delete("/{notification_id:int}")
async def delete_notification(notification_id: int, request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.delete(notification_id)
    except NotificationError as exc:
        raise _error(exc) from exc


@router.delete("")
async def delete_all_notifications(request: Request) -> dict[str, Any]:
    service = _svc(request)
    try:
        return await service.delete_all()
    except NotificationError as exc:
        raise _error(exc) from exc
