"""Password of an ELSTER certificate file, kept GPG encrypted in the standard Unix password store.

  pin = cert_pin.get(eric, "/path/cert.pfx")

Order: $ERIC_CERT_PIN -> `pass show elster/<cert file name>` -> prompt (getpass). A typed
password is checked locally with ERiC (certificate opened, nothing sent) and only then saved
with `pass insert`, so the next run needs no prompt. The password is never written to a plain
file or passed on a command line. TAXSOMA_PASS_PREFIX changes the entry prefix (default "elster").
"""
import getpass
import os
import shutil
import subprocess
import sys


def entry(cert):
    name = os.path.splitext(os.path.basename(cert))[0]
    return f"{os.environ.get('TAXSOMA_PASS_PREFIX', 'elster')}/{name}"


def _load(cert):
    if not shutil.which("pass"):
        return None
    r = subprocess.run(["pass", "show", entry(cert)], capture_output=True, text=True)
    return r.stdout.split("\n", 1)[0] if r.returncode == 0 and r.stdout.strip() else None


def _save(cert, pin):
    if not shutil.which("pass"):
        print("pass not installed, password not saved", file=sys.stderr)
        return False
    # -m reads from stdin, so the password never appears in the process list
    r = subprocess.run(["pass", "insert", "-m", "-f", entry(cert)], input=pin + "\n",
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(f"pass insert failed: {r.stderr.strip()}", file=sys.stderr)
    return r.returncode == 0


def get(eric, cert, save=True, interactive=True):
    """Return the checked password for cert; exits on a wrong or empty password.

    interactive=False (timers, batch jobs): never prompt, exit if no stored password exists."""
    pin = os.environ.get("ERIC_CERT_PIN")
    source = "ERIC_CERT_PIN"
    if not pin:
        pin, source = _load(cert), f"pass {entry(cert)}"
    if not pin and not interactive:
        sys.exit(f"no stored certificate password (pass {entry(cert)}); run once interactively")
    if not pin:
        try:
            pin = getpass.getpass(f"Passwort der Zertifikatsdatei {os.path.basename(cert)}: ")
        except EOFError:
            pin = None
        source = "prompt"
    if not pin:
        sys.exit("no certificate password given")
    rc, out = eric.check_pin(cert, pin)
    if rc != 0:
        sys.exit(f"certificate password from {source} rejected (rc {rc}): {out[:300]}")
    if source == "prompt" and save and _save(cert, pin):
        print(f"password saved GPG encrypted: pass {entry(cert)}")
    elif source != "prompt":
        print(f"certificate password from {source}")
    return pin
