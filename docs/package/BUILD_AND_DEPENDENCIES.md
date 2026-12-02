# Build and dependency notes - lithion-os-rev9-handoff-validation
> Lithion OS documentation. Firmware builds are NOT included. Flashing is out of scope without the owner's explicit approval.

## Host software tested in the simulator (offline)
- Klipper tree: Q2-patched source based on 9c1ae230 (sim-candidate/klipper, extras: q2_heater_guard, q2_mesh_guard, q2_plr_mesh, q2_plr_guard)
- Moonraker: simulator checkout b559b9a81161 (integration-prep/moonraker), Python 3.14 on the simulator host; printer-compatible 3.9 in ARM64 user mode
- Simulator: Linux-process MCU builds (`independent-test/linux-out/klipper.elf`), plant model (`rig/q2rig.py`), CS1237 strict model, time dilation `q2timescale.so` (DILATED-FUNCTIONAL evidence class)
- HelixScreen 1.0.11 aarch64 (not executed offline; static contract only)

## Python dependencies
See the matching upstream Klipper and Moonraker requirement files. HelixScreen runtime also requires the libraries documented in SCREEN_SETUP.md.

## Verifying the configuration
- The config package ships the exact rev9 candidate. From its package root run `cd files && sha256sum -c ../SHA256SUMS` before making a device-specific copy.

## Firmware
- Experimental development firmware builds stay out of every package. MCU firmware needs its own review, a backup and explicit approval.
