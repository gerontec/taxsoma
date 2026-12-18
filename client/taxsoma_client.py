#!/usr/bin/env python3
"""taxsoma desktop client: check and send ELSTER data on the user's own computer.

The certificate file (.pfx) and its password never leave this computer: ERiC signs and
encrypts locally and sends straight to ELSTER. The password is kept in memory only for the
running program (never written to disk); settings (paths) live in the user's config dir.

  python3 taxsoma_client.py            # window (pywebview: GTK/WebKit, Edge WebView2, Cocoa)
  python3 taxsoma_client.py --selftest # no window: load ERiC, print the version, exit

Packaged per OS with PyInstaller (see build/), the package carries Python, this code and the
ERiC subset for that OS; no Python installation is needed on the target computer.

Hersteller-ID: $ERIC_HERSTELLER_ID, else hersteller_id.txt in the package (written by the
release build, never committed). Without it nothing can be sent (checks still work).
"""
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import threading
import traceback

FROZEN = getattr(sys, "frozen", False)
BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
APP_VERSION = "0.3.9"
ERIC_HINWEISE = 610001003  # plausible, hints only
# pywebview accepts only letters, digits and spaces before the brackets (no "-"):
# a bad filter raises and the dialog never opens; --selftest checks these
FILE_TYPES = {"cert": ["ELSTER Zertifikat (*.pfx;*.p12)", "Alle Dateien (*.*)"],
              "xml": ["ELSTER XML (*.xml)", "Alle Dateien (*.*)"],
              "json": ["JSON (*.json)", "Alle Dateien (*.*)"],
              "pdf": ["PDF Beleg (*.pdf)", "Alle Dateien (*.*)"],
              "csv": ["DATEV Buchungsstapel (*.csv)", "Alle Dateien (*.*)"]}
CONSENT_VERSION = "eric-lizenz-5-v1"  # bump when the notices change: users confirm again
DATENSCHUTZ_HINWEIS = (
    "Mit dieser Software werden personenbezogene Daten im Sinne des Art. 4 Nr. 1 Datenschutzgrundverordnung "
    "(DSGVO) und Art. 9 Abs. 1 DSGVO zum Zwecke der Verarbeitung erhoben. Neben den reinen Daten, die zur "
    "Steuerveranlagung benötigt werden, erhebt die Software Daten über die Art des Betriebssystems des Nutzers "
    "und übermittelt diese an die Finanzverwaltung. Diese Daten werden benötigt, um die ordnungsgemäße "
    "Verarbeitung der Daten sicherzustellen und Fehlern im Verarbeitungsprozess vorzubeugen. Die Nutzung der "
    "Daten erfolgt im Rahmen des Art. 6 Abs. 1 UAbs. 1 Buchst. e i.V.m. Abs. 3 UAbs. 1 Buchst. b DSGVO i.V.m. "
    "bundes- bzw. landesgesetzlicher Steuergesetze durch die Finanzverwaltung und nur für den genannten Zweck.")
DATENSICHERUNG = ("Sichern Sie die Ablage von taxsoma (gesendete Erklärungen, Übertragungsprotokolle, Belege) "
                  "und Ihre Zertifikatsdatei regelmäßig, z. B. auf einem externen Datenträger. Ohne Sicherung "
                  "gehen sie bei einem Defekt des Rechners verloren.")
DATENARTEN = ["GrundsteuerBY_2", "ESt_2025", "ESt_2024", "EUER_2025", "SonstigeNachrichten_22"]

if not FROZEN:  # development: the shared modules live in ../elster_api
    sys.path.insert(0, os.path.join(os.path.dirname(BASE), "elster_api"))
elif sys.platform.startswith("linux"):
    # The PyInstaller bootloader puts _internal first on LD_LIBRARY_PATH. Every child inherits it and
    # then loads our old build-machine libraries instead of the system's: WebKitWebProcess + Mesa
    # (blank window), xz in the update installer (liblzma: XZ_5.4 not found). Give children the
    # original environment back; this process is unaffected (ld.so reads the variable only at start).
    _orig = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if _orig:
        os.environ["LD_LIBRARY_PATH"] = _orig
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


def _hersteller_id():
    if os.environ.get("ERIC_HERSTELLER_ID"):
        return os.environ["ERIC_HERSTELLER_ID"]
    f = os.path.join(BASE, "hersteller_id.txt")
    if os.path.exists(f):
        with open(f, encoding="utf-8") as fh:
            v = fh.read().strip()
        if v.isdigit():
            os.environ["ERIC_HERSTELLER_ID"] = v  # eric_lib reads it at import time
            return v
    return None


HERSTELLER_ID = _hersteller_id()
if FROZEN and not os.environ.get("TAXSOMA_VERSION"):
    os.environ["TAXSOMA_VERSION"] = APP_VERSION  # VersionClient in the TransferHeader

import eric_lib  # noqa: E402  (needs ERIC_HERSTELLER_ID set first)
import gst_by_xml  # noqa: E402
import netlog  # noqa: E402


def config_dir():
    if os.name == "nt":
        root = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        root = os.path.expanduser("~/Library/Application Support")
    else:
        root = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = os.path.join(root, "taxsoma")
    os.makedirs(path, exist_ok=True)
    return path


def private_write(path, data):
    """Write a file readable only by the user (mode 600 on Unix; Windows: user profile ACLs)."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    # write a temporary file and swap it in: a crash or exit while writing never leaves a half file
    # (a truncated settings.json would lose every setting on the next start)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    data = data if isinstance(data, bytes) else data.encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    if os.name != "nt":
        os.chmod(path, 0o600)


def content_md5(xml):
    """md5 of the declaration content (<DatenTeil>), independent of TransferHeader / test marker."""
    m = re.search(r"<DatenTeil>.*</DatenTeil>", xml or "", re.S)
    return hashlib.md5((m.group(0) if m else xml or "").encode("utf-8")).hexdigest()


def ticket(server_answer):
    m = re.search(r"<TransferTicket>([^<]+)</TransferTicket>", server_answer or "")
    return m.group(1) if m else None


def test_marker(xml):
    m = re.search(r"<Testmerker>([^<]*)</Testmerker>", xml or "")
    return m.group(1).strip() if m else None


def tag_text(xml, tag):
    m = re.search(rf"<{tag}>([^<]*)</{tag}>", xml or "")
    return m.group(1).strip() if m else None


class Settings:
    KEYS = ("eric_dir", "cert", "out_dir", "consent", "absender", "auto_update", "auto_belege", "belege_idnrs",
            "hv_url", "hv_token")

    def __init__(self):
        self.path = os.path.join(config_dir(), "settings.json")
        self.data = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    self.data = {k: v for k, v in json.load(f).items() if k in self.KEYS}
            except (OSError, ValueError):
                self.data = {}
        # only values the user chose are stored; defaults are computed on every start, so a new
        # taxsoma version unpacked elsewhere uses its own ERiC. A stored ERiC path inside another
        # taxsoma package (…/_internal/eric, written by 0.1.0) or one that no longer exists is dropped.
        e = self.data.get("eric_dir")
        if e and (not self._valid_eric(e) or
                  (os.path.basename(os.path.dirname(os.path.normpath(e))) == "_internal"
                   and os.path.normcase(os.path.normpath(e)) != os.path.normcase(os.path.join(BASE, "eric")))):
            self.data.pop("eric_dir", None)
        self.defaults = {"out_dir": os.path.join(os.path.expanduser("~"), "taxsoma-daten"),
                         "eric_dir": self.default_eric()}

    @staticmethod
    def _valid_eric(d):
        try:
            eric_lib.find_library(d)
            return True
        except (FileNotFoundError, OSError):
            return False

    @classmethod
    def default_eric(cls):
        for cand in (os.path.join(BASE, "eric"), os.environ.get("ERIC_HOME"),
                     os.path.join(os.path.expanduser("~"), "eric")):
            if cand and os.path.isdir(cand) and cls._valid_eric(cand):
                return cand
        return ""

    def get(self, k):
        return self.data.get(k) or self.defaults.get(k) or ""

    def set(self, k, v):
        if k not in self.KEYS:
            raise KeyError(k)
        self.data[k] = v
        private_write(self.path, json.dumps(self.data, indent=1, ensure_ascii=False))


class Api:
    """Methods called from the window (pywebview js_api); every result is a JSON-able dict."""

    def __init__(self):
        self._settings = Settings()
        self._eric = None
        self._eric_dir = None
        self._pin = None          # certificate password, memory only
        self._pin_cert = None
        self._lock = threading.Lock()
        self._window = None
        self._update_info = None
        self._update_finish = None  # set when an update is staged; runs after the window closed
        self._update_state = {"phase": "idle"}
        self._belege_state = {"phase": "idle"}  # automatic Belegabruf after the password was entered
        import scan_receiver
        self._pairing = scan_receiver.Pairing(config_dir(), private_write)
        self._receiver = scan_receiver.Receiver(self._pairing, self._out("scans"))

    # ---------- helpers ----------
    def _wrap(fn):  # noqa: N805  decorator inside the class body
        def inner(self, *a, **kw):
            try:
                return fn(self, *a, **kw)
            except Exception as e:  # shown in the window
                return {"ok": False, "error": f"{type(e).__name__}: {e}",
                        "trace": traceback.format_exc()[-2000:]}
        inner.__name__ = fn.__name__
        return inner

    def eric(self):
        d = self._settings.get("eric_dir")
        if not d:
            raise RuntimeError("Kein ERiC-Ordner eingestellt")
        with self._lock:
            if self._eric is None or self._eric_dir != d:
                if self._eric is not None:
                    raise RuntimeError("ERiC-Ordner geändert: bitte taxsoma neu starten")
                self._eric = eric_lib.Eric(d, log_dir=os.path.join(config_dir(), "eric-log"))
                self._eric_dir = d
        return self._eric

    def _out(self, *parts):
        return os.path.join(self._settings.get("out_dir"), *parts)

    def _need_pin(self):
        netlog.run_background(config_dir(), "vor ELSTER-Verbindung")  # never delays the call
        cert = self._settings.get("cert")
        if not cert:
            raise RuntimeError("Keine Zertifikatsdatei (.pfx) gewählt")
        if not self._pin or self._pin_cert != cert:
            raise RuntimeError("Bitte zuerst das Kennwort des Zertifikats eingeben (Einstellungen)")
        return cert, self._pin

    def _dialog(self, kind, file_types=()):
        import webview
        if self._window is None:
            raise RuntimeError("no window")
        consts = getattr(webview, "FileDialog", None)
        if kind == "folder":
            k = consts.FOLDER if consts else webview.FOLDER_DIALOG
        else:
            k = consts.OPEN if consts else webview.OPEN_DIALOG
        r = self._window.create_file_dialog(k, file_types=tuple(file_types))
        return (r[0] if isinstance(r, (list, tuple)) else r) if r else None

    # ---------- settings ----------
    @_wrap
    def info(self):
        eric_ok, eric_version = False, ""
        if self._settings.get("eric_dir"):
            try:
                rc, xml = self.eric().version()
                eric_ok = rc == 0
                m = re.search(r"<Name>lib(?:ericapi\.so|ericapi\.dylib)</Name>\s*<Produktversion>([^<]+)<", xml or "") \
                    or re.search(r"<Name>ericapi\.dll</Name>\s*<Produktversion>([^<]+)<", xml or "") \
                    or re.search(r"<Produktversion>([^<]+)<", xml or "")
                eric_version = m.group(1).replace(", ", ".") if m else ""
            except Exception as e:
                eric_version = str(e)
        return {"ok": True, "app_version": APP_VERSION, "hersteller_id": bool(HERSTELLER_ID),
                "eric_dir": self._settings.get("eric_dir"), "eric_ok": eric_ok,
                "eric_version": eric_version, "cert": self._settings.get("cert"),
                "pin_set": bool(self._pin and self._pin_cert == self._settings.get("cert")),
                "out_dir": self._settings.get("out_dir"), "datenarten": DATENARTEN,
                "config": self._settings.path, "consented": self.consented(),
                "auto_update": bool(self._settings.get("auto_update")),
                "auto_belege": self._auto_belege_on(), "belege_idnrs": self._known_idnrs()}

    @_wrap
    def choose(self, what):
        if what == "eric_dir":
            p = self._dialog("folder")
        elif what == "out_dir":
            p = self._dialog("folder")
        elif what == "cert":
            p = self._dialog("file", FILE_TYPES["cert"])
        else:
            raise ValueError(what)
        if p:
            if what == "eric_dir":
                eric_lib.find_library(p)  # raises if there is no ERiC in it
            self._settings.set(what, p)
            if what == "cert":
                self._pin = self._pin_cert = None
        return {"ok": True, "path": p}

    @_wrap
    def open_file(self, kind):
        return {"ok": True, "path": self._dialog("file", FILE_TYPES[kind])}

    @_wrap
    def set_pin(self, pin):
        cert = self._settings.get("cert")
        if not cert:
            raise RuntimeError("Keine Zertifikatsdatei gewählt")
        rc, out = self.eric().check_pin(cert, pin)
        if rc != 0:
            self._pin = self._pin_cert = None
            return {"ok": False, "error": f"Kennwort abgelehnt (rc {rc}): {out[:300]}"}
        self._pin, self._pin_cert = pin, cert
        auto = self._start_auto_belege()
        holder = tag_text(out, "Signaturzertifikateigenschaften") or ""
        subject = re.search(r"<Subjekt>([^<]+)</Subjekt>", out or "")
        return {"ok": True, "subject": subject.group(1) if subject else holder,
                "valid_to": tag_text(out, "GueltigBis") or "", "auto_belege": auto}

    @_wrap
    def forget_pin(self):
        self._pin = self._pin_cert = None
        return {"ok": True}

    # ---------- notices required by the ERiC licence (§ 5 Abs. 1, 2, 8) ----------
    def consented(self):
        return self._settings.get("consent").startswith(CONSENT_VERSION + " ")

    @_wrap
    def notices(self):
        text = ""
        for p in (os.path.join(BASE, "ui", "datenschutz-steuerverwaltung.txt"),
                  os.path.join(os.path.dirname(BASE), "elster_api", "static", "datenschutz-steuerverwaltung.txt")):
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    text = f.read()
                break
        return {"ok": True, "consented": self.consented(), "hinweis": DATENSCHUTZ_HINWEIS,
                "information": text, "datensicherung": DATENSICHERUNG}

    @_wrap
    def set_consent(self, yes):
        if not yes:
            raise ValueError("Ohne Bestätigung kann taxsoma nicht genutzt werden")
        self._settings.set("consent", f"{CONSENT_VERSION} {dt.datetime.now().isoformat(timespec='seconds')}")
        return {"ok": True}

    # ---------- check / send any ELSTER XML ----------
    def _read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    @_wrap
    def describe(self, path):
        xml = self._read(path)
        return {"ok": True, "path": path, "size": len(xml), "testmerker": test_marker(xml),
                "datenart": tag_text(xml, "DatenArt"), "verfahren": tag_text(xml, "Verfahren"),
                "has_header": "<TransferHeader" in xml, "hersteller_id_xml": tag_text(xml, "HerstellerID"), "md5": content_md5(xml),
                "sent_before": self._sent_before().get(content_md5(xml))}

    @_wrap
    def check(self, path, datenart):
        xml = self._read(path)
        e = self.eric()
        rc, out = e.check_xml(xml, datenart)
        res = {"ok": rc == 0, "schema": {"rc": rc, "result": out[:4000]}}
        if rc == 0 and HERSTELLER_ID and "<TransferHeader" in xml:
            rc2, out2, _ = e.process(xml, datenart)
            res["plausi"] = {"rc": rc2, "result": out2[:6000],
                             "text": "plausibel" if rc2 in (0, ERIC_HINWEISE) else e.error_text(rc2)}
            res["ok"] = rc2 in (0, ERIC_HINWEISE)
        elif not HERSTELLER_ID:
            res["note"] = "Ohne Hersteller-ID nur Schemaprüfung."
        return res

    def _sent_dir(self):
        return self._out("gesendet")

    def _sent_before(self):
        """md5 of <DatenTeil> -> {file, ticket} for everything ELSTER accepted for real."""
        done, d = {}, self._sent_dir()
        if not os.path.isdir(d):
            return done
        for name in sorted(os.listdir(d)):
            if not name.endswith(".meta.json"):
                continue
            try:
                with open(os.path.join(d, name), encoding="utf-8") as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            if m.get("echt") and m.get("ticket"):
                done[m["md5"]] = {"file": name[:-10], "ticket": m["ticket"], "time": m.get("time")}
        return done

    @_wrap
    def send(self, path, datenart, again=False):
        if not HERSTELLER_ID:
            raise RuntimeError("Dieses Paket hat keine Hersteller-ID: Senden nicht möglich")
        cert, pin = self._need_pin()
        xml = self._read(path)
        if "<TransferHeader" not in xml:
            raise RuntimeError("XML ohne TransferHeader kann nicht gesendet werden")
        echt = not test_marker(xml)
        h = content_md5(xml)
        before = self._sent_before().get(h)
        if echt and before and not again:
            return {"ok": False, "duplicate": before,
                    "error": f"Gleicher Inhalt wurde schon gesendet (Transferticket {before['ticket']})"}
        e = self.eric()
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(os.path.basename(path))[0])
        base = os.path.join(self._sent_dir(), f"{stamp}_{'echt' if echt else 'test'}_{name}")
        os.makedirs(self._sent_dir(), mode=0o700, exist_ok=True)
        rc, out, srv = e.process(xml, datenart, send=True, cert=cert, pin=pin, pdf=base + ".protokoll.pdf")
        tk = ticket(srv)
        ok = rc in (0, ERIC_HINWEISE) and bool(tk)
        private_write(base + ".xml", xml)
        private_write(base + ".eric.xml", out or "")
        private_write(base + ".server.xml", srv or "")
        private_write(base + ".meta.json", json.dumps(
            {"md5": h, "echt": echt, "ok": ok, "rc": rc, "ticket": tk, "datenart": datenart,
             "source": path, "time": dt.datetime.now().isoformat(timespec="seconds")}, indent=1))
        if ok:  # drop queued requests for this content
            q = self._queue_dir()
            for name in (os.listdir(q) if os.path.isdir(q) else []):
                if name.endswith(".json") and name[16:24] == h[:8]:
                    os.remove(os.path.join(q, name))
        if os.path.exists(base + ".protokoll.pdf") and os.name != "nt":
            os.chmod(base + ".protokoll.pdf", 0o600)
        return {"ok": ok, "echt": echt, "rc": rc, "ticket": tk,
                "text": "angenommen" if ok else e.error_text(rc), "result": (out or "")[:4000],
                "pdf": base + ".protokoll.pdf" if os.path.exists(base + ".protokoll.pdf") else None,
                "files": base + ".*"}

    # ---------- queue for sends prepared by an AI agent (MCP) ----------
    def _queue_dir(self):
        return os.path.join(config_dir(), "queue")

    def sent_list(self):
        return [dict(v, md5=k) for k, v in sorted(self._sent_before().items(),
                                                  key=lambda kv: kv[1].get("time") or "")]

    def queue_send(self, path, datenart, note="", source="KI-Agent"):
        """Only queues: sending needs the user's confirmation and password in the window."""
        path = os.path.abspath(path)
        d = self.describe(path)
        if not d.get("ok"):
            return d
        if not d["has_header"]:
            raise RuntimeError("XML ohne TransferHeader kann nicht gesendet werden")
        item = {"path": path, "datenart": datenart, "note": str(note)[:300], "source": source,
                "md5": d["md5"], "echt": not d["testmerker"],
                "time": dt.datetime.now().isoformat(timespec="seconds")}
        name = dt.datetime.now().strftime("%Y%m%d_%H%M%S_") + d["md5"][:8] + ".json"
        private_write(os.path.join(self._queue_dir(), name), json.dumps(item, indent=1, ensure_ascii=False))
        return {"ok": True, "queued": name, "echt": item["echt"],
                "next": "Bitte taxsoma öffnen, Reiter 'Prüfen & Senden': dort prüfen und mit dem "
                        "Zertifikat-Kennwort senden."}

    @_wrap
    def queue_list(self):
        d, items = self._queue_dir(), []
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(".json"):
                    try:
                        with open(os.path.join(d, name), encoding="utf-8") as f:
                            items.append(dict(json.load(f), id=name))
                    except (OSError, ValueError):
                        pass
        return {"ok": True, "items": items}

    @_wrap
    def queue_remove(self, item_id):
        if not re.fullmatch(r"[0-9_a-f]+\.json", item_id or ""):
            raise ValueError("bad id")
        p = os.path.join(self._queue_dir(), item_id)
        if os.path.exists(p):
            os.remove(p)
        return {"ok": True}

    @_wrap
    def mcp_config(self):
        import mcp_server
        exe = sys.executable if FROZEN else f"{sys.executable} {os.path.abspath(__file__)}"
        cfg = mcp_server.client_config(sys.executable) if FROZEN else \
            {"mcpServers": {"taxsoma": {"command": sys.executable,
                                        "args": [os.path.abspath(__file__), "--mcp"]}}}
        return {"ok": True, "exe": exe, "config": json.dumps(cfg, indent=2)}

    # ---------- Brief an das Finanzamt (ElsterNachricht, SonstigeNachrichten) ----------
    @_wrap
    def absender_get(self):
        return {"ok": True, "absender": self._settings.get("absender") or {}}

    @_wrap
    def absender_set(self, a):
        """Sender of letters: tax number as printed, 4-digit tax office number, person(s), address."""
        def clean(d, keys):
            return {k: str((d or {}).get(k) or "").strip() for k in keys}
        a = a or {}
        out = {"tax_number": str(a.get("tax_number") or "").strip(),
               "tax_office_bufa": re.sub(r"\D", "", str(a.get("tax_office_bufa") or "")),
               "person_a": clean(a.get("person_a"), ("idnr", "first_name", "name")),
               "address": clean(a.get("address"), ("street", "house_no", "zip", "city"))}
        b = clean(a.get("person_b"), ("idnr", "first_name", "name"))
        if any(b.values()):
            out["person_b"] = b
        if len(out["tax_office_bufa"]) != 4:
            raise ValueError("Finanzamtsnummer: 4 Ziffern (steht auf dem Steuerbescheid)")
        for p in [out["person_a"]] + ([out["person_b"]] if "person_b" in out else []):
            if not re.fullmatch(r"\d{11}", p["idnr"]) or not p["name"]:
                raise ValueError("Steuer-ID (11 Ziffern) und Name je Person angeben")
        out["tax_office_land"] = out["tax_office_bufa"][:2]
        rc, stnr = self.eric().make_elster_stnr(out["tax_number"], out["tax_office_land"], out["tax_office_bufa"])
        if rc != 0:
            raise ValueError(f"Steuernummer passt nicht zum Finanzamt {out['tax_office_bufa']}: {stnr[:200]}")
        self._settings.set("absender", out)
        return {"ok": True, "absender": out}

    @_wrap
    def absender_from_est(self):
        """Take the sender from an estYYYY.json (general/*)."""
        p = self._dialog("file", FILE_TYPES["json"])
        if not p:
            return {"ok": False, "error": "keine Datei gewählt"}
        with open(p, encoding="utf-8") as f:
            g = json.load(f).get("general") or {}
        return {"ok": True, "absender": {k: g.get(k) for k in
                                          ("tax_number", "tax_office_bufa", "person_a", "person_b", "address") if g.get(k)}}

    def brief_prepare(self, betreff, text, anhaenge=(), email=""):
        """Build the letter as ELSTER-XML in <daten>/briefe and check it with ERiC (nothing is sent).
        anhaenge: PDF paths (taxsoma data folder or chosen by the user)."""
        import nachricht
        if not HERSTELLER_ID:
            raise RuntimeError("Briefe nur mit Hersteller-ID")
        g = self._settings.get("absender")
        if not g:
            raise RuntimeError("Absender fehlt: im Reiter „Brief ans Finanzamt“ einmal eintragen")
        betreff, text = (betreff or "").strip(), (text or "").strip()
        if not betreff or len(betreff) > 99:
            raise ValueError("Betreff: 1 bis 99 Zeichen")
        if not text or len(text) > 15000:
            raise ValueError("Text: 1 bis 15000 Zeichen")
        files = []
        for a in anhaenge or ():
            path = a if isinstance(a, str) else a.get("path")
            if not path.lower().endswith(".pdf") or not os.path.isfile(path):
                raise ValueError(f"Anhang ist kein PDF: {path}")
            files.append((path, os.path.splitext(os.path.basename(path))[0][:50]))
        if files and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email or ""):
            raise ValueError("Mit Anhängen verlangt ELSTER eine E-Mail-Adresse für die Eingangsbestätigung")
        if sum(os.path.getsize(p) for p, _ in files) > 15 * 1024 * 1024:
            raise ValueError("Anhänge zusammen höchstens 15 MB")
        e = self.eric()
        nachricht.pick_version(e)  # v23 with ERiC 45+, v22 with ERiC 44
        pa = g["person_a"]
        rc, full = e.create_th(nachricht.build(e, {"general": g}, betreff, text, files, email or None),
                               datenart=nachricht.DATENART, verfahren="ElsterNachricht", testmerker=None,
                               daten_lieferant=" ".join(filter(None, (pa.get("first_name"), pa.get("name")))))
        if rc != 0:
            raise RuntimeError(f"EricCreateTH rc={rc}: {full[:500]}")
        d = self._out("briefe")
        os.makedirs(d, mode=0o700, exist_ok=True)
        path = os.path.join(d, dt.datetime.now().strftime("%Y%m%d_%H%M%S_") + re.sub(r"\W+", "_", betreff)[:40] + ".xml")
        private_write(path, full)
        rc, out, _ = e.process(full, nachricht.VERSION)
        ok = rc in (0, ERIC_HINWEISE)
        return {"ok": ok, "path": path, "datenart": nachricht.VERSION, "rc": rc,
                "text": "plausibel" if ok else e.error_text(rc), "result": (out or "")[:4000],
                "anhaenge": [os.path.basename(p) for p, _ in files]}

    @_wrap
    def brief_check(self, betreff, text, anhaenge=(), email=""):
        return self.brief_prepare(betreff, text, anhaenge, email)

    @_wrap
    def brief_anhang(self):
        import webview
        consts = getattr(webview, "FileDialog", None)
        r = self._window.create_file_dialog(consts.OPEN if consts else webview.OPEN_DIALOG,
                                            allow_multiple=True, file_types=tuple(FILE_TYPES["pdf"]))
        return {"ok": True, "files": [{"path": p, "name": os.path.basename(p), "bytes": os.path.getsize(p)}
                                      for p in (r or [])]}

    # ---------- ELSTER-Postfach (Bescheide, Bescheiddaten) ----------
    @_wrap
    def postfach_fetch(self, von=""):
        """Archive every new provision of the own ELSTER mailbox (read only, never confirmed as
        fetched, so ELSTER keeps offering it until 'verfuegbarbis')."""
        import tempfile
        import postfach
        if not HERSTELLER_ID:
            raise RuntimeError("Postfach-Abruf nur mit Hersteller-ID")
        cert, pin = self._need_pin()
        von = re.sub(r"\D", "", von or "")
        if von and len(von) != 8:
            raise ValueError("Datum als JJJJ-MM-TT")
        root = self._out("postfach")
        os.makedirs(root, mode=0o700, exist_ok=True)
        log = io.StringIO()
        with tempfile.TemporaryDirectory(prefix="taxsoma-postfach-") as work, contextlib.redirect_stdout(log):
            box = postfach.Mailbox(self.eric(), cert, pin, work, False, otto_dir=self._settings.get("eric_dir"))
            kinds = box.status(von or None)
            wanted = [k for k, n in kinds.items() if n]
            new = errors = 0
            if wanted:
                found = box.query(wanted, von or None, 50)
                new, errors = postfach.archive(box, found, root)
        return {"ok": errors == 0, "kinds": kinds, "new": new, "errors": errors, "dir": root,
                "log": log.getvalue(), "items": self.postfach_items()}

    def postfach_items(self):
        """Archived provisions, newest first: id, Datenart, year, meta, files (absolute paths)."""
        root = self._out("postfach")
        path = os.path.join(root, "index.json")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            index = json.load(f)
        out = []
        for i, m in index.items():
            meta = m.get("meta") or {}
            out.append({"id": i, "datenart": m.get("datenart"), "archiviert": m.get("archiviert"),
                        "jahr": next((meta[k] for k in ("veranlagungsjahr", "veranlagungszeitraum") if meta.get(k)), ""),
                        "meta": meta, "dateien": [os.path.join(root, d) for d in m.get("dateien", [])]})
        return sorted(out, key=lambda x: x["archiviert"] or "", reverse=True)

    @_wrap
    def postfach_list(self):
        return {"ok": True, "dir": self._out("postfach"), "items": self.postfach_items()}

    def postfach_read(self, item_id, max_chars=200000):
        """Text content (XML/TXT) of one archived provision; PDFs are only named (path)."""
        item = next((x for x in self.postfach_items() if x["id"] == item_id), None)
        if item is None:
            raise KeyError(f"keine Bereitstellung {item_id} im Archiv")
        files = []
        for p in item["dateien"]:
            entry = {"path": p, "bytes": os.path.getsize(p) if os.path.exists(p) else None}
            if p.lower().endswith((".xml", ".txt")) and os.path.exists(p):
                with open(p, "rb") as f:
                    raw = f.read(max_chars + 1)
                entry["text"] = raw[:max_chars].decode("utf-8", "replace")
                entry["truncated"] = len(raw) > max_chars
            files.append(entry)
        return {"ok": True, "id": item_id, "datenart": item["datenart"], "jahr": item["jahr"],
                "meta": item["meta"], "files": files}

    @_wrap
    def open_path(self, path):
        """Open an archived file with the system viewer (only inside the taxsoma data folder)."""
        base = os.path.realpath(self._settings.get("out_dir"))
        p = os.path.realpath(path)
        if not p.startswith(base + os.sep) or not os.path.isfile(p):
            raise ValueError("nur Dateien aus dem taxsoma-Datenordner")
        if os.name == "nt":
            os.startfile(p)  # noqa: S606
        else:
            import subprocess
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", p])
        return {"ok": True}

    # ---------- receipts from the phone (taxsoma Scanner app) ----------
    def scans(self):
        d = self._out("scans")
        if not os.path.isdir(d):
            return []
        out = []
        for name in sorted(os.listdir(d), reverse=True):
            if name.lower().endswith(".pdf"):
                p = os.path.join(d, name)
                out.append({"name": name, "path": p, "bytes": os.path.getsize(p),
                            "time": dt.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(timespec="seconds")})
        return out

    @_wrap
    def scan_status(self):
        import scan_receiver
        self._receiver.out_dir = self._out("scans")
        return {"ok": True, "paired": self._pairing.exists(), "running": self._receiver.running(),
                "port": self._receiver.port, "hosts": scan_receiver.lan_addresses(),
                "error": self._receiver.error if not self._receiver.running() else None,
                "dir": self._out("scans"), "scans": self.scans()[:50]}

    @_wrap
    def scan_pair(self, renew=False):
        """Show the pairing QR code; renew=True makes a new key and token (old phones unpaired)."""
        import segno
        if renew or not self._pairing.exists():
            self._receiver.stop()
            self._pairing.create()
        self._receiver.out_dir = self._out("scans")
        if not self._receiver.start():
            raise RuntimeError(f"Empfang nicht möglich: {self._receiver.error}")
        meta = self._pairing.load()
        uri = self._pairing.uri(meta, self._receiver.port)
        if not self._pairing.uri(meta).split("?h=")[1].split("&")[0]:
            raise RuntimeError("Keine Adresse im lokalen Netz gefunden (WLAN/LAN verbunden?)")
        svg = segno.make(uri, error="m").svg_data_uri(scale=6, border=2)
        return {"ok": True, "qr": svg, "uri": uri, "hosts": uri.split("?h=")[1].split("&")[0].split(","),
                "port": self._receiver.port}

    @_wrap
    def scan_import(self):
        """Receipts that came by e-mail: copy chosen PDFs into the scans folder."""
        import shutil
        import webview
        consts = getattr(webview, "FileDialog", None)
        r = self._window.create_file_dialog(consts.OPEN if consts else webview.OPEN_DIALOG,
                                            allow_multiple=True, file_types=tuple(FILE_TYPES["pdf"]))
        d = self._out("scans")
        os.makedirs(d, mode=0o700, exist_ok=True)
        done = []
        for src in (r or []):
            with open(src, "rb") as f:
                if f.read(5) != b"%PDF-":
                    raise ValueError(f"kein PDF: {os.path.basename(src)}")
            dst = os.path.join(d, os.path.basename(src))
            if os.path.abspath(src) != os.path.abspath(dst):
                base, n = dst[:-4], 1
                while os.path.exists(dst):
                    n += 1
                    dst = f"{base}_{n}.pdf"
                shutil.copyfile(src, dst)
            done.append(os.path.basename(dst))
        return {"ok": True, "imported": done}

    @_wrap
    def open_folder(self, which="scans"):
        d = self._out(which)
        os.makedirs(d, mode=0o700, exist_ok=True)
        if os.name == "nt":
            os.startfile(d)  # noqa: S606 (own folder)
        else:
            import subprocess
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", d])
        return {"ok": True}

    # ---------- Grundsteuer Bayern ----------
    @_wrap
    def gst_units(self, json_path):
        with open(json_path, encoding="utf-8") as f:
            d = json.load(f)
        return {"ok": True, "units": [{"key": u["key"], "aktenzeichen": u.get("aktenzeichen", ""),
                                       "label": u.get("bezeichnung") or u.get("label") or ""}
                                      for u in d.get("units", [])]}

    @_wrap
    def gst_build(self, json_path, key, echt):
        with open(json_path, encoding="utf-8") as f:
            d = json.load(f)
        u = next((x for x in d.get("units", []) if x.get("key") == key), None)
        if u is None:
            raise KeyError(f"Einheit {key} fehlt")
        if echt and not HERSTELLER_ID:
            raise RuntimeError("Echtfall nur mit Hersteller-ID")
        kw = {"testmerker": None} if echt else {}
        sender = d.get("sender") or {}
        if sender.get("name"):
            kw["daten_lieferant"] = sender["name"]
        full, res = gst_by_xml.generate(self.eric(), d, u, validate=True, **kw)
        path = self._out("grundsteuer_by", f"{key}{'' if echt else '_test'}.xml")
        private_write(path, full)
        return {"ok": True, "path": path, "check": res, "echt": echt}

    # ---------- updates (GitHub releases) ----------
    @_wrap
    def update_check(self):
        import updater
        self._update_info = updater.check(updater.current_version(APP_VERSION))
        return dict(self._update_info, ok=True, staged=self._update_finish is not None)

    @_wrap
    def update_install(self):
        import updater
        if self._update_finish is not None:
            return {"ok": True, "staged": True}
        info = self._update_info or updater.check(updater.current_version(APP_VERSION))
        if not info.get("newer"):
            return {"ok": True, "staged": False, "text": "Bereits die neueste Version"}
        self._update_state = {"phase": "download", "done": 0, "total": (info.get("asset") or {}).get("size") or 0}

        def progress(done, total):
            self._update_state.update(done=done, total=total)
        try:
            self._update_finish = updater.install(info, progress)
        except Exception as e:
            updater.log(f"install failed: {type(e).__name__}: {e}")
            raise
        finally:
            self._update_state = {"phase": "staged" if self._update_finish else "idle"}
        return {"ok": True, "staged": True, "version": info["latest"]}

    @_wrap
    def update_progress(self):
        return dict(self._update_state, ok=True)

    @_wrap
    def update_restart(self):
        """Close the window; main() then finishes the update and starts the new version."""
        if self._update_finish is None:
            raise RuntimeError("Kein Update vorbereitet")
        self._window.destroy()
        return {"ok": True}

    @_wrap
    def set_auto_update(self, on):
        self._settings.set("auto_update", bool(on))
        return {"ok": True, "auto_update": bool(on)}

    # ---------- Erbschaft- und Schenkungsteuer ----------
    @_wrap
    def erbst_relations(self):
        import erbst_calc
        return {"ok": True, "relations": [[k, v[0]] for k, v in sorted(erbst_calc.RELATIONS.items())]}

    @_wrap
    def erbst_calc(self, d):
        import erbst_calc
        return dict(erbst_calc.calc(d), ok=True)

    def schenkung_build(self, data, echt=False):
        """data: dict or path of a JSON file in the format of schenkung_xml.py. Writes the XML to
        <daten>/schenkung and checks it; nothing is sent."""
        import erbst_calc
        import schenkung_xml
        if isinstance(data, str):
            with open(data, encoding="utf-8") as f:
                data = json.load(f)
        if echt and not HERSTELLER_ID:
            raise RuntimeError("Echtfall nur mit Hersteller-ID")
        full, res = schenkung_xml.generate(self.eric(), data, echt)
        e = data.get("erwerber") or {}
        name = re.sub(r"\W+", "_", f"{data.get('zeitpunkt', '')}_{e.get('name', '')}_{e.get('vorname', '')}").strip("_")
        path = self._out("schenkung", f"{name}{'' if echt else '_test'}.xml")
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        private_write(path, full)
        g = data.get("gegenstaende") or {}
        steuer = erbst_calc.calc({"art": "schenkung", "verwandtschaft": e.get("verwandtschaft"),
                                  "erwerb": schenkung_xml.total_value(data), "datum": data.get("zeitpunkt"),
                                  "hausrat": g.get("hausrat") or 0, "bewegliches": g.get("bewegliches") or 0,
                                  "erwerbsnebenkosten": data.get("nebenkosten") or 0,
                                  "vorerwerbe": [{"wert": v.get("wert") or 0} for v in data.get("vorschenkungen") or []]})
        return {"ok": bool(res.get("ok")), "path": path, "datenart": schenkung_xml.VERSION, "check": res,
                "echt": echt, "steuer": steuer}

    @_wrap
    def schenkung_build_ui(self, json_path, echt):
        return self.schenkung_build(json_path, bool(echt))

    # ---------- DATEV Buchungsstapel -> Anlage V ----------
    @_wrap
    def datev_anlage_v(self, path, pruefen=True):
        """Read a DATEV Buchungsstapel (EXTF, SKR04, e.g. from a property management), sum it up per
        line of the Anlage V and save the result to <daten>/anlage_v. pruefen: ERiC checks an ESt XML
        of a fictitious test person that contains this Anlage V (test merker, nothing is sent).
        Object data (location, Aktenzeichen, living area) come from <name>_objekt.json next to the CSV."""
        import datev_import
        head, bk = datev_import.parse_extf(path)
        res = datev_import.anlage_v(head, bk)
        datev_import.load_objekt(path, res)   # <name>_objekt.json next to the CSV, if any
        return self._anlage_v_finish(res, pruefen)

    def _anlage_v_finish(self, res, pruefen):
        import datev_import
        name = re.sub(r"\W+", "_", f"anlage_v{res['jahr']}_{res['bezeichnung']}").strip("_")
        base = self._out("anlage_v", name)
        os.makedirs(os.path.dirname(base), mode=0o700, exist_ok=True)
        private_write(base + ".json", json.dumps(res, ensure_ascii=False, indent=1))
        out = {"ok": True, "path": base + ".json", "summary": res, "text": datev_import.fmt_summary(res)}
        if pruefen:
            import est_xml
            fdb = os.path.join(self._settings.get("eric_dir") or "", "ericfelder.db3")
            if os.path.exists(fdb):
                est_xml.FieldDB.__init__.__defaults__ = (fdb,)
            r = datev_import.check(res, self.eric())
            if r.get("xml"):
                private_write(base + "_testfall.xml", r.pop("xml"))
                out["xml"] = base + "_testfall.xml"
            out["check"], out["ok"] = r, r["ok"]
        return out

    # ---------- Anlage V straight from the property management (hv API) ----------
    def _hv_token(self):
        """API token of the property management: setting, else env HV_API_TOKEN, else ~/.hv_api_token."""
        t = self._settings.get("hv_token") or os.environ.get("HV_API_TOKEN", "")
        if not t:
            p = os.path.join(os.path.expanduser("~"), ".hv_api_token")
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    t = f.read().strip()
        return t

    @_wrap
    def hv_config(self, url=None, token=None):
        """Read (no arguments) or store the address and API token of the property management.
        The token is stored in settings.json (only readable by the user) and never returned."""
        if url is not None:
            url = url.strip().rstrip("/")
            if url and not re.match(r"^https://[^\s/]+", url):
                raise ValueError("Adresse der Hausverwaltung muss mit https:// beginnen")
            self._settings.set("hv_url", url)
        if token:
            self._settings.set("hv_token", token.strip())
        return {"ok": True, "url": self._settings.get("hv_url"), "token_set": bool(self._hv_token())}

    def hv_fetch(self, year):
        """ONE call to the property management: GET <hv_url>/api.php/anlage_v?year=YYYY returns the
        Buchungsstapel (CSV text), the object master data and the warnings of the export."""
        import urllib.error
        import urllib.request
        url, tok = self._settings.get("hv_url"), self._hv_token()
        if not url:
            raise RuntimeError("Adresse der Hausverwaltung fehlt (z. B. https://hv.example.de)")
        if not tok:
            raise RuntimeError("API-Token der Hausverwaltung fehlt")
        req = urllib.request.Request(f"{url}/api.php/anlage_v?year={int(year)}",
                                     headers={"X-HV-Token": tok, "Accept": "application/json",
                                              "User-Agent": f"taxsoma/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("error", "")
            except ValueError:
                msg = ""
            raise RuntimeError(f"Hausverwaltung antwortet {e.code}: {msg or e.reason}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"Hausverwaltung nicht erreichbar: {e.reason}") from None
        if d.get("format") != "hv-anlage-v":
            raise RuntimeError("Antwort der Hausverwaltung ist kein Anlage-V-Paket (format hv-anlage-v)")
        return d

    @_wrap
    def hv_anlage_v(self, year, pruefen=True):
        """Anlage V of a year straight from the property management: one API call fetches Buchungsstapel
        + object data, then sum per line, save, and (pruefen) ERiC check as for a DATEV file. The
        fetched CSV and _objekt.json are kept in <daten>/anlage_v/hv as a record."""
        import datev_import
        d = self.hv_fetch(year)
        raw = d["buchungsstapel"].encode("cp1252", errors="replace")
        folder = self._out("anlage_v", "hv")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        csv_path = os.path.join(folder, os.path.basename(d.get("dateiname") or f"EXTF_Buchungsstapel_HV_{int(year)}.csv"))
        private_write(csv_path, raw)
        head, bk = datev_import.parse_extf(raw)
        res = datev_import.anlage_v(head, bk)
        res["warnungen"] += [f"Hausverwaltung: {w}" for w in d.get("warnungen") or []]
        if d.get("objekt"):
            private_write(re.sub(r"\.csv$", "", csv_path, flags=re.I) + "_objekt.json",
                          json.dumps(d["objekt"], ensure_ascii=False, indent=1))
            datev_import.apply_objekt(d["objekt"], res, "Objektangaben der Hausverwaltung")
        res["quelle"] = f"{self._settings.get('hv_url')} ({dt.datetime.now().isoformat(timespec='seconds')})"
        out = self._anlage_v_finish(res, pruefen)
        out["csv"] = csv_path
        return out

    # ---------- logs ("Log" tab) ----------
    @_wrap
    def log_read(self, which="netz"):
        """Text of a log for the "Log" tab: netz (route to ELSTER), update, eric."""
        d = config_dir()
        path = {"netz": netlog.log_path(d), "update": os.path.join(d, "update.log"),
                "eric": os.path.join(d, "eric-log", "eric.log")}.get(which)
        if path is None:
            raise ValueError(f"unbekanntes Log {which}")
        return {"ok": True, "path": path, "text": netlog.tail(path), "running": netlog.running()}

    @_wrap
    def log_trace(self):
        """Measure the route to ELSTER now (in the background); the tab polls log_read."""
        if netlog.running():
            return {"ok": True, "started": False, "running": True}
        netlog.run_background(config_dir(), "manuell")
        return {"ok": True, "started": True, "running": True}

    # ---------- auto save of the window state ----------
    @_wrap
    def ui_state_load(self):
        """What was typed into the window last time (ui_state.json in the config folder)."""
        p = os.path.join(config_dir(), "ui_state.json")
        if not os.path.exists(p):
            return {"ok": True, "state": None}
        with open(p, encoding="utf-8") as f:
            return {"ok": True, "state": json.load(f), "path": p}

    @_wrap
    def ui_state_save(self, state):
        """Auto save: the window writes its fields here while the user types (never passwords;
        the UI leaves them out). Mode 600, replaced atomically."""
        if not isinstance(state, dict):
            raise ValueError("state must be an object")
        text = json.dumps(dict(state, saved=dt.datetime.now().isoformat(timespec="seconds")),
                          ensure_ascii=False, indent=1)
        if len(text) > 512 * 1024:
            raise ValueError("state too large")
        p = os.path.join(config_dir(), "ui_state.json")
        private_write(p, text)
        return {"ok": True, "path": p}

    # ---------- Anlage KAP from bank statements ----------
    @_wrap
    def kap_import(self, paths, year=None, dry_run=False):
        """Read bank statements of capital income (PDF, Ertraegnisaufstellung with KAP columns, e.g.
        flatexDEGIRO / EquatePlus) and book the official amounts into the Anlage KAP of est/estYYYY.json.
        The bank statement is authoritative: differing values are corrected, the old value is kept as
        "reference". year: default the year printed on the (first) statement."""
        import kap_import
        if isinstance(paths, str):
            paths = [paths]
        y = int(year) if year else next((kap_import.parse(p)["jahr"] for p in paths), None)
        if not y:
            raise RuntimeError("Steuerjahr nicht erkennbar – bitte angeben")
        r = kap_import.run(y, paths, self._out("est", f"est{y}.json"), dry_run=bool(dry_run))
        return {"ok": True, **r, "text": kap_import.fmt_report(r)}

    # ---------- Anlage EÜR ----------
    def euer_build(self, data, echt=False):
        """data: dict or path of a JSON file in the format of euer_xml.py. Writes the XML and an
        ERiC preview PDF to <daten>/euer and checks it; nothing is sent."""
        import euer_xml
        if isinstance(data, str):
            with open(data, encoding="utf-8") as f:
                data = json.load(f)
        if echt and not HERSTELLER_ID:
            raise RuntimeError("Echtfall nur mit Hersteller-ID")
        b = data.get("betrieb") or {}
        name = re.sub(r"\W+", "_", f"euer{data.get('jahr', '')}_{b.get('name', '')}_{b.get('art', '')}").strip("_")
        base = self._out("euer", f"{name}{'' if echt else '_test'}")
        os.makedirs(os.path.dirname(base), mode=0o700, exist_ok=True)
        full, res = euer_xml.generate(self.eric(), data, echt, pdf=base + ".vorschau.pdf" if HERSTELLER_ID else None)
        private_write(base + ".xml", full)
        pdf = base + ".vorschau.pdf"
        if os.path.exists(pdf) and os.name != "nt":
            os.chmod(pdf, 0o600)
        return {"ok": bool(res.get("ok")), "path": base + ".xml", "pdf": pdf if os.path.exists(pdf) else None,
                "datenart": f"{euer_xml.DATENART}_{res['summary']['jahr']}", "check": res, "echt": echt}

    @_wrap
    def euer_build_ui(self, json_path, echt):
        return self.euer_build(json_path, bool(echt))

    @_wrap
    def euer_vorlage(self):
        """Save a filled-in example (photovoltaic system) to <daten>/euer and return its path."""
        import euer_xml
        path = self._out("euer", "euer2025_vorlage.json")
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        if not os.path.exists(path):
            private_write(path, json.dumps(euer_xml.vorlage(), indent=1, ensure_ascii=False))
        return {"ok": True, "path": path}

    # ---------- Belegabruf (VaSt) and import into the return ----------
    def _auto_belege_on(self):
        v = self._settings.data.get("auto_belege")  # raw value: get() turns False into ""
        return True if v is None else bool(v)  # on unless switched off

    @staticmethod
    def _idnrs_of(general):
        """11-digit tax ids of person_a/person_b in an absender dict or an estYYYY.json "general"."""
        ids = []
        for k in ("person_a", "person_b"):
            i = re.sub(r"\D", "", str(((general or {}).get(k) or {}).get("idnr") or ""))
            if len(i) == 11 and i not in ids:
                ids.append(i)
        return ids

    def _known_idnrs(self):
        """Tax ids of the last fetch, the sender data (Brief ans Finanzamt) and the returns in
        <daten>/est (newest year first). The certificate holds none: its subject is an ELSTER number."""
        ids = list(self._settings.get("belege_idnrs") or [])
        found = self._idnrs_of(self._settings.get("absender"))
        try:
            d = self._out("est")
            for name in sorted(os.listdir(d), reverse=True):
                if re.fullmatch(r"est\d{4}\.json", name):
                    with open(os.path.join(d, name), encoding="utf-8") as f:
                        found += self._idnrs_of(json.load(f).get("general"))
        except (OSError, TypeError, ValueError, AttributeError):
            pass  # no data folder yet, unreadable or foreign file
        for i in found:
            if i not in ids:
                ids.append(i)
        return ids

    @_wrap
    def idnrs_from_est(self):
        """Take the tax ids from a return chosen by the user (estYYYY.json, also outside the data
        folder) and keep them as the default for the receipt fetch."""
        p = self._dialog("file", FILE_TYPES["json"])
        if not p:
            return {"ok": False, "error": "keine Datei gewählt"}
        with open(p, encoding="utf-8") as f:
            found = self._idnrs_of(json.load(f).get("general"))
        if not found:
            return {"ok": False, "error": "In dieser Datei steht keine Steuer-ID (general/person_a/idnr)"}
        ids = list(self._settings.get("belege_idnrs") or [])
        self._settings.set("belege_idnrs", ids + [i for i in found if i not in ids])
        return {"ok": True, "idnrs": found}

    @staticmethod
    def _default_years():
        y = dt.date.today().year
        return [y - 1, y - 2]  # receipts for a year arrive from January of the next year

    def _fetch_and_import(self, ids, yrs):
        import vast
        import vast_import
        cert, pin = self._need_pin()
        out = self._out("belege")
        log = io.StringIO()
        total = errors = 0
        with contextlib.redirect_stdout(log):
            v = vast.Vast(self.eric(), cert, pin, out)
            for i in ids:
                for y in yrs:
                    n, err = v.run(i, y)
                    total, errors = total + n, errors + err
        self._settings.set("belege_idnrs", ids)
        imports = {}
        for y in yrs:
            if os.path.isdir(os.path.join(out, str(y))):
                imports[str(y)] = self._import_summary(
                    vast_import.run(y, out, self._out("est", f"est{y}.json"), extra_ids=ids))
        return {"ok": errors == 0, "new": total, "errors": errors, "dir": out, "log": log.getvalue(),
                "imports": imports}

    @staticmethod
    def _import_summary(r):
        return {"year": r["year"], "est": r["est"], "belege": r["belege"], "personen": r["personen"],
                "neu": r["neu"], "aktualisiert": r["aktualisiert"], "gleich": len(r["gleich"]),
                "abweichungen": r["abweichungen"], "hinweise": r["hinweise"], "zeitpunkt": r["zeitpunkt"]}

    def _start_auto_belege(self):
        """After the password was accepted: fetch new receipts and import them, in the background."""
        if not (HERSTELLER_ID and self._auto_belege_on() and self.consented()):
            return {"started": False}
        ids = self._known_idnrs()
        if not ids:
            self._belege_state = {"phase": "no_idnr"}
            return {"started": False, "reason": "no_idnr"}
        if self._belege_state.get("phase") == "running":
            return {"started": True}
        self._belege_state = {"phase": "running", "started": dt.datetime.now().isoformat(timespec="seconds")}

        def work():
            try:
                r = self._fetch_and_import(ids, self._default_years())
                self._belege_state = {"phase": "done", "result": r}
            except Exception as e:
                self._belege_state = {"phase": "error", "error": f"{type(e).__name__}: {e}"}
        threading.Thread(target=work, name="auto-belege", daemon=True).start()
        return {"started": True}

    @_wrap
    def belege(self, idnrs, years):
        if not HERSTELLER_ID:
            raise RuntimeError("Belegabruf nur mit Hersteller-ID")
        ids = [re.sub(r"\D", "", i) for i in re.split(r"[,\s]+", idnrs or "") if i.strip()] or self._known_idnrs()
        if not ids or any(len(i) != 11 for i in ids):
            raise ValueError("Steuer-ID: 11 Ziffern, mehrere mit Komma trennen")
        yrs = [int(y) for y in re.findall(r"\d{4}", years or "")] or self._default_years()
        return self._fetch_and_import(ids, yrs)

    @_wrap
    def belege_status(self):
        return dict(self._belege_state, ok=True, auto_belege=self._auto_belege_on(), idnrs=self._known_idnrs())

    # ---------- permission to fetch the spouse's receipts (ElsterBRM, see elster_api/brm.py) ----------
    def _brm(self, xml, datenart):
        import brm
        cert, pin = self._need_pin()
        if not HERSTELLER_ID:
            raise RuntimeError("Abrufberechtigung nur mit Hersteller-ID")
        return brm.send(self.eric(), xml, datenart, cert, pin)

    @_wrap
    def berechtigung_liste(self):
        """All permission requests of the certificate owner (also old/expired ones for 90 days)."""
        import brm
        r = self._brm(brm.liste_xml(), "SpezRechtListe")
        return {"ok": True, "antraege": r["antraege"]}

    @_wrap
    def berechtigung_antrag(self, idnr, geburtstag):
        """Request the right to fetch the receipts of idnr (e.g. the spouse). ELSTER sends the
        person a letter with a Freischaltcode (or shows the request in her ELSTER account)."""
        import brm
        g = (geburtstag or "").strip()
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", g)
        if m:  # 01.02.1970 -> 1970-02-01
            g = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
        r = self._brm(brm.antrag_xml(idnr, g), "SpezRechtAntrag")
        self._save_brm("antrag", r)
        return {"ok": True, "antwort": (r["antworten"] or [{}])[0], "text": r["text"]}

    @_wrap
    def berechtigung_freischalten(self, antrags_id, code):
        import brm
        r = self._brm(brm.freischaltung_xml(antrags_id, code), "SpezRechtFreischaltung")
        self._save_brm("freischaltung", r)
        return {"ok": True, "antwort": (r["antworten"] or [{}])[0], "text": r["text"]}

    def _save_brm(self, kind, result):
        """Keep ELSTER's answer (AntragsID etc.) in <daten>/berechtigung, readable only by the user."""
        d = self._out("berechtigung")
        os.makedirs(d, mode=0o700, exist_ok=True)
        p = os.path.join(d, f"{dt.datetime.now():%Y%m%d_%H%M%S}_{kind}.json")
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)

    @_wrap
    def set_auto_belege(self, on):
        self._settings.set("auto_belege", bool(on))
        return {"ok": True, "auto_belege": bool(on)}

    @_wrap
    def belege_import(self, year=None):
        """Import receipts already on disk again (e.g. after editing the return). Without year: all."""
        import vast_import
        base = self._out("belege")
        yrs = [int(year)] if year else sorted(int(d) for d in os.listdir(base) if re.fullmatch(r"\d{4}", d)) \
            if os.path.isdir(base) else []
        return {"ok": True, "imports": {str(y): self._import_summary(
            vast_import.run(y, base, self._out("est", f"est{y}.json"), extra_ids=self._known_idnrs())) for y in yrs}}

    @_wrap
    def belege_report(self, year):
        """Last import report of a year plus the booked fields of the return (for the AI assistant)."""
        y = int(year)
        rp = self._out("est", f"belegimport{y}.json")
        if not os.path.exists(rp):
            return {"ok": False, "error": f"Für {y} wurden noch keine Belege importiert"}
        with open(rp, encoding="utf-8") as f:
            report = json.load(f)
        with open(self._out("est", f"est{y}.json"), encoding="utf-8") as f:
            est = json.load(f)
        booked = [{"form": fm["form"], "person": fm.get("person"), "zeile": x.get("line"), "kz": x.get("kz"),
                   "text": x.get("label"), "wert": x.get("value"), "quelle": x.get("source")}
                  for fm in est["forms"] for x in fm["fields"] if str(x.get("source", "")).startswith("Belegabruf")]
        return {"ok": True, "year": y, "est": self._out("est", f"est{y}.json"), "felder": booked,
                "abweichungen": report.get("abweichungen", []), "hinweise": report.get("hinweise", []),
                "zeitpunkt": report.get("zeitpunkt")}


def ui_path():
    return os.path.join(BASE, "ui", "index.html")


def window_size(webview, scale=None):
    """Window size that uses the screen: 92 % of its width, 86 % of its height (title bar and
    panel/taskbar take the rest), always wider than high; 1000 x 680 if the screen is unknown.
    Windows: pywebview reports the screen in physical pixels but scales the window by the display
    scaling (125 %, 150 % ...) itself, so the screen is divided by that factor first.
    Linux: asks GDK directly (logical pixels): webview.screens failed in the frozen 0.2.7 build."""
    try:
        if sys.platform.startswith("linux"):
            import gi
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk
            Gdk.init([])
            display = Gdk.Display.get_default()
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            geom = monitor.get_geometry()
            sw, sh = geom.width, geom.height
            scale = 1.0
        elif os.name == "nt":
            # Windows API directly: webview.screens() failed inside pywebview ("'list' object is not
            # callable", 0.3.6/0.3.7). DESKTOPHORZRES/-VERTRES = physical pixels of the primary screen
            # whatever the DPI awareness; divided by the display scaling below.
            import ctypes
            user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
            hdc = user32.GetDC(0)
            try:
                sw, sh = gdi32.GetDeviceCaps(hdc, 118), gdi32.GetDeviceCaps(hdc, 117)
            finally:
                user32.ReleaseDC(0, hdc)
            if sw <= 0 or sh <= 0:
                raise RuntimeError(f"GetDeviceCaps {sw}x{sh}")
        else:
            screens = webview.screens
            screens = screens() if callable(screens) else screens  # function or property by version
            sw, sh = screens[0].width, screens[0].height
    except Exception as e:
        print(f"window_size: screen size unknown ({type(e).__name__}: {e})", file=sys.stderr)
        return 1000, 680
    if scale is None:
        scale = 1.0
        if os.name == "nt":
            try:
                import ctypes
                scale = ctypes.windll.shcore.GetScaleFactorForDevice(0) / 100 or 1.0
            except Exception:
                pass
    sw, sh = sw / scale, sh / scale
    w = int(sw * 0.92)
    h = min(int(sh * 0.86), int(w * 0.68))  # always wider than high
    return w, h


def main(argv):
    api = Api()
    # command line: taxsoma <befehl> ... (first argument a word, not an option); see cli.py
    # -h/--help too: it used to fall through and open the window, which hangs a scripted call
    if argv and (not argv[0].startswith("-") or argv[0] in ("-h", "--help")):
        import cli
        sys.exit(cli.main(api, argv))
    if "--mcp" in argv:
        import mcp_server
        mcp_server.serve(api, APP_VERSION)
        return
    if "--selftest" in argv:
        r = api.info()
        try:
            from webview.util import parse_file_type
            for types in FILE_TYPES.values():
                for t in types:
                    parse_file_type(t)
            r["file_filters_ok"] = True
        except Exception as e:
            r["ok"] = r["file_filters_ok"] = False
            r["error"] = f"file filter: {e}"
        try:  # receipt scans from the phone: QR code and TLS certificate must be bundled
            import segno
            import scan_receiver
            from cryptography import x509  # noqa: F401
            segno.make("taxsoma-scan:1?selftest", error="m").svg_data_uri()
            r["scan_ok"] = bool(scan_receiver.Pairing)
        except Exception as e:
            r["ok"] = r["scan_ok"] = False
            r["error"] = f"scan receiver: {e}"
        text = json.dumps(r, indent=1, ensure_ascii=False)
        # a windowed Windows build has no console (sys.stdout is None): also write a file
        with open(os.path.join(config_dir(), "selftest.json"), "w", encoding="utf-8") as f:
            f.write(text)
        if sys.stdout:
            print(text)
        sys.exit(0 if r.get("eric_ok") and r.get("file_filters_ok") and r.get("scan_ok") else 1)
    import webview
    if api._pairing.exists():
        api._receiver.start()  # receipts from the paired phone while the window is open
    with open(ui_path(), encoding="utf-8") as f:
        page = f.read()
    # html= instead of a file path: pywebview then starts no local HTTP server (no open port)
    netlog.run_background(config_dir(), "Programmstart")
    width, height = window_size(webview)
    api._window = webview.create_window(f"taxsoma {APP_VERSION}", html=page, js_api=api,
                                       width=width, height=height,
                                       min_size=(min(720, width), min(480, height)))
    webview.start(debug="--debug" in argv, private_mode=True)
    if api._update_finish is not None:  # staged update: Linux restarts here, Windows' swap script waits
        import updater
        try:
            api._receiver.stop()
            api._update_finish()
        except Exception as e:  # windowed build: no console, the log is the only trace
            updater.log(f"finish failed: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
