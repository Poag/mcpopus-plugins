"""Write tools for scripts, scenes, labels and several actions at once (design section 9f, release 0.10.0).

Everything Claude creates here starts with the owner's prefix, and only items with that prefix can be changed, removed or run by these tools.
What a script or scene may do is checked when it is saved AND again every time it is run, against the settings in force then.
"""

from __future__ import annotations

import asyncio
import re
import time

from mcpopus.plugin import ToolError, tool

from . import text as tx
from .automations import ID_BODY, Context, DefinitionError, build_scene, build_script, stored_sequence_problem
from .helpers import KINDS
from .policy import check_service_data, domain_of, writable

MAX_BULK = 10


class WriteTools:
    """Mixed into the plugin; uses its policy, lists, rate limit, ha client and text helpers."""

    def _context(self, states: dict[str, dict]) -> Context:
        cfg = self.ctx.config
        allowed = tuple(sv for sv in cfg.allowed_services if self.policy.service_allowed(sv, tuple(cfg.allowed_services)))
        return Context(self.policy.visible, lambda e: e in states, lambda e: writable(self.policy, self.write_allow, e), allowed, self.policy.hidden_by,
                       self._own_services(), self._own_entity)

    def _claude_id(self, value: str, what: str) -> str:
        cid = str(value or "").strip().lower()
        prefix = self.ctx.config.claude_prefix
        if not re.fullmatch(re.escape(prefix) + ID_BODY, cid):
            raise ToolError(f"{what} must start with {prefix} followed by 1 to 40 lower-case letters, digits or underscores (for example {prefix}evening_lights). "
                            f"Only items whose id starts that way can be created, changed, run or deleted by this connector.")
        return cid

    def _take_write_slots(self, n: int) -> None:
        cfg = self.ctx.config
        now = time.monotonic()
        while self._write_times and now - self._write_times[0] > 60:
            self._write_times.popleft()
        if len(self._write_times) + n > cfg.max_writes_per_minute:
            raise ToolError(f"That would be more than {cfg.max_writes_per_minute} service calls in a minute (the max_writes_per_minute setting). Wait and try again, or send fewer.")
        self._write_times.extend([now] * n)

    def _count(self, name: str) -> None:
        stats = getattr(self.ctx, "stats", None)
        if stats is not None:
            stats.count(name, 1)

    async def _entity_for(self, kind: str, cid: str, states: dict[str, dict]) -> str:
        """The entity of a saved script or scene: the script's own key, or the scene whose id attribute matches."""
        if kind == "script":
            return f"script.{cid}" if f"script.{cid}" in states else ""
        for e, st in states.items():
            a = st.get("attributes") if isinstance(st.get("attributes"), dict) else {}
            if domain_of(e) == "scene" and a.get("id") == cid:
                return e
        return ""

    async def _wait_for_entity(self, kind: str, cid: str) -> str:
        for _ in range(6):  # Home Assistant reloads and gives the new item an entity a moment later
            states = {s["entity_id"]: s for s in await self._guard(self.ha.states(fresh=True)) if self.policy.visible(s["entity_id"])}
            found = await self._entity_for(kind, cid, states)
            if found:
                return found
            await asyncio.sleep(0.5)
        return ""

    # -------------------------------------------------------------------- scripts
    @tool(tier="write", untrusted=True)
    async def save_script(self, script_id: str, alias: str, actions: list[dict], description: str = "", mode: str = "single") -> str:
        """Create or replace a script whose id starts with the owner's prefix (default claude_). A script is a list of actions run in order, when something runs it: an allowed service on one allowed entity, or a delay. Actions are like {"service": "light.turn_on", "entity_id": "light.porch", "data": {"brightness": 120}} or {"delay": "00:00:10"}. No templates. Run it with run_script (if the owner allows that tool). Needs the token's user to be an administrator."""
        cid = self._claude_id(script_id, "script_id")
        states = await self._visible_states_guarded()
        try:
            config = build_script(alias, description, mode, actions, self._context(states))
        except DefinitionError as e:
            raise ToolError(str(e)) from None
        for e, st in states.items():
            if domain_of(e) == "script" and self._name(st).casefold() == config["alias"].casefold() and e != f"script.{cid}":
                raise ToolError("A script with that name already exists. Choose a different alias.")
        existing = await self._guard(self.ha.config_item("script", cid))
        self._take_write_slot()
        await self._guard(self.ha.save_config_item("script", cid, config))
        self.ctx.logger.info("script saved: %s (%s)", cid, "updated" if existing is not None else "created")
        self._count("script_saves")
        entity = await self._wait_for_entity("script", cid)
        return "\n".join([f"{'Updated' if existing is not None else 'Created'} script {cid} ({tx.clean(config['alias'], 100)}).",
                          f"entity: {entity or 'not visible yet (Home Assistant is still reloading)'}",
                          f"{len(config['sequence'])} action(s), mode {config['mode']}.",
                          "It does nothing until it is run. run_script runs it, and every run is checked again against the owner's lists as they are then."])

    @tool(tier="admin")
    async def delete_script(self, script_id: str) -> str:
        """Delete a script whose id starts with the owner's prefix (default claude_). Others cannot be deleted. This cannot be undone."""
        cid = self._claude_id(script_id, "script_id")
        if await self._guard(self.ha.config_item("script", cid)) is None:
            return "No such script."
        self._take_write_slot()
        await self._guard(self.ha.delete_config_item("script", cid))
        self.ctx.logger.info("script deleted: %s", cid)
        self._count("script_deletes")
        return f"Deleted script {cid}."

    @tool(tier="write", untrusted=True)
    async def run_script(self, script_id: str) -> str:
        """Run one script whose id starts with the owner's prefix (default claude_). Before it runs, every step is checked again against the owner's allowed services and write list as they are now; a script that is no longer allowed is not run. Returns the script's state before and after."""
        cid = self._claude_id(script_id, "script_id")
        states = await self._visible_states_guarded()
        eid = f"script.{cid}"
        if eid not in states:
            return self._refuse("No such script.")
        config = await self._guard(self.ha.config_item("script", cid))
        if config is None:
            return self._refuse("No such script.")
        problem = stored_sequence_problem(config.get("sequence"), self._context(states))
        if problem:
            return self._refuse(f"That script is not allowed to run now: {problem}")
        before = await self._guard(self.ha.state(eid))
        self._take_write_slot()
        await self._guard(self.ha.call_service("script", "turn_on", {"entity_id": eid}))
        after = await self._guard(self.ha.state(eid))
        self.ctx.logger.info("script run: %s", eid)
        self._count("service_calls")
        return "\n".join([f"Ran {eid}.", f"script state before: {self._brief(before) if before else 'unknown'}", f"script state after: {self._brief(after) if after else 'unknown'} (the script itself, not what it changes: its actions follow, check the entities with get_entity)",
                          "A script's actions can take a moment; check with get_entity or the logbook."])

    # --------------------------------------------------------------------- scenes
    @tool(tier="write", untrusted=True)
    async def save_scene(self, scene_id: str, name: str, entities: dict) -> str:
        """Create or replace a scene whose id starts with the owner's prefix (default claude_). entities maps up to ten entity ids to a state, on or off, with optional brightness (0 to 255), color_temp_kelvin, rgb_color [r, g, b] or temperature, like {"light.kitchen": {"state": "on", "brightness": 120}, "switch.fan": {"state": "off"}}. Activating the scene calls turn_on or turn_off on each entity, so each entity must be on the write list and that service in allowed_services. Needs the token's user to be an administrator."""
        cid = self._claude_id(scene_id, "scene_id")
        states = await self._visible_states_guarded()
        try:
            config = build_scene(name, entities, self._context(states))
        except DefinitionError as e:
            raise ToolError(str(e)) from None
        for e, st in states.items():
            a = st.get("attributes") if isinstance(st.get("attributes"), dict) else {}
            if domain_of(e) == "scene" and self._name(st).casefold() == config["name"].casefold() and a.get("id") != cid:
                raise ToolError("A scene with that name already exists. Choose a different name.")
        existing = await self._guard(self.ha.config_item("scene", cid))
        self._take_write_slot()
        await self._guard(self.ha.save_config_item("scene", cid, {"id": cid, **config}))
        self.ctx.logger.info("scene saved: %s (%s)", cid, "updated" if existing is not None else "created")
        self._count("scene_saves")
        entity = await self._wait_for_entity("scene", cid)
        return "\n".join([f"{'Updated' if existing is not None else 'Created'} scene {cid} ({tx.clean(config['name'], 100)}).",
                          f"entity: {entity or 'not visible yet (Home Assistant is still reloading)'}",
                          f"{len(config['entities'])} {'entity' if len(config['entities']) == 1 else 'entities'}. activate_scene applies it, checked again against the owner's lists as they are then."])

    @tool(tier="admin")
    async def delete_scene(self, scene_id: str) -> str:
        """Delete a scene whose id starts with the owner's prefix (default claude_). Others cannot be deleted. This cannot be undone."""
        cid = self._claude_id(scene_id, "scene_id")
        if await self._guard(self.ha.config_item("scene", cid)) is None:
            return "No such scene."
        self._take_write_slot()
        await self._guard(self.ha.delete_config_item("scene", cid))
        self.ctx.logger.info("scene deleted: %s", cid)
        self._count("scene_deletes")
        return f"Deleted scene {cid}."

    @tool(tier="write", untrusted=True)
    async def activate_scene(self, scene_id: str) -> str:
        """Activate one scene whose id starts with the owner's prefix (default claude_). Before it runs, each entity is checked again against the owner's lists as they are now; a scene that is no longer allowed is not activated."""
        cid = self._claude_id(scene_id, "scene_id")
        states = await self._visible_states_guarded()
        config = await self._guard(self.ha.config_item("scene", cid))
        eid = await self._entity_for("scene", cid, states)
        if config is None or not eid:
            return self._refuse("No such scene.")
        try:
            build_scene(config.get("name"), config.get("entities"), self._context(states))
        except DefinitionError as e:
            return self._refuse(f"That scene is not allowed to run now: {e}")
        self._take_write_slot()
        await self._guard(self.ha.call_service("scene", "turn_on", {"entity_id": eid}))
        self.ctx.logger.info("scene activated: %s", eid)
        self._count("service_calls")
        return f"Activated {eid} ({len(config['entities'])} {'entity' if len(config['entities']) == 1 else 'entities'}). Check the entities with get_states; a device can take a moment to report."

    # ----------------------------------------------------------------- bulk control
    @tool(tier="write", untrusted=True)
    async def bulk_control(self, calls: list[dict]) -> str:
        """Make up to 10 service calls in one request, each like call_service: {"domain": "light", "service": "turn_off", "entity_id": "light.kitchen", "data": {}}. Every call is checked against the owner's lists BEFORE the first is made, so either they are all allowed or none is made. They then run one after another; if one fails, the rest are not made and the result says which ran."""
        if not isinstance(calls, list) or not 1 <= len(calls) <= MAX_BULK:
            raise ToolError(f"Give one to {MAX_BULK} calls, each with domain, service, entity_id and optionally data.")
        prepared = []
        for n, c in enumerate(calls, 1):
            if not isinstance(c, dict) or set(c) - {"domain", "service", "entity_id", "data"}:
                raise ToolError(f"Call {n}: each call has only domain, service, entity_id and optionally data.")
            try:
                prepared.append((*await self._prepare_call(c.get("domain"), c.get("service"), c.get("entity_id"), c.get("data")), c.get("data")))
            except ToolError as e:
                raise ToolError(f"Call {n} is not allowed, so nothing was done: {e}") from None
        self._take_write_slots(len(prepared))
        lines = []
        for n, (d, sv, eid, before, data) in enumerate(prepared, 1):
            try:
                await self.ha.call_service(d, sv, {**(data or {}), "entity_id": eid})
            except Exception as e:  # noqa: BLE001 - report which calls ran, then stop
                done = ", ".join(f"{p[0]}.{p[1]} on {p[2]}" for p in prepared[: n - 1]) or "none"
                raise ToolError(f"Call {n} ({d}.{sv} on {eid}) failed: {e}. Ran before it: {done}. The rest were not made.") from None
            after = await self._guard(self.ha.state(eid))
            self.ctx.logger.info("service called: %s.%s on %s", d, sv, eid)
            self._count("service_calls")
            lines.append(f"{n}. {d}.{sv} on {eid}: {self._brief(before)} -> {self._brief(after) if after else 'unknown'}")
        return "\n".join([f"Made {len(lines)} call{'' if len(lines) == 1 else 's'}.", *lines])

    # ---------------------------------------------------------------------- labels
    def _prefixed_name(self, name: str, what: str) -> str:
        """A name Claude may give to a label, area, floor or zone: it must start with the owner's prefix, so Claude's items are clearly Claude's."""
        name = str(name or "").strip()
        prefix = self.ctx.config.claude_prefix
        if not name.lower().startswith(prefix) or len(name) > 60 or len(name) <= len(prefix) or re.search(r"[\x00-\x1f\x7f]", name) or "{{" in name or "{%" in name:
            raise ToolError(f"{'An' if what[0] in 'aeiou' else 'A'} {what}'s name must start with {prefix} (so it is clearly Claude's), have something after it, be at most 60 characters, and have no control characters or templates.")
        return name

    def _label_name(self, name: str) -> str:
        return self._prefixed_name(name, "label")

    @tool(tier="write", untrusted=True)
    async def save_label(self, name: str, description: str = "") -> str:
        """Create a label whose name starts with the owner's prefix (default claude_). Labels group entities, devices and areas in Home Assistant; this tool only creates the label, it does not put anything in it. Needs the token's user to be an administrator."""
        name = self._label_name(name)
        description = str(description or "").strip()
        if len(description) > 200 or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", description):
            raise ToolError("description is up to 200 characters with no control characters.")
        reg = await self._guard(self.ha.registry())
        if any(n.casefold() == name.casefold() for n in reg.labels.values()):
            raise ToolError("A label with that name already exists.")
        self._take_write_slot()
        made = await self._guard(self.ha.ws_result({"type": "config/label_registry/create", "name": name, **({"description": description} if description else {})}, admin=True))
        label_id = made.get("label_id") if isinstance(made, dict) else None
        self.ctx.logger.info("label created: %s", label_id)
        self._count("label_saves")
        return f"Created the label {tx.clean(name, 80)} (id {tx.clean(label_id or 'unknown', 60)})."

    @tool(tier="admin")
    async def delete_label(self, label_id: str) -> str:
        """Delete a label whose name starts with the owner's prefix (default claude_). Others cannot be deleted. Anything carrying the label simply loses it."""
        lid = str(label_id or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9_]{1,80}", lid):
            raise ToolError("label_id is as shown by list_labels.")
        reg = await self._guard(self.ha.registry())
        if lid not in reg.labels or not reg.labels[lid].lower().startswith(self.ctx.config.claude_prefix):
            return self._refuse("No such label that this connector may delete (only labels named with the owner's prefix can be deleted).")
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "config/label_registry/delete", "label_id": lid}, admin=True))
        self.ctx.logger.info("label deleted: %s", lid)
        self._count("label_deletes")
        return f"Deleted the label {lid}."

    # ---------------------------------------------------------------- helpers
    @tool(tier="admin")
    async def delete_helper(self, entity_id: str) -> str:
        """Delete a helper that Claude created: its id starts with the owner's prefix AND it is in the owner's helpers category. A helper the owner made, even one named with the prefix, is not deletable here. Anything that uses the helper (automations, scripts, dashboards) will then show it as missing. This cannot be undone. Needs the token's user to be an administrator."""
        cfg = self.ctx.config
        eid = self._entity_id(entity_id)
        kind = domain_of(eid)
        refuse = "No such helper that this connector may delete (only helpers Claude created: named with the owner's prefix and in the owner's helpers category)."
        if kind not in KINDS:
            raise ToolError("entity_id must be a helper: " + ", ".join(KINDS) + ".")
        if not cfg.claude_category or not eid.split(".", 1)[1].startswith(cfg.claude_prefix):
            return self._refuse(refuse)
        if eid not in await self._visible_states_guarded():
            return self._refuse(refuse)  # hidden, missing and not Claude's all give one answer
        reg = await self._guard(self.ha.registry())
        category = reg.helper_categories.get(reg.entity_helper_category.get(eid, ""), "")
        if category.casefold() != cfg.claude_category.casefold():
            return self._refuse(refuse)
        entry = await self._guard(self.ha.ws_result({"type": "config/entity_registry/get", "entity_id": eid}, missing_ok=True))
        item_id = entry.get("unique_id") if isinstance(entry, dict) else None
        if not isinstance(item_id, str) or not re.fullmatch(r"[a-z0-9_]{1,128}", item_id):
            return self._refuse(refuse)
        items = await self._guard(self.ha.ws_result({"type": f"{kind}/list"}, admin=True))
        if not isinstance(items, list) or not any(isinstance(i, dict) and i.get("id") == item_id for i in items):
            return self._refuse(refuse)  # a helper defined in YAML cannot be deleted this way
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": f"{kind}/delete", f"{kind}_id": item_id}, admin=True))
        self.ctx.logger.info("helper deleted: %s", eid)
        self._count("helper_deletes")
        return f"Deleted the helper {eid}. Anything that used it will now show it as missing."

    # ----------------------------------------------------------------- events
    @tool(tier="write", untrusted=True)
    async def fire_event(self, event_type: str, data: dict | None = None) -> str:
        """Fire one event on Home Assistant's event bus, for an automation of the owner's to react to. The event type must start with the owner's prefix (default claude_), for example claude_movie_night. data is optional: up to 10 simple fields (text, numbers, true or false), no entity ids and no templates. Needs the token's user to be an administrator."""
        cfg = self.ctx.config
        et = str(event_type or "").strip().lower()
        if not re.fullmatch(re.escape(cfg.claude_prefix) + ID_BODY, et):
            raise ToolError(f"event_type must start with {cfg.claude_prefix} followed by 1 to 40 lower-case letters, digits or underscores (for example {cfg.claude_prefix}movie_night). "
                            "Only events named that way can be fired by this connector, so it cannot imitate Home Assistant's own events.")
        data = {} if data is None else data
        problem = check_service_data(data, "")
        if problem:
            raise ToolError(problem.replace("data may not name targets (entity_id, area_id, device_id, label_id, floor_id or target). Use the entity_id argument for the one entity to change.", "data may not name targets."))
        if any(isinstance(v, (dict, list)) or (isinstance(v, str) and ("{{" in v or "{%" in v)) for v in data.values()):
            raise ToolError("data holds simple values only (text, numbers, true or false), with no templates.")
        self._take_write_slot()
        await self._guard(self.ha.fire_event(et, data))
        self.ctx.logger.info("event fired: %s", et)
        self._count("events_fired")
        return f"Fired the event {et}" + (f" with {len(data)} field(s)." if data else ".") + " Whether anything reacted depends on the owner's automations; check list_automations or the logbook."

    # ------------------------------------------------- areas, floors and zones
    def _is_claudes(self, name: str) -> bool:
        return str(name or "").casefold().startswith(self.ctx.config.claude_prefix.casefold())

    @staticmethod
    def _code(value: str, what: str) -> str:
        v = str(value or "").strip().lower()
        if v and not re.fullmatch(r"[a-z0-9_]{1,80}", v):
            raise ToolError(f"{what} is as shown by the list tools (lower-case letters, digits and underscores).")
        return v

    @tool(tier="write", untrusted=True)
    async def save_area(self, name: str, area_id: str = "", floor_id: str = "") -> str:
        """Create an area, or with area_id rename or move one. Its name must start with the owner's prefix (default claude_), and only areas already named that way can be changed, so the owner's own areas are never touched. floor_id (from list_floors) puts it on a floor. Needs the token's user to be an administrator."""
        name, area_id, floor_id = self._prefixed_name(name, "area"), self._code(area_id, "area_id"), self._code(floor_id, "floor_id")
        reg = await self._guard(self.ha.registry())
        if floor_id and floor_id not in reg.floors:
            raise ToolError("No such floor. Use an id from list_floors.")
        if area_id and (area_id not in reg.areas or not self._is_claudes(reg.areas[area_id])):
            return self._refuse("No such area that this connector may change (only areas named with the owner's prefix can be changed).")
        if any(n.casefold() == name.casefold() and a != area_id for a, n in reg.areas.items()):
            raise ToolError("An area with that name already exists.")
        self._take_write_slot()
        extra = {"floor_id": floor_id} if floor_id else {}
        made = await self._guard(self.ha.ws_result({"type": "config/area_registry/update", "area_id": area_id, "name": name, **extra} if area_id
                                                   else {"type": "config/area_registry/create", "name": name, **extra}, admin=True))
        self.ctx.logger.info("area %s: %s", "updated" if area_id else "created", name)
        self._count("area_saves")
        shown = made.get("area_id") if isinstance(made, dict) else area_id
        return f"{'Updated' if area_id else 'Created'} the area {tx.clean(name, 80)} (id {tx.clean(shown or 'unknown', 60)})."

    @tool(tier="admin")
    async def delete_area(self, area_id: str) -> str:
        """Delete an area whose name starts with the owner's prefix (default claude_). Others cannot be deleted. Entities and devices in it are left without an area. Needs the token's user to be an administrator."""
        aid = self._code(area_id, "area_id")
        reg = await self._guard(self.ha.registry())
        if not aid or aid not in reg.areas or not self._is_claudes(reg.areas[aid]):
            return self._refuse("No such area that this connector may delete (only areas named with the owner's prefix can be deleted).")
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "config/area_registry/delete", "area_id": aid}, admin=True))
        self.ctx.logger.info("area deleted: %s", aid)
        self._count("area_deletes")
        return f"Deleted the area {aid}."

    @tool(tier="write", untrusted=True)
    async def save_floor(self, name: str, floor_id: str = "", level: int | bool | str | None = None) -> str:
        """Create a floor, or with floor_id rename one. Its name must start with the owner's prefix (default claude_), and only floors already named that way can be changed. level is the storey number (0 is ground, -1 is a basement). Needs the token's user to be an administrator."""
        name, floor_id = self._prefixed_name(name, "floor"), self._code(floor_id, "floor_id")
        if level is not None and (isinstance(level, bool) or not isinstance(level, int) or not -20 <= level <= 200):
            raise ToolError("level is a whole number from -20 to 200.")
        reg = await self._guard(self.ha.registry())
        if floor_id and (floor_id not in reg.floors or not self._is_claudes(reg.floors[floor_id]["name"])):
            return self._refuse("No such floor that this connector may change (only floors named with the owner's prefix can be changed).")
        if any(f["name"].casefold() == name.casefold() and i != floor_id for i, f in reg.floors.items()):
            raise ToolError("A floor with that name already exists.")
        self._take_write_slot()
        extra = {"level": level} if level is not None else {}
        made = await self._guard(self.ha.ws_result({"type": "config/floor_registry/update", "floor_id": floor_id, "name": name, **extra} if floor_id
                                                   else {"type": "config/floor_registry/create", "name": name, **extra}, admin=True))
        self.ctx.logger.info("floor %s: %s", "updated" if floor_id else "created", name)
        self._count("floor_saves")
        shown = made.get("floor_id") if isinstance(made, dict) else floor_id
        return f"{'Updated' if floor_id else 'Created'} the floor {tx.clean(name, 80)} (id {tx.clean(shown or 'unknown', 60)})."

    @tool(tier="admin")
    async def delete_floor(self, floor_id: str) -> str:
        """Delete a floor whose name starts with the owner's prefix (default claude_). Others cannot be deleted. Areas on it are kept, with no floor. Needs the token's user to be an administrator."""
        fid = self._code(floor_id, "floor_id")
        reg = await self._guard(self.ha.registry())
        if not fid or fid not in reg.floors or not self._is_claudes(reg.floors[fid]["name"]):
            return self._refuse("No such floor that this connector may delete (only floors named with the owner's prefix can be deleted).")
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "config/floor_registry/delete", "floor_id": fid}, admin=True))
        self.ctx.logger.info("floor deleted: %s", fid)
        self._count("floor_deletes")
        return f"Deleted the floor {fid}."

    async def _own_zones(self) -> dict[str, dict]:
        zones = await self._guard(self.ha.ws_result({"type": "zone/list"}, admin=True))
        return {z["id"]: z for z in zones if isinstance(z, dict) and isinstance(z.get("id"), str)} if isinstance(zones, list) else {}

    @tool(tier="write", untrusted=True)
    async def save_zone(self, name: str, latitude: float | bool | str, longitude: float | bool | str, radius: float | bool | str = 100, passive: bool | int | str = False, zone_id: str = "") -> str:  # wide types: the MCP layer would turn true or "yes" into a number or boolean
        """Create a zone, or with zone_id change one. Its name must start with the owner's prefix (default claude_), and only zones already named that way can be changed. radius is in metres (1 to 10000). The position is never shown back by any tool. Creating a zone does not create anything that reacts to it. Needs the token's user to be an administrator."""
        name, zone_id = self._prefixed_name(name, "zone"), self._code(zone_id, "zone_id")
        for v, what, lim in ((latitude, "latitude", 90), (longitude, "longitude", 180)):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or abs(v) > lim:
                raise ToolError(f"{what} is a number between -{lim} and {lim}.")
        if isinstance(radius, bool) or not isinstance(radius, (int, float)) or not 1 <= radius <= 10_000:
            raise ToolError("radius is a number of metres from 1 to 10000.")
        if not isinstance(passive, bool):
            raise ToolError("passive must be true or false.")
        zones = await self._own_zones()
        if zone_id and (zone_id not in zones or not self._is_claudes(zones[zone_id].get("name", ""))):
            return self._refuse("No such zone that this connector may change (only zones named with the owner's prefix can be changed).")
        if any(str(z.get("name", "")).casefold() == name.casefold() and i != zone_id for i, z in zones.items()):
            raise ToolError("A zone with that name already exists.")
        fields = {"name": name, "latitude": latitude, "longitude": longitude, "radius": radius, "passive": passive}
        self._take_write_slot()
        made = await self._guard(self.ha.ws_result({"type": "zone/update", "zone_id": zone_id, **fields} if zone_id else {"type": "zone/create", **fields}, admin=True))
        self.ctx.logger.info("zone %s: %s", "updated" if zone_id else "created", name)
        self._count("zone_saves")
        shown = made.get("id") if isinstance(made, dict) else zone_id
        return f"{'Updated' if zone_id else 'Created'} the zone {tx.clean(name, 80)} (id {tx.clean(shown or 'unknown', 60)}), radius {radius:g} m."

    @tool(tier="admin")
    async def delete_zone(self, zone_id: str) -> str:
        """Delete a zone whose name starts with the owner's prefix (default claude_). Others cannot be deleted. Automations that use it will no longer match. Needs the token's user to be an administrator."""
        zid = self._code(zone_id, "zone_id")
        zones = await self._own_zones()
        if not zid or zid not in zones or not self._is_claudes(zones[zid].get("name", "")):
            return self._refuse("No such zone that this connector may delete (only zones named with the owner's prefix can be deleted).")
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "zone/delete", "zone_id": zid}, admin=True))
        self.ctx.logger.info("zone deleted: %s", zid)
        self._count("zone_deletes")
        return f"Deleted the zone {zid}."
