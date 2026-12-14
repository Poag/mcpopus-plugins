"""Design section 9f, release 0.10.0: scripts, scenes, labels and bulk_control. Each is off until ticked, stays inside the owner's prefix and lists,
is checked before anything is sent, and (for scripts and scenes) is checked again when it runs."""

import pytest
from mcpopus.pluginconfig import Policy

from conftest import running_plugin
from fake_ha import st
from test_homeassistant import HOME, SECRETS, body, ha, values  # noqa: F401  (ha is a fixture)
from test_homeassistant import call as raw_call

TOOLS = ["save_script", "run_script", "delete_script", "save_scene", "activate_scene", "delete_scene", "bulk_control", "save_label", "delete_label"]
ALL = Policy(read_only=False, enable_tools=TOOLS)


async def call(c, tool, args=None):
    err, text = await raw_call(c, tool, args)
    return err, body(text)


def wcfg(ha, **kw):
    return values(ha, **{"allowed_services": ["light.turn_on", "light.turn_off"], "write_entity_allowlist": ["light.kitchen", "light.hall"], **kw})


SCRIPT = {"script_id": "claude_evening", "alias": "Claude evening", "actions": [{"service": "light.turn_on", "entity_id": "light.kitchen", "data": {"brightness": 100}},
                                                                             {"delay": "00:00:05"}, {"service": "light.turn_off", "entity_id": "light.hall"}]}


def nothing_changed(ha):
    return ha.item_saved == [] and not any(m != "GET" for m, _ in ha.config_calls) and ha.service_calls == [] and ha.writes == []


async def test_all_new_write_tools_are_off_until_ticked_by_name(ha, tmp_path):
    async with running_plugin(tmp_path / "a", HOME, wcfg(ha), SECRETS) as (c, lp, _):
        served = {t.name for t in (await c.list_tools()).tools}
        assert not served & set(TOOLS)
        assert {m.name: m.tier for m in lp.declared if m.name in TOOLS} == {"save_script": "write", "run_script": "write", "delete_script": "admin", "save_scene": "write",
                                                                           "activate_scene": "write", "delete_scene": "admin", "bulk_control": "write", "save_label": "write", "delete_label": "admin"}
    async with running_plugin(tmp_path / "b", HOME, wcfg(ha), SECRETS, policy=Policy(read_only=False, enable_tools=["save_script"])) as (c, _, _):
        assert (await call(c, "save_scene", {"scene_id": "claude_x", "name": "X", "entities": {"light.kitchen": "on"}}))[0]
        assert (await call(c, "run_script", {"script_id": "claude_evening"}))[0]
    assert nothing_changed(ha)


async def test_a_script_is_saved_in_homeassistants_format_and_run(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_script", SCRIPT)
        assert not err and "Created script claude_evening" in t and "entity: script.claude_evening" in t, t
        assert ha.item_saved == [("script", {"alias": "Claude evening", "mode": "single", "sequence": [
            {"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}, "data": {"brightness": 100}}, {"delay": "00:00:05"},
            {"action": "light.turn_off", "target": {"entity_id": "light.hall"}}]})]
        err, t = await call(c, "run_script", {"script_id": "claude_evening"})
        assert not err and "Ran script.claude_evening" in t and "script state before:" in t and "script state after:" in t
        assert ha.service_calls == [("script", "turn_on", {"entity_id": "script.claude_evening"})]
        err, t = await call(c, "save_script", {**SCRIPT, "alias": "Changed"})
        assert not err and "Updated script claude_evening" in t


@pytest.mark.parametrize("change,expect", [
    ({"script_id": "evening"}, "must start with claude_"),
    ({"script_id": "claude_"}, "must start with claude_"),
    ({"actions": [{"service": "lock.unlock", "entity_id": "lock.front_door"}]}, "allowed_services"),
    ({"actions": [{"service": "light.turn_on", "entity_id": "light.bedroom"}]}, "not on the write list"),
    ({"actions": [{"service": "light.turn_on", "entity_id": "light.kitchen", "data": {"x": "{{ 1 }}"}}]}, "template"),
    ({"actions": [{"delay": "00:00:05"}]}, "at least one service action"),
    ({"actions": []}, "one to 10 actions"),
    ({"mode": "parallel"}, "mode is single or restart"),
    ({"alias": ""}, "alias"),
    ({"actions": [{"service": "light.turn_on", "entity_id": "person.alex"}]}, "domain_denylist"),
])
async def test_a_script_outside_the_fences_is_refused_and_nothing_is_sent(ha, tmp_path, change, expect):
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_script", {**SCRIPT, **change})
        assert err and expect in t, t
    assert nothing_changed(ha)


async def test_a_script_cannot_reuse_another_scripts_name(ha, tmp_path):
    ha.states["script.mine"] = st("script.mine", "off", friendly_name="Claude evening")
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_script", SCRIPT)
        assert err and "already exists" in t
    assert nothing_changed(ha)


async def test_only_prefixed_scripts_can_be_run_or_deleted(ha, tmp_path):
    ha.states["script.human"] = st("script.human", "off", friendly_name="Human")
    ha.item_configs["script"]["human"] = {"alias": "Human", "sequence": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}]}
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        for tool in ("run_script", "delete_script"):
            err, t = await call(c, tool, {"script_id": "human"})
            assert err and "must start with claude_" in t
        assert (await call(c, "run_script", {"script_id": "claude_missing"}))[0]
        assert (await call(c, "delete_script", {"script_id": "claude_missing"}))[1] == "No such script."
    assert ha.service_calls == [] and "human" in ha.item_configs["script"]
    assert not any(m == "DELETE" for m, _ in ha.config_calls)


async def test_a_script_is_checked_again_when_it_runs(ha, tmp_path):
    async with running_plugin(tmp_path / "a", HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        assert not (await call(c, "save_script", SCRIPT))[0]
    # the owner narrows the lists afterwards: the saved script keeps its old steps, but may not run
    for cfg, expect in ((wcfg(ha, write_entity_allowlist=["light.kitchen"]), "not on the write list"), (wcfg(ha, allowed_services=["light.turn_on"]), "allowed_services"),
                        (wcfg(ha, entity_denylist=["light.hall"]), "entity_denylist"), (wcfg(ha, allowed_services=[], write_entity_allowlist=[]), "allowed_services")):
        async with running_plugin(tmp_path / expect.replace(" ", "_") / str(len(str(cfg))), HOME, cfg, SECRETS, policy=ALL) as (c, _, _):
            err, t = await call(c, "run_script", {"script_id": "claude_evening"})
            assert err and "not allowed to run now" in t and expect in t, t
    assert ha.service_calls == []


async def test_a_script_edited_by_hand_with_a_foreign_step_does_not_run(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        assert not (await call(c, "save_script", SCRIPT))[0]
        for bad in ({"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}, {"action": "light.turn_on", "target": {"area_id": "kitchen"}},
                    {"wait_template": "{{ true }}"}, {"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}, "data": {"b": "{{ 1 }}"}}):
            ha.item_configs["script"]["claude_evening"]["sequence"].append(bad)
            err, t = await call(c, "run_script", {"script_id": "claude_evening"})
            assert err and "not allowed to run now" in t, bad
            ha.item_configs["script"]["claude_evening"]["sequence"].pop()
    assert ha.service_calls == []


async def test_script_calls_by_a_non_administrator_are_refused_and_paused(ha, tmp_path):
    ha.token_is_admin = False
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_script", SCRIPT)
        assert err and "administrator" in t
        err, t = await call(c, "save_script", SCRIPT)
        assert err and "paused for 60 seconds" in t
    assert ha.item_saved == []


async def test_delete_script_removes_only_the_prefixed_one(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        assert not (await call(c, "save_script", SCRIPT))[0]
        err, t = await call(c, "delete_script", {"script_id": "claude_evening"})
        assert not err and "Deleted script claude_evening" in t and "claude_evening" not in ha.item_configs["script"]


SCENE = {"scene_id": "claude_movie", "name": "Claude movie", "entities": {"light.kitchen": {"state": "on", "brightness": 40, "rgb_color": [255, 100, 0]}, "light.hall": "off"}}


async def test_a_scene_is_saved_and_activated(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_scene", SCENE)
        assert not err and "Created scene claude_movie" in t and "2 entities" in t, t
        assert ha.item_saved == [("scene", {"id": "claude_movie", "name": "Claude movie", "entities": {"light.kitchen": {"state": "on", "brightness": 40, "rgb_color": [255, 100, 0]}, "light.hall": {"state": "off"}}})]
        err, t = await call(c, "activate_scene", {"scene_id": "claude_movie"})
        assert not err and "Activated scene." in t.replace("scene.claude_movie", "scene.")
        assert ha.service_calls[-1][:2] == ("scene", "turn_on") and ha.service_calls[-1][2]["entity_id"].startswith("scene.")


@pytest.mark.parametrize("entities,expect", [
    ({"light.kitchen": "dim"}, "must be on or off"),
    ({"light.kitchen": {"state": "on", "effect": "rainbow"}}, "does not support"),
    ({"light.kitchen": {"state": "on", "brightness": 300}}, "between 0 and 255"),
    ({"light.kitchen": {"state": "on", "rgb_color": [1, 2]}}, "rgb_color"),
    ({"light.kitchen": {"state": "off", "brightness": 10}}, "cannot also have attributes"),
    ({"light.bedroom": "on"}, "light.bedroom is not on the write list"),  # on no write list
    ({"switch.garage_fan": "on"}, "switch.turn_on is not in allowed_services"),  # switch.turn_on is not in allowed_services
    ({"lock.front_door": "on"}, "domain_denylist"),
    ({"light.nothing": "on"}, "does not exist"),
    ({}, "one to 10 entities"),
])
async def test_a_scene_outside_the_fences_is_refused(ha, tmp_path, entities, expect):
    async with running_plugin(tmp_path, HOME, wcfg(ha, write_entity_allowlist=["light.kitchen", "light.hall", "switch.garage_fan"]), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_scene", {**SCENE, "entities": entities})
        assert err and expect in t, t
    assert nothing_changed(ha)


async def test_a_scene_needs_the_service_for_each_state(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, wcfg(ha, allowed_services=["light.turn_on"]), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "save_scene", SCENE)  # light.hall is off, which calls light.turn_off
        assert err and "light.turn_off" in t
    assert nothing_changed(ha)


async def test_a_scene_is_checked_again_when_activated(ha, tmp_path):
    async with running_plugin(tmp_path / "a", HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        assert not (await call(c, "save_scene", SCENE))[0]
    async with running_plugin(tmp_path / "b", HOME, wcfg(ha, write_entity_allowlist=["light.kitchen"]), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "activate_scene", {"scene_id": "claude_movie"})
        assert err and "not allowed to run now" in t
    assert ha.service_calls == []
    async with running_plugin(tmp_path / "c", HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        assert (await call(c, "activate_scene", {"scene_id": "movie"}))[0]  # not prefixed
        assert (await call(c, "activate_scene", {"scene_id": "claude_missing"}))[0]
        assert (await call(c, "delete_scene", {"scene_id": "claude_missing"}))[1] == "No such scene."
        err, t = await call(c, "delete_scene", {"scene_id": "claude_movie"})
        assert not err and "claude_movie" not in ha.item_configs["scene"]


async def test_bulk_control_checks_every_call_before_making_any(ha, tmp_path):
    good = {"domain": "light", "service": "turn_off", "entity_id": "light.kitchen"}
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "bulk_control", {"calls": [good, {"domain": "light", "service": "turn_on", "entity_id": "light.bedroom"}]})
        assert err and "Call 2 is not allowed, so nothing was done" in t and "write list" in t
        assert ha.service_calls == []
        err, t = await call(c, "bulk_control", {"calls": [good, {"domain": "lock", "service": "unlock", "entity_id": "lock.front_door"}]})
        assert err and "Call 2" in t and ha.service_calls == []
        err, t = await call(c, "bulk_control", {"calls": [good, {**good, "area_id": "kitchen"}]})
        assert err and "only domain, service, entity_id and optionally data" in t
        err, t = await call(c, "bulk_control", {"calls": [good, {**good, "data": {"area_id": "x"}}]})
        assert err and "may not name targets" in t and ha.service_calls == []
        err, t = await call(c, "bulk_control", {"calls": [good, {**good, "entity_id": "light.hall", "service": "turn_on", "data": {"brightness": 50}}]})
        assert not err and "Made 2 calls." in t and "light.turn_off on light.kitchen: on" in t
    assert [(d, s, b["entity_id"]) for d, s, b in ha.service_calls] == [("light", "turn_off", "light.kitchen"), ("light", "turn_on", "light.hall")]


async def test_bulk_control_has_a_size_limit_and_counts_against_the_rate_limit(ha, tmp_path):
    one = {"domain": "light", "service": "turn_off", "entity_id": "light.kitchen"}
    async with running_plugin(tmp_path, HOME, wcfg(ha, max_writes_per_minute=3), SECRETS, policy=ALL) as (c, _, _):
        assert (await call(c, "bulk_control", {"calls": []}))[0]
        assert (await call(c, "bulk_control", {"calls": [one] * 11}))[0]
        err, t = await call(c, "bulk_control", {"calls": [one] * 4})
        assert err and "more than 3 service calls" in t and ha.service_calls == []
        assert not (await call(c, "bulk_control", {"calls": [one] * 3}))[0]
        err, t = await call(c, "bulk_control", {"calls": [one]})
        assert err and "more than 3" in t
    assert len(ha.service_calls) == 3


async def test_bulk_control_reports_a_failure_and_stops(ha, tmp_path):
    ha.call_status = 500
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "bulk_control", {"calls": [{"domain": "light", "service": "turn_off", "entity_id": "light.kitchen"}, {"domain": "light", "service": "turn_off", "entity_id": "light.hall"}]})
        assert err and "Call 1" in t and "failed" in t and "The rest were not made" in t
    assert len(ha.service_calls) == 1


def label_handlers(ha):
    def create(m):
        ha.labels.append({"label_id": m["name"].lower(), "name": m["name"]})
        return True, {"label_id": m["name"].lower(), "name": m["name"]}, ""

    def delete(m):
        ha.labels[:] = [x for x in ha.labels if x["label_id"] != m["label_id"]]
        return True, None, ""
    ha.ws_handlers["config/label_registry/create"], ha.ws_handlers["config/label_registry/delete"] = create, delete
    ha.ws_write_types |= {"config/label_registry/create", "config/label_registry/delete"}


async def test_labels_are_created_and_deleted_only_with_the_prefix(ha, tmp_path):
    label_handlers(ha)
    ha.labels.append({"label_id": "lighting", "name": "Lighting"})
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        for bad in ("Lighting", "Cinema", "claude_", "x" * 61, "claude_{{ 1 }}", "claude_a\x07"):
            assert (await call(c, "save_label", {"name": bad}))[0], bad
        assert ha.ws_log == []
        err, t = await call(c, "save_label", {"name": "claude_movie", "description": "Movie night"})
        assert not err and "Created the label claude_movie (id claude_movie)" in t
        err, t = await call(c, "save_label", {"name": "CLAUDE_Movie"})
        assert err and "already exists" in t
        err, t = await call(c, "delete_label", {"label_id": "lighting"})
        assert err and "No such label that this connector may delete" in t and any(x["label_id"] == "lighting" for x in ha.labels)
        err, t = await call(c, "delete_label", {"label_id": "claude_movie"})
        assert not err and not any(x["label_id"] == "claude_movie" for x in ha.labels)
    assert [m["type"] for m in ha.ws_log] == ["config/label_registry/create", "config/label_registry/delete"]


async def test_bulk_control_says_one_call_for_one(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, wcfg(ha), SECRETS, policy=ALL) as (c, _, _):
        err, t = await call(c, "bulk_control", {"calls": [{"domain": "light", "service": "turn_off", "entity_id": "light.kitchen"}]})
        assert not err and t.startswith("Made 1 call.\n")
