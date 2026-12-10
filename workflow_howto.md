# Workflow-Howto: taxsoma auf der Kommandozeile

Typische Abläufe mit den Skripten in [`elster_api/`](elster_api/), Schritt für Schritt. Alle
Beispiele nutzen Platzhalter (`<id>`, `<zertifikat.pfx>`, `<IdNr>` …). Persönliche Daten wie
Steuer-IDs, Steuernummern, Zertifikate und Kennwörter gehören nie in dieses Repository. Sie liegen
z. B. unter `~/steuer` (Standard für `EST_DATA_DIR`) und im Passwort-Store.

Die Skripte schreiben ihre Ausgaben mit Dateirechten 600. Wer etwas senden will, sollte zuerst mit
`--check-only` bzw. `--test` prüfen, sofern das Skript diese Option hat.

---

## 0. Einrichtung (einmalig)

1. **ERiC holen**: Im ELSTER-Entwicklerbereich `ERiC-<ver>-Linux-x86_64.jar` herunterladen,
   entpacken und `ERIC_HOME` auf das Verzeichnis mit `lib/libericapi.so` setzen.
2. **Hersteller-ID**: Ohne eigene ID (`ERIC_HERSTELLER_ID=<id>`) funktioniert nur die
   Schemaprüfung. Die öffentliche Test-ID 74931 ist seit ERiC 43 gesperrt.
3. **Zertifikat**: Die ELSTER-Zertifikatsdatei (`.pfx`) bleibt lokal. Das Kennwort holt
   `cert_pin.py` aus dem Unix-Passwort-Store (`pass show elster/<zertifikatsdatei>`). Beim ersten
   Mal wird es einmal abgefragt, lokal mit ERiC geprüft und dann gespeichert. Danach laufen die
   Skripte ohne Rückfrage, auch per Timer.

```
export ERIC_HOME=~/eric ERIC_HERSTELLER_ID=<id>
CERT=<pfad/zertifikat.pfx>
```

---

## 1. Belegabruf: eigene Bescheinigungen holen (vorausgefüllte Steuererklärung)

`vast.py` holt alles ab, was ELSTER zu einer Steuer-ID und einem Jahr hat:
Lohnsteuerbescheinigung, Rentenbezugsmitteilung, Kranken- und Pflegeversicherung, Rürup,
Riester, Lohnersatzleistungen, persönliche Daten.

```
python3 vast.py --cert $CERT --est-json ~/steuer/est2025.json [--jahr 2025] [--out ~/steuer/belege]
```

- Die Steuer-IDs stammen aus `general/person_*/idnr` der est-JSON oder werden mit `--idnr` angegeben.
- Standardmäßig werden die beiden Vorjahre abgefragt. Bescheinigungen kommen erst im Folgejahr.
- Ablage: `<out>/<jahr>/<letzte 4 Ziffern IdNr>_<belegart>_<id>.xml` und dazu `index.json`.
  Bereits vorhandene Belege werden nicht erneut geholt.
- Mit dem eigenen Zertifikat bekommt man nur die **eigenen** Belege. Für die Steuer-ID einer
  anderen Person (z. B. des Ehepartners) meldet ELSTER `080070313 keine Datenabrufberechtigung`.
  Wie man diese Berechtigung bekommt, steht in Abschnitt 2.

---

## 2. Abrufberechtigung für eine andere Person (z. B. Ehepartner)

ELSTER speichert das Recht `AbrufEBelege` je Paar aus **Datenabrufer** (Inhaber des Zertifikats)
und **Dateninhaber** (die Person, deren Belege abgerufen werden). Das Recht hängt nicht an einem
Programm, sondern an diesem Paar. Verfahren: ElsterBRM, Skript `brm.py`.

1. **Bestehende Rechte ansehen**
   ```
   python3 brm.py --cert $CERT liste
   ```
2. **Antrag stellen** mit der Steuer-ID und dem Geburtsdatum des Dateninhabers:
   ```
   python3 brm.py --cert $CERT antrag --idnr <IdNr> --geburtstag JJJJ-MM-TT [--bis 9999-12-31]
   ```
   Die Antwort enthält eine `AntragsID`, den Status `offen` und `GenehmigenBis` (etwa 3 Monate).
   Die Ausgabe sollte man aufheben, z. B. in `~/steuer/brm/`. Mit `--test` antwortet das
   ELSTER-Testsystem, und es wird kein Brief verschickt.
3. **Brief abwarten**: Der Dateninhaber bekommt per Post einen **Freischaltcode**
   (Form `XXXX-XXXX-XXXX`). Hat er ein eigenes ELSTER-Konto, kann er den Antrag stattdessen auch
   direkt in Mein ELSTER genehmigen.
4. **Freischalten** (vor `GenehmigenBis`):
   ```
   python3 brm.py --cert $CERT freischalten --antrag <AntragsID> --code <Freischaltcode>
   ```
   Bei Erfolg kommt `FreischaltenAntwort` mit `AntragsStatus: genehmigt` und `Recht: AbrufEBelege`.
5. **Prüfen**: Danach `vast.py` erneut aufrufen (oder den Timer aus Abschnitt 3 einmal von Hand
   starten). Für die zweite Steuer-ID kommen jetzt Belege statt `080070313`.
6. **Zurückziehen**, falls nötig:
   ```
   python3 brm.py --cert $CERT storno --antrag <AntragsID>
   ```

---

## 3. Automatisch: Postfach archivieren und Belege holen (systemd-Timer)

ELSTER hält Bescheiddaten im Postfach nur bis `verfuegbarbis` bereit (z. B. 180 Tage). Aufbewahren
muss man sie aber jahrelang. Deshalb archiviert `postfach.py` sie dauerhaft. Abrufe werden
dabei nicht quittiert, `PostfachBestaetigung` wird also nie gesendet.

`~/.config/systemd/user/taxsoma-belege.service`:
```ini
[Unit]
Description=taxsoma: archive the ELSTER mailbox and fetch annual certificates (VaSt)
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=%h/taxsoma/elster_api
Environment=ERIC_HERSTELLER_ID=<id>
Environment=ERIC_HOME=%h/eric
# '-': a mailbox error is logged but does not stop the Belegabruf
ExecStart=-/usr/bin/python3 %h/taxsoma/elster_api/postfach.py --batch --cert <zertifikat.pfx> --archiv %h/steuer/archiv
ExecStart=/usr/bin/python3 %h/taxsoma/elster_api/vast.py --batch --cert <zertifikat.pfx> --est-json %h/steuer/est2025.json --out %h/steuer/belege
Nice=10
```

`~/.config/systemd/user/taxsoma-belege.timer`:
```ini
[Timer]
OnCalendar=Mon *-*-* 09:00
Persistent=true
RandomizedDelaySec=30min

[Install]
WantedBy=timers.target
```

```
systemctl --user enable --now taxsoma-belege.timer
loginctl enable-linger $USER                    # also runs without a login session
systemctl --user start taxsoma-belege.service   # run once now
journalctl --user -u taxsoma-belege.service     # log
```

`--batch` fragt nie nach. Damit das klappt, muss das Kennwort im Passwort-Store liegen (Abschnitt 0).

---

## 4. Einkommensteuererklärung vorbereiten, rechnen, prüfen

1. **Vorjahr fortschreiben**: `est_prefill.py` übernimmt Stammdaten aus dem Vorjahr und markiert
   veränderliche Werte zur Prüfung. Felder, die per Belegabruf geliefert werden, bleiben leer.
   ```
   python3 est_prefill.py 2026
   ```
2. **Belege übernehmen** aus Abschnitt 1/2 in `estYYYY.json`. Selbst eingetragene Werte werden
   nie überschrieben. Abweichungen erscheinen unter `abweichungen`, nicht gebuchte Belegarten
   unter `hinweise`.
   ```
   python3 vast_import.py 2025 --dry-run
   python3 vast_import.py 2025
   ```
3. **Kapitalerträge**: Banken liefern nicht an den Belegabruf. `kap_import.py` liest daher die
   Erträgnisaufstellung der Bank (PDF) und überträgt sie in die Anlage KAP.
   ```
   python3 kap_import.py 2025 <bank.pdf> [--dry-run]
   ```
4. **Vermietung aus der Buchhaltung**: Ein DATEV-Buchungsstapel (EXTF, SKR04) wird zur Anlage V.
   ```
   python3 datev_import.py <EXTF_Buchungsstapel.csv> [--json out.json] [--check]
   ```
5. **Rechnen** und mit einer Vergleichsrechnung abgleichen, z. B. aus einem kommerziellen
   Steuerprogramm:
   ```
   python3 est_calc.py 2025 [--compare]
   ```
6. **ELSTER-XML erzeugen und mit ERiC prüfen** (immer mit Testmerker):
   ```
   python3 est_xml.py 2025 --validate
   ```

---

## 5. Mit dem Finanzamt kommunizieren

Beide Skripte nehmen Steuerpflichtige, Steuernummer und Finanzamt aus `general/*` der est-JSON.
Sie prüfen zuerst mit ERiC und senden mit `--check-only` nichts.

- **Freie Nachricht** (SonstigeNachrichten), optional mit PDF-Anhängen:
  ```
  python3 nachricht.py --est-json ~/steuer/est2025.json --cert $CERT \
          --betreff "..." --text-file brief.txt [--anhang datei.pdf=Bezeichnung] [--check-only]
  ```
- **Belege nachreichen** (Belegnachreichung): nur PDF, höchstens 20 Anhänge.
  ```
  python3 belegnachreichung.py --est-json ~/steuer/est2025.json --cert $CERT --jahr 2025 \
          --beleg rechnung.pdf=Bezeichnung [--steuerart 0030] [--text-file text.txt] [--check-only]
  ```

Gesendetes XML, die Antwort mit Transferticket und das von ERiC gedruckte PDF landen in
`~/steuer/nachrichten` bzw. `~/steuer/belegnachreichung`.

---

## 6. Weitere Erklärungen

| Erklärung | Ablauf |
|---|---|
| **Grundsteuer Bayern** (E88) | Daten der Einheiten in `DATA.json` erfassen (nie ins Repo) → `python3 gst_by_xml.py DATA.json --validate` → je wirtschaftlicher Einheit ein XML. Die Berechnung (Flächenmodell) liegt in `grundsteuer_by.py`. |
| **Anlage EÜR** + AVEÜR | `python3 euer_xml.py --vorlage > euer2025.json`, ausfüllen → `python3 euer_xml.py euer2025.json [--pdf vorschau.pdf]`. Auch mit `--echt` wird nur geprüft, nicht gesendet. |
| **Schenkungsteuer** | Steuer berechnen mit `erbst_calc.py` (Steuerklasse, Freibetrag, § 14 Zusammenrechnung) → `python3 schenkung_xml.py schenkung.json` (Testmerker, ohne `--echt`) → in taxsoma prüfen und senden. |

---

## 7. Ohne eigene Installation: Webdienst und Desktop-Client

- **Webdienst** [taxsoma.heissa.de](https://taxsoma.heissa.de/) (`public_api.py`): nur prüfen
  und rechnen, nichts wird an ELSTER übertragen und nichts gespeichert. Die API ist unter `/docs`
  beschrieben.
- **Windows-Programm**: siehe [`bin/README.md`](bin/README.md). Prüfen und Senden mit dem eigenen
  Zertifikat geschieht lokal.

## Fehlercodes, die häufig vorkommen

| Code | Bedeutung | Abhilfe |
|---|---|---|
| `080070313` | keine Datenabrufberechtigung für diese Steuer-ID | Abschnitt 2 |
| `080005232` | Testübermittlung abgelehnt (z. B. Testpersonen im BRM) | ohne `--test` bzw. mit echten Daten |
| `610001019` | Version der Datenart wird von diesem ERiC für Echtfälle nicht mehr angenommen | ERiC aktualisieren (`nachricht.py` wählt die Version automatisch) |
