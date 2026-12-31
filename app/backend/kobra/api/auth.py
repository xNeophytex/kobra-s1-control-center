"""HTTP-Endpunkte für den optionalen Zugriffsschutz (/api/auth)."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from ..auth import COOKIE_NAME, AuthError, AuthManager
from ..schemas import AuthLoginBody, AuthSetupBody

router = APIRouter(prefix="/api/auth", tags=["auth"])

CORRUPT_MESSAGE = (
    "Der Zugriffsschutz ist beschädigt. Bitte lokal mit scripts/auth-reset.sh zurücksetzen."
)


def _manager(request: Request) -> AuthManager:
    return request.app.state.auth


def _client_key(request: Request) -> str:
    return request.client.host if request.client is not None else "unbekannt"


def _cookie_secure(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    return forwarded.split(",")[0].strip().lower() == "https"


def _set_session_cookie(response: Response, request: Request, auth: AuthManager) -> None:
    value, _exp = auth.make_session()
    response.set_cookie(
        key=COOKIE_NAME,
        value=value,
        max_age=int(auth.session_max_age),
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(request),
        path="/",
    )


def _clear_session_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="strict",
        secure=_cookie_secure(request),
    )


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _too_many(wait: int) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=f"Zu viele Fehlversuche. Bitte warte {wait} Sekunden.",
        headers={"Retry-After": str(wait)},
    )


@router.get("/status")
async def auth_status(request: Request, response: Response) -> dict:
    _no_store(response)
    auth = _manager(request)
    return auth.status(request.cookies.get(COOKIE_NAME))


@router.post("/login")
async def auth_login(
    body: AuthLoginBody, request: Request, response: Response
) -> dict:
    _no_store(response)
    auth = _manager(request)
    if auth.corrupt:
        raise HTTPException(status_code=503, detail=CORRUPT_MESSAGE)
    if not auth.enabled:
        raise HTTPException(status_code=400, detail="Der Zugriffsschutz ist nicht aktiv.")
    key = _client_key(request)
    wait = auth.throttle.retry_after(key)
    if wait > 0:
        raise _too_many(wait)
    ok = await run_in_threadpool(auth.verify_secret, body.secret)
    if not ok:
        wait = auth.throttle.add_failure(key)
        if wait > 0:
            raise _too_many(wait)
        raise HTTPException(status_code=401, detail="Passwort oder Token ist falsch.")
    auth.throttle.reset(key)
    _set_session_cookie(response, request, auth)
    return {
        "enabled": True,
        "authenticated": True,
        "mode": auth.mode,
        "corrupt": False,
    }


async def _close_sockets(bus) -> None:
    if bus is not None:
        try:
            await bus.close_all(4401)
        except Exception:
            pass


async def _close_session_sockets(bus, session: str | None) -> None:
    if bus is not None:
        try:
            await bus.close_session(session, 4401)
        except Exception:
            pass


def _schedule_close_all(background: BackgroundTasks, request: Request) -> None:
    # Erst die Antwort mit dem neuen/entfernten Cookie ausliefern, dann
    # offene WebSockets trennen. So prüft der Browser danach den neuen Stand.
    background.add_task(_close_sockets, getattr(request.app.state, "bus", None))


def _schedule_close_session(background: BackgroundTasks, request: Request) -> None:
    background.add_task(
        _close_session_sockets,
        getattr(request.app.state, "bus", None),
        request.cookies.get(COOKIE_NAME),
    )


@router.post("/logout")
async def auth_logout(
    request: Request, response: Response, background: BackgroundTasks
) -> dict:
    _no_store(response)
    auth = _manager(request)
    _clear_session_cookie(response, request)
    _schedule_close_session(background, request)
    return auth.status(None)


@router.post("/logout-all")
async def auth_logout_all(
    request: Request, response: Response, background: BackgroundTasks
) -> dict:
    _no_store(response)
    auth = _manager(request)
    if not auth.enabled:
        raise HTTPException(status_code=400, detail="Der Zugriffsschutz ist nicht aktiv.")
    auth.rotate_session_key()
    _clear_session_cookie(response, request)
    _schedule_close_all(background, request)
    return auth.status(None)


@router.put("/setup")
async def auth_setup(
    body: AuthSetupBody,
    request: Request,
    response: Response,
    background: BackgroundTasks,
) -> dict:
    _no_store(response)
    auth = _manager(request)
    if auth.corrupt:
        raise HTTPException(status_code=503, detail=CORRUPT_MESSAGE)

    key = _client_key(request)
    if auth.enabled:
        wait = auth.throttle.retry_after(key)
        if wait > 0:
            raise _too_many(wait)
        current = body.current_secret or ""
        ok = await run_in_threadpool(auth.verify_secret, current)
        if not ok:
            wait = auth.throttle.add_failure(key)
            if wait > 0:
                raise _too_many(wait)
            raise HTTPException(
                status_code=403,
                detail="Aktuelles Passwort oder Token ist falsch.",
            )
        auth.throttle.reset(key)

    mode = (body.mode or "").strip().lower()
    if mode == "off":
        if not auth.enabled:
            raise HTTPException(
                status_code=400, detail="Der Zugriffsschutz ist nicht aktiv."
            )
        auth.clear()
        _clear_session_cookie(response, request)
        _schedule_close_all(background, request)
        return {"enabled": False, "authenticated": True, "mode": None, "corrupt": False}

    if mode == "password":
        try:
            auth.set_password(body.password or "")
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _set_session_cookie(response, request, auth)
        _schedule_close_all(background, request)
        return {
            "enabled": True,
            "authenticated": True,
            "mode": "password",
            "corrupt": False,
        }

    if mode == "token":
        token = auth.set_token()
        _set_session_cookie(response, request, auth)
        _schedule_close_all(background, request)
        return {
            "enabled": True,
            "authenticated": True,
            "mode": "token",
            "corrupt": False,
            "token": token,
        }

    raise HTTPException(status_code=400, detail="Unbekannter Schutzmodus.")
