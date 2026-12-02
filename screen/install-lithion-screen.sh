#!/bin/sh
# Lithion OS touchscreen look for HelixScreen (data files only). Usage:
#   ./install-lithion-screen.sh [HELIXSCREEN_DIR] [HELIXSCREEN_CONFIG_DIR]
# Defaults: /opt/helixscreen and $HOME/helixscreen/config. Originals are backed up once to *.pre-lithion.
# Restart HelixScreen afterwards. Undo: ./install-lithion-screen.sh --restore [same dirs]
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
RESTORE=0; [ "${1:-}" = "--restore" ] && { RESTORE=1; shift; }
HS="${1:-/opt/helixscreen}"; CFG="${2:-$HOME/helixscreen/config}"
[ -d "$HS/assets/images" ] || { echo "HelixScreen not found in $HS"; exit 2; }
IMG="$HS/assets/images"
for rel in $(cd "$HERE/assets/images" && find . -type f | sed 's#^\./##'); do
  dst="$IMG/$rel"
  if [ $RESTORE = 1 ]; then
    [ -f "$dst.pre-lithion" ] && mv -f "$dst.pre-lithion" "$dst"
  else
    [ -f "$dst" ] && [ ! -f "$dst.pre-lithion" ] && cp -p "$dst" "$dst.pre-lithion"
    cp "$HERE/assets/images/$rel" "$dst.tmp" && mv -f "$dst.tmp" "$dst"
  fi
done
[ $RESTORE = 1 ] && { echo "Original HelixScreen splash restored. Pick another theme in Settings > Appearance."; exit 0; }
mkdir -p "$CFG/themes" "$CFG/custom_images"
cp "$HERE/helixscreen/themes/lithion-os.json" "$CFG/themes/lithion-os.json"
cp "$HERE/helixscreen/custom_images/lithion-q2.png" "$CFG/custom_images/lithion-q2.png"
if [ -f "$CFG/settings.json" ]; then
  python3 - "$CFG/settings.json" <<'PY'
import json, os, sys
p = sys.argv[1]; s = json.load(open(p))
s.setdefault('display', {})['theme'] = 'lithion-os'
s['dark_mode'] = True
for pr in (s.get('printers') or {}).values():
    pr['printer_image'] = 'custom:lithion-q2'
tmp = p + '.tmp'
with open(tmp, 'w') as f:
    json.dump(s, f, indent=2); f.flush(); os.fsync(f.fileno())
os.rename(tmp, p)
PY
fi
echo "Lithion OS screen installed. Restart HelixScreen (sudo systemctl restart helixscreen)."
