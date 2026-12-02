# Lithion OS: operating system and display plan

## Facts measured on this printer (read-only, 2026-11-24)
- SoC: Rockchip **RK3308B-S** (4x Cortex-A35, **no 3D GPU**).
- Kernel: Rockchip BSP 5.10.160. Userland: Debian 11 bullseye (QIDI image KLP_IMG_QD_Q2_V1.0.0_20250319).
- eMMC: 29.1 GiB ISOCOM. GPT partitions: uboot / trust / misc / recovery / boot / rootfs (ext4).
- Display: `/dev/fb0` = `rockchipdrmfb`, **480x272, 32 bpp, stride 1920**.
- Touch: **"Goodix Capacitive TouchScreen"**.
  - Bus: i2c-3, address 0x5d.
  - Driver: Goodix-TS (built into the kernel).
  - IDs: vendor 0416, product 038f.
  - Device node: `/dev/input/event0`.

## Decision: keep QIDI's Debian 11 + BSP kernel for the first hardware stage
- Only QIDI's BSP kernel and device tree are known to work with this panel, the touch controller, the eMMC and Wi-Fi.
- Armbian has no support for the RK3308B-S Q2 board. Moving to it would mean porting the device tree, and that cannot be verified without the board.
- Lithion OS therefore replaces userland only:
  - Klipper: mainline plus the Lithion OS patches.
  - Moonraker.
  - HelixScreen, replacing qidiclient.
- Rollback is the verified full eMMC image.

## HelixScreen on the Q2
- Use `helix-screen-fbdev` with `--render-2d`. The 3D renderer needs a GPU, which this SoC does not have.
- Settings for `/etc/helixscreen/helixscreen.env`:
  - `HELIX_DISPLAY_BACKEND=fbdev`
  - `HELIX_FB_DEVICE=/dev/fb0`
  - Optional: `HELIX_TOUCH_DEVICE=/dev/input/event0`
  - `MOONRAKER_HOST=localhost`
  - `MOONRAKER_PORT=7125`
- A 480x272 screen is HelixScreen's `tiny` size class.
- If the touch axes are mirrored, use `HELIX_TOUCH_SWAP_AXES` / `MIN` / `MAX`, or run `--calibrate-touch` once at the printer.
- qidiclient must be disabled, not removed, so it does not compete for fb0 and event0.

## Virtual test of the same stack
- qemu-system-aarch64 boots Debian 11 arm64 with kernel 5.10.0-32 (same 5.10 series as the printer).
- virtio-gpu is fixed at 480x272, and its `/dev/fb0` stands in for rockchipdrmfb.
- virtio-tablet provides absolute touch. It reports ABS_X/Y + BTN_LEFT rather than Goodix multitouch, so gestures are not identical.
- HelixScreen v1.0.11 arm64 (the sha256 pinned by RC3) runs against the real Moonraker on the virtual rig.
