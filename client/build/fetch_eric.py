#!/usr/bin/env python3
"""Fetch the newest ERiC for one platform from the ELSTER developer area and keep only what
the taxsoma client needs (used by the Windows release build on GitHub Actions).

  ELSTER_DEV_USER=... ELSTER_DEV_PASS=... python fetch_eric.py --platform Windows-x86_64 --out eric

The developer area sits behind a login (username/password form with CSRF token). Before every
download page ELSTER shows the ERiC licence contract; the manufacturer allowed this build to
accept it (--accept-licence). ERiC may only be passed on as part of the product (licence § 4),
so the result goes into the taxsoma package and nowhere else.

Output (--out): the core libraries, plugins/ with the plugins taxsoma uses, ERiC-Lizenz.pdf
(contains the open source notices) and eric_version.txt.
"""
import argparse
import os
import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

BASE = "https://www.elster.de"
LOGIN_URL = BASE + "/elsterweb/entwickler/login"
INDEX = BASE + "/elsterweb/entwickler/infoseite/eric"
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
JAR_RE = re.compile(r"/ERiC-(\d+(?:\.\d+){2,3})-([A-Za-z0-9_\-]+?)\.jar$")
# plugins the client uses: property tax Bavaria, income tax, data retrieval (VaSt, mailbox), messages
PLUGINS = ["commonData", "checkGrundsteuerBY", "checkESt_2024", "checkESt_2025",
           "checkElsterDatenabholung", "checkVaSt", "checkElsterNachricht",
           "checkErbschaftsteuer", "checkSchenkungsteuer", "checkEUER_2025"]


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.csrf = [], None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag == "input" and a.get("name") == "_csrf" and self.csrf is None:
            self.csrf = a.get("value")


def parse(html):
    p = Page()
    p.feed(html)
    return p


def vkey(v):
    return tuple(int(x) for x in v.split("."))


def login(s, user, pw):
    r = s.get(LOGIN_URL, timeout=60)
    r.raise_for_status()
    csrf = parse(r.text).csrf
    if not csrf:
        sys.exit("login page: no _csrf token")
    r = s.post(LOGIN_URL, data={"username": user, "password": pw, "_csrf": csrf, "entwicklerLogin": ""},
               timeout=60)
    r.raise_for_status()
    if "entwicklerLoginForm" in r.text:
        sys.exit("login failed")
    print("login ok")


def open_download_page(s, accept):
    r = s.get(INDEX, timeout=60)
    r.raise_for_status()
    majors = sorted({int(m.group(1)) for h in parse(r.text).links
                     if (m := re.search(r"/download_eric_(\d+)$", h))})
    if not majors:
        sys.exit("no download_eric_NN page linked")
    r = s.get(f"{BASE}/elsterweb/entwickler/infoseite/download_eric_{majors[-1]}", timeout=60)
    r.raise_for_status()
    if "/lizenzvertrag/" in r.url:
        if not accept:
            sys.exit("licence contract shown; run with --accept-licence")
        csrf = parse(r.text).csrf
        r = s.post(r.url, data={"_csrf": csrf}, timeout=60)
        r.raise_for_status()
        if "/lizenzvertrag/" in r.url:
            sys.exit("licence not accepted")
        print(f"licence ERiC {majors[-1]} accepted")
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", default="Windows-x86_64")
    ap.add_argument("--out", required=True)
    ap.add_argument("--accept-licence", action="store_true")
    ap.add_argument("--work", default=os.environ.get("RUNNER_TEMP") or ".")
    a = ap.parse_args()
    user, pw = (os.environ.get(k, "").strip() for k in ("ELSTER_DEV_USER", "ELSTER_DEV_PASS"))
    if not (user and pw):
        sys.exit("ELSTER_DEV_USER / ELSTER_DEV_PASS not set")

    s = requests.Session()
    s.headers["User-Agent"] = UA
    login(s, user, pw)
    page = open_download_page(s, a.accept_licence)
    jars = {}
    for h in parse(page.text).links:
        full = urljoin(page.url, h)
        m = JAR_RE.search(urlparse(full).path)
        if m and m.group(2) == a.platform:
            jars[m.group(1)] = full
    if not jars:
        sys.exit(f"no {a.platform} jar on the download page")
    version = max(jars, key=vkey)
    jar = Path(a.work) / f"ERiC-{version}-{a.platform}.jar"
    print(f"downloading ERiC {version} {a.platform}")
    with s.get(jars[version], stream=True, timeout=600) as r:
        r.raise_for_status()
        with open(jar, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    if not zipfile.is_zipfile(jar):
        sys.exit("download is not a jar")

    out = Path(a.out)
    (out / "plugins").mkdir(parents=True, exist_ok=True)
    windows = a.platform.startswith("Windows")
    libdir = "dll" if windows else "lib"
    ext = ".dll" if windows else (".dylib" if a.platform.startswith("Darwin") else ".so")
    want_plugins = {(p if windows else "lib" + p) + ext for p in PLUGINS}
    found_plugins = set()
    with zipfile.ZipFile(jar) as z:
        for n in z.namelist():
            parts = n.split("/")
            if ".." in parts or n.startswith("/"):
                sys.exit(f"unsafe path in jar: {n}")
            if n.endswith("/lizenz.pdf"):
                (out / "ERiC-Lizenz.pdf").write_bytes(z.read(n))
            elif len(parts) >= 2 and parts[-2] == libdir and parts[-1].endswith(ext):
                (out / parts[-1]).write_bytes(z.read(n))
            elif len(parts) >= 3 and parts[-3] == libdir and parts[-2] == "plugins" and parts[-1] in want_plugins:
                (out / "plugins" / parts[-1]).write_bytes(z.read(n))
                found_plugins.add(parts[-1])
    missing = want_plugins - found_plugins
    if missing:
        sys.exit(f"plugins missing in ERiC {version}: {sorted(missing)}")
    if not (out / ("ericapi" + ext if windows else "libericapi" + ext)).exists():
        sys.exit("ericapi library missing")
    (out / "eric_version.txt").write_text(version + "\n")
    jar.unlink()
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"ERiC {version} -> {out} ({size / 1e6:.0f} MB, {len(found_plugins)} plugins)")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as f:
            f.write(f"eric_version={version}\n")


if __name__ == "__main__":
    main()
