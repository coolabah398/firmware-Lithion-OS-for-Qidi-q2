#!/usr/bin/env python3
"""Lithion OS AI Guardian worker (optional). Runs at nice 19, stdlib only, read-only.

On-board, rule-based checks (no machine learning on the RK3308):
  - klippy.log scan for known fault patterns (MCU timeouts, heater faults, TMC,
    load-cell timeouts, "Timer too close") with plain-English advice
  - temperature sanity (heater far from target for a long time) - REPORT ONLY;
    Klipper's verify_heater / heater guard remain the safety system
  - external services: print-quality detector / cloud endpoint reachability
Writes one JSON line per finding to stdout. Never sends G-code, never writes
config, never talks to the cloud unless 'cloud' is on AND a URL is configured.
"""
import argparse, json, os, re, sys, time, urllib.request

RULES = [
    (r"Timer too close", "MCU timing overload (Timer too close). Often host load or a USB/UART problem."),
    (r"Lost communication with MCU '(\w+)'", "Lost communication with MCU {0}: check the cable / USB and power."),
    (r"Heater (\w+) not heating at expected rate", "Heater {0} not heating as expected: check heater, thermistor and wiring (Klipper already shut down)."),
    (r"ADC out of range", "Thermistor reading out of range: check the thermistor plug/wire."),
    (r"TMC '?(\w+)'? reports error", "Stepper driver {0} reported an error: check motor wiring and driver cooling."),
    (r"LoadCellSampleCollector timed out|load_cell.*timed out", "Load-cell samples timed out: check the toolhead cable."),
    (r"Rescheduled timer in the past", "Host scheduling stall (system overloaded)."),
]


def jprint(level, msg, **kw):
    print(json.dumps({"t": time.time(), "level": level, "msg": msg, **kw}), flush=True)


def get(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def reachable(url, timeout=3):
    try:
        urllib.request.urlopen(url, timeout=timeout).read(64)
        return True
    except Exception:
        return False


def load(path):
    try:
        with open(path) as f:
            data = json.load(f)
            if not isinstance(data, dict):
                return {}
            for key in ("enabled", "diagnostics", "repairs", "quality_monitor", "cloud"):
                if key in data and type(data[key]) is not bool:
                    return {}
            return data
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--settings", required=True)
    ap.add_argument("--moonraker", default="http://127.0.0.1:7125")
    ap.add_argument("--log", default=os.path.expanduser("~/printer_data/logs/klippy.log"))
    a = ap.parse_args()
    pos = None
    seen = {}
    slow = {}
    jprint("info", "AI worker started (pid %d)" % os.getpid())
    config_dir = os.path.dirname(os.path.dirname(os.path.abspath(a.settings)))
    def enabled_settings():
        if any(os.path.exists(os.path.join(config_dir, flag)) for flag in ("ai-guardian.disabled", "lithion-safe-mode")):
            return {}
        return load(a.settings)
    while True:
        s = enabled_settings()
        if s.get("enabled") is not True:
            jprint("info", "AI worker: disabled in settings, exiting")
            return 0
        if s.get("diagnostics"):
            # incremental log scan, bounded to 256 KB per cycle
            try:
                st = os.stat(a.log)
                if pos is None or pos > st.st_size:
                    pos = max(0, st.st_size - 65536)
                with open(a.log, "rb") as f:
                    f.seek(pos)
                    chunk = f.read(262144).decode("utf-8", "replace")
                    pos = f.tell()
                for rx, advice in RULES:
                    for m in re.finditer(rx, chunk):
                        key = (rx, m.groups())
                        if time.time() - seen.get(key, 0) > 600:
                            seen[key] = time.time()
                            jprint("warn", advice.format(*m.groups()), rule=rx)
            except FileNotFoundError:
                pass
            # temperature sanity (report only)
            try:
                q = get(a.moonraker + "/printer/objects/query?extruder=temperature,target&heater_bed=temperature,target")
                for h, v in q["result"]["status"].items():
                    if v["target"] > 0 and abs(v["temperature"] - v["target"]) > 15:
                        slow[h] = slow.get(h, 0) + 1
                        if slow[h] == 30:
                            jprint("info", "%s has been more than 15 C from its target for a while" % h)
                    else:
                        slow[h] = 0
            except Exception:
                pass
        s = enabled_settings()
        if not s.get("enabled"):
            return 0
        if s.get("quality_monitor"):
            url = s.get("quality_url") or ""
            if url and not reachable(url):
                jprint("info", "print-quality service unreachable - monitoring paused (printing unaffected)")
        s = enabled_settings()
        if not s.get("enabled"):
            return 0
        if s.get("cloud"):
            url = s.get("cloud_url") or ""
            if url and not reachable(url):
                jprint("info", "cloud AI endpoint unreachable - cloud help unavailable (printing unaffected)")
        try:
            delay = max(10, min(int(s.get("poll_s", 20)), 300))
        except (ValueError, TypeError, OverflowError):
            return 0
        for _ in range(delay):
            time.sleep(1)
            if not enabled_settings().get("enabled"):
                return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
