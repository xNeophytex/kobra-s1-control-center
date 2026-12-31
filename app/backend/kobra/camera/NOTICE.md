# Herkunft und Lizenzhinweise: Kamera-Signalisierung

Die Module `agora/` und `kvs/` in diesem Verzeichnis wurden aus dem Projekt
**hass-anycubic** übernommen (Version 2.9.13, Commit
`bc86edba169d6d8f427cac3cb3a1f4a3bf126c09`):

- Urheber: Copyright (C) 2024–2026 WaresWichall, (C) 2026 Nino Bondonno
- Lizenz: GPL-3.0-or-later
- Quelle: https://github.com/Nino6689/hass-anycubic

Der Agora-Teil (`agora/`) wurde dort aus
`Jezza34000/homeassistant_petkit` (MIT-Lizenz) adaptiert, das seinerseits auf
der Reverse-Engineering-Arbeit von @mikey0000 aufbaut. Die ursprünglichen
Hinweise stehen weiter in den Dateien.

Änderungen für KOBRA S1 CONTROL CENTER:

- Der Import von Home Assistants `webrtc_models.RTCIceCandidateInit` ist durch
  den lokalen Typ `kobra.camera.ice.IceCandidate` ersetzt. Es gibt keine
  Home-Assistant-Abhängigkeit.
- Das Platzhalterbild (`cloud_camera_placeholder.png`) wurde nicht übernommen,
  weil Snapshots über die Anycubic Cloud nicht möglich sind und die Anwendung
  kein Standbild vortäuscht.
- Neu dazugekommen sind `ice.py`, `manager.py` und `api/camera.py` (Eigenbau,
  GPL-3.0-or-later wie das Gesamtprojekt).

Die Anycubic-Zertifikate und der Client-Schlüssel in der Bibliothek
`anycubic-cloud-api` sind Eigentum von Anycubic und nicht Teil der GPL; sie
werden hier nicht kopiert.
