# Advanced Calibration on Lithion OS (Qidi Q2)

This page covers the `CAL_*` tools. They are macros in `printer.cfg`.
Each one has a short description, safe default values and limits. If you give a
value outside the limits, the tool either refuses or clamps it, as listed below.

## Where to find them on the screen

On the HelixScreen home screen, tap the **Macros** tile (bottom row, right-hand end;
it is set up in the preseeded `settings.json`). That opens the macro list. Macros are
listed A to Z, so all the `CAL_*` tools sit together near the top, each with its
one-line description. If a tool takes parameters (for example `TEMP=` or `MATERIAL=`),
HelixScreen 1.0.11 shows a parameter form before it runs. `CAL_MENU` prints a summary
of all the tools to the console.

What HelixScreen 1.0.11 can't do: there is no custom "folder" or separate menu page
for a group of macros. The tile opens one flat list, and the `CAL_` prefix is what
groups the tools together. You can hide macros you never use in the list's edit mode.

## Safety rules that apply to every tool

- A tool refuses to run while a print is active or paused.
- If a tool touches the bed (probing), it requires X, Y and Z to be homed, or it homes
  first. The automatic nozzle wipe always runs before the first contact. This happens
  because `BED_MESH_CALIBRATE`, `Z_TILT_ADJUST`, `PROBE` and `PROBE_ACCURACY` are
  wrapped so that they wipe first.
- Temperatures are limited. Nozzle: 180-300 C. Bed: 50 C up to the R3men cap
  (110 C until the bed thermistor is confirmed, then 115 C; Klipper max_temp 125 C, R3men limit 130 C).
- Before any XY travel, Z is lifted to at least 10 mm (clean_safe_z, z_hop, and mesh/Z-tilt horizontal_move_z).

## The tools

| Tool | What it does | When to use it | Time |
|---|---|---|---|
| `CAL_PA_TOWER START=0 FACTOR=0.001` | Sets up a pressure-advance tower: PA rises with height. Capped so it never goes above 0.1 (direct drive). | After changing filament type or nozzle, if corners bulge or seams are poor. Print any tall, thin-walled tower model straight afterwards. | about 20-30 min print |
| `CAL_PA_SET ADVANCE=0.04 SAVE=1` | Applies a PA value (must be 0-0.1). `SAVE=1` stores it, and `PRINT_START` applies it to every print. | After reading the best height off the tower: PA = START + FACTOR x height (mm). | instant |
| `CAL_TEMP_TOWER MATERIAL=PLA STEP=5 BAND=5` | Sets up a temperature tower. It starts at the top of the material's safe range and drops by STEP C every BAND mm. Ranges: PLA 190-230, PETG 220-260, TPU 210-240, ABS 230-270, ASA 240-275, PA 250-290, PC 260-300. | New filament brand. Print a temperature-tower model straight afterwards. | 30-60 min print |
| `CAL_EXTRUDER_CHECK TEMP=220 LENGTH=100` | Heats up (180-300 C), then slowly extrudes 50-100 mm. Before you start, mark the filament 120 mm above the extruder. | Once after commissioning, or if all prints look under- or over-extruded. | 5 min |
| `CAL_ROTATION_DISTANCE MEASURED=98.5 LENGTH=100` | Works out a corrected `rotation_distance` and applies it until restart. Refuses if the measurement is more than 20% off, which usually means a measuring mistake. To keep the value, copy it into `printer.cfg`. | After `CAL_EXTRUDER_CHECK`. Flow per filament (extrusion multiplier) remains a slicer setting. Use the slicer's flow test for that. | instant |
| `CAL_FIRST_LAYER MATERIAL=PLA` | Runs the full `PRINT_START` (home, wipe, mesh, purge), prints a 40 x 40 mm single-layer square at 0.2 mm at the bed centre, then `PRINT_END`. Uses the material preset temperatures (bed respects the cap). | After a nozzle change or Z-offset change. While it prints, nudge with `Z_OFFSET_ADJUST DELTA=-0.02` (max 0.2 per step, total limit +/-0.5 mm). Then run `SAVE_ZOFFSET`. | 8-10 min |
| `CAL_ZOFFSET` / `CAL_ZOFFSET_END` | Puts the nozzle at Z=0.1 over the bed centre for a paper check. | Rarely; load-cell homing already sets Z=0. | 5 min |
| `CAL_PROBE_ACCURACY SAMPLES=10` | Homes if needed, wipes, then probes the bed centre 3-30 times and reports the spread. | If first layers vary from print to print. Good is a range under 0.02 mm. | 2-4 min |
| `CAL_BED_MESH BED=60` / `CAL_MESH_SHOW` | Heats the bed (within the cap), homes, levels, wipes and probes a full mesh. `CAL_MESH_SHOW` prints min/max/range. The HelixScreen bed-mesh screen shows it in 3D. | Monthly, or after moving the printer or changing the bed sheet. | 10-15 min |
| `CAL_PID_HOTEND TEMP=220` | PID tune for the nozzle (180-300 C), with the part fan at 30%. | After changing the heater or thermistor. **Required once on Lithion OS.** | 5-8 min |
| `CAL_PID_BED TEMP=80` | PID tune for the R3men bed (50 C up to the cap). | **Required once on Lithion OS**: the 800 W bed is very different from the stock bed. | 15-25 min |
| `CAL_INPUT_SHAPER [RUN=1]` | Shows the saved shaper values. `RUN=1` measures them with the toolhead accelerometer. It needs everything homed and both heaters off. | After belt work, or once when commissioning Lithion OS. | 5 min, loud |

After running `CAL_PID_*` or `CAL_INPUT_SHAPER RUN=1`, run `SAVE_CONFIG` to keep the
results. Klipper restarts when you do this.

## Input shaper and the accelerometer

The stock Q2 config has a **LIS2DW accelerometer on the toolhead board** (`[lis2dw]`,
software SPI on THR PA5/PA6/PA7, CS PA10). It is also in Lithion OS, so measuring works.
`[input_shaper]` in Lithion OS starts with the values QIDI's own calibration measured on
**this** printer, taken from its SAVE_CONFIG block: X `3hump_ei` 68.8 Hz,
Y `mzv` 42.2 Hz. Re-measure once on Lithion OS to confirm.

## What the simulator proved and what needs the printer

- **Simulated (tests t28, t29, t30):** every refusal and clamp listed above; the
  pressure-advance set and save; the extruder check (50 mm extruded exactly); the
  rotation-distance maths; a full PID tune of the simulated nozzle; probe accuracy
  with a wipe first; the first-layer pattern print; input shaper refusing while the
  heaters are on. See STATUS-update-5.
- **Needs the printer:** real PID values, real shaper measurements (the simulator has
  no accelerometer data, so `SHAPER_CALIBRATE` itself was not run), real extrusion
  measurements, and checking the first-layer quality by eye.
