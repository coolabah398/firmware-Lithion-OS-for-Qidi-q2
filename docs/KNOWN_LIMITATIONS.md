# Lithion OS for the QIDI Q2: known limitations (candidate rev19)

## Power cuts: automatic resume is experimental and OFF

What works in this version, always on:
- At every layer change the printer saves where the print is (file, layer, height, position in the file).
  This is best effort: if the storage is full or failing, the print continues with a warning, and the last
  saved layer may then be older (or, before the first layer change or for files without layer markers, only
  the file name is known). A slow or stalled storage device can also delay the screen's Discard.
- After a power cut the screen shows which print stopped and where. The printer never heats or moves by
  itself, and homing, probing and new prints are blocked until you remove the part and press **Discard**
  (`PLR_CLEAR`), so a part left on the bed is never hit by accident.

What is switched off: **continuing the print automatically** (`PLR_RESUME CONFIRM=1`). It re-measures the
real nozzle height with the load cell and continues from the start of the interrupted layer, refusing
whenever it cannot show that this is safe. It has passed extensive offline code tests, but the latest
independent safety review still lists open rare-case items (for example a heating wait that cannot be
interrupted by the resume time limit, a pause right after resuming being taken for a failed start, and
objects excluded during the print not being remembered). Until those are closed and it has been tested on a
real printer, it stays off.

To try it anyway (at your own risk, watching the printer): set `experimental_auto_resume: True` in the
`[q2_plr_guard]` section of `printer.cfg` and restart Klipper. Even then it only runs after you confirm on
the screen, and it refuses: the last layer, files that print one object after another or in spiral-vase
mode, prints made with an X/Y offset, and files whose start code it cannot follow.

### Two related settings and one honest limit

- `stuck_heater_timeout` in `[q2_plr_guard]` (default `0` = off): if set (at least 600 s), all heaters are switched
  off when one command keeps the printer busy that long during a print. Leave it off unless you set it longer than
  your longest heat soak or temperature wait - otherwise it could switch the heaters off during a normal start.
- The blocks after a power cut (no homing, probing or new print until Discard) protect the screen, the web
  interface and normal G-code. Klipper's internal renamed base commands (for example `M24.1`) can still be typed
  by hand in a console; do not use them while a power-loss record is pending.
- Klipper's base commands behind the Lithion OS wrappers (`M24.1`, `M26.1`, `BASE_RESUME`, `BASE_PAUSE`,
  `_SDCARD_PRINT_FILE_BASE`) and raw `M23` / `SDCARD_RESET_FILE` during a pause skip the safety checks - console only.
- Raw SD commands typed by hand during a print (for example `M25` followed by `M24`) act exactly like stock Klipper;
  `M26` (moving the file position) is refused while a print is running, paused or stopped.
- Printing objects one after another: pause, resume, cancel and print end lift above the tallest part printed so
  far before travelling; above about 260 mm there is no room for that, so the head then stays above the print.
- A filament runout reported in the same half second as a Cancel followed by a new print start could pause the new
  print (Klipper sends the runout pause with a short delay). Resume it, or cancel it.
- Chamber heater: like the stock QIDI firmware it stays off while Z is not homed or the bed is below Z230, and
  switches on by itself when that is safe again. If `M191` is sent just as the bed moves back above Z230, it may
  not wait for the chamber temperature (the heater still switches on a moment later).
- `M600` (filament change) pauses at Lithion OS's own park position; X/Y/Z/E/L parameters from the slicer are
  ignored, and the Load / Unload buttons use their normal defaults.

## In plain English

Lithion OS has been built and tested very thoroughly, but **only offline**. The real
Klipper and Moonraker software ran against a simulated printer, and the real
HelixScreen ran in an emulated board. **Nothing has been run on the physical
printer yet.** The tests prove the logic: the macros, the safety refusals, the
order of steps and the screen setup. They cannot prove the physical side: real
temperatures, real motors, a real load cell, real Wi-Fi or a real camera.

Every item below is labelled:
- **PROVEN**: ran for real (real software, real files).
- **SIMULATED**: real Klipper/Moonraker logic on a simulated printer.
- **NEEDS PRINTER**: can only be confirmed on the Q2.

### Safety

| Item | Status | What it means |
|---|---|---|
| Heater limits: bed max_temp 125 C, cap 110 C until the thermistor is confirmed (115 C after); nozzle cap 300 C (max_temp 320 C); chamber 65 C | SIMULATED | Macros limit commands above the cap (M104/M109/M140/M190/M141/SET_HEATER_TEMPERATURE, PRINT_START, presets, PID tuning, power-loss recovery). Since rev4 the heater guard also refuses any target above 115 C (bed; 110 C until the thermistor is confirmed, rev5), 300 C (nozzle) or 65 C (chamber) at the heater itself, and (rev5) any non-numeric target such as nan, so the renamed raw commands cannot bypass the cap (rv04, rv12). |
| R3men bed thermistor type | **NEEDS PRINTER** | Not stated by R3men. Lithion OS keeps the stock type and flags it as unconfirmed. Compare the reading with a probe thermometer at 60/90 C before raising the cap. |
| verify_heater (bed retuned for 800 W) and the heater guard (shuts down if a heater rises while off, or runs more than 15 C (bed) / 20 C (nozzle) over target and keeps rising) | SIMULATED | Fault injection (t21, t22) triggered shutdowns, with no nuisance trips during normal heating. Real thresholds need a check on the printer after PID tuning. |
| A stuck-on SSR (bed) | **NEEDS PRINTER / hardware** | Software can only switch its own output off and shut Klipper down. **It cannot open a welded SSR.** The real protection is the R3men's built-in 150 C self-resetting switch. That switch cycles; it does not latch, so a failed SSR would hold the bed around 150 C until power is cut. A mains-side thermal fuse or a contactor would be the hardware fix (not bought; see the hardware plan). |
| Emergency stop (M112 / screen) turns everything off | SIMULATED + PROVEN on the screen (VM) | Heater pins read off after a shutdown in the simulator. The screen e-stop button worked in the VM. |
| idle_timeout 30 min (heaters off when idle or paused) | SIMULATED | t24. |
| Refusing moves before homing, safe Z before XY, Z homing only at the bed centre | SIMULATED | t03, t24, t28. |
| Toolhead board lost mid-print, so Klipper shuts down with heaters off | SIMULATED | t26. Real USB/UART timing will differ. |

### Printing features

| Item | Status | Notes |
|---|---|---|
| PRINT_START/END, PAUSE/RESUME/CANCEL, heat soak, parameter checks | SIMULATED | t04-t20, t30. |
| Automatic nozzle wipe before every bed contact (G28 Z, Z_TILT_ADJUST, BED_MESH_CALIBRATE, PROBE, PROBE_ACCURACY); skip window 300 s; FORCE; disable flag | SIMULATED | t02, t28. Wiper position X95-115 at Y287.5 is taken from the stock QIDI macros. Whether it actually wipes cleanly, and the brush wear, **NEEDS PRINTER**. |
| Load-cell probing, mesh and Z offset (limit +/-0.5 mm) | SIMULATED | The load cell is modelled. Real noise, drift and the trigger force **NEED PRINTER** (see LOAD_CELL_CALIBRATION.md). |
| Runout pause, nozzle kept warm for 5 min then cooled, prompts | SIMULATED | t15, t19, t20. |
| Power loss: the printer asks, then resumes safely on request. At every layer change the file, layer, Z and file position are stored. After a power cut nothing heats or moves until you confirm `PLR_RESUME CONFIRM=1`; the printer then re-measures the real Z with the load cell on a free bed spot before continuing from the start of the interrupted layer | SIMULATED | rs01-rs04, lp01-lp04, rv13, rv14. A real power cut and the load-cell tap next to a real part **NEED PRINTER**. |
| Filament presets (PLA/PETG/TPU/ABS/ASA/PA/PC; bed values capped) | SIMULATED | t25. |
| Maintenance reminders (print hours; remind only) | SIMULATED | t25. |
| Advanced Calibration (CAL_*) | SIMULATED | t29, t30. Real PID values, input-shaper measurements (the simulator has no accelerometer data) and extrusion measurements **NEED PRINTER**. |
| Spoolman | PROVEN (laptop API) + SIMULATED (end-to-end) | Tracking only subtracts the usage Moonraker reports. You must enter the starting weight. The laptop must be reachable while printing. |

### Screen (HelixScreen 1.0.11)

| Item | Status | Notes |
|---|---|---|
| Zero-config: connects to 127.0.0.1:7125 and skips the wizard | PROVEN in the VM | Fresh install, no typing. Screenshots in vm-screens-p5. |
| Q2 detection (if the wizard is re-run), fan/sensor mapping | PROVEN in the VM (mapping); detection override not re-run | |
| Wi-Fi kept, no Wi-Fi question | **NEEDS PRINTER** | The wizard is skipped, so the question never appears. The Wi-Fi config is left in place. The VM has no Wi-Fi. |
| Thumbnails, ETA, filament, layer N/total | PROVEN in the VM | The slicer must embed thumbnails and send SET_PRINT_STATS_INFO (see SCREEN_SETUP.md). |
| 3D G-code preview | Not available on the RK3308 | No GPU, so the 2D layer view is used. Use Fluidd's viewer on a PC or phone for 3D. |
| Real touch panel (Goodix, 480x272) | **NEEDS PRINTER** | The VM uses a virtual tablet. |
| Update pop-up | Known | One tap on "Ignore". It cannot be switched off in 1.0.11. |
| No macro "folders" | Known gap | CAL_* tools are grouped by name in the Macros list (one tap from home). |

### Lithion OS AI Guardian (optional add-on, off by default)

| Item | Status | Notes |
|---|---|---|
| Printing with AI on / off / crashed (kill -9) / corrupt settings / uninstalled / services unreachable | SIMULATED (real Moonraker + add-on) | a01-a09, see AI_GUARDIAN.md. |
| Heater fault while AI is off is still caught; AI cannot clear it | SIMULATED (fault injection) | a04. Safety never depends on the add-on. |
| Emergency off: `lithion-ai off/panic`, flag file, endpoint, macro; safe boot | SIMULATED (CLI + Moonraker real) | a06, a07. SSH on the real printer **NEEDS PRINTER**. |
| "AI" means rule-based log diagnostics, not machine vision | Known | Quality monitoring needs your own external service. |
| Switches are macros (no settings page in HelixScreen 1.0.11) | Known gap | Feedback is in the console. |
| AI_GUARDIAN_* macros (like any console command, including CANCEL) wait while PRINT_START is heating/cleaning/meshing | Known (Klipper G-code lock) | `lithion-ai off` over SSH and the Moonraker endpoint act immediately. |
| Worker RAM/CPU on the RK3308 | **NEEDS PRINTER** | Box: about 24 MB RSS, under 1 s CPU in 4 minutes, nice 19. |

### Camera and timelapse

Read-only on the printer: crowsnest + ustreamer at 1 fps; Moonraker timelapse works
on stock. In Lithion OS the settings are carried in moonraker.conf. **NEEDS PRINTER** to see
the stream in HelixScreen and to render a timelapse.

### Installing Lithion OS

The OS install, the firmware builds and the flashing steps have not been run.
Katapult application offsets used in the Q2 mainline runbook:
**mainboard `0x08008000` (32 KiB)**, **toolhead `0x08008000` (32 KiB)**.
Both boards use `0x08008000`: the toolhead address was proven from the QIDI
firmware and matches `fw/th.config` (CONFIG_FLASH_APPLICATION_ADDRESS=0x8008000).
(Earlier drafts wrongly gave the toolhead as 0x08002000 (8 KiB); corrected
26 Nov 2026.) Confirm the installed bootloader layout
before any flash. Flashing still needs separate approval. Both QIDI
bootloaders stay in place.

## Technical section

- Simulator: Klipper host + 2 Linux-process MCUs + a shared-memory plant model (800 W
  bed, nozzle, chamber, kinematics, load cell CS1237 frames, runout switch).
  Rig-only tolerances (TRSYNC_TIMEOUT 0.25 s, monitor cap 250, ≤3 sensor overflows,
  Q2SIM_STEP_LATE_US) are in the sim patch only (`klipper-sim-RIG-ONLY.diff`). They
  are **not** in the firmware for the printer.
- VM: qemu-system-aarch64 virt, Debian 11, virtio-gpu 480x272, virtio-tablet. A
  SIM-ONLY loopback service forwards the VM's 127.0.0.1:7125 to the host Moonraker,
  standing in for "Moonraker on the same board". The real printer does not need it.
- Rig artifacts found and handled in the harness (not in the firmware): the simulated
  runout switch reports a moment after "ready". The Moonraker harness now waits for
  that first report, because PRINT_START correctly refuses to start without filament.
- Moonraker warnings on the box (paths for update_manager, timelapse component
  missing) exist only because those directories are not on the box.

## Offline hardening (25 Nov 2026)

What could be fixed without the printer, and what still needs hardware.

| Item | Offline? | Notes |
|---|---|---|
| 5 mm XY travel too tight over a tilted bed (t28) | Fixed earlier | clean_safe_z, z_hop, horizontal_move_z raised to 10 mm; M400 after the wipe lift |
| Combined-run sim flakes (load-cell overflows, timer-in-the-past, probe misses) | Sim-only mitigation | Tried lowering plant CS1237 noise 40→8 counts; it did not help and was reverted to 40. Overflow bursts (6–15 missed frames per probe) and one "Rescheduled timer in the past" also reproduce with the older config and the older rig, so they come from VM scheduling stalls on the test box, not from Lithion OS. A labelled rig-only env `Q2RIG_OVF_TOL` (default 3, unchanged) exists for labelled solo reruns only. Tests now reap MCU processes fully and wait 3 s between tests; refuse to start if another rig is running. **Firmware safety thresholds unchanged.** Real CS1237 behaviour still needs the printer |
| Moonraker repo shows "dirty" with AI Guardian | Fixed in install.sh | The untracked `ai_guardian.py` symlink is added to Moonraker's `.git/info/exclude` |
| Missing load-cell / R3men docs in `Lithion OS/docs` | Fixed | Copies of LOAD_CELL_CALIBRATION.md and R3MEN_BED_SAFETY.md |
| First bring-up procedure, flash offsets, eMMC rollback, security clean-up | Documented + scripts prepared | See BRINGUP_CHECKLIST.md and `Lithion OS/scripts/`. Scripts require an explicit flag and are not executed |
| Wi-Fi conf mode 644 with a plaintext PSK | Needs printer (script ready) | `printer-security-cleanup.sh --chmod-wifi`. The PSK is never printed |
| Login password, SSH host keys, `qidi-q2-android` authorized_keys entry | Needs printer (script ready) | Same script, separate action flags. Shell-history clean-up is a recommendation only |
| R3men thermistor type, bed PID, heater-guard thresholds | Needs printer | Must compare a contact thermometer and run PID on this bed |
| Load-cell counts_per_gram, trigger feel, first Z home | Needs printer | Z homing stays refused until calibrated on this printer |
| Wipe actually cleans; brush wear | Needs printer | Coordinates came from stock QIDI macros |
| Real power cut, camera/timelapse on the panel, Goodix 480x272, Wi-Fi in use, RK3308 AI load | Needs printer | Simulator / VM only so far |
| Stuck-on SSR | Needs hardware | Software cannot open a welded SSR. The 150 C switch cycles; a latching fuse or contactor would be a hardware add-on |
| HelixScreen 1.0.11: no macro folders, no AI page, update pop-up, no 3D preview on RK3308 | Needs a later UI / printer check | Cannot be fixed in 1.0.11 from here |
| OS install and flashing | Needs printer + explicit approval | Offsets as above; leave bootloaders in place |

## Unattended printing (25 Nov 2026)

**Not ready for unattended use.** The offline hardening pass added crash-proof
XY travel (lift + M400), a resume-if-unhomed refusal, PLR mesh/Z-offset
restore, a mesh-range sanity check, a print-progress watchdog, tighter
PRINT_START bed-cap checks, and simulator tests for them. Firmware
safety thresholds were not changed.
(Lithion OS, 1 Dec 2026, FI-0615: an earlier version of this note cited "sim tests t31-t34 plus
AI test a10". Those IDs do not exist in the current suites (tests.py has t01-t31, ai_tests a01-a09).
The equivalent tests are gk31-gk40 (watchdog / guards / travel) and pg01-pg05 (PLR power-cut cases)
in the simulator test suite. Simulator results do not prove physical behaviour.)

What still needs the printer is listed with one-line reasons in
`UNATTENDED_READINESS.md`. Until that bring-up is done and approved, do
not leave this machine printing alone.

## Position safety (25 Nov 2026)
See POSITION_SAFETY.md. After any pause, motors-off, restart, communication
loss or power cut, Lithion OS either keeps or rebuilds the position (X/Y re-homed at a
safe height, Z kept powered or taken from a saved record that is announced as
not measured) or refuses to move. Z is never homed or probed with a part on the
bed. Still possible and not detectable (no encoders): skipped steps from a
collision, belt slip, Z error after a power cut during a move (watch the first
resumed layer), and a blind 10 mm Z lift before XY homing when Z is unknown
outside a pause. Simulator only; not yet tested on the real printer.

## Final offline pass (26 Nov 2026)

- Power-loss recovery now keeps the bed mesh in its own file
  (`lithion_plr_mesh.json`, module `q2_plr_mesh.py`). Before this fix the mesh
  was lost on a real power cut. Recovery refuses to continue if the file is
  missing or damaged. At each print start the previous print's mesh file is
  deleted first, so a stale mesh is never used; a cut before the new mesh is
  written means recovery refuses (safe). Not yet proven on the real eMMC.
- `make_v5_cfg.py` is no longer the source of truth: the hardening, position
  and PLR-mesh changes were made directly in `printer.cfg`
  (patch scripts in `pos-work/`). Do not regenerate the config from
  `make_v5_cfg.py` or those changes are lost.
- The simulator's load-cell model sometimes overflows during long mesh runs
  (t15/t16/t30/t32/t34 in the full serial run). The firmware reacts correctly
  (probe error -> print cancelled, heaters off), but real load-cell noise
  behaviour is unknown until the bring-up.

## Simulator load-cell modes (26 Nov 2026)
- Strict emulator mode (default) gives about 1 overflow per probe on this VM, so strict probing tests cancel. This is simulator frame timing, not a firmware result.
- Observed emulator mode (Q2SIM_CS_MODE=observed) is a labelled SIM-ONLY functional model. Results are recorded with adc_model=observed and kept separate from strict results. Neither mode proves real CS1237 timing.
- The firmware and host probe overflow checks are strict in both modes (Q2RIG_OVF_TOL=0).

## Candidate rev4 safety fixes (2 Dec 2026)

A static code review found the problems below in rev2; rev3/rev4 fix them. Simulator and unit tests only.

| Problem in rev2 | Fix | Evidence |
|---|---|---|
| A power cut while lifting to the park position could make recovery believe Z was higher than it was, and lower the nozzle into the part | PAUSE records "lift in progress" before moving and "parked" after; RESUME records "returning". Recovery refuses unless the park finished | rv01, rv02, gk36 |
| The nozzle accepted targets up to 360 C | 300 C cap in every macro, refused above 300 C at the heater, max_temp 320 C | rv04 |
| CANCEL_PRINT / PRINT_END moved first and turned the heaters off last; a failed park move left the heaters on | Heaters off first, cancel completed, park last with offsets cleared and limited to the axes | rv03, rv02 |
| Recovery fields were saved in several separate writes | One atomic, checksummed checkpoint per tick; recovery refuses if the fields disagree | rv06, unit tests |
| Recovery could load an old 'plr' mesh profile instead of the checked mesh, and heated before homing | Always the sealed, checked mesh (built before any heat); heating happens last | pg01, gk33, unit tests |
| G28 could leave the assumed Z (used for the first lift) marked as homed after an error | Assumed Z is cleared straight after the lift | rv07 |
| FAKE_HOME_Z_MAX ran without confirmation | Needs CONFIRM=1; refused while printing, paused or with a power-loss record | gx09r |
| Filament load could travel in X/Y with Z unknown | Only travels when X, Y and Z are homed; otherwise loads in place | rv08 |
| Extrusion limits allowed 1000 mm / 5000 mm/s moves | 150 mm, 80 mm/s, 5 mm2 cross-section | rv05 |
| Same-name file in another folder or a mid-file edit could pass the print-file check | Exact real path and a full-file SHA-256 (hashed in small steps so the host never stalls) | unit tests |
| The chamber had no heating-while-off guard | Chamber heater guard added (checks above 50 C) | config; thresholds **NEED PRINTER** |

Still open (needs the printer or a hardware decision):
- The first 10 mm lift when Z is unknown (outside a pause) is blind: with the bed already at the bottom of its travel it can run into the end stop. The Q2 has no Z-max switch.
- Continuing after recovery is still manual (no automatic re-start at the saved byte).
- The chamber's second sensor limit (150 C) and the chamber guard thresholds depend on where the sensors sit.
- The mainboard must be reflashed to mainline Klipper first ([mcu] serial is a placeholder) - separate approval.

## Candidate rev5 (2 Dec 2026, second review)

A second static review of rev3/rev4 found further gaps; rev5 fixes them.

| Problem in rev4 | Fix | Evidence |
|---|---|---|
| A `nan` target passed the heater limit and could drive a heater at full power | Non-numeric targets refused at the heater | rv12, unit tests |
| The bed could still be set to 115 C with raw commands before the thermistor was confirmed | 110 C at the heater until confirmed | rv12, unit tests |
| RESUME cleared the park record before saving "returning", and the park height saved was the target, not the height reached | "Returning" is saved first; the reached height is saved after the park move | rv10, rv11, rv01 |
| The progress record could pair a file position with a Z the bed had not reached yet; quote characters were stripped from file names | Recorded inside Klipper under the G-code lock, Z = the lower of commanded and live height, exact file name, one atomic file write (off the main loop) | rv06, unit tests |
| A second power cut or a retry after recovery would lift again from the old Z | Recovery stores "head moved" before moving and refuses a repeat | rv09 |
| A failing retract or file write could stop CANCEL_PRINT before the print was cancelled | Cancel and power-loss stop happen before any retract, write or move | rv02, rv03 |
| CAL_FIRST_LAYER (PRINT_START without a print file) failed after heating | Power-loss recording only for prints from a file | t30 |
| LOAD/UNLOAD at more than 100 % flow could exceed the extrusion limit after heating | Service moves run at 100 % flow; purge limited to 50 mm | config |

## Candidate rev6 / Lithion OS (2 Dec 2026, third review)

| Change | Why | Evidence |
|---|---|---|
| Power-loss checkpoints are stored at every **layer change** (and at PAUSE / after RESUME) after all queued moves have finished - a short pause once per layer | A checkpoint taken while moves were still queued could pair a file position with a height the bed had not reached | rv13, rv06, unit tests |
| The slicer must send `SET_PRINT_STATS_INFO CURRENT_LAYER=...` at each layer change (QIDI Studio / Orca: enable layer-change G-code). Without it Lithion OS warns at print start and power-loss recovery is not available for that print | Layer markers are the only reliable layer boundary Klipper sees | rv14 |
| RESUME stores a fresh checkpoint before clearing the park record | Clearing the park state must not re-authorise an older checkpoint | rv11 |
| A park record is valid only after the completed park was stored; a re-home during a pause invalidates the old record first | A failed re-park must never let Z be taken from a planned height | rv01, rv10 |
| Every write of the variables file is atomic (SAVE_VARIABLE replaced) and a failed directory sync is an error | A power cut during a write can no longer corrupt the file or lose a recovery marker | unit tests |
| Authorised recovery starts with all heaters off; the "prepared" marker is stored before heating | No heater stays on after a failed check or storage error | rv09, pg01 |
| CANCEL_PRINT / PRINT_END: heaters off, cancel and power-loss stop come first | Nothing optional can prevent them | rv02, rv03 |
| Purge at 100 % flow; non-numeric PURGE/LENGTH refused before heating | Flow override and `nan` inputs could exceed limits | config |
| The heater guard lowers an existing target that is above the current limit | e.g. the bed thermistor flag switched back off | unit tests |

## Candidate rev8 (2 Dec 2026, fourth review + owner decision)

Automatic power-loss recovery (lift Z, home X/Y, continue from the saved position) was **removed**.
Without position sensors the printer cannot know where the bed is after a power cut, so any automatic
move could run past the end of travel or restart with the wrong extrusion state.

What happens now after a power cut:
1. The touchscreen shows which print was interrupted, at which layer and height. Nothing heats or moves.
2. `PLR_STATUS` shows the details and whether the print file is unchanged.
3. Homing and new prints stay blocked until `PLR_CLEAR` (Discard), so the nozzle is never driven into
   a part that is still on the bed. Check the part and nozzle by hand first.
4. To finish the part, re-slice the remaining height (from the reported Z) and print it on top, or start again.

Other rev8 changes: a pending record can no longer be erased by a refused print start; layer markers only
count on real G-code lines (not comments) and files without them get no record; the variables file is
always written atomically regardless of config order; the AI Guardian installer always leaves the add-on
switched off; the old 10-second timer was removed.

## Candidate rev9 (2 Dec 2026): ask, then resume safely

After a power cut the screen shows the interrupted print and asks whether to resume. Nothing heats or moves
until you press **Resume** (`PLR_RESUME CONFIRM=1`). Resume only if the part is still firmly attached and nothing
is in the way. The printer then:

1. Checks the saved record and that the print file is unchanged, replays the file up to the interrupted layer and
   works out a safety plan. If anything cannot be shown to be safe (too close to the bottom of Z travel, no free spot
   on the bed at least 40 mm from the part, no saved bed mesh, no layer checkpoint, a record that does not match the
   file), it refuses and nothing is heated or moved.
2. Heats bed and nozzle to the print temperatures (the hot nozzle comes free of the part).
3. Lifts 10 mm from the lowest height the bed can be at, after checking that even the highest possible height still
   fits; homes X and Y above the part.
4. Wipes the nozzle, purges 5 mm at the chute and taps the bed with the load cell at a free spot far from the part:
   this measures the real Z, even if the bed moved during the outage.
5. Restores the bed mesh, Z offset, extrusion position and mode, fan, speed and flow from the file, moves to where the
   interrupted layer starts and continues printing from there.

If a step fails, all heaters are switched off automatically. If power fails again during these steps, resuming is
refused (the position is unknown) - remove the part and PLR_CLEAR. Expect a visible seam on the resumed layer.

Requirements: the slicer must send `SET_PRINT_STATS_INFO CURRENT_LAYER=...` at every layer change; the print must
have a bed mesh; the part footprint must leave a free bed spot 40 mm away. While a record is pending, homing,
probing, calibration and new prints are refused.
