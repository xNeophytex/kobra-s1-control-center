"""Start: python -m kobra (nutzt KOBRA_HOST/KOBRA_PORT aus Umgebung/.env)."""

from __future__ import annotations

import logging

import uvicorn

from .config import load_settings
from .main import create_app

_VALID_LEVELS = {"critical", "error", "warning", "info", "debug", "trace"}


def main() -> None:
    settings = load_settings()
    level_name = settings.log_level.upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = create_app(settings)
    uvicorn_level = settings.log_level if settings.log_level in _VALID_LEVELS else "info"
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=uvicorn_level)


if __name__ == "__main__":
    main()
