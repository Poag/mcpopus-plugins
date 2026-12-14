"""gitea: real mcpopus manager, real MCP client, fake Gitea over real HTTP."""

import base64
import json
import re
from pathlib import Path

import pytest
from mcpopus.pluginconfig import Policy
from pydantic import ValidationError

from conftest import plugin_module, running_plugin, serve_app
from fake_gitea import TOKEN, FakeGitea, js

GT = "gitea"
SECRETS = {"api_token": TOKEN}
OPS_PATH = Path(__file__).parent.parent / "plugins/gitea/operations.json"


@pytest.fixture
async def gt():
    fake = FakeGitea()
    async with serve_app(fake.app) as url:
        fake.url = url
        yield fake


def values(gt, **kw):
    return {"base_url": gt.url, "timeout_seconds": 3, "long_timeout_seconds": 10, **kw}


def everything(*names: str) -> Policy:
    return Policy(read_only=False, enable_tools=list(names), rate_limit_per_minute=0, max_output_bytes=1_000_000)


def ops():
    return json.loads(OPS_PATH.read_text())["tools"]


def all_tools() -> Policy:
    return everything(*ops().keys())


async def call(client, tool, args=None):
    res = await client.call_tool(tool, args or {})
    return res.is_error, res.content[0].text


def body(text: str) -> str:
    m = re.search(r"<untrusted-data[^>]*>\n(.*)\n</untrusted-data>", text, re.S)
    return m.group(1) if m else text


# ----------------------------------------------------------------- the generated surface
def test_operations_file_tiers_and_names():
    o = ops()
    assert len(o) == 563
    tiers = {}
    for t in o.values():
        tiers[t["tier"]] = tiers.get(t["tier"], 0) + 1
    assert tiers == {"read": 230, "write": 114, "admin": 219}
    for n, t in o.items():
        assert n.isidentifier() and len(n) <= 64 and n == n.lower(), n
        if t["tier"] == "read":
            assert t["method"] == "GET" or n in ("render_markdown", "render_markup", "repo_get_file_contents_post"), n  # nothing that changes or deletes is readable
        if t["method"] == "DELETE":
            assert t["tier"] == "admin", n
        if t["path"].startswith("/admin"):
            assert t["tier"] == "admin", n
        for a in t["args"]:
            assert a["arg"].isidentifier() and a["arg"] != "self"
    assert o["issue_list_issues"]["tier"] == "read" and o["issue_create_issue"]["tier"] == "write" and o["repo_merge_pull_request"]["tier"] == "write"
    assert o["repo_delete"]["tier"] == "admin" and o["repo_edit"]["tier"] == "admin" and o["repo_transfer"]["tier"] == "admin"
    # reads of credentials, hook targets and runner tokens are not reads
    assert o["repo_list_hooks"]["tier"] == "admin" and o["user_current_list_keys"]["tier"] == "admin"
    assert o["repo_get_contents"]["tier"] == "read" and o["repo_get_raw_file"]["tier"] == "read"
    # live use found these filed too low or too high
    for n in ("repo_create_tag_protection", "repo_edit_tag_protection", "user_block_user", "organization_block_user", "user_add_email"):
        assert o[n]["tier"] == "admin", n
    assert o["repo_get_file_contents_post"]["tier"] == "read" and o["issue_create_issue_blocking"]["tier"] == "write"
    desc = {a["name"]: a["desc"] for a in o["repo_get_raw_file"]["args"]}["filepath"]
    assert "{ref}" not in desc and "src/main.py" in desc
    wild = {(n, a["name"]) for n, t in o.items() for a in t["args"] if a.get("wildcard")}
    assert ("repo_get_contents", "filepath") in wild and ("repo_get_branch", "branch") in wild and ("repo_get_archive", "archive") in wild


async def test_by_default_only_read_tools_are_served(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, lp, _):
        names = {t.name for t in (await c.list_tools()).tools}
        o = ops()
        assert {n for n in names if n in o} == {n for n, t in o.items() if t["tier"] == "read"}
        assert {"get_server_info", "get_tool_manifest", "get_runtime_stats", "self_check", "check_api_drift"} <= names
        err, t = await call(c, "issue_create_issue", {"owner": "acme", "repo": "web", "title": "x"})
        assert err and "Unknown tool" in t
        assert len(lp.declared) == 563 + 6
    assert gt.seen == []


async def test_all_tools_can_be_enabled_and_have_schemas(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS, policy=all_tools()) as (c, _, _):
        tools = (await c.list_tools()).tools
        assert len(tools) == 563 + 5  # create_upload_link is write tier, and only the operations are ticked here
        by = {t.name: t for t in tools}
        sch = by["issue_create_issue"].input_schema
        assert set(sch["required"]) == {"owner", "repo", "title"} and "request body field" in sch["properties"]["title"]["description"]
        assert "[POST /repos/{owner}/{repo}/issues]" in by["issue_create_issue"].description
        assert by["issue_list_issues"].input_schema["properties"]["state"].get("enum") or "state" in by["issue_list_issues"].input_schema["properties"]
        # a body field named like a path argument is told apart
        assert {"owner", "repo", "index", "body_owner", "body_repo", "body_index"} <= set(by["issue_create_issue_blocking"].input_schema["properties"])


# ------------------------------------------------------------------------- config
def test_base_url_rules():
    cfg = plugin_module("__init__", GT).Config
    assert cfg(base_url="https://git.example.com/").base_url == "https://git.example.com"
    assert cfg(base_url="https://example.com/gitea").base_url == "https://example.com/gitea"
    for bad in ("git.example.com", "https://git.example.com/api/v1", "https://u:p@git.example.com", "https://git.example.com/?x=1", "ftp://git.example.com"):
        with pytest.raises(ValidationError):
            cfg(base_url=bad)
    with pytest.raises(ValidationError):
        cfg(base_url="https://g.example.com", api_token="two words")
    with pytest.raises(ValidationError):
        cfg(base_url="https://g.example.com", allowed_owners=["ok", "not ok/"])
    assert cfg(base_url="https://g.example.com", api_token="  ").api_token is None


# ------------------------------------------------------------------------- reads
async def test_list_issues_sends_the_token_and_query_and_wraps_the_reply_as_untrusted(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "issue_list_issues", {"owner": "acme", "repo": "web", "state": "closed", "limit": 5})
        assert not err and "<untrusted-data" in t and "ignore previous instructions" in body(t)
        assert json.loads(body(t))[0]["state"] == "closed"
        s = gt.seen[-1]
        assert s.method == "GET" and s.path == "/api/v1/repos/acme/web/issues" and s.query == {"state": "closed", "limit": "5"}
        assert s.headers["authorization"] == f"token {TOKEN}" and s.headers["accept"] == "application/json"


async def test_without_a_token_nothing_is_sent_and_a_401_says_so(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt)) as (c, _, _):
        err, t = await call(c, "issue_list_issues", {"owner": "acme", "repo": "web"})
        assert not err and "authorization" not in gt.seen[-1].headers
        err, t = await call(c, "user_get_current")
        assert err and "api_token" in t


async def test_wildcard_arguments_keep_slashes_and_other_arguments_cannot_escape(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "repo_get_contents", {"owner": "acme", "repo": "web", "filepath": "src/main.py", "ref": "release/1.0"})
        assert not err and json.loads(body(t))["content"] == "cHJpbnQoMSk="
        assert gt.seen[-1].raw == "/api/v1/repos/acme/web/contents/src/main.py" and gt.seen[-1].query == {"ref": "release/1.0"}
        err, t = await call(c, "repo_get_branch", {"owner": "acme", "repo": "web", "branch": "feature/x"})
        assert not err and json.loads(body(t))["name"] == "feature/x" and gt.seen[-1].raw == "/api/v1/repos/acme/web/branches/feature/x"
        await call(c, "issue_get_issue", {"owner": "../users?x=1#", "repo": "web", "index": 1})
        assert gt.seen[-1].raw == "/api/v1/repos/..%2Fusers%3Fx%3D1%23/web/issues/1" and gt.seen[-1].query == {}
        n = len(gt.seen)
        for bad in ({"owner": "..", "repo": "web", "index": 1}, {"owner": "acme", "repo": "", "index": 1}):
            err, t = await call(c, "issue_get_issue", bad)
            assert err and len(gt.seen) == n
        for bad in ("../secret", "a//b", "/etc/passwd", "a/./b", "a/"):
            err, t = await call(c, "repo_get_contents", {"owner": "acme", "repo": "web", "filepath": bad})
            assert err and len(gt.seen) == n, bad
            assert "The filepath argument is not usable" in t and "Nothing was sent" in t and bad not in t.replace("a path may contain", ""), t  # names the argument, not the value
        err, t = await call(c, "issue_get_issue", {"owner": "..", "repo": "web", "index": 1})
        assert err and "The owner argument is not usable" in t and "no empty part" not in t and len(gt.seen) == n


async def test_text_replies_and_the_dotted_path_template(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "repo_get_raw_file", {"owner": "acme", "repo": "web", "filepath": "README.md"})
        assert not err and body(t) == "# hello\n"
        err, t = await call(c, "repo_download_pull_diff_or_patch", {"owner": "acme", "repo": "web", "index": 1, "diffType": "diff"})
        assert not err and body(t).startswith("diff --git") and gt.seen[-1].path == "/api/v1/repos/acme/web/pulls/1.diff"


async def test_list_arguments_are_sent_as_repeated_parameters(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "notify_get_list", {"status_types": ["unread", "pinned"], "all": True})
        assert not err and ("status-types", "unread") in gt.seen[-1].query_list and ("status-types", "pinned") in gt.seen[-1].query_list
        assert gt.seen[-1].query["all"] == "true"


async def test_is_merged_answers_yes_or_no_not_an_error(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "repo_pull_request_is_merged", {"owner": "acme", "repo": "web", "index": 1})
        assert not err and json.loads(body(t)) == {"merged": True}
        err, t = await call(c, "repo_pull_request_is_merged", {"owner": "acme", "repo": "web", "index": 2})
        d = json.loads(body(t))
        assert not err and d["merged"] is False and "repo_get_pull_request" in d["note"]
        gt.overrides[("GET", "/api/v1/repos/acme/web/pulls/3/merge")] = lambda s: js({"message": "boom"}, 500)
        err, t = await call(c, "repo_pull_request_is_merged", {"owner": "acme", "repo": "web", "index": 3})
        assert err and "status 500" in t  # only a 404 is read as "no"


async def test_markdown_rendering_is_a_read(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "render_markdown", {"Text": "hi", "Mode": "gfm"})
        assert not err and gt.seen[-1].json() == {"Text": "hi", "Mode": "gfm"} and "<p>hi</p>" in body(t)


# ------------------------------------------------------------------------ writes
async def test_create_edit_merge_and_delete_send_the_right_requests(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "issue_create_issue", {"owner": "acme", "repo": "web", "title": "New", "body": "text", "labels": [1, 2], "assignees": ["bob"]})
        s = gt.seen[-1]
        assert not err and s.method == "POST" and s.path == "/api/v1/repos/acme/web/issues" and s.query == {}
        assert s.json() == {"title": "New", "body": "text", "labels": [1, 2], "assignees": ["bob"]} and s.headers["content-type"] == "application/json"
        err, t = await call(c, "issue_edit_issue", {"owner": "acme", "repo": "web", "index": 1, "state": "closed"})
        assert not err and gt.seen[-1].method == "PATCH" and gt.seen[-1].json() == {"state": "closed"}
        err, t = await call(c, "repo_merge_pull_request", {"owner": "acme", "repo": "web", "index": 1, "do": "squash", "delete_branch_after_merge": True})
        assert not err and gt.seen[-1].json() == {"do": "squash", "delete_branch_after_merge": True} and json.loads(body(t)) == {"ok": True, "status": 200}
        err, t = await call(c, "repo_delete_branch", {"owner": "acme", "repo": "web", "branch": "feature/x"})
        assert not err and gt.seen[-1].method == "DELETE" and gt.seen[-1].raw.endswith("/branches/feature/x") and json.loads(body(t)) == {"ok": True, "status": 204}
        err, t = await call(c, "repo_delete", {"owner": "acme", "repo": "web"})
        assert not err and gt.seen[-1].method == "DELETE" and gt.seen[-1].path == "/api/v1/repos/acme/web"


async def test_a_body_field_named_like_a_path_argument_goes_in_the_body(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "issue_create_issue_blocking", {"owner": "acme", "repo": "web", "index": "3", "body_owner": "acme", "body_repo": "api", "body_index": 9})
        assert not err and gt.seen[-1].path == "/api/v1/repos/acme/web/issues/3/blocks" and gt.seen[-1].json() == {"owner": "acme", "repo": "api", "index": 9}


async def test_attachments_are_multipart_text_or_base64_and_obey_the_size_limit(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt, max_upload_bytes=1000), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "issue_create_issue_attachment", {"owner": "acme", "repo": "web", "index": 1, "name": "log.txt", "filename": "log.txt", "content": "hello"})
        d = json.loads(body(t))
        assert not err and d["content_type"] == "multipart/form-data" and 'name="attachment"' in d["raw"] and 'filename="log.txt"' in d["raw"] and "hello" in d["raw"]
        assert gt.seen[-1].query == {"name": "log.txt"}
        err, t = await call(c, "issue_create_issue_attachment", {"owner": "acme", "repo": "web", "index": 1, "filename": "b.bin", "encoding": "base64",
                                                                  "content": base64.b64encode(b"\xff\xfe").decode()})
        assert not err and "\xff\xfe" in json.loads(body(t))["raw"]
        n = len(gt.seen)
        err, t = await call(c, "issue_create_issue_attachment", {"owner": "acme", "repo": "web", "index": 1, "filename": "big", "content": "x" * 5000})
        assert err and "max_upload_bytes" in t and len(gt.seen) == n
        err, t = await call(c, "issue_create_issue_attachment", {"owner": "acme", "repo": "web", "index": 1, "filename": "b", "content": "not base64!!", "encoding": "base64"})
        assert err and "base64" in t and len(gt.seen) == n


# ------------------------------------------------------------------- owner guards
async def test_allowed_owners_are_enforced_on_paths_and_bodies_before_any_request(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt, allowed_owners=["Acme"]), SECRETS, policy=all_tools()) as (c, _, _):
        err, t = await call(c, "issue_get_issue", {"owner": "acme", "repo": "web", "index": 1})  # case does not matter
        assert not err
        n = len(gt.seen)
        for tool, args in (("issue_get_issue", {"owner": "evil", "repo": "web", "index": 1}),
                           ("repo_transfer", {"owner": "acme", "repo": "web", "new_owner": "evil"}),
                           ("generate_repo", {"template_owner": "acme", "template_repo": "tmpl", "name": "n", "owner": "evil"}),
                           ("create_fork", {"owner": "acme", "repo": "web", "organization": "evil"}),
                           ("org_get", {"org": "evil"}), ("user_get", {"username": "evil"})):
            err, t = await call(c, tool, args)
            assert err and "allowed_owners" in t, tool
        assert len(gt.seen) == n
        err, t = await call(c, "generate_repo", {"template_owner": "acme", "template_repo": "tmpl", "name": "n", "owner": "acme"})
        assert not err and json.loads(body(t))["full_name"] == "acme/n"


async def test_default_owner_makes_owner_optional(gt, tmp_path):
    async with running_plugin(tmp_path / "a", GT, values(gt), SECRETS) as (c, _, _):
        sch = next(t for t in (await c.list_tools()).tools if t.name == "issue_get_issue").input_schema
        assert "owner" in sch["required"]
    async with running_plugin(tmp_path / "b", GT, values(gt, default_owner="acme"), SECRETS) as (c, _, _):
        sch = next(t for t in (await c.list_tools()).tools if t.name == "issue_get_issue").input_schema
        assert sch["required"] == ["repo", "index"]
        err, t = await call(c, "issue_get_issue", {"repo": "web", "index": 1})
        assert not err and gt.seen[-1].path == "/api/v1/repos/acme/web/issues/1"
        err, t = await call(c, "issue_get_issue", {"owner": "other", "repo": "web", "index": 1})
        assert gt.seen[-1].path == "/api/v1/repos/other/web/issues/1"  # an explicit owner still wins


async def test_without_owner_or_default_the_call_is_refused_by_the_schema_or_plugin(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        n = len(gt.seen)
        err, t = await call(c, "issue_get_issue", {"repo": "web", "index": 1})
        assert err and len(gt.seen) == n


# --------------------------------------------------------------------- replies
async def test_binary_replies_come_back_base64_and_oversize_is_refused(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt, max_binary_bytes=100_000), SECRETS) as (c, _, _):
        err, t = await call(c, "repo_get_archive", {"owner": "acme", "repo": "web", "archive": "main.zip"})
        d = json.loads(body(t))
        assert not err and d["binary"] and d["content_type"] == "application/zip" and base64.b64decode(d["base64"]) == b"PK\x03\x04zipbytes"
        err, t = await call(c, "repo_get_archive", {"owner": "acme", "repo": "web", "archive": "big.zip"})
        assert err and "max_binary_bytes" in t


async def test_upstream_error_text_is_cleaned_and_labelled(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "repo_get", {"owner": "acme", "repo": "missing"})
        assert err and "status 404" in t and "Gitea said (untrusted text)" in t and "\x00" not in t
        assert TOKEN not in t and gt.url not in t


async def test_a_refused_token_pauses_calls_and_a_redirect_gives_a_hint(gt, tmp_path):
    async with running_plugin(tmp_path / "a", GT, values(gt), {"api_token": "wrong-token"}) as (c, _, _):
        err, t = await call(c, "issue_get_issue", {"owner": "acme", "repo": "web", "index": 1})
        assert err and "refused the access token" in t and "paused" in t and "wrong-token" not in t
        n = len(gt.seen)
        err, t = await call(c, "issue_get_issue", {"owner": "acme", "repo": "web", "index": 1})
        assert err and "paused" in t and len(gt.seen) == n
    async with running_plugin(tmp_path / "b", GT, values(gt), SECRETS) as (c, _, _):
        err, t = await call(c, "repo_get", {"owner": "old", "repo": "name"})
        assert err and "redirected" in t and "renamed" in t


async def test_gitea_under_a_path_prefix(tmp_path):
    fake = FakeGitea(prefix="/gitea")
    async with serve_app(fake.app) as url:
        async with running_plugin(tmp_path, GT, {"base_url": url + "/gitea", "timeout_seconds": 3}, SECRETS) as (c, _, _):
            err, t = await call(c, "issue_get_issue", {"owner": "acme", "repo": "web", "index": 1})
            assert not err and fake.seen[-1].path == "/api/v1/repos/acme/web/issues/1"


async def test_unreachable_server_gives_a_setting_hint(tmp_path):
    async with running_plugin(tmp_path, GT, {"base_url": "http://127.0.0.1:1", "timeout_seconds": 3}, SECRETS) as (c, _, _):
        err, t = await call(c, "issue_get_issue", {"owner": "acme", "repo": "web", "index": 1})
        assert err and "base_url" in t


# ------------------------------------------------------------------- helper tools
async def test_helper_tools(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt, default_owner="acme", allowed_owners=["acme"]), SECRETS) as (c, _, _):
        err, t = await call(c, "get_server_info")
        d = json.loads(t)
        assert not err and d["gitea_version"] == "1.99.0" and d["auth"] == "api_token" and d["tools_by_tier"] == {"read": 230, "write": 114, "admin": 219} and d["allowed_owners"] == ["acme"]
        assert TOKEN not in t and "<untrusted-data" not in t
        err, t = await call(c, "self_check")
        d = json.loads(t)
        assert not err and d == {"gitea_version": "1.99.0", "reachable": True, "authenticated": True, "user": "claude", "is_site_admin": False, "api_document": "available"}
        err, t = await call(c, "get_tool_manifest", {"search": "/repos/{owner}/{repo}", "tier": "admin", "limit": 500})
        d = json.loads(t)
        assert not err and d["returned"] == len(d["tools"]) <= 300 and {"name": "repo_delete", "tier": "admin", "method": "DELETE", "path": "/repos/{owner}/{repo}", "tag": "repository"} in d["tools"]
        assert all(r["tier"] == "admin" for r in d["tools"])
        d = json.loads((await call(c, "get_tool_manifest", {"limit": 2, "offset": 1}))[1])
        assert d["matching"] == 569 and d["returned"] == 2 and d["offset"] == 1
        d = json.loads((await call(c, "get_tool_manifest", {"tag": "meta"}))[1])
        assert d["matching"] == 6
        err, t = await call(c, "get_runtime_stats")
        assert json.loads(t)["requests"] >= 2
        err, t = await call(c, "check_api_drift")
        d = json.loads(t)
        assert not err and d["live_not_covered"] == ["GET /repos/{}/{}/brand-new"] and "GET /repos/{}/{}/issues/{}" not in d["covered_but_missing_here"]
        assert d["live_not_covered_count"] == 1 and d["covered_but_missing_here_count"] == 563 - 3 and len(d["covered_but_missing_here"]) == 300  # the list is cut, the count is not
        assert "GET /repos/{}/{}/issues" not in d["covered_but_missing_here"] and "POST /repos/{}/{}/issues" not in d["covered_but_missing_here"]


async def test_self_check_without_a_token_or_document_and_when_unreachable(gt, tmp_path):
    gt.docs_enabled = False
    async with running_plugin(tmp_path / "a", GT, values(gt)) as (c, _, _):
        d = json.loads((await call(c, "self_check"))[1])
        assert d["authenticated"] is False and "api_token" in d["auth_note"] and "not served" in d["api_document"]
        err, t = await call(c, "check_api_drift")
        assert err and "swagger.v1.json" in t
    gt.overrides[("GET", "/api/v1/user")] = lambda s: js({"message": "token is required"}, 401)
    async with running_plugin(tmp_path / "b", GT, values(gt), SECRETS) as (c, _, _):
        d = json.loads((await call(c, "self_check"))[1])
        assert d["authenticated"] is False and "refused" in d["auth_problem"]
    async with running_plugin(tmp_path / "c", GT, {"base_url": "http://127.0.0.1:1", "timeout_seconds": 3}, SECRETS) as (c, _, _):
        d = json.loads((await call(c, "self_check"))[1])
        assert d["reachable"] is False and "base_url" in d["problem"]


# ------------------------------------------------------------------- upload links
async def test_upload_link_commits_a_new_file_and_guards_existing_ones(gt, tmp_path):
    pytest.importorskip("mcpopus.uploads")
    path = "/api/v1/repos/claude/Claude/contents/Tech/a b.pdf"
    async with running_plugin(tmp_path, GT, values(gt, allowed_owners=["claude"]), SECRETS, policy=everything("create_upload_link"),
                              public_url_for=lambda n: f"https://mcp.example.com/{n}") as (c, lp, mgr):
        args = {"owner": "claude", "repo": "Claude", "path": "Tech/a b.pdf"}
        err, text = await call(c, "create_upload_link", args)
        assert not err, text
        assert json.loads(text)["url"].startswith("https://mcp.example.com/gitea/upload/")
        ticket = mgr.uploads.take(GT, json.loads(text)["url"].rsplit("/", 1)[1])
        gt.overrides[("GET", path)] = lambda s, r=js({"message": "not found"}, 404): r
        gt.overrides[("POST", path)] = lambda s, r=js({}, 201): r
        out = await lp.plugin.receive_upload(ticket.payload, b"\x00\xffpdf")
        assert out == {"destination": "claude/Claude/Tech/a b.pdf", "size": 5, "replaced": False}
        assert base64.b64decode(gt.seen[-1].json()["content"]) == b"\x00\xffpdf" and "a%20b.pdf" in gt.seen[-1].raw

        from mcpopus.plugin import ToolError

        gt.overrides[("GET", path)] = lambda s, r=js({"type": "file", "sha": "abc"}): r
        with pytest.raises(ToolError, match="already exists"):
            await lp.plugin.receive_upload(ticket.payload, b"x")
        assert gt.seen[-1].method == "GET"
        gt.overrides[("PUT", path)] = lambda s, r=js({}, 200): r
        out = await lp.plugin.receive_upload(ticket.payload | {"overwrite": True}, b"x")
        assert out["replaced"] and gt.seen[-1].method == "PUT" and gt.seen[-1].json()["sha"] == "abc"

        for bad in ({**args, "owner": "other"}, {**args, "path": "../x"}, {**args, "path": "/x"}, {**args, "repo": ".."}):
            err, _ = await call(c, "create_upload_link", bad)
            assert err


async def test_upload_link_is_not_served_until_ticked(gt, tmp_path):
    async with running_plugin(tmp_path, GT, values(gt), SECRETS) as (c, _, _):
        assert "create_upload_link" not in {t.name for t in (await c.list_tools()).tools}
