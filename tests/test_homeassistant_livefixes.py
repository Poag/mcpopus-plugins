"""0.11.1: four things the first live run of the breadth tools showed (design 9f). Each is a case the real Home Assistant produced and the fake did not."""

from conftest import running_plugin
from fake_ha import st
from test_homeassistant import HOME, SECRETS, body, ha, values  # noqa: F401  (ha is a fixture)
from test_homeassistant import call as raw_call
from mcpopus.pluginconfig import Policy

ADMIN = Policy(read_only=False, enable_tools=["list_backups"])


async def call(c, tool, args=None):
    err, text = await raw_call(c, tool, args)
    return err, body(text)


async def test_a_plain_state_change_in_the_logbook_shows_its_state(ha, tmp_path):
    ha.logbook = [{"when": "2026-11-06T07:00:00+00:00", "name": "Kitchen Light", "state": "on", "entity_id": "light.kitchen", "domain": "light"},
                  {"when": "2026-11-06T07:30:00+00:00", "name": "Kitchen Light", "message": "turned off", "state": "off", "entity_id": "light.kitchen", "domain": "light"}]
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "get_logbook", {"entity_id": "light.kitchen", "start": "2026-11-06T00:00:00Z", "end": "2026-11-06T23:00:00Z"})
        assert not err and "| Kitchen Light | on" in t and "| Kitchen Light | turned off" in t and "| Kitchen Light | \n" not in t + "\n"


async def test_backup_sizes_come_from_the_backup_locations_too(ha, tmp_path):
    ha.ws_handlers["backup/info"] = lambda m: (True, {"backups": [
        {"backup_id": "a", "name": "New style", "date": "2026-11-20T03:00:00", "agents": {"hassio.local": {"size": 7_500_000, "protected": True}, "cloud": {"size": 7_400_000}}},
        {"backup_id": "b", "name": "Old style", "date": "2026-11-10T03:00:00", "size": 5_000_000},
        {"backup_id": "c", "name": "No size", "date": "2026-11-01T03:00:00", "agents": {"x": {}}}]}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=ADMIN) as (c, _, _):
        err, t = await call(c, "list_backups")
        assert not err and "New style | 7.5 MB" in t and "Old style | 5.0 MB" in t and "No size | ?" in t


async def test_label_counts_include_devices_through_a_visible_entity_and_areas(ha, tmp_path):
    ha.labels = [{"label_id": "eufy", "name": "Eufy"}]
    ha.devices[0]["labels"] = ["eufy"]  # dev_hall has the visible light.hall
    ha.devices[1]["labels"] = ["eufy"]  # dev_lock has only a hidden lock
    ha.areas[0]["labels"] = ["eufy"]
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "list_labels")
        assert not err and "Eufy (id eufy): 0 visible entities, 1 devices, 1 areas" in t  # the lock's device is not counted


async def test_an_entity_id_in_allowed_services_is_called_out(ha, tmp_path):
    ha.states["input_boolean.claude_chime"] = st("input_boolean.claude_chime", "off", friendly_name="Chime")
    cfg = values(ha, allowed_services=["input_boolean.turn_on", "input_boolean.claude_chime"], write_entity_allowlist=["input_boolean.claude_*"])
    async with running_plugin(tmp_path, HOME, cfg, SECRETS) as (c, _, _):
        for tool in ("list_services", "status"):
            err, t = await call(c, tool)
            assert not err and "allowed_services has input_boolean.claude_chime, which is an entity id, not a service" in t, tool
            assert "input_boolean.turn_on, which is" not in t
    async with running_plugin(tmp_path / "b", HOME, values(ha, allowed_services=["input_boolean.turn_on"]), SECRETS) as (c, _, _):
        assert "Warning: allowed_services" not in (await call(c, "list_services"))[1] + (await call(c, "status"))[1]


async def test_a_script_with_templates_says_so_but_a_hidden_one_says_nothing_more_than_missing(ha, tmp_path):
    for n in ("templated", "locky"):
        ha.states[f"script.{n}"] = st(f"script.{n}", "off", friendly_name=n)
    ha.item_configs["script"] = {"templated": {"alias": "T", "sequence": [{"action": "light.turn_on", "data": {"x": "{{ 1 }}"}}]},
                                 "locky": {"alias": "L", "sequence": [{"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}}
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        assert "contains templates" in (await call(c, "get_script_definition", {"entity_id": "script.templated"}))[1]
        for e in ("script.locky", "script.missing"):
            assert (await call(c, "get_script_definition", {"entity_id": e}))[1] == "No definition available."


async def test_status_shows_the_write_patterns_and_services_so_a_wildcard_is_visible(ha, tmp_path):
    cfg = values(ha, allowed_services=["light.turn_on", "light.turn_off"], write_entity_allowlist=["input_boolean.claude_*", "light.kitchen"])
    async with running_plugin(tmp_path, HOME, cfg, SECRETS) as (c, _, _):
        err, t = await call(c, "status")
        assert not err and "Write patterns (write_entity_allowlist): input_boolean.claude_*, light.kitchen. Allowed services: light.turn_on, light.turn_off." in t
    async with running_plugin(tmp_path / "b", HOME, values(ha), SECRETS) as (c, _, _):
        assert "Write patterns (write_entity_allowlist): none. Allowed services: none." in (await call(c, "status"))[1]


async def test_status_does_not_say_nothing_can_be_changed_when_own_helpers_are_on(ha, tmp_path):
    ha.states["input_boolean.claude_chime"] = st("input_boolean.claude_chime", "off", friendly_name="Chime")
    async with running_plugin(tmp_path, HOME, values(ha, allow_own_helpers=True), SECRETS) as (c, _, _):
        t = (await call(c, "status"))[1]
        assert "none from these lists, but see allow_own_helpers below" in t and "nothing can be changed" not in t
    async with running_plugin(tmp_path / "b", HOME, values(ha), SECRETS) as (c, _, _):
        assert "(none: nothing can be changed)" in (await call(c, "status"))[1]


async def test_script_and_scene_wording(ha, tmp_path):
    ha.states["input_boolean.claude_x"] = st("input_boolean.claude_x", "off", friendly_name="x")
    pol = Policy(read_only=False, enable_tools=["save_script", "save_scene"])
    cfg = values(ha, allowed_services=["light.turn_on"], write_entity_allowlist=["light.kitchen"])
    async with running_plugin(tmp_path, HOME, cfg, SECRETS, policy=pol) as (c, _, _):
        err, t = await call(c, "save_script", {"script_id": "claude_s", "alias": "S", "actions": [{"service": "light.turn_on", "entity_id": "light.hall"}]})
        assert err and "nothing this connector saves (an automation, script or scene) may change it" in t and "an automation may not" not in t
        err, t = await call(c, "save_scene", {"scene_id": "claude_s", "name": "S", "entities": {"light.kitchen": "off"}})
        assert err and "light.turn_off is not in allowed_services" in t and "write list" not in t
        err, t = await call(c, "save_scene", {"scene_id": "claude_s", "name": "S", "entities": {"light.hall": "on"}})
        assert err and "light.hall is not on the write list" in t and "allowed_services" not in t
        err, t = await call(c, "save_scene", {"scene_id": "claude_s", "name": "S", "entities": {"light.kitchen": "on"}})
        assert not err and "1 entity." in t
