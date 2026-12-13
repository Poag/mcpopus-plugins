"""Dashboards and entity names, inside Claude's own namespace (design 9g, release 0.15.0)."""

from __future__ import annotations

import re

from mcpopus.plugin import ToolError, tool

from . import text as tx
from .automations import Context, DefinitionError
from .dashboards import PATH_RE, build_dashboard
from .policy import domain_of


class UiTools:
    """Mixed into the plugin; uses its policy, rate limit, ha client and text helpers."""

    def _dashboard_path(self, dashboard_id: str) -> str:
        body = str(dashboard_id or "").strip().lower()
        if not PATH_RE.fullmatch(body) or len(body) > 40:
            raise ToolError("dashboard_id is 1 to 40 lower-case letters, digits and hyphens (for example movie-night).")
        prefix = self.ctx.config.claude_prefix.rstrip("_").replace("_", "-")  # Home Assistant needs a hyphen in a dashboard's address
        return f"{prefix}-{body}"

    @tool(tier="write", untrusted=True)
    async def save_dashboard(self, dashboard_id: str, title: str, views: list[dict]) -> str:
        """Create or replace a dashboard whose address starts with the owner's prefix (default claude-, for example claude-movie-night). title is its name in the sidebar. views is up to 5 views like {"title": "Lights", "cards": [{"type": "entities", "title": "Downstairs", "entities": ["light.kitchen"]}]}. Card types: entities, glance (entities), tile and thermostat (entity), gauge (entity, min, max), history-graph (entities, hours_to_show), markdown (content, no templates). Only visible entities; no actions or custom cards. Needs the token's user to be an administrator."""
        up = self._dashboard_path(dashboard_id)
        title = str(title or "").strip()
        if not title or len(title) > 60 or re.search(r"[\x00-\x1f\x7f]", title) or "{{" in title or "{%" in title:
            raise ToolError("title is 1 to 60 characters with no control characters or templates.")
        states = await self._visible_states_guarded()
        try:
            config = build_dashboard(views, Context(self.policy.visible, lambda e: e in states, lambda e: False, (), self.policy.hidden_by))
        except DefinitionError as e:
            raise ToolError(str(e)) from None
        existing = await self._guard(self.ha.ws_result({"type": "lovelace/dashboards/list"}, admin=True))
        mine = next((d for d in existing if isinstance(d, dict) and d.get("url_path") == up), None) if isinstance(existing, list) else None
        self._take_write_slot()
        payloads = []
        if mine is None:
            payloads.append({"type": "lovelace/dashboards/create", "url_path": up, "title": title, "mode": "storage", "show_in_sidebar": True, "require_admin": False})
        elif mine.get("title") != title and isinstance(mine.get("id"), str):
            payloads.append({"type": "lovelace/dashboards/update", "dashboard_id": mine["id"], "title": title})
        payloads.append({"type": "lovelace/config/save", "url_path": up, "config": config})
        results = await self._guard(self.ha.ws(payloads, admin=True))
        if not all(ok for ok, _, _ in results):
            code = next((c for ok, _, c in results if not ok), "")
            if code in ("unauthorized", "forbidden"):
                raise ToolError(str(self.ha._admin_refused_ws()))
            raise ToolError("Home Assistant would not save the dashboard (it rejected the address or the content). Check that the address has a hyphen and is not taken.")
        self.ctx.logger.info("dashboard saved: %s (%s)", up, "updated" if mine else "created")
        self._count("dashboard_saves")
        return f"{'Updated' if mine else 'Created'} the dashboard {up} ({tx.clean(title, 60)}): {len(config['views'])} view(s), {sum(len(v['cards']) for v in config['views'])} card(s). It is in the sidebar."

    @tool(tier="admin")
    async def delete_dashboard(self, dashboard_id: str) -> str:
        """Delete a dashboard whose address starts with the owner's prefix (default claude-). Others cannot be deleted. Needs the token's user to be an administrator."""
        up = self._dashboard_path(dashboard_id)
        existing = await self._guard(self.ha.ws_result({"type": "lovelace/dashboards/list"}, admin=True))
        mine = next((d for d in existing if isinstance(d, dict) and d.get("url_path") == up and isinstance(d.get("id"), str)), None) if isinstance(existing, list) else None
        if mine is None:
            return self._refuse("No such dashboard that this connector may delete (only dashboards whose address starts with the owner's prefix can be deleted).")
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "lovelace/dashboards/delete", "dashboard_id": mine["id"]}, admin=True))
        self.ctx.logger.info("dashboard deleted: %s", up)
        self._count("dashboard_deletes")
        return f"Deleted the dashboard {up}."

    # ------------------------------------------------------------------ entities
    async def _own_registry_entity(self, entity_id: str) -> str:
        """An entity Claude may rename or move: visible, in the registry, and its id starts with the owner's prefix."""
        eid = self._entity_id(entity_id)
        refuse = "No such entity that this connector may change (only entities whose id starts with the owner's prefix can be renamed or moved)."
        if not eid.split(".", 1)[1].startswith(self.ctx.config.claude_prefix) or eid not in await self._visible_states_guarded():
            return self._refuse(refuse)
        entry = await self._guard(self.ha.ws_result({"type": "config/entity_registry/get", "entity_id": eid}, missing_ok=True))
        if not isinstance(entry, dict):
            return self._refuse(refuse + " (it has no registry entry, so it cannot be changed this way)")
        return eid

    @tool(tier="write", untrusted=True)
    async def set_entity_name(self, entity_id: str, name: str) -> str:
        """Change the display name of an entity whose id starts with the owner's prefix (default claude_), such as a helper, script or scene Claude made. The id does not change. Others cannot be renamed. Needs the token's user to be an administrator."""
        name = str(name or "").strip()
        if not name or len(name) > 60 or re.search(r"[\x00-\x1f\x7f]", name) or "{{" in name or "{%" in name:
            raise ToolError("name is 1 to 60 characters with no control characters or templates.")
        eid = await self._own_registry_entity(entity_id)
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "config/entity_registry/update", "entity_id": eid, "name": name}, admin=True))
        self.ctx.logger.info("entity renamed: %s", eid)
        self._count("entity_renames")
        return f"Renamed {eid} to {tx.clean(name, 60)}."

    @tool(tier="write", untrusted=True)
    async def set_entity_area(self, entity_id: str, area_id: str = "") -> str:
        """Put an entity whose id starts with the owner's prefix (default claude_) in an area (area_id from list_areas), or, with an empty area_id, take it out of its area. Others cannot be moved. Needs the token's user to be an administrator."""
        aid = str(area_id or "").strip().lower()
        if aid and not re.fullmatch(r"[a-z0-9_]{1,80}", aid):
            raise ToolError("area_id is as shown by list_areas.")
        eid = await self._own_registry_entity(entity_id)
        if aid and aid not in (await self._guard(self.ha.registry())).areas:
            raise ToolError("No such area. Use an id from list_areas.")
        self._take_write_slot()
        await self._guard(self.ha.ws_result({"type": "config/entity_registry/update", "entity_id": eid, "area_id": aid or None}, admin=True))
        self.ctx.logger.info("entity moved: %s", eid)
        self._count("entity_moves")
        return f"Put {eid} in the area {aid}." if aid else f"Took {eid} out of its area."
