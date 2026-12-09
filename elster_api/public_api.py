#!/usr/bin/env python3
"""taxsoma public service: check and calculate only, nothing is transmitted to ELSTER.

  uvicorn public_api:app --host 127.0.0.1 --port 8097

No personal data is stored: requests are processed in memory and discarded; ERiC's log
file goes to ERIC_LOG_DIR (a tmpfs on the server) and is deleted after every request.
Endpoints:
  GET  /                         web page (notices per § 5 ERiC licence, forms)
  GET  /docs                     Swagger UI (self-hosted, static/swagger), /openapi.json
  GET  /api/health
  POST /api/tax/income           § 32a tariff, Soli, church tax
  POST /api/est/calc             whole joint return from estYYYY.json content (not stored)
  POST /api/grundsteuer/by       Bavarian property tax (Flächenmodell) for one unit
  POST /api/grundsteuer/by/xml   E88 declaration XML (test marker) from JSON, schema-checked
  POST /api/euer/calc            Anlage EÜR: totals and profit from JSON (euer_xml.py format)
  POST /api/euer/xml             Anlage EÜR + AVEÜR as ELSTER XML (test marker), schema-checked
  POST /api/eric/check           ERiC schema check of an ELSTER XML (EricCheckXML)
Env: ERIC_HOME, ERIC_LOG_DIR, TAXSOMA_RATE (requests per minute and client, default 30).
"""
import glob
import datetime as dt
import os
import threading
import time
from collections import defaultdict, deque

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

import erbst_calc
import est_calc
import grundsteuer_by
import gst_by_xml
import euer_xml
import schenkung_xml
import tax_calc

MAX_BODY = 2 * 1024 * 1024
RATE = int(os.environ.get("TAXSOMA_RATE", "30"))
HERE = os.path.dirname(os.path.abspath(__file__))
DATENARTEN = {"GrundsteuerBY_2", "ESt_2025", "ESt_2024", "Schenkungsteuer_5", "EUER_2025"}

DESCRIPTION = """Offene Schnittstelle von **taxsoma** (MIT, [github.com/gerontec/taxsoma](https://github.com/gerontec/taxsoma)):
Steuer **prüfen und rechnen**, ohne Übermittlung an die Finanzverwaltung. Eingaben werden nur für die
Anfrage im Arbeitsspeicher verarbeitet und nicht gespeichert. Grenze: 30 Anfragen pro Minute und Client,
höchstens 2 MB pro Anfrage.

**Senden** an ELSTER gibt es hier bewusst nicht: Zertifikat und Kennwort gehören auf den eigenen Rechner.
Dafür gibt es den taxsoma-Desktop-Client (Windows, Linux, macOS), der lokal signiert und sendet. Er hat
auch eine Schnittstelle für KI-Agenten (MCP, `taxsoma --mcp`): Der Agent prüft, rechnet und bereitet vor,
gesendet wird erst nach Bestätigung durch den Menschen.

**Nur im Desktop-Client** (Zertifikat nötig, daher nicht in dieser Schnittstelle):

| Funktion | Reiter | KI-Werkzeuge (MCP) |
|---|---|---|
| ELSTER-Postfach abholen: Bescheide, Bescheiddaten, Mitteilungen; dauerhaftes Archiv, nur lesend | Postfach | `list_postfach`, `read_postfach` (lesen das Archiv; Abholen startet nur der Mensch) |
| Brief an das Finanzamt (Sonstige Nachricht) mit PDF-Anhängen | Brief ans Finanzamt | `prepare_letter` (Entwurf wird geprüft und vorgemerkt, Senden bestätigt der Mensch) |
| Belegabruf (vorausgefüllte Steuererklärung) | Belege abrufen | – |
| Belege vom Handy (E-Mail-Anhang übernehmen, optional WLAN) | Belege vom Handy | `list_scans` |
| Erklärungen prüfen und senden | Prüfen & Senden | `check_xml`, `request_send` |
| Schenkung- und Erbschaftsteuer: Rechner und Schenkungsteuererklärung senden | Schenkung & Erbschaft | `inheritance_gift_tax`, `gift_tax_declaration` |
| Anlage EÜR erzeugen, prüfen (mit Plausibilitätsprüfung und Formular-Vorschau) und senden | EÜR | `profit_statement_euer` |

Keine Steuerberatung. ELSTER ist eine Marke des Freistaats Bayern; taxsoma ist kein Produkt der Finanzverwaltung."""

TAGS = [
    {"name": "Einkommensteuer", "description": "Tarif nach § 32a EStG, Solidaritätszuschlag, Kirchensteuer, ganze Veranlagung."},
    {"name": "Grundsteuer Bayern", "description": "Flächenmodell nach BayGrStG und Erklärung E88 als ELSTER-XML (mit Testmerker)."},
    {"name": "Erbschaft- und Schenkungsteuer", "description": "ErbStG: Steuerklasse, Freibeträge (§§ 16, 17, 13), "
     "Tarif mit Härteausgleich (§ 19), Zusammenrechnung über 10 Jahre (§ 14); Schenkungsteuererklärung als ELSTER-XML."},
    {"name": "Einnahmenüberschussrechnung", "description": "Anlage EÜR nach § 4 Abs. 3 EStG mit Anlageverzeichnis AVEÜR (Jahr 2025): Summen und Gewinn nach den amtlichen Prüfregeln, ELSTER-XML mit Testmerker. Nicht für GmbH/UG (Bilanz)."},
    {"name": "ELSTER-Prüfung", "description": "Prüfung von ELSTER-XML mit ERiC, der Bibliothek der Finanzverwaltung."},
    {"name": "Betrieb", "description": "Zustand des Dienstes."},
]

app = FastAPI(title="taxsoma", version="0.2", description=DESCRIPTION, openapi_tags=TAGS,
              docs_url=None, redoc_url=None,
              license_info={"name": "MIT", "url": "https://github.com/gerontec/taxsoma/blob/elster-api/LICENSE"})

# Swagger UI is served from this host (static/swagger), no CDN: visitors' browsers contact no third party
SWAGGER_DIR = os.path.join(HERE, "static", "swagger")
SWAGGER_FILES = {"swagger-ui-bundle.js": "application/javascript", "swagger-ui.css": "text/css",
                 "LICENSE-swagger-ui.txt": "text/plain; charset=utf-8"}


@app.get("/docs", include_in_schema=False)
def swagger_ui():
    from fastapi.openapi.docs import get_swagger_ui_html
    return get_swagger_ui_html(openapi_url=app.openapi_url, title="taxsoma API",
                               swagger_js_url="/swagger/swagger-ui-bundle.js",
                               swagger_css_url="/swagger/swagger-ui.css", swagger_favicon_url="data:,")


@app.get("/swagger/{name}", include_in_schema=False)
def swagger_file(name: str):
    if name not in SWAGGER_FILES or not os.path.exists(os.path.join(SWAGGER_DIR, name)):
        raise HTTPException(404)
    return FileResponse(os.path.join(SWAGGER_DIR, name), media_type=SWAGGER_FILES[name],
                        headers={"Cache-Control": "public, max-age=86400"})

_hits = defaultdict(deque)
_hits_lock = threading.Lock()


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method == "POST":
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return JSONResponse({"detail": "request too large (max 2 MB)"}, status_code=413)
        client = (request.headers.get("x-forwarded-for") or request.client.host).split(",")[0].strip()
        now = time.monotonic()
        with _hits_lock:
            q = _hits[client]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= RATE:
                return JSONResponse({"detail": f"rate limit {RATE}/min"}, status_code=429)
            q.append(now)
    return await call_next(request)


_eric, _eric_error = None, None
try:
    import eric_lib
    _eric = eric_lib.Eric(os.environ["ERIC_HOME"])
except Exception as e:  # tax maths stays usable without ERiC
    _eric_error = str(e)


def eric():
    if _eric is None:
        raise HTTPException(503, f"ERiC not available: {_eric_error}")
    return _eric


def _clean_logs():
    for f in glob.glob(os.path.join(os.environ.get("ERIC_LOG_DIR", "/nonexistent"), "eric*.log")):
        try:
            os.remove(f)
        except OSError:
            pass


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(os.path.join(HERE, "static", "index.html"))


SITE = "https://taxsoma.heissa.de"


@app.get("/robots.txt", include_in_schema=False)
def robots():
    # crawlers: the start page and the API description, not the API endpoints themselves
    return PlainTextResponse("User-agent: *\nAllow: /$\nAllow: /docs\nAllow: /datenschutz-steuerverwaltung.txt\n"
                             f"Disallow: /api/\n\nSitemap: {SITE}/sitemap.xml\n")


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap():
    day = dt.date.fromtimestamp(os.path.getmtime(os.path.join(HERE, "static", "index.html"))).isoformat()
    urls = "".join(f"<url><loc>{SITE}{p}</loc><lastmod>{day}</lastmod><priority>{pr}</priority></url>"
                   for p, pr in (("/", "1.0"), ("/docs", "0.5")))
    return Response('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    f"{urls}</urlset>\n", media_type="application/xml")


@app.get("/datenschutz-steuerverwaltung.txt", include_in_schema=False)
def notice_tax_admin():
    return FileResponse(os.path.join(HERE, "static", "datenschutz-steuerverwaltung.txt"),
                        media_type="text/plain; charset=utf-8")


@app.get("/api/health", tags=["Betrieb"])
def health():
    version = None
    if _eric is not None:
        rc, xml = _eric.version()
        version = rc == 0
    return {"ok": True, "eric": _eric is not None, "eric_version_ok": version,
            "tax_years": sorted(tax_calc.TARIFF), "transmission": False}


class IncomeReq(BaseModel):
    year: int = 2025
    zve: float = Field(..., ge=0, description="zu versteuerndes Einkommen in Euro", examples=[60000])
    joint: bool = False
    church_rate: float = Field(0.0, description="0, 0.08 (BY/BW) oder 0.09")
    mehrjaehrig: float = Field(0.0, ge=0, description=(
        "davon Arbeitslohn für mehrere Jahre / Entschädigung (Nr. 10 der Lohnsteuerbescheinigung, "
        "z. B. Auszahlung eines Arbeitszeit-/Wertguthabens im Störfall, Abfindung): wird mit der "
        "Fünftelregelung § 34 Abs. 1 EStG besteuert, falls günstiger. Seit 2025 nur noch in der "
        "Veranlagung, nicht mehr beim Lohnsteuerabzug."), examples=[0])


@app.post("/api/tax/income", tags=["Einkommensteuer"], summary="Einkommensteuer für ein zu versteuerndes Einkommen")
def tax_income(r: IncomeReq):
    try:
        return tax_calc.summary(r.zve, r.year, r.joint, r.church_rate, r.mehrjaehrig)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/est/calc", tags=["Einkommensteuer"], summary="Ganze Veranlagung aus einer estYYYY.json")
def est_full(data: dict = Body(..., description="Inhalt einer estYYYY.json (year, general, forms)")):
    year = data.get("year")
    if year not in est_calc.PARAMS:
        raise HTTPException(400, f"year must be one of {sorted(est_calc.PARAMS)}")
    try:
        r = est_calc.calculate(year, data)
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
        raise HTTPException(422, f"{type(e).__name__}: {e}")
    r["hinweis"] = "Nur Berechnung, nichts gespeichert oder übermittelt."
    return r


class GrundsteuerReq(BaseModel):
    flaeche_grundstueck_m2: float = Field(..., ge=0, description="ganze Fläche aller Flurstücke")
    anteil_zaehler: int = Field(1, ge=1)
    anteil_nenner: int = Field(1, ge=1)
    wohnflaeche_m2: float = Field(0, ge=0)
    nutzflaeche_m2: float = Field(0, ge=0, description="ohne Keller/Zubehörräume einer Wohnung")
    hebesatz_prozent: float | None = Field(None, ge=0, le=2000)


@app.post("/api/grundsteuer/by", tags=["Grundsteuer Bayern"], summary="Grundsteuer einer Einheit berechnen")
def grundsteuer(r: GrundsteuerReq):
    try:
        return grundsteuer_by.messbetrag(r.flaeche_grundstueck_m2, (r.anteil_zaehler, r.anteil_nenner),
                                         r.wohnflaeche_m2, r.nutzflaeche_m2, r.hebesatz_prozent)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/grundsteuer/by/xml", tags=["Grundsteuer Bayern"], summary="Erklärung E88 als ELSTER-XML erzeugen und prüfen")
def grundsteuer_xml(data: dict = Body(..., description="Format wie gst_by_xml.py: land, bufa, "
                                      "feststellung, zeitraum, gemeinde, flurstuecke, persons, "
                                      "sender, units"),
                    unit: str = Query(..., description="key der Einheit in units")):
    try:
        u = next(x for x in data.get("units", []) if x.get("key") == unit)
    except StopIteration:
        raise HTTPException(404, f"unit {unit} not in units")
    try:
        full, res = gst_by_xml.generate(eric(), data, u, validate=True)
    except (KeyError, TypeError, ValueError, RuntimeError) as e:
        raise HTTPException(422, f"{type(e).__name__}: {e}")
    finally:
        _clean_logs()
    return {"check": res, "xml": full, "hinweis": "Testmerker gesetzt; nichts wurde übermittelt."}


class ErbStVorerwerb(BaseModel):
    wert: float = Field(..., ge=0)
    gezahlte_steuer: float = Field(0, ge=0)


class ErbStReq(BaseModel):
    art: str = Field("schenkung", pattern="^(schenkung|erbschaft)$")
    verwandtschaft: int = Field(..., ge=49, le=67, description="ELSTER-Schlüssel: 51 Ehegatte, 50 Lebenspartner, 52 Kind, "
                                "53 Stiefkind, 67 Enkel, 54/55 Kind eines verstorbenen (Stief-)Kindes, 57 Eltern, 59 Geschwister, "
                                "60 Nichte/Neffe, 63 Schwiegerkind, 62 Schwiegereltern, 64 geschiedener Ehegatte, 65 übrige")
    erwerb: float = Field(..., ge=0, description="Steuerwert aller erworbenen Gegenstände (inkl. Hausrat)")
    datum: str | None = Field(None, description="YYYY-MM-DD (Erbfallkostenpauschale ab 2025: 15.000 €)")
    hausrat: float = Field(0, ge=0)
    bewegliches: float = Field(0, ge=0, description="andere bewegliche körperliche Gegenstände, z. B. Auto")
    schulden: float = Field(0, ge=0)
    erbfallkosten: float = Field(0, ge=0)
    erwerbsnebenkosten: float = Field(0, ge=0)
    steuerfrei: float = Field(0, ge=0, description="weitere Befreiungen, z. B. Familienheim § 13 Abs. 1 Nr. 4a-c")
    alter_erwerber: int | None = Field(None, ge=0, le=120, description="für den Versorgungsfreibetrag von Kindern")
    versorgungsbezuege_kapitalwert: float = Field(0, ge=0)
    vorerwerbe: list[ErbStVorerwerb] = Field(default_factory=list, description="Erwerbe vom selben Zuwender in den letzten 10 Jahren")


@app.post("/api/erbst/calc", tags=["Erbschaft- und Schenkungsteuer"], summary="Erbschaft- oder Schenkungsteuer berechnen")
def erbst(r: ErbStReq):
    try:
        return erbst_calc.calc(r.model_dump())
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/schenkung/xml", tags=["Erbschaft- und Schenkungsteuer"],
          summary="Schenkungsteuererklärung als ELSTER-XML erzeugen und prüfen")
def schenkung_xml_ep(data: dict = Body(..., description="Format wie schenkung_xml.py: finanzamt, zeitpunkt, zuwender, "
                                       "erwerber (mit verwandtschaft), traeger, bank, gegenstaende, nebenkosten, "
                                       "vorschenkungen, bemerkungen")):
    try:
        full, res = schenkung_xml.generate(eric(), data)
        calc = erbst_calc.calc({"art": "schenkung", "verwandtschaft": data["erwerber"]["verwandtschaft"],
                                "erwerb": schenkung_xml.total_value(data), "datum": data.get("zeitpunkt"),
                                "hausrat": (data.get("gegenstaende") or {}).get("hausrat") or 0,
                                "bewegliches": (data.get("gegenstaende") or {}).get("bewegliches") or 0,
                                "erwerbsnebenkosten": data.get("nebenkosten") or 0,
                                "vorerwerbe": [{"wert": v.get("wert") or 0} for v in data.get("vorschenkungen") or []]})
    except (KeyError, TypeError, ValueError, RuntimeError) as e:
        raise HTTPException(422, f"{type(e).__name__}: {e}")
    finally:
        _clean_logs()
    return {"check": res, "steuer": calc, "xml": full, "hinweis": "Testmerker gesetzt; nichts wurde übermittelt."}


EUER_DOC = ("Format wie euer_xml.py (Vorlage: `python3 euer_xml.py --vorlage`): jahr, finanzamt (4 Ziffern), "
            "steuernummer, betrieb {name, vorname, strasse, plz, ort, art, rechtsform 120/140/150, einkunftsart 1-3, "
            "inhaber 1-3}, einnahmen {ust_pflichtig, ust_vereinnahmt, ust_erstattet, ust_frei, kleinunternehmer, "
            "anlagenverkauf, kfz_privat, sonstige_entnahmen}, ausgaben {waren, fremdleistungen, personal, gwg, "
            "miete_raeume, telekommunikation, reisekosten, fortbildung, beratung, miete_leasing, erhaltung, "
            "versicherungen, edv, arbeitsmittel, werbung, schuldzinsen_anlage, schuldzinsen_uebrige, vorsteuer, "
            "ust_an_fa, sonstige, geschenke, bewirtung, verpflegung, kfz_leasing, kfz_steuer_versicherung, "
            "kfz_sonstige}, anlagen [{bezeichnung, angeschafft TT.MM.JJJJ, kosten, buchwert_anfang, zugang, afa, "
            "abgang}], entnahmen, einlagen, felder {E60xxxxx: Wert} für weitere Zeilen. Beträge in Euro.")
EUER_BEISPIEL = euer_xml.vorlage()
EUER_BEISPIEL.pop("_hinweis", None)


@app.post("/api/euer/calc", tags=["Einnahmenüberschussrechnung"], summary="EÜR: Summen und Gewinn berechnen")
def euer_calc(data: dict = Body(..., description=EUER_DOC, examples=[EUER_BEISPIEL])):
    try:
        vals, anlagen, summary = euer_xml.compute(data)
    except (KeyError, TypeError, ValueError, RuntimeError) as e:
        raise HTTPException(422, f"{type(e).__name__}: {e}")
    return {**summary, "felder": {k: (v / 100 if isinstance(v, int) else v) for k, v in sorted(vals.items())}}


@app.post("/api/euer/xml", tags=["Einnahmenüberschussrechnung"],
          summary="Anlage EÜR (mit AVEÜR) als ELSTER-XML erzeugen und prüfen")
def euer_xml_ep(data: dict = Body(..., description=EUER_DOC, examples=[EUER_BEISPIEL])):
    try:
        full, res = euer_xml.generate(eric(), data)
    except (KeyError, TypeError, ValueError, RuntimeError) as e:
        raise HTTPException(422, f"{type(e).__name__}: {e}")
    finally:
        _clean_logs()
    return {"check": res, "datenart": f"{euer_xml.DATENART}_{res['summary']['jahr']}", "xml": full,
            "hinweis": "Testmerker gesetzt; nichts wurde übermittelt. Hier nur Schemaprüfung; die "
                       "Plausibilitätsprüfung macht der Desktop-Client."}


@app.post("/api/eric/check", tags=["ELSTER-Prüfung"], summary="ELSTER-XML mit ERiC prüfen")
def eric_check(xml: str = Body(..., media_type="application/xml"),
               datenart: str = Query("GrundsteuerBY_2", description=", ".join(sorted(DATENARTEN)))):
    if datenart not in DATENARTEN:
        raise HTTPException(400, f"datenart must be one of {sorted(DATENARTEN)}")
    try:
        rc, out = eric().check_xml(xml, datenart)
    finally:
        _clean_logs()
    return {"ok": rc == 0, "rc": rc, "result": out or (eric().error_text(rc) if rc else "")}
