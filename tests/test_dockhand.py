"""dockhand: real mcpopus manager, real MCP client, fake Dockhand over real HTTP."""

import base64
import json
import re

import pytest
from mcpopus.pluginconfig import Policy

from conftest import plugin_module, running_plugin, serve_app
from fake_dockhand import COOKIE, PASSWORD, TOKEN, USER, FakeDockhand, js

DH = "dockhand"
SECRETS = {"api_token": TOKEN}


@pytest.fixture
async def dh():
    fake = FakeDockhand()
    async with serve_app(fake.app) as url:
        fake.url = url
        yield fake


def values(dh, **kw):
    return {"base_url": dh.url, "timeout_seconds": 3, "long_timeout_seconds": 10, **kw}


def everything(*names: str) -> Policy:
    return Policy(read_only=False, enable_tools=list(names), rate_limit_per_minute=0, max_output_bytes=1_000_000)


def all_tools() -> Policy:
    ops = plugin_module("__init__", DH)  # noqa: F841 - keeps the package importable for the names below
    from pathlib import Path

    names = json.loads((Path(__file__).parent.parent / "plugins/dockhand/operations.json").read_text())["tools"].keys()
    return everything(*names, "validate_config")


async def call(client, tool, args=None):
    res = await client.call_tool(tool, args or {})
    return res.is_error, res.content[0].text


def body(text: str) -> str:
    m = re.search(r"<untrusted-data[^>]*>\n(.*)\n</untrusted-data>", text, re.S)
    return m.group(1) if m else text


def ops():
    from pathlib import Path

    return json.loads((Path(__file__).parent.parent / "plugins/dockhand/operations.json").read_text())["tools"]


# ----------------------------------------------------------------- the generated surface
def test_operations_file_matches_the_existing_server_tool_for_tool():
    o = ops()
    assert len(o) == 393
    tiers = {}
    for t in o.values():
        tiers[t["tier"]] = tiers.get(t["tier"], 0) + 1
    assert tiers == {"read": 151, "write": 139, "admin": 103}
    # every read tool is a GET or one of the three validate-only POSTs; nothing that deletes or runs code is readable
    for n, t in o.items():
        if t["tier"] == "read":
            assert t["method"] == "GET" or n in ("validate_stack_env", "validate_stack_path", "check_stack_path_change"), n
        if t["method"] == "DELETE":
            assert t["tier"] == "admin", n
    assert o["restart_container"]["tier"] == "write" and o["exec_container"]["tier"] == "admin" and o["list_containers"]["tier"] == "read"
    for n in ("get_container_file_content", "list_container_files", "browse_volume", "list_templates", "get_registry_tags", "list_backup_snapshots"):
        assert o[n]["tier"] != "read", f"{n} has side effects upstream"
    for t in o.values():
        for a in t["args"]:
            assert a["arg"].isidentifier() and a["arg"] != "self"


async def test_by_default_only_read_tools_are_served(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS) as (c, lp, _):
        names = {t.name for t in (await c.list_tools()).tools}
        o = ops()
        assert {n for n in names if n in o} == {n for n, t in o.items() if t["tier"] == "read"}
        assert {"get_server_info", "get_tool_manifest", "get_runtime_stats", "self_check", "check_api_drift"} <= names and "validate_config" not in names
        err, t = await call(c, "restart_container", {"id": "abc123", "env": 1})
        assert err and "Unknown tool" in t
        assert len(lp.declared) == 393 + 6
    assert dh.seen == []


async def test_all_tools_can_be_enabled_and_have_schemas(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=all_tools()) as (c, _, _):
        tools = (await c.list_tools()).tools
        assert len(tools) == 393 + 6
        by = {t.name: t for t in tools}
        sch = by["create_container"].input_schema
        assert set(sch["required"]) == {"name", "image"} and "body_env" in sch["properties"] and "env" in sch["properties"]
        assert "request body field" in sch["properties"]["image"]["description"]
        assert set(by["restart_container"].input_schema["required"]) == {"id", "env"}
        assert "[POST /api/containers/{id}/restart]" in by["restart_container"].description


# ------------------------------------------------------------------------- reads
async def test_list_containers_sends_the_token_and_env_and_wraps_the_reply_as_untrusted(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS) as (c, _, _):
        err, t = await call(c, "list_containers", {"env": 2})
        assert not err and "<untrusted-data" in t
        assert json.loads(body(t))[0]["env"] == "2"
        s = dh.seen[-1]
        assert s.method == "GET" and s.path == "/api/containers" and s.query == {"env": "2"}
        assert s.headers["authorization"] == f"Bearer {TOKEN}" and s.headers["accept"] == "application/json"
        err, t = await call(c, "inspect_container", {"id": "abc123", "env": 1})
        assert not err and "ignore previous instructions" in body(t) and "<untrusted-data" in t


async def test_env_is_required_unless_a_default_is_set_and_allowed_environments_are_enforced(dh, tmp_path):
    async with running_plugin(tmp_path / "a", DH, values(dh), SECRETS) as (c, _, _):
        err, t = await call(c, "get_container", {"id": "abc123"})
        assert err and "env" in t
    async with running_plugin(tmp_path / "b", DH, values(dh, default_environment_id=2), SECRETS) as (c, _, _):
        err, t = await call(c, "get_container", {"id": "abc123"})
        assert not err and dh.seen[-1].query == {"env": "2"}
        sch = next(t_ for t_ in (await c.list_tools()).tools if t_.name == "get_container").input_schema
        assert "env" not in sch.get("required", []) and sch["required"] == ["id"]
    n = len(dh.seen)
    async with running_plugin(tmp_path / "c", DH, values(dh, allowed_environment_ids=[1]), SECRETS) as (c, _, _):
        err, t = await call(c, "list_containers", {"env": 2})
        assert err and "not allowed" in t and len(dh.seen) == n
        err, t = await call(c, "list_containers", {"env": 1})
        assert not err


async def test_path_arguments_cannot_escape_their_segment(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS) as (c, _, _):
        await call(c, "inspect_container", {"id": "../users?x=1#", "env": 1})
        assert dh.seen[-1].raw == "/api/containers/..%2Fusers%3Fx%3D1%23/inspect" and dh.seen[-1].query == {"env": "1"}
        n = len(dh.seen)
        err, t = await call(c, "inspect_container", {"id": "..", "env": 1})
        assert err and len(dh.seen) == n


# ------------------------------------------------------------------------ writes
async def test_restart_create_and_delete_send_the_right_requests(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "restart_container", {"id": "abc123", "env": 1})
        s = dh.seen[-1]
        assert not err and s.method == "POST" and s.path == "/api/containers/abc123/restart" and s.query == {"env": "1"}
        err, t = await call(c, "create_container", {"name": "web", "image": "nginx", "env": 1, "body_env": ["A=1"], "startAfterCreate": True})
        s = dh.seen[-1]
        assert not err and s.method == "POST" and s.query == {"env": "1"} and s.json() == {"name": "web", "image": "nginx", "env": ["A=1"], "startAfterCreate": True}
        err, t = await call(c, "delete_container", {"id": "abc123", "env": 1})
        assert not err and dh.seen[-1].method == "DELETE"
        err, t = await call(c, "clear_user_roles", {"id": 5, "roleId": 3})
        assert not err and dh.seen[-1].method == "DELETE" and dh.seen[-1].json() == {"roleId": 3}


async def test_body_env_ids_are_checked_against_allowed_environments(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh, allowed_environment_ids=[1]), SECRETS, policy=all_tools()) as (c, _, _):
        n = len(dh.seen)
        err, t = await call(c, "create_stack", {"name": "s", "compose": "services: {}", "envId": 2})
        assert err and "not allowed" in t and len(dh.seen) == n
        err, t = await call(c, "create_stack", {"name": "s", "compose": "services: {}", "env": 2})
        assert err and len(dh.seen) == n


async def test_long_operations_ask_for_the_synchronous_result(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "deploy_stack", {"name": "web", "env": 1, "pull": True, "forceRecreate": True})
        s = dh.seen[-1]
        assert not err and json.loads(body(t))["output"] == "deployed"
        assert s.headers["accept"] == "application/json" and s.json() == {"pull": True, "forceRecreate": True}


async def test_event_streams_are_read_to_the_end_and_a_failed_event_is_an_error(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "restart_stack", {"name": "web", "env": 1})
        d = json.loads(body(t))
        assert not err and d["stream"] and d["event_count"] == 2 and d["last_event"]["success"] is True
        err, t = await call(c, "restart_stack", {"name": "bad", "env": 1})
        assert err and "compose failed" in t


async def test_image_tar_upload_sends_raw_bytes_and_obeys_the_size_limit(dh, tmp_path):
    tar = b"T" * 100
    async with running_plugin(tmp_path, DH, values(dh, max_upload_bytes=1000), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "load_image", {"tar_base64": base64.b64encode(tar).decode(), "env": 1})
        d = json.loads(body(t))
        assert not err and d == {"loaded": 100, "content_type": "application/x-tar"}
        n = len(dh.seen)
        err, t = await call(c, "load_image", {"tar_base64": base64.b64encode(b"T" * 5000).decode(), "env": 1})
        assert err and "max_upload_bytes" in t and len(dh.seen) == n
        err, t = await call(c, "load_image", {"tar_base64": "not base64!!", "env": 1})
        assert err and "base64" in t


async def test_file_upload_is_multipart_text_or_base64(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "upload_container_file", {"id": "abc123", "env": 1, "path": "/tmp", "filename": "a.txt", "content": "hello", "owner": "1000:1000"})
        d = json.loads(body(t))
        assert not err and d["content_type"] == "multipart/form-data" and "hello" in d["raw"] and 'filename="a.txt"' in d["raw"] and "1000:1000" in d["raw"]
        assert dh.seen[-1].query == {"env": "1", "path": "/tmp"}
        err, t = await call(c, "upload_container_file", {"id": "abc123", "env": 1, "path": "/tmp", "filename": "b.bin", "content": base64.b64encode(b"\xff\xfe").decode(), "encoding": "base64"})
        assert not err and "\xff\xfe" in json.loads(body(t))["raw"]


async def test_binary_replies_come_back_base64_and_oversize_is_refused(dh, tmp_path):
    dh.overrides[("GET", "/api/volumes/data/export")] = None
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "export_volume", {"name": "data", "env": 1})
        d = json.loads(body(t))
        assert not err and d["binary"] and base64.b64decode(d["base64"]) == b"\x00\x01\x02tar-bytes" and d["size"] == 12
    dh.overrides[("GET", "/api/volumes/data/export")] = lambda s: __import__("starlette.responses", fromlist=["Response"]).Response(b"x" * 200_000, media_type="application/octet-stream")
    async with running_plugin(tmp_path / "b", DH, values(dh, max_binary_bytes=100_000), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "export_volume", {"name": "data", "env": 1})
        assert err and "max_binary_bytes" in t


# -------------------------------------------------------------------------- errors
async def test_upstream_error_text_is_cleaned_and_labelled(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "restart_container", {"id": "missing", "env": 1})
        assert err and "status 404" in t and "Dockhand said (untrusted text)" in t and "\x00" not in t
        assert TOKEN not in t and dh.url not in t


async def test_redirect_and_refused_token_give_setting_hints_and_pause_calls(dh, tmp_path):
    dh.overrides[("GET", "/api/containers")] = lambda s: js({"error": "x"}, 403)
    async with running_plugin(tmp_path / "a", DH, values(dh), SECRETS) as (c, _, _):
        err, t = await call(c, "list_containers", {"env": 1})
        assert err and "status 403" in t and "may not do that" in t
    async with running_plugin(tmp_path / "b", DH, values(dh), {"api_token": "dh_wrong"}) as (c, _, _):
        err, t = await call(c, "list_containers", {"env": 1})
        assert err and "refused the credentials for this request" in t and "dh_wrong" not in t
        err, t = await call(c, "list_containers", {"env": 1})  # the second refusal in a row starts the pause
        assert err and "paused" in t and "dh_wrong" not in t
        n = len(dh.seen)
        err, t = await call(c, "list_containers", {"env": 1})
        assert err and "paused" in t and len(dh.seen) == n  # no request while paused


async def test_one_endpoint_that_wants_a_browser_session_does_not_pause_every_call(dh, tmp_path):
    """Seen live on Dockhand 1.0.60: /api/profile answers an API token with 401 while every other call works. One 401 must not stop the connector."""
    async with running_plugin(tmp_path, DH, values(dh), SECRETS) as (c, _, _):
        err, t = await call(c, "get_profile")
        assert err and "browser session" in t and "paused" not in t.split("A second refusal")[0]
        err, t = await call(c, "list_containers", {"env": 1})
        assert not err  # still working, and the success clears the count
        err, t = await call(c, "get_profile")
        assert err and "browser session" in t
        err, t = await call(c, "list_containers", {"env": 1})
        assert not err
        err, t = await call(c, "get_profile")
        err2, t2 = await call(c, "get_profile")  # two refusals in a row do pause
        assert err2 and "paused" in t2


# ------------------------------------------------------------------- session login
async def test_session_login_is_used_and_renewed_once_on_401(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh, username=USER), {"password": PASSWORD}) as (c, _, _):
        err, t = await call(c, "list_containers", {"env": 1})
        assert not err and dh.logins == 1 and f"dockhand_session={COOKIE}" in dh.seen[-1].headers["cookie"] and "authorization" not in dh.seen[-1].headers
        dh.expire_session_once = True
        err, t = await call(c, "list_containers", {"env": 1})
        assert not err and dh.logins == 2


async def test_wrong_password_is_refused_without_echoing_it(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh, username=USER), {"password": "nope-nope"}) as (c, _, _):
        err, t = await call(c, "list_containers", {"env": 1})
        assert err and "refused the credentials" in t and "nope-nope" not in t


# ----------------------------------------------------------------------- meta tools
async def test_self_check_and_server_info(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS) as (c, _, _):
        err, t = await call(c, "self_check")
        d = json.loads(t)
        assert not err and d["health"] == "ok" and d["authenticated"] is True and d["user"] is None and [e["id"] for e in d["environments"]] == [1, 2] and d["api_docs"] == "available"
        err, t = await call(c, "get_server_info")
        d = json.loads(t)
        assert d["dockhand_version"] == "1.0.59" and d["auth"] == "api_token" and d["tools_by_tier"] == {"read": 151, "write": 139, "admin": 103} and TOKEN not in t
        err, t = await call(c, "get_tool_manifest")
        d = json.loads(t)
        assert d["count"] == 399 and any(r["name"] == "exec_container" and r["tier"] == "admin" for r in d["tools"])
        err, t = await call(c, "get_runtime_stats")
        assert json.loads(t)["requests"] >= 3


async def test_self_check_proves_sign_in_by_a_call_that_needs_it(dh, tmp_path):
    """The session endpoint ignores Bearer tokens and the profile endpoint refuses them (both seen live), so neither can say whether a token works or whose it is."""
    async with running_plugin(tmp_path / "a", DH, values(dh), SECRETS) as (c, _, _):
        err, t = await call(c, "self_check")
        d = json.loads(t)
        assert d["authenticated"] is True and d["user"] is None and "does not say which user" in d["user_note"] and "auth_problem" not in d
        assert [e["id"] for e in d["environments"]] == [1, 2]
        assert not any(s.path == "/api/profile" for s in dh.seen)  # a call that cannot work is not made
    async with running_plugin(tmp_path / "b", DH, values(dh, username=USER), {"password": PASSWORD}) as (c, _, _):
        err, t = await call(c, "self_check")
        d = json.loads(t)
        assert d["authenticated"] is True and d["user"] == USER and "user_note" not in d
    async with running_plugin(tmp_path / "c", DH, values(dh), {"api_token": "dh_wrong"}) as (c, _, _):
        err, t = await call(c, "self_check")
        d = json.loads(t)
        assert not err and d["authenticated"] is False and "refused the credentials" in d["auth_problem"] and "dh_wrong" not in t and d["user"] is None
    dh.require_auth = False
    async with running_plugin(tmp_path / "d", DH, values(dh), {}) as (c, _, _):
        err, t = await call(c, "self_check")
        d = json.loads(t)
        assert d["auth_enabled"] is False and d["authenticated"].startswith("not required")


async def test_validate_config_tests_with_a_call_that_needs_sign_in(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS, policy=everything("validate_config")) as (c, _, _):
        err, t = await call(c, "validate_config")
        assert not err and json.loads(t) == {"ok": True, "mode": "api_token", "user": None}
        assert not any(s.path == "/api/profile" for s in dh.seen)
    async with running_plugin(tmp_path / "b", DH, values(dh, username=USER), {"password": PASSWORD}, policy=everything("validate_config")) as (c, _, _):
        err, t = await call(c, "validate_config")
        assert not err and json.loads(t) == {"ok": True, "mode": "session login", "user": USER}
    async with running_plugin(tmp_path / "c", DH, values(dh), {"api_token": "dh_wrong"}, policy=everything("validate_config")) as (c, _, _):
        err, t = await call(c, "validate_config")
        assert err and "refused the credentials" in t


@pytest.mark.parametrize("tool", ["tag_image", "remove_image"])
def test_image_tools_say_they_need_an_image_id(tool):
    a = {x["name"]: x for x in ops()[tool]["args"]}
    assert "sha256" in a["id"]["desc"] and "rejects a name" in a["id"]["desc"]


async def test_self_check_reports_an_unreachable_dockhand(dh, tmp_path):
    async with running_plugin(tmp_path, DH, {"base_url": "http://127.0.0.1:9", "timeout_seconds": 3}, SECRETS) as (c, _, _):
        err, t = await call(c, "self_check")
        assert json.loads(t)["health"] == "unreachable"


async def test_api_drift_compares_the_live_document(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh), SECRETS) as (c, _, _):
        err, t = await call(c, "check_api_drift")
        d = json.loads(t)
        assert not err and d["dockhand_api_version"] == "9.9.9" and "GET /api/brand-new" in d["live_not_covered"] and "GET /api/containers" not in d["live_not_covered"]
        assert "GET /api/health" in d["covered_but_gone"] and "POST /api/containers" not in d["covered_but_gone"]
        dh.docs_enabled = False
        err, t = await call(c, "check_api_drift")
        assert err and "FEAT_API_DOCS" in t


async def test_validate_config_is_a_write_tool(dh, tmp_path):
    async with running_plugin(tmp_path, DH, values(dh, username=USER), {"password": PASSWORD}, policy=everything("validate_config")) as (c, lp, _):
        err, t = await call(c, "validate_config")
        assert not err and json.loads(t)["ok"] is True and dh.logins == 1
        assert {m.name: m.tier for m in lp.declared if m.name == "validate_config"} == {"validate_config": "write"}


# ----------------------------------------------------------------------- settings
async def test_settings_are_validated(dh, tmp_path):
    cfg = plugin_module("__init__", DH).Config
    with pytest.raises(ValueError):
        cfg(base_url="dockhand.local:3000")
    with pytest.raises(ValueError):
        cfg(base_url="http://u:p@dockhand.local")
    with pytest.raises(ValueError):
        cfg(base_url="http://dockhand.local", api_token="dh_ab cd")
    assert cfg(base_url=" http://dockhand.local:3000/ ").base_url == "http://dockhand.local:3000"
    assert cfg(base_url="http://x", allowed_environment_ids=["1", " 2 "]).allowed_environment_ids == [1, 2]
