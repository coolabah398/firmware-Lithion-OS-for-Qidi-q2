#!/bin/sh
# Remove Lithion OS AI Guardian. Printing is unaffected. Settings/history kept unless --purge.
# Usage: ./uninstall.sh [PRINTER_DATA] [MOONRAKER_DIR] [--purge]
PD="${1:-$HOME/printer_data}"; MR="${2:-$HOME/moonraker}"; CFG="$PD/config"
HERE="$(cd "$(dirname "$0")" && pwd)"
# Disable and stop only this installation; no global pkill.
LITHION_AI_CONFIG_DIR="$CFG" MOONRAKER_URL="${MOONRAKER_URL:-http://127.0.0.1:7125}" "$HERE/bin/lithion-ai" panic || exit 1
rm -f "$MR/moonraker/components/ai_guardian.py" "$CFG/addons.d/ai-guardian.conf" "$CFG/addons.d/ai_guardian_macros.cfg"
[ -f "$CFG/addons.d/00-placeholder.conf" ] || echo "# keeps [include addons.d/*.conf] valid - do not delete" > "$CFG/addons.d/00-placeholder.conf"
case "$3" in --purge) rm -rf "$CFG/ai-guardian" "$CFG/ai-guardian.disabled";; esac
echo "AI Guardian removed. Restart Moonraker (and RESTART Klipper when idle)."
