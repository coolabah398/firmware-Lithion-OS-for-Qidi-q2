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

## Model pictures for every print file (optional)

QIDI Studio and most slicers embed a small picture of the model in each G-code file, and the touchscreen shows it in
the file list. Files without one (other slicers, or the slicer's thumbnail setting switched off) only show a plain
icon. `thumbnails/install-lithion-thumbs.sh` installs a small service that draws the model from the file's own
printing moves (a 3D-style view in the Lithion OS colours) and adds it to the top of the file as comment lines -
exactly how slicers store their pictures, so the screen and the web interface show it.

- Printing instructions are never changed; only comment lines are added at the top.
- Files that already have a picture, the file that is printing or paused, and a file named in a power-loss record
  are never touched. A file that was just uploaded is handled about a minute later.
- Runs at the lowest priority. A large 14-hour file takes about 10-20 s on the Q2.
- `./install-lithion-thumbs.sh --restore` removes the service; `--restore --strip` also removes every picture the
  tool added, giving back the original files byte for byte.
