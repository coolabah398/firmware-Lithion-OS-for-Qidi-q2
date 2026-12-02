#!/bin/sh
# Install Lithion OS AI Guardian (optional). Leaves it DISABLED.
# Usage: ./install.sh [PRINTER_DATA] [MOONRAKER_DIR]
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
PD="${1:-$HOME/printer_data}"; MR="${2:-$HOME/moonraker}"
CFG="$PD/config"; mkdir -p "$CFG/addons.d" "$CFG/ai-guardian"
[ -f "$CFG/addons.d/00-placeholder.conf" ] || echo "# keeps [include addons.d/*.conf] valid - do not delete" > "$CFG/addons.d/00-placeholder.conf"
[ -f "$CFG/addons.d/00-placeholder.cfg" ] || echo "# placeholder for [include addons.d/*.cfg]" > "$CFG/addons.d/00-placeholder.cfg"
ln -sf "$HERE/moonraker/ai_guardian.py" "$MR/moonraker/components/ai_guardian.py"
# Keep Moonraker's update_manager from showing the repo as "dirty" because of this untracked symlink.
if [ -d "$MR/.git" ]; then
    mkdir -p "$MR/.git/info"
    ex="$MR/.git/info/exclude"
    touch "$ex"
    grep -qxF 'moonraker/components/ai_guardian.py' "$ex" || echo 'moonraker/components/ai_guardian.py' >> "$ex"
fi
sed "s#~/printer_data#$PD#g" "$HERE/moonraker/ai-guardian.conf" > "$CFG/addons.d/ai-guardian.conf"
cp "$HERE/klipper/ai_guardian_macros.cfg" "$CFG/addons.d/ai_guardian_macros.cfg"
[ -f "$CFG/ai-guardian/settings.json" ] || cp "$HERE/defaults.json" "$CFG/ai-guardian/settings.json"
# Every install or upgrade leaves the add-on DISABLED, even when older settings are kept
# (an older settings.json may say enabled; a renamed safe-boot flag may no longer apply).
python3 - "$CFG/ai-guardian/settings.json" <<'PY'
import json, os, sys
p = sys.argv[1]
s = json.load(open(p))
for k in ("enabled", "diagnostics", "repairs", "cloud", "quality_monitor"):
    s[k] = False
tmp = p + ".tmp"
with open(tmp, "w") as f:
    json.dump(s, f, indent=2, sort_keys=True); f.flush(); os.fsync(f.fileno())
os.rename(tmp, p)
PY
grep -q '^\[include addons.d/\*.conf\]' "$CFG/moonraker.conf" || printf '\n[include addons.d/*.conf]\n' >> "$CFG/moonraker.conf"
grep -q '^\[include addons.d/\*.cfg\]' "$CFG/printer.cfg" || echo "NOTE: add [include addons.d/*.cfg] to printer.cfg for the AI_GUARDIAN_* macros"
echo "Installed (DISABLED). Restart Moonraker, then RESTART Klipper when idle. Turn on with AI_GUARDIAN_ON or 'lithion-ai on'."
