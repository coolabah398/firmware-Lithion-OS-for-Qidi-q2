# Lithion OS (candidate 2026-12-01, rev5 2026-12-02): power-loss-recovery record guard.
# CANDIDATE - offline-tested only. Not validated on the physical Q2.
#
# Purpose: PLR_RESUME_PREPARE must prove the saved record is complete and still
# matches the print BEFORE any heating or motion. Commands:
#   PLR_FILE_RECORD   - (at PRINT_START) fingerprint the active virtual_sdcard file
#   PLR_MESH_STORE2   - store the active mesh with schema version + SHA-256 + bed_mesh bounds
#   PLR_CHECKPOINT    - capture file/position/Z/temps/Z offset under the G-code lock and store
#                       them as one sealed checkpoint file AND one atomic save_variables write
#   PLR_STATE         - atomic write of the recovery state variables
#                       ACTIVE=0|1 PARK_STATE=0..3 PARK_Z=<mm>|LIVE RECOVERING=0..2
#   PLR_VALIDATE      - side-effect-free check of the whole record; raises on any problem
#   PLR_MESH_RESTORE2 - restore the mesh only after the same checks pass
#   PLR_GUARD_CLEAR   - forget fingerprint, mesh and checkpoint files
# It never heats, moves, homes, clears faults or restarts anything.
#
# Rev3 (review): exact real-path file match, full-file SHA-256, sealed
#   checkpoint cross-checked against save_variables, mesh built before any heat/motion.
# Rev5 (review):
#   - every file write (checkpoint, fingerprint, mesh, save_variables) is an atomic
#     tmp+fsync+rename done on Klipper's aio executor thread, so slow storage never
#     blocks the reactor and a cut never leaves a torn file;
#   - PLR_CHECKPOINT reads the state itself while holding the G-code lock (no template
#     rendered before the lock) and records Z = min(commanded Z, live trapq Z), so the
#     saved Z is never above the physical nozzle height;
#   - the file name is stored exactly as virtual_sdcard reports it (no quote stripping);
#   - PLR_STATE writes park state/height and the recovery-in-progress marker atomically.
# Rev6 / Lithion OS (review):
#   - checkpoints are taken only at a motion-complete boundary: PLR_CHECKPOINT first waits for
#     all queued moves (toolhead.wait_moves) and then records the commanded = physical Z with
#     the SD position of the current line. The config calls it at every layer change
#     (SET_PRINT_STATS_INFO CURRENT_LAYER=...), at PAUSE (PAUSED=1) and after RESUME;
#   - SAVE_VARIABLE itself is replaced by an atomic version (same syntax), so no write of the
#     shared variables file can be torn by a power cut;
#   - a failed directory fsync is an error (the marker might not survive a cut);
#   - '%' in stored strings is escaped for Klipper's ConfigParser reader;
#   - PLR_FILE_RECORD warns when the print file has no SET_PRINT_STATS_INFO CURRENT_LAYER
#     markers (then no checkpoint exists and recovery will refuse).
# Rev8 (owner decision 2026-12-02 "record + guide, no automatic moves"; review 4):
#   - PLR_REPORT prints the record (file, layer, Z, byte, temps, park state) and whether the
#     print file is unchanged; it never raises, heats or moves. Recovery itself is manual.
#   - layer markers count only on executable lines (not in comments); files without them get
#     NO checkpoint at all (also not at PAUSE/RESUME);
#   - [save_variables] is loaded explicitly before SAVE_VARIABLE is replaced (order-independent);
#   - after a failed write the visible file is re-read, so memory never keeps a stale snapshot.
# Rev9 (owner decision 2026-12-02: ASK to resume and resume SAFELY; review 5):
#   - PLR_RESUME_PLAN validates the record and the file, replays the file up to the checkpoint
#     (scan_gcode: modal state, part footprint, largest Z rise inside a layer) and computes a
#     plan (plan_resume, pure function): lift limits from the lowest/highest possible bed
#     position, a free bed spot away from the part for a load-cell probe, and a consistency
#     check of the checkpoint against mesh and Z offset. Any doubt -> refused, nothing moves.
#   - PLR_ZFIX sets the TRUE Z from the probe tap at the free spot (corrected by the sealed mesh);
#     PLR_START_AT restarts the SD print at the checkpoint byte.
#   - job ownership lives here (PLR_ARM / PLR_DISARM): the record is created at print start and
#     cleared only by the job that created it; status 'owner' is used by the config's guards.
#   - one-shot tokens (PLR_TOKEN GRANT=home_xy|probe) let ONLY the resume sequence home X/Y and
#     probe while a record is pending; a watchdog turns all heaters off if the sequence stops.
# Rev11 (final review): Klipper-style G-code parsing with an allowlist; file identity pinned from plan to
#   SD start; CONFIRM=1 + admission checks inside the planner; one-use run permission and strict step order;
#   any abort clears the homed state; the recovery marker stays until the SD card has printed past the byte.
# Fingerprint = real path, size, mtime_ns, SHA-256 of first/last 1 MiB and of the whole file.
import os, re, json, math, hashlib, logging, configparser, ast, shlex, functools

CHUNK = 1 << 20
SCHEMA = 2
CKPT_SCHEMA = 3

def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'))

def _fsync_dir(path):
    # rev6: errors propagate - a rename that is not durable must not count as stored.
    dfd = os.open(os.path.dirname(path) or '.', os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)

def _atomic_write_text(path, text):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.rename(tmp, path)
    _fsync_dir(path)

def _atomic_write(path, obj):
    _atomic_write_text(path, _canon(obj))

def _sealed(payload):
    return {'schema': SCHEMA, 'payload': payload,
            'sha256': hashlib.sha256(_canon(payload).encode()).hexdigest()}

def _sealed_ckpt(payload):
    return {'schema': CKPT_SCHEMA, 'payload': payload,
            'sha256': hashlib.sha256(_canon(payload).encode()).hexdigest()}

def _unseal(path, what):
    try:
        with open(path) as f:
            rec = json.load(f)
    except (IOError, OSError, ValueError) as e:
        raise ValueError('%s record missing or unreadable (%s)' % (what, e))
    if not isinstance(rec, dict) or rec.get('schema') != SCHEMA:
        raise ValueError('%s record has unknown schema' % what)
    payload = rec.get('payload')
    if not isinstance(payload, dict) or not isinstance(rec.get('sha256'), str):
        raise ValueError('%s record incomplete' % what)
    if hashlib.sha256(_canon(payload).encode()).hexdigest() != rec['sha256']:
        raise ValueError('%s record checksum mismatch (corrupted)' % what)
    return payload

def _vars_text(newvars):
    # Same format as Klipper's save_variables (section [Variables], repr() values).
    cp = configparser.ConfigParser()
    cp.add_section('Variables')
    for name, val in sorted(newvars.items()):
        cp.set('Variables', name, repr(val).replace('%', '%%'))   # Klipper reads with interpolation
    import io
    buf = io.StringIO()
    cp.write(buf)
    return buf.getvalue()

LAYER_MARK = b'SET_PRINT_STATS_INFO'
# executable line: optional indent, the command, CURRENT_LAYER before any comment
LAYER_LINE = re.compile(rb'(?mi)^[ \t]*SET_PRINT_STATS_INFO\b[^\n;#]*\bCURRENT_LAYER\s*=')   # rev24: any case

def fingerprint(path, yield_fn=None):
    path = os.path.realpath(path)
    st = os.stat(path)
    full = hashlib.sha256()
    layer_info = False
    prev = b''
    with open(path, 'rb') as f:
        head = hashlib.sha256(f.read(CHUNK)).hexdigest()
        f.seek(max(st.st_size - CHUNK, 0))
        tail = hashlib.sha256(f.read(CHUNK)).hexdigest()
        f.seek(0)
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            full.update(b)
            if not layer_info:
                win = prev + b
                layer_info = LAYER_LINE.search(win) is not None
                # carry the unfinished last line into the next window; if it is longer than
                # 256 bytes it cannot be a marker line - carry b'\x00' so its tail is never
                # taken for the start of a line.
                nl = b.rfind(b'\n')
                partial = b[nl + 1:] if nl >= 0 else prev + b
                prev = partial if len(partial) <= 256 else b'\x00'
            if yield_fn is not None:
                yield_fn()
    return {'path': path, 'size': st.st_size, 'mtime_ns': st.st_mtime_ns,
            'head': head, 'tail': tail, 'sha256': full.hexdigest(), 'layer_info': layer_info}

# rev19: only these commands accept SOFT=1 (recording on the print path); control commands never do
_SOFT_OK = {'PLR_CHECKPOINT', 'PLR_STATE', 'PLR_START_RECORD', 'PLR_DISARM', 'PLR_ARM', 'PLR_FILE_RECORD',
            'PLR_MESH_STORE2', 'SAVE_VARIABLE'}
SNAP_NAME = 'lithion-resume-copy.gcode'    # rev14: private copy that a resume plans from AND prints

def make_snapshot(src, dst, want_sha, owned_ident=None):
    """rev14/16: copy the print file to the resume copy, hashing the bytes while copying; refuse unless they
    are exactly the sealed full-file SHA-256. Returns (fingerprint, ident) where ident is the (dev, ino, size,
    mtime_ns) of the inode WE wrote - taken from our own descriptor, so a later replacement of the name is
    detected. rev16: if dst is already our verified copy (second power cut), it is reused unchanged; an
    existing dst that Lithion OS did not create is never overwritten; staging names are unique and ours;
    there must be room for the copy plus a margin."""
    d = os.path.dirname(dst)
    base = os.path.basename(dst)
    for n in os.listdir(d):                        # leftovers of an interrupted earlier attempt (ours only)
        if n.startswith(base + '.stage-'):
            try:
                os.chmod(os.path.join(d, n), 0o644); os.remove(os.path.join(d, n))
            except OSError:
                pass
    if os.path.lexists(dst):
        cur = os.stat(dst)
        cur_ident = (cur.st_dev, cur.st_ino, cur.st_size, cur.st_mtime_ns)
        if os.path.realpath(src) == os.path.realpath(dst):
            if owned_ident is None or cur_ident != tuple(owned_ident):
                raise ValueError('the resume copy is not the one Lithion OS made')
            fp = fingerprint(dst)                  # reuse: verify, do not rewrite
            if fp['sha256'] != want_sha:
                raise ValueError('the resume copy content changed')
            return fp, cur_ident
        if owned_ident is None or cur_ident != tuple(owned_ident):
            raise ValueError('a file named %s exists that Lithion OS did not create - rename it first' % base)
    need = os.stat(src).st_size + (64 << 20)
    vfs = os.statvfs(d)
    if vfs.f_bavail * vfs.f_frsize < need:
        raise ValueError('not enough free space for the resume copy')
    tmp = os.path.join(d, '%s.stage-%d-%s' % (base, os.getpid(), os.urandom(4).hex()))
    h = hashlib.sha256()
    try:
        with open(src, 'rb') as f, open(tmp, 'xb') as o:
            while True:
                b = f.read(CHUNK)
                if not b:
                    break
                h.update(b); o.write(b)
            o.flush(); os.fsync(o.fileno())
            if h.hexdigest() != want_sha:
                raise ValueError('the print file content differs from the file that was printed')
            os.fchmod(o.fileno(), 0o444)
            st = os.fstat(o.fileno())
            ident = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        os.replace(tmp, dst)
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(tmp):
            try:
                os.chmod(tmp, 0o644); os.remove(tmp)
            except OSError:
                pass
    fp = fingerprint(dst)
    if fp['sha256'] != want_sha:
        raise ValueError('the resume copy does not match the print file')
    return fp, ident

def _fd_ident(fd):
    st = os.fstat(fd)
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)

def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)

def check_mesh_payload(p, cfg_min, cfg_max, tol=0.5):
    pts = p.get('points')
    mp = p.get('mesh_params')
    if not isinstance(pts, list) or not pts or not isinstance(mp, dict):
        raise ValueError('mesh record incomplete')
    width = None
    for row in pts:
        if not isinstance(row, list) or not row:
            raise ValueError('mesh row malformed')
        if width is None:
            width = len(row)
        elif len(row) != width:
            raise ValueError('mesh is ragged')
        if not all(_finite(v) for v in row):
            raise ValueError('mesh has non-numeric or non-finite value')
    if len(pts) < 2 or width < 2:
        raise ValueError('mesh smaller than 2x2')
    try:
        xc, yc = int(mp['x_count']), int(mp['y_count'])
        bounds = [float(mp[k]) for k in ('min_x', 'max_x', 'min_y', 'max_y')]
    except (KeyError, TypeError, ValueError):
        raise ValueError('mesh parameters incomplete')
    if (xc, yc) != (width, len(pts)):
        raise ValueError('mesh size does not match its parameters')
    if not all(math.isfinite(b) for b in bounds):
        raise ValueError('mesh bounds not finite')
    if cfg_min is not None and cfg_max is not None:
        mnx, mxx, mny, mxy = bounds
        if (mnx < cfg_min[0] - tol or mny < cfg_min[1] - tol
                or mxx > cfg_max[0] + tol or mxy > cfg_max[1] + tol
                or mnx >= mxx or mny >= mxy):
            raise ValueError('mesh bounds incompatible with this printer bed_mesh config')
    return pts, mp

def check_file(fp, pos, now):
    """fp = sealed fingerprint, now = fingerprint of the current file (or None if missing)."""
    path = fp.get('path')
    if now is None:
        raise ValueError('print file no longer exists')
    if now['path'] != path:
        raise ValueError('print file path now resolves elsewhere (link changed)')
    for k in ('size', 'mtime_ns', 'head', 'tail', 'sha256'):
        if now[k] != fp.get(k):
            raise ValueError('print file changed since the print started (%s)' % k)
    if not isinstance(pos, int) or isinstance(pos, bool) or not (0 < pos < now['size']):
        raise ValueError('saved file position outside the file')
    with open(path, 'rb') as f:
        f.seek(pos - 1)
        if f.read(1) != b'\n':
            raise ValueError('saved file position is not at a line start')

_WORD = re.compile(r'([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))')

# rev11 (final review): tokenise like Klipper's gcode.py (compact "G1X10Y5E1", "N12 ..." line
# numbers, "*" checksums, extended commands) and refuse anything resume cannot reconstruct exactly.
_ARGS_R = re.compile(r'([A-Z_]+|[A-Z*])')
_EXT_R = re.compile(r'^\s*(?:N\d+\s*)?([A-Za-z_][A-Za-z0-9_]*)(?:\s+|$)([^#*;]*?)\s*(?:[#*;].*)?$')
# state-free or fully modelled commands that may appear before the checkpoint
_SAFE = {'G0', 'G1', 'G2', 'G3', 'G4', 'G90', 'G91', 'G92', 'M82', 'M83', 'M104', 'M109', 'M140', 'M190',
         'M141', 'M191', 'M106', 'M107', 'M220', 'M221', 'M73', 'M117', 'M118', 'M400', 'M204', 'M486',
         'SET_PRINT_STATS_INFO', 'SET_VELOCITY_LIMIT', 'SET_PRESSURE_ADVANCE', 'SET_FAN_SPEED',
         'EXCLUDE_OBJECT_DEFINE', 'EXCLUDE_OBJECT_START', 'EXCLUDE_OBJECT_END', 'TIMELAPSE_TAKE_FRAME',
         'PRINT_START', 'START_PRINT', 'M84',
         'G21', 'G17'}            # rev13: mm units / XY arc plane - Klipper's only mode (not even registered)
# rev13: inside the interrupted layer (checkpoint .. next marker) only fully modelled commands, plus a pause
_SEGMENT_OK = (_SAFE - {'PRINT_START', 'START_PRINT', 'M84'}) | {'PAUSE', 'M600', 'M601'}
_VEL_KEYS = ('VELOCITY', 'ACCEL', 'SQUARE_CORNER_VELOCITY', 'MINIMUM_CRUISE_RATIO', 'ACCEL_TO_DECEL')
_PA_KEYS = ('ADVANCE', 'SMOOTH_TIME')
_WINDOW_MAX = 5000          # lines between a layer marker and the layer's first printing move
# rev13: commands that may be skipped between the marker and the restart point, because the plan restores their
# effect (motion modes, fans, speed/flow, motion settings, objects, temperatures) or they have none
_SKIPPABLE = {'G0', 'G1', 'G2', 'G3', 'G4', 'G90', 'G91', 'G92', 'M82', 'M83', 'M73', 'M117', 'M118', 'M400',
              'M106', 'M107', 'SET_FAN_SPEED', 'M220', 'M221', 'SET_VELOCITY_LIMIT', 'M204',
              'SET_PRESSURE_ADVANCE', 'EXCLUDE_OBJECT_DEFINE', 'EXCLUDE_OBJECT_START', 'EXCLUDE_OBJECT_END',
              'TIMELAPSE_TAKE_FRAME', 'SET_PRINT_STATS_INFO', 'M104', 'M109', 'M140', 'M190', 'G21', 'G17'}
# rev14: commands that Klipper modules register only while a helper runs (manual probe, bed screws, ...);
# never assumed to be inert just because they are not registered at scan time
_DYNAMIC = {'ACCEPT', 'ABORT', 'ADJUSTED', 'TESTZ', 'NEXT'}   # rev16: NEXT = manual_probe alias
_NUMERIC = {'G0', 'G1', 'G2', 'G3', 'G92', 'M82', 'M83', 'M106', 'M107', 'M220', 'M221',
            'M104', 'M109', 'M140', 'M190', 'M204'}   # commands whose words the scanner uses as numbers
_TEMP_CMDS = ('M104', 'M109', 'M140', 'M190')


def _parse_line(raw):
    """-> (cmd, params dict, raw command text) or None. Mirrors klippy/gcode.py _process_commands."""
    line = raw.strip()
    cpos = line.find(';')
    if cpos >= 0:
        line = line[:cpos]
    if not line.strip():
        return None
    parts = _ARGS_R.split(line.upper())
    n = len(parts)
    cmd = ''
    if n >= 3 and parts[1] != 'N':
        cmd = parts[1] + parts[2].strip()
    elif n >= 5 and parts[1] == 'N':
        cmd = parts[3] + parts[4].strip()
    if not cmd:
        return None
    # rev16: the name Klipper dispatches on is ''.join(parts[:3]).strip() (gcode.py) - e.g. a quoted
    # 'SET_PRINT_STATS_INFO "CURRENT_LAYER=3"' dispatches as 'SET_PRINT_STATS_INFO "', an unknown command
    kcmd = (''.join(parts[3:5]) if ''.join(parts[:2]) == 'N' else ''.join(parts[:3])).strip()
    if kcmd != cmd and not re.match(r'^[A-Z]\d+(\.\d+)?$', cmd):
        return (kcmd, {}, line.strip())
    if not re.match(r'^[A-Z]\d+(\.\d+)?$', cmd):          # extended command (letters/underscores)
        m = re.match(r'^\s*(?:N\d+\s*)?([A-Za-z_][A-Za-z0-9_]*)(.*)$', line)
        if not m:
            return (cmd, {}, line.strip())
        name = m.group(1).upper()
        # rev14: exactly Klipper's _get_extended_params (shell-style quoting, '#'/';' comments); a malformed
        # line is marked and refused wherever the scanner relies on its parameters
        try:
            lex = shlex.shlex(m.group(2), posix=True)
            lex.whitespace_split = True
            lex.commenters = '#;'
            params = {k.upper(): v for k, v in (a.split('=', 1) for a in lex)}
        except ValueError:
            params = {'__MALFORMED__': True}
        return (name, params, line.strip())
    params = {}
    for k in range(1, n - 1, 2):
        if parts[k] in ('N', '*'):
            continue
        v = parts[k + 1].strip()
        try:
            params[parts[k]] = float(v) if v else 0.0
        except ValueError:
            # rev13: Klipper keeps parameters as text and only converts them when a command needs a number
            # (e.g. "M117 Layer 1/756 : PLA" is a valid message). The scanner refuses only where it needs one.
            params[parts[k]] = v
    return (cmd, params, line.strip())

def _num(v, what):
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError('unreadable %s value "%s"' % (what, v))
    if not _finite(f):
        raise ValueError('non-finite %s value' % (what,))
    return f

def _motion_lines(vel, pa):
    """rev12: the EFFECTIVE motion settings at the checkpoint, rebuilt in execution order
    (partial updates and M204 included), as the commands that restore them."""
    out = []
    if vel:
        out.append('SET_VELOCITY_LIMIT ' + ' '.join('%s=%s' % (k, _fmt(vel[k])) for k in _VEL_KEYS if k in vel))
    for ext in sorted(pa):
        prm = ' '.join('%s=%s' % (k, _fmt(pa[ext][k])) for k in _PA_KEYS if k in pa[ext])
        if prm:
            out.append('SET_PRESSURE_ADVANCE EXTRUDER=%s %s' % (ext, prm))
    return out

def _fmt(v):
    return ('%.6f' % v).rstrip('0').rstrip('.')

def scan_gcode(path, pos, yield_fn=None, known=None, want_ident=None):
    """Replay the file up to byte 'pos' (the checkpoint line start) and scan the whole file.
    Returns the modal state at pos, the XY footprint of all extrusion (bbox, incl. arcs), the largest Z rise
    above a layer's start height, fan state per channel and the state commands to replay.
    rev12 adds:
      seg_min_z / seg_max_z  lowest / highest file Z the head can be at between this checkpoint and the
                             next layer marker (where the next checkpoint is taken) - bounds the real Z
      printed_top            highest file Z of any printing move up to that next marker
      restart                where printing really continues: the first line after which the head stays at or
                             above the layer's printing height until the layer's first printing move, with the
                             modal state there (avoids descending into material printed after the marker)
      descent_blocked        rev13: something printed up to the next marker is higher than the layer's printing
                             height (conservative: covers the descent column and the replayed approach)"""
    abs_xyz, abs_e = True, True
    x = y = z = None
    e, f = 0.0, None
    fan, flow, speed = 0.0, 100.0, 100.0
    fans, named_fans, objects = {}, {}, []
    vel, pa = {}, {}
    current_object = None
    nozzle = bed = None
    chamber = None
    bbox = [float('inf'), float('-inf'), float('inf'), float('-inf')]
    layer_z, max_rise, snap, n, offset = None, 0.0, None, 0, 0
    seg_open, seg_zs, printed_top = False, [], None
    window, win_open, zp, restart = [], False, None, None
    inert = set()
    descent_blocked = False
    def grow(px, py):
        bbox[0] = min(bbox[0], px); bbox[1] = max(bbox[1], px)
        bbox[2] = min(bbox[2], py); bbox[3] = max(bbox[3], py)
    def state():
        return {'abs_xyz': abs_xyz, 'abs_e': abs_e, 'x': x, 'y': y, 'z': z, 'e': round(e, 5),
                'f': f, 'fan': fan, 'flow': flow, 'speed': speed, 'nozzle': nozzle, 'bed': bed, 'chamber': chamber,
                'fans': dict(fans), 'named_fans': dict(named_fans),
                'replay': _motion_lines(vel, pa), 'objects': list(objects),
                'current_object': current_object}
    with open(path, 'rb') as fh:
        if want_ident is not None:                 # rev16: scan exactly the inode that was verified
            st0 = os.fstat(fh.fileno())
            if (st0.st_dev, st0.st_ino, st0.st_size, st0.st_mtime_ns) != tuple(want_ident):
                raise ValueError('the resume copy was replaced before it could be read')
        for raw in fh:
            here = offset
            offset += len(raw)
            before = here < pos
            if snap is None and not before:
                snap = state()
                seg_open, win_open = True, True
                seg_zs.append(z)
            n += 1
            if yield_fn is not None and n % 20000 == 0:
                yield_fn()
            pl = _parse_line(raw.decode('utf-8', 'replace'))
            if pl is None:
                if win_open:
                    window.append((offset, None, True, False))
                    if len(window) > _WINDOW_MAX:
                        raise ValueError('no printing move within %d lines of the checkpoint' % _WINDOW_MAX)
                continue
            cmd, w, text = pl
            # rev13: a command with no handler in this Klipper (no macro, no module) is only answered with
            # "Unknown command" - it has no effect, so it never blocks a resume (e.g. T0, KAMP_DEFINE_AREA, M729)
            if known is not None and cmd not in known and cmd not in _SAFE and cmd != 'G28' \
                    and cmd not in _DYNAMIC:
                inert.add(cmd)                         # re-checked just before printing (rev14)
                if win_open:
                    window.append((offset, state(), True, False))
                    if len(window) > _WINDOW_MAX:
                        raise ValueError('no printing move within %d lines of the checkpoint' % _WINDOW_MAX)
                continue
            if cmd in _NUMERIC and any(isinstance(v, str) for k, v in w.items() if k != cmd[0]):
                raise ValueError('unreadable number in "%s"' % text[:40])
            if '__MALFORMED__' in w:
                raise ValueError('malformed command "%s" (Klipper would reject it)' % text[:40])
            if before and cmd == 'G28':
                # rev13: homing in the start code: the position is the home position until the file sets it
                x = y = z = None
                continue
            if before and cmd not in _SAFE:
                raise ValueError('the file uses "%s" before the interrupted layer - its effect cannot be '
                                 'reconstructed' % text[:40])
            is_marker = cmd == 'SET_PRINT_STATS_INFO' and 'CURRENT_LAYER' in w
            if seg_open and is_marker and here > pos:
                if win_open:
                    raise ValueError('two layer markers follow each other without printing - cannot pick a safe '
                                     'restart point')
                seg_open = False                       # the next checkpoint is taken here
            if seg_open and not before and cmd not in _SEGMENT_OK:
                raise ValueError('the interrupted layer uses "%s" - its effect on the head position cannot be '
                                 'bounded' % text[:40])
            printing_xy = False
            if cmd in ('G0', 'G1', 'G2', 'G3'):
                rel_xyz = not abs_xyz
                # rev13: a relative move from an unknown position (after G28) stays unknown
                nx = (None if x is None else x + w['X']) if rel_xyz and 'X' in w else w.get('X', x)
                ny = (None if y is None else y + w['Y']) if rel_xyz and 'Y' in w else w.get('Y', y)
                nz = (None if z is None else z + w['Z']) if rel_xyz and 'Z' in w else w.get('Z', z)
                extruding = False
                if 'E' in w:
                    if abs_e and abs_xyz:
                        extruding = w['E'] > e + 1e-9; e = w['E']
                    else:
                        extruding = w['E'] > 1e-9; e += w['E']
                moves_xy = (nx, ny) != (x, y) or cmd in ('G2', 'G3')
                if extruding and moves_xy and (x is None or y is None or nx is None or ny is None):
                    # rev14: e.g. after G28 in the start code - the deposited line cannot be bounded
                    raise ValueError('the file prints from an unknown position (after homing) - cannot be resumed')
                printing_xy = extruding and moves_xy and nx is not None and ny is not None
                if extruding and nx is not None and ny is not None:
                    if x is not None and y is not None:
                        grow(x, y)
                    grow(nx, ny)
                    if cmd in ('G2', 'G3') and ('I' in w or 'J' in w) and x is not None:
                        cx, cy = x + w.get('I', 0.), y + w.get('J', 0.)
                        r = math.hypot(w.get('I', 0.), w.get('J', 0.))
                        grow(cx - r, cy - r); grow(cx + r, cy + r)
                if printing_xy and win_open:
                    # the layer's first printing move: its start height is the layer height
                    win_open = False
                    zp = z if z is not None else nz
                    cand = [(pos, snap)] + [(o, st_) for o, st_, ok, tc in window if st_ is not None]
                    zs = [c[1]['z'] for c in cand]
                    k = len(cand) - 1
                    while k > 0 and zs[k - 1] is not None and zs[k - 1] >= zp - 1e-6:
                        k -= 1
                    skipped = [(ok, tc) for o, st_, ok, tc in window if o <= cand[k][0]]
                    if any(not ok for ok, tc in skipped):
                        raise ValueError('the file uses a command that cannot be skipped between the layer '
                                         'marker and the layer start')
                    heaters = set(tc for ok, tc in skipped if tc)
                    restart = {'pos': cand[k][0], 'state': cand[k][1],
                               'temps_skipped': bool(heaters), 'heaters_skipped': sorted(heaters)}
                # rev16: extrusion while only Z moves also deposits material - it counts for the printed height
                if extruding and not printing_xy and nz != z and (z is not None or nz is not None)                         and (before or seg_open):
                    pz = max(v for v in (z, nz) if v is not None)
                    printed_top = pz if printed_top is None else max(printed_top, pz)
                if printing_xy and not before and seg_open:
                    pz = max(v for v in (z, nz) if v is not None)    # rev14: start AND end height
                    if pz is not None:
                        printed_top = pz if printed_top is None else max(printed_top, pz)
                elif printing_xy and before:
                    pz = max(v for v in (z, nz) if v is not None)    # rev14: start AND end height
                    if pz is not None:
                        printed_top = pz if printed_top is None else max(printed_top, pz)
                if layer_z is not None and nz is not None and nz > layer_z:
                    max_rise = max(max_rise, nz - layer_z)
                x, y, z = nx, ny, nz
                if seg_open and not before:
                    seg_zs.append(z)
                if 'F' in w:
                    f = w['F']
            elif cmd == 'G90':
                abs_xyz = True
            elif cmd == 'G91':
                abs_xyz = False
            elif cmd == 'M82':
                abs_e = True
            elif cmd == 'M83':
                abs_e = False
            elif cmd == 'G92':
                # rev12: Klipper's bare G92 zeroes X, Y, Z and E - refused anywhere in the file, like X/Y/Z
                # (the parsed words include the command letter itself, so test the axis words)
                if not any(k in w for k in ('X', 'Y', 'Z', 'E')) or any(k in w for k in ('X', 'Y', 'Z')):
                    raise ValueError('the file shifts X/Y/Z coordinates with G92 - cannot be resumed')
                e = w.get('E', e)
            elif cmd == 'SET_GCODE_OFFSET' and any(k in w for k in ('X', 'Y', 'X_ADJUST', 'Y_ADJUST')):
                raise ValueError('the file shifts X/Y with SET_GCODE_OFFSET - cannot be resumed')
            elif cmd == 'M106':
                ch = int(w.get('P', 0)); v = float(w.get('S', 255.))
                fans[ch] = v
                if ch == 0:
                    fan = v
            elif cmd == 'M107':
                ch = int(w.get('P', 0)); fans[ch] = 0.0
                if ch == 0:
                    fan = 0.0
            elif cmd == 'SET_FAN_SPEED':
                if 'FAN' in w:
                    named_fans[w['FAN']] = w.get('SPEED', '0')
            elif cmd == 'M220':
                speed = float(w.get('S', speed))
            elif cmd == 'M221':
                flow = float(w.get('S', flow))
            elif cmd in ('M104', 'M109'):
                if 'T' in w and w['T'] != 0.0:                 # rev16: T0.5 is not tool 0 (Klipper rejects it)
                    raise ValueError('the file heats another tool (%s) - cannot be resumed' % text[:40])
                nozzle = float(w.get('S', 0.))         # rev14: Klipper's default is S=0
            elif cmd in ('M140', 'M190'):
                bed = float(w.get('S', 0.))
            elif cmd in ('M141', 'M191'):
                chamber = float(w.get('S', 0.))                  # rev16: restored (without waiting) on resume
            elif cmd in ('SET_VELOCITY_LIMIT', 'M204', 'SET_PRESSURE_ADVANCE') and not (before or win_open):
                pass                                   # rev13: after the restart point these never reach the plan
            elif cmd == 'SET_VELOCITY_LIMIT':
                for k in _VEL_KEYS:
                    if k in w:
                        vel[k] = _num(w[k], k)
            elif cmd == 'M204':
                # same rules as Klipper's toolhead.cmd_M204
                if 'S' in w:
                    vel['ACCEL'] = _num(w['S'], 'M204 S')
                elif 'P' in w and 'T' in w:
                    vel['ACCEL'] = min(_num(w['P'], 'M204 P'), _num(w['T'], 'M204 T'))
            elif cmd == 'SET_PRESSURE_ADVANCE':
                # rev13: an unnamed SET_PRESSURE_ADVANCE acts on the active extruder - the Q2 has one ('extruder')
                ext = w.get('EXTRUDER', '') or 'extruder'
                for k in _PA_KEYS:
                    if k in w:
                        pa.setdefault(ext, {})[k] = _num(w[k], k)
            elif cmd == 'EXCLUDE_OBJECT_DEFINE':
                objects.append(text)
            elif cmd == 'EXCLUDE_OBJECT_START':
                current_object = text
            elif cmd == 'EXCLUDE_OBJECT_END':
                current_object = None
            elif is_marker:
                layer_z = z if z is not None else 0.0     # before the first Z move: the bed
            elif cmd in ('G28', 'G29', 'BED_MESH_CALIBRATE', 'PROBE', 'Z_TILT_ADJUST') and not before:
                raise ValueError('the rest of the file homes or probes (%s) - cannot resume it' % cmd)
            if win_open and not before:
                heater = 'nozzle' if cmd in ('M104', 'M109') else 'bed' if cmd in ('M140', 'M190') else ''
                window.append((offset, state(), cmd in _SKIPPABLE, heater))
                if len(window) > _WINDOW_MAX:
                    raise ValueError('no printing move within %d lines of the checkpoint' % _WINDOW_MAX)
    if snap is None:
        raise ValueError('checkpoint position is beyond the end of the file')
    if restart is None:
        raise ValueError('nothing is printed after the checkpoint - there is nothing to resume')
    if seg_open:
        # rev14: no next layer marker - the end of the file (end code, unknown head moves) follows this layer
        raise ValueError('the last layer cannot be resumed (no next layer marker)')
    # rev13: anything printed (before the cut could happen) higher than the interrupted layer's height means the
    # descent or the replayed approach could meet it (sequential objects, spiral vase, mixed-height layers)
    descent_blocked = printed_top is not None and zp is not None and printed_top > zp + 0.05
    zs = [v for v in seg_zs if v is not None]
    return {'state': snap, 'bbox': bbox if bbox[0] <= bbox[1] else None, 'max_rise': round(max_rise, 3),
            'seg_min_z': min(zs) if zs else None, 'seg_max_z': max(zs) if zs else None,
            'printed_top': printed_top, 'restart': restart, 'layer_z': zp, 'inert': sorted(inert),
            'descent_blocked': descent_blocked}

def _rect_dist(px, py, bbox):
    dx = max(bbox[0] - px, 0., px - bbox[1])
    dy = max(bbox[2] - py, 0., py - bbox[3])
    return math.hypot(dx, dy)

def plan_resume(ck, park_state, park_z, scan, zmax, area, lift, margin, top_margin,
                mesh_z, centre, zoff, mesh_range=None):
    """Pure safety calculation; raises ValueError when resuming cannot be shown to be safe.
    ck: checkpoint (toolhead x/y/z at the layer marker); area: (xmin, xmax, ymin, ymax) for probing;
    mesh_z(x, y): sealed mesh value; centre: XY of the original Z homing.
    rev12: the real head height is bounded BOTH ways from the file (lowest and highest Z between this
    checkpoint and the next one); the lift is made large enough to clear everything printed so far;
    X/Y must match the file (no hidden coordinate shift); printing continues where the head is already
    at the layer's height, so the descent never goes into material printed after the marker."""
    st = scan['state']
    for k in ('x', 'y', 'z'):
        if st[k] is None:
            raise ValueError('the file sets no %s position before the checkpoint' % k.upper())
    rs = scan.get('restart') or {'pos': None, 'state': st}
    rst = rs['state']
    for k in ('x', 'y', 'z'):
        if rst[k] is None:
            raise ValueError('the file sets no %s position where printing continues' % k.upper())
    if scan.get('descent_blocked'):
        raise ValueError('material higher than the interrupted layer may already be printed (sequential objects, '
                         'spiral vase or mixed layer heights) - the nozzle could hit it')
    if park_state not in (0, 2):
        raise ValueError('power was lost while the head moved to/from the park position')
    if not _finite(ck.get('x')) or not _finite(ck.get('y')):
        raise ValueError('the checkpoint has no X/Y position (made by an older version) - resume refused')
    parked = park_state == 2
    # mesh range over the probing area and the part (how far the bed surface varies)
    xmin, xmax, ymin, ymax = area
    bb = scan.get('bbox')
    if bb and (bb[0] < xmin - 50. or bb[1] > xmax + 50. or bb[2] < ymin - 50. or bb[3] > ymax + 50.):
        # rev14: also bounds the planner's sampling work
        raise ValueError('the file prints outside the bed area - cannot be resumed')
    xs = [xmin, xmax] + ([bb[0], bb[1]] if bb else [])
    ys = [ymin, ymax] + ([bb[2], bb[3]] if bb else [])
    lo_x, hi_x, lo_y, hi_y = min(xs), max(xs), min(ys), max(ys)
    mz = []
    gx = lo_x
    while gx <= hi_x + 1e-6:
        gy = lo_y
        while gy <= hi_y + 1e-6:
            mz.append(mesh_z(gx, gy))
            gy += 5.0
        gx += 5.0
    mesh_lo, mesh_hi = min(mz), max(mz)
    if mesh_range is not None:                       # rev13: the whole interpolated table, not only samples
        mesh_lo, mesh_hi = min(mesh_lo, float(mesh_range[0])), max(mesh_hi, float(mesh_range[1]))
    # checkpoint toolhead position must equal the file position plus offsets (+ mesh for Z)
    xoff, yoff = float(ck.get('xoff', 0.) or 0.), float(ck.get('yoff', 0.) or 0.)
    if abs(xoff) > 0.0005 or abs(yoff) > 0.0005:
        # rev13: the resume runs with X/Y offsets cleared, so a print made with an X/Y offset would be misplaced
        raise ValueError('the print ran with an X/Y G-code offset (%.3f/%.3f) - resume refused' % (xoff, yoff))
    if abs(st['x'] + xoff - float(ck['x'])) > 0.05 or abs(st['y'] + yoff - float(ck['y'])) > 0.05:
        raise ValueError('checkpoint X/Y %.2f/%.2f does not match the file position %.2f/%.2f (shifted coordinates)'
                         % (float(ck['x']), float(ck['y']), st['x'] + xoff, st['y'] + yoff))
    expect = st['z'] + zoff + mesh_z(st['x'], st['y'])
    if abs(expect - float(ck['z'])) > 0.05:
        raise ValueError('checkpoint Z %.3f does not match the file position (expected %.3f)' % (float(ck['z']), expect))
    # where the head can really be (toolhead Z)
    if parked:
        z_low, z_high = float(park_z), float(park_z) + 0.2
    else:
        smin = scan.get('seg_min_z'); smax = scan.get('seg_max_z')
        smin = st['z'] if smin is None else min(smin, st['z'])
        smax = st['z'] if smax is None else max(smax, st['z'])
        z_low = min(smin + zoff + mesh_lo, float(ck['z'])) - 0.1
        z_high = max(smax + zoff + mesh_hi, float(ck['z'])) + 0.3
    top = scan.get('printed_top')
    top = st['z'] if top is None else max(top, st['z'])
    part_top = top + zoff + mesh_hi                  # highest the printed part can be (toolhead Z)
    lift_eff = max(lift, part_top + 3.0 - z_low)     # after the lift even the lowest case clears the part by 3 mm
    if z_high + lift_eff > zmax - top_margin:
        raise ValueError('not enough Z travel left to lift safely (up to Z %.2f + %.1f mm lift > %.1f)'
                         % (z_high, lift_eff, zmax - top_margin))
    best = None
    gx = xmin
    while gx <= xmax + 1e-6:
        gy = ymin
        while gy <= ymax + 1e-6:
            d = _rect_dist(gx, gy, bb) if bb else 1e9
            if best is None or d > best[0]:
                best = (d, gx, gy)
            gy += 5.0
        gx += 5.0
    if best is None or best[0] < margin:
        raise ValueError('no free bed spot at least %.0f mm away from the part to measure Z' % margin)
    _, px, py = best
    safe_z = max(part_top + 5.0, z_low + 3.0)
    if safe_z > zmax - top_margin:
        raise ValueError('the part is too close to the top of the Z travel to move above it safely')
    return {'z_low': round(z_low, 3), 'z_unc': round(z_high - z_low, 3), 'lift': round(lift_eff, 3),
            'z_high_after_lift': round(z_high + lift_eff, 3),
            'px': round(px, 2), 'py': round(py, 2), 'probe_free_mm': round(best[0], 1),
            'true_contact_z': round(mesh_z(px, py) - mesh_z(*centre), 4),
            'safe_z': round(safe_z, 3), 'restart_pos': rs['pos'],
            'x': rst['x'], 'y': rst['y'], 'z': rst['z'], 'e': rst['e'], 'f': rst['f'] or 3000.,
            'abs_xyz': rst['abs_xyz'], 'abs_e': rst['abs_e'], 'fan': rst['fan'],
            'flow': rst['flow'], 'speed': rst['speed'], 'zoff': zoff, 'parked': parked,
            'fans': {str(k): v for k, v in rst.get('fans', {}).items()},
            'named_fans': dict(rst.get('named_fans', {})), 'replay': list(rst.get('replay', [])),
            'objects': list(rst.get('objects', [])), 'current_object': rst.get('current_object'),
            'temps_from_file': bool(rs.get('temps_skipped')),
            'heaters_from_file': list(rs.get('heaters_skipped', [])),
            'file_nozzle': rst.get('nozzle'), 'file_bed': rst.get('bed'),
            'chamber': int(rst['chamber']) if rst.get('chamber') else 0}


class _NoMutex(object):
    """Fallback when no reactor mutex exists (unit-test fakes): saves run inline, no yield."""
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False

class Q2PlrGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.dir = config.get('path', None)
        self.cfg_min = self.cfg_max = None
        if config.has_section('bed_mesh'):
            bm = config.getsection('bed_mesh')
            self.cfg_min = bm.getfloatlist('mesh_min', None, count=2)
            self.cfg_max = bm.getfloatlist('mesh_max', None, count=2)
        self.executor = None
        self.layer_ok = False
        self.owner = False          # rev9: the running job created the pending record
        self.resuming = False       # rev9: PLR_RESUME sequence in progress
        self.plan = None
        self.tokens = set()
        self.stage = None           # rev11: None -> planned -> run -> zfixed -> handoff
        self.ident = None
        self.handoff_timer = None
        self.watch_timer = None
        self.lift = config.getfloat('resume_lift', 10., minval=4.)
        self.margin = config.getfloat('resume_probe_margin', 40., minval=20.)
        # rev15 (owner decision 2026-12-03): automatic resume is EXPERIMENTAL and OFF unless enabled in the
        # config. The power-loss record, report and the homing / new-print blocks always stay active.
        self.auto_resume = config.getboolean('experimental_auto_resume', False)
        self.top_margin = config.getfloat('resume_top_margin', 2., minval=0.)
        self.start_timeout = config.getfloat('resume_start_timeout', 45., minval=5.)   # rev12
        self.start_timer = None
        self._start_aborted = False
        # rev13: hard limit for the whole resume (heating, homing, probing) that does not depend on the G-code lock
        self.total_timeout = config.getfloat('resume_total_timeout', 2400., minval=300.)
        self.total_timer = None
        # rev16: if the G-code lock stays held this long during a print (e.g. a stuck SD read under PAUSE),
        # switch the heaters off directly from a timer - independent of the G-code lock
        # rev17: OFF by default (0). A long PRINT_START heat soak or temperature wait is legitimate and must not
        # lose its heaters; enable only with a value longer than any wait you use (minimum 600 s).
        self.stuck_timeout = config.getfloat('stuck_heater_timeout', 0., minval=0.)
        if 0. < self.stuck_timeout < 600.:
            raise config.error('stuck_heater_timeout must be 0 (off) or at least 600 s')
        self._held_since = None
        self.stuck_timer = None
        load_object = getattr(self.printer, 'load_object', None)
        if load_object is not None:
            # rev8: make sure [save_variables] exists and registered its command first
            load_object(config, 'save_variables')
            try:
                self.executor = load_object(config, 'aio_executor').allocate_executor('q2_plr_guard')
            except Exception:
                logging.exception('q2_plr_guard: no aio executor, file I/O runs inline')
                self.executor = None
        self.last_ckpt = None
        self.printer.register_event_handler('klippy:connect', self._connect)
        # rev21: counts every SD file selection / reset (M23, SDCARD_PRINT_FILE, SDCARD_RESET_FILE). PAUSE stores
        # it and RESUME refuses when another file was selected meanwhile - independent of the file position.
        self.sd_epoch = 0
        self.max_print_z = 0.          # rev26: tallest commanded Z of the current print
        # rev27: QIDI's stock firmware switches the chamber heater off when the bed is lowered below Z230
        # (z_max_limit: 230 on [heater_generic chamber], an option mainline Klipper does not have). Same rule here.
        # rev28: now done at the heater itself by [q2_heater_guard chamber] z_max_limit (covers every command);
        # this older poll stays available but is off by default
        self.chamber_z_limit = config.getfloat('chamber_z_limit', 0., minval=0.)
        self.chamber_heater = config.get('chamber_heater', 'chamber')
        self.printer.register_event_handler('virtual_sdcard:reset_file', self._sd_reset)
        gc = self.printer.lookup_object('gcode')
        for n in ('PLR_FILE_RECORD', 'PLR_MESH_STORE2', 'PLR_VALIDATE',
                  'PLR_MESH_RESTORE2', 'PLR_GUARD_CLEAR', 'PLR_CHECKPOINT', 'PLR_STATE',
                  'PLR_REPORT', 'PLR_ARM', 'PLR_DISARM', 'PLR_RESUME_PLAN', 'PLR_ZFIX',
                  'PLR_START_AT', 'PLR_TOKEN', 'PLR_ALIVE', 'PLR_HEAT_WAIT', 'PLR_START_RECORD',
                  'PLR_JOB_END_CHECK'):
            fn = getattr(self, 'cmd_' + n)
            gc.register_command(n, self._soft(fn) if n in _SOFT_OK else fn)   # rev19: recording commands only
        # rev6: replace SAVE_VARIABLE by an atomic implementation (needs [save_variables]
        # earlier in the config, which registers the stock command first).
        if self.printer.lookup_object('save_variables', None) is not None:
            gc.register_command('SAVE_VARIABLE', None)
            gc.register_command('SAVE_VARIABLE', self._soft(self.cmd_SAVE_VARIABLE),
                                desc='Save arbitrary variables to disk (atomic write)')
    # ---------------------------------------------------------------- plumbing
    def _io(self, fn, *args):
        # Run blocking file work off the reactor thread (Klipper aio executor); the
        # G-code handler waits for it without stalling timers. Exceptions propagate.
        if self.executor is not None:
            return self.executor.submit(fn, *args)
        return fn(*args)
    def _stuck_watch(self, eventtime):
        try:
            sd = self.printer.lookup_object('virtual_sdcard', None)
            busy = self.printer.lookup_object('gcode').get_mutex().test()
            in_job = sd is not None and (sd.is_active() or sd.current_file is not None)
        except Exception:
            return eventtime + 10.
        if busy and in_job:
            if self._held_since is None:
                self._held_since = eventtime
            elif eventtime - self._held_since > self.stuck_timeout:
                self._held_since = None
                try:
                    self.printer.lookup_object('heaters').turn_off_all_heaters()
                    self.printer.lookup_object('gcode').respond_info(
                        '!! Lithion OS: the printer has been stuck in one command for %.0f min - all heaters '
                        'switched off. Check the printer.' % (self.stuck_timeout / 60.))
                except Exception:
                    logging.exception('q2_plr_guard: stuck heater stop')
        else:
            self._held_since = None
        return eventtime + 10.
    def _chamber_z_check(self, z):
        if not (self.chamber_z_limit > 0. and _finite(z) and z > self.chamber_z_limit):
            return
        try:
            h = self.printer.lookup_object('heaters').lookup_heater(self.chamber_heater)
        except Exception:
            return
        if h.get_status(self.printer.get_reactor().monotonic()).get('target', 0.) > 0.:
            h.set_temp(0.)
            self.printer.lookup_object('gcode').respond_info(
                '!! Lithion OS: chamber heater switched off - the bed is below Z %.0f (like the stock QIDI firmware)'
                % (self.chamber_z_limit,))
    def _height_watch(self, eventtime):
        # rev26: highest commanded Z of the running print, sampled twice a second (commanded = queued ahead of the
        # nozzle, so it is never lower than reality); parks and RESUME clear it
        try:
            z = self.printer.lookup_object('toolhead').get_position()[2]
            self._chamber_z_check(z)                     # rev27: always, printing or not
            sd = self.printer.lookup_object('virtual_sdcard', None)
            if sd is not None and sd.is_active():
                if _finite(z) and z > self.max_print_z:
                    self.max_print_z = z
        except Exception:
            logging.exception('q2_plr_guard: height watch')
        return eventtime + 0.2          # rev28: 5 samples per second
    def _motion_done(self, eventtime):
        it = self.printer.lookup_object('idle_timeout', None)
        if it is not None and it.get_status(eventtime).get('state') == 'Printing':
            return False
        th = self.printer.lookup_object('toolhead')
        if hasattr(th, 'check_busy'):                    # rev27: Klipper's own test, incl. the lookahead queue
            print_time, est, lookahead_empty = th.check_busy(eventtime)
            return lookahead_empty and est >= print_time
        st = th.get_status(eventtime)
        return st.get('estimated_print_time', 0.) >= st.get('print_time', 0.)
    def _job_end_watch(self, eventtime):
        # rev25: a print file that ends without calling PRINT_END (slicer end code that does not use it) must
        # not leave its record pending - close it once Klipper reports the job complete / cancelled / failed
        try:
            ps = self.printer.lookup_object('print_stats', None)
            sd = self.printer.lookup_object('virtual_sdcard', None)
            if self.owner and ps is not None and sd is not None and not sd.is_active() \
                    and ps.get_status(eventtime).get('state') in ('complete', 'cancelled', 'error') \
                    and not self.resuming and self._motion_done(eventtime):   # rev26: last moves finished first
                try:
                    self._save_vars({'plr_active': 0, 'plr_recovering': 0, 'plr_park_state': 0, 'plr_park_z': 0.0})
                    self.owner = False
                    self.layer_ok = False
                    self.start_failed = False
                except Exception:
                    logging.exception('q2_plr_guard: job-end disarm (will retry)')
        except Exception:
            logging.exception('q2_plr_guard: job-end watch')
        return eventtime + 5.
    def cmd_PLR_JOB_END_CHECK(self, gcmd):
        # rev27: called by the print-start wrapper - closes a just-finished job's record at once (the 5 s watch may
        # not have run yet)
        self._job_end_watch(self.printer.get_reactor().monotonic())
    def _sd_reset(self):
        self.sd_epoch += 1
        self.max_print_z = 0.             # rev26: another file / job
    def _connect(self):
        try:
            reactor = self.printer.get_reactor() if hasattr(self.printer, 'get_reactor') else None
            if reactor is not None and getattr(self, 'job_timer', None) is None:
                self.job_timer = reactor.register_timer(self._job_end_watch, reactor.monotonic() + 5.)
            if reactor is not None and getattr(self, 'height_timer', None) is None:
                self.height_timer = reactor.register_timer(self._height_watch, reactor.monotonic() + 0.5)
            if reactor is not None and self.stuck_timer is None and self.stuck_timeout > 0.:
                self.stuck_timer = reactor.register_timer(self._stuck_watch, reactor.monotonic() + 10.)
        except Exception:
            logging.exception('q2_plr_guard: stuck watch')
        if self.dir is None:
            sv = self.printer.lookup_object('save_variables', None)
            self.dir = os.path.dirname(sv.filename) if sv is not None \
                else os.path.expanduser('~/printer_data/config')
        self.dir = os.path.expanduser(self.dir)
        self.file_rec = os.path.join(self.dir, 'lithion_plr_file.json')
        self.mesh_rec = os.path.join(self.dir, 'lithion_plr_mesh2.json')
        self.ckpt_rec = os.path.join(self.dir, 'lithion_plr_ckpt.json')
    def _vars(self):
        sv = self.printer.lookup_object('save_variables', None)
        return dict(sv.allVariables) if sv is not None else {}
    def _vars_mutex(self):
        # rev11b: one save at a time. The write yields to the reactor while the aio executor
        # works, so without this a G-code save (checkpoint, cancel, SAVE_VARIABLE) and the
        # handoff timer could interleave and the OLDER snapshot could land last.
        m = getattr(self, '_vmutex', None)
        if m is None:
            reactor = self.printer.get_reactor() if hasattr(self.printer, 'get_reactor') else None
            make = getattr(reactor, 'mutex', None)
            m = make() if make is not None else _NoMutex()
            self._vmutex = m
        return m
    def _save_vars(self, updates):
        """One atomic write of several save_variables entries (same file format)."""
        with self._vars_mutex():
            self._save_vars_locked(updates)
    def _save_vars_locked(self, updates):
        sv = self.printer.lookup_object('save_variables', None)
        if sv is None:
            raise ValueError('[save_variables] is required')
        newvars = dict(sv.allVariables)       # snapshot taken only while holding the lock
        newvars.update(updates)
        load = getattr(sv, 'loadVariables', None)
        try:
            self._io(_atomic_write_text, sv.filename, _vars_text(newvars))
        except Exception:
            # rev8: the rename may be visible even though durability failed - re-read the
            # file so memory matches disk, then report the failure.
            if load is not None:
                try:
                    load()
                except Exception:
                    logging.exception('q2_plr_guard: reload after failed write')
            raise
        if load is not None:
            load()
        else:
            sv.allVariables = newvars
    def cmd_SAVE_VARIABLE(self, gcmd):
        # Same syntax and errors as Klipper's save_variables, but one atomic replace.
        varname = gcmd.get('VARIABLE')
        if varname.lower() != varname:
            raise gcmd.error("VARIABLE must not contain upper case")
        value = gcmd.get('VALUE')
        try:
            value = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            raise gcmd.error("Unable to parse '%s' as a literal" % (value,))
        try:
            self._save_vars({varname: value})
        except (IOError, OSError, ValueError) as e:
            raise gcmd.error("Unable to save variable: %s" % (e,))
    # ---------------------------------------------------------------- recording
    def cmd_PLR_FILE_RECORD(self, gcmd):
        sd = self.printer.lookup_object('virtual_sdcard', None)
        path = sd.file_path() if sd is not None else None
        if not path:
            raise gcmd.error('PLR guard: no active print file to fingerprint')
        try:
            fp = self._io(fingerprint, path)
            self._io(_atomic_write, self.file_rec, _sealed(fp))
        except (IOError, OSError) as e:
            raise gcmd.error('PLR guard: unable to store file fingerprint: %s' % (e,))
        gcmd.respond_info('PLR guard: print file fingerprint stored')
        self.layer_ok = bool(fp.get('layer_info'))
        if not fp.get('layer_info'):
            gcmd.respond_info('!! PLR guard: this file has no SET_PRINT_STATS_INFO CURRENT_LAYER '
                              'markers - power-loss recovery will NOT be available for this print '
                              '(enable layer-change G-code in the slicer)')
    def cmd_PLR_MESH_STORE2(self, gcmd):
        zm = self.printer.lookup_object('bed_mesh').get_mesh()
        if zm is None:
            gcmd.respond_info('PLR guard: no active mesh to store')
            return
        payload = {'name': zm.get_profile_name(),
                   'mesh_params': dict(zm.get_mesh_params()),
                   'points': zm.get_probed_matrix()}
        try:
            check_mesh_payload(payload, self.cfg_min, self.cfg_max)
            self._io(_atomic_write, self.mesh_rec, _sealed(payload))
        except (ValueError, IOError, OSError) as e:
            raise gcmd.error('PLR guard: active mesh not stored: %s' % (e,))
        gcmd.respond_info("PLR guard: stored active mesh '%s'" % (payload['name'],))
    def _capture(self, allow_paused=False):
        """Read the progress state at a motion-complete boundary (G-code lock held)."""
        sd = self.printer.lookup_object('virtual_sdcard')
        path = sd.file_path()
        if not path or not self.layer_ok:
            return None     # rev8: no layer markers -> no checkpoint (also not at PAUSE/RESUME)
        if not self._owner_now():
            return None     # rev19: only the job that owns the record writes checkpoints
        pr = self.printer.lookup_object('pause_resume', None)
        if pr is not None and getattr(pr, 'is_paused', False) and not allow_paused:
            return None     # paused (maybe parked): keep the last printing record
        th = self.printer.lookup_object('toolhead')
        # rev6: every queued move finishes first, so the commanded position IS the
        # physical one and every line before the SD position has fully executed.
        th.wait_moves()
        if getattr(self.printer, 'is_shutdown', lambda: False)():
            return None     # rev19: wait_moves returns early on shutdown - the position is not confirmed
        tpos = th.get_position()
        z = tpos[2]
        heaters = self.printer.lookup_object('heaters')
        now = self.printer.get_reactor().monotonic()
        et = heaters.lookup_heater('extruder').get_temp(now)[1]
        bt = heaters.lookup_heater('heater_bed').get_temp(now)[1]
        gm = self.printer.lookup_object('gcode_move').get_status(now)
        layer = None
        ps = self.printer.lookup_object('print_stats', None)
        if ps is not None:
            layer = (ps.get_status(now).get('info') or {}).get('current_layer')
        return {'file': path, 'pos': int(sd.file_position), 'z': round(z, 3),
                'temps': '%d,%d' % (int(et), int(bt)),
                'zoffset': round(gm['homing_origin'][2], 4), 'layer': layer,
                # rev12: physical X/Y and the X/Y offset, to detect coordinate shifts at resume
                'x': round(tpos[0], 3), 'y': round(tpos[1], 3),
                'xoff': round(gm['homing_origin'][0], 4), 'yoff': round(gm['homing_origin'][1], 4),
                # rev16: objects the user excluded during the print are excluded again after a resume
                'excluded': self._excluded(now)}
    def _excluded(self, now):
        eo = self.printer.lookup_object('exclude_object', None)
        if eo is None:
            return []
        try:
            return sorted(str(n) for n in eo.get_status(now).get('excluded_objects', []))
        except Exception:
            logging.exception('q2_plr_guard: excluded objects')
            return []
    def cmd_PLR_CHECKPOINT(self, gcmd):
        # Test/diagnostic form: explicit FILE= POS= Z= TEMPS= ZOFFSET=. Normal form: no
        # parameters - the state is read here, under the G-code lock.
        try:
            if gcmd.get('FILE', '') != '':
                payload = {'file': gcmd.get('FILE'), 'pos': gcmd.get_int('POS'),
                           'z': round(gcmd.get_float('Z'), 3), 'temps': gcmd.get('TEMPS'),
                           'zoffset': round(gcmd.get_float('ZOFFSET'), 4)}
                for k in ('X', 'Y', 'XOFF', 'YOFF'):          # rev12 (optional in this test form)
                    v = gcmd.get(k, '')
                    if v != '':
                        payload[k.lower()] = round(_num(v, k), 4)
            else:
                if getattr(self, 'start_failed', False) and gcmd.get('PAUSED', '0') != '1':
                    # rev20-22: the print-start recording failed (storage) - retry it at the next 3 layer changes,
                    # then every 20th layer change (each retry hashes the file once), so a print is recorded again
                    # as soon as the storage recovers, without re-hashing at every layer
                    self.layers_since_try = getattr(self, 'layers_since_try', 0) + 1
                    allow_hash = getattr(self, 'start_retries', 0) < 3 or self.layers_since_try >= 20
                    if allow_hash:
                        self.start_retries = getattr(self, 'start_retries', 0) + 1
                        self.layers_since_try = 0
                    try:
                        if self._start_record(gcmd, retry=True, allow_hash=allow_hash):   # rev23: missing steps only
                            gcmd.respond_info('PLR: power-loss recording is working again for this print')
                    except Exception as e:
                        # rev23: a failing retry never blocks this layer's checkpoint
                        if getattr(self.printer, 'is_shutdown', lambda: False)():
                            raise
                        gcmd.respond_info('!! Lithion OS: power-loss recording still incomplete (%s)' % (e,))
                payload = self._capture(allow_paused=gcmd.get('PAUSED', '0') == '1')
                if payload is None:
                    return
        except Exception as e:
            raise gcmd.error('PLR guard: bad checkpoint: %s' % (e,))
        rec = {'schema': CKPT_SCHEMA, 'payload': payload,
               'sha256': hashlib.sha256(_canon(payload).encode()).hexdigest()}
        try:
            self._io(_atomic_write, self.ckpt_rec, rec)
            # rev18: a checkpoint of the job that owns the record also re-asserts that the record is active
            upd = {'plr_file': payload['file'], 'plr_pos': payload['pos'],
                   'plr_z': payload['z'], 'plr_temps': payload['temps'],
                   'plr_zoffset': payload['zoffset'], 'plr_layer': payload.get('layer')}
            if self._owner_now():
                upd['plr_active'] = 1
            self._save_vars(upd)
        except (IOError, OSError, ValueError) as e:
            raise gcmd.error('PLR guard: unable to store checkpoint: %s' % (e,))
        self.last_ckpt = payload
    def cmd_PLR_STATE(self, gcmd):
        upd = {}
        try:
            a = gcmd.get('ACTIVE', '')
            if a != '':
                if a not in ('0', '1'):
                    raise ValueError('ACTIVE must be 0 or 1')
                upd['plr_active'] = int(a)
            s = gcmd.get('PARK_STATE', '')
            if s != '':
                if s not in ('0', '1', '2', '3'):
                    raise ValueError('PARK_STATE must be 0..3')
                upd['plr_park_state'] = int(s)
            z = gcmd.get('PARK_Z', '')
            if z != '':
                if z.upper() == 'LIVE':
                    zv = self.printer.lookup_object('toolhead').get_position()[2]
                else:
                    zv = float(z)
                if not (_finite(zv) and zv >= 0.):
                    raise ValueError('PARK_Z not a finite height')
                upd['plr_park_z'] = round(zv, 3)
            if gcmd.get('SOFT', '0') == '1' and (gcmd.get('ACTIVE', '') != '' or gcmd.get('RECOVERING', '') != ''):
                raise ValueError('SOFT=1 is only allowed for PARK_STATE / PARK_Z / MESH')   # rev19
            m = gcmd.get('MESH', '')
            if m != '':
                if m not in ('0', '1'):
                    raise ValueError('MESH must be 0 or 1')
                upd['plr_mesh'] = int(m)
            r = gcmd.get('RECOVERING', '')
            if r != '':
                if r not in ('0', '1', '2'):
                    raise ValueError('RECOVERING must be 0..2')
                upd['plr_recovering'] = int(r)
        except ValueError as e:
            raise gcmd.error('PLR_STATE: %s' % (e,))
        if not upd:
            raise gcmd.error('PLR_STATE: nothing to store')
        try:
            self._save_vars(upd)
        except (IOError, OSError, ValueError) as e:
            raise gcmd.error('PLR_STATE: unable to store: %s' % (e,))
    # ---------------------------------------------------------------- validation
    def _check_ckpt(self, v):
        try:
            with open(self.ckpt_rec) as f:
                rec = json.load(f)
        except (IOError, OSError, ValueError) as e:
            raise ValueError('progress checkpoint missing or unreadable (%s)' % (e,))
        if not isinstance(rec, dict) or rec.get('schema') != CKPT_SCHEMA \
                or not isinstance(rec.get('payload'), dict):
            raise ValueError('progress checkpoint has unknown schema')
        c = rec['payload']
        if hashlib.sha256(_canon(c).encode()).hexdigest() != rec.get('sha256'):
            raise ValueError('progress checkpoint checksum mismatch (corrupted)')
        same = (str(v.get('plr_file', '')) == c.get('file')
                and v.get('plr_pos') == c.get('pos')
                and _finite(v.get('plr_z')) and _finite(c.get('z'))
                and abs(float(v['plr_z']) - float(c['z'])) < 0.0005
                and str(v.get('plr_temps', '')) == c.get('temps')
                and _finite(v.get('plr_zoffset')) and _finite(c.get('zoffset'))
                and abs(float(v['plr_zoffset']) - float(c['zoffset'])) < 0.00005)
        if not same:
            raise ValueError('saved progress fields disagree with the atomic checkpoint '
                             '(power cut while the record was being written)')
        return c
    def _build_mesh(self, pts, mp):
        # Build the interpolated mesh now (pure computation) so malformed
        # parameters fail BEFORE recovery heats or moves. Skipped outside Klippy.
        try:
            from . import bed_mesh
        except ImportError:
            return None
        zm = bed_mesh.ZMesh(dict(mp), 'plr')
        try:
            zm.build_mesh(pts)
        except bed_mesh.BedMeshError as e:
            raise ValueError('saved mesh cannot be built: %s' % (e,))
        return zm
    def _current_fp(self, path):
        if not isinstance(path, str) or not os.path.isfile(path):
            return None
        return self._io(fingerprint, path)
    def validate(self):
        v = self._vars()
        if v.get('plr_active') != 1:
            raise ValueError('no interrupted print recorded')
        fp = _unseal(self.file_rec, 'print file')
        # Exact file (real path), no basename fallback.
        if os.path.realpath(str(v.get('plr_file', ''))) != fp.get('path'):
            raise ValueError('record file name does not match the fingerprinted print')
        check_file(fp, v.get('plr_pos'), self._current_fp(fp.get('path')))
        # Then the fields must equal the last atomic checkpoint (torn-write check).
        self._check_ckpt(v)
        mesh = None
        if v.get('plr_mesh') == 1:
            mesh = check_mesh_payload(_unseal(self.mesh_rec, 'mesh'),
                                      self.cfg_min, self.cfg_max)
            # Rev 2: the q2_mesh_guard range limit applies before any heat or motion.
            mg = self.printer.lookup_object('q2_mesh_guard', None)
            if mg is not None:
                pts, mp = mesh
                r = mg.validate(pts, int(mp['x_count']), int(mp['y_count']))
                if r is not None:
                    raise ValueError('saved mesh rejected by mesh guard: %s' % (r,))
            self._build_mesh(*mesh)
        return mesh
    def cmd_PLR_REPORT(self, gcmd):
        # rev8: report only - never raises, heats or moves.
        v = self._vars()
        if v.get('plr_active') != 1:
            gcmd.respond_info('PLR: no interrupted print recorded')
            return
        lines = ['PLR: interrupted print recorded. The printer does not heat or move by itself.' + (
                     ' Nothing heats or moves unless you choose Resume.' if self.auto_resume else
                     ' Automatic resume is experimental and switched off in this version.'),
                 '  file: %s' % (v.get('plr_file', '?'),)]
        if not isinstance(v.get('plr_pos'), int) or v.get('plr_pos', -1) < 0:
            lines.append('  no completed layer checkpoint (power was lost before the first layer change,'
                         ' or the file has no layer markers): resume is not possible')
        else:
            lines.append('  layer: %s   Z: %s mm   file byte: %s   nozzle,bed targets: %s'
                         % (v.get('plr_layer', '?'), v.get('plr_z', '?'), v.get('plr_pos', '?'), v.get('plr_temps', '?')))
        ps, pz = v.get('plr_park_state', 0), v.get('plr_park_z', 0)
        if ps == 2:
            lines.append('  power was lost while paused; the head was parked at Z %s mm' % (pz,))
        elif ps in (1, 3):
            lines.append('  power was lost while the head moved to/from the park position: Z is NOT known')
        if gcmd.get('QUICK', '0') == '1':      # rev20: boot - no full-file hash under the G-code lock
            lines.append('  record check: not run at start-up (press Details / PLR_STATUS for the full check)')
        else:
            try:
                self.validate()
                lines.append('  record check: complete; print file unchanged since the print started')
            except Exception as e:      # rev9: report only - any I/O problem is a status line
                lines.append('  record check: %s' % (e,))
        if self.auto_resume:
            lines.append('  Next: if the part is still attached and nothing is in the way, PLR_RESUME CONFIRM=1'
                         ' (it re-measures Z before printing). Otherwise remove the part, then PLR_CLEAR.')
        else:
            lines.append('  Next: remove the part from the bed, then PLR_CLEAR (Discard on the screen).')
        gcmd.respond_info('\n'.join(lines))
    def cmd_PLR_VALIDATE(self, gcmd):
        try:
            self.validate()
        except ValueError as e:
            raise gcmd.error('PLR: recovery refused - %s' % (e,))
        gcmd.respond_info('PLR guard: record, print file and mesh verified')
    def cmd_PLR_MESH_RESTORE2(self, gcmd):
        from . import bed_mesh
        try:
            mesh = self.validate()
        except ValueError as e:
            raise gcmd.error('PLR: recovery refused - %s' % (e,))
        if mesh is None:
            raise gcmd.error('PLR: record has no mesh to restore')
        pts, mp = mesh
        zm = bed_mesh.ZMesh(dict(mp), 'plr')
        try:
            zm.build_mesh(pts)
        except bed_mesh.BedMeshError as e:
            raise gcmd.error('PLR: saved mesh invalid: %s' % (e,))
        # set_mesh goes through q2_mesh_guard range validation when installed.
        self.printer.lookup_object('bed_mesh').set_mesh(zm)
        gcmd.respond_info("PLR guard: restored verified mesh as profile 'plr'")
    def cmd_PLR_GUARD_CLEAR(self, gcmd):
        if self._pending_foreign():                     # rev18: only Discard (record set inactive first) clears it
            raise gcmd.error('PLR_GUARD_CLEAR: a power-loss record of an earlier print is pending')
        def rm(paths):
            for p in paths:
                try:
                    os.remove(p)
                except OSError:
                    pass
        self._io(rm, (self.file_rec, self.mesh_rec, self.ckpt_rec))
        self.last_ckpt = None
    # ---------------------------------------------------------------- rev18: best-effort recording
    def _soft(self, fn):
        # rev18: with SOFT=1 (used only by the print path: layer checkpoints, pause/resume park state, print
        # start/end) a recording failure (disk full, I/O error, refused arming) is a WARNING - the print goes
        # on; the record may then be incomplete, which only means this print cannot be resumed. Without SOFT
        # (Discard, the resume itself, manual use) errors are raised as before.
        @functools.wraps(fn)
        def handler(gcmd):
            if gcmd.get('SOFT', '0') != '1':
                return fn(gcmd)
            soft_types = (IOError, OSError, ValueError, type(gcmd.error('x')))
            try:
                return fn(gcmd)
            except soft_types as e:
                # rev19: never hide anything once Klipper has shut down, and never other (internal) errors
                if getattr(self.printer, 'is_shutdown', lambda: False)():
                    raise
                logging.exception('q2_plr_guard: soft failure')
                self.rec_failed = True
                gcmd.respond_info('!! Lithion OS: power-loss recording problem (%s) - printing continues, but this '
                                  'print may not be resumable after a power cut.' % (e,))
        return handler
    def _pending_foreign(self):
        return self._vars().get('plr_active') == 1 and not self._owner_now()
    def cmd_PLR_START_RECORD(self, gcmd):
        self.max_print_z = 0.             # rev26: a new print
        self.start_retries = 0            # rev21: a new print start gets a fresh retry budget
        self.layers_since_try = 0
        self._start_record(gcmd)
    def _start_record(self, gcmd, retry=False, allow_hash=True):
        # rev23: the steps are done once each; a retry only redoes the steps that have not succeeded yet, so a
        # retry never resets a record (or deletes a checkpoint) that is already working. Only the file
        # fingerprint is expensive (whole-file hash) - it runs on a retry only when allow_hash.
        sd = self.printer.lookup_object('virtual_sdcard', None)
        if sd is None or not sd.is_active():
            raise gcmd.error('PLR: no print is running - nothing to record')
        if not retry:
            if self._pending_foreign():
                raise gcmd.error('PLR: a power-loss record of an earlier print is pending - not recording')
            bm = self.printer.lookup_object('bed_mesh', None)
            has_mesh = (bm.get_mesh() if bm is not None else None) is not None
            self.rec_pending = ['arm', 'clear', 'fingerprint'] + (['mesh'] if has_mesh else [])
        self.start_failed = bool(self.rec_pending)
        for step in list(self.rec_pending):
            if step == 'fingerprint' and retry and not allow_hash:
                return False
            if step == 'arm':
                self.cmd_PLR_ARM(gcmd)
            elif step == 'clear':
                self.cmd_PLR_GUARD_CLEAR(gcmd)
            elif step == 'fingerprint':
                self.cmd_PLR_FILE_RECORD(gcmd)
            elif step == 'mesh':
                self.cmd_PLR_MESH_STORE2(gcmd)
                self._save_vars({'plr_mesh': 1})
            self.rec_pending.remove(step)
        self.start_failed = bool(self.rec_pending)
        return not self.start_failed
    # ---------------------------------------------------------------- rev9: job ownership
    def cmd_PLR_ARM(self, gcmd):
        sd = self.printer.lookup_object('virtual_sdcard', None)
        path = sd.file_path() if sd is not None else None
        if not path or not sd.is_active():
            raise gcmd.error('PLR_ARM: no active print file')
        if self._pending_foreign():                     # rev18: never arm over an interrupted print's record
            raise gcmd.error('PLR_ARM: a power-loss record of an earlier print is pending')
        self.owner_file = path
        self.owner_handle = getattr(sd, 'current_file', None)
        self.owner = True          # rev19: before the write - if it partly fails, PRINT_END still disarms it
        self._save_vars({'plr_active': 1, 'plr_file': path, 'plr_pos': -1, 'plr_z': -1.0,
                         'plr_layer': None, 'plr_temps': '', 'plr_zoffset': 0.0, 'plr_mesh': 0,
                         'plr_park_state': 0, 'plr_park_z': 0.0, 'plr_recovering': 0})
        self.owner = True
    def _disarm_retry(self, eventtime):
        # rev20: a finished/cancelled job's record could not be cleared (storage) - keep trying, as long as it is
        # still that job's record and no new print owns one
        reactor = self.printer.get_reactor()
        v = self._vars()
        if self.owner or v.get('plr_file') != self.disarm_file:     # rev21: not 'active==0' - may not be durable
            self.disarm_timer = None
            return reactor.NEVER
        try:
            self._save_vars({'plr_active': 0, 'plr_recovering': 0, 'plr_park_state': 0, 'plr_park_z': 0.0})
        except Exception:
            return eventtime + 30.
        self.disarm_timer = None
        return reactor.NEVER
    def cmd_PLR_DISARM(self, gcmd):
        self.start_failed = False         # rev21: never carried into a later job
        if self.owner and (self._owner_now() or getattr(self, 'owner_handle', None) is None
                           or getattr(self.printer.lookup_object('virtual_sdcard'), 'current_file', None) is None):
            path = self._vars().get('plr_file')
            try:
                self._save_vars({'plr_active': 0, 'plr_recovering': 0, 'plr_park_state': 0, 'plr_park_z': 0.0})
            except Exception:
                self.disarm_file = path
                self.owner = False
                self.layer_ok = False
                try:
                    reactor = self.printer.get_reactor()
                    if getattr(self, 'disarm_timer', None) is None:
                        self.disarm_timer = reactor.register_timer(self._disarm_retry, reactor.monotonic() + 30.)
                except Exception:
                    logging.exception('q2_plr_guard: disarm retry')
                raise
        self.owner = False
        self.layer_ok = False
    def cmd_PLR_HEAT_WAIT(self, gcmd):
        # rev16: wait for the bed and nozzle targets (already set by M140/M104) like M190/M109, but stop at
        # once when the resume is stopped (time limit, failed step) - the targets are then 0 anyway
        heaters = self.printer.lookup_object('heaters')
        reactor = self.printer.get_reactor()
        hs = [heaters.lookup_heater(n) for n in ('heater_bed', 'extruder')]
        eventtime = reactor.monotonic()
        while True:
            if not self.resuming or self.stage != 'run' or getattr(self, '_start_aborted', False):
                raise gcmd.error('PLR: the resume was stopped - not continuing')
            if self.printer.is_shutdown():
                raise gcmd.error('PLR: printer shut down')
            if not any(h.check_busy(eventtime) for h in hs):
                return
            eventtime = reactor.pause(eventtime + 1.)
    def cmd_PLR_ALIVE(self, gcmd):
        # rev14: the resume macro calls this after every heating wait and before motion: once the resume was
        # stopped (deadline, failed step) the macro ends here instead of reheating or moving
        if not self.resuming or self.stage not in ('run', 'zfixed') or getattr(self, '_start_aborted', False):
            raise gcmd.error('PLR: the resume was stopped - not continuing')
    def cmd_PLR_TOKEN(self, gcmd):
        grant, use = gcmd.get('GRANT', ''), gcmd.get('USE', '')
        if grant:
            if not self.resuming or self.stage != 'run' or grant not in ('home_xy', 'probe'):
                raise gcmd.error('PLR_TOKEN: only the running resume sequence may grant %s' % grant)
            self.tokens.add(grant)
        if use:
            if use not in self.tokens:
                raise gcmd.error('PLR_TOKEN: %s not granted' % use)
            self.tokens.discard(use)
            if use == 'run':
                self.stage = 'run'
    # ---------------------------------------------------------------- rev9: resume
    def _heaters_off(self, why):
        try:
            self.printer.lookup_object('heaters').turn_off_all_heaters()
        except Exception:
            logging.exception('q2_plr_guard: heaters off')
        gc = self.printer.lookup_object('gcode')
        gc.respond_info('!! PLR resume stopped (%s): all heaters off. Check the printer; '
                        'PLR_STATUS shows the record.' % why)
    def _cancel_total_timer(self):
        t = getattr(self, 'total_timer', None)
        if t is not None:
            self.printer.get_reactor().unregister_timer(t)
            self.total_timer = None
    def _total_deadline(self, eventtime):
        self.total_timer = None
        if self.resuming and self.stage not in (None, 'handoff'):
            self._stop_resume('the resume did not finish within %.0f s' % self.total_timeout)
        return self.printer.get_reactor().NEVER
    def _post_abort_sweep(self, eventtime):
        reactor = self.printer.get_reactor()
        if self.resuming:                          # a new resume started meanwhile - not ours to stop
            self.sweep_timer = None
            return reactor.NEVER
        if self.printer.lookup_object('gcode').get_mutex().test():
            return eventtime + 1.
        self.sweep_timer = None
        try:
            self.printer.lookup_object('heaters').turn_off_all_heaters()
        except Exception:
            logging.exception('q2_plr_guard: post-abort heaters off')
        return reactor.NEVER
    def _stop_resume(self, why):
        # rev13: heaters off FIRST - nothing below may block or fail before that
        try:
            self.printer.lookup_object('heaters').turn_off_all_heaters()
        except Exception:
            logging.exception('q2_plr_guard: heaters off')
        self.resuming = False
        self._start_aborted = True       # rev14: terminal - every later step of this sequence refuses
        self.tokens.clear()
        self.stage = None
        self._cancel_total_timer()
        # rev11: an estimated Z must never stay accepted after a failed resume
        try:
            self.printer.lookup_object('toolhead').get_kinematics().clear_homing_state('xyz')
        except Exception:
            logging.exception('q2_plr_guard: clear homing state')
        if self.watch_timer is not None:
            self.printer.get_reactor().unregister_timer(self.watch_timer)
            self.watch_timer = None
        self._heaters_off(why)
        # rev17: a macro that was already running keeps going until its next guarded step and could switch a
        # heater on again (e.g. a nested wipe's M109) - switch everything off again once the G-code lock is free
        try:
            reactor = self.printer.get_reactor()
            if getattr(self, 'sweep_timer', None) is None:
                self.sweep_timer = reactor.register_timer(self._post_abort_sweep, reactor.monotonic() + 1.)
        except Exception:
            logging.exception('q2_plr_guard: post-abort sweep')
    def _watch(self, eventtime):
        # The resume macro holds the G-code lock for its whole run. If the lock is free for
        # 3 s while still resuming, a step failed: switch every heater off.
        if not self.resuming:
            self.watch_timer = None
            return self.printer.get_reactor().NEVER
        if self.printer.lookup_object('gcode').get_mutex().test():
            self._idle_since = None
        else:
            if self._idle_since is None:
                self._idle_since = eventtime
            elif eventtime - self._idle_since > 3.0:
                self.watch_timer = None
                self._stop_resume('a resume step failed')
                return self.printer.get_reactor().NEVER
        return eventtime + 0.5
    def _ident(self, path):
        s = os.stat(path)
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
    def cmd_PLR_RESUME_PLAN(self, gcmd):
        v = self._vars()
        if gcmd.get('CONFIRM', '0') != '1':
            raise gcmd.error('PLR: resume needs CONFIRM=1 - nothing was heated or moved')
        sd = self.printer.lookup_object('virtual_sdcard', None)
        pr = self.printer.lookup_object('pause_resume', None)
        if self.resuming or (sd is not None and sd.is_active()) or (pr is not None and getattr(pr, 'is_paused', False)):
            raise gcmd.error('PLR: resume refused - a print or a resume is already active')
        try:
            if not self.auto_resume:
                raise ValueError('automatic resume is an experimental feature and is switched off '
                                 '(experimental_auto_resume: True in [q2_plr_guard] enables it)')
            if v.get('plr_active') != 1:
                raise ValueError('no interrupted print recorded')
            if v.get('plr_recovering', 0) != 0:
                raise ValueError('a previous resume attempt was interrupted - the position is unknown')
            mesh = self.validate()
            if mesh is None:
                raise ValueError('the print has no saved bed mesh - Z cannot be re-measured reliably')
            c = self._check_ckpt(v)
            fp = _unseal(self.file_rec, 'print file')
            if not fp.get('layer_info'):
                raise ValueError('the file has no layer markers')
            ident0 = self._io(self._ident, fp['path'])
            if ident0[2] != fp.get('size') or ident0[3] != fp.get('mtime_ns'):
                raise ValueError('print file changed since it was checked')
            # rev14: plan from and print a private, verified copy at the top of the print folder (M23 only
            # opens top-level files, so prints stored in sub-folders can be resumed too)
            sdir = getattr(sd, 'sdcard_dirname', None)
            if not sdir:
                raise ValueError('no print folder')
            snap = os.path.join(os.path.realpath(sdir), SNAP_NAME)
            owned = v.get('plr_copy_ident')
            snap_fp, ident0 = self._io(make_snapshot, fp['path'], snap, fp.get('sha256'),
                                       tuple(owned) if isinstance(owned, (list, tuple)) else None)
            gch = getattr(self.printer.lookup_object('gcode'), 'gcode_handlers', None)
            known = set(gch) if isinstance(gch, dict) and gch else None
            scan = self._io(scan_gcode, snap, int(v['plr_pos']), None, known, ident0)
            if self._io(self._ident, snap) != tuple(ident0):
                raise ValueError('the resume copy changed while it was being read')
            # remember that this inode is ours (a later attempt may reuse it, nothing else is overwritten)
            self._save_vars({'plr_copy_ident': list(ident0)})
            zm = self._build_mesh(*mesh)
            mesh_z = zm.calc_z if zm is not None else (lambda x, y: 0.)
            th = self.printer.lookup_object('toolhead')
            st = th.get_status(self.printer.get_reactor().monotonic())
            amin, amax = st['axis_minimum'], st['axis_maximum']
            pts, mp = mesh
            area = (max(float(mp['min_x']), amin[0]) + 5., min(float(mp['max_x']), amax[0]) - 5.,
                    max(float(mp['min_y']), amin[1]) + 5., min(float(mp['max_y']), amax[1]) - 5.)
            centre = (round((amin[0] + amax[0]) / 2., 2), round((amin[1] + amax[1]) / 2., 2))
            mrange = zm.get_z_range() if zm is not None and hasattr(zm, 'get_z_range') else None
            plan = plan_resume(c, v.get('plr_park_state', 0), v.get('plr_park_z', 0.), scan,
                               amax[2], area, self.lift, self.margin, self.top_margin,
                               mesh_z, centre, float(c['zoffset']), mesh_range=mrange)
            t = str(v.get('plr_temps', '')).split(',')
            plan['nozzle'], plan['bed'] = int(t[0]), int(t[1])
            # rev14: a temperature command skipped between the marker and the restart point replaces the
            # checkpoint target of THAT heater only
            if 'nozzle' in plan.get('heaters_from_file', []) and plan.get('file_nozzle') is not None:
                plan['nozzle'] = int(plan['file_nozzle'])
            if 'bed' in plan.get('heaters_from_file', []) and plan.get('file_bed') is not None:
                plan['bed'] = int(plan['file_bed'])
            if plan['nozzle'] < 170:
                raise ValueError('the nozzle target at the restart point is %d C - too cold to print' % plan['nozzle'])
            plan['file'] = snap; plan['orig_file'] = fp['path']; plan['ckpt_pos'] = int(v['plr_pos'])
            plan['sd_file'] = os.path.join(sdir, SNAP_NAME)
            plan['inert'] = list(scan.get('inert', []))
            # rev12: continue where the head is already at the layer height (>= checkpoint byte)
            rp = plan.pop('restart_pos', None)
            plan['pos'] = int(v['plr_pos']) if rp is None else int(rp)
            if plan['pos'] < plan['ckpt_pos']:
                raise ValueError('internal: restart before the checkpoint')
        except Exception as e:
            raise gcmd.error('PLR: resume refused - %s. Nothing was heated or moved.' % (e,))
        plan['excluded'] = list(c.get('excluded', []))
        self.plan = plan
        self.ident = tuple(ident0)
        self.snap_fp = snap_fp
        self._start_aborted = False
        self.resuming = True
        self.tokens.clear()
        self.tokens.add('run')           # one-use: _QD_PLR_RESUME_RUN consumes it first
        self.stage = 'planned'
        self._idle_since = None
        if self.watch_timer is None:
            self.watch_timer = self.printer.get_reactor().register_timer(
                self._watch, self.printer.get_reactor().monotonic() + 1.)
        if self.total_timer is None:
            reactor = self.printer.get_reactor()
            self.total_timer = reactor.register_timer(self._total_deadline, reactor.monotonic() + self.total_timeout)
        gcmd.respond_info('PLR resume plan: lift %.1f mm from Z %.2f (bed may be up to %.2f mm lower), '
                          're-measure Z at X%.0f Y%.0f (%.0f mm from the part), continue at layer %s, Z %.2f'
                          % (plan['lift'], plan['z_low'], plan['z_unc'], plan['px'], plan['py'],
                             plan['probe_free_mm'], v.get('plr_layer', '?'), plan['z']))
    def cmd_PLR_ZFIX(self, gcmd):
        if not self.resuming or self.plan is None or self.stage != 'run':
            raise gcmd.error('PLR_ZFIX: only used by PLR_RESUME (after the run step started)')
        p = self.plan
        now = self.printer.get_reactor().monotonic()
        probe = self.printer.lookup_object('probe')
        zt = probe.get_status(now).get('last_z_result')
        th = self.printer.lookup_object('toolhead')
        pos = th.get_position()
        if zt is None or not _finite(zt) or abs(pos[0] - p['px']) > 1. or abs(pos[1] - p['py']) > 1.:
            self._stop_resume('no valid probe result at the measuring spot')
            raise gcmd.error('PLR: resume stopped - no valid probe result at the measuring spot')
        corr = p['true_contact_z'] - zt
        # the bed was expected between the low and high bound; far outside means something moved
        if not (-(p['z_unc'] + p['lift'] + 2.) <= corr <= 2.):
            self._stop_resume('measured Z is outside the expected range (%.2f mm)' % corr)
            raise gcmd.error('PLR: resume stopped - measured Z far outside the expected range')
        pos[2] += corr
        th.set_position(pos, homing_axes='z')
        self.stage = 'zfixed'
        gcmd.respond_info('PLR: true Z measured at X%.0f Y%.0f (correction %+.3f mm)' % (p['px'], p['py'], corr))
    def cmd_PLR_START_AT(self, gcmd):
        if not self.resuming or self.plan is None or self.stage != 'zfixed':
            raise gcmd.error('PLR_START_AT: only used by PLR_RESUME (after Z was measured)')
        p = self.plan
        sd = self.printer.lookup_object('virtual_sdcard')
        gc = self.printer.lookup_object('gcode')
        # rev12/13: a deadline that does not depend on the G-code lock, armed before ANY file access. If a
        # step hangs (e.g. stalled storage), the timer switches the heaters off and this resume can never
        # continue afterwards (_start_aborted is checked after every step). File checks run off the reactor.
        reactor = self.printer.get_reactor()
        self._start_aborted = False
        self.start_timer = reactor.register_timer(self._start_deadline, reactor.monotonic() + self.start_timeout)
        try:
            fp = _unseal(self.file_rec, 'print file')
            if fp.get('path') != p.get('orig_file', p['file']):
                raise ValueError('record changed during the resume')
            # rev14: no command assumed inert at planning time may have become a real command since
            gch = getattr(gc, 'gcode_handlers', None)
            if isinstance(gch, dict) and set(p.get('inert', [])) & set(gch):
                raise ValueError('a command in the file became active after planning')
            rel = os.path.relpath(p['file'], os.path.realpath(sd.sdcard_dirname))
            if rel == os.pardir or rel.startswith(os.pardir + os.sep):
                raise ValueError('print file is outside the print folder')

            if self._io(self._ident, p['file']) != self.ident:
                raise ValueError('print file changed since the resume was planned')
            self._check_start_abort()
            # Keep the watchdog and interrupted-recovery marker active until
            # the saved file is selected, positioned, and accepted for printing.
            gc.run_script_from_command('M23 %s' % rel)
            self._check_start_abort()
            if self._io(self._ident, p['file']) != self.ident:
                raise ValueError('print file changed while it was being opened')
            selected = sd.file_path()
            if not selected or os.path.realpath(selected) != p['file']:
                raise ValueError('the virtual SD card selected a different file')
            # rev12: the handle the SD card really reads must be the file that was validated
            # rev14: take the descriptor HERE on the reactor (the SD file object wraps an aio proxy that must
            # not be called from another worker), then fstat it off the reactor. The opened file must be the
            # verified, read-only resume copy.
            fd = sd.current_file.fileno()
            if self._io(_fd_ident, fd) != self.ident:
                raise ValueError('the opened print file is not the verified resume copy')
            self._check_start_abort()
            gc.run_script_from_command('M26 S%d' % p['pos'])
            self._check_start_abort()
            # rev16: M23 reset the object list - define the objects again, exclude what the user had
            # excluded, then enter the object that was being printed
            for line in p.get('objects', []):
                gc.run_script_from_command(line)
            for name in p.get('excluded', []):
                gc.run_script_from_command('EXCLUDE_OBJECT NAME=%s' % shlex.quote(name))
            if p.get('current_object'):
                gc.run_script_from_command(p['current_object'])
            self._check_start_abort()
            # rev14: switch the records to the resume copy (same bytes, so the checkpoint stays valid) and
            # clear the old park state NOW, while the recovery marker still blocks any retry - so the handoff
            # never overwrites a newer PAUSE park state later
            self._io(_atomic_write, self.file_rec, _sealed(self.snap_fp))
            ck = self._check_ckpt(self._vars())
            ck = dict(ck); ck['file'] = p['sd_file']
            self._io(_atomic_write, self.ckpt_rec, _sealed_ckpt(ck))
            self._save_vars({'plr_file': p['sd_file'], 'plr_park_state': 0, 'plr_park_z': 0.0})
            self._check_start_abort()
            self.owner = True  # the M24 wrapper admits the recovery owner
            self.owner_file = sd.file_path()
            self.owner_handle = getattr(sd, 'current_file', None)
            gc.run_script_from_command('M24')
            self._check_start_abort()
            self._cancel_start_timer()
            self._cancel_total_timer()
            if not sd.is_active():
                raise ValueError('the virtual SD card did not start')
            # rev11: the recovery marker stays set until the SD worker has really printed past the
            # checkpoint byte (seek + first read worked); _handoff_check clears it or stops everything.
            self.stage = 'handoff'
            reactor = self.printer.get_reactor()
            self._handoff_deadline = reactor.monotonic() + 30.
            if self.handoff_timer is None:
                self.handoff_timer = reactor.register_timer(self._handoff_check, reactor.monotonic() + 0.25)
        except Exception as e:
            self._cancel_start_timer()
            self.owner = False
            self.layer_ok = False
            self._stop_resume(str(e))
            try:
                if sd.is_active():
                    sd.do_pause()
            except Exception:
                logging.exception('q2_plr_guard: stop failed SD handoff')
            # An atomic write can fail after its rename. Restore the
            # interrupted-recovery marker if the clear was already visible.
            if self._vars().get('plr_recovering') != 1:
                try:
                    self._save_vars({'plr_recovering': 1})
                except Exception:
                    logging.exception('q2_plr_guard: restore interrupted-recovery marker')
            raise gcmd.error('PLR: resume stopped - %s' % (e,))

        self.layer_ok = True
        self.resuming = False
        self.tokens.clear()
        gc.respond_info('PLR: printing resumed at byte %d' % (p['pos'],))
    @staticmethod
    def _handle_ident(sd):
        cf = sd.current_file
        obj = getattr(cf, 'object', cf)            # aio_executor wraps the real file object
        fd = obj.fileno()
        st = os.fstat(fd)
        h, off = hashlib.sha256(), 0
        while True:                                # pread: does not move the SD reader's position
            chunk = os.pread(fd, 1 << 20, off)
            if not chunk:
                break
            h.update(chunk); off += len(chunk)
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns), h.hexdigest()
    def _check_start_abort(self):
        if getattr(self, '_start_aborted', False) or not self.resuming:
            raise ValueError('the resume was stopped (time limit or a failed step)')
    def _cancel_start_timer(self):
        t = getattr(self, 'start_timer', None)
        if t is not None:
            self.printer.get_reactor().unregister_timer(t)
            self.start_timer = None
    def _start_deadline(self, eventtime):
        self.start_timer = None
        if self.stage != 'zfixed':
            return self.printer.get_reactor().NEVER
        self._start_aborted = True
        self.owner = False
        self.layer_ok = False
        self._stop_resume('opening/starting the print file did not finish in %.0f s' % self.start_timeout)
        try:                                       # after the heaters are off: this may wait for the SD worker
            sd = self.printer.lookup_object('virtual_sdcard')
            if sd.is_active():
                sd.do_pause()
        except Exception:
            logging.exception('q2_plr_guard: stop SD after start deadline')
        return self.printer.get_reactor().NEVER
    def _handoff_check(self, eventtime):
        sd = self.printer.lookup_object('virtual_sdcard')
        reactor = self.printer.get_reactor()
        pos = self.plan['pos'] if self.plan else 0
        # rev16: progress past the restart byte proves the handoff, even if a PAUSE stopped the worker since
        done = sd.file_position > pos
        if done:
            try:
                self._save_vars({'plr_recovering': 0})     # rev14: park state was cleared before M24
            except Exception:
                logging.exception('q2_plr_guard: clear recovery marker')
            self.stage = None
            self.handoff_timer = None
            return reactor.NEVER
        if not sd.is_active() or eventtime > self._handoff_deadline:
            self.handoff_timer = None
            self.owner = False
            self.stage = None
            self._heaters_off('the SD card did not continue the print')   # rev13: before the SD pause
            try:
                if sd.is_active():
                    sd.do_pause()
            except Exception:
                logging.exception('q2_plr_guard: stop SD after failed handoff')
            try:
                self.printer.lookup_object('toolhead').get_kinematics().clear_homing_state('xyz')
            except Exception:
                logging.exception('q2_plr_guard: clear homing state')
            return reactor.NEVER
        return eventtime + 0.25
    def _owner_now(self):
        # rev18: ownership belongs to ONE file - another file selected later never inherits it
        if not self.owner:
            return False
        sd = self.printer.lookup_object('virtual_sdcard', None)
        path = sd.file_path() if sd is not None else None
        if not path or path != getattr(self, 'owner_file', None):
            return False
        h = getattr(self, 'owner_handle', None)
        return h is None or h is getattr(sd, 'current_file', None)     # rev19: the same open job, not a re-open
    def get_status(self, eventtime):
        return {'last_checkpoint': dict(self.last_ckpt) if self.last_ckpt else {},
                'owner': self._owner_now(), 'resuming': self.resuming,
                'tokens': sorted(self.tokens), 'stage': self.stage or '',
                'auto_resume': bool(self.auto_resume), 'sd_epoch': self.sd_epoch,
                'max_print_z': round(self.max_print_z, 3),
                'chamber_z_limit': self.chamber_z_limit,
                'plan': dict(self.plan) if self.plan else {}}

def load_config(config):
    return Q2PlrGuard(config)
