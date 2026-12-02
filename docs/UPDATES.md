# Updates on Lithion OS (Moonraker update_manager)

Updates are **configured but never automatic**. `enable_auto_refresh: False` is set,
so nothing changes until you press Update in Fluidd. Nothing was updated during
this work (offline only).

| Entry | Source | Notes |
|---|---|---|
| `klipper` | git, `~/klipper` | Lithion OS needs Klipper **with the Q2 patches** (CS1237 load cell, GD32 USB start-up, SPI2, MCU temperature). Moonraker refuses to update a repo that has uncommitted local changes, and would show it as "dirty". To make the patches survive updates, keep them as **commits on your own branch or fork**, for example `q2-lithion`, then point `origin`/`primary_branch` there. To update, rebase that branch onto new mainline on a PC, rebuild both MCU firmwares if the Klipper protocol changed (Klipper will say "MCU protocol error" if they no longer match), then press Update. The firmware flashing rules in the hardware plan still apply. |
| `helixscreen` | GitHub release (web type) | It also checks for releases itself (pop-up). Updating keeps `config/settings.json`. |
| `timelapse` | git, moonraker-timelapse | Unchanged from stock. |
| `lithion-q2-config` | git, your config repo | Placeholder URL: fill it in if you keep your printer.cfg/macros in git. |

Before any update: run a backup (copy `~/printer_data/config`). The eMMC image
backup on the laptop is the full fallback.

AI Guardian's install script now adds the `moonraker/components/ai_guardian.py`
symlink to Moonraker's `.git/info/exclude`, so update_manager should not show
the moonraker repo as "dirty" only because the add-on is present.
