"""Design section 9f, release 0.9.0: the read tools for devices, floors, labels, helpers, todo, calendar, statistics, traces, scripts, dashboards, templates and updates.

Every one must treat a hidden entity as a missing one and send nothing that could change Home Assistant.
"""

import pytest

from conftest import running_plugin
from fake_ha import st
from test_homeassistant import HOME, SECRETS, body, ha, values  # noqa: F401  (ha is a fixture)
from test_homeassistant import call as raw_call


async def call(c, tool, args=None):
    """The reply with the host's untrusted-data wrapper removed."""
    err, text = await raw_call(c, tool, args)
    return err, body(text)


async def run(ha, tmp_path, tool, args=None, **cfg):
    async with running_plugin(tmp_path, HOME, values(ha, **cfg), SECRETS) as (c, _, _):
        return await call(c, tool, args)


def seed(ha):
    ha.floors = [{"floor_id": "ground", "name": "Ground floor", "level": 0}, {"floor_id": "upstairs", "name": "Upstairs", "level": 1}]
    ha.areas[0]["floor_id"] = "ground"  # kitchen
    ha.areas[1]["floor_id"] = "upstairs"  # hallway
    ha.labels = [{"label_id": "lighting", "name": "Lighting"}, {"label_id": "secret", "name": "Secret"}]
    for e in ha.reg_entities:
        if e["entity_id"] in ("light.kitchen", "lock.front_door"):
            e["labels"] = ["lighting", "secret"] if e["entity_id"] == "lock.front_door" else ["lighting"]
    ha.areas[2]["labels"] = ["lighting"]
    ha.devices[0].update({"name": "Hall controller", "manufacturer": "Acme", "model": "H1", "labels": ["lighting"]})
    ha.devices[1].update({"name": "Lock unit", "manufacturer": "Locksmith", "model": "L9", "labels": ["lighting"]})
    ha.states["update.core"] = st("update.core", "on", friendly_name="Core", installed_version="2026.11.1", latest_version="2026.11.2")
    ha.states["input_boolean.claude_chime"] = st("input_boolean.claude_chime", "off", friendly_name="Chime")
    ha.states["input_boolean.mine"] = st("input_boolean.mine", "on", friendly_name="Mine")
    ha.states["todo.shopping"] = st("todo.shopping", "2", friendly_name="Shopping")
    ha.states["calendar.family"] = st("calendar.family", "off", friendly_name="Family")


async def test_overview_counts_only_what_is_visible(ha, tmp_path):
    seed(ha)
    err, t = await run(ha, tmp_path, "get_overview")
    assert not err and "Home Assistant 2026.11.1" in t and "Europe/London" in t
    assert "lock " not in t and "person " not in t and "camera " not in t  # denied domains are not even counted
    assert "5 areas, 2 floors, 2 labels" in t and "4 automations: 4 on, 0 off" in t
    assert ha.writes == []


async def test_floors_list_areas_and_never_a_denied_entity_count(ha, tmp_path):
    seed(ha)
    err, t = await run(ha, tmp_path, "list_floors")
    assert not err and "Ground floor (id ground, level 0): Kitchen (2)" in t and "Upstairs (id upstairs, level 1): Hallway (1)" in t
    assert "not on a floor:" in t and "Vault (0)" in t  # the vault's camera is hidden, so it counts nothing


async def test_labels_name_only_visible_things(ha, tmp_path):
    seed(ha)
    err, t = await run(ha, tmp_path, "list_labels")
    assert not err and "Lighting (id lighting): 1 visible entities" in t and "Secret (id secret): 0 visible entities" in t
    err, t = await run(ha, tmp_path, "list_labels", {"label": "Secret"})
    assert not err and "0 entities" in t and "lock.front_door" not in t
    err, t = await run(ha, tmp_path, "list_labels", {"label": "lighting"})
    assert "entity light.kitchen" in t and "device Hall controller" in t and "Lock unit" not in t and "area Garage" in t
    err, t = await run(ha, tmp_path, "list_labels", {"label": "nothing"})
    assert t == "No such label."


async def test_a_device_with_only_hidden_entities_is_absent(ha, tmp_path):
    seed(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "list_devices")
        assert not err and "Hall controller" in t and "Lock unit" not in t and "1 devices" in t
        assert "No such device." == (await call(c, "get_device", {"device_id": "dev_lock"}))[1] == (await call(c, "get_device", {"device_id": "dev_nothing"}))[1]
        err, t = await call(c, "get_device", {"device_id": "dev_hall"})
        assert not err and "maker: Acme" in t and "light.hall" in t and "labels: Lighting" in t
        assert (await call(c, "list_devices", {"query": "acme"}))[1].startswith("1 devices")
        assert (await call(c, "list_devices", {"query": "locksmith"}))[1].startswith("0 devices")
        assert (await call(c, "get_device", {"device_id": "../x"}))[0]


async def test_helpers_mark_the_ones_claude_made(ha, tmp_path):
    seed(ha)
    err, t = await run(ha, tmp_path, "list_helpers")
    assert not err and "input_boolean.claude_chime | Chime | off | claude: yes" in t and "input_boolean.mine | Mine | on\n" + "" in t + "\n" and t.count("claude: yes") == 1
    assert (await run(ha, tmp_path, "list_helpers", {"domain": "light"}))[0]


async def test_todo_items_and_a_hidden_list_look_missing(ha, tmp_path):
    seed(ha)
    ha.ws_handlers["todo/item/list"] = lambda m: (True, {"items": [{"summary": "Milk", "status": "needs_action", "due": "2026-11-09"}, {"summary": "Eggs", "status": "completed"}]}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "list_todo_items", {"entity_id": "todo.shopping"})
        assert not err and "2 items" in t and "Milk | needs_action | due 2026-11-09" in t
        assert "1 items" in (await call(c, "list_todo_items", {"entity_id": "todo.shopping", "status": "completed"}))[1]
        assert (await call(c, "list_todo_items", {"entity_id": "light.kitchen"}))[0]
        assert (await call(c, "list_todo_items", {"entity_id": "todo.nothing"}))[0]
    n = len(ha.ws_log)
    async with running_plugin(tmp_path / "b", HOME, values(ha, entity_denylist=["todo.*"]), SECRETS) as (c, _, _):
        err, t = await call(c, "list_todo_items", {"entity_id": "todo.shopping"})
        assert err and "No such entity." in t
    assert len(ha.ws_log) == n  # nothing was asked of Home Assistant about a hidden list
    assert ha.writes == []


async def test_calendar_events_in_a_window(ha, tmp_path):
    seed(ha)
    ha.calendar_events["calendar.family"] = [{"summary": "Dentist", "start": {"dateTime": "2026-11-09T09:00:00+00:00"}, "end": {"dateTime": "2026-11-09T10:00:00+00:00"}, "location": "High St"}]
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "get_calendar_events", {"entity_id": "calendar.family", "start": "2026-11-08T00:00:00Z", "days": 3})
        assert not err and "1 events" in t and "Dentist" in t and "High St" in t
        assert (await call(c, "get_calendar_events", {"entity_id": "calendar.family", "start": "yesterday"}))[0]
        assert (await call(c, "get_calendar_events", {"entity_id": "calendar.family", "start": "2026-11-08T00:00:00Z", "end": "2027-03-08T00:00:00Z"}))[0]
    n = len(ha.requests)
    async with running_plugin(tmp_path / "b", HOME, values(ha, entity_denylist=["calendar.*"]), SECRETS) as (c, _, _):
        assert (await call(c, "get_calendar_events", {"entity_id": "calendar.family"}))[0]
    assert not any("calendars" in p for _, p, _ in ha.requests[n:])


async def test_statistics_for_a_visible_entity_only(ha, tmp_path):
    ha.ws_handlers["recorder/statistics_during_period"] = lambda m: (True, {"sensor.kitchen_temperature": [{"start": 1794000000000, "end": 1794003600000, "mean": 20.123456, "min": 19, "max": 22}]}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "get_statistics", {"entity_id": "sensor.kitchen_temperature", "period": "hour", "days": 2})
        assert not err and "1 rows" in t and "mean=20.123 min=19 max=22" in t
        assert (await call(c, "get_statistics", {"entity_id": "sensor.kitchen_temperature", "period": "year"}))[0]
        err, t = await call(c, "get_statistics", {"entity_id": "lock.front_door"})
        assert t == "No statistics found for lock.front_door."
    assert [m["statistic_ids"] for m in ha.ws_log] == [["sensor.kitchen_temperature"]]  # the hidden lock was never asked about


def trace_handlers(ha, step_error="boom"):
    ha.ws_handlers["trace/list"] = lambda m: (True, [{"run_id": "r1", "timestamp": {"start": "2026-11-08T10:00:00"}, "state": "stopped", "script_execution": "finished", "last_step": "action/0", "error": step_error}], "")
    ha.ws_handlers["trace/get"] = lambda m: (True, {"trace": {"trigger/0": [{"timestamp": "2026-11-08T10:00:00"}], "action/0": [{"timestamp": "2026-11-08T10:00:01", "error": step_error}]}}, "")


async def test_traces_show_why_an_automation_ran_and_withhold_hidden_names(ha, tmp_path):
    trace_handlers(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "get_automation_traces", {"entity_id": "automation.porch_evening"})
        assert not err and "run r1" in t and "error boom" in t
        err, t = await call(c, "get_automation_traces", {"entity_id": "automation.porch_evening", "run_id": "r1"})
        assert not err and "action/0" in t and "error boom" in t
        assert (await call(c, "get_automation_traces", {"entity_id": "light.kitchen"}))[1] == "No traces available."
        assert (await call(c, "get_automation_traces", {"entity_id": "automation.porch_evening", "run_id": "a b"}))[0]
    trace_handlers(ha, step_error="could not call lock.unlock on lock.front_door")
    async with running_plugin(tmp_path / "b", HOME, values(ha), SECRETS) as (c, _, _):
        for args in ({}, {"run_id": "r1"}):
            err, t = await call(c, "get_automation_traces", {"entity_id": "automation.porch_evening", **args})
            assert t == "No traces available." and "lock" not in t  # a hidden entity in a step: withheld whole


async def test_traces_of_a_hidden_automation_ask_nothing(ha, tmp_path):
    trace_handlers(ha)
    async with running_plugin(tmp_path, HOME, values(ha, entity_denylist=["automation.secret_*"]), SECRETS) as (c, _, _):
        assert (await call(c, "get_automation_traces", {"entity_id": "automation.secret_routine"}))[1] == "No traces available."
    assert ha.ws_log == []


async def test_a_non_administrator_cannot_read_traces_and_is_paused(ha, tmp_path):
    ha.ws_handlers["trace/list"] = lambda m: (False, None, "unauthorized")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "get_automation_traces", {"entity_id": "automation.porch_evening"})
        assert err and "administrator" in t and "paused for 60 seconds" in t
        err, t = await call(c, "get_automation_traces", {"entity_id": "automation.porch_evening"})
        assert err and "paused" in t
    assert len(ha.ws_log) == 1  # the second call never left the plugin


async def test_script_definitions_hide_templates_and_hidden_names(ha, tmp_path):
    ha.states["script.good"] = st("script.good", "off", friendly_name="Good")
    ha.states["script.templated"] = st("script.templated", "off", friendly_name="Templated")
    ha.states["script.locky"] = st("script.locky", "off", friendly_name="Locky")
    ha.item_configs["script"] = {"good": {"alias": "Good", "sequence": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}]},
                                 "templated": {"alias": "T", "sequence": [{"action": "light.turn_on", "data": {"x": "{{ 1 }}"}}]},
                                 "locky": {"alias": "L", "sequence": [{"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}}
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "get_script_definition", {"entity_id": "script.good"})
        assert not err and "light.turn_on" in t
        assert "contains templates" in (await call(c, "get_script_definition", {"entity_id": "script.templated"}))[1]  # 0.11.1: a visible script says why
        for e in ("script.locky", "script.nothing", "light.kitchen"):
            assert (await call(c, "get_script_definition", {"entity_id": e}))[1] == "No definition available."


async def test_dashboards_list_and_get_and_withhold_hidden_names(ha, tmp_path):
    ha.ws_handlers["lovelace/dashboards/list"] = lambda m: (True, [{"url_path": "energy", "title": "Energy", "mode": "storage"}], "")
    ha.ws_handlers["lovelace/config"] = lambda m: (True, {"views": [{"title": "Home", "cards": [{"type": "entities", "entities": ["lock.front_door" if m.get("url_path") == "vault" else "light.kitchen"]}]}]}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        assert "energy | Energy | storage" in (await call(c, "list_dashboards"))[1]
        err, t = await call(c, "get_dashboard")
        assert not err and "light.kitchen" in t and "dashboard (main)" in t
        assert (await call(c, "get_dashboard", {"url_path": "vault"}))[1] == "No dashboard available."
        assert (await call(c, "get_dashboard", {"url_path": "../x"}))[0]


async def test_blueprints_and_updates(ha, tmp_path):
    seed(ha)
    ha.ws_handlers["blueprint/list"] = lambda m: (True, {"homeassistant/motion_light.yaml": {"metadata": {"name": "Motion light"}}}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        assert "motion_light.yaml | Motion light" in (await call(c, "list_blueprints"))[1]
        assert (await call(c, "list_blueprints", {"domain": "light"}))[0]
        err, t = await call(c, "list_updates")
        assert not err and "1 with an update available" in t and "update.core | Core | update available | installed 2026.11.1 | latest 2026.11.2" in t


async def test_template_is_refused_unless_nothing_is_hidden(ha, tmp_path):
    ha.template_result = "21.5"
    for cfg in ({}, {"domain_denylist": [], "entity_denylist": ["sensor.x"]}, {"domain_denylist": [], "entity_allowlist": ["sensor.*"]}):
        err, t = await run(ha, tmp_path / str(len(cfg)) / str(cfg), "render_template", {"template": "{{ states('lock.front_door') }}"}, **cfg)
        assert err and "off while any of" in t
    assert ha.template_calls == []
    err, t = await run(ha, tmp_path / "open", "render_template", {"template": "{{ states('sensor.kitchen_temperature') }}"}, domain_denylist=[])
    assert not err and "21.5" in t and ha.template_calls == ["{{ states('sensor.kitchen_temperature') }}"]
    assert (await run(ha, tmp_path / "long", "render_template", {"template": "x" * 2001}, domain_denylist=[]))[0]


async def test_an_unknown_command_gives_a_clear_message(ha, tmp_path):
    ha.ws_handlers["blueprint/list"] = lambda m: (False, None, "unknown_command")
    err, t = await run(ha, tmp_path, "list_blueprints")
    assert err and "does not have that command" in t


async def test_none_of_the_new_read_tools_changes_anything(ha, tmp_path):
    seed(ha)
    trace_handlers(ha)
    ha.ws_handlers["todo/item/list"] = lambda m: (True, {"items": []}, "")
    ha.ws_handlers["recorder/statistics_during_period"] = lambda m: (True, {}, "")
    ha.ws_handlers["lovelace/dashboards/list"] = lambda m: (True, [], "")
    ha.ws_handlers["lovelace/config"] = lambda m: (True, {}, "")
    ha.ws_handlers["blueprint/list"] = lambda m: (True, {}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, lp, _):
        for t, a in (("get_overview", {}), ("list_floors", {}), ("list_labels", {}), ("list_devices", {}), ("list_helpers", {}), ("list_todo_items", {"entity_id": "todo.shopping"}),
                     ("get_calendar_events", {"entity_id": "calendar.family"}), ("get_statistics", {"entity_id": "sensor.kitchen_temperature"}),
                     ("get_automation_traces", {"entity_id": "automation.porch_evening"}), ("list_dashboards", {}), ("get_dashboard", {}), ("list_blueprints", {}), ("list_updates", {})):
            assert not (await call(c, t, a))[0], t
        assert all(m.tier == "read" for m in lp.declared if m.kind == "tool" and m.name in {"get_overview", "list_floors", "list_labels", "list_devices", "get_device", "list_helpers",
                   "list_todo_items", "get_calendar_events", "get_statistics", "get_automation_traces", "get_script_definition", "list_dashboards", "get_dashboard", "list_blueprints",
                   "render_template", "list_updates"})
    assert ha.writes == [] and ha.service_calls == [] and ha.saved == [] and all(m == "GET" or p == "/api/template" for m, p, _ in ha.requests)
