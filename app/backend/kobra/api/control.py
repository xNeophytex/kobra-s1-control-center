"""Steuerungs-API (Welle 3): feste, geprüfte Befehle – keine rohen G-Code-Befehle."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from ..control_rules import ControlError

router = APIRouter(prefix="/api/control", tags=["control"])


async def _run(request: Request, group: str, payload: dict[str, Any]) -> dict[str, Any]:
    controller = request.app.state.controller
    try:
        message = await controller.control(group, payload)
    except ControlError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"ok": True, "message": message}


@router.post("/print")
async def control_print(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    return await _run(request, "print", body)


@router.post("/temperature")
async def control_temperature(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    return await _run(request, "temperature", body)


@router.post("/fan")
async def control_fan(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    return await _run(request, "fan", body)


@router.post("/speed")
async def control_speed(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    return await _run(request, "speed", body)


@router.post("/light")
async def control_light(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    return await _run(request, "light", body)


@router.post("/axis")
async def control_axis(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    return await _run(request, "axis", body)


@router.post("/ace")
async def control_ace(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    return await _run(request, "ace", body)
