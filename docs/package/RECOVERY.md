# Recovery - when the printer won't come up after installing lithion-os-rev9-handoff-validation
> Lithion OS documentation. Ordered from least invasive to most. Stop and ask before anything that writes to MCU flash.

1. **Config error at start:** read the first error in `klippy.log`. Fix it or put back the backed-up `printer.cfg` (ROLLBACK.md).
2. **MCU won't connect / "mcu shutdown":** power-cycle. Check the serial paths in `[mcu]` / `[mcu THR]` match `ls /dev/serial/by-id/`. Don't reflash as a first step.
3. **Load-cell probe errors (CS1237 overflow / "reported errors"):** don't raise or relax any limit. Check wiring and grounding, then do LOAD_CELL_CALIBRATION.md.
4. **Heater faults (verify_heater, q2_heater_guard):** leave the heater off. Check the thermistor reading at room temperature and the heater wiring. The protections are deliberate; never disable them.
5. **Power-loss recovery refuses to resume:** read the reported reason. If the part or recovery path is unsafe, discard the recovery, remove the part when safe, then start a new print.
6. **HelixScreen blank or stuck on the wizard:** check that Moonraker answers on 127.0.0.1:7125. Put back `settings.json` from the package.
7. **Still stuck:** do a full ROLLBACK.md. Reflashing MCUs or the eMMC needs the owner's explicit approval and the stock bootloaders kept in place (KNOWN_LIMITATIONS.md).
