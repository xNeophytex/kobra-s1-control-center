"""Einrichtung: Token speichern/löschen und Demo-Modus schalten."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..schemas import DemoBody, SetupResponse, TokenBody
from ..token_store import TokenFormatError

router = APIRouter(prefix="/api", tags=["setup"])


@router.get("/setup", response_model=SetupResponse)
async def get_setup(request: Request) -> SetupResponse:
    return await request.app.state.controller.get_setup()


@router.put("/setup/token", response_model=SetupResponse)
async def put_token(body: TokenBody, request: Request) -> SetupResponse:
    try:
        return await request.app.state.controller.save_token(body.token)
    except TokenFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/setup/token", response_model=SetupResponse)
async def delete_token(request: Request) -> SetupResponse:
    return await request.app.state.controller.delete_token()


@router.put("/setup/demo", response_model=SetupResponse)
async def put_demo(body: DemoBody, request: Request) -> SetupResponse:
    return await request.app.state.controller.set_demo(body.enabled)
