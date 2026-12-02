# Backup before installing lithion-os-rev9-handoff-validation
> Lithion OS documentation. Run on the printer by the owner. Lithion OS never connects to the printer.

1. Copy all of `~/printer_data/config/` off the printer, including `printer.cfg`, `moonraker.conf`, `saved_variables.cfg` and any `printer-*.cfg` SAVE_CONFIG backups.
2. Copy `~/klipper/klippy/extras/` (or at least every `q2_*.py`) and note the Klipper git commit (`git -C ~/klipper rev-parse HEAD`).
3. Copy the HelixScreen `config/` folder (settings.json, printer_database.d/).
4. Copy the Moonraker database (`~/printer_data/database/`) if you want to keep print history and Spoolman links.
5. Write down the current `[load_cell_probe]` and z-offset values and the `[bed_mesh]` profiles.
6. Record sha256 for every copied file (from the backup root, run `find . -type f ! -name BACKUP-SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > BACKUP-SHA256SUMS`) and keep it with the backup.
Do not take full eMMC images or flash anything without explicit approval.
