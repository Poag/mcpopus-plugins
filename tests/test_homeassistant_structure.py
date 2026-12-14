"""Design 9g, release 0.14.0: areas, floors and zones Claude may create, change and delete, only when named with the owner's prefix."""

import re

import pytest
from mcpopus.pluginconfig import Policy

from conftest import running_plugin
from test_homeassistant import HOME, SECRETS, body, ha, values  # noqa: F401  (ha is a fixture)
from test_homeassistant import call as raw_call

TOOLS = ["save_area", "delete_area", "save_floor", "delete_floor", "save_zone", "delete_zone"]
ALL = Policy(read_only=False, enable_tools=TOOLS)


async def call(c, tool, args=None):
    err, text = await raw_call(c, tool, args)
    return err, body(text)


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def registries(ha):
    ha.zones = [{"id": "home_zone", "name": "Cottage", "latitude": 1, "longitude": 2, "radius": 50}]

    def guard(fn):
        return lambda m: fn(m) if ha.token_is_admin else (False, None, "unauthorized")

    def area_create(m):
        ha.areas.append({"area_id": slug(m["name"]), "name": m["name"], **({"floor_id": m["floor_id"]} if m.get("floor_id") else {})})
        return True, ha.areas[-1], ""

    def area_update(m):
        a = next(a for a in ha.areas if a["area_id"] == m["area_id"])
        a["name"] = m["name"]
        if m.get("floor_id"):
            a["floor_id"] = m["floor_id"]
        return True, a, ""

    def area_delete(m):
        ha.areas[:] = [a for a in ha.areas if a["area_id"] != m["area_id"]]
        return True, None, ""

    def floor_create(m):
        ha.floors.append({"floor_id": slug(m["name"]), "name": m["name"], "level": m.get("level")})
        return True, ha.floors[-1], ""

    def floor_update(m):
        f = next(f for f in ha.floors if f["floor_id"] == m["floor_id"])
        f["name"] = m["name"]
        return True, f, ""

    def floor_delete(m):
        ha.floors[:] = [f for f in ha.floors if f["floor_id"] != m["floor_id"]]
        return True, None, ""

    def zone_create(m):
        ha.zones.append({"id": slug(m["name"]), **{k: v for k, v in m.items() if k not in ("id", "type")}})
        return True, ha.zones[-1], ""

    def zone_update(m):
        z = next(z for z in ha.zones if z["id"] == m["zone_id"])
        z.update({k: v for k, v in m.items() if k not in ("id", "type", "zone_id")})
        return True, z, ""

    def zone_delete(m):
        ha.zones[:] = [z for z in ha.zones if z["id"] != m["zone_id"]]
        return True, None, ""
    table = {"config/area_registry/create": area_create, "config/area_registry/update": area_update, "config/area_registry/delete": area_delete,
             "config/floor_registry/create": floor_create, "config/floor_registry/update": floor_update, "config/floor_registry/delete": floor_delete,
             "zone/create": zone_create, "zone/update": zone_update, "zone/delete": zone_delete}
    for k, fn in table.items():
        ha.ws_handlers[k] = guard(fn)
        ha.ws_write_types.add(k)
    ha.ws_handlers["zone/list"] = guard(lambda m: (True, ha.zones, ""))


def writes_sent(ha):
    return [m["type"] for m in ha.ws_log if m["type"] in ("config/area_registry/create", "config/area_registry/update", "config/area_registry/delete", "config/floor_registry/create",
                                                          "config/floor_registry/update", "config/floor_registry/delete", "zone/create", "zone/update", "zone/delete")]


async def test_off_until_ticked_and_tiers(ha, tmp_path):
    registries(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, lp, _):
        assert not set(TOOLS) & {t.name for t in (await c.list_tools()).tools}
        assert {m.name: m.tier for m in lp.declared if m.name in TOOLS} == {"save_area": "write", "delete_area": "admin", "save_floor": "write", "delete_floor": "admin", "save_zone": "write", "delete_zone": "admin"}
        assert (await call(c, "save_area", {"name": "claude_x"}))[0]
    assert writes_sent(ha) == []


async def test_areas_floors_and_zones_are_created_changed_and_deleted_when_named_with_the_prefix(ha, tmp_path):
    registries(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_floor", {"name": "claude_loft", "level": 2})
        assert not err and "Created the floor claude_loft (id claude_loft)" in t
        err, t = await call(c, "save_area", {"name": "claude_den", "floor_id": "claude_loft"})
        assert not err and "Created the area claude_den (id claude_den)" in t
        err, t = await call(c, "save_zone", {"name": "claude_park", "latitude": 51.5, "longitude": -0.12, "radius": 150.5, "passive": True})
        assert not err and "Created the zone claude_park (id claude_park), radius 150.5 m" in t
        assert next(a for a in ha.areas if a["area_id"] == "claude_den")["floor_id"] == "claude_loft"
        assert not (await call(c, "save_area", {"name": "claude_den_two", "area_id": "claude_den"}))[0]
        assert not (await call(c, "save_floor", {"name": "claude_attic", "floor_id": "claude_loft"}))[0]
        assert not (await call(c, "save_zone", {"name": "claude_park2", "latitude": 51, "longitude": 0, "zone_id": "claude_park"}))[0]
        assert not (await call(c, "delete_area", {"area_id": "claude_den"}))[0] and not (await call(c, "delete_floor", {"floor_id": "claude_loft"}))[0]
        assert not (await call(c, "delete_zone", {"zone_id": "claude_park"}))[0]
    assert {a["area_id"] for a in ha.areas} == {"kitchen", "hallway", "garage", "vault", "empty"} and [f["floor_id"] for f in ha.floors] == [] and [z["id"] for z in ha.zones] == ["home_zone"]
    assert next(m for m in ha.ws_log if m["type"] == "zone/create")["passive"] is True


async def test_the_owners_own_items_can_never_be_changed_or_deleted(ha, tmp_path):
    registries(ha)
    ha.floors.append({"floor_id": "ground", "name": "Ground floor", "level": 0})
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        for tool, args in (("save_area", {"name": "claude_x", "area_id": "kitchen"}), ("delete_area", {"area_id": "kitchen"}), ("save_floor", {"name": "claude_x", "floor_id": "ground"}),
                           ("delete_floor", {"floor_id": "ground"}), ("save_zone", {"name": "claude_x", "latitude": 1, "longitude": 1, "zone_id": "home_zone"}), ("delete_zone", {"zone_id": "home_zone"}),
                           ("delete_area", {"area_id": "nothing"}), ("delete_zone", {"zone_id": ""})):
            err, t = await call(c, tool, args)
            assert err and "that this connector may" in t, (tool, t)
    assert writes_sent(ha) == [] and {a["name"] for a in ha.areas} >= {"Kitchen"} and ha.zones[0]["name"] == "Cottage"


@pytest.mark.parametrize("tool,extra", [("save_area", {}), ("save_floor", {}), ("save_zone", {"latitude": 1, "longitude": 1})])
@pytest.mark.parametrize("bad", ["Kitchen", "Kitchen annex", "claude_", "x" * 61, "claude_a\x07b", "claude_{{ 1 }}", ""])
async def test_a_name_without_the_prefix_is_refused_before_anything_is_sent(ha, tmp_path, tool, extra, bad):
    registries(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, tool, {"name": bad if bad != "x" * 61 else "claude_" + "x" * 60, **extra})
        assert err and "must start with claude_" in t, t
    assert ha.ws_log == []


async def test_other_validation(ha, tmp_path):
    registries(ha)
    ha.areas.append({"area_id": "claude_old", "name": "claude_old"})
    ha.floors.append({"floor_id": "claude_oldfloor", "name": "claude_oldfloor", "level": 1})
    ha.zones.append({"id": "claude_oldzone", "name": "claude_oldzone"})
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        for tool, args, expect in (("save_area", {"name": "claude_new", "floor_id": "nofloor"}, "No such floor"), ("save_area", {"name": "Claude_Old"}, "already exists"),
                                   ("save_area", {"name": "claude_new", "area_id": "../x"}, "area_id is as shown"), ("save_floor", {"name": "claude_new", "level": 500}, "level is a whole number"),
                                   ("save_floor", {"name": "claude_new", "level": True}, "level is a whole number"), ("save_zone", {"name": "claude_z", "latitude": 91, "longitude": 0}, "latitude"),
                                   ("save_zone", {"name": "claude_z", "latitude": 0, "longitude": 181}, "longitude"), ("save_zone", {"name": "claude_z", "latitude": 0, "longitude": 0, "radius": 0}, "radius"),
                                   ("save_zone", {"name": "claude_z", "latitude": 0, "longitude": 0, "radius": 20000}, "radius"), ("save_zone", {"name": "claude_z", "latitude": True, "longitude": 0}, "latitude"),
                                   ("save_zone", {"name": "claude_z", "latitude": 0, "longitude": 0, "passive": "yes"}, "passive must be true or false"),
                                   ("save_floor", {"name": "Claude_Oldfloor"}, "already exists"), ("save_zone", {"name": "CLAUDE_oldzone", "latitude": 1, "longitude": 1}, "already exists")):
            err, t = await call(c, tool, args)
            assert err and expect in t, (tool, args, t)
    assert writes_sent(ha) == []


async def test_non_administrators_are_refused_and_paused(ha, tmp_path):
    registries(ha)
    ha.token_is_admin = False
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_area", {"name": "claude_new"})
        assert err and "administrator" in t and "paused for 60 seconds" in t
        err, t = await call(c, "save_zone", {"name": "claude_new", "latitude": 1, "longitude": 1})
        assert err and "paused" in t
    assert len(ha.ws_log) == 1


async def test_the_positions_of_a_zone_are_never_returned(ha, tmp_path):
    registries(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_zone", {"name": "claude_secret_place", "latitude": 51.123456, "longitude": -0.654321})
        assert not err and "51.12" not in t and "0.65" not in t
