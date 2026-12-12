# taxsoma

Steuerdaten prüfen, rechnen und an ELSTER senden: **auf dem eigenen Rechner**, kostenlos und
quelloffen (MIT). Zertifikatsdatei (.pfx) und Kennwort verlassen den Rechner nie.

| | |
|---|---|
| **Windows-Programm** | [Download der neuesten Version](https://github.com/gerontec/taxsoma/releases/latest) · Anleitung in [`bin/`](bin/README.md) |
| **Webdienst** (nur prüfen und rechnen) | [taxsoma.heissa.de](https://taxsoma.heissa.de/) · API: [Swagger](https://taxsoma.heissa.de/docs) |
| **KI-Assistent** | `taxsoma --mcp`: ein Agent (z. B. Claude Desktop) prüft und bereitet vor, gesendet wird erst nach Ihrer Bestätigung |
| **Quellcode** | Desktop-Client [`client/`](client/), ELSTER-Anbindung und Fachlogik [`elster_api/`](elster_api/) |
| **Abläufe** | [`workflow_howto.md`](workflow_howto.md): Belegabruf, Abrufberechtigung Ehepartner, Postfach-Archiv, Erklärungen, Nachrichten |

Funktionen: Grundsteuer Bayern (Erklärung E88), Einkommensteuer-Berechnung, Prüfung beliebiger
ELSTER-XML mit ERiC, Senden mit eigenem Zertifikat, Abruf der Belege (vorausgefüllte
Steuererklärung), Anlage V aus einer Hausverwaltung (siehe unten). taxsoma nutzt ERiC, die Bibliothek der Finanzverwaltung; ELSTER ist eine Marke
des Freistaats Bayern, taxsoma ist kein Produkt der Finanzverwaltung. Keine Steuerberatung.

### Anlage V direkt aus der Hausverwaltung (ab 0.3.9)

Der Desktop-Client holt die Vermietungsdaten eines Jahres mit **einem API-Aufruf** von der
[Hausverwaltung](https://github.com/gerontec/hausverwaltung) – kein CSV-Download, keine Dateien von Hand:

```
GET <hausverwaltung>/api.php/anlage_v?year=2025     Header X-HV-Token: <token>
→ Buchungsstapel (DATEV EXTF, SKR04) + Objektangaben (Lage, Aktenzeichen, Wohnfläche) + Warnungen
```

- **Fenster:** Reiter „DATEV → Anlage V“ → Adresse und API-Token eintragen, Jahr wählen, „Abrufen & prüfen“.
- **Befehlszeile:** `taxsoma hv --year 2025` · **KI-Assistent (MCP):** Werkzeug `rental_income_hv`.
- taxsoma summiert die Konten je Zeile der Anlage V (Mieten, Umlagen, AfA, Erhaltung, Betriebs- und
  Verwaltungskosten …), zeigt Überschuss und Warnungen und lässt ERiC eine Erklärung mit einer
  erfundenen Testperson prüfen – **gesendet wird nichts**.
- Das Token erzeugt die Hausverwaltung (`php tools/api_token.php create <benutzer>`); taxsoma speichert
  es nur in den eigenen Einstellungen (alternativ `HV_API_TOKEN` oder `~/.hv_api_token`). Abgerufene
  Daten bleiben als Nachweis in `anlage_v/hv/` des Ablageordners.
- Eine DATEV-Datei (z. B. von der Steuerberatung) lässt sich im selben Reiter weiter von Hand importieren.
- Ablaufdiagramm und Erläuterung: [`doc/Hausverwaltung_Datev.pdf`](doc/Hausverwaltung_Datev.pdf)
  (Kopie; Quelle und Neubau im Repo der Hausverwaltung, `doc/make_datev_doc.sh`).

taxsoma ist aus dem eingestellten erica-Projekt des DigitalService hervorgegangen; dessen
ursprüngliche Beschreibung folgt.

---

# Steuerlotse Erica service

> **Important**
**This project has been discontinued**

🇬🇧
Erica is a service to send tax declarations to ELSTER. 
It is a wrapper around the functionality of ERiC, ELSTER's own client to access their APIs.
It provides functionality to send tax declarations, as well as request, activate and revoke unlock codes.

It was originally [developed as part of the Tech4Germany Fellowship 2020](https://github.com/tech4germany/steuerlotse). 
The fellowship is organized by [DigitalService GmbH des Bundes](https://digitalservice.bund.de).

🇩🇪
Erica ist ein Service, um Steuererklärungen an ELSTER zu senden.
Es dient als Wrapper um die Funktionalität von ERiC, ELSTERs eigener Client um die APIs zu verwenden.
Es stellt Funktionalität zum Absenden von Steuererklärungen sowie dem Beantragen, Freischalten und Stornieren von Freischaltcodes bereit.

Ursprünglich wurde es [als Teil des Tech4Germany Fellowships 2020 entwickelt](https://github.com/tech4germany/steuerlotse), 
das von der [DigitalService GmbH des Bundes](https://digitalservice.bund.de) organisiert wird.

# Contributing

🇬🇧
Everyone is welcome to contribute the development of the _Steuerlotse_. You can contribute by opening pull request, 
providing documentation or answering questions or giving feedback. Please always follow the guidelines and our 
[Code of Conduct](CODE_OF_CONDUCT.md).

🇩🇪  
Jede:r ist herzlich eingeladen, die Entwicklung der _Steuerlotse_ mitzugestalten. Du kannst einen Beitrag leisten, 
indem du Pull-Requests eröffnest, die Dokumentation erweiterst, Fragen beantwortest oder Feedback gibst. 
Bitte befolge immer die Richtlinien und unseren [Verhaltenskodex](CODE_OF_CONDUCT_DE.md). 

## Contributing code
🇬🇧 
Open a pull request with your changes and it will be reviewed by someone from the team. When you submit a pull request, 
you declare that you have the right to license your contribution to the DigitalService and the community. 
By submitting the patch, you agree that your contributions are licensed under the MIT license.

Please make sure that your changes have been tested befor submitting a pull request.

🇩🇪  
Nach dem Erstellen eines Pull Requests wird dieser von einer Person aus dem Team überprüft. Wenn du einen Pull-Request 
einreichst, erklärst du dich damit einverstanden, deinen Beitrag an den DigitalService und die Community zu 
lizenzieren. Durch das Einreichen des Patches erklärst du dich damit einverstanden, dass deine Beiträge unter der 
MIT-Lizenz lizenziert sind.

Bitte stelle sicher, dass deine Änderungen getestet wurden, bevor du einen Pull-Request sendest.

# For Developers 👩‍💻 👨‍💻

## Prerequisites

The following prerequisites must be installed:

- python 3.11
- pipenv
- postgresql client >9.1
- docker and docker-dompose

## Getting started 🛠

### Install Python dependencies

```bash
pipenv install
```

### Download ERiC

Erica uses Pyeric, which is a wrapper around ERiC. For this to work you will need to download the latest ERiC 
library and a test certificate and copy the required files into the source tree.

#### Downloading as a DigitalService employee

You can download binaries and organisation-specific test certificates by running:

```bash
ERICA_BUCKET_NAME=xxx AWS_ACCESS_KEY_ID=xxx AWS_SECRET_ACCESS_KEY=xxx ENDPOINT_URL=xxx pipenv run download-eric
```

Contact the erica service owners for information on how to obtain the required credentials and secrets.


#### Downloading as an external user

 - Download `ERiC-35.2.8.0-Linux-x86_64.jar` (or a newer version) from the [ELSTER developer portal](https://www.elster.de/elsterweb/infoseite/entwickler).
 - Unpack the downloaded jar file
 - Copy the following library files into `erica/worker/lib` such that it matches the given structure:

```bash
$ tree lib
lib
├── libericapi.so
├── libericxerces.so
├── libeSigner.so
└── plugins2
    ├── libcheckElsterDatenabholung.so
    ├── libcheckESt_2021.so
    ├── libcheckGrundsteuerwert.so
    ├── libcheckVaSt.so
    └── libcommonData.so
```

_NOTE_: If you use a Mac, get the corresponding `*.dylib` files

##### Obtain Certificate

You also need to obtain a test certificate from ELSTER and place it under `erica/worker/instances/blueprint/cert.pfx`.

## Developing 👩‍💻 👨‍💻

### Start your docker-compose:
```bash
docker-compose up -d
```

### Run Alembic migration on database:
```
ERICA_ENV=development pipenv run invoke database-migrations
```

### Start the erica API:
```bash
ERICA_ENV=development pipenv run invoke run-api
```
Note: Swagger UI will be available under: http://localhost:8000/docs 

### Start a worker:
```bash
ERICA_ENV=development pipenv run invoke run-worker
```

## Testing 📃

You can run tests as follows:
```bash
pipenv run invoke test
```

If you are missing the ERiC library or a suitable certificate then the respective 
tests will be skipped
