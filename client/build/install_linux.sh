#!/bin/sh
# Installer inside taxsoma-<version>-linux-x64.run (makeself runs it in the unpacked folder).
#   sh taxsoma-<version>-linux-x64.run                    -> ~/.local/share/taxsoma, no root needed
#   sh taxsoma-<version>-linux-x64.run -- /opt/taxsoma    -> other target (needs write access)
set -e
target=${1:-${XDG_DATA_HOME:-$HOME/.local/share}/taxsoma}
src=$(pwd)
echo "taxsoma wird nach $target installiert"
rm -rf "$target.new"
mkdir -p "$target.new"
cp -a "$src/." "$target.new/"
rm -f "$target.new/install.sh"
rm -rf "$target.old"
[ -d "$target" ] && mv "$target" "$target.old"
mv "$target.new" "$target"
rm -rf "$target.old"

bindir=$HOME/.local/bin
mkdir -p "$bindir"
ln -sf "$target/taxsoma" "$bindir/taxsoma"

apps=${XDG_DATA_HOME:-$HOME/.local/share}/applications
mkdir -p "$apps"
cat > "$apps/taxsoma.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=taxsoma
Comment=Steuerdaten prüfen und an ELSTER senden
Exec=$target/taxsoma
Terminal=false
Categories=Office;Finance;
EOF

if ! "$target/taxsoma" --selftest >/dev/null 2>&1; then
    echo "Warnung: Selbsttest fehlgeschlagen, Details: $target/taxsoma --selftest"
fi
missing=""
for lib in libgtk-3.so.0 libwebkit2gtk-4.1.so.0; do
    ldconfig -p 2>/dev/null | grep -q "$lib" || missing="$missing $lib"
done
[ -n "$missing" ] && echo "Hinweis: für das Fenster fehlen$missing (Paket z. B. libwebkit2gtk-4.1-0); taxsoma --mcp geht trotzdem."
echo "Fertig. Start: taxsoma (oder im Anwendungsmenü). KI-Assistent: $target/taxsoma --mcp"
