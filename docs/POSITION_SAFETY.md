# Lithion OS for the QIDI Q2: position safety (axis tracking)

Status: implemented and tested in the offline simulator only (25 Nov 2026).
Not yet tested on the real printer.

## The rule
The printer must always know where its axes are. If it does not, it must
either rebuild the position safely or refuse to move. It never guesses
silently. Whenever a height is taken from a saved record rather than measured,
it says so on screen and in the console.

## How the Q2 knows its position
- X and Y are found by sensorless homing (the motors push gently against the
  frame end stops). This does not touch the bed or the print.
- Z is found by the load cell in the nozzle touching the bed at the bed
  centre. **That needs an empty bed centre.** If a print is on the bed, homing
  Z would push the nozzle into the part. Lithion OS therefore never homes Z,
  probes, meshes or levels while a print is paused or a power-loss record says a
  part may still be on the bed.
- Klipper forgets ("unhomes") all axes when the motors are switched off, after
  a firmware or host restart, and after a power cut. With motors on and no
  fault, the position is tracked by counting steps.

## What happens in each case

| Situation | What Lithion OS does | Tested |
|---|---|---|
| Normal pause (screen, runout, progress watchdog) | Lifts at least 5 mm (to 10 mm or more), parks, remembers the park height. The motors stay on, so the position is kept. | t31, t15, t20 |
| Long pause (30 min idle timeout) | Heaters off, **motors stay on**, position kept. | t20, t35 |
| "Motors off" pressed during a pause (M84/M18) | Only X and Y are released (the head can be moved by hand). Z stays powered so the bed height is still known. | t35 |
| RESUME after X/Y were released | Refuses to continue ("position was lost"). Then automatically re-homes X/Y at the park height plus 5 mm (no bed or part contact) and stays paused until RESUME is pressed again. Setting `resume_continue_after_rehome: True` continues straight away instead. | t35, t32 |
| Z motors switched off during a pause | RESUME and every G28 refuse with no movement. `RESUME_REHOME CONFIRM=1 Z_FROM_PARK=1` rebuilds Z from the park height, only when you confirm the bed has not moved. Otherwise cancel. | t35 |
| A single stepper disabled (SET_STEPPER_ENABLE ... ENABLE=0) | Lithion OS now forgets that axis (stock Klipper 9c1ae230 does not, which could leave a wrong position marked as known). On CoreXY either XY motor forgets both X and Y. | t35, t38 |
| Power cut while printing | After a power cut the screen asks whether to resume; nothing heats or moves until you confirm. `PLR_RESUME CONFIRM=1` checks the record and the file, heats, lifts from the lowest possible bed height (after checking the highest one still fits), homes X/Y above the part, wipes, re-measures the real Z with the load cell on a free spot of the bed away from the part, restores mesh, Z offset and the print state, and continues from the start of the interrupted layer. Any doubt: refused. Homing, probing and new prints stay blocked while the record is pending (PLR_CLEAR discards it). | lp01, rs01-rs04 |
| Power cut while paused | Same; the record keeps the park height reached, so the lift starts from the real parked height. A cut while the head was moving to or from the park position cannot be resumed (refused). | lp02, rs02 |
| Toolhead or mainboard communication lost | Klipper shuts down, heaters off. After the restart nothing is homed, nothing moves; moves, RESUME, wipe, probing and ALL homing are refused while the record is pending. Resume with PLR_RESUME CONFIRM=1, or remove the part and PLR_CLEAR, after which a full G28 works. | t11, t26, gk37 |
| Firmware or host restart, emergency stop | All axes unhomed. Moves are refused until homed. Same PLR rules. | t13, t37 |
| Any movement macro while unhomed | Refused or no movement: G1, wipe, probe, mesh, Z tilt, safe-lift, PAUSE park, RESUME, CANCEL park, filament load/unload (no XY move without homed XY). | t24, t28, t31, t38 |
| Idle (not printing) for 30 min | Heaters and motors off, axes unhomed (normal). The next job homes again. | t24 |

## Cases where position can still be lost, and how each is handled

1. **Power cut during a move.** Steps that were planned but not executed are
   lost, and an unpowered bed may sag a little. Handling: the record is at most
   `plr_interval` (10 s) old; recovery lifts 10 mm above the saved height before
   any XY move and never probes. The saved height can be off by the layers
   printed since the last record (usually under 1 mm) or by a Z-hop in progress,
   in either direction, so the resumed layer can be slightly too high or too low.
   The 10 mm lift covers that for travel; the resumed layer itself must be
   watched. During a pause the park height is saved before the lift, so there
   the saved height is never below the real one. PLR resume stays manual.
2. **Skipped steps from a crash, a collision or a blob (no encoders).** The
   Q2 has no position feedback on X/Y/Z, so Klipper cannot detect skipped steps.
   Handling: the progress watchdog only catches a stalled file, not a shifted
   layer. Prevention: wipe before every bed contact, 10 mm travel clearance,
   mesh-range sanity check, conservative accelerations. A camera (see
   CAMERA_TIMELAPSE.md) or the optional AI Guardian quality monitor can
   notice layer shifts but cannot fix them. This is the main remaining risk for
   unattended printing.
3. **Belt slip or a loose pulley.** Same as skipped steps: not detectable.
   Handling: maintenance reminder `belts_check` (300 h), bring-up checklist.
4. **Head or bed moved by hand while motors are off.** After motors off
   (idle, or X/Y release during a pause) the axes are marked unknown, so the
   next move needs homing. During a pause only X/Y are released, so moving the
   head by hand is fine; moving the bed is not possible without forcing the Z
   screws. If Z motors were turned off, Z is only restored on your explicit
   confirmation.
5. **Blind Z lift before XY homing when Z is unknown and not paused.** G28 X/Y
   first raises Z 10 mm assuming it starts near the bed. If the bed is already
   near the bottom of travel, this can reach the end of travel. Handling: during
   a pause this blind lift is refused; after a power cut PLR uses the saved
   height instead. Rare: only with a very tall finished print and motors off.
6. **Load-cell false trigger during Z homing** (vibration, cable pull, a blob
   on the nozzle). Z could be set slightly wrong. Handling: wipe before every
   contact, homing only at the bed centre, mesh-range check, load-cell
   unplugged = shutdown (t12). The real trigger timing is not proven yet
   (LOAD_CELL_CALIBRATION.md).
7. **XY jog while Z is unhomed** (after G28 X or G28 Y only). Klipper allows XY
   moves when X and Y are homed. G28 X/Y lift Z first, so the risk is low.
8. **M84 sent in the middle of a running print** (not paused). Klipper unhomes;
   the next print move fails with "Must home axis first", the print stops, heaters
   go off at the idle timeout (30 min). No crash, but the print is lost.

## Settings (in `_QD_SETTINGS`)
- `resume_auto_rehome: True`: automatic X/Y re-home in a pause when Z is known.
- `resume_continue_after_rehome: False`: stay paused after that re-home.
- `rehome_extra_lift: 5.0`: extra lift before re-homing X/Y in a pause.
- `plr_z_lift: 10.0`: lift above the saved height before PLR homes X/Y.

## New commands
- `RESUME_REHOME CONFIRM=1 [Z_FROM_PARK=1]`: rebuild the position during a pause.
- `_QD_POS`: shows homed axes and the park record.

## Bed mesh after a power cut (fixed 26 Nov 2026)

Test t33 found a real bug: the power-loss record saved the bed mesh with
`BED_MESH_PROFILE SAVE=plr`, but Klipper only keeps that in memory until
`SAVE_CONFIG`, which cannot run during a print. After a real power cut the mesh
was gone and recovery would have continued on a flat (wrong) mesh.

Fix: a small host module `q2_plr_mesh.py` (in `klipper-extras/`, installed next
to `q2_heater_guard.py`) writes the active mesh to
`~/printer_data/config/lithion_plr_mesh.json` when the print starts (written to a
temporary file, flushed to disk, then renamed, so a cut during the write leaves
the old file intact). `PLR_RESUME_PREPARE` loads it back. If the file is
missing or damaged, recovery **stops with an error** instead of resuming
without the mesh. Commands: `PLR_MESH_STORE`, `PLR_MESH_RESTORE`,
`PLR_MESH_CLEAR`.
