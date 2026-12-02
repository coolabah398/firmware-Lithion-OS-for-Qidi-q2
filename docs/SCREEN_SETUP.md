# Screen setup on Lithion OS: zero-config connection, Wi-Fi, previews

## In short

On the Q2, HelixScreen, Klipper and Moonraker all run on the same small board.
Lithion OS installs a **ready-made HelixScreen settings file**. On first boot the
screen therefore:

- connects to Moonraker at `127.0.0.1:7125` by itself, with nothing to type;
- does **not** show the setup wizard at all. That means no language, Wi-Fi,
  printer-type, fan or sensor questions;
- knows the printer is a **QIDI Q2 (Lithion OS)**, with the part, hotend and chamber
  fans, the runout sensor, the bed and nozzle heaters and the case light already mapped;
- shows a **Macros** tile on the home screen. One tap opens the list of
  Advanced Calibration (`CAL_*`) tools and the other macros.

This was checked in the arm64 VM, from a fresh install with no earlier HelixScreen
settings. The screen came straight up on the home page, connected and showing live
temperatures (screenshots `Lithion OS/vm/screens-p5/`).

## Files that do this (in `Lithion OS/helixscreen/`)

| File | Install to | Purpose |
|---|---|---|
| `settings.json` | `<helixscreen>/config/settings.json`, before the first start | Sets `wizard_completed: true`, `moonraker_host: 127.0.0.1`, `moonraker_port: 7125`, the Q2 preset, the fan/heater/sensor/LED mapping, the home widgets (Macros tile) and the 2D G-code renderer. |
| `lithion-q2.json` | `<helixscreen>/config/printer_database.d/` | If the wizard is ever run again (Settings > re-run wizard), auto-detect picks **Qidi Q2** instead of "Qidi X-Plus 3". It does this by matching the Lithion OS-only `_QD_SETTINGS` macro (99%) and the load-cell probe. |

Moonraker side: `moonraker.conf` (Lithion OS) already trusts `127.0.0.0/8` and `::1`, so the
local screen needs no API key.

Why there was a wizard problem before: the stock HelixScreen database scores the
Q2 and the X-Plus 3 almost the same (both are QIDI, CoreXY, with a chamber and about
280 mm). The X-Plus 3's build-volume rule won the tie. Picking the Q2 by hand then
applied QIDI's Q2 preset. That preset assumes a QIDI Box/MMU: its runout role sits
on a sensor (`extruder_sensor`) that Lithion OS does not have. The preseeded file maps the
runout role to Lithion OS's real `filament_switch_sensor`.

## Wi-Fi: it will not ask

What the printer uses today (checked read-only over SSH on 24 Nov 2026):

- Wi-Fi is run by **wpa_supplicant** with `/etc/wpa_supplicant/wpa_supplicant-wlan0.conf`.
  dhcpcd starts it; NetworkManager is installed but disabled.
  `wlan0` has <printer-ip>/<prefix>, and Ethernet is unplugged.
- `/etc/NetworkManager/system-connections/MAKERBASE3D.nmconnection` is a leftover
  from the factory (Jan 2024). It is not used.
- A copy of the live Wi-Fi file is kept on the laptop at
  `Lithion OS/printer-readonly/wifi-PRIVATE/wpa_supplicant-wlan0.conf` (folder mode 700, file
  mode 600). Its contents were never displayed or logged.
- **Security note:** on the printer this file is mode **644**, so every user account
  can read the Wi-Fi password, which is stored as plain text. Recommendation (not
  done, because it changes the printer): `sudo chmod 600` it, or switch to a
  hashed `psk=` made with `wpa_passphrase`.

How Lithion OS keeps it:

1. **If Lithion OS is installed on the existing system (the planned route):** the Wi-Fi file
   and services are not touched, so the connection simply stays. HelixScreen never
   shows the Wi-Fi step, because the wizard is pre-completed.
2. **If a fresh OS image is ever flashed:** before the first boot, copy the saved
   file to `/etc/wpa_supplicant/wpa_supplicant-wlan0.conf`, set it to
   `root:root 600`, and use the same dhcpcd + wpa_supplicant arrangement.
3. HelixScreen 1.0.11 has a **wpa_supplicant backend**. It talks to the running
   wpa_supplicant through its control socket (`ctrl_interface`, already set in the
   file). It can also use NetworkManager. So Settings > Network shows the existing
   connection and can change it later. If the screen runs as a non-root user, that
   user must be in the group named in `ctrl_interface`, or the Network page cannot
   read the status. Printing is not affected either way.

What the VM could not prove: the VM has no Wi-Fi hardware; it uses virtio Ethernet.
So "keeps the Wi-Fi" is based on the setup above, not on a test. Check it on the
printer: after installing Lithion OS, the screen should show the home page and Moonraker
should still answer at <printer-ip>.

## Updates pop-up

HelixScreen 1.0.11 checks GitHub for new versions. In the VM it showed a
"New Version Available (v1.1.0)" box once. Tap **Ignore**. Nothing installs unless
you tap Install. 1.0.11 has no setting that turns the check off.

## File previews, thumbnails and progress at 480x272

What HelixScreen 1.0.11 does (checked in its binary and in the VM):

- **Thumbnails:** it reads the slicer's embedded PNG thumbnails through Moonraker's
  file metadata. It picks the size closest to the space available: small for
  the file list, larger for the detail and print-status pages. Moonraker makes a
  32x32 one itself if the file has none.
- **Detail page preview:** a G-code viewer with 3D (OpenGL) or 2D-layer modes, or
  "Thumbnail Only". The RK3308 has no GPU, so 3D falls back to the 2D layer view (the
  log says "GL renderer is software"). Lithion OS presets `gcode_render_mode: 2` (2D layers).
  On big files, if the board feels slow, switch to Thumbnail Only
  (Settings > Display). For a detailed 3D look, use **Fluidd's G-code viewer** on a
  PC or phone.
- **While printing:** the status page shows the thumbnail, %, elapsed time, ETA (from
  the slicer's estimate plus live progress), filament used, and the layer as
  "N / total". The layer comes from `SET_PRINT_STATS_INFO`.

Slicer settings (OrcaSlicer / QIDI Studio):

- **G-code thumbnails:** `32x32/PNG, 160x160/PNG, 300x300/PNG`. 32 is for lists, 160
  fits the 480x272 detail and status panes, and 300 is for Fluidd/Mainsail. Keep PNG
  format (QOI/JPG also work in Moonraker, but PNG is safest).
- **Layer progress (Machine G-code):**
  - Machine start G-code, after `PRINT_START ...`: `SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]`
  - Layer change G-code: `SET_PRINT_STATS_INFO CURRENT_LAYER={layer_num + 1}`
- Leave "estimated printing time" and "filament used" comments switched on (the
  default). Moonraker reads them for ETA, length and weight.
- Use `PRINT_START BED=[bed_temperature_initial_layer_single] HOTEND=[nozzle_temperature_initial_layer] CHAMBER=[chamber_temperature]`
  (see PRINT_START docs).

Tested: `q2_thumb_test.gcode`, made in OrcaSlicer format with 32/160/300 thumbnails,
an estimate, filament length and weight, and 20 layers. Moonraker parsed every field
(test m05). The VM screenshots show the file list with the thumbnail, the detail page
and the print-status page with layer, ETA and filament (see STATUS-update-5).
