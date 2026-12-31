"""Konfiguration aus Umgebung und einfacher .env-Datei.

Keine festen IPs, Hostnamen, Pfade oder Zugangsdaten im Code.
Alle Werte kommen aus KOBRA_*-Variablen oder werden sicher abgeleitet.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# app/backend/kobra/config.py -> kobra, backend, app, <projektwurzel>
_PACKAGE_DIR = Path(__file__).resolve().parent
APP_DIR = _PACKAGE_DIR.parents[1]
DEFAULT_PROJECT_ROOT = _PACKAGE_DIR.parents[2]
DEFAULT_FRONTEND_DIR = APP_DIR / "frontend"


def parse_env_file(path: Path) -> dict[str, str]:
    """Liest KEY=VALUE-Zeilen. Kommentare (#) und Leerzeilen werden ignoriert."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on", "ja")


def _as_port(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    try:
        port = int(value.strip())
    except ValueError:
        return default
    if 1 <= port <= 65535:
        return port
    return default


@dataclass(frozen=True)
class Settings:
    project_root: Path
    frontend_dir: Path
    host: str
    port: int
    data_dir: Path
    demo_mode_default: bool
    log_level: str

    @property
    def db_path(self) -> Path:
        return self.data_dir / "kobra.db"

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"


def load_settings(
    env: Mapping[str, str] | None = None,
    project_root: Path | None = None,
) -> Settings:
    """Baut die Einstellungen aus .env im Projektstamm und der Umgebung.

    `env` überschreibt die .env-Datei (für Tests und Betrieb nützlich).
    """
    root = Path(project_root) if project_root is not None else DEFAULT_PROJECT_ROOT

    merged: dict[str, str] = {}
    merged.update(parse_env_file(root / ".env"))
    source = os.environ if env is None else env
    for key, value in source.items():
        if key.startswith("KOBRA_") and value is not None:
            merged[key] = str(value)

    host = (merged.get("KOBRA_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    port = _as_port(merged.get("KOBRA_PORT"), 8000)

    raw_data_dir = (merged.get("KOBRA_DATA_DIR") or "").strip()
    data_dir = Path(raw_data_dir).expanduser() if raw_data_dir else root / "data"
    if not data_dir.is_absolute():
        data_dir = (root / data_dir).resolve()

    demo_default = _as_bool(merged.get("KOBRA_DEMO_MODE"), False)
    log_level = (merged.get("KOBRA_LOG_LEVEL") or "info").strip().lower() or "info"

    return Settings(
        project_root=root,
        frontend_dir=DEFAULT_FRONTEND_DIR,
        host=host,
        port=port,
        data_dir=data_dir,
        demo_mode_default=demo_default,
        log_level=log_level,
    )


def ensure_data_dirs(settings: Settings) -> None:
    """Legt Daten- und Secrets-Verzeichnis mit engen Rechten an."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    secrets = settings.secrets_dir
    secrets.mkdir(parents=True, exist_ok=True)
    uploads = settings.uploads_dir
    uploads.mkdir(parents=True, exist_ok=True)
    backups = settings.backups_dir
    backups.mkdir(parents=True, exist_ok=True)
    for directory in (settings.data_dir, secrets, uploads, backups):
        try:
            os.chmod(directory, 0o700)
        except OSError:
            # Windows kennt keine POSIX-Rechte; dort still ignorieren.
            pass
