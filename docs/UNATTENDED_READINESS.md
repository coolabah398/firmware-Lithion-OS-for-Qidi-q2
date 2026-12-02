# Lithion OS for the QIDI Q2: unattended-printing readiness

**Honest verdict (25 Nov 2026, Australia/Perth): not ready for unattended use.**

The simulator and the macros now cover a much wider set of fail-safe paths
than before. That is necessary, and it is not sufficient. Nothing here has
been run on the physical printer. Do not leave this machine printing alone
until the bring-up checklist in `BRINGUP_CHECKLIST.md` has been completed
on the real printer, with you present, and the hardware-only items below have
been proven on *this* machine.

Firmware safety thresholds (verify_heater, max temps, load-cell force limit,
heater-guard margins) were not loosened to get a pass.

## What the software will try to do if something goes wrong

Each of these is designed to end with heaters off (or heading off), motion
stopped or parked, and a clear message. Paths marked "sim" have a simulated
test. Paths marked "needs printer" cannot be fully trusted until they are
repeated on the real machine.

| Event | What should happen | Evidence |
|---|---|---|
| Bed heater disconnected / open thermistor / stuck-on SSR | Klipper shuts down; heater pins off | sim t05, t06, t07 |
| Nozzle thermocouple open / heater lost at temperature | Shutdown; heater pins off | sim t08, t09 |
| Heater guard: heats while commanded off, or overshoot | Shutdown (module `q2_heater_guard`) | sim t21, t22 |
| Chamber thermistor open | Shutdown | sim t23 |
| Target above the current bed cap (110 C until the thermistor is confirmed, then 115 C; hard max 125 C) | Command is refused or capped; PRINT_START uses the same cap | sim t04, t18 |
| Load cell unplugged / force safety limit | Z homing refused or shutdown | sim t12; real counts_per_gram is unset until calibration |
| MCU / toolhead link lost, or host frozen | Shutdown; mainboard heaters off | sim t10, t11, t26 |
| Emergency stop (M112 / API) | Immediate shutdown; motion stops; heaters off | sim t13, t24, m04 |
| Filament runout | Print pauses and parks; RESUME refused until filament is back | sim t15, t19, t20 |
| Pause / resume / cancel, including cancel while paused and double pause | Park at a safe Z, remember fan and temps, cancel turns heaters off | sim t15, t20, t32 |
| Resume with no filament, or after axes are no longer homed | Refused, with a message; print stays paused | sim t15, t32 |
| Power loss (host + both MCUs killed) | No motion or heat on restart; the screen asks; `PLR_RESUME CONFIRM=1` re-measures Z with the load cell on a free bed spot before continuing; any doubt refuses | sim lp01-lp04, rs01-rs04. Real hold-up time and real load-cell behaviour on the part-free spot are unknown |
| Idle timeout (30 min; also applies while paused) | Idle: heaters and motors off. Paused: heaters off, motors stay on so the position is kept | sim t24, t20 |
| Print end | Retract, park, heaters and part fan off, mesh cleared | sim t14, t30, t31 |
| Nozzle clean, homing, bed mesh | Refused if unhomed; Z lifted to at least 10 mm and M400 before XY travel | sim t02, t03, t27, t28, t31 |
| Probed mesh range above 1.5 mm | PRINT_START / CAL_BED_MESH abort | sim t34 |
| Print file not advancing for 6 minutes (2 x 180 s) after PRINT_START | Pause with a "NO PROGRESS" message; heaters follow pause rules | sim t32 (shortened interval) |
| AI Guardian on, including repair mode, when a heater fault occurs | Firmware still shuts down and reports the fault; AI repairs cannot clear it | sim a04, a10. AI stays off until the base system is proven on the printer |

A stuck-on SSR or MOSFET cannot be opened by software. The R3men 150 C
switch *cycles*, it does not latch. Keep a mains switch you can reach.

There is no reliable extrusion-stall sensor on this printer (the CS1237 is
the nozzle probe, not a motion detector in the melt path). The progress
watchdog is a file-position check only.

## What cannot be proven without the real printer

One line each, because a pass in the simulator does not mean this printer
will behave the same way:

- **Load-cell timing, noise and trigger feel** — the plant is a model; real CS1237 frames, overflows and first-Z-home force need this printer's calibration (`LOAD_CELL_CALIBRATION.md`).
- **Heater and PID behaviour** — stock PID values, 800 W graphite mass, overshoot and `verify_heater` gain times must be checked on this bed and hotend.
- **R3men thermistor type and the 150 C thermal switch** — compare a contact thermometer; the switch cannot be tested safely in software.
- **Real toolhead UART / THR link** — the sim uses Linux-process MCUs, not the GD32 UART.
- **Power-loss hold-up time** — how long the host keeps writing the PLR record after mains are pulled is unknown; the sim only SIGKILLs processes.
- **Filament runout switch wiring and debounce** — the plant toggles a pin; the real lever and PTFE path are untested.
- **Wipe actually cleaning the nozzle, and brush wear** — coordinates came from stock QIDI macros.
- **First-layer height and bed mesh on the real surface** — 1.5 mm mesh-range abort is a crash/sanity cap, not a quality guarantee.
- **Idle-timeout and pause-hold timings in a real room** — confirmed only as macro logic in the sim.
- **Camera, timelapse, Goodix panel, Wi-Fi in service, and AI load on the RK3308** — not exercised on this printer. Leave AI Guardian off until the base system is proven.
- **HelixScreen 1.0.11 limits** — no macro folders, no native AI page, a one-tap "Ignore" update pop-up, no 3D preview on the RK3308.

See also `KNOWN_LIMITATIONS.md` and `BRINGUP_CHECKLIST.md`.

## What "ready for unattended" would require later

A later pass, only after you have approved flashing and a supervised
bring-up, would need all of the following on this printer, with you present
for the first of each:

1. Security clean-up, verified eMMC backup still kept, firmware flashed at the documented offsets (mainboard `0x08008000`, toolhead `0x08008000`), both MCUs connected, no protocol error.
2. R3men earth, thermistor agreement, PID, and a supervised 110 C overshoot check.
3. Load-cell diagnostic with 0 errors / 0 overflows, calibration, first G28 with a hand on the switch.
4. Probe accuracy, mesh, and a first-layer print that actually sticks and does not crash.
5. Repeated pause / resume / cancel, a runout, and a *real* power-cut PLR test (mains pull), each ending in a safe state.
6. A multi-hour print that finishes, with idle timeout and print-end cooldown confirmed.
7. Only then consider AI Guardian, still not as a substitute for the firmware fail-safes.

Until that list is done, the honest description is: **supervised bring-up only**.

## Position safety (added 25 Nov 2026)
- The printer keeps its motors on during every pause, including the 30-minute
  pause timeout. "Motors off" in a pause releases only X/Y, so Z stays known.
- RESUME refuses if the position was lost, then re-homes X/Y automatically at
  the park height (no bed contact) and waits for a second RESUME (configurable).
- Z homing, probing, mesh and levelling are refused while paused or while a
  power-loss record is active, so the nozzle is never pushed into a print.
- Power cut during a pause: resume starts from the parked height that was reached and still re-measures Z before printing.
- Not covered and not detectable: skipped steps or belt slip mid-print (no
  encoders). For unattended use a camera check is still recommended.
Details and tests: POSITION_SAFETY.md (t35-t38).
