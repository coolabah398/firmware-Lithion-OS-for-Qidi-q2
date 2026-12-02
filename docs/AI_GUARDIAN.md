# Lithion OS AI Guardian (Lithion OS): optional add-on

**Status:** optional, **disabled by default**, tested on the simulator only (see the test table at the end).
Lithion OS prints exactly the same whether AI Guardian is installed, enabled, disabled, crashed,
corrupted or uninstalled. No core macro, safety check or service depends on it.

## What it really does (and does not do)

| Function | What it does | What it does NOT do |
|---|---|---|
| Diagnostics | Reads new lines of `klippy.log` (at most 256 KB per cycle, every 20 s by default) and matches known faults: Timer too close, lost MCU communication, heater not heating, ADC out of range, TMC errors, load-cell timeouts and host stalls. It turns each match into a plain-language hint. | It is a rule-based log reader, not machine-learning "AI". It never sends G-code, never moves, heats or stops anything, and never clears a shutdown. |
| Automatic repairs | Offers a short **allow-list** of reversible actions, each of which needs **your confirmation** (`AI_GUARDIAN_REPAIR_CONFIRM ID=...`). The list: clear the job queue (undo: re-queue), restart crowsnest or helixscreen, and suggest a config change as text only. | It never touches heaters, thermal limits, PID, homing, endstops, the probe, e-stop/M112, firmware restart, Klipper/Moonraker restarts, `printer.cfg`, SAVE_CONFIG, or any code. Any request that contains these words is refused. It refuses every repair while a print is running or paused. |
| Print-quality monitor | When switched on, checks that an external quality service URL (for example a spaghetti-detection server you run yourself) can be reached, and reports its state. | It has no on-board camera vision. The RK3308 (487 MB RAM, no swap) is too small for that. |
| Cloud | When switched on, only checks that the cloud URL you set can be reached. | Off by default. No API key is shipped or logged. Nothing is uploaded unless you enable it and configure an endpoint. |

## Switches (all OFF on install)

`enabled` (master), `diagnostics`, `repairs`, `quality_monitor`, `cloud`. They are stored in
`~/printer_data/config/ai-guardian/settings.json`, written atomically (temp file, fsync, rename,
directory fsync), so a power cut leaves either the old file or the new file, never half of one.
Toggling a switch takes effect immediately, with no reboot, reflash or Klipper restart.
Turning the master switch off stops the worker and all network use. **History and settings are kept.**

### From HelixScreen (1.0.11)
Open **Macros**. Each macro has a description, and HelixScreen builds the parameter form automatically.
- `AI_GUARDIAN_ON` turns on the master switch and diagnostics.
- `AI_GUARDIAN_OFF` turns everything off.
- `AI_GUARDIAN_SET MASTER= DIAG= REPAIR= QUALITY= CLOUD=` sets individual switches (1 = on, 0 = off, empty = unchanged).
- `AI_GUARDIAN_STATUS` prints the switches and the state in the console.
- `AI_GUARDIAN_REPAIR_CONFIRM ID=` confirms a proposed repair.

**1.0.11 gap:** HelixScreen has no native settings page for add-ons and no toggle widgets for
custom state. The switches are therefore macros, and feedback appears in the console (M118).
Pin `AI_GUARDIAN_OFF` as a Home "favorite macro" if you want a one-tap off button.
**Note:** like every console command (CANCEL included), these macros wait while PRINT_START is
heating, cleaning or meshing (Klipper's G-code lock). `lithion-ai off` over SSH, the flag file and the
Moonraker endpoint act immediately.

### From Moonraker / Fluidd / scripts
- `GET  /server/ai_guardian/status`
- `POST /server/ai_guardian/set?enabled=true&diagnostics=true...`
- `POST /server/ai_guardian/disable`: emergency off
- `POST /server/ai_guardian/repair?action=...&target=...` (then `&confirm=<id>`)

## Emergency disable (no touchscreen needed)

| Method | How | Survives a restart |
|---|---|---|
| SSH | `lithion-ai off`. Use `lithion-ai panic` for the strongest option: it creates the flag file, writes enabled=false, calls the disable endpoint and kills the worker. | yes |
| Flag file | `touch ~/printer_data/config/ai-guardian.disabled`. It is checked **first**, before the settings, on every start and every switch change. It can also be created over Samba, by editing the SD card or from Fluidd's file manager (the config folder). | yes, until removed (`lithion-ai unpanic`) |
| Moonraker | `POST /server/ai_guardian/disable` or the `AI_GUARDIAN_OFF` macro | yes |
| Safe boot | Add `lithion.safe=1` (or `lithion.noai`) to the kernel cmdline, or create `/boot/lithion-safe-mode` or `~/printer_data/config/lithion-safe-mode` (`lithion-ai safe-boot on`). Lithion OS then starts with AI Guardian inhibited. | while the flag is present |

`lithion-ai` is a stdlib-only Python script, and `lithion-ai-reset` is plain `sh`. Neither imports
the AI code, so both still work when the component or the worker is broken.

## Failure behaviour (designed fail-safe = AI off)

- **Settings file corrupt or unreadable:** the AI treats every switch as OFF, reports `config_error`,
  and leaves the broken file in place for inspection. The next explicit switch change writes a clean file.
  Printing is unaffected.
- **Worker crash or kill -9:** it is restarted at most 3 times in 10 minutes, then left stopped
  (`worker_failed`). The print continues; the worker has no link to Klipper's motion or heaters.
- **Component fails to load** (missing file, Python error): Moonraker lists it under `failed_components`
  and runs normally.
- **External services unreachable:** an info finding is logged and the worker keeps running. Printing is unaffected.
- **Shutdown during a repair:** Moonraker waits up to `repair_shutdown_timeout` (10 s) for the repair to finish.
  If it does not, the repair is cancelled, its undo step runs and the rollback is recorded in `repair_history.jsonl`.
- **Safety:** Klipper's own heater checks (verify_heater, the Lithion OS q2_heater_guard, the thermal sensor) run
  inside Klipper and do not depend on this add-on. Tested: with AI switched off mid-print, an injected
  open-thermocouple fault still shut the printer down. With AI on and repairs enabled, every attempt to
  clear or restart past the fault was refused.

## Install / uninstall / factory reset

```
cd ~/lithion-os/addons/ai-guardian
./install.sh                  # installs DISABLED; then restart Moonraker and RESTART Klipper when idle
./uninstall.sh                # removes component, conf and macros; keeps settings and history
./uninstall.sh ~/printer_data ~/moonraker --purge   # also deletes settings and history
bin/lithion-ai-reset           # factory defaults (all OFF), independent of the AI code
```
How the core config includes add-ons:
- `printer.cfg` ends with `[include addons.d/*.cfg]`. Klipper ignores a glob include that matches no files.
- `moonraker.conf` ends with `[include addons.d/*.conf]`. Moonraker treats an empty glob as a fatal error,
  so `addons.d/00-placeholder.conf` must always stay there. The install and uninstall scripts re-create it.

Install copies `ai-guardian.conf` with your printer_data path and links
`ai_guardian.py` into `~/moonraker/moonraker/components/`. **Moonraker's update_manager may flag the
moonraker repo as "dirty" because of the untracked symlink.** That is harmless; uninstall removes it.

## Resource use (box measurement, x86; the RK3308 will be slower in absolute terms)
The worker runs at nice 19, uses the Python standard library only and sleeps between polls (poll_s is clamped to 10–300 s).
Measured on the box during a print: about 24 MB RSS, under 1 s of CPU in 4 minutes of running.
This must be re-measured on the printer (487 MB RAM, no swap). The component inside Moonraker adds
only its endpoints and timers.

## Privacy
- Cloud is OFF by default, and no endpoint or key is preconfigured.
- Do not put API keys in `settings.json` URLs. If a key is ever needed, keep it in a separate mode-600 file.
  The add-on never logs URLs with query strings or headers. Findings only say "reachable" or "unreachable".
- Repair history (`repair_history.jsonl`) stays on the printer.

## Limits / needs the real printer
- All tests ran on the simulator (real Klippy, real Moonraker 0.11, Linux-process MCUs). CPU and RAM use on
  the RK3308, HelixScreen macro taps on the real panel, and SSH `lithion-ai` on the printer image are untested.
- `restart_service` uses Moonraker's machine/systemd API. The box has no systemd for it, so only the
  allow-list and refusal paths were tested, not a real service restart.
- Diagnostics only know the listed log patterns.
