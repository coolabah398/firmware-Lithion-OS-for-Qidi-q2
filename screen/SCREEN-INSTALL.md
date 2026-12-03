# Lithion OS touchscreen look for the QIDI Q2

This package adds the **Lithion OS** theme, a new start-up splash, and a new printer image on the home screen in HelixScreen 1.0.11. HelixScreen keeps its own About credits. This package is untested on the real 480×272 touchscreen.

## Install

1. Use a file transfer app to copy the whole `lithion-os-screen` folder to the printer, including its subfolders.
2. Open a terminal on the printer, change into the copied folder, and run `./install-lithion-screen.sh`.
3. Restart the touchscreen with `sudo systemctl restart helixscreen`.

The installer defaults to `/opt/helixscreen` and `~/helixscreen/config`. If your paths differ, use `./install-lithion-screen.sh [HELIXSCREEN_DIR] [HELIXSCREEN_CONFIG_DIR]`, substituting your directories for the optional arguments.

## Undo

From the same folder, run `./install-lithion-screen.sh --restore` (pass the same custom directories again if you used them). It puts back every file the installer changed - the splash images, the theme and printer image files, and `settings.json` - exactly as they were, and removes files that did not exist before. Then restart with `sudo systemctl restart helixscreen`.

The installer refuses to run twice; restore first if you want to reinstall.
