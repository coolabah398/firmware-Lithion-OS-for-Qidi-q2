# Installing Lithion OS for the QIDI Q2 - package lithion-os-rev9-handoff-validation
> Offline validation candidate. Power-loss recovery runtime verification is pending. Read the release audit and complete section A of the physical checklist before installation.
> All Lithion OS testing so far was simulated or static. Nothing in this package has been run on a real Q2.

## Before you start
- Finish BACKUP.md first and check the backup copied off the printer.
- Check package integrity: `cd files && sha256sum -c ../SHA256SUMS` from each package folder (all lines must say OK).
- Config candidate: `printer.cfg` sha256 `1a9f3d80511437e7dfa485792e3c5729be17caad9e496f833fa9bacd9e2fbd73` (Lithion OS rev9 handoff candidate).
- Klipper: Q2-patched Klipper based on 9c1ae230. Moonraker: simulator checkout b559b9a81161. HelixScreen: 1.0.11.
- The stock baseline is `QD_Q2_01.01.03.02` / `QIDI_MAIN_V2_1.0.9`. Keep it through preflight. The newer `QD_Q2_01.01.03.04` is outside the audit.
- This configuration requires Q2-patched mainline Klipper with matching MCU protocol. The mainboard serial path is a placeholder. Resolve both compatibility and the device-specific path before copying the configuration.
- Firmware binaries are NOT in this package. Do not flash anything unless the owner approves it separately (see BUILD_AND_DEPENDENCIES.md).

## Steps (printer powered, heaters off, nozzle clear of the bed)
1. Stop the services: `sudo systemctl stop klipper moonraker` (run on the printer by you).
2. Set the confirmed mainboard serial path in a working copy, then copy `config/printer.cfg`, `config/moonraker.conf` and `config/addons.d/` into `~/printer_data/config/`.
3. Copy `klipper-extras/*.py` into `~/klipper/klippy/extras/`.
4. HelixScreen: copy `helixscreen/settings.json` to `<helixscreen>/config/settings.json` before its first start only, and `lithion-q2.json` to `<helixscreen>/config/printer_database.d/` (SCREEN_SETUP.md).
5. Spoolman: confirm the `[spoolman] server:` URL first. The shipped file says `http://SPOOLMAN-HOST:7912`, but the handover says the live instance is on port 8000 (FI-0638).
6. Start the services and check `klippy.log` shows "Klipper state: Ready" with no config errors.
7. Do the bring-up in BRINGUP_CHECKLIST.md and [the physical verification checklist](PHYSICAL-HARDWARE-VERIFICATION-CHECKLIST.md), in order, before printing.

## Optional: AI Guardian
Install it only if you want it: `ai-guardian/install.sh` (AI_GUARDIAN.md). Cloud stays off and no key is shipped. Removal: AI_GUARDIAN_REMOVAL.md.
