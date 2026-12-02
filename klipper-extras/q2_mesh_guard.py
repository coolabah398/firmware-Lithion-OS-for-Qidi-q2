# Lithion OS (QIDI Q2): bed mesh guard (separate extras module, no edits to bed_mesh.py)
#
# Logic ported from the independent test candidate
# (acceptance-20261126/mesh-transaction/bed_mesh.diff, sha256 23909844...):
# validate every mesh BEFORE it is activated, saved to a profile or loaded.
# On rejection: all heater targets off, active compensation cleared, and if a
# print is running or paused the printer is shut down (stops queued motion).
# The previous valid profile is never overwritten (validation happens before
# ProfileManager.save_profile touches its data).
#
# [q2_mesh_guard]
# max_range: 1.5        # mm, maximum allowed probed/interpolated Z range
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math, logging

class Q2MeshGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.max_range = config.getfloat('max_range', 1.5, above=0., maxval=5.)
        self.rejections = 0
        self.last_reason = ''
        self.gcode = self.printer.lookup_object('gcode')
        # bed_mesh must be loaded first so its methods can be wrapped
        self.bm = self.printer.load_object(config, 'bed_mesh')
        self._wrap()
        self.gcode.register_command('MESH_GUARD_STATUS', self.cmd_STATUS,
                                    desc="Report the Q2 mesh guard limit and rejections")
    # -- validation -------------------------------------------------------
    def validate(self, matrix, width=None, height=None):
        if not isinstance(matrix, (list, tuple)) or len(matrix) < 2:
            return "missing or invalid mesh rows"
        if height is not None and len(matrix) != height:
            return "incorrect mesh height"
        first = matrix[0]
        cols = width if width is not None else (
            len(first) if isinstance(first, (list, tuple)) else 0)
        if cols < 2:
            return "invalid mesh width"
        lo = hi = None
        for row in matrix:
            if not isinstance(row, (list, tuple)) or len(row) != cols:
                return "ragged mesh"
            for v in row:
                if type(v) not in (int, float) or not math.isfinite(v):
                    return "non-finite or non-numeric mesh point"
                lo = v if lo is None else min(lo, v)
                hi = v if hi is None else max(hi, v)
        if hi - lo > self.max_range:
            return "mesh range %.3f mm exceeds %.3f mm" % (hi - lo, self.max_range)
        return None
    def reject(self, reason):
        self.rejections += 1
        self.last_reason = str(reason)
        msg = "Q2 mesh guard: " + self.last_reason
        logging.warning(msg)
        try:
            self.printer.lookup_object('heaters').turn_off_all_heaters()
        except Exception:
            logging.exception("q2_mesh_guard: heater off failed")
        sd = self.printer.lookup_object('virtual_sdcard', None)
        pr = self.printer.lookup_object('pause_resume', None)
        active = ((sd is not None and sd.is_active())
                  or (pr is not None and pr.is_paused))
        self._orig_set_mesh(None)
        if active:
            self.printer.invoke_shutdown(msg)
        raise self.gcode.error(msg)
    def check(self, matrix, width=None, height=None):
        r = self.validate(matrix, width, height)
        if r is not None:
            self.reject(r)
    def _check_zmesh(self, mesh):
        p = mesh.get_mesh_params()
        self.check(mesh.get_probed_matrix(), p.get('x_count'), p.get('y_count'))
        self.check(mesh.get_mesh_matrix())
    # -- wrapping ---------------------------------------------------------
    def _wrap(self):
        bm = self.bm
        pm = bm.pmgr
        self._orig_set_mesh = bm.set_mesh
        orig_save = pm.save_profile
        orig_load = pm.load_profile
        def set_mesh(mesh):
            if mesh is not None:
                self._check_zmesh(mesh)
            return self._orig_set_mesh(mesh)
        def save_profile(prof_name):
            mesh = bm.get_mesh()
            if mesh is not None:
                self._check_zmesh(mesh)
            return orig_save(prof_name)
        def load_profile(prof_name):
            prof = pm.get_profiles().get(prof_name)
            if prof is not None:
                mp = prof.get('mesh_params', {})
                self.check(prof.get('points'), mp.get('x_count'), mp.get('y_count'))
            return orig_load(prof_name)
        bm.set_mesh = set_mesh
        pm.save_profile = save_profile
        bm.save_profile = save_profile
        pm.load_profile = load_profile
    def cmd_STATUS(self, gcmd):
        gcmd.respond_info("Q2 mesh guard: max_range %.3f mm, rejections %d%s"
                          % (self.max_range, self.rejections,
                             (", last: " + self.last_reason) if self.last_reason else ""))
    def get_status(self, eventtime):
        return {'max_range': self.max_range, 'rejections': self.rejections,
                'last_reason': self.last_reason}

def load_config(config):
    return Q2MeshGuard(config)
