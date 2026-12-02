# Lithion OS for the QIDI Q2

Lithion OS is a Klipper configuration, macro set, Klipper extras, an optional AI Guardian add-on and a
touchscreen look for the **QIDI Q2** 3D printer. It runs on Klipper (GPLv3) with the Q2 mainline patches,
Moonraker and HelixScreen.

> **Status: PREVIEW - not yet validated on a real printer.** Offline testing is still finishing; updates will follow. Everything here was tested offline in a simulator
> (real Klipper and Moonraker against a simulated printer). Read `docs/KNOWN_LIMITATIONS.md` and
> `docs/package/PHYSICAL-HARDWARE-VERIFICATION-CHECKLIST.md` before using it. Flashing printer boards is
> a separate step that needs a verified recovery plan. Use at your own risk (no warranty, see LICENSE).

## Highlights

- Safety: heater ceilings enforced at the heater itself, stuck-heater guards for bed, nozzle and chamber,
  heaters off before any move on cancel/end, homing and probing guards, bounded extrusion.
- Power loss: progress is saved at every layer change. After a power cut the screen asks whether to resume;
  on request the printer re-measures the real Z with the load cell on a free spot of the bed, restores the
  print state and continues from the start of the interrupted layer. Any doubt: it refuses.
- Nozzle wipe before every bed contact, load-cell probing, bed-mesh range guard.
- Touchscreen: Lithion OS theme, start-up splash and printer image for HelixScreen (`screen/`).

## Layout

| Folder | Contents |
|---|---|
| `config/` | `printer.cfg`, `moonraker.conf`, add-on include folder |
| `klipper-extras/` | Klipper extras (copy to `~/klipper/klippy/extras/`) |
| `addons/ai-guardian/` | Optional AI Guardian add-on (off by default) |
| `helixscreen/` | HelixScreen seed settings, printer database entry, theme, printer image |
| `screen/` | Start-up splash pack and `install-lithion-screen.sh` |
| `docs/` | Documentation; `docs/package/INSTALL.md` is the starting point |

Before first use set your own values in `config/printer.cfg` (`[mcu] serial`, load-cell calibration) and
`config/moonraker.conf` (`[spoolman] server`, currently the placeholder `SPOOLMAN-HOST`).

## Licence and credits

GPLv3 (`LICENSE`). Credits for the projects Lithion OS builds on are in `NOTICE.md`.
