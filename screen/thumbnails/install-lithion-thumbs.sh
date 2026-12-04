#!/bin/sh
# Lithion OS model pictures for print files without one.
#   ./install-lithion-thumbs.sh                 install (needs sudo), then pictures appear for new and existing files
#   ./install-lithion-thumbs.sh --restore       remove the service again (pictures already added stay)
#   ./install-lithion-thumbs.sh --restore --strip   also remove every picture this tool added (files back to original)
# Only comment lines are added at the top of a file; printing instructions never change. Files that already have a
# picture, the file that is printing/paused and a file named in a power-loss record are never touched.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
PD="${PRINTER_DATA:-$HOME/printer_data}"; GC="$PD/gcodes"; CF="$PD/config"; DIR="$HOME/lithion-thumbs"; U="$(id -un)"
SD=/etc/systemd/system
if [ "${1:-}" = "--restore" ]; then
  sudo systemctl disable --now lithion-thumbs.path 2>/dev/null || true
  sudo rm -f "$SD/lithion-thumbs.path" "$SD/lithion-thumbs.service"; sudo systemctl daemon-reload
  if [ "${2:-}" = "--strip" ] && [ -f "$DIR/lithion_thumbs.py" ]; then python3 "$DIR/lithion_thumbs.py" "$GC" --strip; fi
  rm -rf "$DIR"; echo "Lithion OS thumbnails removed."; exit 0
fi
[ -d "$GC" ] || { echo "print folder $GC not found (set PRINTER_DATA)"; exit 2; }
command -v python3 >/dev/null || { echo "python3 is required"; exit 2; }
mkdir -p "$DIR"; cp "$HERE/lithion_thumbs.py" "$DIR/"
for f in lithion-thumbs.service lithion-thumbs.path; do
  sed -e "s#@USER@#$U#g" -e "s#@DIR@#$DIR#g" -e "s#@GCODES@#$GC#g" -e "s#@CONFIG@#$CF#g" "$HERE/$f" | sudo tee "$SD/$f" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now lithion-thumbs.path
sudo systemctl start --no-block lithion-thumbs.service
echo "Installed. Existing files get their pictures in the background; new uploads a minute after they arrive."
