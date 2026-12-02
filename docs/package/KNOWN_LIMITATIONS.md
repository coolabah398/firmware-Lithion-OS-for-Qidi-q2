# Known limitations - package lithion-os-rev9-handoff-validation
> Lithion OS documentation. Full list: docs/KNOWN_LIMITATIONS.md . Not ready for unattended use.

- **Evidence class:** all Lithion OS test results are simulated (strict CS1237 model at 1.0×, with separately recorded 0.5× and 0.25× functional runs) or static. None of it proves physical behaviour.
- **Touchscreen:** live HelixScreen UI (framebuffer, touch, layout, settings persistence) is untested offline. Only the static/API contract is checked (notes/P8-TOUCHSCREEN-CONTRACT.md).
- **Strict CS1237 aborts under host latency:** some long simulated probing runs were inconclusive (e.g. pg03 first pass). The check was never loosened.
- **Spoolman endpoint unresolved (FI-0638):** SPOOLMAN-HOST:7912 vs the port-8000 instance.
- **Moonraker trusts 192.168.0.0/16:** any LAN host can control the printer without login.
- **FAKE_HOME_Z_MAX:** Rev9 requires `CONFIRM=1` and marks only Z homed. The rev9 `rv15` smoke test passed at strict 1.0×.
- **Open test results at packaging time:** See RELEASE-AUDIT.md in the test-evidence package for the final disposition of the offline checks.
- **Physical checklist:** docs/package/PHYSICAL-HARDWARE-VERIFICATION-CHECKLIST.md
