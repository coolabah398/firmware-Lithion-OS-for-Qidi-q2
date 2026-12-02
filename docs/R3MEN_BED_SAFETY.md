# Lithion OS - R3men graphite heated bed: safety settings

## Specs (confirmed by the user, source r3men.com "Graphite heated bed for QIDI Q2")
- 800 W AC silicone heater, ~120 V or ~230 V. The stock Q2 bed was ~240 W at 24 V DC.
- Switched by the included OMRON SSR:
  - Control side: the printer's existing bed heater port (DC).
  - Load side: switches mains.
- Maximum operating temperature: **130 C**. The limit comes from the magnetic sheet; the heater itself can go hotter.
- Built-in **150 C self-resetting** thermal safety switch.
- 7 mm isostatic graphite, flatness <= 0.15 mm.
- **The ground wire must be connected to the frame.**
- **Thermistor type: NOT stated.** The stock MGB18-104F39050L32 curve is assumed. **UNCONFIRMED.**

## Lithion OS settings and the reasoning behind them

| Setting | Value | Why |
|---|---|---|
| `max_temp` (hard Klipper shutdown) | **125 C** | 5 C below the 130 C sheet limit, leaving room for PID overshoot above the target cap |
| Target cap (M140, M190, **SET_HEATER_TEMPERATURE**) | **110 C** while the thermistor is unconfirmed; **115 C** after `bed_thermistor_confirmed: True` | Protects the magnetic sheet. Also covers UIs that use SET_HEATER_TEMPERATURE instead of M140 |
| `pwm_cycle_time` | **0.3 s** (Klipper maximum for heaters; 0.5 s was rejected by Klipper in the simulator) | A zero-cross SSR on mains switches in half-cycles. At 0.1 s that gives only ~10 power steps; at 0.3 s about 30, with fewer switching events |
| `verify_heater` | max_error 120, check_gain_time 60, hysteresis 5, heating_gain 2 | 800 W into ~1 kJ/K heats at ~0.5-0.8 C/s, so a healthy bed gains 2 C in a few seconds. A dead SSR, open heater or loose thermistor is caught within about 60 s |
| PID | stock values (Kp 71.231 / Ki 1.218 / Kd 1041.758) | These were tuned for the old 24 V bed. **`PID_CALIBRATE HEATER=heater_bed TARGET=80` is REQUIRED on the printer before printing**, then SAVE_CONFIG |

## Fault coverage
- **Heater open or SSR dead:** verify_heater shuts down. Tested in simulation (t05).
- **Thermistor open or short:** ADC range check shuts down. Tested in simulation (t06).
- **SSR fails ON (welded):**
  - Klipper shuts down at 125 C but cannot switch mains off.
  - The bed's **150 C self-resetting switch** then limits the temperature. Simulated in t07 with the switch modelled as opening at 150 C and closing at 130 C.
  - Because it is **self-resetting, it cycles rather than latching**. The bed keeps cycling between roughly 130 and 150 C until mains is switched off.
  - Above 130 C the magnetic sheet can be damaged.
  - Recommendation: run supervised; have a mains switch within reach; optionally add a latching thermal fuse or a relay that Klipper can open.
- **Earth:** must be connected before the first power-on (mains on the bed).

## To confirm at the printer
1. Thermistor:
   - Compare the bed reading with a contact or IR thermometer on the plate centre at ~60 C and ~100 C.
   - If they agree within ±3 C, set `variable_bed_thermistor_confirmed: True`.
   - If not, ask R3men for the NTC type (e.g. 100K B3950) and change `sensor_type`.
2. Run PID_CALIBRATE at 80 C, then a heat test to 110 C while watching for overshoot. Overshoot must stay below max_temp 125.
3. Check the earth wire continuity between the bed plate and the frame.
