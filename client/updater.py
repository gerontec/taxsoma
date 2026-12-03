"""Update check and self-update of the taxsoma desktop client from GitHub releases.

check()   asks https://api.github.com/repos/gerontec/taxsoma/releases/latest (only when the user
          presses the button or switched on automatic updates; GitHub sees the IP address).
install() downloads the package for this platform, verifies its SHA-256 against the digest GitHub
          publishes for the release asset, and replaces the installation:
          Windows: unpack next to the program, a small PowerShell script waits until taxsoma has
                   ended, swaps the folders and starts the new version (settings live in %APPDATA%).
          Linux:   runs the .run installer into the current folder, then the new version is started.
Only packaged builds (PyInstaller) update themselves; a source checkout only reports the version.
"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile

REPO = "gerontec/taxsoma"
API = f"https://api.github.com/repos/{REPO}/releases/latest"


def parse(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v).split("-")[0])[:3]) or (0,)


def platform_asset():
    if os.name == "nt":
        return re.compile(r"^taxsoma-[\d.]+-windows-x64\.zip$")
    if sys.platform.startswith("linux"):
        return re.compile(r"^taxsoma-[\d.]+-linux-x64\.run$")
    return None


def install_dir():
    return os.path.dirname(os.path.abspath(sys.executable))


def can_self_update():
    return bool(getattr(sys, "frozen", False)) and platform_asset() is not None


def check(current):
    import requests
    r = requests.get(API, timeout=15, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"taxsoma/{current}"})
    r.raise_for_status()
    rel = r.json()
    version = rel["tag_name"].lstrip("v")
    pat = platform_asset()
    asset = next((a for a in rel.get("assets", []) if pat and pat.match(a["name"])), None)
    return {"current": current, "latest": version, "newer": parse(version) > parse(current),
            "url": rel.get("html_url"), "notes": (rel.get("body") or "")[:3000],
            "published": rel.get("published_at"),
            "asset": asset and {"name": asset["name"], "size": asset["size"],
                                "download": asset["browser_download_url"], "digest": asset.get("digest")},
            "self_update": can_self_update()}


def download(asset, dest_dir, progress=None):
    import requests
    digest = (asset.get("digest") or "")
    if not digest.startswith("sha256:"):
        raise RuntimeError("GitHub liefert keine Prüfsumme für das Paket – Update abgebrochen")
    path = os.path.join(dest_dir, asset["name"])
    h = hashlib.sha256()
    done = 0
    with requests.get(asset["download"], stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, asset.get("size") or 0)
    if h.hexdigest() != digest.split(":", 1)[1]:
        os.remove(path)
        raise RuntimeError("Prüfsumme stimmt nicht – Download verworfen")
    return path


def windows_swap_script(pid, target, new, old, exe):
    """PowerShell: wait for taxsoma (pid) to end, move target -> old, new -> target, start exe."""
    q = lambda s: "'" + s.replace("'", "''") + "'"  # noqa: E731
    base = lambda p: p.rstrip("\\/").replace("/", "\\").split("\\")[-1]  # noqa: E731
    return f"""$ErrorActionPreference = 'Stop'
Wait-Process -Id {pid} -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1
Get-Process msedgewebview2 -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like ({q(target)} + '*') }} | Stop-Process -Force -ErrorAction SilentlyContinue
for ($i = 0; $i -lt 20; $i++) {{ try {{ Rename-Item -LiteralPath {q(target)} -NewName {q(base(old))}; break }} catch {{ Start-Sleep -Milliseconds 500 }} }}
if (Test-Path -LiteralPath {q(target)}) {{ Remove-Item -LiteralPath {q(new)} -Recurse -Force; Start-Process -FilePath {q(exe)}; exit 1 }}
Rename-Item -LiteralPath {q(new)} -NewName {q(base(target))}
Start-Process -FilePath {q(exe)}
Start-Sleep -Seconds 5
Remove-Item -LiteralPath {q(old)} -Recurse -Force -ErrorAction SilentlyContinue
"""


def install(info, progress=None):
    """Download, verify and stage the update. Returns a function that finishes it after the window
    has closed (swap and restart)."""
    if not can_self_update():
        raise RuntimeError("Selbst-Update nur im fertigen Paket; bitte von GitHub laden")
    if not info.get("asset"):
        raise RuntimeError("Kein Paket für dieses System in der neuesten Version")
    target = install_dir()
    work = tempfile.mkdtemp(prefix="taxsoma-update-")
    pkg = download(info["asset"], work, progress)
    exe = os.path.join(target, os.path.basename(sys.executable))
    if os.name == "nt":
        import zipfile
        new = target + ".new"
        old = target + ".old"
        for d in (new, old):
            if os.path.isdir(d):
                import shutil
                shutil.rmtree(d, ignore_errors=True)
        with zipfile.ZipFile(pkg) as z:
            for n in z.namelist():
                parts = n.replace("\\", "/").split("/")
                if ".." in parts or n.startswith(("/", "\\")):
                    raise RuntimeError(f"unsicherer Pfad im Paket: {n}")
            z.extractall(work)
        inner = os.path.join(work, "taxsoma")
        if not os.path.isfile(os.path.join(inner, "taxsoma.exe")):
            raise RuntimeError("Paket ohne taxsoma.exe")
        os.replace(inner, new) if os.path.splitdrive(inner)[0] == os.path.splitdrive(new)[0] else \
            __import__("shutil").move(inner, new)
        script = os.path.join(work, "swap.ps1")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(windows_swap_script(os.getpid(), target, new, old, exe))

        def finish():
            flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
            subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                              "-File", script], creationflags=flags, close_fds=True)
        return finish

    # Linux: the installer swaps the folder itself (running files stay valid until exit)
    r = subprocess.run(["sh", pkg, "--quiet", "--", target], capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"Installer fehlgeschlagen: {(r.stderr or r.stdout)[-800:]}")

    def finish():
        subprocess.Popen([exe], start_new_session=True, close_fds=True)
    return finish
