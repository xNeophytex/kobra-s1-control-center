/* KOBRA S1 Control Center – API-Client (Welle 2/3)
 * Kleiner fetch-Wrapper. Fehler werden als Error mit deutscher Meldung
 * geworfen. Keine Tokens werden hier gespeichert.
 */
(function () {
  "use strict";

  function messageFrom(data, status) {
    if (data && typeof data.detail === "string" && data.detail.trim()) {
      return data.detail;
    }
    if (data && Array.isArray(data.detail) && data.detail.length) {
      var first = data.detail[0];
      if (first && typeof first.msg === "string" && first.msg.trim()) {
        return "Ungültige Eingabe: " + first.msg;
      }
      return "Ungültige Eingabe.";
    }
    if (status === 401) {
      return "Anmeldung erforderlich.";
    }
    if (status === 404) {
      return "Der Server kennt diese Adresse nicht.";
    }
    if (status === 422) {
      return "Ungültige Eingabe.";
    }
    if (status >= 500) {
      return "Serverfehler (" + status + "). Bitte im Log nachsehen.";
    }
    return "Anfrage fehlgeschlagen (" + status + ").";
  }

  async function request(method, path, body) {
    var opts = { method: method, headers: {}, cache: "no-store", credentials: "same-origin" };
    // Schutz gegen Befehle von fremden Webseiten: eigener Header bei schreibenden Aufrufen.
    if (method !== "GET" && method !== "HEAD") {
      opts.headers["X-Kobra-Request"] = "1";
    }
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    var res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      throw new Error("Server nicht erreichbar.");
    }
    var data = null;
    var text = await res.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (e) {
        data = null;
      }
    }
    if (!res.ok) {
      if (res.status === 401 && path !== "/api/auth/login" && path !== "/api/auth/status") {
        try {
          window.dispatchEvent(new CustomEvent("kobra:unauthorized"));
        } catch (e) { /* alte Browser */ }
      }
      throw new Error(messageFrom(data, res.status));
    }
    return data;
  }

  window.KOBRA_API = {
    get: function (path) { return request("GET", path); },
    post: function (path, body) { return request("POST", path, body); },
    put: function (path, body) { return request("PUT", path, body); },
    del: function (path) { return request("DELETE", path); },
    request: request
  };
})();
