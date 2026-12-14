"""Design 9g, release 0.13.0: zones, energy settings, Assist pipelines, find_references, fire_event and reload_integration."""

import pytest
from mcpopus.pluginconfig import Policy

from conftest import running_plugin
from fake_ha import st
from test_homeassistant import HOME, SECRETS, body, ha, values  # noqa: F401  (ha is a fixture)
from test_homeassistant import call as raw_call

W = Policy(read_only=False, enable_tools=["fire_event", "reload_integration", "list_integrations"])


async def call(c, tool, args=None):
    err, text = await raw_call(c, tool, args)
    return err, body(text)


async def test_zones_never_show_positions(ha, tmp_path):
    ha.states["zone.home"] = st("zone.home", "2", friendly_name="Home", latitude=51.5, longitude=-0.12, radius=100, passive=False)
    ha.states["zone.work"] = st("zone.work", "0", friendly_name="Work", latitude=52.1, longitude=-1.1, radius=250, passive=True)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "list_zones")
        assert not err and "zone.home | Home | 2 people | radius 100 m" in t and "zone.work | Work | 0 people | radius 250 m | passive" in t
        assert "51.5" not in t and "-0.12" not in t and "52.1" not in t
    async with running_plugin(tmp_path / "b", HOME, values(ha, entity_denylist=["zone.work"]), SECRETS) as (c, _, _):
        assert "zone.work" not in (await call(c, "list_zones"))[1]


async def test_energy_settings_are_withheld_when_they_name_a_hidden_entity(ha, tmp_path):
    ha.ws_handlers["energy/get_prefs"] = lambda m: (True, {"energy_sources": [{"type": "grid", "flow_from": [{"stat_energy_from": "sensor.kitchen_temperature"}]}], "device_consumption": []}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "get_energy_prefs")
        assert not err and "sensor.kitchen_temperature" in t
    ha.ws_handlers["energy/get_prefs"] = lambda m: (True, {"energy_sources": [{"type": "grid", "flow_from": [{"stat_energy_from": "sensor.kitchen_temperature"}, {"stat_energy_from": "lock.front_door"}]}]}, "")
    async with running_plugin(tmp_path / "b", HOME, values(ha), SECRETS) as (c, _, _):
        assert (await call(c, "get_energy_prefs"))[1] == "No energy settings available."


async def test_assist_pipelines_do_not_name_hidden_engines(ha, tmp_path):
    ha.ws_handlers["assist_pipeline/pipeline/list"] = lambda m: (True, {"preferred_pipeline": "p1", "pipelines": [
        {"id": "p1", "name": "Home", "language": "en", "conversation_engine": "conversation.home_assistant", "stt_engine": "stt.whisper", "tts_engine": "tts.piper"},
        {"id": "p2", "name": "Secret", "language": "en", "conversation_engine": "lock.front_door", "stt_engine": None, "tts_engine": "tts.piper"}]}, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "list_assist_pipelines")
        assert not err and "Home | en | conversation conversation.home_assistant | stt stt.whisper | tts tts.piper | preferred" in t
        assert "Secret | en | conversation - | stt - | tts tts.piper" in t and "lock.front_door" not in t


def reference_home(ha):
    ha.states["script.porch"] = st("script.porch", "off", friendly_name="Porch script")
    ha.item_configs["script"]["porch"] = {"alias": "Porch", "sequence": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}]}
    ha.states["scene.evening"] = st("scene.evening", "unknown", friendly_name="Evening", id="evening")
    ha.item_configs["scene"]["evening"] = {"id": "evening", "name": "Evening", "entities": {"light.kitchen": {"state": "on"}}}


async def test_find_references_looks_in_automations_scripts_and_scenes(ha, tmp_path):
    reference_home(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "find_references", {"entity_id": "light.kitchen"})
        assert not err and "3 places use light.kitchen" in t
        assert "automation automation.porch_evening" in t and "script script.porch" in t and "scene scene.evening" in t
        assert (await call(c, "find_references", {"entity_id": "light.hall"}))[1].startswith("No references found")
    assert not any(m != "GET" for m, _ in ha.config_calls) and ha.writes == [] and ha.service_calls == []


async def test_find_references_does_not_scan_for_or_through_hidden_things(ha, tmp_path):
    reference_home(ha)
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        assert (await call(c, "find_references", {"entity_id": "lock.front_door"}))[1] == (await call(c, "find_references", {"entity_id": "light.nothing"}))[1]  # a hidden entity: nothing is even looked up
        assert (await call(c, "find_references", {"entity_id": "light.nothing"}))[1].startswith("No references found")
    assert ha.config_calls == []
    async with running_plugin(tmp_path / "b", HOME, values(ha, entity_denylist=["automation.secret_*", "script.*"]), SECRETS) as (c, _, _):
        err, t = await call(c, "find_references", {"entity_id": "light.bedroom"})
        assert t.startswith("No references found") and "secret_routine" not in t  # automation.secret_routine uses it, but it is hidden
        t = (await call(c, "find_references", {"entity_id": "light.kitchen"}))[1]
        assert "script.porch" not in t and "automation.porch_evening" in t


async def test_find_references_by_a_non_administrator_is_refused(ha, tmp_path):
    ha.token_is_admin = False
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, _, _):
        err, t = await call(c, "find_references", {"entity_id": "light.kitchen"})
        assert err and "administrator" in t


async def test_off_until_ticked(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS) as (c, lp, _):
        assert not {"fire_event", "reload_integration"} & {t.name for t in (await c.list_tools()).tools}
        assert {m.name: m.tier for m in lp.declared if m.name in ("fire_event", "reload_integration")} == {"fire_event": "write", "reload_integration": "admin"}
        assert (await call(c, "fire_event", {"event_type": "claude_x"}))[0] and (await call(c, "reload_integration", {"entry_id": "abcdefghij"}))[0]
    assert ha.events == [] and ha.entry_reloads == []


async def test_fire_event_sends_one_prefixed_event(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=W) as (c, _, _):
        err, t = await call(c, "fire_event", {"event_type": " Claude_Movie_Night ", "data": {"scene": "dim", "level": 3, "loud": False}})
        assert not err and "Fired the event claude_movie_night with 3 field(s)." in t
        assert not (await call(c, "fire_event", {"event_type": "claude_ping"}))[0]
    assert ha.events == [("claude_movie_night", {"scene": "dim", "level": 3, "loud": False}), ("claude_ping", {})]


@pytest.mark.parametrize("args,expect", [
    ({"event_type": "homeassistant_start"}, "must start with claude_"),
    ({"event_type": "call_service"}, "must start with claude_"),
    ({"event_type": "claude_"}, "must start with claude_"),
    ({"event_type": "claude_a/b"}, "must start with claude_"),
    ({"event_type": "claude_" + "x" * 41}, "must start with claude_"),
    ({"event_type": "claude_x", "data": {"target": "light.kitchen"}}, "may not"),
    ({"event_type": "claude_x", "data": {"note": "light.kitchen"}}, "other entities"),
    ({"event_type": "claude_x", "data": {"entity_id": "light.kitchen"}}, "may not name targets"),
    ({"event_type": "claude_x", "data": {"a": {"b": 1}}}, "simple values only"),
    ({"event_type": "claude_x", "data": {"a": ["x"]}}, "simple values only"),
    ({"event_type": "claude_x", "data": {"a": "{{ 1 }}"}}, "templates"),
    ({"event_type": "claude_x", "data": {f"k{i}": 1 for i in range(21)}}, "at most 20 fields"),
])
async def test_fire_event_refusals_send_nothing(ha, tmp_path, args, expect):
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=W) as (c, _, _):
        err, t = await call(c, "fire_event", args)
        assert err and expect in t, t
    assert ha.events == [] and ha.writes == []


async def test_fire_event_by_a_non_administrator_and_the_rate_limit(ha, tmp_path):
    ha.token_is_admin = False
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=W) as (c, _, _):
        err, t = await call(c, "fire_event", {"event_type": "claude_x"})
        assert err and "administrator" in t
    ha.token_is_admin = True
    async with running_plugin(tmp_path / "b", HOME, values(ha, max_writes_per_minute=2), SECRETS, policy=W) as (c, _, _):
        assert not (await call(c, "fire_event", {"event_type": "claude_a"}))[0] and not (await call(c, "fire_event", {"event_type": "claude_b"}))[0]
        err, t = await call(c, "fire_event", {"event_type": "claude_c"})
        assert err and "Too many" in t
    assert [e for e, _ in ha.events] == ["claude_a", "claude_b"]


ENTRIES = [{"entry_id": "01ABCDEFGHJKMNPQRSTVWXYZ12", "domain": "hue", "title": "Hue", "state": "setup_retry"},
           {"entry_id": "01ZZZZZZZZZZZZZZZZZZZZZZ99", "domain": "old", "title": "Old", "state": "not_loaded", "disabled_by": "user"}]


async def test_reload_integration_only_reloads_an_existing_enabled_entry(ha, tmp_path):
    ha.ws_handlers["config_entries/get"] = lambda m: (True, ENTRIES, "")
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=W) as (c, _, _):
        err, t = await call(c, "reload_integration", {"entry_id": "01ABCDEFGHJKMNPQRSTVWXYZ12"})
        assert not err and "reload hue (Hue)" in t
        for bad, expect in (("01ZZZZZZZZZZZZZZZZZZZZZZ99", "disabled"), ("01NOSUCHENTRYNOSUCHENTRY99", "No such integration entry"), ("../x", "Use the id shown by list_integrations"), ("", "Use the id shown")):
            err, t = await call(c, "reload_integration", {"entry_id": bad})
            assert err and expect in t, (bad, t)
    assert ha.entry_reloads == ["01ABCDEFGHJKMNPQRSTVWXYZ12"]


async def test_list_integrations_shows_the_entry_id_and_a_non_administrator_cannot_reload(ha, tmp_path):
    ha.ws_handlers["config_entries/get"] = lambda m: (True, ENTRIES, "")
    ha.token_is_admin = True
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=W) as (c, _, _):
        assert "hue | Hue | setup_retry | id 01ABCDEFGHJKMNPQRSTVWXYZ12" in (await call(c, "list_integrations"))[1]
    ha.token_is_admin = False
    ha.ws_handlers["config_entries/get"] = lambda m: (True, ENTRIES, "")
    async with running_plugin(tmp_path / "b", HOME, values(ha), SECRETS, policy=W) as (c, _, _):
        err, t = await call(c, "reload_integration", {"entry_id": "01ABCDEFGHJKMNPQRSTVWXYZ12"})
        assert err and "administrator" in t and "access token" not in t and ha.entry_reloads == []
