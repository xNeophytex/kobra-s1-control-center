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

More screenshots are in [docs/screenshots](docs/screenshots/), and
[docs/social-preview.png](docs/social-preview.png) is a preview image for the repository.

## Status

- Backend, database migrations, backup/restore, exports and diagnostics: tested with `pytest` and mocks.
- Demo mode: tested; off by default and marked as simulated everywhere.
- Frontend views: checked in the browser in demo mode (including mobile width, offline state, kiosk mode).
- Real Anycubic Cloud, MQTT, printer control, camera, Telegram and e-mail: **not** tested against real services.
- Running on a Pixel 7a with HomeDroid: guide prepared, **not** installed or tested on the phone.
- Optional access protection (password or access token): tested with `pytest` and in the browser in demo
  mode; not on real Linux/Alpine/Pixel and not behind an HTTPS reverse proxy.
- ACE 2 Pro: not supported / not tested (ACE Pro Gen 1 only).
- PWA installation, browser notifications and the camera in the browser need HTTPS or `localhost`.

The full German [README.md](README.md) has the complete feature list, configuration table and security
notes. What is deliberately not built is listed in
[app/BETRIEB.md](app/BETRIEB.md#bewusst-nicht-gebaut) (German).

## Features (short)

Dashboard, printer control, live camera (if the cloud provides it), ACE slots, filament inventory,
file library, queue with manual plate release, print history and statistics, notifications (Telegram
and e-mail optional), maintenance planner, material profiles, backups, exports, diagnostics and an
optional access protection. Safety rule: the queue never starts a print automatically without the
"Printer plate cleaned" confirmation.

## Quick start

Requirements: Linux, HomeDroid or Windows, **Python 3.12 or newer** (tested with 3.14 on Windows) and
access to PyPI. Node.js is only needed for development; the frontend has no build step. Docker, systemd
and root are not required.

```sh
git clone https://github.com/xNeophytex/kobra-s1-control-center.git
cd kobra-s1-control-center
sh scripts/install.sh    # creates .venv, installs dependencies, copies .env.example -> .env
# edit .env (host, port, data directory)
sh scripts/run.sh        # foreground start for testing; Ctrl+C stops it
```

Open `http://127.0.0.1:8000/` and enter the Anycubic slicer token in **Einstellungen**, or switch on
demo mode on purpose (all values are then marked as simulated).

**Try it without a printer:** `sh scripts/demo.sh` starts the demo mode on `http://127.0.0.1:8080/`
with a separate data directory under the temp directory. Your normal `data/` directory stays untouched.
Use another port with `KOBRA_DEMO_PORT=8091 sh scripts/demo.sh`.

**Windows:** `powershell -ExecutionPolicy Bypass -File scripts\run.ps1` (or `scripts\run.cmd`) creates
`.venv` if needed, installs the dependencies, copies `.env.example` to `.env` and starts the app.
The background scripts `start.sh`, `stop.sh` and `update.sh` are POSIX shell scripts for Linux and HomeDroid.

## Documentation

Most documents are in German.

- [README.md](README.md) – full German README (features, configuration, security, tests)
- [app/BETRIEB.md](app/BETRIEB.md) – operation, security, HTTPS, backup, exports, diagnostics, Pixel/HomeDroid guide
- [CONTRIBUTING.md](CONTRIBUTING.md) – tests, conventions and contributions
- [SECURITY.md](SECURITY.md) – private vulnerability reporting
- [app/ARCHITEKTUR.md](app/ARCHITEKTUR.md) and the wave documents under `app/` – architecture and contracts
- [NOTICE.md](NOTICE.md) – origin of third-party parts and licenses
- [GitHub Issues](https://github.com/xNeophytex/kobra-s1-control-center/issues) – bugs and wishes

Tokens and passwords are stored only under `data/secrets/`. The built-in server uses HTTP and is meant
for the LAN; camera, PWA installation and browser notifications need HTTPS or `localhost`. See the
[HTTPS notes](app/BETRIEB.md#https-hinweise) (German).

## License

KOBRA S1 CONTROL CENTER is licensed under the GNU General Public License, version 3 or later.
See [LICENSE](LICENSE).
