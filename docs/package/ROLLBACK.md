# Rollback from lithion-os-rev9-handoff-validation to the previous setup
> Lithion OS documentation. Run by the owner with the printer idle and heaters off.

1. `sudo systemctl stop klipper moonraker`
2. Restore the files saved in BACKUP.md: `printer.cfg`, `moonraker.conf`, `saved_variables.cfg`, `klippy/extras/q2_*.py`, and the HelixScreen config.
3. Delete any `q2_*.py` extras that this package added and the backup didn't have: `q2_heater_guard.py`, `q2_mesh_guard.py`, `q2_plr_mesh.py`, and `q2_plr_guard.py`.
4. If AI Guardian was installed, run `ai-guardian/uninstall.sh` first (AI_GUARDIAN_REMOVAL.md).
5. Start the services, check "Klipper state: Ready", then home and check z-offset before printing.
6. Check the restored files against BACKUP-SHA256SUMS.
