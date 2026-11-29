#!/usr/bin/env python3
"""Build the Bavarian property tax declaration (ELSTER datenart GrundsteuerBY, form E88 v2).

  python3 gst_by_xml.py DATA.json                 # one XML per unit -> <DATA dir>/grundsteuer_by/<key>.xml
  python3 gst_by_xml.py DATA.json --validate      # ... and check against the XSD and through ERiC
  python3 gst_by_xml.py DATA.json --unit etw2     # only this unit

DATA.json holds the private input (owners, IdNr, parcels, units); it never belongs in the repo.
One XML is written per wirtschaftliche Einheit (for condominiums: per flat). Every flat lists all
parcels of the WEG with its Miteigentumsanteil. Areas are rounded down to full m² (Art. 2 Abs. 5
BayGrStG); rooms that belong to a flat but are not living space (cellar, stairs) are not declared
(AEBayGrSt 3.2.1.2).

The element order follows GrundsteuerBY-2.xsd. The XSD is part of ERiC and is not shipped here:
it is embedded in lib/plugins/libcheckGrundsteuerBY.so; point GST_BY_XSD_DIR at an extracted copy
(GrundsteuerBY-2.xsd) for the local schema check. Always generated with the test merker.
"""
import json
import os
import sys
import xml.etree.ElementTree as ET
from xml.dom import minidom

ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"
E88_NS = "http://finkonsens.de/elster/elstererklaerung/grundsteuerby/e88/v2"
DATENART = "GrundsteuerBY"
DATENART_VERSION = "GrundsteuerBY_2"   # name ERiC expects for EricCheckXML / EricBearbeiteVorgang
TEST_MERKER = "700000004"
XSD_DIR = os.environ.get("GST_BY_XSD_DIR", os.path.expanduser("~/eric-schemas/GrundsteuerBY-2"))


def sub(parent, tag, text):
    """Append the leaf <tag>text</tag>; an empty value (None, "") is skipped (returns None)."""
    text = "" if text is None else str(text).strip()
    if not text:
        return None
    el = ET.SubElement(parent, tag)
    el.text = text
    return el


def group(parent, tag, *leaves):
    """Append <tag> with the given (field, value) leaves, or nothing if all values are empty."""
    if not any(v not in (None, "") for _, v in leaves):
        return None
    g = ET.SubElement(parent, tag)
    for f, v in leaves:
        sub(g, f, v)
    return g


def gw1(d, u, persons):
    g = ET.Element("GW1")
    group(g, "Ang_Feststellung", ("E7401313", d["feststellung"]), ("E7401310", "2"))
    group(g, "Lage", ("E7401124", u["street"]), ("E7401125", u["house_no"]),
          ("E7401126", u.get("house_suffix")), ("E7401131", u.get("zusatz")),
          ("E7401121", persons[d["sender"]]["zip"] if not u.get("zip") else u["zip"]),
          ("E7401122", u.get("city", d["gemeinde"])))
    group(g, "Eigentumsverh", ("E7401340", u["eigentumsverh"]))
    first_addr = None
    for nr, (pkey, num, den) in enumerate(u["owners"], 1):
        p = persons[pkey]
        addr = (p["street"], p["house_no"], p["zip"], p["city"])
        # spouses with the same address: the address is given for the first person only (ERiC hint)
        same = u["eigentumsverh"] == "4" and nr > 1 and addr == first_addr
        first_addr = first_addr or addr
        e = ET.SubElement(g, "Eigentuemer")
        for f, v in (("Beteiligter", nr), ("E7404510", p["anrede"]), ("E7404513", p["first_name"]),
                     ("E7404511", p["name"]), ("E7404518", p["birth"]), ("E7404519", p["idnr"])):
            sub(e, f, v)
        if not same:
            for f, v in zip(("E7404524", "E7404525", "E7404540", "E7404522"), addr):
                sub(e, f, v)
        sub(e, "E7404573", p.get("stnr_elster"))   # income tax number, 13 digit ELSTER format
        group(e, "Anteil", ("E7404570", num), ("E7404571", den))
    # a corrected declaration (§ 153 AO) has no own "Grund der Feststellung" in E88 v2: it is the
    # same Hauptfeststellung again, with the corrections spelled out in the supplementary details
    if u.get("ergaenzung"):
        # E7411707 (tick box) is not supported for the 2022 declarations (ERiC rule formalePruefung)
        tick = "1" if int(d["zeitraum"]) > 2022 else None
        group(g, "Erg_Angaben", ("E7411707", tick), ("E7486500", d.get("erg_grund", "3")),
              ("E7411702", u["ergaenzung"][:999]))
    ev = u.get("empfangsv")
    if ev:
        p = persons[ev]
        e = ET.SubElement(g, "Empfangsv")
        for f, v in (("E7404610", p["anrede"]), ("E7404613", p["first_name"]), ("E7404611", p["name"]),
                     ("E7404624", p["street"]), ("E7404625", p["house_no"]), ("E7404640", p["zip"]),
                     ("E7404622", p["city"]), ("E7412201", p.get("phone"))):
            sub(e, f, v)
        if u["eigentumsverh"] == "6":
            sub(e, "E7412901", "1")   # authorised by all co-owners: only for a Bruchteilsgemeinschaft
    return g


def gw2(d, u):
    g = ET.Element("GW2")
    grund = ET.SubElement(g, "Ang_Grund")
    auf = ET.SubElement(grund, "Aufstellung")
    group(auf, "Ang_Gemeinde", ("E7423510", d["gemeinde"]))
    flur = ET.SubElement(auf, "Ang_GemarkungFlur")
    num, den = u["mea"]
    total = 0
    for nr, f in enumerate(d["flurstuecke"], 1):
        x = ET.SubElement(flur, "GemarkungFlur")
        for tag, v in (("FlurstueckNr", nr), ("E7423516", int(f["flaeche"])), ("E7423511", f["gemarkung"]),
                       ("E7423514", f["zaehler"]), ("E7423515", f.get("nenner")),
                       ("E7423512", f.get("grundbuchblatt")), ("E7423517", num), ("E7423518", den)):
            sub(x, tag, v)
        total += int(f["flaeche"])
    group(auf, "Sum", ("E7423562", total))
    group(grund, "Gesamt_Sum", ("E7421801", total))
    wohn = ET.SubElement(g, "Ang_Wohn")
    w = ET.SubElement(wohn, "Ang_WohnEinz")
    sub(w, "E7423611", u["label"])
    wf, nf = int(u.get("wohnflaeche") or 0), int(u.get("nutzflaeche") or 0)
    sub(w, "E7423615", wf or None)
    sub(w, "E7423616", nf or None)
    group(wohn, "Sum", ("E7423501", wf + nf))
    return g


def vorsatz(d, u, persons, ewaz):
    s = persons[d["sender"]]
    v = ET.Element("Vorsatz")
    # no ID / IDEhefrau: ERiC allows them only for the income tax return (rule Vorsatzdaten_ID_nicht_erlaubt)
    for f, val in (("Unterfallart", "88"), ("Vorgang", "01"), ("Aktenzeichen", ewaz),
                   ("Zeitraum", d["zeitraum"]), ("AbsName", f"{s['first_name']} {s['name']}"),
                   ("AbsStr", f"{s['street']} {s['house_no']}"), ("AbsPlz", s["zip"]), ("AbsOrt", s["city"]),
                   ("Copyright", "(C) 2026 gerontec taxsoma"), ("OrdNrArt", "A")):
        sub(v, f, val)
    r = ET.SubElement(v, "Rueckuebermittlung")
    sub(r, "Bescheid", "2")
    return v


def e88(d, u, ewaz):
    persons = d["persons"]
    root = ET.Element("E88", {"xmlns": E88_NS, "version": "2"})
    root.append(gw1(d, u, persons))
    root.append(gw2(d, u))
    root.append(vorsatz(d, u, persons, ewaz))
    return root


def datenteil(d, u, ewaz):
    top = ET.Element("Elster", {"xmlns": ELSTER_NS})
    nb = ET.SubElement(ET.SubElement(top, "DatenTeil"), "Nutzdatenblock")
    nh = ET.SubElement(nb, "NutzdatenHeader", version="11")
    ET.SubElement(nh, "NutzdatenTicket").text = "1"
    ET.SubElement(nh, "Empfaenger", id="F").text = d["bufa"]
    ET.SubElement(nb, "Nutzdaten").append(e88(d, u, ewaz))
    return minidom.parseString(ET.tostring(top, encoding="unicode")).toprettyxml(indent="  ")


def xsd_check(xml_text):
    """Validate the E88 element against the extracted XSD; returns a list of errors ([] = ok)."""
    from lxml import etree
    path = os.path.join(XSD_DIR, "GrundsteuerBY-2.xsd")
    if not os.path.exists(path):
        return [f"no XSD at {path} (set GST_BY_XSD_DIR)"]
    schema = etree.XMLSchema(etree.parse(path))
    doc = etree.fromstring(xml_text.encode("utf-8"))
    el = doc.find(f".//{{{E88_NS}}}E88")
    ok = schema.validate(etree.ElementTree(el))
    return [] if ok else [f"line {e.line}: {e.message}" for e in schema.error_log]


def generate(eric, d, u, validate=False, testmerker=TEST_MERKER, daten_lieferant=None):
    """Full ELSTER XML for one unit. testmerker None = real transfer (only with an own
    manufacturer id); daten_lieferant defaults to ERiC's test value."""
    rc, ewaz = eric.make_elster_ewaz(u["aktenzeichen"], d["land"])
    if rc != 0:
        raise RuntimeError(f"Aktenzeichen {u['aktenzeichen']}: {ewaz}")
    body = datenteil(d, u, ewaz)
    kw = {"datenart": DATENART, "testmerker": testmerker}
    if daten_lieferant:
        kw["daten_lieferant"] = daten_lieferant
    rc, full = eric.create_th(body, **kw)
    if rc != 0:
        raise RuntimeError(f"EricCreateTH rc={rc}: {full[:500]}")
    result = None
    if validate:
        result = {"xsd": xsd_check(full) or "ok"}
        rc, out = eric.check_xml(full, DATENART_VERSION)
        result["eric_check"] = {"rc": rc, "result": out[:2000]}
        # plausibility checks (EricBearbeiteVorgang) need an own manufacturer id
        if rc == 0 and os.environ.get("ERIC_HERSTELLER_ID"):
            rc, out, _ = eric.process(full, DATENART_VERSION)
            result["plausi"] = {"rc": rc, "result": out[:4000]}
    return full, result


def main(argv):
    import eric_lib
    path = argv[1]
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    only = argv[argv.index("--unit") + 1] if "--unit" in argv else None
    eric = eric_lib.Eric(os.environ.get("ERIC_HOME", os.path.expanduser("~/eric")))
    out_dir = os.path.join(os.path.dirname(os.path.abspath(path)), "grundsteuer_by")
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    for u in d["units"]:
        if only and u["key"] != only:
            continue
        full, res = generate(eric, d, u, "--validate" in argv)
        out = os.path.join(out_dir, f"{u['key']}.xml")
        with open(out, "w", encoding="utf-8") as f:
            f.write(full)
        os.chmod(out, 0o600)
        print("written", out, len(full), "bytes")
        if res:
            print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv)
