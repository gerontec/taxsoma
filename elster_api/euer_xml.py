#!/usr/bin/env python3
"""Anlage EÜR (Einnahmenüberschussrechnung nach § 4 Abs. 3 EStG) with Anlage AVEÜR as ELSTER XML.

  ERIC_HERSTELLER_ID=<id> python3 euer_xml.py euer2025.json [--out euer2025.xml] [--pdf vorschau.pdf] [--echt]
  python3 euer_xml.py --vorlage > euer2025.json      # template with every supported key

Input (JSON, amounts in euro): betrieb (name, address, kind of business, legal form ...), einnahmen
and ausgaben by friendly keys (see EINNAHMEN / AUSGABEN, the comment is the form line), anlagen
(asset register: one entry per asset, AfA summed into line 33), entnahmen/einlagen (lines 106/107,
required for sole proprietors) and optionally "felder" {"E600xxxx": value} for any other field of
the form (sums only; the path comes from euer_felder_<year>.json).
Totals (lines 23, 75, 76/77), the profit (92, 95, 97) and the AVEÜR sums are computed here; ERiC's
plausibility check verifies them. Not covered: § 4 Abs. 4a add-back of interest (line 96 stays
empty: the profit before and after are the same), § 7g, Anlagen SZ/ER/SE/LuF/AVSE.
Only for taxpayers who may use the EÜR: not for a GmbH/UG, which must keep books (Bilanz).
"""
import argparse
import json
import os
import re
import sys

ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"
DATENART = "EUER"
HERE = os.path.dirname(os.path.abspath(__file__))

# friendly key -> field (sum field of the line); comment = line of the 2025 form
EINNAHMEN = {
    "kleinunternehmer": "E6000101",      # 12 Kleinunternehmer (§ 19 UStG)
    "ust_pflichtig": "E6000401",         # 15 umsatzsteuerpflichtige Betriebseinnahmen (netto)
    "ust_frei": "E6000501",              # 16 umsatzsteuerfrei / nicht steuerbar
    "ust_vereinnahmt": "E6000601",       # 17 vereinnahmte Umsatzsteuer
    "ust_erstattet": "E6000701",         # 18 vom Finanzamt erstattete Umsatzsteuer
    "anlagenverkauf": "E6000801",        # 19 Veräußerung/Entnahme von Anlagevermögen
    "kfz_privat": "E6000901",            # 20 private Kfz-Nutzung
    "sonstige_entnahmen": "E6001001",    # 21 sonstige Sach-, Nutzungs- und Leistungsentnahmen
}
EIN_DAVON = {"nicht_steuerbar_davon": "E6000201"}   # 13 "davon" of line 12, not added up
AUSGABEN = {
    "waren": "E6001601",                 # 27 Waren, Roh- und Hilfsstoffe
    "fremdleistungen": "E6001701",       # 29 bezogene Fremdleistungen
    "personal": "E6001801",              # 30 eigenes Personal
    "afa_beweglich": "E6002101",         # 33 AfA bewegliche Wirtschaftsgüter (default: sum of anlagen)
    "gwg": "E6002301",                   # 36 geringwertige Wirtschaftsgüter
    "restbuchwerte": "E6002401",         # 38 Restbuchwerte ausgeschiedener Anlagegüter
    "miete_raeume": "E6003201",          # 39 Miete/Pacht für Geschäftsräume
    "raumkosten_sonstige": "E6003301",   # 41 sonstige Aufwendungen für betrieblich genutzte Grundstücke
    "telekommunikation": "E6003901",     # 43 Telefon, Internet
    "reisekosten": "E6004004",           # 44 Übernachtung und Reisenebenkosten
    "fortbildung": "E6004003",           # 45 Fortbildung
    "beratung": "E6004801",              # 46 Rechts- und Steuerberatung, Buchführung
    "miete_leasing": "E6004304",         # 47 Miete/Leasing bewegliche Wirtschaftsgüter (ohne Kfz)
    "erhaltung": "E6004313",             # 48 Instandhaltung, Wartung, Reparatur
    "versicherungen": "E6004402",        # 49 Beiträge, Gebühren, Abgaben, Versicherungen
    "edv": "E6004405",                   # 50 laufende EDV-Kosten
    "arbeitsmittel": "E6004408",         # 51 Bürobedarf, Porto, Fachliteratur
    "werbung": "E6004501",               # 54 Werbekosten
    "schuldzinsen_anlage": "E6004202",   # 55 Schuldzinsen für Anlagevermögen
    "schuldzinsen_uebrige": "E6004303",  # 56 übrige Schuldzinsen
    "vorsteuer": "E6005001",             # 57 gezahlte Vorsteuer
    "ust_an_fa": "E6005101",             # 58 an das Finanzamt gezahlte Umsatzsteuer
    "sonstige": "E6004901",              # 60 übrige unbeschränkt abziehbare Betriebsausgaben
    "geschenke": "E6004002",             # 62 Geschenke (abziehbar)
    "bewirtung": "E6004102",             # 63 Bewirtung (abziehbarer Teil, 70 %)
    "verpflegung": "E6005002",           # 64 Verpflegungsmehraufwand
    "kfz_leasing": "E6005801",           # 68 Kfz-Leasing
    "kfz_steuer_versicherung": "E6005903",   # 69 Kfz-Steuer, -Versicherung, Maut
    "kfz_sonstige": "E6006003",          # 70 sonstige Fahrtkosten (Reparatur, Kraftstoff ...)
}
BETRIEB = {  # friendly key -> field, line
    "name": "E6000016", "vorname": "E6000011", "strasse": "E6000023", "plz": "E6000024",
    "ort": "E6000025", "art": "E6000017", "rechtsform": "E6000602", "einkunftsart": "E6000603",
    "inhaber": "E6000604",
}
ANLAGE = {  # AVEÜR "andere bewegliche Wirtschaftsgüter", lines 55-61: per asset / sum
    "bezeichnung": ("E6007351", None), "angeschafft": ("E6007366", None),
    "kosten": ("E6007352", "E6007353"), "buchwert_anfang": ("E6007354", "E6007355"),
    "zugang": ("E6007356", "E6007357"), "afa": ("E6007360", "E6007361"),
    "abgang": ("E6007362", "E6007363"), "buchwert_ende": ("E6007364", "E6007365"),
}
# sum rules of the 2025 plausibility check (Euer_600271 line 23, Euer_600614 line 75)
SUMME_BEIN = ("E6000101 E6000301 E6000401 E6000501 E6000601 E6000701 E6000801 E6000901 E6001001 "
              "E6001101").split()
SUMME_BAUS_PLUS = ("E6002304 E6002402 E6002403 E6001601 E6001701 E6001801 E6001901 E6002001 E6002101 "
                   "E6002201 E6003102 E6002301 E6003302 E6002401 E6003201 E6003703 E6003301 E6003901 "
                   "E6004004 E6004003 E6004801 E6004304 E6004313 E6004402 E6004405 E6004408 E6004411 "
                   "E6004414 E6004501 E6004202 E6004303 E6005001 E6005101 E6005201 E6004901 E6004002 "
                   "E6004102 E6005002 E6003101 E6006405 E6004302 E6005801 E6005903 E6006003 E6006103 "
                   "E6003702").split()
SUMME_BAUS_MINUS = ("E6002701", "E6003601")   # line 72 travel to work, line 74 non-deductible
AV_AFA_GESAMT = "E6007372"   # AVEÜR line 63, sum of AfA of all movable assets
RECHTSFORMEN = {110: "Hausgewerbe", 120: "Sonstige Einzelgewerbetreibende", 130: "Land- oder Forstwirt",
                140: "freie Berufe", 150: "sonstige selbständig Tätige"}


def table(year):
    p = os.path.join(HERE, f"euer_felder_{year}.json")
    if not os.path.exists(p):
        raise RuntimeError(f"EÜR {year} wird noch nicht unterstützt (keine Feldtabelle {os.path.basename(p)})")
    with open(p, encoding="utf-8") as f:
        t = json.load(f)
    t["pos"] = {name: (i, ctx, line, fmt) for i, (ctx, name, line, fmt) in enumerate(t["felder"])}
    return t


def cents(v):
    """Amount -> integer cents; accepts 12.5, "12,50", "1.234,56"."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return round(v * 100)
    s = str(v).strip().replace(" ", "")
    s = s.replace(".", "").replace(",", ".") if "," in s else s
    return round(float(s) * 100)


def fmt(c, kind):
    """Cents -> ELSTER amount ("1234,56"; ohne Cent: "1234")."""
    if kind == "U":
        return str(round(c / 100))
    sign = "-" if c < 0 else ""
    c = abs(c)
    return f"{sign}{c // 100},{c % 100:02d}"


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def compute(d, year=None):
    """Input dict -> (values {field: cents|str}, anlagen rows [{field: value}], summary)."""
    year = int(year or d.get("jahr"))
    t = table(year)
    vals, anl = {}, []
    b = d.get("betrieb") or {}
    for k, f in BETRIEB.items():
        if b.get(k) not in (None, ""):
            vals[f] = str(b[k])
    vals["E6000019"] = "1" if b.get("grundstuecke_entnommen") else "2"   # line 11, Ja=1 Nein=2
    vals.setdefault("E6000602", "120")
    vals.setdefault("E6000603", "2")
    vals.setdefault("E6000604", "1")
    for src, m in ((d.get("einnahmen") or {}, {**EINNAHMEN, **EIN_DAVON}), (d.get("ausgaben") or {}, AUSGABEN)):
        for k, v in src.items():
            if k not in m:
                raise ValueError(f"unbekannter Posten '{k}' (erlaubt: {', '.join(m)})")
            c = cents(v)
            if c:
                vals[m[k]] = c
    sums = {k: 0 for k in ("kosten", "buchwert_anfang", "zugang", "afa", "abgang", "buchwert_ende")}
    for a in d.get("anlagen") or []:
        row = {}
        for k, (f_einz, _) in ANLAGE.items():
            v = a.get(k)
            if v in (None, ""):
                continue
            if k in sums:
                c = cents(v)
                sums[k] += c
                row[f_einz] = c
            else:
                row[f_einz] = str(v)
        if a.get("buchwert_anfang") is not None and a.get("buchwert_ende") is None:
            end = cents(a["buchwert_anfang"]) + cents(a.get("zugang") or 0) - cents(a.get("afa") or 0) - cents(a.get("abgang") or 0)
            row[ANLAGE["buchwert_ende"][0]] = end
            sums["buchwert_ende"] += end
        anl.append(row)
    if anl:
        for k, (_, f_sum) in ANLAGE.items():
            if f_sum and sums.get(k):
                vals[f_sum] = sums[k]
        vals[AV_AFA_GESAMT] = sums["afa"]
        if "afa_beweglich" not in (d.get("ausgaben") or {}):
            vals[AUSGABEN["afa_beweglich"]] = sums["afa"]
    for f, v in (d.get("felder") or {}).items():
        if f not in t["pos"]:
            raise ValueError(f"Feld {f} gibt es in der EÜR {year} nicht")
        vals[f] = cents(v) if t["pos"][f][3] in ("%", "P", "U") else str(v)
    def num(f):
        return vals[f] if isinstance(vals.get(f), int) else 0
    bein = sum(num(f) for f in SUMME_BEIN)
    baus = sum(num(f) for f in SUMME_BAUS_PLUS) - sum(num(f) for f in SUMME_BAUS_MINUS)
    gewinn = bein - baus
    vals.update({"E6001201": bein, "E6005301": baus, "E6005501": bein, "E6005601": baus,
                 "E6006801": gewinn, "E6007002": gewinn, "E6007202": gewinn})
    for k, f in (("entnahmen", "E6006601"), ("einlagen", "E6006701")):
        if d.get(k) not in (None, ""):
            vals[f] = cents(d[k])
    summary = {"jahr": year, "einnahmen": bein / 100, "ausgaben": baus / 100, "gewinn": gewinn / 100,
               "afa": sums["afa"] / 100, "anlagen": len(anl)}
    return vals, anl, summary


def nutzdaten(d, year=None):
    """<E77> (EUER, AVEUER, Vorsatz) in schema order."""
    vals, anl, summary = compute(d, year)
    year = summary["jahr"]
    t = table(year)
    pos = t["pos"]
    # tree: context path -> list of (order, xml); repeated Einz rows are rendered separately
    tree = {}

    def put(ctx, order, xml):
        tree.setdefault(ctx, []).append((order, xml))

    for f, v in vals.items():
        if f not in pos:
            raise RuntimeError(f"Feld {f} fehlt in der Feldtabelle {year}")
        i, ctx, _, kind = pos[f]
        text = fmt(v, kind) if isinstance(v, int) else _esc(v)
        put(ctx, i, f"<{f}>{text}</{f}>")
    einz_ctx = pos[ANLAGE["bezeichnung"][0]][1]
    for row in anl:
        inner = "".join(f"<{f}>{fmt(v, pos[f][3]) if isinstance(v, int) else _esc(v)}</{f}>"
                        for f, v in sorted(row.items(), key=lambda x: pos[x[0]][0]))
        put(einz_ctx.rsplit("/", 1)[0], pos[ANLAGE["bezeichnung"][0]][0] - 0.5, f"<Einz>{inner}</Einz>")
        tree.setdefault(einz_ctx, [])

    def render(ctx):
        parts = list(tree.get(ctx, []))
        kids = {c for c in tree if c.startswith(ctx + "/") and c.count("/") == ctx.count("/") + 1}
        # contexts that only have deeper descendants
        for c in tree:
            if c.startswith(ctx + "/"):
                kids.add(ctx + "/" + c[len(ctx) + 1:].split("/")[0])
        for k in kids:
            if k == einz_ctx:
                continue
            inner = render(k)
            if inner:
                first = min((o for c, lst in tree.items() if c == k or c.startswith(k + "/") for o, _ in lst), default=0)
                parts.append((first, f"<{k.rsplit('/', 1)[1]}>{inner}</{k.rsplit('/', 1)[1]}>"))
        return "".join(x for _, x in sorted(parts, key=lambda p: p[0]))

    b = d.get("betrieb") or {}
    stnr = re.sub(r"\D", "", str(d.get("steuernummer_elster") or ""))
    if len(stnr) != 13:
        raise ValueError("steuernummer_elster: 13-stellige ELSTER-Steuernummer fehlt (aus steuernummer + finanzamt)")
    vorsatz = (f"<Vorsatz><Unterfallart>77</Unterfallart><Vorgang>01</Vorgang><StNr>{stnr}</StNr>"
               f"<Zeitraum>{year}</Zeitraum><AbsName>{_esc(' '.join(filter(None, (b.get('vorname'), b.get('name')))))}</AbsName>"
               f"<AbsStr>{_esc(b.get('strasse', ''))}</AbsStr><AbsPlz>{_esc(b.get('plz', ''))}</AbsPlz>"
               f"<AbsOrt>{_esc(b.get('ort', ''))}</AbsOrt><Copyright>taxsoma</Copyright><OrdNrArt>S</OrdNrArt>"
               f"<Rueckuebermittlung><Bescheid>2</Bescheid></Rueckuebermittlung></Vorsatz>")
    ns = f"http://finkonsens.de/elster/elstererklaerung/euer/e77/v{year}"
    body = f"<EUER>{render('/EUER')}</EUER>"
    if anl or any(pos[f][1].startswith("/AVEUER") for f in vals):
        body += f"<AVEUER>{render('/AVEUER')}</AVEUER>"
    return f'<E77 xmlns="{ns}" version="{year}">{body}{vorsatz}</E77>', summary


def build(eric, d, echt=False):
    """Full ELSTER XML with TransferHeader (EricCreateTH) and the summary."""
    finanzamt = re.sub(r"\D", "", str(d.get("finanzamt") or ""))
    if len(finanzamt) != 4:
        raise ValueError("finanzamt: 4-stellige Bundesfinanzamtsnummer fehlt")
    if not d.get("steuernummer_elster"):
        d = dict(d, steuernummer_elster=elster_stnr(eric, d.get("steuernummer"), finanzamt))
    nd, summary = nutzdaten(d)
    body = (f'<Elster xmlns="{ELSTER_NS}"><DatenTeil><Nutzdatenblock>'
            f'<NutzdatenHeader version="11"><NutzdatenTicket>1</NutzdatenTicket>'
            f'<Empfaenger id="F">{finanzamt}</Empfaenger></NutzdatenHeader>'
            f'<Nutzdaten>{nd}</Nutzdaten></Nutzdatenblock></DatenTeil></Elster>')
    b = d.get("betrieb") or {}
    rc, full = eric.create_th(body, datenart=DATENART, verfahren="ElsterErklaerung",
                              testmerker=None if echt else "700000004",
                              daten_lieferant=" ".join(filter(None, (b.get("vorname"), b.get("name")))) or "taxsoma")
    if rc != 0:
        raise RuntimeError(f"EricCreateTH rc={rc}: {full[:500]}")
    return full, summary


def elster_stnr(eric, stnr, finanzamt):
    """Steuernummer as printed on letters (e.g. 104/227/30201) -> 13-digit ELSTER format."""
    if not stnr:
        raise ValueError("steuernummer fehlt")
    digits = re.sub(r"\D", "", str(stnr))
    if len(digits) == 13:
        return digits
    rc, out = eric.make_elster_stnr(str(stnr), finanzamt[:2], finanzamt)
    if rc != 0:
        raise ValueError(f"Steuernummer {stnr} passt nicht zum Finanzamt {finanzamt}: {out[:200]}")
    return re.sub(r"\D", "", out)


def generate(eric, d, echt=False, pdf=None):
    """Build and check (schema; plausibility with a Hersteller-ID). Returns (xml, result)."""
    full, summary = build(eric, d, echt)
    version = f"{DATENART}_{summary['jahr']}"
    rc, out = eric.check_xml(full, version)
    res = {"ok": rc == 0, "schema_rc": rc, "schema": (out or "")[:4000], "summary": summary}
    if rc == 0 and os.environ.get("ERIC_HERSTELLER_ID"):
        rc2, out2, _ = eric.process(full, version, pdf=pdf) if pdf else eric.process(full, version)
        res.update(ok=rc2 in (0, 610001003), rc=rc2,
                   text="plausibel" if rc2 in (0, 610001003) else eric.error_text(rc2),
                   fehler=re.findall(r"<Text>([^<]+)</Text>", out2 or ""), plausi=(out2 or "")[:6000])
    return full, res


def vorlage(year=2025):
    return {"jahr": year, "finanzamt": "9198", "steuernummer": "198/815/08152",
            "betrieb": {"name": "Mustermann", "vorname": "Max", "strasse": "Musterweg 1", "plz": "83661",
                        "ort": "Lenggries", "art": "Photovoltaikanlage", "rechtsform": 120, "einkunftsart": 2,
                        "inhaber": 1, "grundstuecke_entnommen": False},
            "einnahmen": {"ust_pflichtig": 1000.00, "ust_vereinnahmt": 190.00},
            "ausgaben": {"versicherungen": 80.00, "ust_an_fa": 190.00},
            "anlagen": [{"bezeichnung": "Photovoltaikanlage", "angeschafft": "01.07.2018", "kosten": 24000.00,
                         "buchwert_anfang": 16200.00, "afa": 1200.00}],
            "entnahmen": 1190.00, "einlagen": 270.00,
            "_hinweis": "finanzamt/steuernummer: hier das Testfinanzamt, durch Ihre ersetzen. Schlüssel einnahmen/ausgaben: siehe euer_xml.py EINNAHMEN/AUSGABEN; "
                        "rechtsform 120 Gewerbe, 140 freie Berufe, 150 sonstige Selbständige; "
                        "einkunftsart 1 LuF, 2 Gewerbe, 3 selbständig; inhaber 1 Person A, 2 Person B, 3 beide"}


def main():
    import eric_lib
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("json", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--pdf")
    ap.add_argument("--echt", action="store_true", help="without test marker (still only checked, not sent)")
    ap.add_argument("--vorlage", action="store_true")
    a = ap.parse_args()
    if a.vorlage:
        print(json.dumps(vorlage(), indent=1, ensure_ascii=False))
        return 0
    if not a.json:
        ap.error("JSON-Datei fehlt")
    with open(a.json, encoding="utf-8") as f:
        d = json.load(f)
    eric = eric_lib.Eric(os.environ.get("ERIC_HOME", os.path.expanduser("~/eric")))
    full, res = generate(eric, d, a.echt, a.pdf)
    if a.out:
        fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(full)
    print(json.dumps({k: v for k, v in res.items() if k not in ("plausi", "schema")}, indent=1, ensure_ascii=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
