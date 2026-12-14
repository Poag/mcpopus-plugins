# Design: the gitea plugin

Status: built, tested against a fake Gitea only (section 10). Version 0.2.0 (adds create_upload_link, see the README).

## 1. Purpose

Let Claude work with a [Gitea](https://about.gitea.com/) server: read and change repositories, issues, pull requests, releases and the rest, with the owner choosing, tool by tool, what is switched on. "Everything the API has" means every operation in Gitea's API document, as the Dockhand plugin does for Dockhand.

## 2. What exists already

Gitea publishes an official MCP server, [gitea/gitea-mcp](https://gitea.com/gitea/gitea-mcp) (Go; binary, Docker image or `go run`; stdio, or HTTP with OAuth; a read-only switch and scope filtering). It was found by search on 7 December 2026; its source was **not** read for this plugin. Many forks and mirrors exist and some READMEs are stale, so treat that repository as the reference. A third-party Python package named `gitea-mcp` exists on PyPI; it is not official and was not used.

This plugin is not a port of it. It exists because MCP Octopus plugins share the host's policy model (tiers ticked by name, read-only mode, per-tool output limit, audit log) and need no separate process, container or credentials path.

## 3. What the API document gave

- Gitea serves its API document at `/swagger.v1.json` and keeps it in `templates/swagger/v1-swagger.generated.json` (read at commit `024115b2`, 6 December 2026, the development branch). It is Swagger 2.0 with 564 operations under `/api/v1` (563 become tools; section 9), each with an `operationId`, parameters and a typed JSON body schema.
- Authentication: `Authorization: token <token>` (the document's `AuthorizationHeaderToken`); a token carries scopes, and a call outside them is a 403 (`routers/api/v1/api.go`).
- Several path arguments are wildcards in Gitea's router (`/branches/*`, `/tags/*`, `/contents/*`, `/raw/*`, `/media/*`, `/git/refs/*`, `/compare/*`, `/archive/*`, the head of `/pulls/{base}/*`): they may contain slashes (read from the router).

## 4. Architecture

```
Gitea checkout (templates/swagger/v1-swagger.generated.json)
        |  tools/gen_gitea_ops.py   (run by a person, output reviewed and committed)
        v
plugins/gitea/operations.json   563 entries: method, path, tier, typed arguments, body mode
        |  loaded at import
        v
__init__.build_class()  ->  one async method per entry on a subclass of GiteaPlugin, with an explicit signature
        v
call_op()  ->  Gitea.request()  (client.py)  ->  Gitea
```

The same shape as the dockhand plugin (DESIGN-dockhand.md, section 3), for the same reason: hand-written wrappers drift, the document is the source of truth, and the committed `operations.json` is what is reviewed and what runs. The class is built per load because one setting (`default_owner`) changes the signatures.

Tool names are the document's `operationId` in snake case (`issueCreateIssue` is `issue_create_issue`, `repoGetRawFile` is `repo_get_raw_file`); they are unique and at most 45 characters. Each description ends with the endpoint, `[POST /repos/{owner}/{repo}/issues]`.

## 5. Tiers

Host tiers are `read`, `write` and `admin`; write and admin tools are off until the owner ticks them by name and read-only is off.

- **read** (230): a GET not listed below, `render_markdown` and `render_markup` (POSTs that only render the text they are given) and `repo_get_file_contents_post` (a POST only because the list of paths is long).
- **admin** (219): every DELETE; everything under `/admin`; any method on a path about hooks, keys, GPG keys, OAuth applications, access tokens, Actions secrets and runners, or push mirrors (a read of these shows credentials, hook targets or runner tokens); and a change to who may do what or what the server reaches out to or runs: collaborators, branch and tag protections, teams, members, blocking users, adding email addresses, transfers, renames, migrations, mirror sync, repository and organisation settings (`PATCH /repos/{owner}/{repo}`, `PATCH /orgs/{org}`), and any non-GET under `/actions/` (workflow dispatch, re-run, cancel, variables).
- **write** (114): the remaining POST, PUT and PATCH operations: issues, comments, labels, milestones, pull requests, reviews, merging, releases, branches, tags, file changes, wiki, projects, statuses, creating, forking and generating repositories, notifications, stars, topics.

The rules are regular expressions in `tools/gen_gitea_ops.py`, and the result is in `get_tool_manifest`. They are a judgement, not Gitea's: merging a pull request and committing files are `write` here because a person who lets Claude work on code will want them, and the token's scopes (and branch protection) are where those are limited for real. Helper tools are all `read`.

## 6. Arguments

`operations.json` flattens each operation into keyword-only arguments: path parameters, query parameters, and the top-level fields of the JSON body, with the document's descriptions and enums. As in dockhand: a body field whose name collides with another argument is prefixed `body_` (`issue_create_issue_blocking`: `owner`, `repo`, `index` in the path and the blocked issue's `body_owner`, `body_repo`, `body_index`); invalid identifiers and Python keywords get a prefix; body fields are optional unless the document marks them required; nested objects and arrays are passed as JSON values and Gitea validates them. A query argument given as a list is sent as repeated parameters (`?status-types=unread&status-types=pinned`). The three attachment operations (`multipart/form-data`) take `filename`, `content` and `encoding` and are sent as the form field `attachment`.

## 7. Requests and replies

- Path values are percent-encoded with `/` encoded too, and `.`, `..` and empty values are refused. For the wildcard arguments each part between slashes is encoded the same way and none may be empty, `.` or `..`, so no argument can change the endpoint (tested on the wire). A path that is the same segment twice, `{sha}.{diffType}`, is filled part by part.
- `Authorization: token ...` only when `api_token` is set. Requests that change things use `long_timeout_seconds`.
- Replies are read in chunks and cut off at `max_response_bytes` (text) or `max_binary_bytes` (anything else); a larger reply is an error that names the setting, never a truncated file.
- JSON is returned as is; an empty reply as `{"ok": true, "status": 204}`; text (raw files, diffs, patches) as text; anything else as `{binary, content_type, size, base64}`.
- All generated tools are `untrusted`: the host wraps their output and caps its size (the host's default is 64 KB; raise it in Policy for big files).
- Redirects are not followed. A 301 almost always means a renamed repository, and the message says so.
- `repo_pull_request_is_merged` is read as yes or no: Gitea says "merged" with 204 and "not merged" with 404, and a 404 also means no such pull request, so the reply says to check with `repo_get_pull_request`. Any other failure is still an error.
- A path argument that is refused (empty, `.`, `..`, an empty part, control characters) is named in the message, never quoted, and nothing is sent.
- Errors never repeat Gitea's URL or the token. A failure gives a fixed hint for the status and, when Gitea sent a `message`, that message cleaned of control and direction characters, cut to 240 characters and labelled untrusted.

## 8. Guard rails the plugin adds

- `allowed_owners`: a call whose `owner`, `org`, `username` or template owner path argument, or `owner`, `repo_owner`, `new_owner` or `organization` body field, is not listed is refused before any request is sent (names compared without regard to case). It guards what Claude asks for; it is not isolation: the token's own user, endpoints such as `/user/repos`, `/repos/search` and `/notifications`, and anything an allowed repository links to are not covered. The token's user and scopes are the isolation.
- `default_owner`: used when `owner` is not given. It is checked like any other.
- After a 401 with a token set, calls are paused for 60 seconds, so a revoked or mistyped token cannot cause a burst of failed sign-ins.
- `max_upload_bytes` bounds attachments.
- Gitea's `sudo` (acting as another user, site administrators only) is never sent.

## 9. Keeping up with Gitea, and what has no tool

`check_api_drift` fetches `/swagger.v1.json` and compares it with the operations the plugin was built from, ignoring parameter names, in both directions: endpoints the live Gitea has that no tool covers (a newer Gitea), and tools whose endpoint it lacks (an older Gitea: those tools answer 404). To pick up changes: update a Gitea checkout, run `python tools/gen_gitea_ops.py <checkout>`, read the diff of `operations.json`, run the tests, bump the version. The file records the commit it came from.

One operation in the document has no tool: `POST /markdown/raw`, which takes a plain-text request body and does nothing `render_markdown` does not. The plugin skips no operation for being a stream or a browser flow, because the Gitea API has none, so "every operation" is nearly literal here (unlike dockhand).

## 10. Scope and limits

- 563 tools in one connector is a lot of schema for a client; turn tools off in Policy (a client sees only what is enabled). Starting with the read tools alone is 229.
- The plugin makes no request except to the configured Gitea.
- Authentication of the connector, the transport guard and the read-only mode come from the MCP Octopus host and its Policy, not from the plugin.
- Git operations (clone, push, fetch) are not in the API and not offered. Files are read and committed through the contents and diff-patch endpoints.

## 11. Unverified

- **First live runs 11 December 2026** (Gitea 28.4.0): the read tools, then a 17-step write test in a throwaway repository (repository, files with slashed paths, a branch `feature/x`, issue, comment, attachment, pull request, diff, merge, delete, two path refusals), once with a site-admin token and once with a bot user's narrower token: all passed. 0.1.1 fixes what they found (section 7: yes or no answer, named path argument; section 5: five tools moved to admin, one to read; the raw file path description). Not run live: releases, wiki, projects, packages, Actions, organisations and teams, the owner guards against a real Gitea, `check_api_drift` after a Gitea upgrade.
- The tests use a fake server that follows the API document and the router source; they prove what the plugin sends and how it handles each kind of reply, not that Gitea accepts it. The first live run (checklist below) will find what the fake got wrong, as it did for dockhand and homeassistant.
- The API document is from the development branch. A released Gitea will lack some operations (they answer 404; `check_api_drift` says which) and may have changed a body field.
- The tier assignments are a judgement made from paths, not read from Gitea (section 5); read the manifest before ticking.
- Whether a wildcard argument is handled the same by a reverse proxy that decodes `%2F`: slashes are sent as plain `/` for those arguments and as `%2F` for all others.
- Behaviour with Gitea served under a path prefix is tested against a fake only.
- The token-scope-to-tool mapping is Gitea's; the plugin does not know which scopes a tool needs.

### First live run checklist

1. `self_check`: reachable, version, authenticated as the dedicated user.
2. `check_api_drift`: note `covered_but_missing_here_count` for this Gitea.
3. Read: `repo_get`, `issue_list_issues`, `repo_get_contents` on a file with a slash in its path, `repo_get_raw_file`, `repo_download_pull_diff_or_patch`, a branch name with a slash.
4. With a scratch repository and write tools ticked: `issue_create_issue`, `issue_edit_issue`, `issue_create_issue_comment`, `repo_create_pull_request` from a branch with a slash, `repo_merge_pull_request`, `repo_delete_branch`, an attachment upload.
5. Refusals: a token without the scope (403 message), an owner outside `allowed_owners` (nothing sent).
