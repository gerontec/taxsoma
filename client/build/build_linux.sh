#!/bin/bash
# Build the Linux package of the taxsoma desktop client: a self-extracting installer like the
# NVIDIA driver (sh taxsoma-<version>-linux-x64.run).
#
#   ERIC_DIR=/path/to/eric-subset ERIC_HERSTELLER_ID=<id> client/build/build_linux.sh
#
# The package carries Python, pywebview, PyGObject and the taxsoma code (PyInstaller) plus the
# ERiC shared libraries. ERiC exists only as glibc .so files, so it is shipped next to the
# program, not linked statically. The window uses the system's GTK 3 and WebKitGTK 4.1 (present on
# current desktops: Ubuntu 22.04+, Debian 12+, Fedora, Mint); without them `taxsoma --mcp` and
# `--selftest` still work.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
client=$(dirname "$here")
api=$(dirname "$client")/elster_api
python=${PYTHON:-python3}
[ -f "${ERIC_DIR:-}/libericapi.so" ] || { echo "ERIC_DIR must hold libericapi.so" >&2; exit 1; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
extra=()
if [ -n "${ERIC_HERSTELLER_ID:-}" ]; then
    [[ "$ERIC_HERSTELLER_ID" =~ ^[0-9]+$ ]] || { echo "ERIC_HERSTELLER_ID must be digits" >&2; exit 1; }
    printf '%s' "$ERIC_HERSTELLER_ID" > "$work/hersteller_id.txt"
    extra+=(--add-data "$work/hersteller_id.txt:.")
else
    echo "warning: no ERIC_HERSTELLER_ID, the package can check but not send" >&2
fi

"$python" -m PyInstaller --noconfirm --clean --name taxsoma \
    --distpath "$client/dist" --workpath "$work/pyi" --specpath "$work" \
    --paths "$api" \
    --hidden-import vast --hidden-import postfach --hidden-import otto_lib --hidden-import cert_pin \
    --hidden-import mcp_server --hidden-import tax_calc --hidden-import scan_receiver --hidden-import segno --hidden-import updater --hidden-import vast_import --hidden-import kap_import --hidden-import netlog --collect-data pdfminer --hidden-import erbst_calc --hidden-import schenkung_xml --hidden-import nachricht --hidden-import postfach --hidden-import brm --hidden-import euer_xml --hidden-import datev_import --hidden-import est_xml --hidden-import est_calc --hidden-import est_prefill \
    --collect-submodules webview \
    --hidden-import gi --hidden-import gi.repository.Gtk --hidden-import gi.repository.Gdk --hidden-import gi.repository.WebKit2 \
    --add-data "$client/ui:ui" \
    --add-data "$api/static/datenschutz-steuerverwaltung.txt:ui" \
    --add-data "$api/euer_felder_2025.json:." \
    --add-data "$ERIC_DIR:eric" \
    "${extra[@]}" \
    "$client/taxsoma_client.py"

dist="$client/dist/taxsoma"
# GTK/WebKit come from the system: bundled copies would look for WebKit's helper processes and
# the system's GTK modules under build-machine paths and break on other distributions.
# libstdc++ too: the frozen app puts _internal on LD_LIBRARY_PATH, WebKitWebProcess inherits it,
# and the system Mesa needs a newer libstdc++ than the build machine's (GLIBCXX_3.4.30 from
# Ubuntu 22.04 on a 3.4.33 system) -> "Could not create default EGL display", blank white window.
find "$dist/_internal" -maxdepth 1 \( -name 'libstdc++*' -o -name 'libgtk-3*' -o -name 'libgdk-3*' -o -name 'libwebkit2gtk*' \
    -o -name 'libjavascriptcoregtk*' -o -name 'libsoup*' -o -name 'libglib-2*' -o -name 'libgobject-2*' \
    -o -name 'libgio-2*' -o -name 'libgmodule-2*' -o -name 'libpango*' -o -name 'libcairo*' \
    -o -name 'libharfbuzz*' -o -name 'libfontconfig*' -o -name 'libfreetype*' -o -name 'libatk*' \
    -o -name 'libepoxy*' -o -name 'libX*' -o -name 'libwayland*' -o -name 'libxkb*' -o -name 'libgdk_pixbuf*' \) \
    -print -delete | sed 's|^|  system lib, not bundled: |'

cp "$here/LIESMICH-linux.txt" "$dist/LIESMICH.txt"
cp "$here/install_linux.sh" "$dist/install.sh"
chmod +x "$dist/install.sh"
"$dist/taxsoma" --selftest > "$work/selftest.json" || { cat "$work/selftest.json"; echo "selftest failed" >&2; exit 1; }
grep -E '"(eric_version|hersteller_id|file_filters_ok|scan_ok)"' "$work/selftest.json"

ver=$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$client/taxsoma_client.py")
run="$client/dist/taxsoma-$ver-linux-x64.run"
makeself --quiet --xz --nox11 "$dist" "$run" "taxsoma $ver" ./install.sh
echo "built: $run ($(du -h "$run" | cut -f1))"
