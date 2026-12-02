# Lithion OS - load cell (CS1237) configuration and calibration

**Requires the physical printer.** Nothing below has been run on hardware.

## What is known
- Stock QIDI toolhead firmware `QD_Q2_THR_02.02.01.08` contains `config_cs1237` / `cs1237_setup_home`, which confirms the CS1237 ADC on the toolhead. The stock host config instead uses QIDI's closed `[probe_air] sensor_type: c_sensor`.
- Lithion OS uses mainline `[load_cell_probe] sensor_type: cs1237` on THR:PB3 (SCLK) / THR:PB4 (DOUT), 1280 sps, gain 128, channel A, trigger_force 75 g, force_safety_limit 2000 g.
- `counts_per_gram` and `reference_tare_counts` are deliberately left empty. **Z homing is refused until they are calibrated on this printer** (tested in t03).

## Procedure (at the printer, hotend cold, bed clear)
1. `LOAD_CELL_DIAGNOSTIC`
   - The noise and range must look sane.
   - "0 errors, 0 overflows" is expected. Any overflow on real hardware is a fault, unlike in the VM rig.
2. Home X/Y only (`G28 X Y`), then move to the bed centre.
   - Do **not** home Z, because the probe is uncalibrated.
3. `LOAD_CELL_CALIBRATE`
   - Tare with nothing touching the nozzle.
   - Press the nozzle upward with a kitchen scale under a stiff block, holding about 500-1000 g. Enter the grams the scale shows.
   - `ACCEPT`, then `SAVE_CONFIG`.
4. Check the result:
   - `LOAD_CELL_READ` should show about 0 g idle and the correct sign when the nozzle is pushed up.
   - Then run `G28` (wipe first, then centre probe). Watch the first contact with a hand on the power switch.
5. First-layer Z: `PROBE_ACCURACY` (range < 0.02 mm), then a first-layer test and `SET_GCODE_OFFSET` / `SAVE_ZOFFSET`.

## Safety behaviour verified in the simulator (simulated hardware)
- Nozzle wiped (XY only, no bed contact) before the first centre-bed contact. Recorded wipe edges before first contact: 8. Contact at X137.0 Y147.0.
- Max contact force about 118 g with trigger_force 75 g (t02).
- Load cell unplugged or no data: probing aborts (t12). Klipper's own force_safety_limit is also active.
- Simulator-only tolerances are documented in STATUS-update-4: trsync 0.25 s, monitor 200 ms, and up to 3 missed CS1237 frames per probe. **The real firmware keeps the strict defaults.**
