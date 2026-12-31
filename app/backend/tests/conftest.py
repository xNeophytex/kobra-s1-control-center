"""Gemeinsame Fixtures und Helfer für die Backend-Tests."""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path

import pytest

# app/backend importierbar machen, ohne Installation
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from kobra.cloud import CloudSnapshot  # noqa: E402
from kobra.config import load_settings  # noqa: E402


def b64url(data: dict) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def make_jwt(exp_offset_seconds: int | None = 87 * 86400, **extra) -> str:
    header = b64url({"alg": "HS256", "typ": "JWT"})
    payload: dict = {"sub": "demo", **extra}
    if exp_offset_seconds is not None:
        payload["exp"] = int(time.time()) + exp_offset_seconds
    signature = "c2lnbmF0dXJlX2Z1ZXJfdGVzdGVfbnVy"  # kein echter Signaturwert
    return f"{header}.{b64url(payload)}.{signature}"


class FakeCloud:
    """Ersatz für AnycubicService in API-Tests (kein Netzwerk)."""

    def __init__(self) -> None:
        self.snapshot_value = CloudSnapshot()
        self.started: list[str] = []
        self.stop_calls = 0
        self.live_state_value = None  # PrinterState | None
        self.camera_info_value = None  # dict | None
        self.commands: list[tuple[str, dict]] = []
        self.command_result: object = "ok"
        self.command_error: Exception | None = None

    def snapshot(self) -> CloudSnapshot:
        return self.snapshot_value

    def live_state(self):
        return self.live_state_value

    def camera_info(self):
        return self.camera_info_value

    async def start(self, token: str) -> None:
        self.started.append(token)
        self.snapshot_value = CloudSnapshot(
            state="ok",
            message=None,
            mqtt="connected",
            last_update="2026-12-29T14:32:00+00:00",
            epoch=self.snapshot_value.epoch + 1,
        )

    async def stop(self) -> None:
        self.stop_calls += 1
        self.snapshot_value = CloudSnapshot(epoch=self.snapshot_value.epoch + 1)
        self.live_state_value = None

    async def execute(self, command: str, **params):
        if self.command_error is not None:
            raise self.command_error
        self.commands.append((command, params))
        return self.command_result


@pytest.fixture
def settings(tmp_path: Path):
    return load_settings(
        env={
            "KOBRA_DATA_DIR": str(tmp_path / "data"),
            "KOBRA_DEMO_MODE": "0",
            "KOBRA_LOG_LEVEL": "warning",
        },
        project_root=tmp_path,
    )


@pytest.fixture
def fake_cloud() -> FakeCloud:
    return FakeCloud()


@pytest.fixture
def client(settings, fake_cloud):
    from fastapi.testclient import TestClient

    from kobra.main import create_app

    app = create_app(settings, cloud_service=fake_cloud)
    with TestClient(
        app,
        headers={"Origin": "http://testserver", "X-Kobra-Request": "1"},
    ) as test_client:
        yield test_client
