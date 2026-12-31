# Gemeinsame Helfer für die POSIX-sh-Skripte (Alpine/ash-kompatibel).
# Wird von den Skripten eingebunden, nachdem ROOT gesetzt wurde.
# Keine Bashismen, keine Root-Rechte nötig.

kobra_data_dir() {
    if [ -n "${KOBRA_DATA_DIR:-}" ]; then
        case "$KOBRA_DATA_DIR" in
            "~") printf '%s\n' "$HOME" ;;
            "~/"*) printf '%s\n' "$HOME/${KOBRA_DATA_DIR#\~/}" ;;
            /*) printf '%s\n' "$KOBRA_DATA_DIR" ;;
            *) printf '%s\n' "$ROOT/$KOBRA_DATA_DIR" ;;
        esac
        return 0
    fi
    val=""
    if [ -f "$ROOT/.env" ]; then
        val=$(grep -E '^[[:space:]]*KOBRA_DATA_DIR=' "$ROOT/.env" | tail -n 1 | cut -d= -f2- || true)
        val=$(printf '%s' "$val" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")
    fi
    if [ -n "$val" ]; then
        case "$val" in
            "~") printf '%s\n' "$HOME" ;;
            "~/"*) printf '%s\n' "$HOME/${val#\~/}" ;;
            /*) printf '%s\n' "$val" ;;
            *) printf '%s\n' "$ROOT/$val" ;;
        esac
    else
        printf '%s\n' "$ROOT/data"
    fi
}

kobra_port() {
    port="${KOBRA_PORT:-}"
    if [ -z "$port" ] && [ -f "$ROOT/.env" ]; then
        port=$(grep -E '^[[:space:]]*KOBRA_PORT=' "$ROOT/.env" | tail -n 1 | cut -d= -f2- | tr -d ' \t"\047' || true)
    fi
    case "$port" in
        ''|*[!0-9]*) port=8000 ;;
    esac
    printf '%s\n' "$port"
}

kobra_python() {
    if [ -x "$ROOT/.venv/bin/python" ]; then
        printf '%s\n' "$ROOT/.venv/bin/python"
        return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        command -v python3
        return 0
    fi
    return 1
}

# Gibt die PID aus, wenn die PID-Datei existiert und der Prozess läuft.
kobra_pid_from_file() {
    if [ -f "$1" ]; then
        pid=$(cat "$1" 2>/dev/null || true)
        case "$pid" in
            ''|*[!0-9]*) return 1 ;;
        esac
        if kill -0 "$pid" 2>/dev/null; then
            printf '%s\n' "$pid"
            return 0
        fi
    fi
    return 1
}
