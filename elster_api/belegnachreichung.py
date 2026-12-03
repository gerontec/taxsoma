#!/usr/bin/env python3
"""Send receipts to the tax office later (ElsterNachricht, Datenart Belegnachreichung v24, v25 prepared).

Schema (extracted from ERiC 44.3.6 libcheckElsterNachricht.so, 01.12.2026): Nutzdaten =
<Belegnachreichung> (Ordnungsbegriff, Persoenliche_Daten, Belege: Jahr, Zeitraum, Text,
Steuerarten) + <Anhaenge> (anhaenge/simple v3 for v24, v4 for v25). For this Datenart: at most 20 attachments, PDF only
(Dateityp application/pdf, at most 100 pages), at most 104857600 bytes per attachment, receipts
for the last 13 calendar years and the current one.

  ERIC_HERSTELLER_ID=<id> python3 belegnachreichung.py --est-json ~/steuer/est2025.json
          --cert <file.pfx> --jahr 2025 --beleg rechnung.pdf[=Bezeichnung] [--beleg ...]
          [--steuerart 0030] [--text-file erlaeuterung.txt] [--check-only] [--out DIR]

Steuerart (repeatable, default 0030 = Einkommensteuererklaerung): 0011 LSt-Ermaessigung,
0030 ESt, 2150 EUeR, 1810/1811 Feststellung, 1840 GewSt, 2190 Grundsteuer, 0200 USt-Jahr,
200 UStVA, 0010 LSt-Anmeldung, 1280 KapESt, 0610 KSt, 2160 E-Bilanz, 2180 § 13a, 1380 OSS.
Zeitraum: 19 = calendar year, 01-12 months, 41-44 quarters (only for monthly/quarterly returns).

PDFs go inline (Anhang/Dateiinhalt, base64). Only with --version 25 are PDFs larger than INLINE_MAX
uploaded with Otto to OTTER first (only when sending) and referenced by DateiReferenzId; Otto
rejects files that are too small, so inline is the normal case for scanned receipts.
Taxpayer, spouse, tax number and tax office come from general/* of the est JSON. The XML is
checked by ERiC first; with --check-only nothing is sent or uploaded. Sent XML (without the
base64 content), ERiC answer, server answer (Transferticket) and the ERiC PDF go to --out
(default ~/steuer/belegnachreichung, mode 600). Password: cert_pin (pass store).
"""
import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
import uuid
from xml.sax.saxutils import escape

import cert_pin
import eric_lib

ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"
DATENART = "Belegnachreichung"
# ERiC 44.3.6 ships v23, v24 and v25, but its plugin flags v25 with allowEchtfall = false (real
# cases end locally in rc 610001019, eric.log "Fuer ElsterNachricht/Belegnachreichung werden
# Echtfaelle nicht unterstuetzt!", checked 01.12.2026). v24 is therefore the default. v24 differs
# from v25: no Ordnungsbegriff/Bundesfinanzamtsnummer and Anhaenge v3 (inline content only, no
# DateiReferenzId, so no Otto). The version follows the loaded ERiC (v25 from ERiC 45 on).
SCHEMAS = {"24": {"anhaenge": "3", "bufa": False, "otto": False},
           "25": {"anhaenge": "4", "bufa": True, "otto": True}}
V = "24"


def use_version(v):
    global V, NS, NS_ANH, VERSION
    V = v
    NS = f"http://finkonsens.de/elster/elsternachricht/belegnachreichung/v{V}"
    NS_ANH = f"http://finkonsens.de/elster/anhaenge/simple/v{SCHEMAS[V]['anhaenge']}"
    VERSION = f"{DATENART}_{V}"


use_version(V)
STEUERARTEN = {"0011", "2160", "0030", "2150", "1810", "1811", "1840", "2180", "2190", "1280",
               "0610", "0010", "1380", "200", "0200"}
ZEITRAEUME = {"19", "41", "42", "43", "44"} | {f"{m:02d}" for m in range(1, 13)}
MAX_ANHAENGE, MAX_BYTES, MAX_SEITEN = 20, 104_857_600, 100
INLINE_MAX = 20 << 20  # above this size the PDF goes through Otto
BEZ_RE = re.compile(r"[ -~¡-£¥§ª-¬®-³µ¹-»¿-ÿŒœŠšŸŽž€]{1,50}")
OK = (0, 610001003)  # ok / ok with hints


def el(tag, value):
    return f"<{tag}>{escape(str(value))}</{tag}>" if value not in (None, "") else ""


def nice(name):
    """'georg' -> 'Georg'; names with any capital letter stay as they are."""
    return name.title() if isinstance(name, str) and name == name.lower() else name


def person(tag, p):
    return (f"<{tag}>" + (el("SteuerpflichtigerTyp", "NatPerson") if tag == "Person_A" else "")
            + el("Vorname", nice(p.get("first_name"))) + el("Name", nice(p.get("name")))
            + el("Identifikationsnummer", p.get("idnr")) + el("Geburtsdatum", p.get("birth"))
            + f"</{tag}>")


def pdf_pages(path):
    try:
        import pypdf
        return len(pypdf.PdfReader(path).pages)
    except ImportError:
        with open(path, "rb") as f:
            return len(re.findall(rb"/Type\s*/Page(?!s)", f.read()))


def load_belege(specs):
    """--beleg file[=Bezeichnung] -> list of dicts; checks the Belegnachreichung limits."""
    belege, seen = [], set()
    for spec in specs:
        path, _, bez = spec.partition("=")
        path = os.path.expanduser(path)
        name = os.path.basename(path)
        bez = bez or os.path.splitext(name)[0].replace("_", " ")
        with open(path, "rb") as f:
            head = f.read(5)
        size = os.path.getsize(path)
        problems = []
        if head != b"%PDF-":
            problems.append("not a PDF (only application/pdf allowed)")
        if size > MAX_BYTES:
            problems.append(f"{size} bytes > {MAX_BYTES}")
        if not problems and pdf_pages(path) > MAX_SEITEN:
            problems.append(f"more than {MAX_SEITEN} pages")
        if not BEZ_RE.fullmatch(bez):
            problems.append(f"Bezeichnung {bez!r}: 1-50 characters of the ELSTER character set")
        if bez in seen:
            problems.append(f"Bezeichnung {bez!r} used twice (must be unique)")
        if len(name) < 5 or re.search(r'[*?\\/:"<>|]', name):
            problems.append(f"file name {name!r} not allowed")
        if problems:
            sys.exit(f"{spec}: " + "; ".join(problems))
        seen.add(bez)
        belege.append({"path": path, "name": name, "bez": bez, "size": size})
    if not 1 <= len(belege) <= MAX_ANHAENGE:
        sys.exit(f"1 to {MAX_ANHAENGE} receipts (--beleg) required")
    return belege


def anhang(b, inline=True):
    """inline: base64 content; otherwise b['ref'] (Otto object id) + size."""
    if b.get("ref"):
        data = el("DateiReferenzId", b["ref"]) + el("DateiReferenzGroesseInByte", b["size"])
    elif inline:
        with open(b["path"], "rb") as f:
            data = el("Dateiinhalt", base64.b64encode(f.read()).decode())
    else:
        data = "<Dateiinhalt>…</Dateiinhalt>"
    # DateinameMitErweiterung is in the schema but rejected for this Datenart (formalePruefung)
    return ("<Anhang>" + el("Dateibezeichnung", b["bez"])
            + el("Dateityp", "application/pdf") + data + "</Anhang>")


def build(eric, est, jahr, steuerarten, zeitraum, text, belege, email=None, inline=True):
    g = est["general"]
    rc, stnr = eric.make_elster_stnr(g["tax_number"], g["tax_office_land"], g["tax_office_bufa"])
    if rc != 0:
        raise RuntimeError(f"Steuernummer: {stnr}")
    body = (f'<Belegnachreichung xmlns="{NS}" version="{V}">'
            + "<Ordnungsbegriff>" + el("Steuernummer", stnr)
            + (el("Bundesfinanzamtsnummer", g["tax_office_bufa"]) if SCHEMAS[V]["bufa"] else "")
            + "</Ordnungsbegriff>"
            + "<Persoenliche_Daten>" + person("Person_A", g["person_a"])
            + (person("Person_B", g["person_b"]) if g.get("person_b") else "") + "</Persoenliche_Daten>"
            + "<Belege>" + el("Jahr", jahr) + el("Zeitraum", zeitraum) + el("Text", text)
            + "".join(f"<Steuerarten>{el('Steuerart', s)}</Steuerarten>" for s in steuerarten)
            + "</Belege></Belegnachreichung>"
            + f'<Anhaenge xmlns="{NS_ANH}" version="{SCHEMAS[V]["anhaenge"]}">'
            # Rueckmeldung is mandatory with RueckmeldungGewuenscht = true (rules Anhaenge_15/_21)
            + "<Rueckmeldung>" + el("RueckmeldungGewuenscht", "true") + el("EmailRueckmeldung", email)
            + "</Rueckmeldung>"
            + "".join(anhang(b, inline) for b in belege) + "</Anhaenge>")
    return (f'<Elster xmlns="{ELSTER_NS}"><DatenTeil><Nutzdatenblock>'
            f'<NutzdatenHeader version="11"><NutzdatenTicket>1</NutzdatenTicket>'
            f'<Empfaenger id="F">{g["tax_office_bufa"]}</Empfaenger></NutzdatenHeader>'
            f'<Nutzdaten>{body}</Nutzdaten></Nutzdatenblock></DatenTeil></Elster>')


def write600(path, data, mode="w"):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        f.write(data or ("" if "b" not in mode else b""))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--est-json", required=True)
    ap.add_argument("--cert", required=True)
    ap.add_argument("--jahr", required=True, type=int, help="Veranlagungszeitraum, e.g. 2025")
    ap.add_argument("--steuerart", action="append", help="code, repeatable (default 0030 = ESt)")
    ap.add_argument("--zeitraum", help="19 = Kalenderjahr, 01-12, 41-44 (only for periodic returns)")
    ap.add_argument("--beleg", action="append", default=[], help="PDF file[=Bezeichnung], repeatable")
    ap.add_argument("--text-file", help="UTF-8 explanation, max 15000 characters")
    ap.add_argument("--email-rueckmeldung", help="mail address for the attachment check feedback")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--version", choices=sorted(SCHEMAS),
                    help="schema version (default: 25 with ERiC 45+, real cases released in 45.2; 24 with ERiC 44)")
    ap.add_argument("--out", default="~/steuer/belegnachreichung")
    args = ap.parse_args()
    if not os.environ.get("ERIC_HERSTELLER_ID"):
        sys.exit("ERIC_HERSTELLER_ID is required")
    steuerarten = args.steuerart or ["0030"]
    bad = [s for s in steuerarten if s not in STEUERARTEN] + (
        [args.zeitraum] if args.zeitraum and args.zeitraum not in ZEITRAEUME else [])
    if bad or len(set(steuerarten)) != len(steuerarten) or len(steuerarten) > 8:
        sys.exit(f"Steuerart/Zeitraum invalid or repeated: {bad or steuerarten}")
    text = None
    if args.text_file:
        with open(os.path.expanduser(args.text_file), encoding="utf-8") as f:
            text = f.read().strip()
        if len(text) > 15000:
            sys.exit("Text max 15000 characters")
    belege = load_belege(args.beleg)
    with open(os.path.expanduser(args.est_json), encoding="utf-8") as f:
        est = json.load(f)

    eric = eric_lib.Eric(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
    use_version(args.version or ("25" if eric_lib.plugin_major(eric, "checkElsterNachricht") >= 45 else "24"))
    print("Datenart", VERSION)
    lieferant = " ".join(filter(None, (nice(est["general"]["person_a"].get("first_name")),
                                       nice(est["general"]["person_a"].get("name")))))

    def make(inline=True):
        xml = build(eric, est, args.jahr, steuerarten, args.zeitraum, text, belege,
                    args.email_rueckmeldung, inline)
        rc, full = eric.create_th(xml, datenart=DATENART, verfahren="ElsterNachricht",
                                  testmerker=None, daten_lieferant=lieferant)
        if rc != 0:
            sys.exit(f"EricCreateTH rc={rc}: {full[:500]}")
        return full

    # check with placeholder references for files that will go through Otto
    for b in belege:
        if b["size"] > INLINE_MAX:
            if not SCHEMAS[V]["otto"]:
                sys.exit(f"{b['name']}: {b['size']} bytes > {INLINE_MAX} inline limit; "
                         f"v{V} has no DateiReferenzId (Otto only from v25) - split or compress the PDF")
            b["ref"] = str(uuid.uuid4())
    for b in belege:
        print(f"  {b['bez']}: {b['name']}, {b['size']} bytes, " + ("Otto" if b.get("ref") else "inline"))
    full = make()
    rc, out, _ = eric.process(full, VERSION)
    msgs = re.findall(r"<(FehlerRegelpruefung|Hinweis)>.*?<Text>(.*?)</Text>", out or "", re.S)
    print(f"check rc {rc}" + ("" if rc in OK else f" {eric.error_text(rc)}"))
    for kind, t in msgs:
        print(f"  {'Fehler' if kind.startswith('Fehler') else 'Hinweis'}: {t}")
    if rc not in OK and not msgs:
        print(out[:2000])
    if rc not in OK or args.check_only:
        sys.exit(0 if rc in OK else 1)

    cert = os.path.expanduser(args.cert)
    pin = cert_pin.get(eric, cert, interactive=False)
    if any(b.get("ref") for b in belege):
        import otto_lib
        otto = otto_lib.Otto(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
        try:
            for b in belege:
                if b.get("ref"):
                    b["ref"] = otto.upload(b["path"], cert, pin, os.environ["ERIC_HERSTELLER_ID"])
                    print(f"  Otto upload {b['name']}: {b['ref']}")
        finally:
            otto.close()
        full = make()

    outdir = os.path.expanduser(args.out)
    os.makedirs(outdir, mode=0o700, exist_ok=True)
    base = os.path.join(outdir, dt.datetime.now().strftime("%Y%m%d_%H%M%S_") + f"{args.jahr}_"
                        + "_".join(steuerarten))
    rc, out, srv = eric.process(full, VERSION, send=True, cert=cert, pin=pin, pdf=base + ".pdf")
    # the sent XML is kept without the base64 content (the PDFs are listed in .belege.json)
    write600(base + ".xml", re.sub(r"<Dateiinhalt>[^<]*</Dateiinhalt>", "<Dateiinhalt>…</Dateiinhalt>", full))
    write600(base + ".eric.xml", out)
    write600(base + ".server.xml", srv)
    write600(base + ".belege.json", json.dumps(
        [{k: b.get(k) for k in ("path", "name", "bez", "size", "ref")} for b in belege], indent=1,
        ensure_ascii=False))
    if os.path.exists(base + ".pdf"):
        os.chmod(base + ".pdf", 0o600)
    tk = re.search(r"<TransferTicket>([^<]+)", srv or "")
    print(f"send rc {rc}: " + (f"gesendet, Transferticket {tk.group(1)}" if rc == 0 and tk else eric.error_text(rc)))
    print(f"files: {base}.*")
    sys.exit(0 if rc == 0 and tk else 1)


if __name__ == "__main__":
    main()
