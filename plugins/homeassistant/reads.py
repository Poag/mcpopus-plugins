"""Read tools for the rest of Home Assistant (design section 9f, release 0.9.0).

Every tool here reaches things through a visible entity, so a hidden entity is as absent as a missing one. Text that comes back from Home
Assistant (traces, dashboards, blueprints) is withheld whole when it names an entity the policy hides.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta

from mcpopus.plugin import ToolError, tool

from . import text as tx
from .automations import definition_problem
from .policy import domain_of

HELPER_DOMAINS = ("input_boolean", "input_number", "input_select", "input_text", "input_datetime", "input_button", "counter", "timer", "schedule")
STAT_PERIODS = ("5minute", "hour", "day", "week", "month")
BLUEPRINT_DOMAINS = ("automation", "script")
MAX_JSON_CHARS = 6000
ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
URL_PATH_RE = re.compile(r"^[a-z0-9_-]{1,64}$")


def _when(value: str, what: str, default: datetime) -> datetime:
    if not str(value or "").strip():
        return default
    try:
        d = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        raise ToolError(f"{what} must be an ISO 8601 time like 2026-11-08T07:00:00.") from None
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)


def _iso(d: datetime) -> str:
    return d.astimezone(UTC).replace(microsecond=0).isoformat()


class ReadTools:
    """Mixed into the plugin. Uses the plugin's policy, ha client, ToolError guard and text helpers."""

    async def _all_domains(self) -> frozenset[str]:
        return frozenset(domain_of(s["entity_id"]) for s in await self._guard(self.ha.states()))

    async def _visible_of(self, entity_id: str, domain: str) -> str:
        eid = self._entity_id(entity_id)
        if domain_of(eid) != domain:
            raise ToolError(f"entity_id must be a {domain} entity, like {domain}.example.")
        if eid not in await self._visible_states_guarded():
            raise ToolError("No such entity.")
        return eid

    # ------------------------------------------------------------------ overview
    @tool(tier="read", untrusted=True)
    async def get_overview(self) -> str:
        """A one-screen picture of the home: Home Assistant version and time zone, how many entities of each kind are visible, how many are unavailable, automations on and off, and the floors and areas."""
        info = await self._guard(self.ha.info())
        states = await self._visible_states_guarded()
        reg = await self._registry_or_none()
        by_domain = Counter(domain_of(e) for e in states)
        lines = [f"Home Assistant {tx.clean(info.get('version', 'unknown'), 40)}, time zone {tx.clean(info.get('time_zone', 'unknown'), 60)}.",
                 f"{len(states)} visible entities in {len(by_domain)} domains: " + ", ".join(f"{d} {n}" for d, n in sorted(by_domain.items(), key=lambda kv: (-kv[1], kv[0]))[:30])
                 + (" and more" if len(by_domain) > 30 else "") + "."]
        unavailable = sum(1 for s in states.values() if s.get("state") == "unavailable")
        lines.append(f"{unavailable} unavailable.")
        autos = [s for e, s in states.items() if domain_of(e) == "automation"]
        if autos:
            lines.append(f"{len(autos)} automations: {sum(1 for s in autos if s.get('state') == 'on')} on, {sum(1 for s in autos if s.get('state') == 'off')} off.")
        if reg is None:
            lines.append("Floors and areas are not available right now (run status).")
        else:
            per_area = Counter(reg.entity_area[e] for e in states if e in reg.entity_area)
            lines.append(f"{len(reg.areas)} areas, {len(reg.floors)} floors, {len(reg.labels)} labels. Areas with the most visible entities: "
                         + (", ".join(f"{tx.clean(reg.areas.get(a, a), 60)} {n}" for a, n in per_area.most_common(8)) or "none") + ".")
        return "\n".join(lines)

    @tool(tier="read", untrusted=True)
    async def list_floors(self) -> str:
        """List floors with the areas on each (and how many visible entities each area has)."""
        states = await self._visible_states_guarded()
        reg = await self._guard(self.ha.registry())
        count = Counter(reg.entity_area[e] for e in states if e in reg.entity_area)
        rows = []
        for fid, f in sorted(reg.floors.items(), key=lambda kv: (kv[1]["level"] is None, kv[1]["level"] or 0, kv[1]["name"].lower())):
            areas = sorted((a for a, fl in reg.area_floor.items() if fl == fid), key=lambda a: reg.areas.get(a, "").lower())
            rows.append(f"- {tx.clean(f['name'], 80)} (id {tx.clean(fid, 60)}" + (f", level {f['level']}" if f["level"] is not None else "") + "): "
                        + (", ".join(f"{tx.clean(reg.areas.get(a, a), 60)} ({count[a]})" for a in areas) or "no areas"))
        loose = [a for a in reg.areas if a not in reg.area_floor]
        if loose:
            rows.append("- not on a floor: " + ", ".join(f"{tx.clean(reg.areas[a], 60)} ({count[a]})" for a in sorted(loose, key=lambda a: reg.areas[a].lower())))
        return "\n".join([f"{len(reg.floors)} floors.", *rows]) if rows else "No floors or areas."

    # -------------------------------------------------------------------- labels
    @tool(tier="read", untrusted=True)
    async def list_labels(self, label: str = "") -> str:
        """List labels, or, with label (a name or id), the visible entities, devices and areas that carry it."""
        label = str(label or "").strip().casefold()
        if len(label) > 100:
            raise ToolError("The label is limited to 100 characters.")
        states = await self._visible_states_guarded()
        reg = await self._guard(self.ha.registry())
        if not label:
            used = Counter(x for e, ls in reg.entity_labels.items() if e in states for x in ls)
            shown_dev = {reg.entity_device[e] for e in states if e in reg.entity_device}  # a device counts only through a visible entity
            on_dev = Counter(x for d, ls in reg.device_labels.items() if d in shown_dev for x in ls)
            on_area = Counter(x for ls in reg.area_labels.values() for x in ls)
            rows = [f"- {tx.clean(n, 80)} (id {tx.clean(i, 60)}): {used[i]} visible entities, {on_dev[i]} devices, {on_area[i]} areas" for i, n in sorted(reg.labels.items(), key=lambda kv: kv[1].lower())]
            return "\n".join([f"{len(reg.labels)} labels.", *rows]) if rows else "No labels."
        ids = [i for i, n in reg.labels.items() if label in (i.casefold(), n.casefold())]
        if not ids:
            return "No such label."
        hit = set(ids)
        eids = sorted(e for e, ls in reg.entity_labels.items() if e in states and hit & set(ls))
        shown_dev = {reg.entity_device[e] for e in states if e in reg.entity_device}  # a device is named only through a visible entity
        devs = sorted(d for d, ls in reg.device_labels.items() if d in shown_dev and hit & set(ls))
        areas = sorted(a for a, ls in reg.area_labels.items() if hit & set(ls))
        lines = [f"Label {tx.clean(reg.labels[ids[0]], 80)}: {len(eids)} entities, {len(devs)} devices, {len(areas)} areas."]
        lines += [f"- entity {e}" for e in eids[: self.ctx.config.max_results]]
        lines += [f"- device {tx.clean(reg.devices.get(d, {}).get('name') or d, 80)} (id {tx.clean(d, 40)})" for d in devs[:50]]
        lines += [f"- area {tx.clean(reg.areas.get(a, a), 80)}" for a in areas[:50]]
        return "\n".join(lines)

    # ------------------------------------------------------------------- devices
    def _device_entities(self, reg, states: dict[str, dict]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for e in sorted(states):
            d = reg.entity_device.get(e)
            if d:
                out.setdefault(d, []).append(e)
        return out

    @tool(tier="read", untrusted=True)
    async def list_devices(self, query: str = "", area: str = "", limit: int = 0, offset: int = 0) -> str:
        """List devices that have at least one visible entity: id, name, maker, model, area and how many visible entities. Filter by a word in the name, maker or model, or by area (a name). Paged."""
        query, area = str(query or "").strip().casefold(), str(area or "").strip().casefold()
        if max(len(query), len(area)) > 100:
            raise ToolError("Search values are limited to 100 characters.")
        limit, offset = self._limit(limit), max(0, offset if isinstance(offset, int) and not isinstance(offset, bool) else 0)
        states = await self._visible_states_guarded()
        reg = await self._guard(self.ha.registry())
        members = self._device_entities(reg, states)
        hits = []
        for did, eids in members.items():
            info = reg.devices.get(did)
            if not info:
                continue
            a = reg.areas.get(info["area_id"], "")
            if query and query not in f"{info['name']} {info['manufacturer']} {info['model']}".casefold():
                continue
            if area and area not in (a.casefold(), info["area_id"].casefold()):
                continue
            hits.append((info["name"].casefold(), did, info, a, eids))
        hits.sort()
        page = hits[offset: offset + limit]
        head = f"{len(hits)} devices (showing {offset + 1 if page else 0} to {offset + len(page)})."
        if offset + len(page) < len(hits):
            head += f" Use offset {offset + len(page)} for the next page."
        return "\n".join([head, *(f"- {did} | {tx.clean(i['name'] or '-', 80)} | {tx.clean(i['manufacturer'] or '-', 40)} {tx.clean(i['model'], 60)} | area: {tx.clean(a or '-', 60)} | {len(e)} entities"
                                  for _, did, i, a, e in page)])

    @tool(tier="read", untrusted=True)
    async def get_device(self, device_id: str) -> str:
        """One device: name, maker, model, area, and its visible entities. A device with no visible entity is reported as not found."""
        did = str(device_id or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,64}", did):
            raise ToolError("device_id is a short code of letters and digits, as shown by list_devices.")
        states = await self._visible_states_guarded()
        reg = await self._guard(self.ha.registry())
        eids = self._device_entities(reg, states).get(did)
        info = reg.devices.get(did)
        if not eids or not info:
            return "No such device."
        labels = [reg.labels.get(x, "") for x in reg.device_labels.get(did, [])]
        lines = [f"device: {did}", f"name: {tx.clean(info['name'] or '-', 80)}", f"maker: {tx.clean(info['manufacturer'] or '-', 60)}", f"model: {tx.clean(info['model'] or '-', 80)}",
                 f"area: {tx.clean(reg.areas.get(info['area_id'], '') or '-', 60)}"]
        if any(labels):
            lines.append("labels: " + ", ".join(tx.clean(x, 60) for x in labels if x))
        lines.append(f"{len(eids)} visible entities:")
        lines += [self._line(states[e]) for e in eids[: self.ctx.config.max_results]]
        return "\n".join(lines)

    # ------------------------------------------------------------------- helpers
    @tool(tier="read", untrusted=True)
    async def list_helpers(self, domain: str = "") -> str:
        """List the visible helper entities (input_boolean, input_number, input_select, input_text, input_datetime, input_button, counter, timer, schedule), marking those whose id starts with the owner's prefix, which are the ones Claude made."""
        domain = str(domain or "").strip().lower()
        if domain and domain not in HELPER_DOMAINS:
            raise ToolError("domain must be one of: " + ", ".join(HELPER_DOMAINS) + ".")
        prefix = self.ctx.config.claude_prefix
        states = await self._visible_states_guarded()
        rows = [e for e in sorted(states) if domain_of(e) in HELPER_DOMAINS and (not domain or domain_of(e) == domain)]
        cap = self.ctx.config.max_results
        lines = [f"{len(rows)} helpers" + (f" (showing {cap})." if len(rows) > cap else ".")]
        lines += [self._line(states[e]) + (" | claude: yes" if e.split(".", 1)[1].startswith(prefix) else "") for e in rows[:cap]]
        return "\n".join(lines)

    # --------------------------------------------------------------------- todo
    @tool(tier="read", untrusted=True)
    async def list_todo_items(self, entity_id: str, status: str = "") -> str:
        """The items of one todo list (an entity like todo.shopping): summary, status (needs_action or completed), due date. Filter by status. To change items use call_service (todo.add_item and so on) if the owner allows it."""
        eid = await self._visible_of(entity_id, "todo")
        status = str(status or "").strip().lower()
        if status not in ("", "needs_action", "completed"):
            raise ToolError("status must be needs_action or completed.")
        result = await self._guard(self.ha.ws_result({"type": "todo/item/list", "entity_id": eid}, missing_ok=True))
        items = result.get("items") if isinstance(result, dict) else None
        if not isinstance(items, list):
            return "No such entity."
        items = [i for i in items if isinstance(i, dict) and (not status or i.get("status") == status)]
        cap = self.ctx.config.max_results
        return "\n".join([f"{len(items)} items in {eid}" + (f" (showing {cap})." if len(items) > cap else "."),
                          *(f"- {tx.clean(i.get('summary', ''), 200)} | {tx.clean(i.get('status', ''), 20)}" + (f" | due {tx.clean(i['due'], 40)}" if i.get("due") else "")
                            for i in items[:cap])])

    # ------------------------------------------------------------------ calendar
    @tool(tier="read", untrusted=True)
    async def get_calendar_events(self, entity_id: str, start: str = "", end: str = "", days: int = 7) -> str:
        """Events of one calendar (an entity like calendar.family) from start for days (default 7, at most 62), or between start and end (ISO 8601 times). Starts now if no start is given."""
        eid = await self._visible_of(entity_id, "calendar")
        now = datetime.now(UTC)
        begin = _when(start, "start", now)
        days = days if isinstance(days, int) and not isinstance(days, bool) and 0 < days <= 62 else 7
        stop = _when(end, "end", begin + timedelta(days=days))
        if stop <= begin:
            raise ToolError("start must be earlier than end.")
        if stop - begin > timedelta(days=62):
            raise ToolError("That window is longer than 62 days.")
        events = await self._guard(self.ha.calendar_events(eid, _iso(begin), _iso(stop)))
        cap = self.ctx.config.max_results

        def when(e, key):
            v = e.get(key)
            return tx.clean(v.get("dateTime") or v.get("date") or "", 40) if isinstance(v, dict) else tx.clean(v or "", 40)
        return "\n".join([f"{len(events)} events in {eid} from {_iso(begin)} to {_iso(stop)}" + (f" (showing {cap})." if len(events) > cap else "."),
                          *(f"- {when(e, 'start')} to {when(e, 'end')} | {tx.clean(e.get('summary', ''), 200)}" + (f" | {tx.clean(e['location'], 100)}" if e.get("location") else "")
                            for e in events[:cap])])

    # ---------------------------------------------------------------- statistics
    @tool(tier="read", untrusted=True)
    async def get_statistics(self, entity_id: str, period: str = "day", days: int = 7) -> str:
        """Long-term statistics (kept for years, unlike history) for one sensor: mean, min, max, sum or state per period. period is 5minute, hour, day, week or month. days is how far back (1 to 366). At most 100 rows."""
        eid = self._entity_id(entity_id)
        period = str(period or "").strip().lower()
        if period not in STAT_PERIODS:
            raise ToolError("period must be one of: " + ", ".join(STAT_PERIODS) + ".")
        days = days if isinstance(days, int) and not isinstance(days, bool) and 0 < days <= 366 else 7
        none = f"No statistics found for {eid}."
        if eid not in await self._visible_states_guarded():
            return none
        now = datetime.now(UTC)
        result = await self._guard(self.ha.ws_result({"type": "recorder/statistics_during_period", "start_time": _iso(now - timedelta(days=days)), "end_time": _iso(now),
                                                      "statistic_ids": [eid], "period": period, "types": ["mean", "min", "max", "sum", "state"]}))
        rows = result.get(eid) if isinstance(result, dict) else None
        if not rows:
            return none

        def stamp(v):
            return _iso(datetime.fromtimestamp(v / 1000, UTC)) if isinstance(v, (int, float)) and not isinstance(v, bool) else tx.clean(v or "", 40)
        keep = [r for r in rows if isinstance(r, dict)][-100:]
        out = [f"Statistics of {eid}, {period} periods over the last {days} days: {len(keep)} rows."]
        for r in keep:
            vals = " ".join(f"{k}={tx.clean(round(r[k], 3) if isinstance(r[k], float) else r[k], 30)}" for k in ("mean", "min", "max", "sum", "state") if r.get(k) is not None)
            out.append(f"- {stamp(r.get('start'))} | {vals}")
        return "\n".join(out)

    # ------------------------------------------------------------------- traces
    @tool(tier="read", untrusted=True)
    async def get_automation_traces(self, entity_id: str, run_id: str = "") -> str:
        """Why an automation did or did not run: its last runs (start, state, last step, error), or, with run_id from that list, the steps of one run. Needs the token's user to be an administrator. Output that names an entity this connector may not see is withheld."""
        eid = self._entity_id(entity_id)
        none = "No traces available."
        states = await self._visible_states_guarded()
        s = states.get(eid)
        attrs = s.get("attributes") if s and isinstance(s.get("attributes"), dict) else {}
        cid = attrs.get("id")
        if s is None or domain_of(eid) != "automation" or not isinstance(cid, str) or not ID_RE.fullmatch(cid):
            return none
        run_id = str(run_id or "").strip()
        if run_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id):
            raise ToolError("run_id is the short code shown by get_automation_traces without run_id.")
        if not run_id:
            runs = await self._guard(self.ha.ws_result({"type": "trace/list", "domain": "automation", "item_id": cid}, admin=True, missing_ok=True))
            runs = [r for r in runs if isinstance(r, dict)] if isinstance(runs, list) else []
            if not runs:
                return none
            lines = [f"{len(runs)} recent runs of {eid} (newest last):"]
            for r in runs[-20:]:
                ts = r.get("timestamp") if isinstance(r.get("timestamp"), dict) else {}
                lines.append(f"- run {tx.clean(r.get('run_id', ''), 40)} | {tx.clean(ts.get('start', ''), 40)} | {tx.clean(r.get('state', ''), 20)}/{tx.clean(r.get('script_execution', ''), 30)}"
                             + f" | last step {tx.clean(r.get('last_step', ''), 80)}" + (f" | error {tx.clean(r['error'], 200)}" if r.get("error") else ""))
        else:
            detail = await self._guard(self.ha.ws_result({"type": "trace/get", "domain": "automation", "item_id": cid, "run_id": run_id}, admin=True, missing_ok=True))
            trace = detail.get("trace") if isinstance(detail, dict) and isinstance(detail.get("trace"), dict) else None
            if not trace:
                return none
            lines = [f"Steps of run {run_id} of {eid}:"]
            for path, steps in list(trace.items())[:40]:
                for step in (steps if isinstance(steps, list) else [])[:3]:
                    if isinstance(step, dict):
                        lines.append(f"- {tx.clean(path, 80)} | {tx.clean(step.get('timestamp', ''), 40)}" + (f" | error {tx.clean(step['error'], 200)}" if step.get("error") else ""))
            if isinstance(detail.get("error"), str):
                lines.append(f"run error: {tx.clean(detail['error'], 300)}")
        text = "\n".join(lines)
        if self.policy.mentions_hidden(text, await self._all_domains()):
            return none  # the trace names something hidden: withheld whole, like a missing one
        return text

    # ------------------------------------------------------------ scripts, scenes
    async def _item_definition(self, kind: str, entity_id: str) -> str:
        eid = self._entity_id(entity_id)
        none = "No definition available."
        states = await self._visible_states_guarded()
        if eid not in states or domain_of(eid) != kind:
            return none
        cid = eid.split(".", 1)[1] if kind == "script" else (states[eid].get("attributes") or {}).get("id")
        if not isinstance(cid, str) or not ID_RE.fullmatch(cid):
            return none
        config = await self._guard(self.ha.config_item(kind, cid))
        known = await self._all_domains()  # every domain Home Assistant has, so a hidden domain's ids are still recognised
        problem = definition_problem(config, lambda t: self.policy.mentions_hidden(t, known)) if config is not None else "missing"
        if problem == "templates":  # the script is visible, so saying why it is not shown reveals nothing about what is hidden
            return "Not shown: this script contains templates, which this connector does not display."
        if problem:
            return none
        text = json.dumps(config, ensure_ascii=True, indent=1)
        return f"definition of {eid}:\n" + (text if len(text) <= MAX_JSON_CHARS else text[:MAX_JSON_CHARS] + "\n[truncated]")

    @tool(tier="read", untrusted=True)
    async def get_script_definition(self, entity_id: str) -> str:
        """Show the sequence of one script (needs the token's user to be an administrator). Definitions that contain templates or name something this connector may not see are not shown."""
        return await self._item_definition("script", entity_id)

    # ---------------------------------------------------------------- dashboards
    @tool(tier="read", untrusted=True)
    async def list_dashboards(self) -> str:
        """List the dashboards: url path, title and mode. The main dashboard has an empty url path."""
        rows = await self._guard(self.ha.ws_result({"type": "lovelace/dashboards/list"}))
        rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("url_path"), str)] if isinstance(rows, list) else []
        return "\n".join([f"{len(rows)} extra dashboards (the main dashboard has no url path).",
                          *(f"- {tx.clean(r['url_path'], 64)} | {tx.clean(r.get('title', ''), 80)} | {tx.clean(r.get('mode', ''), 20)}" for r in rows[:50])])

    @tool(tier="read", untrusted=True)
    async def get_dashboard(self, url_path: str = "") -> str:
        """One dashboard's configuration as JSON (url_path from list_dashboards; empty for the main one). A dashboard that names an entity this connector may not see is not shown."""
        url_path = str(url_path or "").strip().lower()
        if url_path and not URL_PATH_RE.fullmatch(url_path):
            raise ToolError("url_path is lower-case letters, digits, - and _ (as shown by list_dashboards).")
        none = "No dashboard available."
        payload = {"type": "lovelace/config", "force": False, **({"url_path": url_path} if url_path else {})}
        config = await self._guard(self.ha.ws_result(payload, missing_ok=True))
        if not isinstance(config, dict):
            return none
        text = json.dumps(config, ensure_ascii=True, indent=1)
        if self.policy.mentions_hidden(text, await self._all_domains()):
            return none
        return f"dashboard {url_path or '(main)'}:\n" + (text if len(text) <= MAX_JSON_CHARS else text[:MAX_JSON_CHARS] + "\n[truncated]")

    @tool(tier="read", untrusted=True)
    async def list_blueprints(self, domain: str = "automation") -> str:
        """List the blueprints of a domain (automation or script): path and name."""
        domain = str(domain or "").strip().lower()
        if domain not in BLUEPRINT_DOMAINS:
            raise ToolError("domain must be automation or script.")
        result = await self._guard(self.ha.ws_result({"type": "blueprint/list", "domain": domain}))
        rows = sorted(result.items()) if isinstance(result, dict) else []
        return "\n".join([f"{len(rows)} {domain} blueprints.", *(f"- {tx.clean(p, 120)} | {tx.clean((v.get('metadata') or {}).get('name', '') if isinstance(v, dict) else '', 120)}" for p, v in rows[:100])])

    # ----------------------------------------------------------------- templates
    @tool(tier="read", untrusted=True)
    async def render_template(self, template: str) -> str:
        """Render one Home Assistant template (for example {{ states('sensor.kitchen_temperature') }}) and return the text. A template can read any entity, so this only works when the owner has set no hiding rule at all (entity_allowlist, entity_denylist and domain_denylist all empty)."""
        cfg = self.ctx.config
        if cfg.entity_allowlist or cfg.entity_denylist or cfg.domain_denylist:
            raise ToolError("render_template is off while any of entity_allowlist, entity_denylist or domain_denylist is set, because a template can read entities those lists hide. "
                            "The owner can clear all three to turn it on.")
        template = str(template or "")
        if not template.strip() or len(template) > 2000 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", template):
            raise ToolError("The template must be 1 to 2000 characters, with no control characters.")
        out = await self._guard(self.ha.render_template(template))
        return tx.clean(out, 2000) or "(empty result)"

    # ------------------------------------------------------------------- updates
    @tool(tier="read", untrusted=True)
    async def list_updates(self) -> str:
        """List the visible update entities: what is installed, what is the latest, and whether an update is available."""
        states = await self._visible_states_guarded()
        rows = [(e, s) for e, s in sorted(states.items()) if domain_of(e) == "update"]
        lines = [f"{len(rows)} update entities, {sum(1 for _, s in rows if s.get('state') == 'on')} with an update available."]
        for e, s in rows[: self.ctx.config.max_results]:
            a = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
            lines.append(f"- {e} | {self._name(s) or '-'} | {'update available' if s.get('state') == 'on' else tx.clean(s.get('state', ''), 20)} | installed {tx.clean(a.get('installed_version') or '-', 40)}"
                         f" | latest {tx.clean(a.get('latest_version') or '-', 40)}")
        return "\n".join(lines)

    # -------------------------------------------------------- zones, energy, assist
    @tool(tier="read", untrusted=True)
    async def list_zones(self) -> str:
        """List the zones: name, radius, and how many people are in each. Positions are never shown."""
        states = await self._visible_states_guarded()
        rows = [(e, s) for e, s in sorted(states.items()) if domain_of(e) == "zone"]
        lines = [f"{len(rows)} zones."]
        for e, s in rows[: self.ctx.config.max_results]:
            a = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
            lines.append(f"- {e} | {self._name(s) or '-'} | {tx.clean(s.get('state', ''), 10)} people | radius {tx.clean(a.get('radius', '?'), 10)} m" + (" | passive" if a.get("passive") else ""))
        return "\n".join(lines)

    @tool(tier="read", untrusted=True)
    async def get_energy_prefs(self) -> str:
        """The Energy dashboard's settings: which sensors are the grid, solar, battery and individual devices. Shown only if it names no entity this connector may not see."""
        prefs = await self._guard(self.ha.ws_result({"type": "energy/get_prefs"}, missing_ok=True))
        if not isinstance(prefs, dict):
            return "No energy settings available."
        text = json.dumps(prefs, ensure_ascii=True, indent=1)
        if self.policy.mentions_hidden(text, await self._all_domains()):
            return "No energy settings available."
        return "energy settings:\n" + (text if len(text) <= MAX_JSON_CHARS else text[:MAX_JSON_CHARS] + "\n[truncated]")

    @tool(tier="read", untrusted=True)
    async def list_assist_pipelines(self) -> str:
        """List the voice assistant (Assist) pipelines: name, language and which conversation, speech-to-text and text-to-speech engines each uses. An engine this connector may not see is not named."""
        result = await self._guard(self.ha.ws_result({"type": "assist_pipeline/pipeline/list"}))
        pipelines = result.get("pipelines") if isinstance(result, dict) else None
        pipelines = [p for p in pipelines if isinstance(p, dict)] if isinstance(pipelines, list) else []
        preferred = result.get("preferred_pipeline") if isinstance(result, dict) else None
        known = await self._all_domains()

        def engine(v):
            return tx.clean(v, 60) if isinstance(v, str) and not self.policy.mentions_hidden(v, known) else "-"
        return "\n".join([f"{len(pipelines)} pipelines.", *(f"- {tx.clean(p.get('name', ''), 60)} | {tx.clean(p.get('language', ''), 10)} | conversation {engine(p.get('conversation_engine'))} | stt {engine(p.get('stt_engine'))} | tts {engine(p.get('tts_engine'))}"
                                                           + (" | preferred" if p.get("id") == preferred else "") for p in pipelines[:20])])

    # ---------------------------------------------------------------- references
    @tool(tier="read", untrusted=True)
    async def find_references(self, entity_id: str) -> str:
        """Find where one visible entity is used: the automations, scripts and scenes whose stored definition names it (up to 60 are looked at). Useful before renaming or deleting something. Needs the token's user to be an administrator."""
        eid = self._entity_id(entity_id)
        none = "No references found (or that entity is not visible to this connector)."
        states = await self._visible_states_guarded()
        if eid not in states:
            return none  # hidden and missing look the same
        items: list[tuple[str, str, str]] = []  # (kind, config id, entity)
        for e, s in sorted(states.items()):
            a = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
            d = domain_of(e)
            if d == "automation" and isinstance(a.get("id"), str) and ID_RE.fullmatch(a["id"]):
                items.append(("automation", a["id"], e))
            elif d == "script":
                items.append(("script", e.split(".", 1)[1], e))
            elif d == "scene" and isinstance(a.get("id"), str) and ID_RE.fullmatch(a["id"]):
                items.append(("scene", a["id"], e))
        looked = items[:60]
        found = []
        for kind, cid, e in looked:
            config = await self._guard(self.ha.config_item(kind, cid) if kind != "automation" else self.ha.automation_config(cid))
            if config is not None and eid in json.dumps(config).lower():
                found.append(f"- {kind} {e} | {self._name(states[e]) or '-'}")
        head = f"{len(found)} places use {eid}" + (f" (only the first {len(looked)} of {len(items)} automations, scripts and scenes were looked at)." if len(items) > len(looked) else ".")
        return "\n".join([head, *found]) if found else none + (f" (only the first {len(looked)} of {len(items)} were looked at)" if len(items) > len(looked) else "")
