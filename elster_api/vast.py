#!/usr/bin/env python3
"""Fetch the annual certificates (Belegabruf, "vorausgefüllte Steuererklärung", VaSt) from ELSTER.

  ERIC_HERSTELLER_ID=<id> python3 vast.py --cert <file.pfx> --est-json ~/steuer/est2025.json
                                         [--idnr 11-digit ...] [--jahr 2025 ...] [--out DIR] [--batch]

What ELSTER holds for a tax id and year: Lohnsteuerbescheinigung (VaSt_LStB), Rentenbezugsmitteilung
(VaSt_RBM), Kranken-/Pflegeversicherung (VaSt_KVPV), Altersvorsorge (VaSt_AVOR), Lohnersatzleistung
(VaSt_LEL), personal data (VaSt_Pers1/2) and others.

Flow per tax id and year (ElsterDatenabholung, Datenart ElsterVaStDaten):
  1. Anfrage idnr + veranlagungsjahr -> list of receipt ids (belegart, size, hash)
  2. every id that is not on disk yet: Abholung -> encrypted package -> EricDekodiereDaten
  3. save <out>/<year>/<idnr last 4>_<belegart>_<id>.xml (mode 600) and index.json per year
Receipts already on disk are not fetched again, so it can run from a timer. Only the certificate
owner's own receipts are delivered unless ELSTER has a Berechtigung for the other tax id (spouse);
an error for one tax id does not stop the others.

Tax ids: --idnr, or general/person_*/idnr from --est-json. Years: --jahr, default the two
previous years (receipts arrive in the following year). Password: cert_pin (pass store); --batch never prompts.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

import cert_pin
import eric_lib
from postfach import find_all, request_body, safe

DATENART = "ElsterVaStDaten"
VERSION = "ElsterVaStDaten_32"
NO_PERMISSION = "080070313"   # server: "Sie besitzen nicht die benötigte Datenabrufberechtigung"


def save(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def server_rc(root):
    """(code, text) of the NutzdatenHeader (falls back to the TransferHeader)."""
    for scope in ("NutzdatenHeader", "TransferHeader"):
        for h in find_all(root, scope):
            for r in find_all(h, "Rueckgabe"):
                code = next((e.text for e in r if e.tag.endswith("Code")), "")
                text = next((e.text for e in r if e.tag.endswith("Text")), "")
                return (code or "").strip(), (text or "").strip()
    return "", ""


class Vast:
    def __init__(self, eric, cert, pin, out):
        self.eric, self.cert, self.pin, self.out = eric, cert, pin, out

    def send(self, inner):
        rc, full = self.eric.create_th(request_body(inner), datenart=DATENART,
                                       verfahren="ElsterDatenabholung", testmerker=None)
        if rc != 0:
            raise RuntimeError(f"EricCreateTH rc={rc}: {full[:300]}")
        rc, out, server = self.eric.process(full, VERSION, send=True, cert=self.cert, pin=self.pin)
        if rc != 0:
            detail = ""
            if server:
                try:
                    code, text = server_rc(ET.fromstring(server.encode("utf-8")))
                    detail = f" | server {code}: {text}"
                except ET.ParseError:
                    pass
            raise RuntimeError(f"rc={rc}: {(out or self.eric.error_text(rc))[:300]}{detail}")
        return ET.fromstring(server.encode("utf-8"))

    def list_ids(self, idnr, year):
        root = self.send(f'<Anfrage idnr="{idnr}" veranlagungsjahr="{year}"/>')
        code, text = server_rc(root)
        ids = [{"id": e.get("id") or (e.text or "").strip(), "belegart": e.get("belegart") or "Beleg",
                "groesse": e.get("groesse"), "hashwert": e.get("hashwert"),
                "schemaversion": e.get("schemaversion")} for e in find_all(root, "Id")]
        return ids, code, text

    def fetch(self, idnr, year, beleg_id):
        root = self.send(f'<Abholung id="{beleg_id}" idnr="{idnr}" veranlagungsjahr="{year}"/>')
        pkg = "".join((e.text or "") for e in find_all(root, "Datenpaket"))
        pkg = re.sub(r"\\r\\n|\s", "", pkg)
        if not pkg:
            code, text = server_rc(root)
            raise RuntimeError(f"no Datenpaket (server {code}: {text})")
        rc, plain = self.eric.decode(pkg, self.cert, self.pin)
        if rc != 0:
            raise RuntimeError(f"EricDekodiereDaten rc={rc}: {plain}")
        return plain

    def run(self, idnr, year):
        ydir = os.path.join(self.out, str(year))
        os.makedirs(ydir, mode=0o700, exist_ok=True)
        index_path = os.path.join(ydir, "index.json")
        index = {}
        if os.path.exists(index_path):
            with open(index_path, encoding="utf-8") as f:
                index = json.load(f)
        tag = f"idnr …{idnr[-4:]} {year}"
        try:
            ids, code, text = self.list_ids(idnr, year)
        except Exception as e:
            if NO_PERMISSION in str(e):
                # other person's tax id without a Berechtigung: expected, not an error
                print(f"{tag}: keine Datenabrufberechtigung ({NO_PERMISSION}), übersprungen")
                return 0, 0
            print(f"{tag}: Anfrage failed: {e}")
            return 0, 1
        print(f"{tag}: {len(ids)} Beleg(e) bei ELSTER ({code} {text})")
        new = errors = 0
        for b in ids:
            name = f"{idnr[-4:]}_{safe(b['belegart'])}_{safe(b['id'])}.xml"
            path = os.path.join(ydir, name)
            if os.path.exists(path):
                continue
            try:
                save(path, self.fetch(idnr, year, b["id"]))
            except Exception as e:
                errors += 1
                print(f"   {b['belegart']} {b['id']}: {e}")
                continue
            new += 1
            index[b["id"]] = dict(b, idnr_last4=idnr[-4:], datei=name,
                                  abgeholt=dt.datetime.now().isoformat(timespec="seconds"))
            print(f"   neu: {b['belegart']} -> {path}")
        if new:
            save(index_path, json.dumps(index, ensure_ascii=False, indent=1))
        return new, errors


def idnrs_from_est(path):
    with open(os.path.expanduser(path), encoding="utf-8") as f:
        general = json.load(f).get("general", {})
    return [p["idnr"] for k, p in sorted(general.items())
            if k.startswith("person_") and isinstance(p, dict) and p.get("idnr")]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cert", required=True, help="ELSTER certificate file (.pfx)")
    ap.add_argument("--idnr", action="append", default=[], help="tax id (repeatable)")
    ap.add_argument("--est-json", help="take the tax ids from general/person_*/idnr of this file")
    ap.add_argument("--jahr", action="append", type=int, default=[], help="tax year (repeatable)")
    ap.add_argument("--out", default="~/steuer/belege", help="output directory (default ~/steuer/belege)")
    ap.add_argument("--batch", action="store_true", help="never prompt (password must be in pass)")
    args = ap.parse_args()

    if not os.environ.get("ERIC_HERSTELLER_ID"):
        sys.exit("ERIC_HERSTELLER_ID is required")
    idnrs = list(args.idnr) + (idnrs_from_est(args.est_json) if args.est_json else [])
    idnrs = [i for n, i in enumerate(idnrs) if re.fullmatch(r"\d{11}", i) and i not in idnrs[:n]]
    if not idnrs:
        sys.exit("no tax id (--idnr or --est-json)")
    now = dt.date.today().year
    years = args.jahr or [now - 1, now - 2]
    cert = os.path.expanduser(args.cert)
    out = os.path.expanduser(args.out)
    os.makedirs(out, mode=0o700, exist_ok=True)

    eric = eric_lib.Eric(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
    pin = cert_pin.get(eric, cert, interactive=not args.batch)
    vast = Vast(eric, cert, pin, out)
    total_new = total_err = 0
    for year in years:
        for idnr in idnrs:
            n, e = vast.run(idnr, year)
            total_new, total_err = total_new + n, total_err + e
    print(f"{total_new} neue Beleg(e), {total_err} Fehler, Ablage {out}")
    sys.exit(1 if total_err else 0)


if __name__ == "__main__":
    main()
