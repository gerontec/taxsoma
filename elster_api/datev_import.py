#!/usr/bin/env python3
"""DATEV Buchungsstapel (EXTF, SKR04) -> Anlage V (Einkünfte aus Vermietung und Verpachtung).

  python3 datev_import.py EXTF_Buchungsstapel.csv            summary per Anlage V line
  python3 datev_import.py EXTF_...csv --json out.json        ... and save it
  python3 datev_import.py EXTF_...csv --check [--pdf p.pdf]  ... and let ERiC check an ESt XML that
                                                             contains this Anlage V (fictitious test
                                                             person, test merker, nothing is sent)

Every booking debits "Konto" and credits "Gegenkonto" (Soll/Haben-Kennzeichen S; H swaps them).
The balance of each SKR04 account goes to an Anlage V position (ACCOUNTS below); balance sheet
accounts (bank, deposits, fixed assets) are ignored, unknown accounts are reported and not used.
One object, all costs directly attributable ("Direkt" lines). Field numbers: ERiC field database.
"""
import csv
import io
import json
import os
import re
import sys
from collections import defaultdict

# Anlage V positions: (ELSTER field of the line, field of the sum line, label)
POSITIONS = {
    "miete": ("E0700201", "E0700206", "Mieteinnahmen Wohnungen (Z. 13/15)"),
    "umlagen": ("E0700501", None, "Umlagen, laufende Neben-/Betriebskosten (Z. 20)"),
    "afa": ("E0703306", "E0703511", "AfA Gebäude (Z. 33/35)"),
    "schuldzinsen": ("E0704508", "E0703406", "Schuldzinsen (Z. 46/48)"),
    "erhaltung": ("E0703911", "E0704412", "Erhaltungsaufwendungen, sofort abziehbar (Z. 55)"),
    "betriebskosten": ("E0707202", "E0704418", "Grundsteuer, Wasser, Heizung, Versicherung u. a. (Z. 73/75)"),
    "verwaltung": ("E0707502", "E0705515", "Verwaltungskosten (Z. 76/78)"),
    "sonstige": ("E0707902", "E0705607", "Sonstige Werbungskosten (Z. 80/82)"),
}
INCOME = ("miete", "umlagen")

# SKR04 account (or range "from-to") -> position; "ignore" = balance sheet account. Matches the
# defaults of the hv DATEV export; check the assignment with the tax adviser.
ACCOUNTS = {
    "4861": "miete", "4860": "umlagen",
    "6220-6229": "afa",
    "7300-7399": "schuldzinsen",
    "6450": "erhaltung", "6335": "erhaltung",
    "7680": "betriebskosten", "6320": "betriebskosten", "6325": "betriebskosten", "6330": "betriebskosten",
    "6340": "betriebskosten", "6345": "betriebskosten", "6400": "betriebskosten",
    "6825": "verwaltung", "6827": "verwaltung", "6830": "verwaltung", "6855": "verwaltung",
    "6300": "sonstige", "6350": "sonstige",
    "0000-0999": "ignore", "1000-1999": "ignore", "3000-3999": "ignore",
}


def position_of(acc):
    if acc in ACCOUNTS:
        return ACCOUNTS[acc]
    for k, v in ACCOUNTS.items():
        if "-" in k:
            lo, hi = k.split("-")
            if len(acc) == len(lo) and lo <= acc <= hi:
                return v
    return None


def _num(s):
    s = (s or "").strip()
    return float(s.replace(".", "").replace(",", ".")) if s else 0.0


def parse_extf(data):
    """data: bytes or path. Returns (header dict, list of booking dicts)."""
    if isinstance(data, str):
        with open(data, "rb") as f:
            data = f.read()
    text = data.decode("cp1252")
    rows = list(csv.reader(io.StringIO(text), delimiter=";", quotechar='"'))
    if not rows or rows[0][0] != "EXTF" or rows[0][3] != "Buchungsstapel":
        raise ValueError("kein DATEV-Buchungsstapel (EXTF … Buchungsstapel in Zeile 1 erwartet)")
    h = rows[0]
    head = {"formatversion": h[4], "berater": h[10], "mandant": h[11], "wj_beginn": h[12],
            "sachkontenlaenge": h[13], "datum_von": h[14], "datum_bis": h[15], "bezeichnung": h[16],
            "skr": h[26] if len(h) > 26 else ""}
    head["jahr"] = int(head["datum_von"][:4] or head["wj_beginn"][:4])
    cols = rows[1]
    idx = {c: i for i, c in enumerate(cols)}
    need = ["Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "Konto", "Gegenkonto (ohne BU-Schlüssel)", "Belegdatum"]
    miss = [c for c in need if c not in idx]
    if miss:
        raise ValueError("Spalten fehlen: " + ", ".join(miss))
    infos = [(idx[f"Beleginfo - Art {i}"], idx[f"Beleginfo - Inhalt {i}"]) for i in range(1, 9) if f"Beleginfo - Art {i}" in idx]
    g = lambda r, c: r[idx[c]] if c in idx and idx[c] < len(r) else ""
    out = []
    for r in rows[2:]:
        if not r or not any(r):
            continue
        amt = _num(g(r, need[0]))
        konto, gegen = g(r, "Konto").strip(), g(r, "Gegenkonto (ohne BU-Schlüssel)").strip()
        if g(r, "Soll/Haben-Kennzeichen").strip().upper() == "H":
            konto, gegen = gegen, konto
        bd = g(r, "Belegdatum").strip().zfill(4)
        out.append({"betrag": amt, "soll": konto, "haben": gegen, "datum": f"{bd[:2]}.{bd[2:4]}.{head['jahr']}",
                    "beleg": g(r, "Belegfeld 1"), "text": g(r, "Buchungstext"),
                    "info": {r[a]: r[b] for a, b in infos if b < len(r) and r[a]}})
    return head, out


def load_objekt(csv_path, res=None):
    """Object master data the Buchungsstapel cannot carry (location, Aktenzeichen laut
    Grundsteuermessbescheid, total living area): <name>_objekt.json next to the CSV, as written by the
    property management (format hv-anlage-v-objekt). Returns the object dict or None; with res it is
    stored in res["objekt"] and problems go to res["warnungen"]."""
    path = re.sub(r"\.csv$", "", csv_path, flags=re.I) + "_objekt.json"
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return apply_objekt(d, res, os.path.basename(path))


def apply_objekt(d, res=None, source="Objektangaben"):
    """Check object master data (format hv-anlage-v-objekt, from a file or the hv API) and store the
    single object in res["objekt"]; problems go to res["warnungen"]. Returns the object dict or None."""
    obs = d.get("objekte") or []
    warn = res["warnungen"] if res is not None else []
    if d.get("jahr") and res is not None and int(d["jahr"]) != res["jahr"]:
        warn.append(f"Objektangaben {source} sind für {d['jahr']}, der Buchungsstapel für {res['jahr']}.")
    if len(obs) != 1:
        warn.append(f"{source}: {len(obs)} Objekte, die Anlage V braucht genau eines - nicht übernommen.")
        return None
    o = obs[0]
    for k, t in (("aktenzeichen", "Aktenzeichen laut Grundsteuermessbescheid"), ("gesamtwohnflaeche", "Gesamtwohnfläche")):
        if not o.get(k):
            warn.append(f"Objektangaben: {t} fehlt (Stammdaten der Hausverwaltung).")
    if res is not None:
        res["objekt"] = o
    return o


def anlage_v(head, bookings):
    """Sums per Anlage V position (EUR, cent exact), per account, plus warnings."""
    bal = defaultdict(float)
    for b in bookings:
        bal[b["soll"]] += b["betrag"]
        bal[b["haben"]] -= b["betrag"]
    pos = {k: {"betrag": 0.0, "konten": {}} for k in POSITIONS}
    warn, ignored, unknown = [], {}, {}
    if head.get("skr") not in ("04", ""):
        warn.append(f"Kontenrahmen SKR{head['skr']}: die Zuordnung ist für SKR04 gemacht.")
    for acc, v in sorted(bal.items()):
        if abs(v) < 0.005:
            continue
        p = position_of(acc)
        if p is None:
            unknown[acc] = round(v, 2)
        elif p == "ignore":
            ignored[acc] = round(v, 2)
        else:
            val = -v if p in INCOME else v       # income: credit balance; costs: debit balance
            pos[p]["betrag"] += val
            pos[p]["konten"][acc] = round(val, 2)
    for acc, v in unknown.items():
        warn.append(f"Konto {acc} ({v:+.2f} €) ist keiner Zeile der Anlage V zugeordnet und wurde nicht übernommen.")
    if pos["umlagen"]["betrag"] < 0:
        warn.append("Umlagen sind insgesamt negativ (mehr erstattet als vereinnahmt): Zeile 20 bitte prüfen.")
    # single cost items for the explanation (Erhaltung needs them per invoice)
    erh = [b for b in bookings if position_of(b["soll"]) == "erhaltung"]
    for p in pos.values():
        p["betrag"] = round(p["betrag"], 2)
    einn = round(sum(pos[k]["betrag"] for k in INCOME), 2)
    wk = round(sum(v["betrag"] for k, v in pos.items() if k not in INCOME), 2)
    return {"jahr": head["jahr"], "bezeichnung": head["bezeichnung"], "mandant": head["mandant"],
            "buchungen": len(bookings), "positionen": pos, "einnahmen": einn, "werbungskosten": wk,
            "ueberschuss": round(einn - wk, 2), "ignoriert": ignored, "warnungen": warn,
            "erhaltung_einzeln": [{"datum": b["info"].get("Rechnungsdatum", b["datum"]), "text": b["text"],
                                   "aussteller": b["info"].get("Lieferant", ""), "betrag": b["betrag"]} for b in erh]}


def v_entries(res, objekt=None):
    """(vordruck, person, field, value) tuples of the Anlage V for est_xml.build_e10.
    objekt: {strasse, plz, ort, aktenzeichen, bezeichnung, wohnflaeche, gesamtwohnflaeche, lfd_nr,
    ferienwohnung, angehoerige, kurzfristig (1 = yes, 2 = no; default 2)}. Amounts in full euros."""
    o = objekt or {}
    P = res["positionen"]
    e = lambda f, v: ("V", None, f, v)
    eur = lambda v: int(round(v))
    out = [e("Laufende_Nummer_V", str(o.get("lfd_nr", 1))),
           e("E0700407", o.get("strasse")), e("E0700503", o.get("plz")), e("E0700504", o.get("ort")),
           e("E0700605", o.get("aktenzeichen")),
           # use of the object, 1 = yes / 2 = no; a property management lets long term: no, no, no
           e("E0700703", str(o.get("ferienwohnung", 2))), e("E0700704", str(o.get("angehoerige", 2))),
           e("E0700705", str(o.get("kurzfristig", 2))),
           e("E0700702", int(round(o["gesamtwohnflaeche"])) if o.get("gesamtwohnflaeche") else None)]   # Z. 11
    if P["miete"]["betrag"]:
        out += [e("E0701202", o.get("bezeichnung", "Wohnungen lt. Aufstellung")), e("E0700201", eur(P["miete"]["betrag"])),
                e("E0700206", eur(P["miete"]["betrag"]))]
        if o.get("wohnflaeche"):
            out.append(e("E0700302", float(o["wohnflaeche"])))
    if P["umlagen"]["betrag"] > 0:
        out.append(e("E0700501", eur(P["umlagen"]["betrag"])))
    out.append(e("E0701401", eur(P["miete"]["betrag"]) + max(eur(P["umlagen"]["betrag"]), 0)))
    if P["afa"]["betrag"]:
        out += [e("E0703304", "2"), e("E0703305", "lt. Anlagenverzeichnis (Hausverwaltung)"),
                e("E0703306", eur(P["afa"]["betrag"])), e("E0703511", eur(P["afa"]["betrag"]))]
    if P["schuldzinsen"]["betrag"]:
        out += [e("E0704507", "lt. Aufstellung"), e("E0704508", eur(P["schuldzinsen"]["betrag"])),
                e("E0703406", eur(P["schuldzinsen"]["betrag"]))]
    if P["erhaltung"]["betrag"]:
        n = len(res["erhaltung_einzeln"])
        out += [e("E0703707", f"Erhaltungsaufwand lt. Aufstellung ({n} Rechnungen)"), e("E0703708", "verschiedene"),
                e("E0703709", f"31.12.{res['jahr']}"), e("E0704410", eur(P["erhaltung"]["betrag"])),
                e("E0703911", eur(P["erhaltung"]["betrag"])), e("E0704412", eur(P["erhaltung"]["betrag"]))]
    for k, (f_einz, f_betr, f_sum) in {"betriebskosten": ("E0707201", "E0707202", "E0704418"),
                                       "verwaltung": ("E0707501", "E0707502", "E0705515"),
                                       "sonstige": ("E0707901", "E0707902", "E0705607")}.items():
        if P[k]["betrag"]:
            out += [e(f_einz, "lt. Aufstellung, Konten " + ", ".join(P[k]["konten"])), e(f_betr, eur(P[k]["betrag"])),
                    e(f_sum, eur(P[k]["betrag"]))]
    wk = sum(eur(P[k]["betrag"]) for k in POSITIONS if k not in INCOME)
    einn = eur(P["miete"]["betrag"]) + max(eur(P["umlagen"]["betrag"]), 0)
    out += [e("E0705701", wk), e("E0701601", einn - wk), e("E0701801", einn - wk)]
    return [x for x in out if x[3] not in (None, "")]


def _test_idnr(base="8601234578"):
    """11-digit tax id with a valid check digit (ISO 7064 MOD 11,10) - fictitious test person.
    In the first 10 digits exactly one digit occurs twice (here 8), the first is not 0."""
    p = 10
    for c in base:
        s = (int(c) + p) % 10 or 10
        p = (2 * s) % 11
    return base + str((11 - p) % 10)


def check(res, eric, objekt=None, pdf=None):
    """ERiC check of an ESt return (fictitious test person) that contains this Anlage V: schema check,
    plus the plausibility checks when ERIC_HERSTELLER_ID is set. pdf: path for an ERiC print preview."""
    import est_calc
    import est_xml
    year = res["jahr"]
    idnr = _test_idnr()
    objekt = objekt or res.get("objekt") or {"strasse": "Teststraße 1", "plz": "80333", "ort": "München"}
    general = {"person_a": {"idnr": idnr, "birth": "01.01.1970", "name": "Testfall", "first_name": "Anlage V",
                            "religion": "VD", "occupation": "Vermieter"},
               "person_b": {"idnr": ""},
               "address": {"street": "Teststraße", "house_no": "1", "zip": "80333", "city": "München"},
               "tax_office_bufa": "9198"}
    data = est_calc.Data({"general": general, "forms": []})
    a, adr = general["person_a"], general["address"]
    base = [("ESt1A", None, "E0100001", "X"), ("ESt1A", None, "E0100401", a["birth"]),
            ("ESt1A", None, "E0100201", a["name"]), ("ESt1A", None, "E0100301", a["first_name"]),
            ("ESt1A", None, "E0100402", est_xml.RELIGION[a["religion"]]), ("ESt1A", None, "E0100403", a["occupation"]),
            ("ESt1A", None, "E0101104", adr["street"]), ("ESt1A", None, "E0101206", adr["house_no"]),
            ("ESt1A", None, "E0100601", adr["zip"]), ("ESt1A", None, "E0100602", adr["city"]),
            ("ESt1A", None, "E0102102", "DE02120300000000202051"), ("ESt1A", None, "E0101601", "X")]   # example IBAN
    (rc, stnr13), = eric.batch([["make_elster_stnr", "198/815/08152", "91", "9198"]]) if hasattr(eric, "batch") \
        else [eric.make_elster_stnr("198/815/08152", "91", "9198")]
    if rc != 0:
        raise RuntimeError(f"test tax number: {stnr13}")
    body = est_xml.datenteil(year, stnr13, data=data, entries=base + v_entries(res, objekt))
    body = body.replace("<IDEhefrau></IDEhefrau>", "").replace("<IDEhefrau/>", "")
    kw = {"datenart": "ESt", "testmerker": est_xml.TEST_MERKER}
    rc, full = eric.batch([["create_th", body, kw]])[0] if hasattr(eric, "batch") else eric.create_th(body, **kw)
    if rc != 0:
        return {"ok": False, "rc": rc, "result": full[:3000], "step": "create_th"}
    rc, out = eric.check_xml(full, f"ESt_{year}")
    result = {"ok": rc == 0, "rc": rc, "result": out, "xml": full, "plausi": False}
    # plausibility checks of the tax administration (EricBearbeiteVorgang, validate + hints, never
    # send) need an own manufacturer id; the desktop client carries one (hersteller_id.txt)
    if rc == 0 and os.environ.get("ERIC_HERSTELLER_ID"):
        args = (full, f"ESt_{year}") + ((False, None, None, pdf) if pdf and not hasattr(eric, "batch") else ())
        rc, out, _ = eric.process(*args)
        # 610001003 ERIC_GLOBAL_HINWEISE: plausible, only hints (e.g. missing Aktenzeichen)
        result.update(ok=rc in (0, 610001003), hinweise=rc == 610001003, rc=rc, result=out, plausi=True,
                      pdf=pdf if pdf and os.path.exists(pdf) else None)
    return result


def fmt_summary(res):
    eur = lambda v: f"{v:>12,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    L = [f"Anlage V {res['jahr']} aus DATEV-Buchungsstapel „{res['bezeichnung']}“ ({res['buchungen']} Buchungen)", ""]
    for k, (_, _, label) in POSITIONS.items():
        p = res["positionen"][k]
        if p["betrag"]:
            L.append(f"  {label:<62} {eur(p['betrag'])}   Konten {', '.join(p['konten'])}")
    L += ["", f"  {'Summe Einnahmen (Z. 32)':<62} {eur(res['einnahmen'])}",
          f"  {'Summe Werbungskosten (Z. 83)':<62} {eur(res['werbungskosten'])}",
          f"  {'Überschuss (Z. 85)':<62} {eur(res['ueberschuss'])}"]
    o = res.get("objekt")
    if o:
        L.append(f"  Objekt: {o.get('strasse') or ''}, {o.get('plz') or ''} {o.get('ort') or ''} · Aktenzeichen "
                 f"{o.get('aktenzeichen') or '–'} · Wohnfläche {o.get('gesamtwohnflaeche') or '–'} m²")
    if res["ignoriert"]:
        L.append("  nicht übernommen (Bestandskonten): " + ", ".join(f"{k} {v:+.2f}" for k, v in res["ignoriert"].items()))
    L += [f"  ! {w}" for w in res["warnungen"]]
    return "\n".join(L)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    head, bk = parse_extf(sys.argv[1])
    res = anlage_v(head, bk)
    load_objekt(sys.argv[1], res)
    print(fmt_summary(res))
    if "--json" in sys.argv:
        out = sys.argv[sys.argv.index("--json") + 1]
        with open(out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        os.chmod(out, 0o600)
    if "--check" in sys.argv:
        import eric_lib
        wdir = os.environ.get("ERIC_WINE_DIR", os.path.expanduser("~/eric-win"))
        eric = (eric_lib.Eric(os.environ["ERIC_HOME"]) if os.environ.get("ERIC_HOME")
                else eric_lib.WineEric(wdir, os.path.join(wdir, "python", "python.exe")))
        pdf = sys.argv[sys.argv.index("--pdf") + 1] if "--pdf" in sys.argv else None
        r = check(res, eric, pdf=pdf)
        art = "Plausibilitätsprüfung (EricBearbeiteVorgang)" if r["plausi"] else "Schemaprüfung (EricCheckXML, keine Hersteller-ID)"
        print("\nERiC %s ESt_%d, Testfall, nichts gesendet: %s rc=%s" % (
            art, res["jahr"], ("OK mit Hinweisen" if r.get("hinweise") else "OK") if r["ok"] else "FEHLER", r["rc"]))
        if r["result"]:
            print(str(r["result"])[:6000])
