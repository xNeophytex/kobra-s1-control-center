# Startet KOBRA S1 CONTROL CENTER unter Windows im Vordergrund.
# Legt bei Bedarf .venv und .env an (wie scripts/install.sh; bei Aenderungen dort abgleichen)
# und startet app/backend.
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    $Launcher = $null
    $Prefix = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $Launcher = "py"
        $Prefix = @("-3")
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        $Launcher = "python"
    } else {
        Write-Error "Fehler: Python 3.12 oder neuer wurde nicht gefunden."
        exit 1
    }

    & $Launcher @Prefix -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)"
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Fehler: Python 3.12 oder neuer wird benötigt."
        exit 1
    }

    Write-Host "Lege virtuelle Umgebung .venv an ..."
    & $Launcher @Prefix -m venv (Join-Path $Root ".venv")
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Fehler: .venv konnte nicht angelegt werden."
        exit 1
    }

    Write-Host "Installiere Abhaengigkeiten aus app\backend\requirements.txt ..."
    & $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $Root "app\backend\requirements.txt")
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Fehler: Abhaengigkeiten konnten nicht installiert werden."
        exit 1
    }
}

$EnvFile = Join-Path $Root ".env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $Root ".env.example") $EnvFile
    Write-Host ".env wurde aus .env.example angelegt. Bitte Werte pruefen (Host, Port, Datenverzeichnis)."
}

Set-Location (Join-Path $Root "app\backend")
& $VenvPython -m kobra
exit $LASTEXITCODE
