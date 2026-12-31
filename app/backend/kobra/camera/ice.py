"""Leichtgewichtiger ICE-Kandidat für die Kamera-Signalisierung.

Ersetzt Home Assistants ``webrtc_models.RTCIceCandidateInit``, damit die
übernommenen Agora-/Kinesis-Module ohne Home-Assistant-Abhängigkeit laufen.
Die Feldnamen entsprechen der WebRTC-API des Browsers (sdpMid,
sdpMLineIndex) und den von den Referenzmodulen genutzten Attributen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class IceCandidate:
    """Ein ICE-Kandidat aus dem Browser oder vom Kamerakanal."""

    candidate: str
    sdp_mid: str | None = None
    sdp_m_line_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-taugliche Form mit den Namen aus der Browser-API."""
        return {
            "candidate": self.candidate,
            "sdpMid": self.sdp_mid,
            "sdpMLineIndex": self.sdp_m_line_index,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IceCandidate":
        """Baut einen Kandidaten aus der JSON-Form des Browsers."""
        if not isinstance(data, dict):
            raise ValueError("candidate muss ein Objekt sein")
        text = data.get("candidate")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("candidate fehlt")
        mid = data.get("sdpMid")
        index = data.get("sdpMLineIndex")
        return cls(
            candidate=text.strip(),
            sdp_mid=str(mid) if mid is not None else None,
            sdp_m_line_index=int(index) if isinstance(index, int) and not isinstance(index, bool) else None,
        )
