#!/usr/bin/env python3
"""Fetch your own ELSTER mailbox (ElsterDatenabholung, PostfachStatus/PostfachAnfrage).

  ERIC_HERSTELLER_ID=<id> python3 postfach.py --cert <file.pfx> [--out DIR] [--max N]
                                             [--von YYYY-MM-DD] [--alle-pakete] [--check-only]

Flow (read only, nothing is confirmed as fetched, PostfachBestaetigung is never sent):
  1. PostfachStatus  -> which kinds of data (Datenart) the mailbox holds and how many
  2. PostfachAnfrage -> the list of provisions (Bereitstellungen) per Datenart
  3. for the newest provision of every Datenart (all with --alle-pakete) the data package
     and attachments are downloaded from OTTER (Otto) and decrypted with the certificate
     (EricDekodiereDaten)

The certificate password (ERiC calls it PIN) comes from the pass store (cert_pin.py); only
when it is missing it is asked once, checked locally and saved there. Everything is written to --out (default ~/steuer/postfach/<time>)
with mode 600. --check-only builds and checks the requests locally without sending.
"""
import argparse
import base64
import datetime as dt
import os
import re
import sys
import xml.etree.ElementTree as ET

import cert_pin
import eric_lib
import otto_lib

ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"
DA_NS = "http://finkonsens.de/elster/elsterdatenabholung/v3"


def request_body(inner):
    return (f'<Elster xmlns="{ELSTER_NS}"><DatenTeil><Nutzdatenblock>'
            f'<NutzdatenHeader version="11"><NutzdatenTicket>1</NutzdatenTicket>'
            f'<Empfaenger id="L">CS</Empfaenger></NutzdatenHeader><Nutzdaten>'
            f'<Datenabholung xmlns="{DA_NS}" version="32">{inner}</Datenabholung>'
            f'</Nutzdaten></Nutzdatenblock></DatenTeil></Elster>')


def attrs(d):
    return "".join(f' {k}="{v}"' for k, v in d.items() if v)


def local(tag):
    return tag.rsplit("}", 1)[-1]


def find_all(root, name):
    return [e for e in root.iter() if local(e.tag) == name]


def child_text(el, name):
    for e in el.iter():
        if local(e.tag) == name:
            return (e.text or "").strip()
    return ""


def safe(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:80] or "x"


class Mailbox:
    def __init__(self, eric, cert, pin, out, check_only):
        self.eric, self.cert, self.pin, self.out, self.check_only = eric, cert, pin, out, check_only
        self.otto = None

    def save(self, name, data):
        path = os.path.join(self.out, name)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def send(self, datenart, inner, tag):
        rc, full = self.eric.create_th(request_body(inner), datenart=datenart,
                                       verfahren="ElsterDatenabholung", testmerker=None)
        if rc != 0:
            raise RuntimeError(f"EricCreateTH {datenart} rc={rc}: {full[:500]}")
        self.save(f"{tag}_request.xml", full)
        rc, out, server = self.eric.process(full, datenart + "_32", send=not self.check_only,
                                            cert=self.cert, pin=self.pin)
        self.save(f"{tag}_eric.xml", out or "")
        if server:
            self.save(f"{tag}_server.xml", server)
        if rc != 0:
            raise RuntimeError(f"{datenart} rc={rc}: {out[:1500]}")
        if self.check_only:
            print(f"{datenart}: local check ok (not sent)")
            return None
        return ET.fromstring(server.encode("utf-8"))

    def status(self, von):
        root = self.send("PostfachStatus", f"<PostfachStatus{attrs({'von': von})}/>", "1_status")
        if root is None:
            return {}
        kinds = {}
        for e in find_all(root, "DatenartBereitstellung"):
            kinds[e.get("name")] = int(e.get("anzahltreffer") or 0)
        return kinds

    def query(self, kinds, von, max_n):
        inner = "".join(f'<DatenartBereitstellung name="{k}"/>' for k in kinds)
        root = self.send("PostfachAnfrage",
                         f'<PostfachAnfrage{attrs({"von": von, "max": str(max_n)})}>{inner}</PostfachAnfrage>',
                         "2_anfrage")
        result = {}
        if root is None:
            return result
        for d in find_all(root, "DatenartBereitstellung"):
            items = []
            for b in find_all(d, "Bereitstellung"):
                meta = {m.get("name"): (m.text or "").strip() for m in find_all(b, "Meta")}
                pkg = next(iter(find_all(b, "Datenpaket")), None)
                items.append({
                    "id": b.get("id"), "groesse": b.get("groesse"), "meta": meta,
                    "paket": None if pkg is None else (child_text(pkg, "ReferenzId"),
                                                       int(child_text(pkg, "Groesse") or 0),
                                                       child_text(pkg, "Encoding")),
                    "anhaenge": [(child_text(a, "DateinameMitErweiterung") or child_text(a, "Dateibezeichnung"),
                                  child_text(a, "DateiReferenzId"), int(child_text(a, "DateiGroesse") or 0))
                                 for a in find_all(b, "Anhang")],
                })
            result[d.get("name")] = items
        return result

    def fetch(self, ref, size):
        if self.otto is None:
            self.otto = otto_lib.Otto(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
        return self.otto.download(ref, size, self.cert, self.pin)

    def decrypt(self, raw):
        """Packages are CMS encrypted for the certificate; try raw bytes as base64 and as is."""
        candidates = [base64.b64encode(raw)]
        if re.fullmatch(rb"[A-Za-z0-9+/=\s]+", raw.strip() or b"-"):
            candidates.insert(0, b"".join(raw.split()))
        for c in candidates:
            rc, out = self.eric.decode(c, self.cert, self.pin)
            if rc == 0:
                return out
        return None

    def download(self, kind, item):
        tag = f"3_{safe(kind)}_{safe(item['id'])}"
        files = []
        parts = []
        if item["paket"] and item["paket"][0]:
            parts.append(("paket", item["paket"][0], item["paket"][1]))
        parts += [(name or f"anhang{i}", ref, size) for i, (name, ref, size) in enumerate(item["anhaenge"]) if ref]
        for name, ref, size in parts:
            raw = self.fetch(ref, size)
            plain = self.decrypt(raw)
            if plain is None:
                files.append(self.save(f"{tag}_{safe(name)}.enc", raw) + "  (not decrypted)")
                continue
            ext = ".xml" if plain.lstrip()[:1] == b"<" else ".pdf" if plain[:4] == b"%PDF" else ""
            if not name.lower().endswith(ext):
                name += ext
            files.append(self.save(f"{tag}_{safe(name)}", plain))
        return files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cert", required=True, help="ELSTER certificate file (.pfx)")
    ap.add_argument("--out", help="output directory (default ~/steuer/postfach/<timestamp>)")
    ap.add_argument("--max", type=int, default=50, help="max provisions per query (default 50)")
    ap.add_argument("--von", help="only provisions from this date (YYYY-MM-DD)")
    ap.add_argument("--alle-pakete", action="store_true", help="download every provision, not only the newest")
    ap.add_argument("--check-only", action="store_true", help="local ERiC check only, nothing is sent")
    args = ap.parse_args()

    if not os.environ.get("ERIC_HERSTELLER_ID"):
        sys.exit("ERIC_HERSTELLER_ID is required")
    cert = os.path.expanduser(args.cert)
    if not os.path.exists(cert):
        sys.exit(f"certificate not found: {cert}")
    out = os.path.expanduser(args.out or os.path.join(
        "~/steuer/postfach", dt.datetime.now().strftime("%Y%m%d_%H%M%S")))
    os.makedirs(out, mode=0o700, exist_ok=True)
    eric = eric_lib.Eric(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
    pin = "" if args.check_only else cert_pin.get(eric, cert)
    box = Mailbox(eric, cert, pin, out, args.check_only)

    kinds = box.status(args.von)
    if args.check_only:
        box.query(["Bescheid"], args.von, args.max)
        print(f"requests in {out}")
        return
    print("Postfach:", ", ".join(f"{k} ({n})" for k, n in kinds.items()) or "leer")
    wanted = [k for k, n in kinds.items() if n]
    if not wanted:
        return
    found = box.query(wanted, args.von, args.max)
    for kind, items in found.items():
        print(f"\n{kind}: {len(items)} Bereitstellung(en)")
        for it in items:
            meta = ", ".join(f"{k}={v}" for k, v in it["meta"].items() if v)[:160]
            print(f"  {it['id']}  {it['groesse'] or '?'} B  {meta}")
        chosen = items if args.alle_pakete else items[:1]
        for it in chosen:
            try:
                for f in box.download(kind, it):
                    print("   ->", f)
            except Exception as e:  # keep going with the other kinds
                print(f"   download {it['id']} failed: {e}")
    print(f"\nall answers in {out}")


if __name__ == "__main__":
    main()
