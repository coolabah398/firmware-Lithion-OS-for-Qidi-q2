# Removing AI Guardian (optional add-on) - lithion-os-rev9-handoff-validation
> Rendered from Lithion OS template, based on AI_GUARDIAN.md. No core macro, safety check or service depends on AI Guardian.

1. Emergency off (any of these): the `AI_GUARDIAN_OFF` macro (HelixScreen Macros panel); `POST /server/ai_guardian/disable`; SSH `lithion-ai off`; or the strongest, `lithion-ai panic`, which writes the flag file, sets enabled=false, calls disable and stops the worker.
2. Uninstall: `cd ai-guardian && ./uninstall.sh`. It removes the Moonraker component, conf and macros, and keeps settings and history.
3. To also remove settings and history, delete `~/printer_data/config/ai-guardian/` after the uninstall. Back it up first if you want it.
4. Restart Moonraker and Klipper. Check `/server/info` no longer lists `ai_guardian` and that no `ai_worker.py` process is running.
5. Cloud: it is off by default. If it was ever switched on, remove the endpoint URL from settings. No key is shipped or logged.
