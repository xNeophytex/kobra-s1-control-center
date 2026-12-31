/* KOBRA S1 Control Center – Dateibibliothek (Welle 4)
 * G-Code-Upload, lokale Speicherung, Analyseübersicht, Cloud-Bibliothek.
 * Nur die API-Endpunkte aus app/ARCHITEKTUR-WELLE4.md; unbekannte Werte
 * werden als „unbekannt“ angezeigt, nie als 0. Kein roher G-Code im Browser.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/library.css";
  var MAX_UPLOAD = 100 * 1024 * 1024;

  function ensureCss() {
    if (document.querySelector('link[data-kobra-css="library"], link[href="/assets/library.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = CSS_HREF;
    l.setAttribute("data-kobra-css", "library");
    document.head.appendChild(l);
  }

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function errMsg(err, fallback) {
    return (err && err.message) ? err.message : fallback;
  }

  function safeHttps(url) {
    return /^https:\/\//i.test(String(url || "")) ? String(url) : null;
  }

  function fmtBytes(fmt, n) {
    if (n === null || n === undefined) return "unbekannt";
    if (fmt && typeof fmt.bytes === "function") return fmt.bytes(n);
    n = Number(n);
    if (!isFinite(n)) return "unbekannt";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(2) + " MB";
  }

  function gramsText(v, fmt) {
    if (v === null || v === undefined) return "unbekannt";
    return fmt.num(v, 1) + " g";
  }

  function mmText(v, fmt) {
    if (v === null || v === undefined) return "unbekannt";
    return fmt.num(v, 1) + " mm";
  }

  function minutesText(v, fmt) {
    if (v === null || v === undefined) return "unbekannt";
    return fmt.durationMin(v);
  }

  function dimsText(dims, fmt) {
    if (!Array.isArray(dims) || dims.length < 3) return "unbekannt";
    var ok = true;
    var parts = [];
    for (var i = 0; i < 3; i++) {
      if (typeof dims[i] !== "number" || !isFinite(dims[i])) { ok = false; break; }
      parts.push(fmt.num(dims[i], 1));
    }
    return ok ? parts.join(" × ") + " mm" : "unbekannt";
  }

  function materialsFromAnalysis(a) {
    if (!a) return [];
    var out = [];
    function add(v) {
      var s = String(v == null ? "" : v).trim();
      if (s && out.indexOf(s) === -1) out.push(s);
    }
    if (Array.isArray(a.materials)) a.materials.forEach(add);
    if (Array.isArray(a.filament_by_type)) {
      a.filament_by_type.forEach(function (e) { if (e && e.material) add(e.material); });
    }
    if (Array.isArray(a.paint_infos)) {
      a.paint_infos.forEach(function (e) { if (e && e.material_type) add(e.material_type); });
    }
    return out;
  }

  var view = {
    id: "files",
    title: "Dateibibliothek",
    group: "Material & Dateien",
    stage: 2,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._files = [];
      this._cloud = null;
      this._demo = false;
      this._loaded = false;
      this._loading = false;
      this._queuedLoad = false;
      this._busy = false;
      this._uploading = false;
      this._cloudBusy = false;
      this._modalEl = null;
      this._modalKey = null;
      this._lastFocus = null;
      this._pendingFile = this._readFileParam();

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };
      this._onError = function (ev) { self._handleMediaError(ev); };

      el.addEventListener("click", this._onClick);
      el.addEventListener("change", this._onChange);
      el.addEventListener("error", this._onError, true);
      this._buildSkeleton();
      this._load(true);
    },

    unmount: function () {
      this._closeModal();
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("change", this._onChange);
        this._el.removeEventListener("error", this._onError, true);
      }
      this._el = null;
      this._ctx = null;
      this._files = [];
      this._cloud = null;
      this._modalEl = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Dateibibliothek</h1>' +
          '<p>G-Code-Dateien hochladen, lokal speichern, analysieren und in die Warteschlange legen. Dazu die Cloud-Bibliothek, soweit die Anycubic Cloud erreichbar ist.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div id="lib-alert"></div>' +
        '<div class="grid">' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>G-Code hochladen</h2><span class="hint">nur .gcode · maximal 100 MB</span></div>' +
            '<div class="lib-upload">' +
              '<input type="file" id="lib-file" accept=".gcode" aria-label="G-Code-Datei wählen">' +
              '<button class="btn primary" type="button" id="lib-upload-btn" data-lib="upload">Hochladen</button>' +
              '<span class="hint" id="lib-upload-status" role="status"></span>' +
            '</div>' +
            '<p class="hint" style="margin:10px 0 0">Die Datei wird lokal gespeichert und analysiert (Material, Mengen, Temperaturen, Schichten, Vorschau). Der Upload verändert keinen Drucker und sendet nichts an die Cloud.</p>' +
          '</article>' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>Lokale Dateien</h2><span class="hint" id="lib-local-count"></span></div>' +
            '<div id="lib-local"></div>' +
          '</article>' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>Cloud-Bibliothek</h2>' +
              '<button class="btn small" type="button" id="lib-cloud-refresh" data-lib="cloud-refresh">Aktualisieren</button></div>' +
            '<div id="lib-cloud"></div>' +
          '</article>' +
        '</div>' +
        '<div id="lib-modal-root"></div>';
    },

    /* --------------------------------------------------------------- Laden */
    _load: async function (silent) {
      if (!this._el) return;
      if (this._loading) { this._queuedLoad = true; return; }
      this._loading = true;
      try {
        var res = await this._ctx.api.get("/api/files");
        if (!this._el) return;
        this._files = (res && Array.isArray(res.files)) ? res.files : [];
        this._cloud = (res && res.cloud && typeof res.cloud === "object") ? res.cloud : null;
        this._demo = !!(res && res.demo);
        this._loaded = true;
        this._renderAll();
        this._handleDeepLink();
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Dateibibliothek konnte nicht geladen werden.");
        if (!this._loaded) {
          this._renderError(msg);
        } else if (!silent && this._ctx) {
          this._ctx.toast(msg);
        }
      } finally {
        this._loading = false;
        if (this._queuedLoad && this._el) {
          this._queuedLoad = false;
          this._load(true);
        }
      }
    },

    _renderError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#lib-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Dateibibliothek nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-lib="retry">Erneut versuchen</button></div>';
      }
      ["lib-local", "lib-cloud"].forEach(function (id) {
        var box = this._el.querySelector("#" + id);
        if (box) box.innerHTML = "";
      });
      var count = this._el.querySelector("#lib-local-count");
      if (count) count.textContent = "";
    },

    /* ------------------------------------------------------------- Rendern */
    _renderAll: function () {
      if (!this._el) return;
      this._renderAlert();
      this._renderLocal();
      this._renderCloud();
    },

    _renderAlert: function () {
      var box = this._el.querySelector("#lib-alert");
      if (!box) return;
      if (this._demo) {
        box.innerHTML = '<div class="alert warn" role="status"><b>Demo-Modus.</b> ' +
          'Lokale Dateien werden gespeichert und analysiert; es wird nichts an einen Drucker oder an die Cloud gesendet. ' +
          'Die Cloud-Bibliothek ist im Demo-Modus nicht verfügbar.</div>';
      } else {
        box.innerHTML = "";
      }
    },

    _fileCard: function (f) {
      var self = this;
      var fmt = this._ctx.fmt;
      var a = f.analysis || null;
      var materials = materialsFromAnalysis(a);
      var metaBits = [];
      metaBits.push("Größe: " + fmtBytes(fmt, f.size_bytes));
      metaBits.push("Hochgeladen: " + fmt.dateTime(f.uploaded_at));
      if (f.cloud_file_id != null) metaBits.push("Cloud-ID: " + f.cloud_file_id);

      var summaryBits = [];
      if (a) {
        summaryBits.push("Material: " + (materials.length ? materials.join(", ") : "unbekannt"));
        if (a.filament_used_g != null) summaryBits.push(gramsText(a.filament_used_g, fmt));
        else if (a.filament_used_mm != null) summaryBits.push(mmText(a.filament_used_mm, fmt));
        summaryBits.push("Druckzeit: " + minutesText(a.estimated_time_min, fmt));
        if (a.layer_count != null) summaryBits.push("Schichten: " + fmt.int(a.layer_count));
        if (a.nozzle_temp_c != null || a.bed_temp_c != null) {
          summaryBits.push("Düse " + (a.nozzle_temp_c != null ? fmt.temp(a.nozzle_temp_c) : "unbekannt") +
            " · Bett " + (a.bed_temp_c != null ? fmt.temp(a.bed_temp_c) : "unbekannt"));
        }
        if (a.dimensions_mm != null) summaryBits.push("Maße: " + dimsText(a.dimensions_mm, fmt));
      }

      var warnHtml = "";
      if (a && Array.isArray(a.warnings) && a.warnings.length) {
        warnHtml = '<div class="lib-warn-box"><span class="lib-label">Hinweise der Analyse</span><ul class="lib-warn-list">' +
          a.warnings.map(function (w) { return "<li>" + esc(w) + "</li>"; }).join("") + "</ul></div>";
      }

      var errHtml = "";
      if (f.analysis_error) {
        errHtml = '<p class="lib-err-text">Analyse fehlgeschlagen: ' + esc(f.analysis_error) + ' Bei Bedarf „Neu analysieren“ wählen.</p>';
      } else if (!a) {
        errHtml = '<p class="lib-dim">Noch nicht analysiert.</p>';
      }

      var notesHtml = "";
      if (f.notes) {
        notesHtml = '<p class="lib-note-box"><span class="lib-label">Notiz</span><span class="lib-note-text">' + esc(f.notes) + '</span></p>';
      }
      var starLabel = f.favorite ? "Favorit entfernen" : "Als Favorit markieren";
      var noAnalysis = !a;
      var cloudDisabled = this._demo || (this._cloud && this._cloud.state === "unavailable" && this._cloud.message === "Cloud nicht verfügbar.");
      var cloudTitle = this._demo ? "Im Demo-Modus nicht verfügbar." : (cloudDisabled ? "Cloud nicht verfügbar." : "");

      return '<article class="lib-file-card">' +
        '<div class="lib-thumb">' +
          (f.preview_url
            ? '<img src="' + esc(f.preview_url) + '" alt="Vorschau von ' + esc(f.filename) + '" loading="lazy" data-lib-preview>'
            : '<span class="lib-thumb-none">Keine Vorschau</span>') +
        '</div>' +
        '<div class="lib-file-main">' +
          '<div class="lib-file-head">' +
            '<button class="lib-star' + (f.favorite ? " on" : "") + '" type="button" data-lib="fav" data-id="' + f.id + '" aria-pressed="' + (f.favorite ? "true" : "false") + '" aria-label="' + starLabel + '" title="' + starLabel + '">' + (f.favorite ? "★" : "☆") + '</button>' +
            '<b class="lib-file-name">' + esc(f.filename) + '</b>' +
            (f.favorite ? '<span class="status-pill hot">Favorit</span>' : "") +
            (f.cloud_file_id != null ? '<span class="status-pill ok">In Cloud</span>' : "") +
          '</div>' +
          '<div class="lib-meta">' + metaBits.map(function (m) { return "<span>" + esc(m) + "</span>"; }).join("") + '</div>' +
          (summaryBits.length ? '<p class="lib-summary">' + esc(summaryBits.join(" · ")) + '</p>' : "") +
          warnHtml + errHtml + notesHtml +
          '<div class="btn-row lib-actions">' +
            '<button class="btn small" type="button" data-lib="details" data-id="' + f.id + '">Details</button>' +
            '<button class="btn small" type="button" data-lib="analyze" data-id="' + f.id + '">Neu analysieren</button>' +
            '<button class="btn small" type="button" data-lib="note" data-id="' + f.id + '">' + (f.notes ? "Notiz bearbeiten" : "Notiz") + '</button>' +
            '<button class="btn small" type="button" data-lib="rename" data-id="' + f.id + '">Umbenennen</button>' +
            '<button class="btn small" type="button" data-lib="qr" data-id="' + f.id + '">QR</button>' +
            '<button class="btn small primary" type="button" data-lib="queue" data-id="' + f.id + '"' +
              (noAnalysis ? ' disabled title="Datei ist noch nicht analysiert."' : "") + '>In Warteschlange</button>' +
            '<button class="btn small" type="button" data-lib="cloud-upload" data-id="' + f.id + '"' +
              (cloudDisabled ? ' disabled title="' + esc(cloudTitle) + '"' : "") + '>In Cloud hochladen</button>' +
            '<button class="btn small danger" type="button" data-lib="delete" data-id="' + f.id + '">Löschen</button>' +
          '</div>' +
        '</div>' +
      '</article>';
    },

    _renderLocal: function () {
      if (!this._el) return;
      var self = this;
      var box = this._el.querySelector("#lib-local");
      var count = this._el.querySelector("#lib-local-count");
      if (!box) return;
      if (count) {
        count.textContent = this._files.length
          ? this._files.length + (this._files.length === 1 ? " Datei" : " Dateien")
          : "";
      }
      if (!this._files.length) {
        box.innerHTML = '<p class="na-text">Noch keine lokalen Dateien. Lade eine .gcode-Datei hoch, um sie zu analysieren und in die Warteschlange zu legen.</p>';
        return;
      }
      box.innerHTML = '<div class="lib-file-list">' +
        this._files.map(function (f) { return self._fileCard(f); }).join("") +
        '</div>';
    },

    _cloudCard: function (cf) {
      var fmt = this._ctx.fmt;
      var name = cf.name || "Unbenannt";
      var thumb = safeHttps(cf.thumbnail);
      var bits = [];
      bits.push("Größe: " + (cf.size_mb != null ? fmt.num(cf.size_mb, 2) + " MB" : "unbekannt"));
      bits.push("Material: " + (cf.material || "unbekannt"));
      bits.push("Druckzeit: " + (cf.estimated_seconds != null ? minutesText(cf.estimated_seconds / 60, fmt) : "unbekannt"));
      bits.push("Filament: " + (cf.filament_mm != null ? fmt.num(cf.filament_mm, 1) + " mm" : "unbekannt"));
      bits.push("Maße: " + dimsText(cf.dimensions, fmt));
      var noGcode = cf.gcode_id === null || cf.gcode_id === undefined;
      return '<article class="lib-file-card">' +
        '<div class="lib-thumb">' +
          (thumb
            ? '<img src="' + esc(thumb) + '" alt="Vorschau von ' + esc(name) + '" loading="lazy" referrerpolicy="no-referrer" data-lib-preview>'
            : '<span class="lib-thumb-none">Keine Vorschau</span>') +
        '</div>' +
        '<div class="lib-file-main">' +
          '<div class="lib-file-head">' +
            '<b class="lib-file-name">' + esc(name) + '</b>' +
            '<span class="status-pill muted">Cloud</span>' +
          '</div>' +
          '<div class="lib-meta">' + bits.map(function (b) { return "<span>" + esc(b) + "</span>"; }).join("") + '</div>' +
          (noGcode ? '<p class="lib-err-text">Diese Cloud-Datei hat keine Gcode-ID und kann nicht als Auftrag gestartet werden.</p>' : "") +
          '<div class="btn-row lib-actions">' +
            '<button class="btn small primary" type="button" data-lib="queue-cloud" data-cloud-id="' + esc(cf.cloud_file_id) + '"' +
              (noGcode ? ' disabled title="Cloud-Datei hat keine Gcode-ID."' : "") + '>In Warteschlange</button>' +
            '<button class="btn small danger" type="button" data-lib="cloud-delete" data-cloud-id="' + esc(cf.cloud_file_id) + '" data-name="' + esc(name) + '">Löschen</button>' +
          '</div>' +
        '</div>' +
      '</article>';
    },

    _renderCloud: function () {
      if (!this._el) return;
      var self = this;
      var box = this._el.querySelector("#lib-cloud");
      if (!box) return;
      var refreshBtn = this._el.querySelector("#lib-cloud-refresh");
      if (refreshBtn) {
        refreshBtn.disabled = this._demo || this._cloudBusy;
        if (this._demo) refreshBtn.title = "Im Demo-Modus nicht verfügbar.";
        else refreshBtn.removeAttribute("title");
      }
      if (this._demo) {
        box.innerHTML = '<div class="alert warn"><b>Demo-Modus: Keine Cloud-Bibliothek.</b> ' +
          'Cloud-Dateien, Cloud-Upload und Löschen stehen nur mit einer echten Anycubic-Cloud-Verbindung zur Verfügung. ' +
          'Es werden keine Cloud-Dateien erfunden.</div>';
        return;
      }
      var c = this._cloud;
      if (!c) {
        box.innerHTML = '<div class="alert"><b>Cloud-Bibliothek nicht verfügbar.</b> Keine Cloud-Daten vorhanden.</div>';
        return;
      }
      if (!c.available) {
        box.innerHTML = '<div class="alert warn"><b>Cloud-Bibliothek nicht verfügbar.</b> ' +
          esc(c.message || "Cloud nicht verfügbar.") +
          ' <span class="hint">Ohne Verbindung zur Anycubic Cloud werden keine Cloud-Dateien angezeigt.</span></div>';
        return;
      }
      var files = Array.isArray(c.files) ? c.files : [];
      var head = '<div class="lib-cloud-meta"><span class="hint">Stand: ' +
        esc(c.fetched_at ? this._ctx.fmt.dateTime(c.fetched_at) : "unbekannt") + ' · ' +
        files.length + (files.length === 1 ? " Datei" : " Dateien") + '</span></div>';
      if (!files.length) {
        box.innerHTML = head + '<p class="na-text">Keine Cloud-Dateien gefunden.</p>';
        return;
      }
      box.innerHTML = head + '<div class="lib-file-list">' +
        files.map(function (cf) { return self._cloudCard(cf); }).join("") +
        '</div>';
    },

    /* ----------------------------------------------------------- Ereignisse */
    _handleMediaError: function (ev) {
      var t = ev.target;
      if (!t || t.tagName !== "IMG" || !t.hasAttribute || !t.hasAttribute("data-lib-preview")) return;
      var ph = document.createElement("span");
      ph.className = "lib-thumb-none";
      ph.textContent = "Keine Vorschau";
      if (t.parentNode) t.parentNode.replaceChild(ph, t);
    },

    _handleChange: function (ev) {
      var t = ev.target;
      if (t && t.id === "lib-file") {
        var status = this._el.querySelector("#lib-upload-status");
        if (status) {
          var f = t.files && t.files[0] ? t.files[0] : null;
          status.textContent = f ? (f.name + " · " + fmtBytes(this._ctx.fmt, f.size)) : "";
        }
      }
    },

    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-lib]") : null;
      if (!t || !this._el || !this._el.contains(t) || t.disabled) return;
      var act = t.getAttribute("data-lib");
      if (act === "retry") { this._load(false); return; }
      if (act === "upload") { this._doUpload(); return; }
      if (act === "details") { this._openDetails(Number(t.getAttribute("data-id"))); return; }
      if (act === "analyze") { this._doAnalyze(Number(t.getAttribute("data-id"))); return; }
      if (act === "cloud-upload") { this._doCloudUpload(t, Number(t.getAttribute("data-id"))); return; }
      if (act === "fav") { this._doFavorite(Number(t.getAttribute("data-id"))); return; }
      if (act === "note") { this._openNote(Number(t.getAttribute("data-id"))); return; }
      if (act === "rename") { this._openRename(Number(t.getAttribute("data-id"))); return; }
      if (act === "qr") { this._openQr(Number(t.getAttribute("data-id"))); return; }
      if (act === "delete") { this._openDelete(Number(t.getAttribute("data-id"))); return; }
      if (act === "queue") { location.hash = "#/queue?add=local:" + Number(t.getAttribute("data-id")); return; }
      if (act === "queue-cloud") { location.hash = "#/queue?add=cloud:" + Number(t.getAttribute("data-cloud-id")); return; }
      if (act === "cloud-refresh") { this._doCloudRefresh(t); return; }
      if (act === "cloud-delete") { this._openCloudDelete(Number(t.getAttribute("data-cloud-id")), t.getAttribute("data-name") || ""); return; }
    },

    /* ---------------------------------------------------------- Aktionen */
    _doUpload: async function () {
      var self = this;
      if (this._busy || this._uploading || !this._el) return;
      var input = this._el.querySelector("#lib-file");
      var btn = this._el.querySelector("#lib-upload-btn");
      var status = this._el.querySelector("#lib-upload-status");
      var file = input && input.files && input.files[0] ? input.files[0] : null;
      if (!file) {
        this._ctx.toast("Bitte zuerst eine .gcode-Datei wählen.");
        return;
      }
      if (!/\.gcode$/i.test(file.name)) {
        this._ctx.toast("Nur .gcode-Dateien werden unterstützt.");
        return;
      }
      if (file.size > MAX_UPLOAD) {
        this._ctx.toast("Datei ist zu groß (maximal 100 MB).");
        return;
      }
      this._uploading = true;
      this._busy = true;
      if (btn) btn.disabled = true;
      if (status) status.textContent = "Wird hochgeladen …";
      try {
        var res;
        try {
          res = await fetch("/api/files/upload?filename=" + encodeURIComponent(file.name), {
            method: "POST", body: file, credentials: "same-origin", headers: { "X-Kobra-Request": "1" }
          });
        } catch (e) {
          throw new Error("Server nicht erreichbar.");
        }
        if (res.status === 401) {
          try { window.dispatchEvent(new CustomEvent("kobra:unauthorized")); } catch (e3) { /* egal */ }
        }
        var text = await res.text();
        var data = null;
        if (text) { try { data = JSON.parse(text); } catch (e2) { data = null; } }
        if (!res.ok) {
          var detail = data && typeof data.detail === "string" && data.detail.trim() ? data.detail : "Upload fehlgeschlagen (" + res.status + ").";
          throw new Error(detail);
        }
        if (!this._el) return;
        if (data && data.duplicate) this._ctx.toast("Datei ist bereits vorhanden.");
        else this._ctx.toast("Datei gespeichert.");
        if (input) input.value = "";
        if (status) status.textContent = "";
        await this._load(true);
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Upload fehlgeschlagen."));
        if (status) status.textContent = "";
      } finally {
        this._uploading = false;
        this._busy = false;
        if (this._el) {
          var b = this._el.querySelector("#lib-upload-btn");
          if (b) b.disabled = false;
        }
      }
    },

    _doAnalyze: async function (id) {
      var self = this;
      if (this._busy || !this._el) return;
      this._busy = true;
      try {
        await this._ctx.api.post("/api/files/" + id + "/analyze");
        if (!this._el) return;
        this._ctx.toast("Analyse aktualisiert.");
        await this._load(true);
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Analyse fehlgeschlagen."));
      } finally {
        this._busy = false;
      }
    },

    _doCloudUpload: async function (btn, id) {
      if (this._busy || !this._el) return;
      this._busy = true;
      if (btn) btn.disabled = true;
      try {
        var f = await this._ctx.api.post("/api/files/" + id + "/cloud-upload");
        if (!this._el) return;
        var cid = f && f.cloud_file_id != null ? f.cloud_file_id : null;
        this._ctx.toast(cid != null ? ("In Cloud hochgeladen (ID " + cid + ").") : "In Cloud hochgeladen.");
        await this._load(true);
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Cloud-Upload fehlgeschlagen."));
        if (btn && this._el) btn.disabled = false;
      } finally {
        this._busy = false;
      }
    },

    _doCloudRefresh: async function (btn) {
      var self = this;
      if (this._cloudBusy || !this._el) return;
      this._cloudBusy = true;
      var oldText = btn ? btn.textContent : "";
      if (btn) { btn.disabled = true; btn.textContent = "Lädt …"; }
      try {
        var res = await this._ctx.api.get("/api/files/cloud?refresh=1");
        if (!this._el) return;
        if (res && typeof res === "object") this._cloud = res;
        if (res && res.available) this._ctx.toast("Cloud-Bibliothek aktualisiert.");
        else this._ctx.toast((res && res.message) ? res.message : "Cloud-Bibliothek nicht verfügbar.");
        this._renderCloud();
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Cloud-Bibliothek konnte nicht geladen werden."));
      } finally {
        this._cloudBusy = false;
        if (btn) {
          btn.textContent = oldText || "Aktualisieren";
          btn.disabled = this._demo || !this._el;
        }
      }
    },

    _findFile: function (id) {
      for (var i = 0; i < this._files.length; i++) {
        if (Number(this._files[i].id) === Number(id)) return this._files[i];
      }
      return null;
    },

    _readFileParam: function () {
      var h = location.hash || "";
      var idx = h.indexOf("?");
      if (idx === -1) return null;
      var m = /(?:^|&)file=(\d+)/.exec(h.slice(idx + 1));
      return m ? Number(m[1]) : null;
    },

    _handleDeepLink: function () {
      if (this._pendingFile == null || !this._el || !this._loaded) return;
      var id = this._pendingFile;
      this._pendingFile = null;
      try {
        history.replaceState(null, "", location.pathname + location.search + "#/files");
      } catch (e) { /* egal */ }
      if (!this._findFile(id)) {
        if (this._ctx) this._ctx.toast("Datei nicht gefunden.");
        return;
      }
      this._openDetails(id);
    },

    _doFavorite: async function (id) {
      if (this._busy || !this._el) return;
      var file = this._findFile(id);
      if (!file) return;
      var target = !file.favorite;
      this._busy = true;
      try {
        await this._ctx.api.put("/api/files/" + Number(id), { favorite: target });
        if (!this._el) return;
        this._ctx.toast(target ? "Als Favorit markiert." : "Favorit entfernt.");
        await this._load(true);
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Favorit konnte nicht geändert werden."));
      } finally {
        this._busy = false;
      }
    },

    /* --------------------------------------------------------------- Dialog */
    _openDelete: function (id) {
      var self = this;
      var file = this._findFile(id);
      if (!file) return;
      this._modal({
        title: "Datei löschen?",
        bodyHtml: '<p>Die Datei <b>' + esc(file.filename) + '</b> wird lokal gelöscht. Das lässt sich nicht rückgängig machen.</p>' +
          '<p class="hint">Wenn die Datei noch in der Warteschlange liegt, lehnt der Server das Löschen ab.</p>',
        okLabel: "Löschen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.del("/api/files/" + file.id);
          if (!self._el) return true;
          self._ctx.toast((res && res.message) ? res.message : "Datei gelöscht.");
          await self._load(true);
          return true;
        }
      });
    },

    _openCloudDelete: function (cloudId, name) {
      var self = this;
      if (!cloudId && cloudId !== 0) return;
      this._modal({
        title: "Cloud-Datei löschen?",
        bodyHtml: '<p>Die Cloud-Datei <b>' + esc(name || ("ID " + cloudId)) + '</b> wird aus der Anycubic Cloud gelöscht.</p>' +
          '<p class="hint">Lokale Dateien bleiben unberührt. Das Löschen in der Cloud lässt sich nicht rückgängig machen.</p>',
        okLabel: "Löschen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.del("/api/files/cloud/" + encodeURIComponent(String(cloudId)));
          if (!self._el) return true;
          self._ctx.toast((res && res.message) ? res.message : "Cloud-Datei gelöscht.");
          await self._load(true);
          return true;
        }
      });
    },

    _kv: function (label, valueHtml) {
      return '<div class="kv"><span>' + esc(label) + '</span><b>' + valueHtml + '</b></div>';
    },

    _detailsHtml: function (f) {
      var fmt = this._ctx.fmt;
      var a = f.analysis || null;
      var rows = [];
      rows.push(this._kv("Dateiname", esc(f.filename)));
      rows.push(this._kv("Größe", esc(fmtBytes(fmt, f.size_bytes))));
      rows.push(this._kv("Hochgeladen", esc(fmt.dateTime(f.uploaded_at))));
      rows.push(this._kv("Zuletzt geändert", esc(fmt.dateTime(f.updated_at))));
      rows.push(this._kv("Favorit", f.favorite ? "ja" : "nein"));
      if (f.notes) rows.push(this._kv("Notiz", esc(f.notes)));
      rows.push(this._kv("SHA-256", '<span class="lib-sha">' + esc(f.sha256 || "unbekannt") + '</span>'));
      rows.push(this._kv("Cloud-ID", f.cloud_file_id != null ? esc(String(f.cloud_file_id)) : "nicht hochgeladen"));
      if (f.analysis_error) {
        rows.push(this._kv("Analysefehler", '<span class="lib-err-text">' + esc(f.analysis_error) + '</span>'));
      }
      var html = '<div class="lib-kv-grid">' + rows.join("") + '</div>';
      if (!a) {
        html += '<p class="na-text">Keine Analysedaten vorhanden. Mit „Neu analysieren“ erneut versuchen.</p>';
        return html;
      }
      var mats = materialsFromAnalysis(a);
      var ar = [];
      ar.push(this._kv("Slicer", esc(a.slicer || "unbekannt")));
      ar.push(this._kv("Materialien", esc(mats.length ? mats.join(", ") : "unbekannt")));
      ar.push(this._kv("Filament gesamt", esc(gramsText(a.filament_used_g, fmt))));
      ar.push(this._kv("Länge gesamt", esc(mmText(a.filament_used_mm, fmt))));
      ar.push(this._kv("Volumen", a.filament_used_cm3 != null ? esc(fmt.num(a.filament_used_cm3, 2) + " cm³") : "unbekannt"));
      ar.push(this._kv("Düse / Bett", esc((a.nozzle_temp_c != null ? fmt.temp(a.nozzle_temp_c) : "unbekannt") + " / " + (a.bed_temp_c != null ? fmt.temp(a.bed_temp_c) : "unbekannt"))));
      ar.push(this._kv("Schichthöhe", a.layer_height_mm != null ? esc(fmt.num(a.layer_height_mm, 2) + " mm") : "unbekannt"));
      ar.push(this._kv("Schichten", a.layer_count != null ? esc(fmt.int(a.layer_count)) : "unbekannt"));
      ar.push(this._kv("Druckzeit", esc(minutesText(a.estimated_time_min, fmt))));
      ar.push(this._kv("Maße", esc(dimsText(a.dimensions_mm, fmt))));
      ar.push(this._kv("Vorschau", (a.has_preview || f.has_preview) ? "vorhanden" : "keine"));
      if (a.source) {
        ar.push(this._kv("Scan", esc(fmt.int(a.source.scanned_lines || 0) + " Zeilen" + (a.source.truncated ? " (gekürzt)" : ""))));
      }
      html += '<div class="lib-section-title">Analyse</div><div class="lib-kv-grid">' + ar.join("") + '</div>';

      if (Array.isArray(a.filament_by_type) && a.filament_by_type.length) {
        html += '<div class="lib-section-title">Filament pro Material</div><ul class="lib-list">';
        a.filament_by_type.forEach(function (e) {
          var bits = [e.material || "Material unbekannt"];
          bits.push(e.grams != null ? gramsText(e.grams, fmt) : "Menge unbekannt");
          if (e.mm != null) bits.push(mmText(e.mm, fmt));
          html += "<li>" + esc(bits.join(" · ")) + "</li>";
        });
        html += "</ul>";
      }
      if (Array.isArray(a.paint_infos) && a.paint_infos.length) {
        html += '<div class="lib-section-title">Farbbereiche (paint_info)</div><ul class="lib-list">';
        a.paint_infos.forEach(function (p) {
          var bits = ["Farbe " + (p.paint_index != null ? p.paint_index : "?")];
          bits.push(p.material_type || "Material unbekannt");
          bits.push(p.filament_used != null ? gramsText(p.filament_used, fmt) : "Menge unbekannt");
          if (p.paint_color) bits.push(String(p.paint_color));
          html += "<li>" + esc(bits.join(" · ")) + "</li>";
        });
        html += "</ul>";
      }
      var reqs = Array.isArray(f.requirements) ? f.requirements : [];
      html += '<div class="lib-section-title">Materialbedarf für die Warteschlange</div>';
      if (!reqs.length) {
        html += '<p class="na-text">Keine Anforderungen erkannt – die Datei kann ohne Slot-Zuordnung eingereiht werden, sofern der Slicer keine Materialangaben liefert.</p>';
      } else {
        html += '<ul class="lib-list">';
        reqs.forEach(function (r, i) {
          var bits = [];
          if (r.paint_index != null) bits.push("Farbe " + r.paint_index);
          else if (reqs.length > 1) bits.push("Material " + (i + 1));
          bits.push(r.material || "Material unbekannt");
          if (r.grams != null) bits.push(gramsText(r.grams, fmt));
          else if (r.mm != null) bits.push(mmText(r.mm, fmt));
          else bits.push("Menge unbekannt");
          html += "<li>" + esc(bits.join(" · ")) + "</li>";
        });
        html += "</ul>";
      }
      if (Array.isArray(a.warnings) && a.warnings.length) {
        html += '<div class="lib-section-title">Hinweise der Analyse</div><ul class="lib-warn-list lib-warn-box">';
        a.warnings.forEach(function (w) { html += "<li>" + esc(w) + "</li>"; });
        html += "</ul>";
      }
      return html;
    },

    _openNote: function (id) {
      var self = this;
      var file = this._findFile(id);
      if (!file) { if (this._ctx) this._ctx.toast("Datei nicht gefunden."); return; }
      this._modal({
        title: "Notiz – " + file.filename,
        bodyHtml: '<label class="lib-field" for="lib-note-input"><span>Notiz (leer = keine Notiz)</span>' +
          '<textarea id="lib-note-input" rows="5" maxlength="2000" placeholder="z. B. Ersatzteil, Einstellung, Besonderheit">' + esc(file.notes || "") + '</textarea></label>' +
          '<p class="hint" style="margin-top:8px">Maximal 2000 Zeichen. Die Notiz wird nur lokal in der Bibliothek gespeichert.</p>',
        okLabel: "Speichern",
        focusSelector: "#lib-note-input",
        onOk: async function (box) {
          var ta = box.querySelector("#lib-note-input");
          var value = ta ? ta.value.trim() : "";
          await self._ctx.api.put("/api/files/" + Number(file.id), { notes: value ? value : null });
          if (!self._el) return true;
          self._ctx.toast("Notiz gespeichert.");
          await self._load(true);
          return true;
        }
      });
    },

    _openRename: function (id) {
      var self = this;
      var file = this._findFile(id);
      if (!file) { if (this._ctx) this._ctx.toast("Datei nicht gefunden."); return; }
      this._modal({
        title: "Datei umbenennen",
        bodyHtml: '<label class="lib-field" for="lib-rename-input"><span>Dateiname</span>' +
          '<input type="text" id="lib-rename-input" maxlength="200" autocomplete="off" value="' + esc(file.filename) + '"></label>' +
          '<p class="hint" style="margin-top:8px">Nur der Anzeigename in der Bibliothek und in wartenden Aufträgen ändert sich. Die Endung muss .gcode bleiben; die gespeicherte Datei bleibt unverändert.</p>',
        okLabel: "Umbenennen",
        focusSelector: "#lib-rename-input",
        onOk: async function (box) {
          var input = box.querySelector("#lib-rename-input");
          var name = input ? input.value.trim() : "";
          if (!name) throw new Error("Dateiname fehlt.");
          if (!/\.gcode$/i.test(name)) throw new Error("Nur .gcode-Dateien werden unterstützt.");
          if (name.length > 200) throw new Error("Dateiname ist zu lang (maximal 200 Zeichen).");
          await self._ctx.api.put("/api/files/" + Number(file.id), { filename: name });
          if (!self._el) return true;
          self._ctx.toast("Datei umbenannt.");
          await self._load(true);
          return true;
        }
      });
    },

    _openQr: function (id) {
      var file = this._findFile(id);
      if (!file) { if (this._ctx) this._ctx.toast("Datei nicht gefunden."); return; }
      var fid = Number(file.id);
      var link = location.origin + "/#/files?file=" + fid;
      this._modal({
        title: "QR-Code – " + file.filename,
        bodyHtml: '<div class="lib-qr-wrap"><img class="lib-qr-img" src="/api/files/' + fid + '/qr.svg" alt="QR-Code für ' + esc(file.filename) + '"></div>' +
          '<p class="lib-qr-link"><code>' + esc(link) + '</code></p>' +
          '<div class="btn-row" style="margin-top:10px"><a class="btn small" href="/api/files/' + fid + '/qr.png" download="qr-datei-' + fid + '.png">PNG herunterladen</a></div>' +
          '<p class="hint" style="margin-top:8px">Scannen öffnet die Datei-Details in diesem Control Center. Der Link zeigt auf die aktuell verwendete Adresse dieser Seite.</p>',
        cancelLabel: "Schließen",
        okLabel: null
      });
    },

    _openDetails: function (id) {
      var file = this._findFile(id);
      if (!file) {
        if (this._ctx) this._ctx.toast("Datei nicht gefunden.");
        return;
      }
      this._modal({
        title: "Datei-Details",
        wide: true,
        bodyHtml: this._detailsHtml(file),
        cancelLabel: "Schließen",
        okLabel: null
      });
    },

    _modal: function (opts) {
      var self = this;
      this._closeModal();
      var m = document.createElement("div");
      m.className = "lib-modal";
      m.innerHTML =
        '<div class="lib-modal-back" data-lib-cancel></div>' +
        '<div class="lib-modal-box' + (opts.wide ? " wide" : "") + '" role="dialog" aria-modal="true" aria-labelledby="lib-modal-title">' +
          '<div class="lib-modal-head"><h3 id="lib-modal-title">' + esc(opts.title || "Datei") + '</h3>' +
            '<button class="btn ghost small" type="button" data-lib-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="lib-modal-body">' + (opts.bodyHtml || "") + '<p class="lib-form-error" id="lib-form-err" role="alert" hidden></p></div>' +
          '<div class="lib-modal-actions"></div>' +
        '</div>';
      var box = m.querySelector(".lib-modal-box");
      var actions = m.querySelector(".lib-modal-actions");
      var okBtn = null;

      function close() {
        if (self._modalEl === m) self._closeModal();
        else if (m.parentNode) m.parentNode.removeChild(m);
        if (self._lastFocus && self._lastFocus.focus) {
          try { self._lastFocus.focus(); } catch (e) { /* egal */ }
        }
      }
      var cancelLabel = opts.cancelLabel === undefined ? "Abbrechen" : opts.cancelLabel;
      if (cancelLabel !== null) {
        var cb = document.createElement("button");
        cb.type = "button";
        cb.className = "btn";
        cb.textContent = cancelLabel;
        cb.addEventListener("click", close);
        actions.appendChild(cb);
      }
      if (opts.okLabel) {
        okBtn = document.createElement("button");
        okBtn.type = "button";
        okBtn.className = "btn " + (opts.danger ? "danger" : "primary");
        okBtn.textContent = opts.okLabel;
        okBtn.addEventListener("click", async function () {
          if (!opts.onOk || okBtn.disabled) return;
          okBtn.disabled = true;
          var errBox = box.querySelector("#lib-form-err");
          if (errBox) { errBox.hidden = true; errBox.textContent = ""; }
          try {
            var res = await opts.onOk(box, close);
            if (res !== false) close();
          } catch (err) {
            var msg = errMsg(err, "Aktion fehlgeschlagen.");
            if (errBox) {
              errBox.textContent = msg;
              errBox.hidden = false;
            } else if (self._ctx) {
              self._ctx.toast(msg);
            }
          } finally {
            okBtn.disabled = false;
          }
        });
        actions.appendChild(okBtn);
      }
      m.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-lib-cancel]") : null;
        if (t) close();
      });
      this._modalKey = function (ev) {
        if (ev.key === "Escape") { ev.preventDefault(); close(); }
      };
      document.addEventListener("keydown", this._modalKey);
      this._lastFocus = document.activeElement;
      document.getElementById("lib-modal-root").appendChild(m);
      this._modalEl = m;
      if (typeof opts.onOpen === "function") {
        try { opts.onOpen(box, close); } catch (e) { /* egal */ }
      }
      try {
        var focusEl = opts.focusSelector ? box.querySelector(opts.focusSelector) : null;
        if (focusEl) {
          focusEl.focus();
        } else if (cancelLabel !== null) {
          var firstBtn = actions.querySelector("button");
          if (firstBtn) firstBtn.focus();
        }
      } catch (e) { /* egal */ }
      return { box: box, close: close, okBtn: okBtn };
    },

    _closeModal: function () {
      if (this._modalKey) {
        document.removeEventListener("keydown", this._modalKey);
        this._modalKey = null;
      }
      if (this._modalEl && this._modalEl.parentNode) this._modalEl.parentNode.removeChild(this._modalEl);
      this._modalEl = null;
    }
  };

  KOBRA.registerView(view);
})();
