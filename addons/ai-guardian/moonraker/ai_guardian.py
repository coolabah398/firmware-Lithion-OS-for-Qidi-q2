# Lithion OS AI Guardian - OPTIONAL Moonraker component (thin controller).
#
# Not needed by Klipper, Moonraker, HelixScreen or any safety system.
# - Disabled by default; settings file (atomic + fsync) is the source of truth.
# - When disabled or inhibited (flag file / safe boot) it idles: no worker
#   process, no timers, no network requests.
# - All analysis runs in a separate low-priority worker process; if that
#   crashes, printing is unaffected.
# - Repairs are allow-listed, reversible, need user confirmation and never
#   touch heater/thermal/homing/e-stop settings, faults or code.
from __future__ import annotations
import asyncio, json, logging, os, sys, time, uuid
from ..common import RequestType

DEFAULTS = {"enabled": False, "diagnostics": False, "repairs": False,
            "quality_monitor": False, "cloud": False,
            "quality_url": "", "cloud_url": "", "poll_s": 20}
SWITCHES = ("enabled", "diagnostics", "repairs", "quality_monitor", "cloud")
# Allow-listed repairs. Everything else is refused.
SAFE_SERVICES = ("crowsnest", "helixscreen")
ALLOWED_REPAIRS = ("clear_job_queue", "restart_service", "suggest_config_fix")
FORBIDDEN = ("heater", "temp", "thermal", "verify_heater", "pid", "home", "homing",
             "endstop", "probe", "estop", "emergency", "m112", "shutdown",
             "firmware_restart", "restart_klipper", "klipper", "moonraker",
             "save_config", "printer.cfg", ".py", ".sh", "code", "fault")
LOG = logging.getLogger("ai_guardian")


def atomic_write_json(path, data):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = "%s.tmp-%d" % (path, os.getpid())
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class AIGuardian:
    def __init__(self, config):
        self.server = config.get_server()
        ex = os.path.expanduser
        self.data_dir = ex(config.get("data_path", "~/printer_data/config/ai-guardian"))
        self.settings_path = os.path.join(self.data_dir, "settings.json")
        self.history_path = os.path.join(self.data_dir, "repair_history.jsonl")
        self.flag_path = ex(config.get("disable_flag", "~/printer_data/config/ai-guardian.disabled"))
        self.safe_flags = [ex(p.strip()) for p in config.get(
            "safe_boot_flags", "/boot/lithion-safe-mode\n~/printer_data/config/lithion-safe-mode").split("\n") if p.strip()]
        self.cmdline_path = config.get("cmdline_path", "/proc/cmdline")
        here = os.path.dirname(os.path.realpath(__file__))
        self.worker_path = os.path.normpath(ex(config.get("worker", os.path.join(here, "..", "worker", "ai_worker.py"))))
        self.moonraker_url = config.get("moonraker_url", "http://127.0.0.1:7125")
        self.klippy_log = ex(config.get("klippy_log", "~/printer_data/logs/klippy.log"))
        self.repair_timeout = config.getfloat("repair_shutdown_timeout", 10.)
        self.settings = dict(DEFAULTS)
        self.config_error = None
        self.worker = None
        self.worker_task = None
        self.crash_times = []
        self.state = "idle"
        self.findings = []
        self.pending = {}
        self.repair_task = None
        self.repair_undo = None
        self.switch_lock = asyncio.Lock()
        reg = self.server.register_endpoint
        reg("/server/ai_guardian/status", RequestType.GET, self._h_status)
        reg("/server/ai_guardian/set", RequestType.POST, self._h_set)
        reg("/server/ai_guardian/disable", RequestType.POST, self._h_disable)
        reg("/server/ai_guardian/repair", RequestType.POST, self._h_repair)
        self.server.register_remote_method("ai_guardian_set", self._rm_set)
        self.server.register_remote_method("ai_guardian_status", self._rm_status)
        self.server.register_remote_method("ai_guardian_repair_confirm", self._rm_confirm)

    # ---------------------------------------------------------------- state
    def inhibited(self):
        if os.path.exists(self.flag_path):
            return "emergency flag file %s" % self.flag_path
        for p in self.safe_flags:
            if os.path.exists(p):
                return "safe boot flag %s" % p
        try:
            with open(self.cmdline_path) as f:
                cl = f.read().split()
            if "lithion.safe=1" in cl or "lithion.noai" in cl:
                return "safe boot (kernel command line)"
        except Exception:
            pass
        return None

    def load(self):
        self.config_error = None
        try:
            with open(self.settings_path) as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("settings is not an object")
            s = dict(DEFAULTS)
            for k, v in data.items():
                if k in SWITCHES and not isinstance(v, bool):
                    raise ValueError("%s must be true/false" % k)
                if k in DEFAULTS:
                    s[k] = v
            s["poll_s"] = max(10, min(int(s.get("poll_s", 20)), 300))
            self.settings = s
        except FileNotFoundError:
            self.settings = dict(DEFAULTS)
        except Exception as e:
            # Corrupt config: fail safe to all-off, keep the file for inspection.
            self.config_error = "settings unreadable (%s) - using defaults (AI off)" % e
            self.settings = dict(DEFAULTS)
            LOG.warning("AI Guardian: %s", self.config_error)

    def save(self):
        atomic_write_json(self.settings_path, self.settings)

    def status(self):
        return {"settings": {k: self.settings[k] for k in SWITCHES},
                "inhibited": self.inhibited(), "config_error": self.config_error,
                "state": self.state,
                "worker_pid": self.worker.pid if self.worker and self.worker.returncode is None else None,
                "worker_crashes": len(self.crash_times), "findings": self.findings[-20:],
                "pending_repairs": self.pending,
                "repair_running": self.repair_task is not None and not self.repair_task.done()}

    async def component_init(self):
        self.load()
        await self.apply()

    async def apply(self):
        why = self.inhibited()
        if why or self.config_error or not self.settings["enabled"]:
            self.state = "inhibited" if why else ("config_error" if self.config_error else "disabled")
            self.pending.clear()
            await self.stop_worker()
            await self.settle_repair()
            return
        if not self.settings["repairs"]:
            self.pending.clear()
            await self.settle_repair()
        need_worker = self.settings["diagnostics"] or self.settings["quality_monitor"] or self.settings["cloud"]
        if need_worker:
            await self.start_worker()
            self.state = "running" if self.worker is not None else "worker_failed"
        else:
            await self.stop_worker()
            self.state = "enabled_idle"

    # --------------------------------------------------------------- worker
    async def start_worker(self):
        if self.inhibited() or self.config_error or not self.settings["enabled"]:
            return
        if self.worker and self.worker.returncode is None:
            return
        args = [sys.executable, self.worker_path, "--settings", self.settings_path,
                "--moonraker", self.moonraker_url, "--log", self.klippy_log]
        try:
            self.worker = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                preexec_fn=lambda: os.nice(19))
        except Exception as e:
            self.findings.append({"t": time.time(), "level": "warn", "msg": "worker failed to start: %s" % e})
            self.worker = None
            return
        self.worker_task = asyncio.create_task(self._read_worker(self.worker))

    async def _read_worker(self, proc):
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                    self.findings.append(msg)
                    del self.findings[:-50]
                except Exception:
                    pass
        except asyncio.CancelledError:
            return
        rc = await proc.wait()
        if proc is self.worker and self.state == "running":
            # Unexpected exit (crash / kill -9). Restart at most 3 times in 10 min.
            now = time.time()
            self.crash_times = [t for t in self.crash_times if now - t < 600] + [now]
            self.findings.append({"t": now, "level": "warn", "msg": "AI worker exited (rc=%s)" % rc})
            if len(self.crash_times) <= 3:
                await asyncio.sleep(5)
                if self.state == "running":
                    self.load()
                    if self.inhibited() or self.config_error or not self.settings["enabled"]:
                        self.state = "inhibited" if self.inhibited() else ("config_error" if self.config_error else "disabled")
                        self.pending.clear()
                    else:
                        await self.start_worker()
            else:
                self.state = "worker_failed"

    async def stop_worker(self):
        proc, self.worker = self.worker, None
        if proc and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        if self.worker_task:
            self.worker_task.cancel()
            self.worker_task = None

    # ------------------------------------------------------------- settings
    async def set_switches(self, changes):
        async with self.switch_lock:
            return await self._set_switches(changes)

    async def _set_switches(self, changes):
        bad = [k for k in changes if k not in SWITCHES]
        if bad:
            raise self.server.error("unknown switch %s" % bad, 400)
        self.load()   # pick up hand edits (e.g. quality_url) made since start
        if self.config_error:
            self.settings = dict(DEFAULTS)   # rewrite a clean file on explicit user action
            self.config_error = None
        self.settings.update({k: bool(v) for k, v in changes.items()})
        self.save()
        await self.apply()
        return self.status()

    async def _h_status(self, web_request):
        return self.status()

    async def _h_set(self, web_request):
        changes = {}
        for k in SWITCHES:
            v = web_request.get_boolean(k, None)
            if v is not None:
                changes[k] = v
        return await self.set_switches(changes)

    async def _h_disable(self, web_request):
        return await self.set_switches({"enabled": False})

    async def _say(self, msg):
        try:
            kapis = self.server.lookup_component("klippy_apis")
            await kapis.run_gcode("M118 %s" % msg.replace("\n", " ")[:200])
        except Exception:
            pass

    async def _rm_set(self, **kw):
        names = {"master": "enabled", "diag": "diagnostics", "repair": "repairs",
                 "quality": "quality_monitor", "cloud": "cloud"}
        changes = {names[k]: bool(int(v)) for k, v in kw.items() if k in names and v is not None and int(v) >= 0}
        try:
            st = await self.set_switches(changes)
            await self._say("AI Guardian: " + ", ".join("%s=%s" % (k, "on" if st["settings"][k] else "off") for k in SWITCHES)
                            + (" (INHIBITED: %s)" % st["inhibited"] if st["inhibited"] else ""))
        except Exception as e:
            await self._say("AI Guardian: set failed: %s" % e)

    async def _rm_status(self):
        st = self.status()
        await self._say("AI Guardian %s: %s%s" % (st["state"], ", ".join("%s=%s" % (k, "on" if v else "off") for k, v in st["settings"].items()),
                                                 (" | %s" % st["config_error"]) if st["config_error"] else ""))

    # --------------------------------------------------------------- repairs
    def check_repair(self, action, target):
        if action not in ALLOWED_REPAIRS:
            return "action '%s' is not on the allow-list" % action
        t = (target or "").lower()
        if any(w in t for w in FORBIDDEN) or any(w in action for w in FORBIDDEN):
            return "target '%s' touches a protected area (safety/firmware/code)" % target
        if action == "restart_service" and t not in SAFE_SERVICES:
            return "service '%s' is not allow-listed (%s)" % (target, ", ".join(SAFE_SERVICES))
        return None

    def _printing(self):
        try:
            from .job_state import JobEvent  # noqa
            ev = self.server.lookup_component("job_state").get_last_job_event()
            return ev.is_printing or ev.name == "PAUSED"
        except Exception:
            return True   # unknown -> assume printing (refuse)

    def record(self, entry):
        entry["t"] = time.time()
        os.makedirs(self.data_dir, exist_ok=True)
        with open(self.history_path, "a") as f:
            f.write(json.dumps(entry) + "\n"); f.flush(); os.fsync(f.fileno())

    async def _h_repair(self, web_request):
        action = web_request.get_str("action")
        target = web_request.get_str("target", "")
        confirm = web_request.get_str("confirm", "")
        return await self.request_repair(action, target, confirm)

    async def _rm_confirm(self, id=None, **kw):
        r = await self.request_repair(None, None, str(id or ""))
        await self._say("AI Guardian repair: %s" % r.get("result"))

    async def request_repair(self, action, target, confirm):
        if confirm:
            p = self.pending.pop(confirm, None)
            if not p or time.time() - p["t"] > 300:
                return {"result": "unknown or expired repair id"}
            action, target = p["action"], p["target"]
        self.pending = {k: v for k, v in self.pending.items() if time.time() - v["t"] <= 300}
        why = self.inhibited()
        if why or not (self.settings["enabled"] and self.settings["repairs"]):
            res = {"result": "refused: automatic repairs are switched off" + (" (%s)" % why if why else "")}
        elif self.check_repair(action, target):
            res = {"result": "refused: " + self.check_repair(action, target)}
        elif action != "suggest_config_fix" and self._printing():
            res = {"result": "refused: printer is printing or paused"}
        elif not confirm:
            rid = uuid.uuid4().hex[:8]
            self.pending[rid] = {"action": action, "target": target, "t": time.time()}
            res = {"result": "pending", "id": rid,
                   "msg": "confirm with AI_GUARDIAN_REPAIR_CONFIRM ID=%s" % rid}
        elif self.repair_task and not self.repair_task.done():
            res = {"result": "refused: another repair is running"}
        else:
            self.repair_task = asyncio.create_task(self._run_repair(action, target))
            res = await asyncio.shield(self.repair_task)
        self.record({"action": action, "target": target, "confirmed": bool(confirm), **res})
        return res

    async def _run_repair(self, action, target):
        if action == "suggest_config_fix":
            return {"result": "suggestion only (no file changed)", "suggestion": target}
        if action == "clear_job_queue":
            jq = self.server.lookup_component("job_queue")
            saved = [j.filename for j in jq.queued_jobs.values()]
            self.repair_undo = lambda: jq.queue_job(saved, check_exists=False) if saved else None
            await jq.delete_job([], all=True)
            self.repair_undo = None
            return {"result": "done", "removed": saved, "undo": "re-queue %d job(s)" % len(saved)}
        if action == "restart_service":
            machine = self.server.lookup_component("machine")
            await machine.do_service_action("restart", target)
            return {"result": "done", "service": target}
        return {"result": "refused"}

    async def settle_repair(self):
        # Finish or cancel in-progress repair before reporting disable complete.
        if self.repair_task and not self.repair_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self.repair_task), self.repair_timeout)
            except Exception:
                self.repair_task.cancel()
                await asyncio.gather(self.repair_task, return_exceptions=True)
                rolled_back = False
                if self.repair_undo:
                    try:
                        r = self.repair_undo()
                        if asyncio.iscoroutine(r):
                            await r
                        rolled_back = True
                    except Exception:
                        pass
                self.repair_undo = None
                self.record({"action": "rollback", "result": "repair rolled back" if rolled_back else "repair interrupted; rollback not confirmed"})

    async def close(self):
        self.pending.clear()
        self.state = "stopped"
        await self.settle_repair()
        await self.stop_worker()


def load_component(config):
    return AIGuardian(config)
