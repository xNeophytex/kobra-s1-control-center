"""FastAPI-App-Factory für KOBRA S1 CONTROL CENTER (Welle 5)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import VERSION
from .api import auth as auth_api
from .api import backup as backup_api
from .api import camera as camera_api
from .api import control, diagnostics, export as export_api, setup, system, ws
from .api import filament as filament_api
from .api import files as files_api
from .api import history as history_api
from .api import maintenance as maintenance_api
from .api import notifications as notifications_api
from .api import profiles as profiles_api
from .api import queue as queue_api
from .api import stats as stats_api
from .api import templates as templates_api
from .auth import (
    COOKIE_NAME,
    CSRF_HEADER,
    MUTATING_METHODS,
    AuthManager,
    origin_matches_host,
)
from .backup import BackupService
from .bus import EventBus
from .camera.manager import CameraManager
from .cloud import AnycubicService
from .config import Settings, ensure_data_dirs, load_settings
from .controller import AppController
from .db import Database
from .file_service import FileLibrary
from .filament import FilamentService
from .history import HistoryService
from .logbuffer import install_log_buffer
from .maintenance import MaintenanceService
from .notifications import NotificationService
from .profiles import ProfileService
from .queue import QueueService
from .templates import TemplateService
from .token_store import TokenStore

logger = logging.getLogger("kobra.main")


class _NoCacheStaticFiles(StaticFiles):
    """Statische Dateien mit ETag, aber ohne Heuristik-Cache ausliefern."""

    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response


def create_app(
    settings: Settings | None = None,
    cloud_service: Any | None = None,
) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ensure_data_dirs(settings)
        install_log_buffer()
        auth = AuthManager(settings.data_dir)
        db = Database(settings.db_path)
        await db.connect()
        token_store = TokenStore(settings.data_dir)
        bus = EventBus()

        if cloud_service is not None:
            cloud = cloud_service
        else:
            # Das Lambda löst den noch nicht erzeugten Controller erst auf,
            # wenn der Cloud-Dienst tatsächlich etwas meldet.
            cloud = AnycubicService(on_change=lambda: controller.on_cloud_change())

        controller = AppController(
            settings=settings,
            db=db,
            token_store=token_store,
            bus=bus,
            cloud=cloud,
        )
        camera = CameraManager(
            cloud=cloud,
            demo_mode_enabled=controller.demo_mode_enabled,
            bus=bus,
        )
        controller.attach_camera(camera)

        # Welle 4: Filamentlager, Dateibibliothek, Warteschlange
        filament = FilamentService(db=db, settings=settings)
        files = FileLibrary(db=db, settings=settings, cloud=cloud)
        queue = QueueService(
            db=db,
            settings=settings,
            controller=controller,
            cloud=cloud,
            files=files,
            filament=filament,
        )

        # Welle 5: Historie, Meldungen, Wartung, Profile, Vorlagen, Backup
        history = HistoryService(db=db, settings=settings, queue=queue)
        maintenance = MaintenanceService(db=db, settings=settings)
        notifications = NotificationService(
            db=db,
            settings=settings,
            controller=controller,
            maintenance=maintenance,
        )
        profiles = ProfileService(db=db)
        templates = TemplateService(db=db, files=files)
        backup = BackupService(db=db, settings=settings, version=VERSION)

        async def _restore_before() -> None:
            await notifications.stop()
            await history.stop()
            await queue.stop()
            await filament.stop()
            await controller.stop()
            await db.close()

        async def _restore_after() -> None:
            # Idempotent: BackupService ruft den Hook auch nach einem
            # teilweise fehlgeschlagenen Start erneut auf. Erst Reste stoppen,
            # dann sauber neu verbinden und starten.
            await controller.stop()
            await filament.stop()
            await queue.stop()
            await history.stop()
            await notifications.stop()
            if not db.is_connected:
                await db.connect()
            await controller.start()
            await filament.start(controller)
            await queue.start()
            await history.start()
            notifications.reset_baselines()
            await notifications.start(controller, maintenance=maintenance)

        app.state.settings = settings
        app.state.auth = auth
        app.state.db = db
        app.state.token_store = token_store
        app.state.bus = bus
        app.state.cloud = cloud
        app.state.controller = controller
        app.state.camera = camera
        app.state.filament = filament
        app.state.files = files
        app.state.queue = queue
        app.state.history = history
        app.state.notifications = notifications
        app.state.maintenance = maintenance
        app.state.profiles = profiles
        app.state.templates = templates
        app.state.backup = backup
        app.state.restore_hooks = {"before": _restore_before, "after": _restore_after}

        try:
            await controller.start()
            await filament.start(controller)
            await queue.start()
            await history.start()
            await notifications.start(controller, maintenance=maintenance)
            await backup.start()
            yield
        finally:
            await backup.stop()
            await notifications.stop()
            await history.stop()
            await queue.stop()
            await filament.stop()
            await controller.stop()
            await camera.shutdown()
            await db.close()

    app = FastAPI(
        title="Kobra S1 Control Center",
        version=VERSION,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    public_api_paths = {
        "/api/health",
        "/api/auth/status",
        "/api/auth/login",
        "/api/auth/logout",
    }

    def _guard_response(status_code: int, detail: str) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={"detail": detail},
            headers={
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "frame-ancestors 'none'",
            },
        )

    @app.middleware("http")
    async def access_guard(request: Request, call_next):
        """Schutz gegen fremde Webseiten und optionaler Zugriffsschutz."""
        path = request.url.path
        is_api = path == "/api" or path.startswith("/api/")
        if is_api and request.method in MUTATING_METHODS:
            header_ok = request.headers.get(CSRF_HEADER, "") == "1"
            origin_ok = origin_matches_host(
                request.headers.get("origin"), request.headers.get("host")
            )
            if not header_ok or not origin_ok:
                return _guard_response(
                    403, "Anfrage von einer fremden Webseite abgelehnt."
                )
        if is_api and path not in public_api_paths:
            auth = getattr(app.state, "auth", None)
            if auth is not None and not auth.authenticated(
                request.cookies.get(COOKIE_NAME)
            ):
                return _guard_response(401, "Anmeldung erforderlich.")
        response = await call_next(request)
        if is_api and path.startswith("/api/auth"):
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        return response

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": "Die Anfrage enthält ungültige oder fehlende Werte."},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        default_messages = {
            404: "Nicht gefunden.",
            405: "Methode nicht erlaubt.",
        }
        detail = exc.detail
        if exc.status_code in default_messages and detail in (
            None,
            "Not Found",
            "Method Not Allowed",
        ):
            message = default_messages[exc.status_code]
        elif isinstance(detail, str) and detail.strip():
            # Eigene deutsche Meldungen aus HTTPException unverändert lassen.
            message = detail
        else:
            message = "Die Anfrage konnte nicht bearbeitet werden."
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": message},
            headers=exc.headers,
        )

    app.include_router(system.router)
    app.include_router(auth_api.router)
    app.include_router(setup.router)
    app.include_router(control.router)
    app.include_router(camera_api.router)
    app.include_router(filament_api.router)
    app.include_router(files_api.router)
    app.include_router(queue_api.router)
    app.include_router(history_api.router)
    app.include_router(stats_api.router)
    app.include_router(notifications_api.router)
    app.include_router(maintenance_api.router)
    app.include_router(profiles_api.router)
    app.include_router(templates_api.router)
    app.include_router(backup_api.router)
    app.include_router(export_api.router)
    app.include_router(diagnostics.router)
    app.include_router(ws.router)

    frontend_dir = settings.frontend_dir
    index_file = frontend_dir / "index.html"
    if frontend_dir.is_dir() and index_file.is_file():
        app.mount("/", _NoCacheStaticFiles(directory=str(frontend_dir), html=True), name="frontend")
    else:
        logger.warning(
            "Frontend fehlt (%s). Nur die API ist erreichbar.", index_file
        )

        @app.get("/", include_in_schema=False)
        async def _missing_frontend() -> HTMLResponse:
            return HTMLResponse(
                "<!doctype html><html lang=\"de\"><meta charset=\"utf-8\">"
                "<title>Kobra S1 Control Center</title>"
                "<body><h1>Kobra S1 Control Center</h1>"
                "<p>Das Frontend fehlt noch (app/frontend/index.html). "
                "Die API läuft unter /api.</p></body></html>",
                status_code=503,
            )

    return app


app = create_app()
