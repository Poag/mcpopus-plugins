"""Design 9g, release 0.15.0: dashboards under the owner's prefix, and renaming or moving Claude's own entities."""

import pytest
from mcpopus.pluginconfig import Policy

from conftest import running_plugin
from fake_ha import st
from test_homeassistant import HOME, SECRETS, body, ha, values  # noqa: F401  (ha is a fixture)
from test_homeassistant import call as raw_call

TOOLS = ["save_dashboard", "delete_dashboard", "set_entity_name", "set_entity_area"]
ALL = Policy(read_only=False, enable_tools=TOOLS)
VIEW = {"title": "Lights", "path": "lights", "cards": [{"type": "entities", "title": "Downstairs", "entities": ["light.kitchen", "light.hall"]}, {"type": "tile", "entity": "light.kitchen", "name": "Kitchen"}]}


async def call(c, tool, args=None):
    err, text = await raw_call(c, tool, args)
    return err, body(text)


def dashboards(ha):
    ha.dash = [{"id": "energy_use", "url_path": "energy-use", "title": "Energy", "mode": "storage"}]
    ha.dash_configs = {}

    def guard(fn):
        return lambda m: fn(m) if ha.token_is_admin else (False, None, "unauthorized")

    def create(m):
        ha.dash.append({"id": m["url_path"].replace("-", "_"), "url_path": m["url_path"], "title": m["title"], "mode": "storage"})
        return True, ha.dash[-1], ""

    def update(m):
        next(d for d in ha.dash if d["id"] == m["dashboard_id"])["title"] = m["title"]
        return True, None, ""

    def save(m):
        ha.dash_configs[m["url_path"]] = m["config"]
        return True, None, ""

    def delete(m):
        ha.dash[:] = [d for d in ha.dash if d["id"] != m["dashboard_id"]]
        return True, None, ""
    for k, fn in {"lovelace/dashboards/create": create, "lovelace/dashboards/update": update, "lovelace/config/save": save, "lovelace/dashboards/delete": delete}.items():
        ha.ws_handlers[k] = guard(fn)
        ha.ws_write_types.add(k)
    ha.ws_handlers["lovelace/dashboards/list"] = guard(lambda m: (True, ha.dash, ""))


def sent(ha):
    return [m["type"] for m in ha.ws_log if m["type"].startswith("lovelace/") and m["type"] != "lovelace/dashboards/list"]


async def test_off_until_ticked_and_tiers(ha, tmp_path):
    dashboards(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, lp, _):
        assert not set(TOOLS) & {t.name for t in (await c.list_tools()).tools}
        assert {m.name: m.tier for m in lp.declared if m.name in TOOLS} == {"save_dashboard": "write", "delete_dashboard": "admin", "set_entity_name": "write", "set_entity_area": "write"}
        assert (await call(c, "save_dashboard", {"dashboard_id": "x", "title": "X", "views": [VIEW]}))[0]
    assert sent(ha) == []


async def test_a_dashboard_is_created_then_updated_and_deleted(ha, tmp_path):
    dashboards(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_dashboard", {"dashboard_id": "Movie-Night", "title": "Movie night", "views": [VIEW]})
        assert not err and "Created the dashboard claude-movie-night (Movie night): 1 view(s), 2 card(s)" in t, t
        assert sent(ha) == ["lovelace/dashboards/create", "lovelace/config/save"]
        assert ha.dash_configs["claude-movie-night"] == {"views": [{"title": "Lights", "path": "lights", "cards": [
            {"type": "entities", "title": "Downstairs", "entities": ["light.kitchen", "light.hall"]}, {"type": "tile", "entity": "light.kitchen", "name": "Kitchen"}]}]}
        err, t = await call(c, "save_dashboard", {"dashboard_id": "movie-night", "title": "Cinema", "views": [VIEW]})
        assert not err and "Updated the dashboard claude-movie-night" in t
        assert sent(ha)[2:] == ["lovelace/dashboards/update", "lovelace/config/save"] and next(d for d in ha.dash if d["url_path"] == "claude-movie-night")["title"] == "Cinema"
        assert not (await call(c, "delete_dashboard", {"dashboard_id": "movie-night"}))[0]
    assert [d["url_path"] for d in ha.dash] == ["energy-use"]


async def test_the_address_follows_the_prefix_setting(ha, tmp_path):
    dashboards(ha)
    async with running_plugin(tmp_path, HOME, values(ha, claude_prefix="my_bot_"), SECRETS, policy=ALL) as (c, _, _):
        assert "my-bot-x" in (await call(c, "save_dashboard", {"dashboard_id": "x", "title": "X", "views": [VIEW]}))[1]


def card(**kw):
    return {"title": "V", "cards": [kw]}


@pytest.mark.parametrize("args,expect", [
    ({"dashboard_id": "Bad Id"}, "dashboard_id is"), ({"dashboard_id": "../x"}, "dashboard_id is"), ({"dashboard_id": "x" * 41}, "dashboard_id is"), ({"title": ""}, "title is"),
    ({"title": "{{ 1 }}"}, "title is"), ({"views": []}, "one to 5 views"), ({"views": [VIEW] * 6}, "one to 5 views"), ({"views": [{"title": "V", "cards": []}]}, "one to 20 cards"),
    ({"views": [{"title": "V", "cards": [{"type": "entities", "entities": ["light.kitchen"]}] * 21}]}, "one to 20 cards"), ({"views": [{"title": "V", "colour": "red", "cards": [{"type": "tile", "entity": "light.kitchen"}]}]}, "only title, path and cards"),
    ({"views": [{"title": "V", "path": "Bad Path", "cards": [{"type": "tile", "entity": "light.kitchen"}]}]}, "path is"),
    ({"views": [card(type="custom:evil-card", entity="light.kitchen")]}, "card type is not supported"), ({"views": [card(type="tile", entity="light.kitchen", tap_action={"action": "call-service"})]}, "does not support 'tap_action'"),
    ({"views": [card(type="markdown", content="hi {{ states('lock.front_door') }}")]}, "templates"), ({"views": [card(type="markdown", content="")]}, "content must be text"),
    ({"views": [card(type="entities", entities=["lock.front_door"])]}, "domain_denylist"), ({"views": [card(type="tile", entity="light.nothing")]}, "does not exist"),
    ({"views": [card(type="entities", entities=[])]}, "needs one to ten entity ids"), ({"views": [card(type="gauge", entity="sensor.kitchen_temperature", min=10, max=5)]}, "min must be below max"),
    ({"views": [card(type="history-graph", entities=["sensor.kitchen_temperature"], hours_to_show=500)]}, "hours_to_show"), ({"views": [card(type="tile")]}, "must name entities"),
])
async def test_refusals_send_nothing(ha, tmp_path, args, expect):
    dashboards(ha)
    base = {"dashboard_id": "x", "title": "X", "views": [VIEW]}
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_dashboard", {**base, **args})
        assert err and expect in t, t
    assert ha.ws_log == [] and ha.dash_configs == {}


async def test_the_card_types_that_are_allowed(ha, tmp_path):
    dashboards(ha)
    views = [{"title": "All", "cards": [{"type": "glance", "entities": ["light.kitchen"]}, {"type": "gauge", "entity": "sensor.kitchen_temperature", "min": 0, "max": 40},
                                        {"type": "history-graph", "entities": ["sensor.kitchen_temperature"], "hours_to_show": 12}, {"type": "markdown", "title": "Note", "content": "Hello **there**"}]}]
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        assert not (await call(c, "save_dashboard", {"dashboard_id": "all", "title": "All", "views": views}))[0]
    assert [x["type"] for x in ha.dash_configs["claude-all"]["views"][0]["cards"]] == ["glance", "gauge", "history-graph", "markdown"]


async def test_the_owners_dashboards_cannot_be_deleted_and_a_missing_one_gives_one_answer(ha, tmp_path):
    dashboards(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        for ident in ("use", "energy-use", "nothing"):
            err, t = await call(c, "delete_dashboard", {"dashboard_id": ident})
            assert err and "may delete" in t, ident
        assert (await call(c, "delete_dashboard", {"dashboard_id": "../x"}))[0]
    assert any(d["url_path"] == "energy-use" for d in ha.dash) and sent(ha) == []


async def test_non_administrators_are_refused_and_paused(ha, tmp_path):
    dashboards(ha)
    ha.token_is_admin = False
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_dashboard", {"dashboard_id": "x", "title": "X", "views": [VIEW]})
        assert err and "administrator" in t and "paused for 60 seconds" in t
        err, t = await call(c, "delete_dashboard", {"dashboard_id": "x"})
        assert err and "paused" in t
    assert sent(ha) == []


def entities(ha):
    ha.registry_updates = []

    def update(m):
        ha.registry_updates.append({k: v for k, v in m.items() if k not in ("id", "type")})
        return (True, {"entity_entry": {}}, "") if ha.token_is_admin else (False, None, "unauthorized")
    ha.ws_handlers["config/entity_registry/update"] = update
    ha.ws_write_types.add("config/entity_registry/update")
    for e in ("input_boolean.claude_mine", "input_boolean.human_one"):
        ha.states[e] = st(e, "off", friendly_name=e)
        ha.reg_entities.append({"entity_id": e, "area_id": None, "device_id": None, "categories": {}, "unique_id": e.split(".")[1]})
    ha.states["input_boolean.claude_unregistered"] = st("input_boolean.claude_unregistered", "off", friendly_name="u")


async def test_a_prefixed_entity_is_renamed_and_moved(ha, tmp_path):
    entities(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "set_entity_name", {"entity_id": "input_boolean.claude_mine", "name": "Chime flag"})
        assert not err and "Renamed input_boolean.claude_mine to Chime flag." in t
        err, t = await call(c, "set_entity_area", {"entity_id": "input_boolean.claude_mine", "area_id": "kitchen"})
        assert not err and "Put input_boolean.claude_mine in the area kitchen." in t
        err, t = await call(c, "set_entity_area", {"entity_id": "input_boolean.claude_mine"})
        assert not err and "out of its area" in t
    assert ha.registry_updates == [{"entity_id": "input_boolean.claude_mine", "name": "Chime flag"}, {"entity_id": "input_boolean.claude_mine", "area_id": "kitchen"},
                                   {"entity_id": "input_boolean.claude_mine", "area_id": None}]


@pytest.mark.parametrize("target", ["input_boolean.human_one", "light.kitchen", "input_boolean.claude_unregistered", "input_boolean.claude_nothing", "lock.front_door"])
async def test_only_registered_visible_entities_with_the_prefix_can_be_changed(ha, tmp_path, target):
    entities(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        for tool, args in (("set_entity_name", {"name": "X"}), ("set_entity_area", {"area_id": "kitchen"})):
            err, t = await call(c, tool, {"entity_id": target, **args})
            assert err and "may change" in t, (tool, target, t)
    assert ha.registry_updates == []


async def test_entity_validation_and_hidden_prefixed_entities(ha, tmp_path):
    entities(ha)
    async with running_plugin(tmp_path, HOME, values(ha, entity_denylist=["input_boolean.claude_mine"]), SECRETS, policy=ALL) as (c, _, _):
        assert "may change" in (await call(c, "set_entity_name", {"entity_id": "input_boolean.claude_mine", "name": "X"}))[1]
    async with running_plugin(tmp_path / "b", HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        for name in ("", "x" * 61, "{{ 1 }}", "a\x07b"):
            assert (await call(c, "set_entity_name", {"entity_id": "input_boolean.claude_mine", "name": name}))[0]
        assert "No such area" in (await call(c, "set_entity_area", {"entity_id": "input_boolean.claude_mine", "area_id": "nowhere"}))[1]
        assert (await call(c, "set_entity_area", {"entity_id": "input_boolean.claude_mine", "area_id": "../x"}))[0]
    assert ha.registry_updates == []


async def test_entity_changes_by_a_non_administrator_are_refused(ha, tmp_path):
    entities(ha)
    ha.token_is_admin = False
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "set_entity_name", {"entity_id": "input_boolean.claude_mine", "name": "X"})
        assert err and "administrator" in t


async def test_a_refusal_while_saving_is_an_administrator_refusal_and_pauses_admin_calls(ha, tmp_path):
    dashboards(ha)
    ha.ws_handlers["lovelace/config/save"] = lambda m: (False, None, "unauthorized")  # the list works, the save itself is refused
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_dashboard", {"dashboard_id": "x", "title": "X", "views": [VIEW]})
        assert err and "administrator" in t and "paused for 60 seconds" in t
        err, t = await call(c, "save_dashboard", {"dashboard_id": "y", "title": "Y", "views": [VIEW]})
        assert err and "paused" in t
        assert not (await call(c, "get_entity", {"entity_id": "light.kitchen"}))[0]  # reads are not paused
