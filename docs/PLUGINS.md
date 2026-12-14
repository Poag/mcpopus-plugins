# Plugin catalogue

One entry per plugin in this repository. The plugin contract (manifest, config, tiers, untrusted output, reload rules) is the host's
[docs/PLUGINS.md](https://github.com/Poag/mcpopus/blob/main/docs/PLUGINS.md); this page is about what these plugins do and how to
set each one up. Install steps are common to all: **Plugins**, **Fetch**, **Install**, tick the trust box, fill in the settings,
**Save and reload**, tick the tools under **Policy**, add `https://<host>/<plugin>` as a connector in claude.ai
([GUIDE_CLAUDE.md](GUIDE_CLAUDE.md)).

| Plugin | Version | Tools (tier) | Design | Set-up |
| --- | --- | --- | --- | --- |
| `obsidian` | see `plugins/obsidian/plugin.toml` | read, search, list, tags, metadata, list_bases, read_base, query_base (read); write, edit, move (write); delete (admin) | [DESIGN.md](DESIGN.md), [DESIGN-bases.md](DESIGN-bases.md) | [GUIDE_CLAUDE.md](GUIDE_CLAUDE.md) |
| `homeassistant` | see `plugins/homeassistant/plugin.toml` | status, search, get entity, get states, history, logbook, areas, services (read); from 0.9.0 also overview, floors, labels, devices, helpers, todo, calendar, statistics, automation traces, script and dashboard definitions, blueprints, templates, updates (read); call_service, trigger_automation, set_automation_enabled, save_automation, create_helper (write); from 0.10.0 save_script, run_script, save_scene, activate_scene, bulk_control, save_label (write); delete_automation, delete_script, delete_scene, delete_label, delete_helper, reload_integration (admin); from 0.15.0 save_dashboard, set_entity_name, set_entity_area (write) and delete_dashboard (admin); from 0.14.0 save_area, save_floor, save_zone (write) and delete_area, delete_floor, delete_zone (admin); from 0.13.0 also list_zones, get_energy_prefs, list_assist_pipelines, find_references (read) and fire_event (write); from 0.11.0 get_system_health, list_integrations, get_error_log, check_config, reload, list_backups, create_backup, install_update, restart_home_assistant (admin); list_automations, get_automation_definition (read) | [DESIGN-homeassistant.md](DESIGN-homeassistant.md) | section 10 of the design |
| `swarmui` | see `plugins/swarmui/plugin.toml` | status, models, LoRAs, describe, parameters, images, job status (read); generate, cancel (write) | [DESIGN-swarmui.md](DESIGN-swarmui.md) | section 12 of the design |
| `dockhand` | see `plugins/dockhand/plugin.toml` | 151 read (lists, gets), 139 write (start, stop, create, deploy, pull, scan, backup, restore), 103 admin (deletes, prune, exec and container files, users, roles, auth providers, settings, secrets); 6 helpers | [DESIGN-dockhand.md](DESIGN-dockhand.md) | [plugins/dockhand/README.md](../plugins/dockhand/README.md) |
| `gitea` | see `plugins/gitea/plugin.toml` | 230 read (lists, gets, file contents, diffs, search), 114 write (issues, comments, pull requests, reviews, merging, releases, branches, files, wiki, projects), 219 admin (deletes, hooks, keys, tokens, secrets, collaborators, teams, branch protection, Actions, repository and organisation settings, site administration); 5 helpers | [DESIGN-gitea.md](DESIGN-gitea.md) | [plugins/gitea/README.md](../plugins/gitea/README.md) |

## Packages (host 0.3.0 and later)

The host image carries only what the host itself needs (`mcp`, `starlette`, `uvicorn`, `pydantic`, `cryptography`, `argon2-cffi`, `jinja2`, `httpx2`, `segno`, `pip`).
A plugin that needs anything else lists exact pins in `requirements` in its `plugin.toml` and sets `min_host_version = "0.3.0"`. In this repository:
`homeassistant` and `swarmui` list `wsproto` and `h11`; `obsidian` lists `PyYAML`. All are hashed and
wheels only. **To apply an update:** on the host's Plugins page fetch the update and apply it (the host shows the packages first; tick the trust box), then
reconnect the connector in claude.ai so it re-reads the tool list. The host installs from PyPI (`pypi.org`, `files.pythonhosted.org`).
`tests/test_requirements.py` checks every manifest with the host's own parser and that no plugin imports a package that is neither the host's nor listed.

## obsidian: Bases

From 0.4.0 the plugin lists and reads Obsidian Bases (`.base` files): `list_bases` and `read_base` (read, untrusted output). `read_base` returns the raw
YAML, a summary of its filters, formulas and views, and the notes that embed it; nothing in a base is evaluated. Bases follow the folder policy
exactly like notes (a blocked base is answered like a missing one), `get_note_metadata` says whether a linked `.base` is found, and `vault_status` gains
counts by file extension and for bases. The parsed summary needs PyYAML, which the plugin lists in its `requirements` and the host installs; if it is missing the raw text is still returned
([DESIGN-bases.md](DESIGN-bases.md), sections 7 and 8). From 0.5.0 `query_base` works out which notes a base's table view would list, with its columns, sort and limit, from a verified subset of the filter language (design section 11); it refuses anything else by name and returns no rows, never a guess, and says that its answer may differ from Obsidian's. From 0.6.0 (0.6.1 adds kanban views) `write_base` and `edit_base` (tier `write`, off until the owner ticks them by name and lists the folder in `writable_folders`) create and change `.base` files: an existing base is refused unless `overwrite` is true, `edit_base` is an exact unique replace, only documented structure is accepted (table, list, cards and kanban views; expressions are not checked), nothing under a dot-folder is reachable, and each answer gives the sha256 before and after. Bases are stored the way LiveSync stores them (a `newnote` entry with base64 chunks, encrypted like notes in an end-to-end encrypted vault). Delete and move of a base are not provided. Not yet run on the real vault (design section 12.8).

## homeassistant

Read-only view of a Home Assistant home. Entity and domain policy is enforced by the plugin: a hidden entity is absent from every
search, list, count and summary and is answered exactly like a missing one. Defaults hide locks, alarm panels, cameras, people, device
trackers and notifiers. Area and device data need `wsproto`, which the plugin lists in its `requirements` and the host installs (host 0.3.0); without it
everything else still works. `call_service` (write, 0.2.0) calls one allowed service on one named, allowed entity and returns the state before and after; it is off until
the owner ticks it, and it needs `allowed_services` and `write_entity_allowlist` as well (design, section 9). Automations can be listed, and triggered, enabled and disabled when they are in a Home Assistant category the owner names (section 9b); definitions can be read, created, replaced and deleted for automations the owner's prefix marks as Claude's, when the token's user is an administrator (recommended: a dedicated user marked local access only) and within a strict subset (section 9c). `create_helper` creates one on/off helper named with the owner's prefix and puts it in the owner's category (section 9d); by itself it does not make the helper changeable. The opt-in `allow_own_helpers` (0.8.0, off by default) lets Claude switch on, off and toggle the helpers it created, and use them in the automations it saves, without list entries (section 9e); `allowed_services` still takes exact pairs only. The read filter (`entity_allowlist`, hides everything it does not match) and the write filter (`write_entity_allowlist`, hides nothing) are separate settings; design section 5a explains them with a worked example. Needs: the Home Assistant address and a long-lived access token from a dedicated non-administrator user.

## swarmui

Generate images with a SwarmUI (Stable Diffusion) instance, within limits the plugin enforces: no `<...>` prompt commands unless the
owner allows them, models and LoRAs only from the allow and deny lists, size, count, step, rate, queue and concurrency limits, extra
settings only if the owner lists them. Use a dedicated SwarmUI user with a limited role and its own token; `status` warns if the account
can do more than the connector needs. Generation and cancel are write tools, off until ticked by name. Claude cannot see the images (the
host returns text only): results give paths and links. Live progress needs `wsproto`, which the plugin lists in its `requirements`; without it generation still works.

## dockhand

Full control of a Dockhand server (the Docker and Podman fleet manager): 393 tools, one per API operation, in read, write and admin tiers, plus 6 helpers. Only read tools are served until the owner ticks the others by name. Needs the server address and an API token (or a username and password). Set-up and tool tiers: [plugins/dockhand/README.md](../plugins/dockhand/README.md); design and what is unverified: [DESIGN-dockhand.md](DESIGN-dockhand.md).

## gitea

Work with a Gitea server from Claude: 563 tools, one per API operation, in read, write and admin tiers, plus 6 helpers (one makes upload links, host 1.1.0). Only read tools are served until the owner ticks the others by name. Needs the server address and an access token for a dedicated user; the token's scopes are the real limit on what Claude can do. `allowed_owners` and `default_owner` narrow what Claude may name. Set-up and tool tiers: [plugins/gitea/README.md](../plugins/gitea/README.md); design and what is unverified: [DESIGN-gitea.md](DESIGN-gitea.md).
