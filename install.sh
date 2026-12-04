#!/bin/sh
# Per-user install: pipx (preferred) or pip --user, plus desktop entry and icon.
set -eu
cd "$(dirname "$0")"
if command -v pipx >/dev/null 2>&1; then
    pipx install --force --system-site-packages .
else
    python3 -m pip install --user --break-system-packages .
fi
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
icons="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
mkdir -p "$apps" "$icons"
cp data/io.github.resirect.EchoType.desktop "$apps/"
cp data/icons/io.github.resirect.EchoType.png "$icons/"
for kind in scalable symbolic; do
    mkdir -p "$icons/../../$kind/apps"
    cp data/icons/hicolor/$kind/apps/*.svg "$icons/../../$kind/apps/"
done
echo "EchoType installed. Open it from your app menu, or type echotype in a terminal to see the lyrics there."
