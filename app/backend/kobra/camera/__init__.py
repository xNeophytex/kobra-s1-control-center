"""Kamera-Signalisierung (Welle 3).

Der Server vermittelt nur die Signalisierung zwischen Browser und Anycubics
Kamera-Transport (Agora/Shengwang oder Amazon Kinesis Video). Der Browser ist
der WebRTC-Peer; der Videostrom läuft direkt vom Anbieter zum Browser und nie
über den Server.

Herkunft der Module ``agora/`` und ``kvs/``: übernommen aus dem Projekt
hass-anycubic (GPL-3.0-or-later), Copyright (C) 2024–2026 WaresWichall,
(C) 2026 Nino Bondonno. Der Agora-Teil wurde dort aus
Jezza34000/homeassistant_petkit (MIT) adaptiert, das seinerseits auf der
Reverse-Engineering-Arbeit von @mikey0000 aufbaut. Die Originalhinweise in den
Dateien bleiben erhalten. Änderungen für KOBRA S1 CONTROL CENTER: Import von
Home Assistants ICE-Typ durch ``kobra.camera.ice.IceCandidate`` ersetzt,
keine Home-Assistant-Abhängigkeit.
"""

from .ice import IceCandidate
from .manager import CameraError, CameraManager

__all__ = ["CameraError", "CameraManager", "IceCandidate"]
