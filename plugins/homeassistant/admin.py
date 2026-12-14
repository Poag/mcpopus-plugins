"""Administrator tools (design section 9f, release 0.11.0).

These show how the system is built or can interrupt the home, so every one is tier admin: off until the owner ticks it by name, and each needs the
token's user to be an administrator. Each does one narrow thing from a fixed list; none takes a free-form service, path or command.
"""

from __future__ import annotations

import re

from mcpopus.plugin import ToolError, tool

from . import text as tx
from .policy import domain_of, writable

# What `reload` may reload: the argument is looked up here, never turned into a service name.
RELOADS = {"automation": ("automation", "reload"), "script": ("script", "reload"), "scene": ("scene", "reload"),
           "input_boolean": ("input_boolean", "reload"), "core_config": ("homeassistant", "reload_core_config")}
FAILING_ENTRY_STATES = ("setup_error", "setup_retry", "migration_error", "failed_unload")
LOG_LINES = 100
_SECRET_IN_LOG = re.compile(r"(?i)(bearer\s+|access_token=|api[_-]?key=|token=|password=|authorization:\s*)\S+")


class AdminTools:
    """Mixed into the plugin; uses its policy, lists, ha client and text helpers."""

    async def _hidden_aware(self, text: str) -> bool:
        return self.policy.mentions_hidden(text, await self._all_domains())

    @tool(tier="admin", untrusted=True)
    async def get_system_health(self) -> str:
        """Is Home Assistant healthy: its version and state (running, safe mode), how many integrations are loaded, and the ones that failed to set up with the reason. Needs the token's user to be an administrator."""
        info = await self._guard(self.ha.info())
        entries = await self._guard(self.ha.ws_result({"type": "config_entries/get"}, admin=True))
        entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
        failing = [e for e in entries if e.get("state") in FAILING_ENTRY_STATES]
        lines = [f"Home Assistant {tx.clean(info.get('version', 'unknown'), 40)}, state {tx.clean(info.get('state', 'unknown'), 30)}"
                 + (", SAFE MODE" if info.get("safe_mode") else "") + (", RECOVERY MODE" if info.get("recovery_mode") else "") + ".",
                 f"{len(entries)} integration entries, {sum(1 for e in entries if e.get('state') == 'loaded')} loaded, {len(failing)} failing."]
        for e in failing[:30]:
            reason = tx.clean(e.get("reason") or "", 150)
            if reason and await self._hidden_aware(reason):
                reason = "(withheld)"
            lines.append(f"- {tx.clean(e.get('domain', ''), 40)} | {tx.clean(e.get('title', ''), 80)} | {tx.clean(e.get('state', ''), 30)}" + (f" | {reason}" if reason else ""))
        return "\n".join(lines)

    @tool(tier="admin", untrusted=True)
    async def list_integrations(self, domain: str = "") -> str:
        """List the integrations set up in Home Assistant (config entries): domain, title and state. Filter by domain (like hue). Needs the token's user to be an administrator."""
        domain = str(domain or "").strip().lower()
        if domain and not re.fullmatch(r"[a-z0-9_]{1,64}", domain):
            raise ToolError("domain is a lower-case integration name such as hue.")
        entries = await self._guard(self.ha.ws_result({"type": "config_entries/get", **({"domain": domain} if domain else {})}, admin=True))
        entries = [e for e in entries if isinstance(e, dict) and (not domain or e.get("domain") == domain)] if isinstance(entries, list) else []
        cap = self.ctx.config.max_results
        return "\n".join([f"{len(entries)} integration entries" + (f" (showing {cap})." if len(entries) > cap else "."),
                          *(f"- {tx.clean(e.get('domain', ''), 40)} | {tx.clean(e.get('title', ''), 80)} | {tx.clean(e.get('state', ''), 30)}"
                            + (" | disabled" if e.get("disabled_by") else "") + (f" | id {tx.clean(e['entry_id'], 40)}" if isinstance(e.get("entry_id"), str) else "") for e in sorted(entries, key=lambda e: (str(e.get("domain")), str(e.get("title"))))[:cap])])

    @tool(tier="admin", untrusted=True)
    async def get_error_log(self, lines: int = 50) -> str:
        """The most recent lines of Home Assistant's error log (at most 100). Lines that name an entity this connector may not see are dropped, and anything that looks like a token or password is blanked. Needs the token's user to be an administrator."""
        lines = lines if isinstance(lines, int) and not isinstance(lines, bool) and 0 < lines <= LOG_LINES else 50
        raw = await self._guard(self.ha.error_log())
        domains = await self._all_domains()
        kept, dropped = [], 0
        for line in raw.splitlines()[-400:]:
            if self.policy.mentions_hidden(line, domains):
                dropped += 1
                continue
            kept.append(tx.clean(_SECRET_IN_LOG.sub(lambda m: m.group(1) + "[hidden]", line), 300))
        kept = [k for k in kept if k][-lines:]
        if not kept:
            return "The error log is empty." if not dropped else f"No lines to show ({dropped} lines named something this connector may not see)."
        head = f"The last {len(kept)} lines of the error log" + (f" ({dropped} other lines named something this connector may not see and were left out)." if dropped else ".")
        return "\n".join([head, *kept])

    @tool(tier="admin", untrusted=True)
    async def check_config(self) -> str:
        """Ask Home Assistant to check its configuration files for errors, as Developer tools does. It changes nothing. Needs the token's user to be an administrator."""
        result = await self._guard(self.ha.check_config())
        errors = result.get("errors")
        if result.get("result") == "valid":
            return "The configuration is valid."
        return "The configuration is NOT valid:\n" + tx.clean(errors or "no details given", 1500)

    @tool(tier="admin")
    async def reload(self, what: str) -> str:
        """Reload one kind of configuration without restarting: automation, script, scene, input_boolean or core_config. Use it after the owner edits YAML. Needs the token's user to be an administrator."""
        key = str(what or "").strip().lower()
        if key not in RELOADS:
            raise ToolError("what is one of: " + ", ".join(RELOADS) + ".")
        d, sv = RELOADS[key]
        self._take_write_slot()
        await self._guard(self.ha.call_service(d, sv, {}, admin=True))
        self.ctx.logger.info("reloaded: %s", key)
        self._count("reloads")
        return f"Asked Home Assistant to reload {key}."

    @tool(tier="admin", untrusted=True)
    async def list_backups(self) -> str:
        """List Home Assistant's backups: name, date, size and id. Needs the token's user to be an administrator."""
        info = await self._guard(self.ha.ws_result({"type": "backup/info"}, admin=True))
        backups = info.get("backups") if isinstance(info, dict) else None
        backups = [b for b in backups if isinstance(b, dict)] if isinstance(backups, list) else []
        backups.sort(key=lambda b: str(b.get("date", "")), reverse=True)
        cap = self.ctx.config.max_results
        def size(b: dict) -> str:  # newer Home Assistant gives the size per backup location, older the size alone
            agents = b.get("agents") if isinstance(b.get("agents"), dict) else {}
            sizes = [v for v in [b.get("size"), *(a.get("size") for a in agents.values() if isinstance(a, dict))] if isinstance(v, (int, float)) and not isinstance(v, bool)]
            return f"{max(sizes) / 1_000_000:.1f} MB" if sizes else "?"
        return "\n".join([f"{len(backups)} backups" + (f" (showing {cap})." if len(backups) > cap else "."),
                          *(f"- {tx.clean(b.get('date', ''), 40)} | {tx.clean(b.get('name', ''), 80)} | {size(b)} | id {tx.clean(b.get('backup_id') or b.get('slug') or '', 40)}" for b in backups[:cap])])

    @tool(tier="admin")
    async def create_backup(self) -> str:
        """Start a new full backup of Home Assistant. It is made in the background and can take minutes; list_backups shows it when done. Restoring and deleting backups are not offered. Needs the token's user to be an administrator."""
        # Home Assistant 2025 and later needs the list of backup locations. Use the ones its own automatic backups use, else the local one.
        (ok, cfg, _), = await self._guard(self.ha.ws([{"type": "backup/config/info"}], admin=True))  # a failure here only means the fallback is used
        cfg = cfg if ok else None
        create = (cfg.get("config") or {}).get("create_backup") if isinstance(cfg, dict) and isinstance(cfg.get("config"), dict) else None
        agents = [a for a in (create or {}).get("agent_ids", []) if isinstance(a, str) and re.fullmatch(r"[a-z0-9_.-]{1,64}", a)] if isinstance(create, dict) else []
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "backup/generate", "agent_ids": agents or ["backup.local"]}, admin=True))
        self.ctx.logger.info("backup started")
        self._count("backups")
        return "Asked Home Assistant to make a backup. It runs in the background; check list_backups in a few minutes."

    @tool(tier="admin", untrusted=True)
    async def install_update(self, entity_id: str, backup: bool | int | str = True) -> str:
        """Install the update offered by one update entity (like update.home_assistant_core_update), taking a backup first by default. Only an entity the owner put on write_entity_allowlist, and only if update.install is in allowed_services. Home Assistant may restart. Needs the token's user to be an administrator."""
        if not isinstance(backup, bool):  # the wider type above keeps the MCP layer from turning "yes" or 1 into true
            raise ToolError("backup must be true or false.")
        eid = self._entity_id(entity_id)
        if domain_of(eid) != "update":
            raise ToolError("entity_id must be an update entity, like update.home_assistant_core_update.")
        cfg = self.ctx.config
        states = await self._visible_states_guarded()
        if eid not in states:
            return self._refuse("No such entity.")
        if not (self.policy.service_allowed("update.install", tuple(cfg.allowed_services)) and writable(self.policy, self.write_allow, eid)):
            return self._refuse("This connector may not install that update (update.install must be in allowed_services and the entity on the write list set by the owner).")
        if states[eid].get("state") != "on":
            return self._refuse("That update entity shows no update available.")
        a = states[eid].get("attributes") if isinstance(states[eid].get("attributes"), dict) else {}
        self._take_write_slot()
        await self._guard(self.ha.call_service("update", "install", {"entity_id": eid, "backup": backup}, admin=True))
        self.ctx.logger.info("update install requested: %s", eid)
        self._count("update_installs")
        return (f"Asked Home Assistant to install {eid} (from {tx.clean(a.get('installed_version') or '?', 40)} to {tx.clean(a.get('latest_version') or '?', 40)}), "
                f"{'with' if backup else 'WITHOUT'} a backup first. It can take a while; Home Assistant may restart. Check list_updates afterwards.")

    @tool(tier="admin")
    async def restart_home_assistant(self, confirm: bool | int | str = False) -> str:
        """Restart Home Assistant. Everything is unavailable for a minute or more, and automations that are running are stopped. Needs confirm true. The configuration is checked first and a restart is refused if it is not valid. Needs the token's user to be an administrator."""
        if confirm is not True:
            raise ToolError("A restart stops everything in the home for a minute or more. Call it again with confirm true if that is what the owner wants.")
        result = await self._guard(self.ha.check_config())
        if result.get("result") != "valid":
            raise ToolError("Not restarting: Home Assistant's configuration check failed (run check_config for the errors). A restart now could leave it unable to start.")
        self._take_write_slot()
        await self._guard(self.ha.call_service("homeassistant", "restart", {}, admin=True))
        self.ctx.logger.warning("restart requested")
        self._count("restarts")
        return "Asked Home Assistant to restart. It will be unreachable for a minute or more; run status afterwards."

    @tool(tier="admin")
    async def reload_integration(self, entry_id: str) -> str:
        """Reload one integration entry (its id is shown by list_integrations), the way the Reload button does. Use it to restart a stuck integration without restarting Home Assistant. It cannot add, remove or reconfigure an integration. Needs the token's user to be an administrator."""
        eid = str(entry_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9]{10,40}", eid):
            raise ToolError("entry_id is not valid. Use the id shown by list_integrations.")
        entries = await self._guard(self.ha.ws_result({"type": "config_entries/get"}, admin=True))
        match = next((e for e in entries if isinstance(e, dict) and e.get("entry_id") == eid), None) if isinstance(entries, list) else None
        if match is None:
            return self._refuse("No such integration entry.")
        if match.get("disabled_by"):
            return self._refuse("That integration entry is disabled. Enabling it is not offered.")
        self._take_write_slot()
        await self._guard(self.ha.reload_config_entry(eid))
        self.ctx.logger.info("integration reloaded: %s", match.get("domain"))
        self._count("integration_reloads")
        return f"Asked Home Assistant to reload {tx.clean(match.get('domain', ''), 40)} ({tx.clean(match.get('title', ''), 80)}). Check list_integrations for its state."
