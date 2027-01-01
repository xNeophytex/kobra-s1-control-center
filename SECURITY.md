# Sicherheit

## Unterstützte Versionen

Sicherheitskorrekturen gibt es für die aktuelle Version (`0.1.x`).

## Sicherheitslücke melden

Bitte Sicherheitslücken **nicht** als öffentliches Issue melden.

- GitHub: Repository → *Security* → *Report a vulnerability*
  (private Meldung): <https://github.com/xNeophytex/kobra-s1-control-center/security/advisories/new>
- Hilfreich sind: betroffene Version, Betriebsart (Linux, HomeDroid, Windows), Schritte zum
  Nachstellen, Auswirkung und ggf. ein minimaler Nachweis.
- Keine echten Tokens, Passwörter, Sitzungscookies oder Daten aus `data/secrets/` mitschicken.
  Demo-Werte oder maskierte Auszüge reichen.

## Umfang

- Geprüft wird der Code in diesem Repository, insbesondere der optionale Zugriffsschutz
  (Passwort/Zugangstoken, Sitzungscookie, Login-Bremse), der Schutz gegen fremde Webseiten
  (`Origin`- und `X-Kobra-Request`-Prüfung), die Secret-Ablage unter `data/secrets/`,
  Backup/Export ohne Secrets und die Log-Maskierung.
- Keine Zuständigkeit für Fehler in Drittanbietern und Diensten (Anycubic Cloud, Telegram, SMTP,
  Browser, Betriebssystem, HomeDroid). Bitte dort melden.
- Der Zugriffsschutz ist standardmäßig aus. Das Projekt ist für das LAN gedacht; ohne HTTPS sind
  Passwort, Token und Sitzungscookie im LAN nicht verschlüsselt. Das ist in der README und in
  [app/BETRIEB.md](app/BETRIEB.md#https-hinweise) beschrieben und kein Geheimnis.
- Keine offenen Ports ins Internet; für Zugriff von außen VPN oder einen abgesicherten
  HTTPS-Reverse-Proxy verwenden.

## Ablauf

Dies ist ein Freizeitprojekt ohne feste Fristen. Meldungen werden nach Möglichkeit geprüft und
beantwortet. Bitte veröffentliche Details erst nach einer Korrektur oder nach Absprache.
