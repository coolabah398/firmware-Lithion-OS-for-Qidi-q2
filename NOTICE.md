# Lithion OS for the QIDI Q2 - notices and credits

Lithion OS (rev9 handoff candidate) is maintained by the Lithion OS project. It is a printer configuration,
macro set, Klipper extras and optional AI Guardian add-on for the QIDI Q2, running on Klipper.

## Licence

The Lithion OS files are distributed under the **GNU General Public License v3** (see `LICENSE`).
The Klipper extras run inside Klipper and must stay GPLv3. If you distribute Lithion OS, you must
also make the corresponding source available under the GPLv3.

## Built on (credit and licences)

| Project | Use in Lithion OS | Licence |
|---|---|---|
| Klipper (Kevin O'Connor and contributors) | Host/firmware software Lithion OS runs on; module APIs used by the extras | GPLv3 |
| MisterSheikh Q2 mainline Klipper reference | Q2 mainline port: CS1237 load cell, MAX6675 SPI, sensorless XY homing reference config | GPLv3 |
| QIDI Tech stock QIDI Q2 configuration | Pin map, motion limits, driver currents and stock PID values of this printer | QIDI stock files (reference values) |
| Moonraker (Arksine and contributors) | API server configured by `moonraker.conf`; the AI Guardian is a Moonraker component | GPLv3 |
| HelixScreen | Touchscreen UI configured by the seed files | GPLv3 |

## No warranty

Lithion OS is provided without any warranty (GPLv3 sections 15-16). It has been tested only in a
simulator; read `docs/KNOWN_LIMITATIONS.md` and the physical verification checklist before use
on a real printer. Flashing printer boards is a separate step that needs a verified recovery plan.
