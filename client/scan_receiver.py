"""Receive receipt scans (PDF) from the taxsoma Scanner app on the user's phone, in the local network.

Pairing: the window shows a QR code with
    taxsoma-scan:1?h=<LAN IPv4 list>&p=<port>&t=<token>&fp=<sha256 of the TLS certificate>
The app keeps it and later POSTs each PDF to https://<ip>:<port>/scan with the token. The app
trusts exactly this certificate (fingerprint pinning), so nothing goes to a third party and a
device pretending to be the PC on the same Wi-Fi gets nothing.

The listener runs only while the window is open and a phone is paired. Key, certificate and
token live in <config>/scan (mode 600); "Neu koppeln" replaces them, which unpairs every phone.
"""
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_PDF = 40 * 1024 * 1024
DEFAULT_PORT = 47317


def lan_addresses():
    """Private IPv4 addresses of this computer, best guess first (the one with the default route)."""
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent; picks the outgoing interface
        found.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for a in found:
        ip = ipaddress.ip_address(a)
        if ip.is_private and not ip.is_loopback and not ip.is_link_local and a not in out:
            out.append(a)
    return out


class Pairing:
    def __init__(self, conf_dir, write):
        self.dir = os.path.join(conf_dir, "scan")
        self.write = write  # private_write(path, data) of the client
        self.key = os.path.join(self.dir, "key.pem")
        self.cert = os.path.join(self.dir, "cert.pem")
        self.meta = os.path.join(self.dir, "pairing.json")

    def exists(self):
        return all(os.path.exists(p) for p in (self.key, self.cert, self.meta))

    def load(self):
        with open(self.meta, encoding="utf-8") as f:
            return json.load(f)

    def create(self, port=DEFAULT_PORT):
        """New key, certificate and token (unpairs phones paired before)."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "taxsoma scan receiver")])
        now = dt.datetime.now(dt.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=3650))
                .sign(key, hashes.SHA256()))
        der = cert.public_bytes(serialization.Encoding.DER)
        self.write(self.key, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        self.write(self.cert, cert.public_bytes(serialization.Encoding.PEM))
        meta = {"port": port, "token": secrets.token_urlsafe(24), "fp": hashlib.sha256(der).hexdigest(),
                "created": now.isoformat(timespec="seconds")}
        self.write(self.meta, json.dumps(meta, indent=1))
        return meta

    def uri(self, meta, port=None):
        hosts = ",".join(lan_addresses())
        return f"taxsoma-scan:1?h={hosts}&p={port or meta['port']}&t={meta['token']}&fp={meta['fp']}"


class Receiver:
    """HTTPS listener for POST /scan; calls on_scan(path) for every stored PDF."""

    def __init__(self, pairing, out_dir, on_scan=None):
        self.pairing, self.out_dir, self.on_scan = pairing, out_dir, on_scan
        self.server = None
        self.thread = None
        self.port = None
        self.error = None

    def running(self):
        return self.server is not None

    def start(self):
        if self.server or not self.pairing.exists():
            return self.running()
        meta = self.pairing.load()
        token = meta["token"].encode()
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "taxsoma"
            sys_version = ""

            def log_message(self, *a):  # no access log (file names can be personal)
                pass

            def _answer(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/ping" and hmac.compare_digest(self.headers.get("X-Taxsoma-Token", "").encode(), token):
                    return self._answer(200, {"ok": True, "app": "taxsoma"})
                self._answer(404, {"ok": False})

            def do_POST(self):
                if self.path != "/scan":
                    return self._answer(404, {"ok": False})
                if not hmac.compare_digest(self.headers.get("X-Taxsoma-Token", "").encode(), token):
                    return self._answer(403, {"ok": False, "error": "nicht gekoppelt"})
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_PDF:
                    return self._answer(413, {"ok": False, "error": "PDF fehlt oder zu groß (max. 40 MB)"})
                data = self.rfile.read(n)
                if not data.startswith(b"%PDF-"):
                    return self._answer(415, {"ok": False, "error": "kein PDF"})
                name = re.sub(r"[^\w.\- ]+", "_", self.headers.get("X-Taxsoma-Name", "") or "Scan")[:80].strip() or "Scan"
                name = re.sub(r"(?i)\.pdf$", "", name)
                stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
                path = os.path.join(receiver.out_dir, f"{stamp}_{name}.pdf")
                receiver.pairing.write(path, data)
                if receiver.on_scan:
                    try:
                        receiver.on_scan(path)
                    except Exception:
                        pass
                self._answer(200, {"ok": True, "file": os.path.basename(path), "bytes": len(data)})

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(self.pairing.cert, self.pairing.key)
        for port in (meta["port"], 0):  # fixed port, else any free one (then the phone must pair again)
            try:
                srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
                break
            except OSError as e:
                self.error = f"Port {port}: {e}"
                srv = None
        if srv is None:
            return False
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        srv.daemon_threads = True
        self.server, self.port = srv, srv.server_address[1]
        self.thread = threading.Thread(target=srv.serve_forever, name="scan-receiver", daemon=True)
        self.thread.start()
        return True

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.server = self.thread = self.port = None
