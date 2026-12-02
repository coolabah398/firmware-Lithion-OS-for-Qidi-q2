# Spoolman (filament spool tracking) on Lithion OS

## What it does

Spoolman keeps a list of your spools and how much filament is left on each. While
printing, Moonraker reports how much filament the active print has used, and
Spoolman subtracts it from the **active spool**.

## Set-up used here

- Spoolman runs on the **laptop** (Docker, port 7912, laptop address SPOOLMAN-HOST).
- `moonraker.conf` (Lithion OS): `[spoolman] server: http://SPOOLMAN-HOST:7912`, `sync_rate: 5`.
- **The laptop must be on and reachable while printing.** If it is not, Moonraker
  keeps the usage and sends it when Spoolman is back. Prints are never blocked.
- SPOOLMAN-HOST comes from DHCP. Reserve it in the router, or use the laptop's
  hostname, so it does not change.
- Alternative: run Spoolman on the printer itself (pip install, about 100 MB RAM).
  Then use `server: http://127.0.0.1:7912`. This was not tested; the RK3308 has little
  spare RAM.

## Using it

- **On the screen:** HelixScreen 1.0.11 has a Spoolman panel. When Moonraker reports
  Spoolman as connected, it lets you pick the active spool. This was not
  screen-tested in the VM; see the limitations.
- **Macros:** `SET_ACTIVE_SPOOL ID=<n>` and `CLEAR_ACTIVE_SPOOL` (they call Moonraker's
  `spoolman_set_active_spool`). Slicer start G-code can also call
  `SET_ACTIVE_SPOOL ID=...`.
- **You must enter each spool's starting weight** in Spoolman (net filament weight,
  for example 1000 g). Spoolman only *subtracts* the length Moonraker reports and
  converts it to grams using the filament's density and diameter. It cannot weigh the
  spool. Errors build up over time, so re-weigh a spool now and then and correct it.
- Purge, wipe and calibration extrusion only count if they happen inside a print.
  Manual `LOAD_FILAMENT` or `CAL_EXTRUDER_CHECK` outside a print is **not** counted.

## Tested

- **Laptop Spoolman (the real instance, port 7912):** the existing spool list was read
  first (1 spool, 1 filament; not modified). A TEST filament and spool were created,
  240 mm of usage was recorded, and 0.7158 g was subtracted, exactly matching
  240 mm x 1.75 mm diameter x 1.24 g/cm3. The test spool and filament were then
  deleted. A hash of the existing spool list was the same before and after.
  Result file: `Lithion OS/tests/spoolman_test_p5.result.json`.
- **End-to-end on the box** (Moonraker v0.11 + Spoolman v0.27 + the simulated
  printer, test m06): `SET_ACTIVE_SPOOL`, then a full simulated print, then the
  spool's used weight equals the print's `filament_used`, then `CLEAR_ACTIVE_SPOOL`.
  The test spool is deleted afterwards. The box cannot reach the laptop, so this part
  used a Spoolman instance on the box.

## Port check (26 Nov 2026)
Read-only check: Spoolman answers on the laptop host port 7912 (`/api/v1/info` 200, version 0.27.1). Port 8000 is only the port inside the container. Keep `server: http://SPOOLMAN-HOST:7912`.
