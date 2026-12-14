"""Design 9g, release 0.12.0: create_helper makes eight kinds of helper, and delete_helper removes only helpers Claude created (prefix AND helpers category)."""

import pytest
from mcpopus.pluginconfig import Policy

from conftest import running_plugin
from fake_ha import st
from test_homeassistant import HOME, SECRETS, body, ha, values  # noqa: F401  (ha is a fixture)
from test_homeassistant import call as raw_call

BOTH = Policy(read_only=False, enable_tools=["create_helper", "delete_helper"])


async def call(c, tool, args=None):
    err, text = await raw_call(c, tool, args)
    return err, body(text)


def cfg(ha, **kw):
    return values(ha, **{"claude_category": "Claude", **kw})


def sent(ha):
    return [{k: v for k, v in c.items() if k != "type"} for c in ha.helper_create_calls]


@pytest.mark.parametrize("kind,options,expect", [
    ("input_number", {"min": 5, "max": 30, "step": 0.5, "unit_of_measurement": "C", "initial": 20}, {"name": "claude_t", "min": 5, "max": 30, "step": 0.5, "mode": "slider", "unit_of_measurement": "C", "initial": 20}),
    ("input_number", {}, {"name": "claude_t", "min": 0, "max": 100, "step": 1, "mode": "slider"}),
    ("input_text", {"max": 20, "initial": "hello"}, {"name": "claude_t", "min": 0, "max": 20, "mode": "text", "initial": "hello"}),
    ("input_select", {"options": ["a", "b"], "initial": "b"}, {"name": "claude_t", "options": ["a", "b"], "initial": "b"}),
    ("input_datetime", {"has_time": False}, {"name": "claude_t", "has_date": True, "has_time": False}),
    ("input_button", {}, {"name": "claude_t"}),
    ("counter", {"initial": 3, "step": 2, "minimum": 0, "maximum": 10}, {"name": "claude_t", "initial": 3, "step": 2, "restore": True, "minimum": 0, "maximum": 10}),
    ("timer", {"duration": "0:10:30"}, {"name": "claude_t", "duration": "00:10:30", "restore": False}),
])
async def test_each_kind_sends_exactly_its_validated_fields(ha, tmp_path, kind, options, expect):
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        err, t = await call(c, "create_helper", {"helper_id": "t", "kind": kind, "options": options})
        assert not err and f"Created the helper {kind}.claude_t." in t and "It is in the category Claude" in t, t
    assert sent(ha) == [expect]
    assert ha.writes[0] == f"WS {kind}/create"


@pytest.mark.parametrize("kind,options,expect", [
    ("light", {}, "kind is one of"),
    ("input_boolean", {"min": 1}, "takes no options"),
    ("input_number", {"min": 5, "max": 5}, "min must be below max"),
    ("input_number", {"min": 0, "max": 1e9, "step": 1e-3}, "no more than 100000 steps"),
    ("input_number", {"mode": "dial"}, "slider or box"),
    ("input_number", {"initial": 500}, "initial must be a number between"),
    ("input_number", {"unit_of_measurement": "{{ 1 }}"}, "templates"),
    ("input_number", {"colour": "red"}, "does not take 'colour'"),
    ("input_text", {"min": 9, "max": 3}, "min must not be above max"),
    ("input_text", {"max": 5, "initial": "toolong"}, "at most 5 characters"),
    ("input_select", {"options": ["only"]}, "2 to 20 choices"),
    ("input_select", {"options": ["a", "a"]}, "must be different"),
    ("input_select", {"options": ["a", "b"], "initial": "c"}, "one of the choices"),
    ("input_datetime", {"has_date": False, "has_time": False}, "at least one is true"),
    ("input_button", {"x": 1}, "takes no options"),
    ("counter", {"minimum": 5, "maximum": 1}, "minimum must not be above maximum"),
    ("counter", {"initial": 50, "maximum": 10}, "initial must be between"),
    ("counter", {"step": 0}, "step must be a whole number"),
    ("timer", {"duration": "99:00:00"}, "between one second and 24 hours"),
    ("timer", {"duration": "soon"}, "like 00:05:00"),
])
async def test_bad_options_are_refused_and_nothing_is_sent(ha, tmp_path, kind, options, expect):
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        err, t = await call(c, "create_helper", {"helper_id": "t", "kind": kind, "options": options})
        assert err and expect in t, t
    assert ha.helper_create_calls == [] and ha.writes == []


async def test_initial_belongs_to_input_boolean_only(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        err, t = await call(c, "create_helper", {"helper_id": "t", "kind": "counter", "initial": True})
        assert err and "initial applies to input_boolean only" in t
    assert ha.helper_create_calls == []


async def test_a_hidden_kind_is_refused_like_any_hidden_id(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, cfg(ha, domain_denylist=["counter"]), SECRETS, policy=BOTH) as (c, _, _):
        err, t = await call(c, "create_helper", {"helper_id": "t", "kind": "counter"})
        assert err and "domain_denylist" in t
    assert ha.helper_create_calls == []


def human_helpers(ha):
    ha.states["input_boolean.claude_human"] = st("input_boolean.claude_human", "off", friendly_name="claude_human")  # named like Claude's, made by a human: no category
    ha.helper_items["input_boolean"] = [{"id": "claude_human", "name": "claude_human"}]
    ha.reg_entities.append({"entity_id": "input_boolean.claude_human", "area_id": None, "device_id": None, "categories": {}, "unique_id": "claude_human"})
    ha.states["input_boolean.claude_yaml"] = st("input_boolean.claude_yaml", "off", friendly_name="claude_yaml")  # in the category but defined in YAML: not in the helper list
    ha.reg_entities.append({"entity_id": "input_boolean.claude_yaml", "area_id": None, "device_id": None, "categories": {"helpers": "cat_helpers_claude"}, "unique_id": "claude_yaml"})
    ha.states["input_boolean.car_now"] = st("input_boolean.car_now", "off", friendly_name="Car now")  # an ordinary helper of the owner's
    ha.helper_items["input_boolean"].append({"id": "car_now", "name": "Car now"})
    ha.reg_entities.append({"entity_id": "input_boolean.car_now", "area_id": None, "device_id": None, "categories": {"helpers": "cat_helpers_claude"}, "unique_id": "car_now"})  # even in the category, no prefix
    ha.states["input_boolean.human"] = st("input_boolean.human", "off", friendly_name="Human")
    ha.helper_items["input_boolean"].append({"id": "human", "name": "Human"})
    ha.reg_entities.append({"entity_id": "input_boolean.human", "area_id": None, "device_id": None, "categories": {"helpers": "cat_helpers_claude"}, "unique_id": "human"})


async def test_delete_removes_a_helper_claude_created_and_nothing_else(ha, tmp_path):
    ha.states["input_boolean.other"] = st("input_boolean.other", "off", friendly_name="Other")
    before = set(ha.states)
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        assert not (await call(c, "create_helper", {"helper_id": "temp"}))[0]
        assert not (await call(c, "create_helper", {"helper_id": "gauge", "kind": "input_number"}))[0]
        err, t = await call(c, "delete_helper", {"entity_id": "input_boolean.claude_temp"})
        assert not err and "Deleted the helper input_boolean.claude_temp" in t, t
        assert (await call(c, "get_entity", {"entity_id": "input_boolean.claude_temp"}))[1] == "No such entity."
        err, t = await call(c, "delete_helper", {"entity_id": "input_number.claude_gauge"})
        assert not err
    assert ha.helper_delete_calls == [("input_boolean", "claude_temp"), ("input_number", "claude_gauge")]
    assert set(ha.states) == before


@pytest.mark.parametrize("target", ["input_boolean.claude_human", "input_boolean.claude_yaml", "input_boolean.human", "input_boolean.car_now", "input_boolean.claude_nothing"])
async def test_delete_refuses_anything_that_is_not_claudes_with_one_answer(ha, tmp_path, target):
    human_helpers(ha)
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        err, t = await call(c, "delete_helper", {"entity_id": target})
        assert err and "No such helper that this connector may delete" in t, t
    assert ha.helper_delete_calls == [] and not any("delete" in w for w in ha.writes)


async def test_delete_needs_a_category_setting_and_a_helper_domain(ha, tmp_path):
    human_helpers(ha)
    ha.reg_entities.append({"entity_id": "input_boolean.claude_ok", "area_id": None, "device_id": None, "categories": {"helpers": "cat_helpers_claude"}, "unique_id": "claude_ok"})
    ha.states["input_boolean.claude_ok"] = st("input_boolean.claude_ok", "off", friendly_name="ok")
    ha.helper_items["input_boolean"].append({"id": "claude_ok", "name": "ok"})
    async with running_plugin(tmp_path / "a", HOME, values(ha), SECRETS, policy=BOTH) as (c, _, _):  # no claude_category set
        err, t = await call(c, "delete_helper", {"entity_id": "input_boolean.claude_ok"})
        assert err and "may delete" in t
    async with running_plugin(tmp_path / "b", HOME, cfg(ha, entity_denylist=["input_boolean.claude_ok"]), SECRETS, policy=BOTH) as (c, _, _):  # hidden looks missing
        err, t = await call(c, "delete_helper", {"entity_id": "input_boolean.claude_ok"})
        assert err and "may delete" in t
    async with running_plugin(tmp_path / "c", HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        assert (await call(c, "delete_helper", {"entity_id": "light.kitchen"}))[0]
        assert (await call(c, "delete_helper", {"entity_id": "claude_ok"}))[0]
    assert ha.helper_delete_calls == []


async def test_a_non_administrator_cannot_delete_and_is_paused(ha, tmp_path):
    ha.states["input_boolean.claude_ok"] = st("input_boolean.claude_ok", "off", friendly_name="ok")
    ha.reg_entities.append({"entity_id": "input_boolean.claude_ok", "area_id": None, "device_id": None, "categories": {"helpers": "cat_helpers_claude"}, "unique_id": "claude_ok"})
    ha.helper_items["input_boolean"] = [{"id": "claude_ok"}]
    ha.token_is_admin = False
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        err, t = await call(c, "delete_helper", {"entity_id": "input_boolean.claude_ok"})
        assert err and "administrator" in t
    assert ha.helper_delete_calls == []


async def test_delete_helper_is_off_until_ticked_and_is_admin_tier(ha, tmp_path):
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=Policy(read_only=False, enable_tools=["create_helper"])) as (c, lp, _):
        assert "delete_helper" not in {t.name for t in (await c.list_tools()).tools}
        assert {m.name: m.tier for m in lp.declared if m.name == "delete_helper"} == {"delete_helper": "admin"}
        assert (await call(c, "delete_helper", {"entity_id": "input_boolean.claude_x"}))[0]


async def test_delete_never_works_without_the_category_setting_even_for_an_uncategorised_helper(ha, tmp_path):
    human_helpers(ha)  # input_boolean.claude_human has the prefix and no category
    async with running_plugin(tmp_path, HOME, values(ha), SECRETS, policy=BOTH) as (c, _, _):  # claude_category empty: "no category" must not equal "no setting"
        err, t = await call(c, "delete_helper", {"entity_id": "input_boolean.claude_human"})
        assert err and "may delete" in t
    assert ha.helper_delete_calls == [] and not any("delete" in w for w in ha.writes)


async def test_delete_only_handles_helper_domains_even_for_a_prefixed_entity_in_the_category(ha, tmp_path):
    ha.states["light.claude_lamp"] = st("light.claude_lamp", "off", friendly_name="Lamp")
    ha.reg_entities.append({"entity_id": "light.claude_lamp", "area_id": None, "device_id": None, "categories": {"helpers": "cat_helpers_claude"}, "unique_id": "claude_lamp"})
    async with running_plugin(tmp_path, HOME, cfg(ha), SECRETS, policy=BOTH) as (c, _, _):
        err, t = await call(c, "delete_helper", {"entity_id": "light.claude_lamp"})
        assert err and "entity_id must be a helper" in t
    assert not any("delete" in w for w in ha.writes) and "light.claude_lamp" in ha.states
