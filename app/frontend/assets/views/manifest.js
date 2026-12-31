/* KOBRA S1 Control Center – Ansichts-Manifest und Registry (Welle 2)
 * Klassisches Skript, kein Build. Wird vor allen Ansichten geladen.
 */
(function () {
  "use strict";
  window.KOBRA = window.KOBRA || {};
  window.KOBRA.views = window.KOBRA.views || {};
  window.KOBRA.registerView = function (def) {
    if (!def || !def.id || typeof def.mount !== "function") {
      return;
    }
    window.KOBRA.views[def.id] = def;
  };

  window.KOBRA_MANIFEST = {
    groups: ["Betrieb", "Material & Dateien", "Rückblick", "System"],
    views: [
      { id: "dashboard",   title: "Dashboard",        group: "Betrieb",             stage: 1 },
      { id: "control",     title: "Druckersteuerung", group: "Betrieb",             stage: 1 },
      { id: "camera",      title: "Kamera",           group: "Betrieb",             stage: 1 },
      { id: "ace",         title: "ACE",              group: "Betrieb",             stage: 2 },
      { id: "filament",    title: "Filamentlager",    group: "Material & Dateien",  stage: 2 },
      { id: "files",         title: "Dateibibliothek",  group: "Material & Dateien",  stage: 2 },
      { id: "queue",         title: "Warteschlange",    group: "Material & Dateien",  stage: 2 },
      { id: "templates",     title: "Vorlagen",         group: "Material & Dateien",  stage: 3 },
      { id: "profiles",      title: "Materialprofile", group: "Material & Dateien",  stage: 3 },
      { id: "history",       title: "Druckhistorie",    group: "Rückblick",           stage: 2 },
      { id: "stats",         title: "Statistiken",      group: "Rückblick",           stage: 3 },
      { id: "maintenance",   title: "Wartung",          group: "Rückblick",           stage: 3 },
      { id: "settings",      title: "Einstellungen",    group: "System",              stage: 1 },
      { id: "diagnostics",   title: "Diagnose",         group: "System",              stage: 1 },
      { id: "notifications", title: "Meldungen",        group: "System",              stage: 3 }
    ]
  };
})();
