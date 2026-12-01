# Design: the dockhand plugin

Status: built, tested against a fake Dockhand only (section 11). Version 0.1.0.

## 1. Purpose

Let Claude run a [Dockhand](https://dockhand.pro/manual/) server: the fleet manager for the home lab's Docker and Podman hosts. "Full access and control" means every operation the Dockhand API has, with the owner choosing, tool by tool, what is switched on.

## 2. What the manual gave

- Dockhand documents a REST API under `/api/`, authenticated by a session cookie or `Authorization: Bearer dh_...` (manual, API reference, Authentication). Long operations return `{"jobId"}` unless the request carries `Accept: application/json`, which makes the server run them and return the result.
- Since 1.0.43 Dockhand serves its own OpenAPI 3 document at `GET /api/docs` when `FEAT_API_DOCS=true`.
- The tool set is driven by a pinned copy of that OpenAPI document (API 1.0.59), a table of tool name to endpoint, and a list of the GET and POST operations that are not safe to treat as reads. Those are the plugin's reference data; credit in NOTICE.md.

## 3. Architecture

```
reference data (pinned spec, endpoint map, policy sets)
        |  tools/gen_dockhand_ops.py   (run by a person, output reviewed and committed)
        v
plugins/dockhand/operations.json   393 entries: method, path, tier, typed arguments, body mode
        |  loaded at import
        v
__init__.build_class()  ->  one async method per entry on a subclass of DockhandPlugin, with an explicit signature
        |  the host finds tools by looking at the class, so these are ordinary @tool-style tools
        v
call_op()  ->  Dockhand.request()  (client.py)  ->  Dockhand
```

Why generated: 393 hand-written tools would drift from Dockhand's API the way hand-written wrappers do, and the spec is already the source of truth. The generator is a script, not run at load time, so the committed `operations.json` is what is reviewed and what runs. The host sees normal tools: names, descriptions, typed JSON schemas with each argument described.

The signatures depend on one setting (with `default_environment_id` set, `env` stops being required), so the class is built per load in `setup()`.

## 4. Tiers (what the owner can switch on)

Host tiers are `read`, `write` and `admin`; write and admin tools are off until the owner ticks them by name and read-only is off (host Policy).

- **read**: a GET with no side effect, or one of three validate-only POSTs. The exceptions list is part of the reference data: 28 GETs that pull images, start helper containers, run `exec` in a container, call registries, template sources, GitHub or restic, or fire webhooks. Those are `write` here (`admin` for the ones that run commands in or read files from a container or volume).
- **admin**: every DELETE; every tool tagged auth, users, roles, license, settings, self-update, secret-providers, hawser, debug or audit; anything under `/exec`, container file changes, prune; and `create_container`, `update_container`, `create_environment`, `update_environment`, `load_image`, `push_image`. The rule is in `tools/gen_dockhand_ops.py`; the result is in `get_tool_manifest`. Counts: 151 read, 139 write, 103 admin.
- Helper tools are `read`, except `validate_config` (`write`: a username and password really sign in).

Read-only mode and per-tool allow and deny lists are the host's Policy; the plugin has no switches of its own for them.

## 5. Arguments

`operations.json` flattens each operation into keyword-only arguments: path parameters, query parameters, and the top-level fields of the JSON body (all taken from the spec, including its descriptions and enums). Rules:

- A body field whose name collides with a query argument is prefixed `body_`. The only real case is the container's `env` (variables) against `?env=` (environment).
- Invalid identifiers and Python keywords get a prefix (`path_`, `query_`, `body_`).
- Body fields are optional unless the spec marks them required. Nested objects and arrays are passed as JSON values; the plugin does not validate their contents (Dockhand does).
- Operations with a free-form body take a single `body` object.
- Two special bodies: `load_image` (`tar_base64`, sent as `application/x-tar`) and `upload_container_file` (`filename`, `content`, `encoding`, `owner`, sent as multipart field `files`).

## 6. Requests and replies

- Path values are percent-encoded with `/` encoded too, and `.`, `..` and empty values are refused, so an argument cannot change the endpoint (tested on the wire).
- `Accept: application/json` on everything so jobs run to completion; paths containing `stream` ask for `text/event-stream`. Non-GET requests and GETs that are not read use `long_timeout_seconds`.
- Replies are read in chunks and cut off at `max_response_bytes` (text) or `max_binary_bytes` (files); a larger reply is an error that says which setting, never a truncated file.
- JSON is returned as is; event streams as `{stream, event_count, last_event, events (last 40)}` and an `error` event raises; text as text; anything else as `{binary, content_type, size, base64}`.
- All generated tools are `untrusted`: the host wraps their output and caps its size.
- Errors never repeat Dockhand's URL or the credentials. HTTP failures give a fixed hint for the status and, when Dockhand sent a message, that message cleaned of control and direction characters, cut to 240 characters and labelled untrusted.

## 7. Authentication

- `api_token`: `Authorization: Bearer` on every request. No login, works with two-factor accounts. A 401 is not retried.
- `username` and `password`: `POST /api/auth/login`, session cookie kept in memory, renewed once on a 401. Two-factor accounts are refused with a message pointing at the token.
- After a refusal calls are paused for 60 seconds, so a revoked token or wrong password cannot cause a burst of failed sign-ins (Dockhand rate limits them: 15 failures a minute per IP in the manual, 10 in the spec).
- A Bearer token cannot create tokens (Dockhand rule), so `create_auth_token` needs a session login.
- If Dockhand has authentication off, leave all credentials empty.

## 8. Guard rails the plugin adds

- `allowed_environment_ids`: any call whose `env`, `envId` or `environmentId` is not listed is refused before a request is sent. It guards what Claude asks for; it is not isolation (other endpoints can still name hosts), so use Dockhand roles for that.
- `default_environment_id`: used when `env` is not given.
- `max_upload_bytes` bounds `load_image` and file uploads.

## 9. Keeping up with Dockhand

`check_api_drift` fetches `/api/docs` and lists endpoints the live Dockhand has that no tool covers, and tools whose endpoint is gone. To pick up changes: refresh the reference data, run `python tools/gen_dockhand_ops.py <reference directory>`, read the diff of `operations.json`, run the tests, bump the version.

Thirty operations in the spec have no tool, each left out for a stated reason: the self-update trigger and its two status reads (it can replace the running Dockhand and cut every connection; deliberately never exposed), login, OIDC callback and back-channel logout and the passkey ceremonies (browser flows), the five server-sent-event streams (logs, stats, dashboard, schedules, global events), the Hawser agent connect, binary icon and avatar upload and download for environments and profiles, the disk-warning thresholds, the debug memory endpoint, the git webhook receiver, and a few redundant or internal ones. The generic design would allow them; they are left out because streams and browser ceremonies do not fit a request and reply tool. This is the one place "every operation" is not literally true.

## 10. Scope and limits

- Argument names follow the Dockhand API (`env`, `id`, `name`).
- There is no client-side convenience logic beyond the API: for example no merge mode for stack environment variables; use the stack env tools as Dockhand defines them.
- The plugin makes no request except to the configured Dockhand. `check_api_drift` replaces any "is there a newer release" check.
- Authentication of the connector, the transport guard (host and origin allowlists) and the read-only mode come from the MCP Octopus host and its Policy, not from the plugin.

## 11. Unverified

- Run live only in part (1 Dec 2026, PiZero, Dockhand 1.0.60; docs/BUILD_LOG.md lists what passed and what did not run). The tests use a fake server that follows the spec and the manual; they prove what the plugin sends and how it handles each kind of reply, not that Dockhand accepts it. Where use found a fake to be wrong (the session endpoint and tokens), the fake was corrected.
- The synchronous mode (`Accept: application/json`) is documented for 12 endpoints; the plugin sends it everywhere. A Dockhand version that rejects the header on an endpoint would show as an error on that tool.
- Event-stream shapes are not documented; the plugin treats every `data:` line as an event and any `type: error` (or `success: false` with an error) as a failure. Check on `deploy_stack`, `restart_stack` and `batch_update_containers_stream`.
- Body fields come from the spec's auto-detected schemas; a field Dockhand reads but the spec lacks cannot be set except through a `body` object on free-form operations.
- Behaviour on the Enterprise edition (roles, environment access) and with Hawser agents.
- 399 tools in one connector is a lot of schema for a client; if that is a problem, turn tools off in Policy (the list a client sees is only what is enabled).
