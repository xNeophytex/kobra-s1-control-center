@echo off
rem Startet die Oberflaeche unter Windows ueber PowerShell (siehe scripts\run.ps1).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
