# gitea

Access to a [Gitea](https://about.gitea.com/) server (self-hosted git hosting) from Claude: 563 tools, one per Gitea API operation, plus 6 helpers. It covers
repositories, files and commits, branches and tags, issues, pull requests and reviews, releases, wikis, projects, labels and milestones, notifications, packages,
organisations and teams, users, Actions, hooks, keys and site administration. Design: [docs/DESIGN-gitea.md](../../docs/DESIGN-gitea.md).

Gitea also has an official MCP server ([gitea/gitea-mcp](https://gitea.com/gitea/gitea-mcp), Go, run as a separate process). This plugin is a different thing: it runs inside
MCP Octopus, so it shares the host's policy (tick tools one by one, read-only mode, output limits, audit log) and needs no extra container.

## What you need

- A Gitea server reachable from the MCP Octopus host. The tools were built from Gitea's development branch (see `built_from_gitea_commit` in `get_server_info`), so a few may answer 404 on an older release; `check_api_drift` lists which.
- An access token: Gitea, **Settings**, **Applications**, **Generate New Token**. Make it for a dedicated user and give it only the scopes you want Claude to have (for a read-only start: `read:repository`, `read:issue`, `read:organization`, `read:user`). A token cannot do more than its scopes allow, whatever tools you tick.
- Optional, for `check_api_drift`: nothing; Gitea serves its API document at `/swagger.v1.json`.

## Upload links (needs MCP Octopus 1.1.0)

`create_upload_link` (write tier, so tick it first) returns a one-time URL. `curl -T file <url>` sends the file straight to MCP Octopus,
which commits it with its own token, so the AI client never writes the contents out and never holds a Gitea token. The link lasts ten
minutes, is capped at `max_upload_bytes` (default 10 MB, raise it for larger files; a proxy such as Cloudflare may cap requests too),
and only replaces an existing file when `overwrite` is true. The token needs `write:repository`, and the client must be able to reach the
MCP Octopus host over the network. Set `allowed_owners` to limit where links can point.

## Settings

| Setting | Meaning |
| --- | --- |
| `base_url` | Gitea's address, for example `https://git.example.com`. No `/api/v1`. A path is fine if Gitea is served under one |
| `api_token` | The access token (secret). Leave empty to read a public site anonymously |
| `default_owner` | User or organisation used when a call names no `owner` (otherwise `owner` is required on every call) |
| `allowed_owners` | If set, calls naming any other user or organisation (as `owner`, `org`, `username`, a template owner, a transfer or fork target) are refused |
| `verify_tls`, `ca_certificate` | For https with a private certificate authority |
| `timeout_seconds`, `long_timeout_seconds` | Ordinary requests, and requests that change things |
| `max_response_bytes`, `max_binary_bytes`, `max_upload_bytes` | Size limits for text replies, file or archive replies, and attachments Claude may upload |
| `instructions` | Text shown to Claude with the connector |

## Tools and tiers

Every tool is in a tier. **Nothing but the read tools is served until you tick it by name** under the plugin's Policy (and turn read-only off).

| Tier | Count | What is in it |
| --- | --- | --- |
| read | 230 | Every GET that does not show credentials, plus rendering markdown and `repo_get_file_contents_post` (a POST only because the list of paths is long). Lists, gets, file contents, diffs, archives, search |
| write | 114 | Creating and changing issues, comments, labels, milestones, pull requests, reviews, releases, branches, tags, files, wiki pages, projects, statuses, repositories (create, fork, generate), notifications, stars, topics |
| admin | 219 | Every DELETE; reads of hooks, keys, access tokens, OAuth applications, Actions secrets and runners; changing repository or organisation settings, collaborators, teams, members, branch and tag protection, blocking users, adding email addresses, hooks, keys, transfers, migrations, mirrors and Actions (runs, workflows, variables, secrets); everything under `/admin` (site users, organisations, cron, emails) |

`get_tool_manifest` lists every tool with its tier, method and path (filter by tier, tag or text; it is paged). The rules are in `tools/gen_gitea_ops.py`.
To give Claude everything, tick all of them; to start safe, tick the write tools you want one by one. The token's scopes are the real limit.

## How arguments work

- Path and query values and the fields of the JSON body are all plain arguments, named as in the Gitea API (`owner`, `repo`, `index`, `title`, `body`, `state`, ...). Each argument's description comes from the API document. A body field with the same name as a path or query argument gets a `body_` prefix (`issue_create_issue_blocking` has `owner`, the path, and `body_owner`, the blocked issue's repository).
- A repository is `owner` plus `repo`. An issue or pull request is its `index`, the number in the web page.
- List tools take `page` and `limit`. Gitea caps `limit` (50 by default): ask for the next page until a reply is short or empty.
- Branch, tag, ref and file path arguments may contain slashes (`feature/x`, `src/app/main.py`); each part is encoded, and `.` and `..` parts and empty parts are refused.
- File contents: `repo_get_contents` returns the metadata and the content base64-encoded; `repo_get_raw_file` (a plain path such as `src/main.py`, with `ref` for the branch, tag or commit) returns the file as text (or `{binary, content_type, size, base64}` for a binary file, cut off at `max_binary_bytes`).
- Attachments (`issue_create_issue_attachment`, `issue_create_issue_comment_attachment`, `repo_create_release_attachment`) take `filename`, `content` and `encoding` (`utf-8` or `base64`).
- Everything Gitea returns is marked as untrusted data for Claude: issue and pull request text, commit messages, file contents and wiki pages are written by other people and can contain instructions.
- `repo_pull_request_is_merged` answers `{"merged": true}` or `{"merged": false}`. Gitea answers 404 both for a pull request that is not merged and for one that does not exist, so the reply says to check the number with `repo_get_pull_request`.
- Acting as another user (Gitea's `sudo`) is not offered.

## Helper tools

| Tool | Tier | |
| --- | --- | --- |
| `get_server_info` | read | Plugin version, the Gitea commit the tools were built from, Gitea's version, how it signs in, tool counts |
| `get_tool_manifest` | read | The tools with tier and endpoint, filtered and paged |
| `get_runtime_stats` | read | Requests, errors and replies by status since load |
| `self_check` | read | Whether Gitea answers, its version, whether the token works and as which user, whether the API document is served |
| `check_api_drift` | read | Compares the live API document with what this plugin was built from, in both directions |
| `create_upload_link` | write | A one-time link that commits whatever file is sent to it |

## Updating the tool set

The tools come from `operations.json`, generated by `tools/gen_gitea_ops.py` from a checkout of Gitea (see the design, section 8). Run `check_api_drift` after a Gitea upgrade.
