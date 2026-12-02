# Lithion OS for the QIDI Q2: first bring-up checklist

Plain English, in order. **Nothing here has been done on the physical printer.**
Do not flash, install config, move, or heat the printer until you give a
separate, explicit approval for that step.

Keep the laptop's verified eMMC backup. Do not delete v4 files or earlier
backups. Keep at least 5 GB free on the laptop (it had 8.9 GB when this was
written; the eMMC image is 8.9 GB compressed).

## 0. Before anything else

- You are at the printer, with a mains switch you can reach quickly.
- The R3men bed earth wire is connected to the frame.
- AI Guardian stays **off** until the base system has been proven.
- The stock QIDI bootloaders stay in place. Lithion OS does not replace them.

## 1. Security clean-up (recommended before the machine is on a network you care about)

Scripts are in `Lithion OS/scripts/`. They contain no passwords, PSKs or keys.
They do **nothing** until you pass
`--i-understand-this-changes-the-printer` and, for actual changes, `--apply`.

On the printer, after you have approved SSH:

1. Copy the scripts over, then run the read-only check (safe to run any time):

   `sh preflight-printer-readonly.sh`

   It reports disk space, the Wi-Fi file's *mode and owner only* (never the
   PSK), SSH host-key *fingerprints*, and `authorized_keys` *comments and key
   types* (never the key itself). Look for a stock comment `qidi-q2-android`.

2. If you want the changes made, still with your approval, one action at a time:

   - Fix the world-readable Wi-Fi file:
     `sh printer-security-cleanup.sh --i-understand-this-changes-the-printer --chmod-wifi --apply`
   - Comment out (does not delete) the `qidi-q2-android` authorized_keys line:
     `sh printer-security-cleanup.sh --i-understand-this-changes-the-printer --disable-qidi-android-key --apply`
   - Change the login password (`passwd` will prompt; nothing is stored in the script):
     `sh printer-security-cleanup.sh --i-understand-this-changes-the-printer --passwd --apply`
   - Only if you want a new SSH host key (every computer that has connected must
     accept a new fingerprint):
     `sh printer-security-cleanup.sh --i-understand-this-changes-the-printer --regen-host-keys --apply`

3. Laptop shell history: if you ever typed the printer password in a local
   terminal, clear those lines yourself (`history -c` / edit `~/.bash_history`).
   Do not copy a history file that contains a password into a backup.

## 2. Rollback: the verified eMMC backup

Kept on the laptop, untouched:

- File: `<your backup folder>/emmc-backup/q2-emmc-full-20261124-1619.img.gz`
- Compressed size: about 8.9 GB. SHA-256:
  `550d09882ed7690b8dc9f57cbb194b478aa300d1c50d6e1eb8658fd5ecae44de`
- Uncompressed size (verified): 31,289,507,840 bytes. SHA-256:
  `dde717c024a00ec24204d3e744ee712afb00769fa6cef827cde1992fe094da23`
- `gzip -t` passed on 24 Nov 2026 (Australia/Perth).

**Do not decompress this image on the laptop.** The expanded image is about
29 GB. The laptop does not have enough free space to do that and stay above
the 5 GB floor.

Restoring this image overwrites the whole printer eMMC (including the running
system). That is a last-resort recovery. Do it only with a separate explicit
approval, from an external boot environment, after re-checking the SHA-256,
and never onto the wrong disk. This checklist does not include a ready-to-run
restore command for that reason.

Also keep a copy of `~/printer_data/config` before any config or update work.

## 3. Firmware and OS install (only with a separate explicit approval)

This has **not** been run. If you later approve flashing:

- Leave both QIDI / Katapult bootloaders in place.
- Application offsets that were documented and used for the Q2 Katapult
  layouts in the existing runbook (`KLIPPER_UPDATE_AND_FLASH.md` in the Q2 mainline tree):
  - **Mainboard: `0x08008000` (32 KiB)**
  - **Toolhead: `0x08008000` (32 KiB)**
- Both boards use `0x08008000`. The toolhead address was proven from the QIDI
  firmware and matches `fw/th.config`. Earlier drafts wrongly said the
  toolhead uses `0x08002000` (8 KiB); corrected 26 Nov 2026.
  **WARNING:** the older Q2 mainline runbook still has the wrong toolhead
  value: `flash_th.sh` (EXPECTED_APPLICATION_OFFSET=0x08002000),
  `update_q2_klipper.sh` (builds the toolhead at 0x8002000), its README,
  `KLIPPER_UPDATE_AND_FLASH.md` and `KNOWN_GOOD_MATRIX.md`. Do not use those
  wrappers as they are; build the toolhead with `fw/th.config` (0x8008000). Flashing an image built
  for the wrong offset can leave that board unbootable. Confirm the *installed*
  bootloader offsets before any flash. If they do not match, stop and rebuild
  for the layout you actually have.
- Flash the **toolhead first**, then the **mainboard**. Use the wrappers in
  the Q2 mainline runbook (`flash_th.sh` then `flash_main.sh`) only when the
  offsets match. `--dry-run` inspects paths without flashing.
- After flash, start Klipper and confirm both MCUs connect and there is no
  "MCU protocol error" **before any homing or heating**.

## 4. R3men bed: thermistor and PID (printer on, no printing yet)

See `R3MEN_BED_SAFETY.md`. Until you confirm the thermistor, bed targets
are capped at 110 C (hard shutdown 125 C).

1. Confirm earth continuity between the bed plate and the frame.
2. Heat to about 60 C, then about 100 C. Compare the Klipper bed reading with
   a contact (or careful IR) thermometer at the centre of the plate.
   - If they agree within about ±3 C, you may later set
     `variable_bed_thermistor_confirmed: True` (115 C cap).
   - If they do not, do not raise the cap. Ask R3men for the NTC type.
3. Run `PID_CALIBRATE HEATER=heater_bed TARGET=80`, then `SAVE_CONFIG`.
4. Heat to 110 C and watch overshoot. It must stay below 125 C.
5. A stuck-on SSR cannot be switched off by software. The 150 C switch on the
   bed *cycles*, it does not latch. Stay supervised; keep a mains switch at hand.

## 5. Load cell (cold nozzle, bed clear)

See `LOAD_CELL_CALIBRATION.md`. Z homing is refused until this is done.

1. `LOAD_CELL_DIAGNOSTIC` — on real hardware you want **0 errors, 0 overflows**.
   (Overflows seen in the *simulator* were a scheduling artifact, not a reason
   to loosen the real firmware.)
2. `G28 X Y` only. Move to the bed centre. Do not home Z yet.
3. `LOAD_CELL_CALIBRATE` with a kitchen scale, then `ACCEPT` and `SAVE_CONFIG`.
4. `LOAD_CELL_READ` should be about 0 g idle, and should increase when the
   nozzle is pushed up.
5. First `G28` (wipe, then centre probe): stand there with a hand on the
   power switch.

## 6. First motion, mesh, and first layer (you present)

1. `CAL_PROBE_ACCURACY` — range should be under about 0.02 mm.
2. `CAL_BED_MESH`.
3. `CAL_FIRST_LAYER MATERIAL=PLA` (or your material). Nudge with
   `Z_OFFSET_ADJUST` if needed, then `SAVE_ZOFFSET`.
4. Check that the rear-chute wipe at X 95–115, Y 287.5 actually cleans the
   nozzle. Adjust only after you have watched it.

## 7. After the base system is proven

- Camera / timelapse in HelixScreen, Wi-Fi as already configured, and AI
  Guardian on the RK3308 are all still untested on this printer.
- Leave AI Guardian off until then. Emergency off without the screen:
  `lithion-ai off` or `lithion-ai panic` over SSH.
- For Moonraker updates, see `UPDATES.md`. Auto-refresh is off.

## What this checklist will not do

- It will not flash, restore the eMMC, or change the printer by itself.
- HelixScreen 1.0.11 still has no macro folders, no native AI toggle page,
  a one-tap "Ignore" update pop-up, and no 3D preview on the RK3308.
  Those need a later HelixScreen version or a different UI.
