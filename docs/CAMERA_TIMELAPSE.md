# Camera and timelapse on Lithion OS (Qidi Q2)

## What the printer has today

Checked read-only over SSH on 24 Nov 2026. Raw output is in
`Lithion OS/printer-readonly/camera-timelapse-readonly-2148.txt`.

- **Camera:** a built-in USB camera, "icSpring camera"
  (`/dev/v4l/by-id/usb-icSpring_icspring_camera_2409111632072-video-index0`, which is
  `/dev/video0`).
- **Streaming service:** **crowsnest** (enabled and running) starts **ustreamer**:
  `ustreamer --host 127.0.0.1 -p 8080 -m MJPEG --encoder=HW -r 640x480 -f 1`.
  ustreamer only listens on the board itself. **nginx** (Fluidd, port 80 and 10088)
  publishes it as `http://<printer-ip>/webcam/?action=stream` (live) and
  `/webcam/?action=snapshot` (still image).
  - Note: QIDI's launcher runs it at **1 frame per second** (`-f 1`), even though
    `crowsnest.conf` says `max_fps: 15`. That is why the live view looks jerky. It
    keeps CPU use low on the RK3308.
- **Moonraker webcam entry:** one entry called "qidi", stored in Moonraker's
  database (not in `moonraker.conf`). Settings: mjpegstreamer-adaptive, 4:3, 15 fps.
- **Timelapse:** set up and working. moonraker-timelapse is installed in
  `~/moonraker-timelapse`. `moonraker.conf` has `[timelapse]` with output in
  `~/printer_data/timelapse/` and frames in `/tmp/timelapse/printer`, and
  `printer.cfg` includes `timelapse.cfg`. ffmpeg is installed. There are already
  **158 MB of MP4s and JPGs** there (prints from 16 to 21 Nov). The macro default is
  `variable_enable: False`, but Moonraker's database has `timelapse.config.enabled = true`.

## How Lithion OS keeps it working

Lithion OS changes Klipper, the macros and the screen. **It does not touch the camera
stack**: crowsnest, ustreamer and nginx stay as they are.

1. `moonraker.conf` (Lithion OS) now carries the camera and timelapse settings itself,
   so they no longer depend on the old database:
   - `[webcam q2]`: stream `/webcam/?action=stream`, snapshot `/webcam/?action=snapshot`, 4:3.
   - `[timelapse]`: the same output and frame paths as stock.
   - `[update_manager timelapse]`: configured only. Nothing updates automatically.
   Checked offline: Moonraker v0.11 loaded the webcam entry. On the box the
   timelapse component itself is reported "failed" only because moonraker-timelapse
   is not installed there; on the printer it is installed.
2. The Lithion OS `printer.cfg` is self-contained and does **not** include `timelapse.cfg` yet
   (it was not tested in the simulator). To get the `TIMELAPSE_*` macros, add
   `[include timelapse.cfg]` at the end of `printer.cfg`; the existing file stays in
   `~/printer_data/config/`. It only defines its own `TIMELAPSE_*` and
   `_SET_TIMELAPSE_SETUP` macros. It does not override PRINT_START, PAUSE or RESUME,
   but give it one test print first.
3. **Slicer:** to take a frame on every layer, add `TIMELAPSE_TAKE_FRAME` to the
   layer-change G-code (next to `SET_PRINT_STATS_INFO CURRENT_LAYER=...`). Or set
   Fluidd > Settings > Timelapse to "hyperlapse" mode (time-based), which needs no
   slicer change.
4. **Turn it on or off:** use Fluidd > Settings > Timelapse. "Park toolhead" is
   off by default; leave it off on the Q2. Parking adds moves at every layer and can
   leave blobs. If you do turn it on, park at the rear (Y about 280), well above the
   print.

## Using it from HelixScreen and Fluidd

- **Fluidd** (`http://<printer-ip>/`): the camera shows on the dashboard. Finished
  timelapses appear under the Timelapse tab, where you can play, download or delete them.
- **HelixScreen 1.0.11:** on start-up it reads Moonraker's webcam list and also
  probes `http://127.0.0.1:8080/?action=snapshot` (seen in the VM log), so it finds
  this camera without any setup. HelixScreen also has a timelapse-videos screen.
  Neither was tested in the VM, because the VM has no camera. They need checking on
  the printer.
- **Smoother live view (optional):** in `crowsnest.conf` the launcher still forces
  1 fps. To raise it, change QIDI's crowsnest launcher argument, and watch the CPU
  (`top`) during a print. Above about 5 fps, the RK3308 may steal time from Klipper.
  Only change it after Lithion OS is otherwise stable.

## Storage

- The eMMC root has **18 GB free of 29 GB**. Timelapses use about 10-30 MB per
  print here.
- Frames go to `/tmp` during a print and are deleted after the video is rendered.
- Tidy up occasionally from Fluidd > Timelapse. You can also set a limit in Fluidd's
  timelapse settings ("delete frames after render" is already the default).

## What still needs the printer

- Showing the camera live in HelixScreen and Fluidd after Lithion OS is installed.
- A full timelapse render on Lithion OS. ffmpeg and moonraker-timelapse are unchanged, but
  this needs confirming on the real printer.
- CPU load at a higher fps, if you want a smoother live view.
