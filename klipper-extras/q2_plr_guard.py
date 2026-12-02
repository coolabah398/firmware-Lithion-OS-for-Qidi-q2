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
# Fingerprint = real path, size, mtime_ns, SHA-256 of first/last 1 MiB and of the whole file.
import os, re, json, math, hashlib, logging, configparser, ast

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
LAYER_LINE = re.compile(rb'(?m)^[ \t]*SET_PRINT_STATS_INFO\b[^\n;#]*\bCURRENT_LAYER\s*=')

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

def scan_gcode(path, pos, yield_fn=None):
    """Replay the file up to byte 'pos' (the checkpoint line start) and scan the whole file.
    Returns the modal state at pos, the XY footprint of all extrusion (bbox, incl. arcs) and
    the largest Z rise above a layer's start height (layer change + z-hops)."""
    abs_xyz, abs_e = True, True
    x = y = z = None
    e, f = 0.0, None
    fan, flow, speed = 0.0, 100.0, 100.0
    nozzle = bed = None
    bbox = [float('inf'), float('-inf'), float('inf'), float('-inf')]
    layer_z, max_rise, snap, n, offset = None, 0.0, None, 0, 0
    def grow(px, py):
        bbox[0] = min(bbox[0], px); bbox[1] = max(bbox[1], px)
        bbox[2] = min(bbox[2], py); bbox[3] = max(bbox[3], py)
    with open(path, 'rb') as fh:
        for raw in fh:
            here = offset
            offset += len(raw)
            if snap is None and here >= pos:
                snap = {'abs_xyz': abs_xyz, 'abs_e': abs_e, 'x': x, 'y': y, 'z': z, 'e': round(e, 5),
                        'f': f, 'fan': fan, 'flow': flow, 'speed': speed, 'nozzle': nozzle, 'bed': bed}
            n += 1
            if yield_fn is not None and n % 20000 == 0:
                yield_fn()
            code = raw.split(b';', 1)[0].strip()
            if not code:
                continue
            s = code.decode('ascii', 'replace').upper()
            parts = s.split(None, 1)
            cmd, rest = parts[0], (parts[1] if len(parts) > 1 else '')
            if cmd in ('G0', 'G1', 'G2', 'G3'):
                w = {k: float(v) for k, v in _WORD.findall(rest)}
                rel_xyz = not abs_xyz
                nx = (x or 0.) + w['X'] if rel_xyz and 'X' in w else w.get('X', x)
                ny = (y or 0.) + w['Y'] if rel_xyz and 'Y' in w else w.get('Y', y)
                nz = (z or 0.) + w['Z'] if rel_xyz and 'Z' in w else w.get('Z', z)
                extruding = False
                if 'E' in w:
                    if abs_e and abs_xyz:
                        extruding = w['E'] > e + 1e-9; e = w['E']
                    else:
                        extruding = w['E'] > 1e-9; e += w['E']
                if extruding and nx is not None and ny is not None:
                    if x is not None and y is not None:
                        grow(x, y)
                    grow(nx, ny)
                    if cmd in ('G2', 'G3') and ('I' in w or 'J' in w) and x is not None:
                        cx, cy = x + w.get('I', 0.), y + w.get('J', 0.)
                        r = math.hypot(w.get('I', 0.), w.get('J', 0.))
                        grow(cx - r, cy - r); grow(cx + r, cy + r)
                if layer_z is not None and nz is not None and nz > layer_z:
                    max_rise = max(max_rise, nz - layer_z)
                x, y, z = nx, ny, nz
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
                w = {k: float(v) for k, v in _WORD.findall(rest)}
                e = w.get('E', e); x = w.get('X', x); y = w.get('Y', y); z = w.get('Z', z)
            elif cmd == 'M106':
                w = dict(_WORD.findall(rest)); fan = float(w.get('S', 255.))
            elif cmd == 'M107':
                fan = 0.0
            elif cmd in ('M220', 'M221'):
                w = dict(_WORD.findall(rest))
                if 'S' in w:
                    if cmd == 'M220':
                        speed = float(w['S'])
                    else:
                        flow = float(w['S'])
            elif cmd in ('M104', 'M109'):
                w = dict(_WORD.findall(rest)); nozzle = float(w['S']) if 'S' in w else nozzle
            elif cmd in ('M140', 'M190'):
                w = dict(_WORD.findall(rest)); bed = float(w['S']) if 'S' in w else bed
            elif cmd == 'SET_PRINT_STATS_INFO' and 'CURRENT_LAYER' in rest:
                layer_z = z if z is not None else 0.0     # before the first Z move: the bed
            elif cmd in ('G28', 'G29', 'BED_MESH_CALIBRATE', 'PROBE') and here >= pos:
                raise ValueError('the rest of the file homes or probes (%s) - cannot resume it' % cmd)
    if snap is None:
        raise ValueError('checkpoint position is beyond the end of the file')
    return {'state': snap, 'bbox': bbox if bbox[0] <= bbox[1] else None, 'max_rise': round(max_rise, 3)}

def _rect_dist(px, py, bbox):
    dx = max(bbox[0] - px, 0., px - bbox[1])
    dy = max(bbox[2] - py, 0., py - bbox[3])
    return math.hypot(dx, dy)

def plan_resume(ck, park_state, park_z, scan, zmax, area, lift, margin, top_margin,
                mesh_z, centre, zoff):
    """Pure safety calculation; raises ValueError when resuming cannot be shown to be safe.
    ck: checkpoint (toolhead z at the layer start); area: (xmin, xmax, ymin, ymax) for probing;
    mesh_z(x, y): sealed mesh value; centre: XY of the original Z homing."""
    st = scan['state']
    for k in ('x', 'y', 'z'):
        if st[k] is None:
            raise ValueError('the file sets no %s position before the checkpoint' % k.upper())
    if park_state not in (0, 2):
        raise ValueError('power was lost while the head moved to/from the park position')
    parked = park_state == 2
    rise = scan['max_rise']
    z_low = float(park_z) if parked else float(ck['z'])
    unc = 0.2 if parked else rise + 0.3         # how much higher the bed may really be
    if lift - unc < 3.0:
        raise ValueError('largest Z rise in a layer (%.2f mm) leaves less than 3 mm clearance for a %.1f mm lift' % (rise, lift))
    if z_low + unc + lift > zmax - top_margin:
        raise ValueError('not enough Z travel left to lift safely (Z %.2f + %.2f + %.1f > %.1f)' % (z_low, unc, lift, zmax - top_margin))
    # checkpoint toolhead Z must equal the file's Z plus Z offset plus mesh at that XY
    expect = st['z'] + zoff + mesh_z(st['x'], st['y'])
    if abs(expect - float(ck['z'])) > 0.05:
        raise ValueError('checkpoint Z %.3f does not match the file position (expected %.3f)' % (float(ck['z']), expect))
    bbox = scan['bbox']
    best = None
    xmin, xmax, ymin, ymax = area
    gx = xmin
    while gx <= xmax + 1e-6:
        gy = ymin
        while gy <= ymax + 1e-6:
            d = _rect_dist(gx, gy, bbox) if bbox else 1e9
            if best is None or d > best[0]:
                best = (d, gx, gy)
            gy += 5.0
        gx += 5.0
    if best is None or best[0] < margin:
        raise ValueError('no free bed spot at least %.0f mm away from the part to measure Z' % margin)
    _, px, py = best
    part_top = float(ck['z']) + rise             # highest the printed part can be
    return {'z_low': round(z_low, 3), 'z_unc': round(unc, 3), 'lift': lift,
            'z_high_after_lift': round(z_low + unc + lift, 3),
            'px': round(px, 2), 'py': round(py, 2), 'probe_free_mm': round(best[0], 1),
            'true_contact_z': round(mesh_z(px, py) - mesh_z(*centre), 4),
            'safe_z': round(max(part_top + 5.0, z_low + 3.0), 3),
            'x': st['x'], 'y': st['y'], 'z': st['z'], 'e': st['e'], 'f': st['f'] or 3000.,
            'abs_xyz': st['abs_xyz'], 'abs_e': st['abs_e'], 'fan': st['fan'],
            'flow': st['flow'], 'speed': st['speed'], 'zoff': zoff, 'parked': parked}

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
        self.watch_timer = None
        self.lift = config.getfloat('resume_lift', 10., minval=4.)
        self.margin = config.getfloat('resume_probe_margin', 40., minval=20.)
        self.top_margin = config.getfloat('resume_top_margin', 2., minval=0.)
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
        gc = self.printer.lookup_object('gcode')
        for n in ('PLR_FILE_RECORD', 'PLR_MESH_STORE2', 'PLR_VALIDATE',
                  'PLR_MESH_RESTORE2', 'PLR_GUARD_CLEAR', 'PLR_CHECKPOINT', 'PLR_STATE',
                  'PLR_REPORT', 'PLR_ARM', 'PLR_DISARM', 'PLR_RESUME_PLAN', 'PLR_ZFIX',
                  'PLR_START_AT', 'PLR_TOKEN'):
            gc.register_command(n, getattr(self, 'cmd_' + n))
        # rev6: replace SAVE_VARIABLE by an atomic implementation (needs [save_variables]
        # earlier in the config, which registers the stock command first).
        if self.printer.lookup_object('save_variables', None) is not None:
            gc.register_command('SAVE_VARIABLE', None)
            gc.register_command('SAVE_VARIABLE', self.cmd_SAVE_VARIABLE,
                                desc='Save arbitrary variables to disk (atomic write)')
    # ---------------------------------------------------------------- plumbing
    def _io(self, fn, *args):
        # Run blocking file work off the reactor thread (Klipper aio executor); the
        # G-code handler waits for it without stalling timers. Exceptions propagate.
        if self.executor is not None:
            return self.executor.submit(fn, *args)
        return fn(*args)
    def _connect(self):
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
    def _save_vars(self, updates):
        """One atomic write of several save_variables entries (same file format)."""
        sv = self.printer.lookup_object('save_variables', None)
        if sv is None:
            raise ValueError('[save_variables] is required')
        newvars = dict(sv.allVariables)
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
        pr = self.printer.lookup_object('pause_resume', None)
        if pr is not None and getattr(pr, 'is_paused', False) and not allow_paused:
            return None     # paused (maybe parked): keep the last printing record
        th = self.printer.lookup_object('toolhead')
        # rev6: every queued move finishes first, so the commanded position IS the
        # physical one and every line before the SD position has fully executed.
        th.wait_moves()
        z = th.get_position()[2]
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
                'zoffset': round(gm['homing_origin'][2], 4), 'layer': layer}
    def cmd_PLR_CHECKPOINT(self, gcmd):
        # Test/diagnostic form: explicit FILE= POS= Z= TEMPS= ZOFFSET=. Normal form: no
        # parameters - the state is read here, under the G-code lock.
        try:
            if gcmd.get('FILE', '') != '':
                payload = {'file': gcmd.get('FILE'), 'pos': gcmd.get_int('POS'),
                           'z': round(gcmd.get_float('Z'), 3), 'temps': gcmd.get('TEMPS'),
                           'zoffset': round(gcmd.get_float('ZOFFSET'), 4)}
            else:
                payload = self._capture(allow_paused=gcmd.get('PAUSED', '0') == '1')
                if payload is None:
                    return
        except Exception as e:
            raise gcmd.error('PLR guard: bad checkpoint: %s' % (e,))
        rec = {'schema': CKPT_SCHEMA, 'payload': payload,
               'sha256': hashlib.sha256(_canon(payload).encode()).hexdigest()}
        try:
            self._io(_atomic_write, self.ckpt_rec, rec)
            self._save_vars({'plr_file': payload['file'], 'plr_pos': payload['pos'],
                             'plr_z': payload['z'], 'plr_temps': payload['temps'],
                             'plr_zoffset': payload['zoffset'],
                             'plr_layer': payload.get('layer')})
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
        lines = ['PLR: interrupted print recorded. Nothing heats or moves unless you choose Resume.',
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
        try:
            self.validate()
            lines.append('  record check: complete; print file unchanged since the print started')
        except Exception as e:      # rev9: report only - any I/O problem is a status line
            lines.append('  record check: %s' % (e,))
        lines.append('  Next: if the part is still attached and nothing is in the way, PLR_RESUME CONFIRM=1'
                     ' (it re-measures Z before printing). Otherwise remove the part, then PLR_CLEAR.')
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
        def rm(paths):
            for p in paths:
                try:
                    os.remove(p)
                except OSError:
                    pass
        self._io(rm, (self.file_rec, self.mesh_rec, self.ckpt_rec))
        self.last_ckpt = None
    # ---------------------------------------------------------------- rev9: job ownership
    def cmd_PLR_ARM(self, gcmd):
        sd = self.printer.lookup_object('virtual_sdcard', None)
        path = sd.file_path() if sd is not None else None
        if not path:
            raise gcmd.error('PLR_ARM: no active print file')
        self._save_vars({'plr_active': 1, 'plr_file': path, 'plr_pos': -1, 'plr_z': -1.0,
                         'plr_layer': None, 'plr_temps': '', 'plr_zoffset': 0.0, 'plr_mesh': 0,
                         'plr_park_state': 0, 'plr_park_z': 0.0, 'plr_recovering': 0})
        self.owner = True
    def cmd_PLR_DISARM(self, gcmd):
        if self.owner:
            self._save_vars({'plr_active': 0, 'plr_recovering': 0, 'plr_park_state': 0, 'plr_park_z': 0.0})
        self.owner = False
        self.layer_ok = False
    def cmd_PLR_TOKEN(self, gcmd):
        grant, use = gcmd.get('GRANT', ''), gcmd.get('USE', '')
        if grant:
            if not self.resuming or grant not in ('home_xy', 'probe'):
                raise gcmd.error('PLR_TOKEN: only the resume sequence may grant %s' % grant)
            self.tokens.add(grant)
        if use:
            if use not in self.tokens:
                raise gcmd.error('PLR_TOKEN: %s not granted' % use)
            self.tokens.discard(use)
    # ---------------------------------------------------------------- rev9: resume
    def _heaters_off(self, why):
        try:
            self.printer.lookup_object('heaters').turn_off_all_heaters()
        except Exception:
            logging.exception('q2_plr_guard: heaters off')
        gc = self.printer.lookup_object('gcode')
        gc.respond_info('!! PLR resume stopped (%s): all heaters off. Check the printer; '
                        'PLR_STATUS shows the record.' % why)
    def _stop_resume(self, why):
        self.resuming = False
        self.tokens.clear()
        if self.watch_timer is not None:
            self.printer.get_reactor().unregister_timer(self.watch_timer)
            self.watch_timer = None
        self._heaters_off(why)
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
    def cmd_PLR_RESUME_PLAN(self, gcmd):
        v = self._vars()
        try:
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
            scan = self._io(scan_gcode, fp['path'], int(v['plr_pos']))
            zm = self._build_mesh(*mesh)
            mesh_z = zm.calc_z if zm is not None else (lambda x, y: 0.)
            th = self.printer.lookup_object('toolhead')
            st = th.get_status(self.printer.get_reactor().monotonic())
            amin, amax = st['axis_minimum'], st['axis_maximum']
            pts, mp = mesh
            area = (max(float(mp['min_x']), amin[0]) + 5., min(float(mp['max_x']), amax[0]) - 5.,
                    max(float(mp['min_y']), amin[1]) + 5., min(float(mp['max_y']), amax[1]) - 5.)
            centre = (round((amin[0] + amax[0]) / 2., 2), round((amin[1] + amax[1]) / 2., 2))
            plan = plan_resume(c, v.get('plr_park_state', 0), v.get('plr_park_z', 0.), scan,
                               amax[2], area, self.lift, self.margin, self.top_margin,
                               mesh_z, centre, float(c['zoffset']))
            t = str(v.get('plr_temps', '')).split(',')
            plan['nozzle'], plan['bed'] = int(t[0]), int(t[1])
            plan['file'] = fp['path']; plan['pos'] = int(v['plr_pos'])
        except Exception as e:
            raise gcmd.error('PLR: resume refused - %s. Nothing was heated or moved.' % (e,))
        self.plan = plan
        self.resuming = True
        self.tokens.clear()
        self._idle_since = None
        if self.watch_timer is None:
            self.watch_timer = self.printer.get_reactor().register_timer(
                self._watch, self.printer.get_reactor().monotonic() + 1.)
        gcmd.respond_info('PLR resume plan: lift %.1f mm from Z %.2f (bed may be up to %.2f mm lower), '
                          're-measure Z at X%.0f Y%.0f (%.0f mm from the part), continue at layer %s, Z %.2f'
                          % (plan['lift'], plan['z_low'], plan['z_unc'], plan['px'], plan['py'],
                             plan['probe_free_mm'], v.get('plr_layer', '?'), plan['z']))
    def cmd_PLR_ZFIX(self, gcmd):
        if not self.resuming or self.plan is None:
            raise gcmd.error('PLR_ZFIX: only used by PLR_RESUME')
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
        gcmd.respond_info('PLR: true Z measured at X%.0f Y%.0f (correction %+.3f mm)' % (p['px'], p['py'], corr))
    def cmd_PLR_START_AT(self, gcmd):
        if not self.resuming or self.plan is None:
            raise gcmd.error('PLR_START_AT: only used by PLR_RESUME')
        p = self.plan
        sd = self.printer.lookup_object('virtual_sdcard')
        gc = self.printer.lookup_object('gcode')
        try:
            fp = _unseal(self.file_rec, 'print file')
            if fp.get('path') != p['file']:
                raise ValueError('record changed during the resume')
            rel = os.path.relpath(p['file'], sd.sdcard_dirname)
            if rel == os.pardir or rel.startswith(os.pardir + os.sep):
                raise ValueError('print file is outside the print folder')

            # Keep the watchdog and interrupted-recovery marker active until
            # the saved file is selected, positioned, and accepted for printing.
            gc.run_script_from_command('M23 %s' % rel)
            selected = sd.file_path()
            if not selected or os.path.realpath(selected) != p['file']:
                raise ValueError('the virtual SD card selected a different file')
            gc.run_script_from_command('M26 S%d' % p['pos'])
            self.owner = True  # the M24 wrapper admits the recovery owner
            gc.run_script_from_command('M24')
            if not sd.is_active():
                raise ValueError('the virtual SD card did not start')
            self._save_vars({'plr_recovering': 0, 'plr_park_state': 0, 'plr_park_z': 0.0})
            if not sd.is_active():
                raise ValueError('the virtual SD card stopped during recovery handoff')
        except Exception as e:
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
    def get_status(self, eventtime):
        return {'last_checkpoint': dict(self.last_ckpt) if self.last_ckpt else {},
                'owner': self.owner, 'resuming': self.resuming,
                'tokens': sorted(self.tokens), 'plan': dict(self.plan) if self.plan else {}}

def load_config(config):
    return Q2PlrGuard(config)
