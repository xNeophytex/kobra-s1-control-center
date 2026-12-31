"""HTTP-Endpunkte der Warteschlange (/api/queue, Welle 4)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..queue import UNSET, QueueError

router = APIRouter(prefix="/api/queue", tags=["queue"])


class AddItemBody(BaseModel):
    file_id: int | None = None
    cloud_file_id: int | None = None
    slot_map: Any = None
    note: str | None = Field(default=None, max_length=500)


class UpdateItemBody(BaseModel):
    slot_map: Any = None
    note: str | None = Field(default=None, max_length=500)


class OrderBody(BaseModel):
    ids: list[int]


class PlateDoneBody(BaseModel):
    confirm: bool | None = None


def _queue(request: Request) -> Any:
    service = getattr(request.app.state, "queue", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Die Warteschlange ist auf diesem Server nicht eingerichtet.",
        )
    return service


def _http_error(exc: QueueError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("")
async def get_queue(request: Request) -> dict[str, Any]:
    return await _queue(request).overview()


@router.post("/items", status_code=201)
async def add_item(body: AddItemBody, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.add_item(
            file_id=body.file_id,
            cloud_file_id=body.cloud_file_id,
            slot_map=body.slot_map,
            note=body.note,
        )
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.put("/order")
async def reorder(body: OrderBody, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.reorder(body.ids)
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.put("/items/{item_id:int}")
async def update_item(
    item_id: int, body: UpdateItemBody, request: Request
) -> dict[str, Any]:
    service = _queue(request)
    fields = body.model_fields_set
    slot_map = body.slot_map if "slot_map" in fields else UNSET
    note = body.note if "note" in fields else UNSET
    try:
        return await service.update_item(item_id, slot_map=slot_map, note=note)
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/items/{item_id:int}/skip")
async def skip_item(item_id: int, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.skip(item_id)
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/items/{item_id:int}/requeue")
async def requeue_item(item_id: int, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.requeue(item_id)
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.delete("/items/{item_id:int}")
async def remove_item(item_id: int, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.remove(item_id)
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/items/{item_id:int}/simulate-finished")
async def simulate_finished(item_id: int, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.simulate_finished(item_id)
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/items/{item_id:int}/simulate-failed")
async def simulate_failed(item_id: int, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.simulate_failed(item_id)
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/pause")
async def pause_queue(request: Request) -> dict[str, Any]:
    try:
        return await _queue(request).pause()
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/resume")
async def resume_queue(request: Request) -> dict[str, Any]:
    try:
        return await _queue(request).resume()
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/start")
async def start_queue(request: Request) -> dict[str, Any]:
    try:
        return await _queue(request).arm()
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/stop")
async def stop_queue(request: Request) -> dict[str, Any]:
    try:
        return await _queue(request).disarm()
    except QueueError as exc:
        raise _http_error(exc) from exc


@router.post("/plate-done")
async def plate_done(body: PlateDoneBody, request: Request) -> dict[str, Any]:
    service = _queue(request)
    try:
        return await service.plate_done(body.confirm)
    except QueueError as exc:
        raise _http_error(exc) from exc
