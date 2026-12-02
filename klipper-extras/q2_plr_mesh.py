# Lithion OS: keep the active bed mesh across a power cut for power-loss recovery.
#
# Why: BED_MESH_PROFILE SAVE=<name> only stores the profile in memory until
# SAVE_CONFIG (which restarts Klipper and cannot run mid-print), so after a
# real power cut the 'plr' profile is gone. This module writes the active mesh
# to a small JSON file (atomic write + fsync) next to saved_variables.cfg and
# can load it back after the restart.
#
# Commands:
#   PLR_MESH_STORE    - save the active mesh (no-op with a message if none)
#   PLR_MESH_RESTORE  - load the saved mesh as profile name 'plr'
#                       (error if missing/corrupt, so the caller can decide)
#   PLR_MESH_CLEAR    - delete the saved file
#
# Install: copy to ~/klipper/klippy/extras/ and add [q2_plr_mesh] to printer.cfg
# (after [save_variables] and [bed_mesh]).
import os, json, logging

class Q2PlrMesh:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.path = config.get('path', None)
        self.gcode = self.printer.lookup_object('gcode')
        self.printer.register_event_handler('klippy:connect', self._connect)
        self.gcode.register_command('PLR_MESH_STORE', self.cmd_STORE)
        self.gcode.register_command('PLR_MESH_RESTORE', self.cmd_RESTORE)
        self.gcode.register_command('PLR_MESH_CLEAR', self.cmd_CLEAR)
    def _connect(self):
        if self.path is None:
            sv = self.printer.lookup_object('save_variables', None)
            base = os.path.dirname(sv.filename) if sv is not None \
                else os.path.expanduser('~/printer_data/config')
            self.path = os.path.join(base, 'lithion_plr_mesh.json')
        else:
            self.path = os.path.expanduser(self.path)
    def cmd_STORE(self, gcmd):
        bm = self.printer.lookup_object('bed_mesh')
        zm = bm.get_mesh()
        if zm is None:
            gcmd.respond_info("PLR mesh: no active mesh to store")
            return
        data = {'version': 1, 'name': zm.get_profile_name(),
                'mesh_params': dict(zm.get_mesh_params()),
                'points': zm.get_probed_matrix()}
        tmp = self.path + '.tmp'
        try:
            with open(tmp, 'w') as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.rename(tmp, self.path)
        except (IOError, OSError) as e:
            raise gcmd.error("PLR mesh: unable to store mesh: %s" % (e,))
        gcmd.respond_info("PLR mesh: stored active mesh '%s'" % (data['name'],))
    def cmd_RESTORE(self, gcmd):
        from . import bed_mesh
        try:
            with open(self.path) as f:
                data = json.load(f)
            params = data['mesh_params']
            points = data['points']
            if not points or not points[0]:
                raise ValueError('empty mesh')
        except (IOError, OSError, ValueError, KeyError, TypeError) as e:
            raise gcmd.error("PLR mesh: no usable saved mesh (%s)" % (e,))
        zm = bed_mesh.ZMesh(params, 'plr')
        try:
            zm.build_mesh(points)
        except bed_mesh.BedMeshError as e:
            raise gcmd.error("PLR mesh: saved mesh invalid: %s" % (e,))
        self.printer.lookup_object('bed_mesh').set_mesh(zm)
        gcmd.respond_info("PLR mesh: restored saved mesh (from profile '%s')"
                          % (data.get('name'),))
    def cmd_CLEAR(self, gcmd):
        try:
            os.remove(self.path)
        except OSError:
            pass

def load_config(config):
    return Q2PlrMesh(config)
