# Lithion OS for the QIDI Q2 — physical verification checklist

**For the owner.** Every item needs the owner present at the printer and his explicit approval for that item. Lithion OS has done none of these steps and never connects to the printer.
Record the operator, date, configured hardware, and result for each item. All physical steps are pending. Simulator results and their timing classes are in the release audit.
This file supersedes `notes/PHYSICAL-CHECKLIST-ITEMS-draft.md` (kept unchanged) and follows the order of `docs/BRINGUP_CHECKLIST.md` and `docs/UNATTENDED_READINESS.md`.

**Rules for every step**
- Stop if anything looks wrong. Do not change any safety limit to get a step to pass (probe trigger/safety force, z-tilt or mesh limits, CS1237 error checks, heater max_temp, verify_heater, q2_heater_guard).
- Keep a hand near the mains switch for any step that moves or heats.
- Capture evidence for each item: `klippy.log`, `moonraker.log`, a photo or video where useful, and the exact commands used. Record PASS, FAIL or SKIPPED with date and time.

---
## A. Decisions and confirmations before anything is installed

Record stock `QD_Q2_01.01.03.02` / `QIDI_MAIN_V2_1.0.9` during preflight. Keep that baseline. `QD_Q2_01.01.03.04` is outside the audit. Resolve Q2-patched Klipper compatibility and the mainboard serial placeholder before installation.

| # | Item | What to confirm | Pass criterion | Sim / static evidence so far |
|---|---|---|---|---|
| A1 | **Mainline MCU reflash decision** | Whether to flash mainline Klipper to the mainboard and toolhead MCUs at all, or stay on the current firmware for stage 1 (OS_AND_DISPLAY_PLAN keeps QIDI Debian 11 + BSP kernel first). If flashing: offsets mainboard `0x08008000`, toolhead `0x08008000`, bootloaders left in place, verified eMMC backup kept. | Written go/no-go from the owner; if go, a backup checked by hash and a documented recovery path (BRINGUP section 2) | `builds/*EXPERIMENTAL-DO-NOT-FLASH*` is not packaged. Sim used Linux-process MCU builds only |
| A2 | **RK3308B-S variant (FI-0621)** | Real SoC and board revision (`cat /proc/device-tree/model`, `/proc/cpuinfo`, board silkscreen) match what the docs and HelixScreen aarch64 build assume | Model string and kernel match; HelixScreen libs present on the device | Unverified; no ARM system VM offline |
| A3 | **Spoolman endpoint (FI-0638)** | Which Spoolman the printer should use: shipped `[spoolman] server: http://SPOOLMAN-HOST:7912` (Docker, SPOOLMAN.md) or the port-8000 instance the handover names | One URL chosen and written into the installed `moonraker.conf`; `/server/spoolman/status` shows connected | m06 passed against an isolated stand-in on 127.0.0.1:17940 only. Neither real instance was touched |
| A4 | **Moonraker LAN trust** | Shipped `[authorization] trusted_clients` includes `192.168.0.0/16`, so any LAN host can control the printer without login | Keep (accepted risk, written down) or narrow to the panel + the owner's PC; re-check that HelixScreen still connects on 127.0.0.1 | Static contract C12b WARN |
| A5 | **Security clean-up** | BRINGUP section 1 (read-only preflight first, then one approved action at a time) | Preflight report saved; each change individually approved | Not run (printer-side scripts) |

## B. Backup and install
| # | Item | Steps | Pass criterion |
|---|---|---|---|
| B1 | Backup | Follow `BACKUP.md`: config, extras, HelixScreen config, Moonraker DB, z-offset/mesh values, with SHA256SUMS | Backup copied off the printer, hashes checked |
| B2 | Package integrity | `cd files && sha256sum -c ../SHA256SUMS` from each package folder | All OK |
| B3 | Install config | INSTALL.md steps, using Lithion OS **rev9** after reviewing the release audit and the `rv15` homing result | `klippy.log` "Klipper state: Ready", no config warnings about unknown options |
| B4 | Rollback rehearsal | ROLLBACK.md on paper: know which files go back | the owner happy with it before first motion |

## C. Heaters, thermal safety, watchdogs, e-stop (cold start, bed clear, nozzle clear)
| # | Item | Steps | Pass criterion | Abort if | Sim evidence |
|---|---|---|---|---|---|
| C1 | Thermistor agreement | Room temperature: bed, extruder, chamber, both MCU sensors | All within a few C of a reference thermometer | Any reading implausible (open/short) | t-series boot tests |
| C2 | R3men bed earth | Continuity between bed plate and frame (R3MEN_BED_SAFETY) | Continuity confirmed | No continuity: stop, do not heat | n/a |
| C3 | Bed PID + overshoot | `PID_CALIBRATE HEATER=heater_bed TARGET=80`, `SAVE_CONFIG`; heat to 110 C and watch | Overshoot stays below max_temp 125 C; start-print caps 110/115 refuse higher targets | Temp passes 120 C or rises with target 0 | static caps; gx02 passed at strict 1.0× and checks the presets and bed cap |
| C4 | Extruder PID + heat | `CAL_PID_HOTEND`, heat to print temperature | Stable within +/-2 C | Overshoot > 10 C | t14/pg prints in sim |
| C5 | verify_heater / heater guard | With supervision, confirm `verify_heater` settings are present (do NOT unplug heaters live). Optionally a supervised thermistor-disconnect test with the heater cold | Klipper shuts down and turns heater pins off | Heater stays on | t-series fault tests; gx08 passed at strict 1.0× for the chamber heater fault |
| C6 | Stuck-on SSR | Confirm the 150 C hardware switch is fitted. Software cannot open a welded SSR | Hardware cut-off present | Missing: note as an open risk | Not testable in software |
| C7 | Emergency stop | `M112` from the console and from HelixScreen while the bed heats | Instant shutdown, all heater pins off, no motion; FIRMWARE_RESTART gives targets 0 | Any heater still on | t-series M112 test; m04 (Moonraker e-stop) |
| C8 | Idle timeout / print-end cooldown | Leave heated and idle; finish a short print | Heaters off after idle_timeout and after PRINT_END | Heater stays on | sim prints (pg05/t14) |
| C9 | Progress watchdog | During a supervised print, a deliberate stall (pause the host stream, as in the sim) | Watchdog pauses and cools as designed | No reaction | t-series watchdog test, gk37 PASS; t26 passed at 0.25× functional speed |

## D. Load cell (CS1237) and probing, real-time (cold nozzle, bed clear)
| # | Item | Steps | Pass criterion | Abort if | Sim evidence |
|---|---|---|---|---|---|
| D1 | CS1237 health | `LOAD_CELL_DIAGNOSTIC` | **0 errors, 0 overflows** in real time (strict check stays strict) | Any overflow/error: check wiring/grounding; never loosen the check | Sim: strict model aborted on host latency in some long runs (pg03 first pass); host latency, not a firmware defect |
| D2 | Calibration | `G28 X Y` only, centre, `LOAD_CELL_CALIBRATE` with a kitchen scale, `ACCEPT`, `SAVE_CONFIG` (counts_per_gram ships empty) | `LOAD_CELL_READ` about 0 g idle, rises with a finger press | Readings drift or invert | static: cs1237 PB3/PB4, 1280 sps, gain 128, trigger 75 g, safety 2000 g |
| D3 | **Physical nozzle wipe before first bed contact** | Watch the first `G28`: the wipe at the rear chute (X 95-115, Y 287.5) must happen BEFORE the nozzle first touches the bed | Wipe passes complete before first contact; brush actually cleans; nozzle never reaches the bed dirty | Contact before wipe | Sim: first-contact-after->=4-wipe-passes check in t14/vp suite |
| D4 | First Z home | Hand on the switch; centre probe | Single clean trigger at the centre, force well below 2000 g | Nozzle presses on without triggering | gk/pg runs |
| D5 | Probe accuracy | `CAL_PROBE_ACCURACY` | Range under about 0.02 mm | Range > 0.05 mm | sim only |
| D6 | Z-tilt + mesh | `Z_TILT_ADJUST`, `CAL_BED_MESH` | Converges within the configured retries; MESH SANITY range below 1.50 mm limit; mesh looks physically plausible | Z-tilt not converging, sanity refusal | ml01-ml03 PASS, gk34 PASS (sim mesh range 0.056 mm) |
| D7 | First layer | `CAL_FIRST_LAYER MATERIAL=PLA` or print `virt02_first_layer_cal.gcode` (synthetic) | Even first layer on all 5 pads; adjust z-offset with SAVE_ZOFFSET | Nozzle drags or prints in air | See vp02 in the release audit |

## E. Motion and position safety
| # | Item | Steps | Pass criterion | Sim evidence |
|---|---|---|---|---|
| E1 | Homing / unhomed refusals | Cold, bed clear: try `G1 X100`, `CLEAN_NOZZLE`, `BED_MESH_CALIBRATE` before homing | All refused with the documented message | gk38 PASS |
| E2 | **FAKE_HOME_Z_MAX on the printer** (calibration only) | With rev9 installed, use the calibration procedure to lower the bed fully by hand and clear the nozzle. Run `FAKE_HOME_Z_MAX CONFIRM=1`, then check toolhead `homed_axes` (Mainsail/Fluidd, or `GET /printer/objects/query?toolhead=homed_axes`) and try `G1 X100` | Only `z` homed; the XY move is refused until `G28 X Y` | rev9 `rv15` passed at strict 1.0× |
| E3 | Travel clearance | PAUSE / CANCEL / PRINT_END during a supervised print | At least about 10 mm lift before XY travel; no scraping | gk31 PASS (sim min XY-travel gap 9.9 mm) |
| E4 | Skipped steps / belt slip | Not detectable without encoders (POSITION_SAFETY). Visual check of belts and pulleys | Belts tensioned, pulleys tight | n/a |

## F. Power-loss recovery (PLR), real mains pull, supervised
| # | Item | Steps | Pass criterion | Abort if | Sim evidence |
|---|---|---|---|---|---|
| F1 | Cut right after PRINT_START | Pull mains after PRINT_START done, power back | Resume offered or refused per the guard; no motion before homing | Any motion before homing/confirmation | pg03 rerun passed at strict 1.0× |
| F2 | Cut mid-print, then resume | Pull mains at several layers (low and tall prints); power back; confirm the screen asks; check the part; `PLR_RESUME CONFIRM=1` | Nothing moves before confirming; lift and X/Y homing clear the part; the load-cell tap lands on a free bed spot well away from the part; the measured Z correction is small; printing continues on the interrupted layer with no gap or crash | Crash into the part; tap on or near the part; XY travel at low Z; visible layer shift or gap | rs01-rs04, lp01 (sim only) |
| F3 | Cut after completion / after cancel | Pull mains after PRINT_END or CANCEL_PRINT | "PLR: no interrupted print recorded", nothing moves | Any resume attempt | pg04 PASS, pg05 PASS |
| F4 | File changed between cut and resume | Re-upload a different file with the same name | Resume refused (fingerprint mismatch) | Resume proceeds | pg01 tamper case passed |
| F5 | Cut during heat-up | Pull mains during early PRINT_START, then power back on and attempt guarded resume | Resume refused with heaters and motion off | Heat or motion before refusal | pg02 passed |
| F6 | Position check after resume | Measure the layer seam on the printed part | No visible Z shift beyond one layer | Shift > 0.4 mm | sim only |

## G. Touchscreen (HelixScreen 1.0.11) - untestable offline
(no qemu-system-aarch64/VM offline, no `/dev/fb0` under user-mode qemu, sudo forbidden; static contract: notes/P8-TOUCHSCREEN-CONTRACT.md, 108 checks)
| # | Item | Pass criterion |
|---|---|---|
| G1 | Boot | Straight to the Q2 profile (no wizard); connects to 127.0.0.1:7125 without an API key |
| G2 | Live `/dev/fb0` rendering | Screen draws, no tearing; dim 600 s / sleep 1200 s |
| G3 | **Touch calibration** (Goodix 480x272) | Taps land where touched at all 4 corners and centre; calibration ships unset/auto |
| G4 | Home widgets | Printer image, print status, temperatures, LED, fan stack, filament, macros, bed temperature all live |
| G5 | Macros panel | CLEAN_NOZZLE FORCE=1, CAL_BED_MESH, LOAD/UNLOAD_FILAMENT, PRESET_COOLDOWN work; AI_GUARDIAN_OFF/ON/STATUS/SET/REPAIR_CONFIRM forms; output in the console |
| G6 | Settings persistence | A changed setting survives a reboot |
| G7 | Re-run wizard | Auto-detect picks "Qidi Q2" |
| G8 | Known 1.0.11 gaps | No macro folders, no AI page, update pop-up, no 3D preview on RK3308: accepted or not |

## H. Filament, Spoolman, AI Guardian (optional)
| # | Item | Pass criterion | Sim evidence |
|---|---|---|---|
| H1 | Runout sensor | Pulling filament mid-print pauses with the runout prompt | gx05 passed at strict 1.0× |
| H2 | Spoolman usage | Active spool weight drops by the expected grams after a print (endpoint from A3) | m06 PASS against the stand-in only |
| H3 | AI Guardian | Only after everything above; off switch (`AI_GUARDIAN_OFF`, `lithion-ai panic`) works; cloud stays off unless the owner configures it | AI suite 9/9 in sim |

## I. Unattended readiness (only after A-H)
- Repeated pause/resume/cancel, a runout, a real power-cut test and a multi-hour print, all ending in a safe state (UNATTENDED_READINESS.md items 1-7). Until then: **not ready for unattended use**.
