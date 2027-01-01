# KOBRA S1 CONTROL CENTER

[![CI](https://github.com/xNeophytex/kobra-s1-control-center/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/xNeophytex/kobra-s1-control-center/actions/workflows/ci.yml)
[Deutsche README](README.md)

Self-hosted, open-source web interface for the **Anycubic Kobra S1 Combo with ACE Pro Gen 1** –
a local alternative to SimplyPrint. It is made for Linux and for Android with **HomeDroid**
(Alpine under proot, no root, no Docker) and was tested on Windows 11 with Python 3.14.
The user interface and most documentation are in **German**.

- **License:** GPL-3.0-or-later (see [LICENSE](LICENSE))
- **Origin / third-party parts:** see [NOTICE.md](NOTICE.md)
- **Version:** 0.1.0

![Dashboard in demo mode](docs/screenshots/demo-dashboard.png)

More screenshots (control, ACE, mobile view, social preview) are in [docs/screenshots](docs/screenshots)
and [docs/social-preview.png](docs/social-preview.png).

## Honest status

| Area | Status |
|---|---|
| Backend logic (FastAPI, SQLite, services, API routes), database migrations, backup/restore, exports, diagnostics | tested with `pytest` and mocks |
| Demo mode (off by default, marked "Demo/simuliert" everywhere) | tested |
| Frontend views (history, statistics, maintenance, notifications, templates, profiles, files, diagnostics/PWA) | checked in the browser in demo mode (including mobile width, offline "last known state" and kiosk mode); **not** tested with a real printer or cloud |
| Optional access protection (password or access token) and protection against foreign web pages | tested with `pytest`, `node --check` and in the browser in demo mode; not on real Linux/Alpine/Pixel and not behind an HTTPS reverse proxy |
| Real Anycubic Cloud, MQTT, printer control, file upload/cloud print, camera | **not** tested against real services (only with mocks/demo) |
| Telegram and e-mail notifications | implemented, **not** tested against real services |
| Running on a Pixel 7a with HomeDroid | guide prepared, **not** installed or tested on the phone |
| ACE 2 Pro | not supported / not tested (ACE Pro Gen 1 only) |
| PWA installation, browser notifications, camera in the browser | need HTTPS or `localhost`; not available over plain HTTP in the LAN |

What is deliberately not built (for example G-code macros, power-cost measurement, user accounts) is
listed with reasons in [app/BETRIEB.md](app/BETRIEB.md#bewusst-nicht-gebaut) (German).

## Features

- **Core:** token entry with expiry warning (token stored only on the server in `data/secrets/`),
  cloud/MQTT status, dashboard with temperatures, progress, error codes and ACE slots; live camera via
  WebRTC signaling (if the cloud provides it); control (pause, resume, cancel with confirmation, preheat,
  fans, speed, light, axes with safety limits, ACE feed/retract, drying, auto-refill only when confirmed).
- **Everyday use:** filament inventory with spool IDs, QR codes, ACE assignment, usage, cost and nozzle
  wear counters; file library with upload, G-code analysis, preview and cloud upload; queue with order,
  skip and manual plate release (never an automatic start without "Druckplatte gereinigt").
- **Insights and operations:** print history and statistics; in-app notifications (optionally Telegram
  or e-mail, credentials only under `data/secrets/`); maintenance planner and material profiles;
  templates, local file display names, QR deep links; PWA with app-shell cache and kiosk mode `?kiosk=1`;
  backups, exports (CSV/JSON), diagnostics with masked logs; optional access protection (off by default).

## Quick start

Requirements: Linux (or HomeDroid) or Windows, **Python 3.12 or newer** (tested with 3.14 on Windows;
Linux/Alpine intended) and access to PyPI. Node.js is only needed for development; the frontend has no
build step. Docker, systemd and root are not required.

```sh
git clone https://github.com/xNeophytex/kobra-s1-control-center.git
cd kobra-s1-control-center
sh scripts/install.sh    # creates .venv, installs dependencies, copies .env.example -> .env
# edit .env (host, port, data directory)
sh scripts/run.sh        # foreground start for testing; Ctrl+C stops it
```

Open `http://127.0.0.1:8000/`. In **Einstellungen** enter the Anycubic slicer token or switch on demo
mode on purpose (all values are then marked as simulated).

**Try it without a printer:** `sh scripts/demo.sh` starts the demo mode on `http://127.0.0.1:8080/`
with a separate data directory under the temp directory (`KOBRA_DEMO_DATA_DIR` changes it). Your normal
`data/` directory stays untouched. Use another port with `KOBRA_DEMO_PORT=8091 sh scripts/demo.sh`.

**Windows:** `powershell -ExecutionPolicy Bypass -File scripts\run.ps1` (or `scripts\run.cmd`) creates
`.venv` if needed, installs the dependencies, copies `.env.example` to `.env` and starts the app.
The background scripts `start.sh`, `stop.sh` and `update.sh` are POSIX shell scripts for Linux and HomeDroid.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `KOBRA_HOST` | `127.0.0.1` | Bind address. Set LAN access (for example `0.0.0.0`) only on purpose and protect it. |
| `KOBRA_PORT` | `8000` | Port of the web interface and API |
| `KOBRA_DATA_DIR` | `<project root>/data` | Data directory (absolute or relative to the project root) |
| `KOBRA_DEMO_MODE` | `0` | Initial value for demo mode if nothing is set in the database |
| `KOBRA_LOG_LEVEL` | `info` | Log level: `debug`, `info`, `warning`, `error` |

Do not put tokens or passwords in `.env`. They are entered in the web interface and stored only under
`<data>/secrets/`.

## Security

- Tokens and passwords are stored only under `<data>/secrets/` (directory 0700, files 0600 where the
  file system supports POSIX permissions) and are never written to the frontend, logs, exports or backups.
- Protection against foreign web pages is always active (Origin check, `X-Kobra-Request: 1`, no CORS,
  frame protection).
- The optional access protection (password or access token) is off by default. It is a shared login
  for one household, not user management.
- The built-in server uses HTTP. Camera (WebRTC), PWA installation and browser notifications need HTTPS
  or `localhost`. Without HTTPS, password, token and session cookie travel unencrypted in the LAN.
- Intended for the LAN; do not expose open ports to the internet. Use a VPN or a secured HTTPS reverse
  proxy for external access.
- Backups do not contain `data/secrets/`.
- Report security issues privately: see [SECURITY.md](SECURITY.md).

Details: [app/BETRIEB.md](app/BETRIEB.md#https-hinweise) (German).

## Tests

```sh
.venv/bin/python -m pip install -r app/backend/requirements-dev.txt
cd app/backend && ../../.venv/bin/python -m pytest tests -q
cd app/frontend && for f in assets/api.js assets/app.js assets/views/*.js sw.js; do node --check "$f"; done
```

The tests use mocks and demo mode; they do not contact the Anycubic Cloud, Telegram or e-mail.
GitHub Actions runs the backend tests on Ubuntu (Python 3.12) and Windows (Python 3.14), plus the
JavaScript and shell syntax checks.

## Documentation

Most documents are in German.

- [README.md](README.md) – full German README
- [app/BETRIEB.md](app/BETRIEB.md) – operation, security, HTTPS, backup, exports, diagnostics, Pixel/HomeDroid guide, optional examples
- [app/ARCHITEKTUR.md](app/ARCHITEKTUR.md) and the wave documents under `app/` – architecture and contracts
- [CONTRIBUTING.md](CONTRIBUTING.md) – how to help, tests, conventions
- [SECURITY.md](SECURITY.md) – private vulnerability reporting
- [NOTICE.md](NOTICE.md) – origin of third-party parts and libraries
- Issues and wishes: [GitHub Issues](https://github.com/xNeophytex/kobra-s1-control-center/issues)

## License

KOBRA S1 CONTROL CENTER is licensed under the GNU General Public License, version 3 or later.
See [LICENSE](LICENSE).
