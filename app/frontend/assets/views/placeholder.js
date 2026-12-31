/* KOBRA S1 Control Center – Platzhalter-Ansicht für spätere Stufen (Welle 2) */
(function () {
  "use strict";
  var KOBRA = window.KOBRA = window.KOBRA || {};

  var INFO = {
    control: {
      text: "Pause, Fortsetzen und Abbruch mit Sicherheitsabfrage, Vorheizen, Lüfter, Licht und Achsen mit festen Schrittweiten. Dazu die Bestätigung vor kritischen Aktionen.",
      note: "Wird in Welle 3 gebaut und am echten Drucker getestet. Steuerbefehle, die nur aus der Slicer-Kommunikation bekannt sind, bleiben bis zum Einzeltest als „in Prüfung“ markiert."
    },
    camera: {
      text: "Live-Kamera über WebRTC. Start und Stopp nur per Klick, ein aktiver Betrachter, HTTPS-Hinweis für das Heimnetz.",
      note: "Kamera-Sitzungen sind kurzlebig; Anycubic gibt den Zugriff an die neueste Sitzung. Mehrfachansicht erst nach Test."
    },
    ace: {
      text: "ACE-Verwaltung: Slots, Filament zuführen und zurückziehen, Trocknung mit materialabhängiger Temperatur und Auto-Refill.",
      note: "Die vier Slots und berechneten Restmengen siehst du auf dem Dashboard. Für ACE Pro Gen 1 ist die Trocknung auf höchstens 55 °C begrenzt. Auto-Refill bleibt bis zum Test als ungetestet markiert."
    },
    filament: {
      text: "Eigenes Spulenlager mit eindeutigen IDs, QR-Codes, ACE-Zuordnung, berechneten Restmengen, Kosten und Düsenverschleiß.",
      note: "ACE Pro Gen 1 wiegt nicht. Restmengen werden aus dem gemeldeten Verbrauch berechnet und klar als „berechnet“ gekennzeichnet."
    },
    files: {
      text: "G-Code-Dateien hochladen, lokal speichern, Metadaten lesen, Cloud-Dateien anzeigen, umbenennen, löschen und vor dem Start prüfen.",
      note: "Lokale und USB-Dateien auf dem Drucker werden getrennt von Cloud-Dateien geführt. Was über die Cloud nicht geht, wird ehrlich als nicht verfügbar gekennzeichnet."
    },
    queue: {
      text: "Mehrere Druckaufträge nacheinander. Nach jedem Druck wartet die Warteschlange auf deine Freigabe für die Druckplatte.",
      note: "Der nächste Auftrag startet niemals automatisch nach Druckende. Vor jedem Start wird der echte Druckerstatus geprüft. Filamentmangel wird vorher gewarnt."
    },
    history: {
      text: "Alle Drucke lokal dokumentiert: Dateiname, Dauer, Ergebnis, Filament, Spulen, Kosten, Fehlercodes und Notizen.",
      note: "Drucke, die direkt am Drucker gestartet wurden, werden mitprotokolliert. Unbekannte Slot-Zuordnungen werden nicht erfunden."
    },
    stats: {
      text: "Erfolgsquote, gesamte Druckzeit, Filamentverbrauch nach Material und Farbe sowie Kosten im Überblick.",
      note: "Stromkosten erscheinen nur, wenn eine externe Messquelle vorhanden ist. Der Drucker liefert keine Strommessung."
    },
    maintenance: {
      text: "Wartungsplaner für Düse, Druckbett, Achsen, Riemen, Lüfter und ACE mit Erinnerungen nach Druckstunden oder Zeit.",
      note: "Jede Wartung speichert Datum, Druckstunden und Druckanzahl seit der letzten Wartung."
    }
  };

  var activeEl = null;

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  window.KOBRA.placeholder = {
    mount: function (el, ctx, meta) {
      activeEl = el;
      var info = INFO[meta.id] || {
        text: "Diese Ansicht folgt in einer späteren Stufe.",
        note: "Nichts davon ist in Welle 2 gebaut. Die geplanten Funktionen stehen in analyse/FUNKTIONSMATRIX.md."
      };
      var stageLabel = "Geplant – Stufe " + meta.stage;
      el.innerHTML =
        '<div class="page-head">' +
          '<div><h1>' + esc(meta.title) + '</h1>' +
          '<p>' + esc(info.text) + '</p></div>' +
          '<div class="stamp">Kobra S1 Control Center<br>Welle 2 · Fundament</div>' +
        '</div>' +
        '<article class="card placeholder-card">' +
          '<span class="status-pill muted">' + esc(stageLabel) + '</span>' +
          '<h2>' + esc(meta.title) + ' ist noch nicht gebaut</h2>' +
          '<p>' + esc(info.note) + '</p>' +
          '<p class="hint">Diese Ansicht ist in Welle 2 nur ein Platzhalter. Keine Bedienelemente ohne Funktion.</p>' +
          '<div class="btn-row">' +
            '<button class="btn primary" type="button" data-goto="dashboard">Zum Dashboard</button>' +
          '</div>' +
        '</article>';
      var btn = el.querySelector("[data-goto]");
      if (btn) {
        btn.addEventListener("click", function () {
          ctx.navigate(btn.getAttribute("data-goto"));
        });
      }
    },
    unmount: function () {
      if (activeEl) {
        activeEl.innerHTML = "";
      }
      activeEl = null;
    }
  };
})();
