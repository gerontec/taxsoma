#!/usr/bin/env python3
"""Fetch your own ELSTER mailbox (ElsterDatenabholung, PostfachStatus/PostfachAnfrage).

  ERIC_HERSTELLER_ID=<id> python3 postfach.py --cert <file.pfx> [--out DIR] [--max N]
                                             [--von YYYY-MM-DD] [--alle-pakete] [--check-only]
  ERIC_HERSTELLER_ID=<id> python3 postfach.py --cert <file.pfx> --archiv ~/steuer/archiv --batch

Flow (read only, nothing is confirmed as fetched, PostfachBestaetigung is never sent):
  1. PostfachStatus  -> which kinds of data (Datenart) the mailbox holds and how many
  2. PostfachAnfrage -> the list of provisions (Bereitstellungen) per Datenart
  3. for the newest provision of every Datenart (all with --alle-pakete) the data package
     and attachments are downloaded from OTTER (Otto); OTTO delivers them plain (PDF, XML,
     fixed-width text), CMS encrypted data would be decrypted (EricDekodiereDaten)

Archive mode (--archiv): ELSTER keeps provisions only until "verfuegbarbis" (e.g. 180 days for
USt-Bescheiddaten), the taxpayer must keep them for years. Every provision is stored for good in
<archiv>/<year>/<Datenart>_<id>_*.{pdf,xml,txt} with <Datenart>_<id>.meta.json and an index.json;
ids already archived are not fetched again, so it can run from a timer.

The certificate password (ERiC calls it PIN) comes from the pass store (cert_pin.py); only
when it is missing it is asked once, checked locally and saved there. Everything is written to --out (default ~/steuer/postfach/<time>)
with mode 600. --check-only builds and checks the requests locally without sending.
"""
import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
import tempfile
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
    def __init__(self, eric, cert, pin, out, check_only, otto_dir=None):
        self.eric, self.cert, self.pin, self.out, self.check_only = eric, cert, pin, out, check_only
        self.otto_dir = otto_dir  # folder with the Otto library; default ERIC_HOME or ~/eric
        self.otto = None

    def save(self, name, data):
        return save_file(os.path.join(self.out, name), data)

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
            self.otto = otto_lib.Otto(self.otto_dir or os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
        return self.otto.download(ref, size, self.cert, self.pin)

    def decrypt(self, raw):
        """Return the plain package. OTTO usually delivers plain data (PDF, XML, text); only CMS
        encrypted data (DER 0x30 0x80/0x82 or base64 "MI...") is decrypted with the certificate."""
        head = raw.lstrip()[:4]
        der = raw[:1] == b"\x30" and raw[1:2] in (b"\x80", b"\x82", b"\x83")
        if not (der or head.startswith(b"MI")):
            return raw
        candidates = [base64.b64encode(raw)] if der else [b"".join(raw.split())]
        for c in candidates:
            rc, out = self.eric.decode(c, self.cert, self.pin)
            if rc == 0:
                return out
        return None

    @staticmethod
    def extension(plain):
        if plain[:4] == b"%PDF":
            return ".pdf"
        if plain.lstrip()[:1] == b"<":
            return ".xml"
        if plain[:2] == b"PK":
            return ".zip"
        return ".txt"

    def download(self, kind, item, target=None, prefix=None):
        """Fetch package + attachments; returns the written paths. target/prefix default to the
        work directory and "3_<kind>_<id>"."""
        target = target or self.out
        prefix = prefix or f"3_{safe(kind)}_{safe(item['id'])}"
        files, parts = [], []
        if item["paket"] and item["paket"][0]:
            parts.append(("paket", item["paket"][0], item["paket"][1]))
        parts += [(name or f"anhang{i}", ref, size) for i, (name, ref, size) in enumerate(item["anhaenge"]) if ref]
        for name, ref, size in parts:
            raw = self.fetch(ref, size)
            plain = self.decrypt(raw)
            if plain is None:
                files.append(save_file(os.path.join(target, f"{prefix}_{safe(name)}.enc"), raw))
                continue
            ext = self.extension(plain)
            base, own = os.path.splitext(name)
            name = name if own.lower() == ext else base + ext if own else name + ext
            files.append(save_file(os.path.join(target, f"{prefix}_{safe(name)}"), plain))
        return files


def save_file(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def item_year(item):
    m = item["meta"]
    for key in ("veranlagungsjahr", "veranlagungszeitraum"):
        if re.fullmatch(r"\d{4}", m.get(key) or ""):
            return m[key]
    for key in ("bescheiddatum", "erstelldatum"):
        if re.match(r"\d{4}", m.get(key) or ""):
            return m[key][:4]
    return "ohne_jahr"


def archive(box, found, root):
    """Keep every provision for good: <root>/<year>/<kind>_<id>_*.{pdf,xml,txt} + .meta.json,
    index.json maps Bereitstellung id -> files. Ids already in the index are not fetched again."""
    index_path = os.path.join(root, "index.json")
    index = {}
    if os.path.exists(index_path):
        with open(index_path, encoding="utf-8") as f:
            index = json.load(f)
    new = errors = 0
    for kind, items in found.items():
        for it in items:
            if it["id"] in index:
                continue
            year_dir = os.path.join(root, item_year(it))
            os.makedirs(year_dir, mode=0o700, exist_ok=True)
            prefix = f"{safe(kind)}_{safe(it['id'])}"
            try:
                files = box.download(kind, it, year_dir, prefix)
            except Exception as e:  # keep the others, retry next run
                errors += 1
                print(f"   {kind} {it['id']}: {e}")
                continue
            meta = {"datenart": kind, "id": it["id"], "groesse": it["groesse"], "meta": it["meta"],
                    "archiviert": dt.datetime.now().isoformat(timespec="seconds"),
                    "dateien": [os.path.relpath(f, root) for f in files]}
            save_file(os.path.join(year_dir, prefix + ".meta.json"), json.dumps(meta, ensure_ascii=False, indent=1))
            index[it["id"]] = meta
            new += 1
            print(f"   neu archiviert: {kind} {item_year(it)} -> " + ", ".join(meta["dateien"]))
    if new:
        save_file(index_path, json.dumps(index, ensure_ascii=False, indent=1))
    return new, errors


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cert", required=True, help="ELSTER certificate file (.pfx)")
    ap.add_argument("--out", help="output directory (default ~/steuer/postfach/<timestamp>)")
    ap.add_argument("--max", type=int, default=50, help="max provisions per query (default 50)")
    ap.add_argument("--von", help="only provisions from this date (YYYY-MM-DD)")
    ap.add_argument("--alle-pakete", action="store_true", help="download every provision, not only the newest")
    ap.add_argument("--check-only", action="store_true", help="local ERiC check only, nothing is sent")
    ap.add_argument("--archiv", help="archive mode: keep every provision in this directory (e.g. ~/steuer/archiv),"
                                     " fetch only new ones; request/answer XMLs go to a temporary directory")
    ap.add_argument("--batch", action="store_true", help="never prompt (password must be in pass)")
    args = ap.parse_args()
    if args.von:
        args.von = args.von.replace("-", "")   # ELSTER date format JJJJMMTT

    if not os.environ.get("ERIC_HERSTELLER_ID"):
        sys.exit("ERIC_HERSTELLER_ID is required")
    cert = os.path.expanduser(args.cert)
    if not os.path.exists(cert):
        sys.exit(f"certificate not found: {cert}")
    work = tempfile.TemporaryDirectory(prefix="taxsoma-postfach-") if args.archiv else None
    out = work.name if work else os.path.expanduser(args.out or os.path.join(
        "~/steuer/postfach", dt.datetime.now().strftime("%Y%m%d_%H%M%S")))
    os.makedirs(out, mode=0o700, exist_ok=True)
    eric = eric_lib.Eric(os.path.expanduser(os.environ.get("ERIC_HOME", "~/eric")))
    pin = "" if args.check_only else cert_pin.get(eric, cert, interactive=not args.batch)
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
    if args.archiv:
        root = os.path.expanduser(args.archiv)
        os.makedirs(root, mode=0o700, exist_ok=True)
        new, errors = archive(box, found, root)
        print(f"{new} neu archiviert, {errors} Fehler, Archiv {root}")
        sys.exit(1 if errors else 0)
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
