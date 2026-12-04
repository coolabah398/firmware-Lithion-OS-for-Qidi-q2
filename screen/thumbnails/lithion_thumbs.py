#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lithion OS thumbnail maker: give every G-code file in the print folder a model picture.

Slicers can embed a preview picture in a G-code file ("; thumbnail begin ..."); Moonraker shows it on the
touchscreen and in the web UI. Files without one (other slicers, or the slicer setting switched off) only show
a plain icon. This script draws the model from the file's own printing moves (a 3D-style view in the Lithion OS
colours) and adds it to the top of the file in the standard slicer format - as comment lines only, so no
printing instruction changes.

Safety rules:
  * files that already contain a thumbnail are never changed;
  * the file currently loaded by the printer (printing / paused) and the file named in a pending power-loss
    record are never changed;
  * files changed in the last 30 s (maybe still uploading) are left for the next run;
  * the new file is written next to the old one and swapped in atomically (an open file keeps its old bytes).

Usage:
  lithion_thumbs.py GCODES_DIR [--config-dir DIR] [--moonraker URL]   add missing thumbnails
  lithion_thumbs.py GCODES_DIR --strip                                 remove the thumbnails this script added
  lithion_thumbs.py --render FILE.gcode OUT.png                        only draw a picture (testing)
Python 3 standard library only (runs on the printer's Debian 11).
"""
import ast
import base64
import json
import math
import os
import re
import struct
import sys
import time
import urllib.request
import zlib

SIZE = 300
MARK_START = '; LITHION_THUMBNAIL_BLOCK_START'
MARK_END = '; LITHION_THUMBNAIL_BLOCK_END'
HAS_THUMB = re.compile(rb'(?m)^;\s*thumbnail(?:_[A-Za-z0-9]+)?\s+begin\s')
EXTS = ('.gcode', '.g', '.gco')
MAX_SEGMENTS = 120000
QUIET_SECONDS = 30
LAYER_MARK = re.compile(rb'^\s*(?:;\s*(?:LAYER_CHANGE|LAYER\s*:|AFTER_LAYER_CHANGE)|SET_PRINT_STATS_INFO\b.*CURRENT_LAYER)', re.I)
WORD = re.compile(r'([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))')
TEAL = (46, 230, 197)
VIOLET = (124, 92, 255)


# ------------------------------------------------------------------ G-code -> printed segments
def read_segments(path):
    """Extrusion moves as (x0, y0, z0, x1, y1, z1). Arcs are drawn as their chord.
    If the file has layer markers, printing before the first one (purge / prime lines) is left out.
    Memory stays bounded: when the list is full every second move is dropped and only every 2nd, 4th, ...
    later move is kept (an even sample of the whole print)."""
    with open(path, 'rb') as f:
        head = f.read(4 << 20)
    has_layers = any(LAYER_MARK.match(l) for l in head.splitlines())
    started = not has_layers
    segs = []
    keep_every, seen = 1, 0
    x = y = z = 0.
    e = 0.
    abs_xyz = abs_e = True
    with open(path, 'rb') as f:
        for raw in f:
            if not started and LAYER_MARK.match(raw):
                started = True
            if not raw or raw[:1] == b';':
                continue
            line = raw.split(b';', 1)[0].strip().upper()
            if not line:
                continue
            if line.startswith((b'G1', b'G0', b'G2', b'G3')) and line[2:3] in (b' ', b'X', b'Y', b'Z', b'E', b'F', b''):
                w = {k: float(v) for k, v in WORD.findall(line.decode('ascii', 'ignore')[2:])}
                nx = (x + w['X'] if 'X' in w else x) if not abs_xyz else w.get('X', x)
                ny = (y + w['Y'] if 'Y' in w else y) if not abs_xyz else w.get('Y', y)
                nz = (z + w['Z'] if 'Z' in w else z) if not abs_xyz else w.get('Z', z)
                printing = False
                if 'E' in w:
                    if abs_e:
                        printing = w['E'] > e + 1e-6
                        e = w['E']
                    else:
                        printing = w['E'] > 1e-6
                if printing and started and (nx != x or ny != y):
                    seen += 1
                    if seen % keep_every == 0:
                        segs.append((x, y, z, nx, ny, nz))
                        if len(segs) >= MAX_SEGMENTS:
                            segs = segs[::2]
                            keep_every *= 2
                x, y, z = nx, ny, nz
            elif line.startswith(b'G90'):
                abs_xyz = True
            elif line.startswith(b'G91'):
                abs_xyz = False
            elif line.startswith(b'M82'):
                abs_e = True
            elif line.startswith(b'M83'):
                abs_e = False
            elif line.startswith(b'G92'):
                w = {k: float(v) for k, v in WORD.findall(line.decode('ascii', 'ignore')[3:])}
                if 'E' in w:
                    e = w['E']
    return segs


# ------------------------------------------------------------------ drawing
def render(segs, size=SIZE):
    """3D-style (isometric) view, coloured by height, top layers drawn last. Returns RGBA bytes or None."""
    if not segs:
        return None
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    zs = [p[2] for p in segs] + [p[5] for p in segs]
    zmin, zmax = min(zs), max(zs)
    def proj(px, py, pz):
        return ((px - py) * c, (px + py) * s - pz)
    pts = [proj(a, b, cz) for a, b, cz, _, _, _ in segs] + [proj(a, b, cz) for _, _, _, a, b, cz in segs]
    us = [p[0] for p in pts]; vs = [p[1] for p in pts]
    umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
    span = max(umax - umin, vmax - vmin, 1e-6)
    margin = size * 0.08
    k = (size - 2 * margin) / span
    ou = margin + ((size - 2 * margin) - (umax - umin) * k) / 2.
    ov = margin + ((size - 2 * margin) - (vmax - vmin) * k) / 2.
    buf = bytearray(size * size * 4)
    order = sorted(range(len(segs)), key=lambda i: segs[i][2] + segs[i][5])
    zr = max(zmax - zmin, 1e-6)
    thick = 2 if size >= 200 else 1
    for i in order:
        x0, y0, z0, x1, y1, z1 = segs[i]
        t = ((z0 + z1) / 2. - zmin) / zr
        # light from the front-left: moves along X are a little brighter than moves along Y
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        shade = 0.78 + 0.22 * (dx / (dx + dy + 1e-9))
        col = tuple(int((VIOLET[j] * (1 - t) + TEAL[j] * t) * shade) for j in range(3))
        u0, v0 = proj(x0, y0, z0); u1, v1 = proj(x1, y1, z1)
        _line(buf, size, int((u0 - umin) * k + ou), int((v0 - vmin) * k + ov),
              int((u1 - umin) * k + ou), int((v1 - vmin) * k + ov), col, thick)
    return bytes(buf)

def _line(buf, size, x0, y0, x1, y1, col, thick):
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    r, g, b = col
    while True:
        for ox in range(thick):
            for oy in range(thick):
                px, py = x0 + ox, y0 + oy
                if 0 <= px < size and 0 <= py < size:
                    o = (py * size + px) * 4
                    buf[o] = r; buf[o + 1] = g; buf[o + 2] = b; buf[o + 3] = 255
        if x0 == x1 and y0 == y1:
            return
        e2 = 2 * err
        if e2 >= dy:
            err += dy; x0 += sx
        if e2 <= dx:
            err += dx; y0 += sy

def png(rgba, size):
    raw = b''.join(b'\x00' + rgba[y * size * 4:(y + 1) * size * 4] for y in range(size))
    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))

def thumbnail_block(png_bytes, size):
    data = base64.b64encode(png_bytes).decode()
    lines = [MARK_START, '; thumbnail begin %dx%d %d' % (size, size, len(data))]
    lines += ['; ' + data[i:i + 78] for i in range(0, len(data), 78)]
    lines += ['; thumbnail end', MARK_END]
    return ('\n'.join(lines) + '\n').encode()            # exactly these lines in front of the original bytes


# ------------------------------------------------------------------ safety: files the printer is using
def busy_files(gcodes_dir, config_dir, moonraker):
    busy = set()
    try:
        with urllib.request.urlopen(moonraker.rstrip('/') + '/printer/objects/query?print_stats&virtual_sdcard',
                                    timeout=5) as r:
            st = json.loads(r.read().decode())['result']['status']
        fp = st.get('virtual_sdcard', {}).get('file_path')
        if fp:
            busy.add(os.path.realpath(fp))
        name = st.get('print_stats', {}).get('filename')
        if name and st.get('print_stats', {}).get('state') in ('printing', 'paused'):
            busy.add(os.path.realpath(os.path.join(gcodes_dir, name)))
    except Exception:
        return None                                   # printer state unknown: change nothing this run
    try:
        sv = os.path.join(config_dir, 'saved_variables.cfg')
        if os.path.exists(sv):
            for line in open(sv, encoding='utf-8', errors='replace'):
                if line.startswith('plr_file'):
                    v = ast.literal_eval(line.split('=', 1)[1].strip())
                    if isinstance(v, str) and v:
                        busy.add(os.path.realpath(v))
    except Exception:
        return None
    return busy

def needs_thumbnail(path):
    with open(path, 'rb') as f:
        head = f.read(1 << 20)                        # Moonraker reads thumbnails from the first 1 MiB
    return not HAS_THUMB.search(head)

def add_thumbnail(path):
    segs = read_segments(path)
    img = render(segs)
    if img is None:
        return False
    block = thumbnail_block(png(img, SIZE), SIZE)
    st = os.stat(path)
    tmp = os.path.join(os.path.dirname(path), '.%s.lithion-thumb.tmp' % os.path.basename(path))
    try:
        with open(path, 'rb') as src, open(tmp, 'wb') as dst:
            dst.write(block)
            while True:
                b = src.read(1 << 20)
                if not b:
                    break
                dst.write(b)
            dst.flush(); os.fsync(dst.fileno())
        if os.stat(path).st_mtime_ns != st.st_mtime_ns or os.stat(path).st_size != st.st_size:
            raise OSError('file changed while the thumbnail was made')
        os.chmod(tmp, st.st_mode & 0o7777)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return True

def strip_thumbnail(path):
    with open(path, 'rb') as f:
        data = f.read()
    a = data.find(MARK_START.encode())
    if a != 0:
        return False
    b = data.find(MARK_END.encode(), a)
    if b < 0:
        return False
    b = data.index(b'\n', b) + 1
    tmp = path + '.lithion-strip.tmp'
    with open(tmp, 'wb') as f:
        f.write(data[b:]); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)
    return True

def gcode_files(root):
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not d.startswith('.')]
        for fn in fns:
            if fn.lower().endswith(EXTS) and not fn.startswith('.'):
                yield os.path.join(dp, fn)

def main(argv):
    if len(argv) >= 4 and argv[1] == '--render':
        img = render(read_segments(argv[2]))
        if img is None:
            print('no printing moves found'); return 1
        open(argv[3], 'wb').write(png(img, SIZE)); return 0
    if len(argv) < 2:
        print(__doc__); return 2
    root = os.path.realpath(argv[1])
    opts = dict(zip(argv[2::2], argv[3::2]))
    if '--strip' in argv:
        n = sum(1 for p in gcode_files(root) if strip_thumbnail(p))
        print('lithion_thumbs: removed %d generated thumbnails' % n); return 0
    config_dir = opts.get('--config-dir', os.path.join(os.path.dirname(root), 'config'))
    busy = busy_files(root, config_dir, opts.get('--moonraker', 'http://127.0.0.1:7125'))
    if busy is None:
        print('lithion_thumbs: printer state unknown - nothing changed this run'); return 0
    added = 0
    for attempt in range(6):                          # a just-uploaded file is picked up on a later pass
        recent = 0
        for p in gcode_files(root):
            try:
                rp = os.path.realpath(p)
                if rp in busy or not needs_thumbnail(p):
                    continue
                if time.time() - os.stat(p).st_mtime < QUIET_SECONDS:
                    recent += 1
                    continue
                if add_thumbnail(p):
                    added += 1
            except Exception as e:                    # one bad file never stops the run
                print('lithion_thumbs: %s skipped: %s' % (p, e), file=sys.stderr)
        if not recent or '--once' in argv:
            break
        time.sleep(QUIET_SECONDS + 5)
        busy = busy_files(root, config_dir, opts.get('--moonraker', 'http://127.0.0.1:7125'))
        if busy is None:
            break
    print('lithion_thumbs: added %d thumbnails' % added)
    return 0

if __name__ == '__main__':
    sys.exit(main(sys.argv))
