"""Network path to the ELSTER server, logged on every start and before every ELSTER connection.

Each entry: DNS answer, TCP connect time to port 443 and a traceroute (Windows tracert, Linux
traceroute or tracepath). Appended to <config>/netz.log, which the "Log" tab shows. ELSTER and many
providers drop ICMP/UDP probes, so "*" hops are normal; the TCP line shows whether the server answers.
"""
import datetime as dt
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

HOST = "datenannahme.elster.de"
PORT = 443
LOG_NAME = "netz.log"
MAX_BYTES = 1_000_000   # then netz.log -> netz.log.1 (one old file kept)
MAX_HOPS = 20
TIMEOUT = 120           # seconds for the whole traceroute

_lock = threading.Lock()


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _tcp(host, port):
    t = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=10) as s:
            peer = s.getpeername()[0]
        return f"TCP {host}:{port} erreichbar über {peer} in {(time.monotonic() - t) * 1000:.0f} ms", peer
    except OSError as e:
        return f"TCP {host}:{port} NICHT erreichbar nach {(time.monotonic() - t) * 1000:.0f} ms: {e}", None


def _dns(host):
    try:
        addrs = sorted({a[4][0] for a in socket.getaddrinfo(host, PORT, proto=socket.IPPROTO_TCP)})
        return "DNS " + host + " -> " + ", ".join(addrs)
    except OSError as e:
        return f"DNS {host} FEHLER: {e}"


def _trace_cmd(host):
    if os.name == "nt":
        return ["tracert", "-d", "-h", str(MAX_HOPS), "-w", "800", host]
    if shutil.which("traceroute"):
        return ["traceroute", "-n", "-q", "1", "-w", "1", "-m", str(MAX_HOPS), host]
    if shutil.which("tracepath"):
        return ["tracepath", "-n", "-m", str(MAX_HOPS), host]
    return None


def _trace(host):
    cmd = _trace_cmd(host)
    if cmd is None:
        return "traceroute: weder traceroute noch tracepath installiert (Paket traceroute oder iputils-tracepath)"
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000   # CREATE_NO_WINDOW: no console flashing up
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=TIMEOUT, **kw)
        enc = "oem" if os.name == "nt" else "utf-8"   # tracert writes in the console code page
        out = p.stdout.decode(enc, errors="replace")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("oem" if os.name == "nt" else "utf-8", errors="replace")
        out += f"\n(abgebrochen nach {TIMEOUT} s)"
    except OSError as e:
        return f"{cmd[0]}: {e}"
    lines = [ln.rstrip() for ln in out.splitlines() if ln.strip()]
    return "\n".join([" ".join(cmd)] + lines)


def log_path(conf_dir):
    return os.path.join(conf_dir, LOG_NAME)


def _append(conf_dir, text):
    path = log_path(conf_dir)
    try:
        if os.path.exists(path) and os.path.getsize(path) > MAX_BYTES:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


def run(conf_dir, reason, host=HOST):
    """Measure now (blocking, ~5-60 s) and append to the log. Returns the entry, or None when a
    measurement is already running."""
    if not _lock.acquire(blocking=False):
        return None
    try:
        t = time.monotonic()
        tcp, peer = _tcp(host, PORT)
        # trace the address the connection really used (IPv6 or IPv4), else the name
        parts = [f"=== {_now()} {host} ({reason})", _dns(host), tcp, _trace(peer or host)]
        parts.append(f"--- fertig in {time.monotonic() - t:.0f} s")
        entry = "\n".join(parts) + "\n\n"
        _append(conf_dir, entry)
        return entry
    finally:
        _lock.release()


def run_background(conf_dir, reason, host=HOST):
    """Never delays the caller: ELSTER traffic goes on while the route is measured."""
    threading.Thread(target=run, args=(conf_dir, reason, host), name="netlog", daemon=True).start()


def running():
    return _lock.locked()


def tail(path, max_bytes=200_000):
    """Last part of a log file as text ('' if missing)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    if size > max_bytes:
        text = "…\n" + text.split("\n", 1)[-1]
    return text


if __name__ == "__main__":
    print(run(sys.argv[1] if len(sys.argv) > 1 else ".", "manuell") or "läuft schon")
