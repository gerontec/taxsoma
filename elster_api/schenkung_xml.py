#!/usr/bin/env python3
"""Gift tax declaration (Schenkungsteuererklaerung, ElsterErklaerung Datenart Schenkungsteuer v5).

    ERIC_HERSTELLER_ID=<id> python3 schenkung_xml.py schenkung.json [--out datei.xml] [--echt]

Input (JSON, amounts in whole euro, dates YYYY-MM-DD):
  finanzamt        4-digit number of the inheritance tax office (Erbschaftsteuerfinanzamt) of the donor
  zeitpunkt        date of the gift; notar, urkunde: for notarised contracts
  zuwender         donor:  name, vorname, geburtsdatum, idnr, address {street, house_no, zip, city}
  erwerber         recipient: same + verwandtschaft (49-67, see erbst_calc.RELATIONS)
  traeger          who pays the tax: 1 recipient (default), 2 donor, 3 third party
  bank             {kontoinhaber, iban, bic, institut} for refunds
  weitere          earlier gifts from the same donor: 1 yes, 2 no (default), 3 not known
  gegenstaende     grundvermoegen {anzahl, gesamtwert}, guthaben [{iban, name, wert}],
                   wertpapiere [{bezeichnung, geldinstitut, depot, wert}], bauspar [{nummer, kasse, wert}],
                   forderungen [{bezeichnung, schuldner, wert}], bargeld, edelmetalle, hausrat,
                   bewegliches, rechte (values)
  nebenkosten, steuerberatung   costs borne by the recipient
  vorschenkungen   [{art, wert, zeitpunkt}] within the last 10 years
  bemerkungen      free text
The XML carries the test marker unless --echt; check it with ERiC (Prüfen & Senden in taxsoma).
"""
import datetime as dt
import json
import sys
from xml.sax.saxutils import escape

DATENART, V = "Schenkungsteuer", "5"
VERSION = f"{DATENART}_{V}"
NS = f"http://finkonsens.de/elster/elstererklaerung/schenkungsteuer/v{V}"
ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"


def el(tag, value):
    return f"<{tag}>{escape(str(value))}</{tag}>" if value not in (None, "", [], {}) else ""


def wrap(tag, inner):
    return f"<{tag}>{inner}</{tag}>" if inner else ""


def date(v):
    if not v:
        return None
    return dt.date.fromisoformat(str(v)[:10]).strftime("%d.%m.%Y")


def euro(v):
    return None if v in (None, "") else str(int(round(float(v))))


def adrkette(a):
    if not a:
        return ""
    return ("<Adrkette><StrAdr>" + el("Str", a.get("street")) + el("HausNr", a.get("house_no"))
            + el("HausNrZu", a.get("house_no_extra")) + el("Plz", a.get("zip")) + el("Ort", a.get("city"))
            + "</StrAdr></Adrkette>")


def person(tag, p, finanzamt=None):
    ob = el("Finanzamt", p.get("finanzamt")) + el("IDNr", p.get("idnr")) + el("Steuernummer", p.get("steuernummer"))
    rel = wrap("Verwandtschaft", el("Verwandtschaftsverhaeltnis", p.get("verwandtschaft"))) if tag == "Erwerber" else ""
    return (f"<{tag}>" + el("Name", p.get("name")) + el("Vorname", p.get("vorname"))
            + el("Geburtsdatum", date(p.get("geburtsdatum"))) + adrkette(p.get("address"))
            + (f"<Ordnungsbegriff>{ob}</Ordnungsbegriff>" if ob else "") + rel + f"</{tag}>")


def liste(tag, flag, items, fields):
    """Group with Ja/Nein flag, Einzelangaben and Summe (Guthaben, Wertpapiere, ...)."""
    if not items:
        return ""
    rows = "".join("<Einzelangaben>" + "".join(el(x, i.get(k)) for x, k in fields) + el("Wert", euro(i.get("wert")))
                   + "</Einzelangaben>" for i in items)
    total = sum(int(round(float(i.get("wert") or 0))) for i in items)
    return f"<{tag}>{el(flag, 1)}{rows}<Sum>{el('Summe', total)}</Sum></{tag}>"


def gegenstaende(g):
    g = g or {}
    out = ""
    gv = g.get("grundvermoegen")
    if gv:
        out += ("<Grundvermoegen>" + el("MitVermInlEU", 1) + el("Anzahl", gv.get("anzahl", 1))
                + el("Gesamtwert", euro(gv.get("gesamtwert"))) + "</Grundvermoegen>")
    ueb = (liste("AndereAnteile", "MitAnteile", g.get("wertpapiere"),
                 [("Bezeichnung", "bezeichnung"), ("Geldinstitut", "geldinstitut"), ("DepotNr", "depot")])
           + liste("GuthabenGeldinstitut", "MitGuthaben", g.get("guthaben"),
                   [("IBAN", "iban"), ("Name", "name"), ("BIC", "bic")])
           + liste("Bausparguthaben", "MitBausparguthaben", g.get("bauspar"),
                   [("Bausparnummer", "nummer"), ("Bausparkasse", "kasse")])
           + liste("Kapitalforderungen", "MitKapitalforderungen", g.get("forderungen"),
                   [("Bezeichnung", "bezeichnung"), ("Schuldner", "schuldner")]))
    andere = ""
    for flag, value_tag, key in (("Zahlungsmittel", "WertZahlungsmittel", "bargeld"),
                                 ("Edelmetalle", "WertEdelmetalle", "edelmetalle"),
                                 ("Hausrat", "WertHausrat", "hausrat"),
                                 ("Bewegliches", "WertBewegliches", "bewegliches"),
                                 ("Rechte", "WertRechte", "rechte")):
        if g.get(key):
            andere += el(flag, 1) + el(value_tag, euro(g[key]))
    if andere:
        ueb += f"<AndereGeschenke>{andere}</AndereGeschenke>"
    if ueb:
        out += f"<Uebriges>{ueb}</Uebriges>"
    return f"<Gegenstaende>{out}</Gegenstaende>" if out else ""


def total_value(d):
    """Sum of all gifted values (input of erbst_calc)."""
    g = d.get("gegenstaende") or {}
    s = float((g.get("grundvermoegen") or {}).get("gesamtwert") or 0)
    for k in ("wertpapiere", "guthaben", "bauspar", "forderungen"):
        s += sum(float(i.get("wert") or 0) for i in g.get(k) or [])
    for k in ("bargeld", "edelmetalle", "hausrat", "bewegliches", "rechte"):
        s += float(g.get(k) or 0)
    return s


def nutzdaten(d):
    fa = str(d["finanzamt"])
    zp = el("Zeitpunkt", date(d.get("zeitpunkt"))) + el("NotarGericht", d.get("notar")) + el("Urkundenrollenummer", d.get("urkunde"))
    bank = d.get("bank") or {}
    bv = (el("Kontoinhaber", bank.get("kontoinhaber")) + el("IBAN", bank.get("iban")) + el("BIC", bank.get("bic"))
          + el("Geldinstitut", bank.get("institut")))
    sonst = (el("Traeger", d.get("traeger", 1)) + (f"<Bankverbindung>{bv}</Bankverbindung>" if bv else "")
             + wrap("WeitereSchenkungen", el("Weitere", d.get("weitere") or (1 if d.get("vorschenkungen") else 2))))
    nk = ""
    if d.get("nebenkosten"):
        nk += el("Nebenkosten", 1) + el("WertNebenkosten", euro(d["nebenkosten"]))
    if d.get("steuerberatung"):
        nk += el("Steuerberatungskosten", 1) + el("WertSteuerberatung", euro(d["steuerberatung"]))
    vor = "".join("<Einzelangaben>" + el("Art", v.get("art")) + el("Wert", euro(v.get("wert")))
                  + el("Zeitpunkt", date(v.get("zeitpunkt"))) + el("Finanzamt", v.get("finanzamt"))
                  + el("Steuernummer", v.get("steuernummer")) + "</Einzelangaben>" for v in d.get("vorschenkungen") or [])
    bem = d.get("bemerkungen")
    return (f'<Schenkungsteuer xmlns="{NS}" version="{V}"><Schenkungsteuererklaerung>' + el("Finanzamt", fa)
            + (f"<ZeitpunktSchenkung>{zp}</ZeitpunktSchenkung>" if zp else "")
            + person("Zuwender", d["zuwender"]) + person("Erwerber", d["erwerber"])
            + f"<Sonstiges>{sonst}</Sonstiges>" + gegenstaende(d.get("gegenstaende"))
            + (f"<Erwerbsnebenkosten>{nk}</Erwerbsnebenkosten>" if nk else "")
            + (f"<Vorschenkungen>{vor}</Vorschenkungen>" if vor else "")
            + (f"<Bemerkungen>{el('MitErgAngaben', 1)}{el('ErgAngaben', bem)}</Bemerkungen>" if bem else "")
            + "</Schenkungsteuererklaerung></Schenkungsteuer>")


def build(eric, d, echt=False, daten_lieferant=None):
    """Full ELSTER XML with TransferHeader (EricCreateTH)."""
    body = (f'<Elster xmlns="{ELSTER_NS}"><DatenTeil><Nutzdatenblock>'
            f'<NutzdatenHeader version="11"><NutzdatenTicket>1</NutzdatenTicket>'
            f'<Empfaenger id="F">{d["finanzamt"]}</Empfaenger></NutzdatenHeader>'
            f'<Nutzdaten>{nutzdaten(d)}</Nutzdaten></Nutzdatenblock></DatenTeil></Elster>')
    e = d.get("erwerber") or {}
    rc, full = eric.create_th(body, datenart=DATENART, verfahren="ElsterErklaerung",
                              testmerker=None if echt else "700000004",
                              daten_lieferant=daten_lieferant or " ".join(filter(None, (e.get("vorname"), e.get("name")))))
    if rc != 0:
        raise RuntimeError(f"EricCreateTH rc={rc}: {full[:500]}")
    return full


def generate(eric, d, echt=False, daten_lieferant=None):
    """Build and check: schema always, plausibility only with a Hersteller-ID (ERiC needs it).
    Returns (xml, result) with result = {ok, rc, text, plausi}."""
    import os
    full = build(eric, d, echt, daten_lieferant)
    rc, out = eric.check_xml(full, VERSION)
    res = {"ok": rc == 0, "schema_rc": rc, "schema": (out or "")[:4000]}
    if rc == 0 and os.environ.get("ERIC_HERSTELLER_ID"):
        rc2, out2, _ = eric.process(full, VERSION)
        res.update(ok=rc2 in (0, 610001003), rc=rc2,
                   text="plausibel" if rc2 in (0, 610001003) else eric.error_text(rc2), plausi=(out2 or "")[:6000])
    return full, res


def main():
    import argparse
    import os
    import eric_lib
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("json")
    ap.add_argument("--out")
    ap.add_argument("--echt", action="store_true", help="without test marker (real case)")
    a = ap.parse_args()
    with open(a.json, encoding="utf-8") as f:
        d = json.load(f)
    eric = eric_lib.Eric(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
    full = build(eric, d, a.echt)
    rc, out, _ = eric.process(full, VERSION)
    print(f"check rc {rc}: " + ("plausibel" if rc in (0, 610001003) else eric.error_text(rc)))
    if rc not in (0, 610001003):
        print(out[:3000])
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(full)
    sys.exit(0 if rc in (0, 610001003) else 1)


if __name__ == "__main__":
    main()
