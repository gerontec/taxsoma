#!/usr/bin/env python3
"""Permission to fetch another person's receipts (Abrufberechtigung, e.g. for the spouse).

ELSTER keeps the right "AbrufEBelege" per Datenabrufer (the certificate owner) and Dateninhaber
(the person whose receipts are fetched); it does not belong to a program. Procedure ElsterBRM,
schemas in the ERiC plugin checkVaSt:

  SpezRechtAntrag        request the right for a tax id + birthday -> open request (AntragsID);
                         the Dateninhaber receives a letter with a Freischaltcode
  SpezRechtFreischaltung the Datenabrufer activates the open request with that code
  SpezRechtListe         all requests of the sender (open, genehmigt, abgelaufen ...)
  SpezRechtStorno        withdraw a request
With an ELSTER account of her own the Dateninhaber can also approve the request in Mein ELSTER.

  ERIC_HERSTELLER_ID=<id> python3 brm.py --cert <file.pfx> liste
  ... antrag --idnr <11 digits> --geburtstag JJJJ-MM-TT [--bis 9999-12-31] [--test]
  ... freischalten --antrag <AntragsID> --code <Freischaltcode> [--test]
  ... storno --antrag <AntragsID> [--test]
--test sends with the test marker: ELSTER's test system answers, no letter is sent, and for
a request it may return the Freischaltcode itself. Password: cert_pin (pass store).
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"
VERFAHREN = "ElsterBRM"
RECHT = "AbrufEBelege"
TESTMERKER = "700000004"  # 370000001 from the ElsterBRM examples is refused (080005232 wrong format)
VERSIONS = {"SpezRechtAntrag": "3", "SpezRechtFreischaltung": "1", "SpezRechtListe": "7",
            "SpezRechtStorno": "3"}


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def body(datenart, inner):
    return (f'<Elster xmlns="{ELSTER_NS}"><DatenTeil><Nutzdatenblock><NutzdatenHeader version="11">'
            f'<NutzdatenTicket>1</NutzdatenTicket><Empfaenger id="L">CS</Empfaenger></NutzdatenHeader>'
            f'<Nutzdaten><{datenart} version="{VERSIONS[datenart]}">{inner}</{datenart}></Nutzdaten>'
            f'</Nutzdatenblock></DatenTeil></Elster>')


def antrag_xml(idnr, geburtstag, bis="9999-12-31"):
    idnr = re.sub(r"\D", "", idnr or "")
    if len(idnr) != 11:
        raise ValueError("Steuer-ID: 11 Ziffern")
    dt.date.fromisoformat(geburtstag)
    dt.date.fromisoformat(bis)
    return body("SpezRechtAntrag", f"<DateninhaberIdNr>{idnr}</DateninhaberIdNr>"
                f"<DateninhaberGeburtstag>{geburtstag}</DateninhaberGeburtstag><Recht>{RECHT}</Recht>"
                f"<GueltigBis>{bis}</GueltigBis>"
                f"<Veranlagungszeitraum><Unbeschraenkt>true</Unbeschraenkt></Veranlagungszeitraum>")


def freischaltung_xml(antrags_id, code):
    if not antrags_id or not code:
        raise ValueError("AntragsID und Freischaltcode nötig")
    return body("SpezRechtFreischaltung", f"<AntragsID>{_esc(antrags_id)}</AntragsID>"
                f"<Freischaltcode>{_esc(code)}</Freischaltcode>")


def liste_xml():
    return body("SpezRechtListe", "")


def storno_xml(antrags_id):
    return body("SpezRechtStorno", f"<AntragsID>{_esc(antrags_id)}</AntragsID>")


def _esc(s):
    return str(s).strip().replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _flat(el):
    """Leaf texts of an element as a dict (local names; repeated names become lists)."""
    out = {}
    for e in el.iter():
        if e is el or len(e):
            continue
        k, v = _local(e.tag), (e.text or "").strip()
        out[k] = out[k] + [v] if isinstance(out.get(k), list) else ([out[k], v] if k in out else v)
    return out


def server_rc(root):
    for scope in ("NutzdatenHeader", "TransferHeader"):
        for h in (e for e in root.iter() if _local(e.tag) == scope):
            for r in (e for e in h.iter() if _local(e.tag) == "Rueckgabe"):
                code = next((e.text for e in r if _local(e.tag) == "Code"), "")
                text = next((e.text for e in r if _local(e.tag) == "Text"), "")
                return (code or "").strip(), (text or "").strip()
    return "", ""


def parse(server_xml):
    """Server answer -> {code, text, antworten: [...], antraege: [...]}."""
    root = ET.fromstring(server_xml.encode("utf-8"))
    code, text = server_rc(root)
    res = {"code": code, "text": text, "antworten": [], "antraege": []}
    for e in root.iter():
        n = _local(e.tag)
        if n in ("AntragAntwort", "FreischaltenAntwort", "StornoAntwort"):
            res["antworten"].append(dict(_flat(e), art=n))
        elif n in ("Antrag", "DateninhaberAntrag", "DatenabruferAntrag"):  # list entries
            typ = next((v for k, v in e.attrib.items() if k.endswith("}type")), "")
            res["antraege"].append(dict(_flat(e), art=typ.split(":")[-1] or n))
    return res


def send(eric, xml, datenart, cert, pin, test=False):
    """Wrap, validate and send one ElsterBRM request; returns parse() of the answer."""
    rc, full = eric.create_th(xml, datenart=datenart, verfahren=VERFAHREN,
                              testmerker=TESTMERKER if test else None)
    if rc != 0:
        raise RuntimeError(f"EricCreateTH rc={rc}: {str(full)[:300]}")
    rc, out, server = eric.process(full, datenart, send=True, cert=cert, pin=pin)
    res = None
    if server:
        try:
            res = parse(server)
        except ET.ParseError:
            pass
    if rc != 0:
        detail = f" | server {res['code']}: {res['text']}" if res else ""
        raise RuntimeError(f"rc={rc}: {(out or eric.error_text(rc))[:300]}{detail}")
    return res or {"code": "", "text": "", "antworten": [], "antraege": []}


def main(argv=None):
    import cert_pin
    import eric_lib
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cert", required=True)
    ap.add_argument("--test", action="store_true", help="test marker: ELSTER test system, no letter")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("liste")
    a = sub.add_parser("antrag")
    a.add_argument("--idnr", required=True)
    a.add_argument("--geburtstag", required=True)
    a.add_argument("--bis", default="9999-12-31")
    f = sub.add_parser("freischalten")
    f.add_argument("--antrag", required=True)
    f.add_argument("--code", required=True)
    s = sub.add_parser("storno")
    s.add_argument("--antrag", required=True)
    args = ap.parse_args(argv)
    xml, datenart = {
        "liste": lambda: (liste_xml(), "SpezRechtListe"),
        "antrag": lambda: (antrag_xml(args.idnr, args.geburtstag, args.bis), "SpezRechtAntrag"),
        "freischalten": lambda: (freischaltung_xml(args.antrag, args.code), "SpezRechtFreischaltung"),
        "storno": lambda: (storno_xml(args.antrag), "SpezRechtStorno"),
    }[args.cmd]()
    eric = eric_lib.Eric(os.environ.get("ERIC_HOME", os.path.expanduser("~/eric")))
    pin = cert_pin.get(eric, args.cert)
    print(json.dumps(send(eric, xml, datenart, args.cert, pin, args.test), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
