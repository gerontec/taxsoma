# taxsoma – fertige Programme

## Windows 10/11 (64 Bit)

**Download:** [neueste Version von taxsoma für Windows](https://github.com/gerontec/taxsoma/releases/latest)
(Datei `taxsoma-<version>-windows-x64.zip` unter „Assets“)

1. Die zip-Datei an einen festen Ort entpacken, z. B. `Dokumente\taxsoma`. Python oder andere
   Programme sind nicht nötig.
2. `taxsoma.exe` starten. Windows warnt bei unsignierten Programmen: „Weitere Informationen“ →
   „Trotzdem ausführen“.
3. Datenschutzhinweise der Finanzverwaltung bestätigen, dann unter „Einstellungen“ die
   ELSTER-Zertifikatsdatei (.pfx) wählen und das Kennwort eingeben.

Zertifikat und Kennwort bleiben auf Ihrem Rechner: taxsoma signiert lokal und sendet direkt an
ELSTER.

### Mit einem KI-Assistenten (MCP)

Ein Agent wie Claude Desktop kann über `taxsoma.exe --mcp` prüfen, rechnen und Erklärungen
vorbereiten. Er bekommt nie Ihr Kennwort und kann nicht selbst senden: Sendungen bestätigen Sie
im taxsoma-Fenster. Eintrag für die MCP-Konfiguration (Pfad anpassen):

```json
{
  "mcpServers": {
    "taxsoma": { "command": "C:\\Users\\<Name>\\Documents\\taxsoma\\taxsoma.exe", "args": ["--mcp"] }
  }
}
```

## Wie die Pakete entstehen

GitHub Actions (`.github/workflows/desktop-client.yml`) baut sie aus diesem Repository: ERiC wird
dabei aus dem ELSTER-Entwicklerbereich geholt und nur als Teil von taxsoma weitergegeben (ERiC-Lizenz
§ 4). Versionen mit einer neuen ERiC erscheinen zuerst als Vorabversion („Pre-release“) und werden
nach einer Prüfung freigegeben. Die Binärdateien liegen bewusst nicht in diesem Ordner, sondern als
Anhang der Releases, damit die Git-Historie klein bleibt.

## Linux (x86_64)

Wie beim NVIDIA-Treiber eine einzige Installationsdatei, ohne root und ohne Python:

```sh
sh taxsoma-<version>-linux-x64.run      # aus den Assets der neuesten Version
taxsoma                                 # oder über das Anwendungsmenü
```

Installiert nach `~/.local/share/taxsoma` (anderer Ort: `sh taxsoma-….run -- /opt/taxsoma`).
Mitgeliefert werden Python, alle Python-Bibliotheken und ERiC; ERiC gibt es nur als gemeinsame
Bibliotheken (`.so`) und liegt deshalb neben dem Programm. Für das Fenster nutzt taxsoma GTK 3 und
WebKitGTK 4.1 des Systems (Ubuntu 22.04+, Debian 12+, Fedora, Mint; Paket `libwebkit2gtk-4.1-0`).
`taxsoma --mcp` für KI-Assistenten läuft auch ohne Fenster.

## Belegscanner für Android

Die App „taxsoma Scanner“ fotografiert Belege als PDF mit Texterkennung und schickt sie per
E-Mail an Sie selbst (Standard) oder direkt per WLAN an das geöffnete taxsoma (Reiter „Belege vom
Handy“). Kein Server dazwischen. Quellcode und Bauanleitung: [`scanner/`](../scanner/README.md);
ein fertiges APK folgt in den Releases.

macOS: aus dem Quellcode starten (`python3 client/taxsoma_client.py`, benötigt `pywebview` und ein
entpacktes ERiC).
