"""Kinesis Video WebRTC signalling, the second cloud camera transport (#49)."""
# Herkunft: Übernommen aus hass-anycubic (GPL-3.0-or-later), Copyright (C) 2024-2026
# WaresWichall, (C) 2026 Nino Bondonno. Agora-Teil adaptiert von
# Jezza34000/homeassistant_petkit (MIT). Für KOBRA S1 CONTROL CENTER angepasst
# (lokaler ICE-Typ statt Home Assistant, keine Home-Assistant-Abhängigkeit).


from .session import KvsError, KvsStreamSession

__all__ = ["KvsError", "KvsStreamSession"]
