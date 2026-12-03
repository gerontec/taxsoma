#!/usr/bin/env python3
"""Send a free-text message to the tax office (ElsterNachricht, Datenart SonstigeNachrichten).

The version follows the loaded ERiC (pick_version): v23 from ERiC 45 on (real cases allowed since
45.2, attachments anhaenge/simple v4), v22 with ERiC 44 (v23 real cases end there in rc 610001019).
v22 differs from v23: no <Bundesfinanzamtsnummer>, the spouse needs an address, attachments v3.

  ERIC_HERSTELLER_ID=<id> python3 nachricht.py --est-json ~/steuer/est2025.json --cert <file.pfx>
          --betreff "..." --text-file brief.txt [--anhang datei.pdf[=Bezeichnung] ...]
          [--email adresse] [--check-only] [--out DIR]

--anhang (repeatable) adds PDF attachments as <Anhaenge> (anhaenge/simple v3, inline base64;
the schema allows them for SonstigeNachrichten v22, minOccurs 0). --email goes to <Rueckmeldung>.

Taxpayer, spouse, tax number and tax office come from general/* of the est JSON (tax_number,
tax_office_land, tax_office_bufa, person_a/person_b, address). The message is checked by ERiC
first; with --check-only nothing is sent. The sent XML, ERiC answer, server answer (Transferticket)
and the PDF printed by ERiC are written to --out (default ~/steuer/nachrichten, mode 600).
Password: cert_pin (pass store).
"""
import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
from xml.sax.saxutils import escape

import cert_pin
import eric_lib

ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"
DATENART = "SonstigeNachrichten"
# v22: Anhaenge v3, spouse with address. v23: Anhaenge v4, Bundesfinanzamtsnummer, spouse without
# address; real cases (Echtfall) only from ERiC 45 (release notes 45.2; ERiC 44 plugins reject them
# with rc 610001019). pick_version() chooses by the loaded checkElsterNachricht plugin.
SCHEMAS = {"22": {"anhaenge": "3"}, "23": {"anhaenge": "4"}}
V = "22"


def use_version(v):
    global V, NS, NS_ANH, VERSION
    V = v
    NS = f"http://finkonsens.de/elster/elsternachricht/sonstigenachrichten/v{V}"
    NS_ANH = f"http://finkonsens.de/elster/anhaenge/simple/v{SCHEMAS[V]['anhaenge']}"
    VERSION = f"{DATENART}_{V}"


def pick_version(eric):
    use_version("23" if eric_lib.plugin_major(eric, "checkElsterNachricht") >= 45 else "22")
    return VERSION


use_version(V)


def el(tag, value):
    return f"<{tag}>{escape(str(value))}</{tag}>" if value not in (None, "") else ""


def nice(name):
    """'georg' -> 'Georg'; names with any capital letter stay as they are."""
    return name.title() if isinstance(name, str) and name == name.lower() else name


def person(tag, p, addr):
    a = ""
    if addr:
        a = ("<Adresse><StrAdrInl>" + el("Strasse", addr.get("street")) + el("Hausnummer", addr.get("house_no"))
             + el("Postleitzahl", addr.get("zip")) + el("Ort", addr.get("city")) + "</StrAdrInl></Adresse>")
    return (f"<{tag}>" + (el("SteuerpflichtigerTyp", "NatPerson") if tag == "Steuerpflichtiger" else "")
            + el("IdNr", p.get("idnr")) + el("Name", nice(p.get("name"))) + el("Vorname", nice(p.get("first_name")))
            + a + f"</{tag}>")


def anhaenge(files, email=None):
    """<Anhaenge> block like belegnachreichung.py: Rueckmeldung + one <Anhang> per PDF (inline base64)."""
    if not files:
        return ""
    parts = []
    for path, bez in files:
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode()
        parts.append("<Anhang>" + el("Dateibezeichnung", bez) + el("Dateityp", "application/pdf")
                     + el("Dateiinhalt", data) + "</Anhang>")
    return (f'<Anhaenge xmlns="{NS_ANH}" version="{SCHEMAS[V]["anhaenge"]}"><Rueckmeldung>'
            + el("RueckmeldungGewuenscht", "true") + el("EmailRueckmeldung", email)
            + "</Rueckmeldung>" + "".join(parts) + "</Anhaenge>")


def parse_anhang(spec):
    path, _, bez = spec.partition("=")
    path = os.path.expanduser(path)
    if not path.lower().endswith(".pdf") or not os.path.isfile(path):
        sys.exit(f"--anhang: PDF not found: {path}")
    return path, (bez or os.path.splitext(os.path.basename(path))[0])[:50]  # Dateibezeichnung max 50


def build(eric, est, betreff, text, files=(), email=None):
    g = est["general"]
    rc, stnr = eric.make_elster_stnr(g["tax_number"], g["tax_office_land"], g["tax_office_bufa"])
    if rc != 0:
        raise RuntimeError(f"Steuernummer: {stnr}")
    body = (f'<Nachricht xmlns="{NS}" version="{V}">' + el("Steuernummer", stnr)
            + (el("Bundesfinanzamtsnummer", g["tax_office_bufa"]) if int(V) >= 23 else "")
            + person("Steuerpflichtiger", g["person_a"], g.get("address"))
            + (person("Ehegatte", g["person_b"], g.get("address") if int(V) < 23 else None)
               if g.get("person_b") else "")
            + "<Inhalt>" + el("Betreff", betreff) + el("Text", text) + "</Inhalt></Nachricht>"
            + anhaenge(files, email))
    return (f'<Elster xmlns="{ELSTER_NS}"><DatenTeil><Nutzdatenblock>'
            f'<NutzdatenHeader version="11"><NutzdatenTicket>1</NutzdatenTicket>'
            f'<Empfaenger id="F">{g["tax_office_bufa"]}</Empfaenger></NutzdatenHeader>'
            f'<Nutzdaten>{body}</Nutzdaten></Nutzdatenblock></DatenTeil></Elster>')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--est-json", required=True)
    ap.add_argument("--cert", required=True)
    ap.add_argument("--betreff", required=True, help="subject, max 99 characters")
    ap.add_argument("--text-file", required=True, help="UTF-8 text, max 15000 characters")
    ap.add_argument("--anhang", action="append", default=[], help="PDF[=Bezeichnung], repeatable")
    ap.add_argument("--email", help="e-mail for the Rueckmeldung of the attachment receipt")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--out", default="~/steuer/nachrichten")
    args = ap.parse_args()
    if args.anhang and not args.email:
        sys.exit("--anhang needs --email (Rueckmeldung with e-mail is mandatory for attachments)")
    if not os.environ.get("ERIC_HERSTELLER_ID"):
        sys.exit("ERIC_HERSTELLER_ID is required")
    with open(os.path.expanduser(args.est_json), encoding="utf-8") as f:
        est = json.load(f)
    with open(os.path.expanduser(args.text_file), encoding="utf-8") as f:
        text = f.read().strip()
    if len(args.betreff) > 99 or len(text) > 15000:
        sys.exit("Betreff max 99, Text max 15000 characters")

    eric = eric_lib.Eric(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
    print("Datenart", pick_version(eric))
    cert = os.path.expanduser(args.cert)
    rc, full = eric.create_th(build(eric, est, args.betreff, text, [parse_anhang(a) for a in args.anhang], args.email), datenart=DATENART,
                              verfahren="ElsterNachricht", testmerker=None,
                              daten_lieferant=" ".join(filter(None, (nice(est["general"]["person_a"].get("first_name")),
                                                                     nice(est["general"]["person_a"].get("name"))))))
    if rc != 0:
        sys.exit(f"EricCreateTH rc={rc}: {full[:500]}")
    rc, out, _ = eric.process(full, VERSION)
    print(f"check rc {rc}" + ("" if rc in (0, 610001003) else f": {out[:1500]}"))
    if rc not in (0, 610001003) or args.check_only:
        sys.exit(0 if rc in (0, 610001003) else 1)

    pin = cert_pin.get(eric, cert, interactive=False)
    outdir = os.path.expanduser(args.out)
    os.makedirs(outdir, mode=0o700, exist_ok=True)
    base = os.path.join(outdir, dt.datetime.now().strftime("%Y%m%d_%H%M%S_") + re.sub(r"\W+", "_", args.betreff)[:40])
    rc, out, srv = eric.process(full, VERSION, send=True, cert=cert, pin=pin, pdf=base + ".pdf")
    for suffix, data in ((".xml", full), (".eric.xml", out), (".server.xml", srv)):
        fd = os.open(base + suffix, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data or "")
    if os.path.exists(base + ".pdf"):
        os.chmod(base + ".pdf", 0o600)
    tk = re.search(r"<TransferTicket>([^<]+)", srv or "")
    print(f"send rc {rc}: " + (f"gesendet, Transferticket {tk.group(1)}" if rc == 0 and tk else eric.error_text(rc)))
    print(f"files: {base}.*")
    sys.exit(0 if rc == 0 and tk else 1)


if __name__ == "__main__":
    main()
