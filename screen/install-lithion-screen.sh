#!/bin/sh
# Lithion OS touchscreen look for HelixScreen (data files only).
#   ./install-lithion-screen.sh [HELIXSCREEN_DIR] [HELIXSCREEN_CONFIG_DIR]
#   ./install-lithion-screen.sh --restore [HELIXSCREEN_DIR] [HELIXSCREEN_CONFIG_DIR]
# Defaults: /opt/helixscreen and $HOME/helixscreen/config. Restart HelixScreen afterwards.
# Every file it changes is recorded first (including files that did not exist), so --restore puts back the
# splash images, theme, printer image and settings exactly as they were. settings.json is checked before
# anything is changed, and the real file behind a symlink is updated with its owner and mode kept.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
MODE=install
[ "${1:-}" = "--restore" ] && { MODE=restore; shift; }
HS="${1:-/opt/helixscreen}"; CFG="${2:-$HOME/helixscreen/config}"
[ -d "$HS/assets/images" ] || { echo "HelixScreen not found in $HS"; exit 2; }
exec python3 - "$MODE" "$HERE" "$HS" "$CFG" <<'PY'
import json, os, shutil, sys
mode, here, hs, cfg = sys.argv[1:5]
man = os.path.join(cfg, '.lithion-screen-manifest.json')

def atomic_copy(src, dst):
    real = os.path.realpath(dst) if os.path.islink(dst) else dst
    tmp = real + '.lithion-tmp'
    shutil.copyfile(src, tmp)
    if os.path.exists(real):
        st = os.stat(real)
        os.chmod(tmp, st.st_mode & 0o7777)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
    os.replace(tmp, real)

if mode == 'restore':
    if not os.path.isfile(man):
        sys.exit('nothing to restore (no %s)' % man)
    for e in reversed(json.load(open(man))):
        if e['was'] == 'absent':
            if os.path.lexists(e['path']):
                os.remove(e['path'])
        else:
            atomic_copy(e['backup'], e['path'])
            os.remove(e['backup'])
    os.remove(man)
    print('Restored the previous HelixScreen look. Restart HelixScreen.')
    sys.exit(0)

if os.path.exists(man):
    sys.exit('Lithion OS screen is already installed - run with --restore first')
# 1. check settings.json BEFORE changing anything
settings = os.path.join(cfg, 'settings.json')
s = None
if os.path.exists(settings):
    s = json.load(open(settings))
    printers = s.get('printers')
    if not isinstance(printers, dict) or not any(isinstance(v, dict) for v in printers.values()):
        sys.exit('settings.json has no printer profile - nothing was changed')
# 2. plan every destination
plan = []
img = os.path.join(here, 'assets', 'images')
for root, _, files in os.walk(img):
    for f in files:
        src = os.path.join(root, f)
        plan.append((src, os.path.join(hs, 'assets', 'images', os.path.relpath(src, img))))
plan.append((os.path.join(here, 'helixscreen', 'themes', 'lithion-os.json'), os.path.join(cfg, 'themes', 'lithion-os.json')))
plan.append((os.path.join(here, 'helixscreen', 'custom_images', 'lithion-q2.png'), os.path.join(cfg, 'custom_images', 'lithion-q2.png')))
for _, dst in plan:
    if not os.path.isdir(os.path.dirname(dst)):
        os.makedirs(os.path.dirname(dst))
# 3. record and back up (settings.json too), then write the manifest before changing anything
entries = []
for dst in [d for _, d in plan] + ([settings] if s is not None else []):
    real = os.path.realpath(dst)
    if os.path.exists(real):
        bak = real + '.pre-lithion'
        shutil.copy2(real, bak)
        entries.append({'path': real, 'was': 'present', 'backup': bak})
    else:
        entries.append({'path': dst, 'was': 'absent'})
with open(man + '.tmp', 'w') as f:
    json.dump(entries, f, indent=1); f.flush(); os.fsync(f.fileno())
os.replace(man + '.tmp', man)
# 4. install files
for src, dst in plan:
    atomic_copy(src, dst)
# 5. select theme and printer image (active printer profile, else every printer profile)
if s is not None:
    s.setdefault('display', {})['theme'] = 'lithion-os'
    s['dark_mode'] = True
    active = s.get('active_printer_id')
    targets = [active] if isinstance(s['printers'].get(active), dict) else \
              [k for k, v in s['printers'].items() if isinstance(v, dict)]
    for k in targets:
        s['printers'][k]['printer_image'] = 'custom:lithion-q2'
    tmp = os.path.join(here, '.settings.lithion.json')
    with open(tmp, 'w') as f:
        json.dump(s, f, indent=2); f.flush(); os.fsync(f.fileno())
    atomic_copy(tmp, settings)
    os.remove(tmp)
print('Lithion OS screen installed. Restart HelixScreen (sudo systemctl restart helixscreen).')
PY
