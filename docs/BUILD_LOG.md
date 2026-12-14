# Build log (plugins)

Dated entries. "Verified" means the source named was read on the date given. Anything not verified is under "Unverified" and is written
so that it is easy to change. The host's own log is `docs/BUILD_LOG.md` in the mcpopus repository.

## 2026-12-14: gitea 0.2.0 (create_upload_link)

Added the helper `create_upload_link` (write tier): it returns a one-time link, and a file sent to it with `curl -T` is committed to the named
repository by the host with the plugin's token, so file contents never pass through a tool call. Needs MCP Octopus 1.1.0 (`ctx.uploads`); on an
older host the tool answers that it needs 1.1.0. The owner guard and the path checks run when the link is made; an existing file is replaced only
when `overwrite` is true. Reviewed on 14 December 2026. The upload test is skipped on a host older than 1.1.0 and was not run in that review.

## 2026-12-11: gitea 0.1.1 (first live runs: three fixes and six tier changes)

The connector ran against a real Gitea 28.4.0: the read tools, then a 17-step write test (see DESIGN-gitea.md, section 11), first as a site admin and then as a bot user with narrower token scopes. Every step passed; what the runs showed:

### Fixed

- `repo_pull_request_is_merged` on an unmerged pull request was reported as a generic "no such item" error. It now answers `{"merged": true}` or `{"merged": false, "note": ...}` (the note says a 404 also means no such pull request). Other statuses stay errors.
- A refused path argument said only "A path argument is empty or not usable". It now names the argument and the rule, and says nothing was sent; the value is not repeated.
- `repo_get_raw_file` and `repo_get_raw_file_or_lfs` described the path as `{ref}/{filepath}` (Gitea's own text); a plain path plus `ref` is what worked live, so the description now says that.
- Tiers: `repo_create_tag_protection`, `repo_edit_tag_protection`, `user_block_user`, `organization_block_user` and `user_add_email` moved from write to admin (they change who may do what, or the account); `repo_get_file_contents_post` moved from write to read (it only returns the files asked for). Counts are now 230 read, 114 write, 219 admin.

### Verified

24 tests; 3 mutation checks on the new code (any 5xx read as "no", a 404 left as an error, the argument not named), all caught.

### Not done

`get_tool_manifest` still cannot say which tools the owner has enabled (the plugin does not see the host's Policy). Untick the admin tools you do not need on the host.

## 2026-12-07: gitea 0.1.0 (new plugin)

A plugin for a Gitea server, built the way dockhand was: one tool per API operation, generated from the project's own API document, tiered read, write and admin.

### Done

- Found the official Gitea MCP server (gitea/gitea-mcp, Go, separate process) by search; it was not read. The plugin is original, generated from Gitea's swagger document (development branch, commit 024115b2 of 6 December 2026) with `tools/gen_gitea_ops.py`: 563 tools (229 read, 120 write, 214 admin) and 5 helpers.
- Router source read for the wildcard path arguments (branch, tag, ref, file path, compare, archive keep their slashes) and token scopes.
- `allowed_owners` and `default_owner` guards, a 60 second pause after a refused token, redirects not followed, raw and binary replies, attachments, repeated query parameters.
- `get_tool_manifest` is filtered and paged: unpaged it is about 85 KB, more than the host's default 64 KB output cap (found by the first test of it).

### Verified

23 tests in `tests/test_gitea.py` against `tests/fake_gitea.py`; 6 mutation checks (owner guard off, body owner guard off, wildcards as one segment, token not sent, no pause after refusal, dot segments allowed), all caught.

### Not verified

Everything against a real Gitea (design section 11 has the first-run checklist); whether the tier rules suit the owner (read `get_tool_manifest` before ticking); behaviour on a released Gitea older than the development branch.

## 2026-12-14: homeassistant 0.15.3 (dev: the run-time re-check confirmed live; four wording fixes)

The third live run (0.15.2, with the write list emptied so `allow_own_helpers` alone covered the test helper) passed all nine steps: a saved script and a saved scene ran while `allow_own_helpers` was on; with it off, `run_script`, `activate_scene` and `bulk_control` were all refused and the helper did not move; with it back on the script ran again; everything was deleted and the owner's chime helper was untouched. That closes the last gap in the live checks of 0.9 to 0.15 apart from three that need a different set-up (an update on offer, a second non-administrator token, an owner floor); the fake covers them.

### Changed (wording only)

- `status` no longer says "none: nothing can be changed" when `allow_own_helpers` is on and the lists are empty; it says "none from these lists, but see allow_own_helpers below".
- A script's refusal no longer blames "an automation": "nothing this connector saves (an automation, script or scene) may change it".
- A scene refusal now names the one missing thing: either "`light.turn_off` is not in allowed_services" or "`light.hall` is not on the write list".
- "1 entities" is now "1 entity" in `save_scene` and `activate_scene`.

### Not changed, on purpose

"No definition available." for a script is the one answer for a missing, hidden or unreadable definition (a hidden item must look missing); a script that is visible but templated already says why.

### Verified

Two new tests; the Home Assistant suite passes.

## 2026-12-14: homeassistant 0.15.2 (dev: clearer status and run_script wording; second live run)

The second live run (0.15.1) passed every wording and protection check (steps 1 to 11, 16 and 20): the new wording shows, his dashboards, areas, helpers and labels were refused as designed, and nothing was left behind. Step 14 (a saved script refused after `allow_own_helpers` is turned off) did not refuse: his `write_entity_allowlist` has a wildcard that also covers `input_boolean.claude_*`, so the helper stayed allowed. That is the lists working as written, not a fault, so the run-time re-check is still untested live; it needs the wildcard narrowed first (see the revised section C in the next test prompt).

### Changed (wording only)

- `status` now shows the write patterns and allowed services themselves (up to 20 of each), not only their counts, so a wildcard is visible at once. (The same list was already shown by `list_services`.)
- `run_script` says "script state before/after", and that these are the script's own state, not the entities it changes.
- `bulk_control` says "Made 1 call." for one call.

### Verified

Three new assertions in the existing tests and one new test; the Home Assistant suite passes.

## 2026-12-14: homeassistant 0.15.1 (dev: first live run of 0.12 to 0.15, and six wording fixes)

Alex ran the live checklists 10l to 10o against the real Home Assistant (2026.12.2, plugin 0.15.0) from a fresh chat. Every step passed: eight helper kinds created and deleted, `delete_helper` removed the old test helper and refused his own, zones, events, `find_references`, an integration reload (Google Translate TTS, back to `loaded`), area, floor and zone create, rename and delete, dashboard create, update and refusals, entity rename and move, and nothing was left behind. One check could not be made live: he has no floors, so the floor-delete refusal is covered only by the fake.

### Fixed (wording only; no behaviour change)

- `status` said Claude's helpers are `input_boolean` ones; it now says helpers of any kind (all eight are named).
- `status` category line read "for automations found, 2 automation(s) in it; for helpers found."; it is now "automations: exists, 2 automation(s) in it; helpers: exists."
- "A area's name" is now "An area's name" (the article follows the word).
- An unsupported dashboard card type was refused with "Each card needs a type"; it now says "That card type is not supported (or the card has no type)", with the list.
- `find_references` for a hidden entity answered "No references found.", which looks like "nothing uses it". It now says "(or that entity is not visible to this connector)", and the answer is identical for a missing entity, so nothing is revealed.
- A malformed integration id is now "entry_id is not valid. Use the id shown by list_integrations."

### Noted, not changed

- `input_boolean.claude_doorbell_chime` was created by the plugin, so it is in the Claude category and `delete_helper`, `set_entity_name` and `set_entity_area` treat it as Claude's. That is by design.
- The live check of `delete_dashboard` used `energy-use`, which does not exist (the real address is `dashboard-energyuse`); the refusal for a real owner dashboard is covered by `lovelace` and `map` in the same run and by the fake.
- Several integrations show `not_loaded` in Alex's home; that is Home Assistant's state, not the plugin's.

### Verified

The Home Assistant suite (331) passes with the new wording.

## 2026-12-13: homeassistant 0.15.0 (dev: dashboards, and renaming Claude's own entities)

Last release of the second breadth plan (design 9g), on `dev`.

### Added

- `save_dashboard` (write) and `delete_dashboard` (admin). The dashboard's address starts with the owner's prefix, with hyphens (Home Assistant needs one in an address): `claude-movie-night`. Its views are built from a strict whitelist in the new `dashboards.py`: up to 5 views of up to 20 cards; card types `entities`, `glance`, `tile`, `gauge`, `thermostat`, `history-graph`, `markdown`; only visible entities; no templates, no tap actions, no custom cards. An unknown field is refused by name.
- `set_entity_name` and `set_entity_area` (write): only an entity that is visible, has a registry entry, and whose id starts with the owner's prefix. The id never changes.

### Decisions

- The owner's dashboards cannot be changed or deleted, because the address must start with the prefix and the list is checked for that exact address.
- A dashboard may only show entities the plugin can see, so it can never put a hidden entity on a screen; the owner's own taps on it use the owner's own login, not Claude's.
- The entity tools do not offer labels or categories: a label could include an owner's entity, which is not Claude's to change.

### Verified

36 tests in `tests/test_homeassistant_ui.py`; 19 mutation checks (one survived, the administrator flag on the save step, and a new test covers it; one mutation was a no-op and was dropped).

### Not verified

On the real Home Assistant (checklist 10o): the `lovelace/dashboards/*` and `lovelace/config/save` commands, that a dashboard saved this way opens, and the entity registry update fields.

## 2026-12-13: summary of the 0.12 to 0.15 build

Four releases on `dev`, 14 new tools plus a changed one (`create_helper` now has eight kinds): `delete_helper`; `list_zones`, `get_energy_prefs`, `list_assist_pipelines`, `find_references`; `fire_event`, `reload_integration`; areas, floors and zones; dashboards; entity names and areas. 93 tests and 83 mutation checks were added. Nothing is merged to `main`, and none of it has been run on the real Home Assistant.

## 2026-12-13: homeassistant 0.14.0 (dev: areas, floors and zones in Claude's own namespace)

Third release of the second breadth plan (design 9g), on `dev`.

### Added

`save_area`, `save_floor`, `save_zone` (write) and `delete_area`, `delete_floor`, `delete_zone` (admin). A name must start with the owner's prefix, and only items whose current name starts that way can be changed or deleted, so the owner's own areas, floors and zones can never be touched. An area may be put on any existing floor. A zone's position is validated (latitude, longitude, radius 1 to 10000 m) and is never returned by any tool.

### Decisions

- The names are the mark, as the plan said (areas, floors and zones have no id the owner controls). Home Assistant slugs the name into the id, so the ids also start with the prefix.
- The numbers take wide types (`float | bool | str`, `bool | int | str`) so the MCP layer cannot turn `true` into 1 or `"yes"` into a boolean before the plugin's own check sees it (the same slip as in 0.11.0, found again by a test).
- `_label_name` became `_prefixed_name(name, what)`, with the label messages unchanged.

### Verified

27 tests in `tests/test_homeassistant_structure.py`; 17 mutation checks (4 found gaps first: a name that was refused only for being short, and three missing duplicate and type cases; all now caught).

### Not verified

On the real Home Assistant (checklist 10n): the area, floor and zone registry commands (`config/area_registry/*`, `config/floor_registry/*`, `zone/*`) and the shape of the replies.

## 2026-12-13: homeassistant 0.13.0 (dev: zones, energy, Assist, find_references, fire_event, reload_integration)

Second release of the second breadth plan (design 9g), on `dev`.

### Added

- Read: `list_zones` (name, radius, people; positions never shown), `get_energy_prefs`, `list_assist_pipelines`, and `find_references` (which automations, scripts and scenes name a visible entity; up to 60 are looked at).
- `fire_event` (write): one event whose type starts with the owner's prefix, with up to 10 flat fields (no entity ids, no templates, no nesting). Home Assistant's own events cannot be imitated.
- `reload_integration` (admin): reloads one existing, enabled integration entry by the id `list_integrations` now shows. It cannot add, remove, enable or reconfigure.

### Decisions

- `get_energy_prefs` and the Assist engines are withheld or blanked when they name an entity the policy hides. `find_references` answers for a hidden entity exactly as for a missing one, and never scans automations, scripts or scenes the policy hides.
- `fire_event` is admin-flagged on the REST side (a non-administrator gets the administrator message, not a token refusal), and uses a write slot, so it counts against `max_writes_per_minute`.

### Verified

23 tests in `tests/test_homeassistant_breadth2.py`; 14 mutation checks (one survived, the administrator message on a refused reload; a test now asserts it).

### Not verified

On the real Home Assistant (checklist 10m): the `energy/get_prefs`, `assist_pipeline/pipeline/list` and config entry reload shapes, and that `fire_event` really needs an administrator there.

## 2026-12-13: homeassistant 0.12.0 (dev: delete_helper, and eight kinds of helper)

First release of the second breadth plan (design 9g), on the `dev` branch. Alex asked for `delete_helper` after the live test left a helper behind and Alexa kept adding and removing the test entities.

### Added

- `delete_helper` (admin): deletes a helper only if its id starts with the owner's prefix AND it is in the owner's helpers category (so a helper the owner made by hand is never deletable, even one named like Claude's). The helper must be visible, must be one Home Assistant stores itself (a YAML helper has no item to delete, so it is refused), and every refusal gives one answer.
- `create_helper` takes `kind`: `input_boolean` (default, as before), `input_number`, `input_text`, `input_select`, `input_datetime`, `input_button`, `counter`, `timer`, with an `options` object checked field by field in the new `helpers.py` (ranges, number of steps, choices, durations; no templates; an unknown option is refused by name).

### Decisions

- The helper's item id is read from the entity registry (`unique_id`) and must appear in the helper list of its kind before the delete command is sent. Nothing is deleted by guessing an id.
- `initial` still means "starts on" and is only for `input_boolean`; other kinds put their initial value in `options`.
- The fake Home Assistant now handles create, list and delete for all eight kinds.

### Verified

41 tests in `tests/test_homeassistant_helper_kinds.py` (plus the older helper tests unchanged); 19 mutation checks, 2 found gaps that new tests now cover (no category setting; a prefixed entity of a non-helper domain).

### Not verified

On the real Home Assistant: the create and delete commands for the seven new kinds (only `input_boolean` has been run live), and the `unique_id` of a helper's registry entry matching its item id.

## 2026-12-01: homeassistant 0.11.2 (create_backup: current Home Assistant needs the backup locations)

First live run of the write and admin tools (plugin 0.11.1, Home Assistant 2026.11.3). Everything worked except `create_backup`, which Home Assistant rejected: since 2025 `backup/generate` needs `agent_ids`, the list of backup locations.

### Fixed

`create_backup` now reads the locations Home Assistant's own automatic backups use (`backup/config/info`) and sends them; if that cannot be read it uses `backup.local`. The fake now rejects a generate call without locations, as Home Assistant does.

### Verified live (0.11.1)

- Refused with nothing changed: a script id without the prefix; a service not on `allowed_services`; a lock; a template in data; `bulk_control` with one entity off the write list (nothing done); `reload` with `restart`; `restart_home_assistant` without `confirm`; `delete_label` for `eufy`; `delete_script` without the prefix.
- Worked: `create_helper` (`input_boolean.claude_test_flag`, in the Claude category), `save_script`, `get_script_definition` (Home Assistant's stored format), `run_script` (the helper went on, then off after the 3 second delay), `save_scene` and `activate_scene` using only `allow_own_helpers` (no list entries), `bulk_control` with three calls (before and after shown), `save_label`, `list_labels`, `reload` (script), `delete_script`, `delete_scene`, `delete_label`.
- The rate limit (10 a minute) stopped the next calls and let them through a minute later.

### Verified

3 mutation checks on the new code, all caught; the admin tests pass (20).

### Not verified

`create_backup` itself on the real Home Assistant (this fix); `install_update` (no update was offered); `restart_home_assistant` with `confirm` (not run on purpose); run-time re-checking of a saved script after the owner narrows a list (needs a settings change); non-administrator refusals. `input_boolean.claude_test_flag` was left behind: there is no tool to delete a helper, so the owner removes it in Settings, Devices and services, Helpers.

## 2026-12-01: homeassistant 0.11.1 (first live run of the breadth tools: four fixes)

A read-only run of checklist 10i against the real Home Assistant (2026.11.3, plugin 0.11.0) worked for overview, floors, labels, devices, helpers, todo, dashboards, blueprints, updates, traces (list and steps), statistics, system health, integrations, error log and config check; `render_template` was refused as designed. It showed four things the fake had not:

- **Logbook entries looked blank.** Home Assistant gives a plain state change a `state`, not a `message`. The tool now shows `message`, else `state`.
- **Backup sizes showed `?`.** Newer Home Assistant gives the size per backup location (`agents`). The largest of those, or the old `size`, is shown.
- **Label counts ignored devices.** A label on seven devices showed "0 visible entities". `list_labels` now says "N visible entities, N devices, N areas"; a device counts only through a visible entity.
- **An entity id in `allowed_services`** (here `input_boolean.claude_doorbell_chime`, which looks like a service) was shown as "not offered by Home Assistant" with no explanation. `list_services` and `status` now warn that it allows nothing and belongs in `write_entity_allowlist`.
- A script that is shown but whose definition contains templates now says so, instead of the generic "No definition available". It is only said for a visible script, so it reveals nothing about hidden entities; a script naming a hidden entity still gets the generic answer.

### Verified

5 tests in `tests/test_homeassistant_livefixes.py`; 10 mutation checks, all caught.

### Not verified

The write and admin tools (checklists 10j and 10k) have not been run live. `get_calendar_events` and `get_script_definition` for the AdGuard script were not confirmed on the real home (the calendar id used did not exist; the script's content is unknown, most likely templates).

## 2026-12-01: homeassistant 0.11.0 (breadth, part 3: administrator tools)

Design section 9f. Nine tools, all tier admin: off until the owner ticks each by name, and each needs the token's user to be an administrator.

### Added

`get_system_health`, `list_integrations`, `get_error_log`, `check_config`, `reload` (a fixed list: automation, script, scene, input_boolean, core_config), `list_backups`, `create_backup`, `install_update` and `restart_home_assistant`.

### Decisions

- No tool takes a free-form service, path or command. `reload` looks its argument up in a fixed table.
- `install_update` needs the same two lists as any write (`update.install` in `allowed_services`, the entity on `write_entity_allowlist`), a visible entity, and an update actually offered. A backup is taken first unless the caller says otherwise.
- `restart_home_assistant` needs `confirm: true` and runs Home Assistant's own configuration check first, refusing if it fails. The parameter's type is wider than a boolean on purpose: the MCP layer would otherwise turn `"yes"` or `1` into `true` and the confirmation would mean nothing (found by a test). `install_update`'s `backup` has the same type for the same reason.
- `get_error_log` drops any line that names an entity the policy hides and blanks anything that looks like a bearer token, `api_key=`, `token=` or password. `get_system_health` withholds a failure reason that names a hidden entity.
- Administrator refusals (a REST service or a WebSocket command) pause only admin calls for 60 seconds; reads keep working. `call_service` in the client gained an `admin` flag for this.
- Restoring and deleting backups, files, YAML, add-ons and integration changes are not offered (design 9f, "Not offered").

### Verified

19 tests in `tests/test_homeassistant_admin.py`; 17 mutation checks (two survivors found and covered by a new test: the administrator flag on restart and on backup creation).

### Not verified

On the real Home Assistant (checklist 10k): the `config_entries/get`, `backup/info` and `backup/generate` command shapes, and the config check endpoint.

## 2026-12-01: homeassistant 0.10.0 (breadth, part 2: scripts, scenes, labels and bulk_control)

Design section 9f. All new tools are off until the owner ticks them by name.

### Added

- `save_script` and `run_script` (write), `delete_script` (admin). `save_scene` and `activate_scene` (write), `delete_scene` (admin). Ids start with `claude_prefix`; nothing without the prefix can be saved over, run or deleted.
- `bulk_control` (write): up to 10 calls like `call_service`; every call is checked before the first is made, the rate limit counts all of them first, and a failure part-way says which ran.
- `save_label` (write) and `delete_label` (admin): label names must start with the prefix. A label is created empty: putting things in labels is not offered.

### Decisions

- A script or scene is checked when saved and again when run or activated, against the settings in force then. Narrowing a list after saving also narrows what an old script can do, and a script edited by hand to hold a step this connector does not write refuses to run.
- A scene may set an entity only to on or off (with a few attributes: brightness, colour temperature, rgb colour, temperature). Activating a scene calls `domain.turn_on` or `domain.turn_off`, so the entity must be on the write list and that service in `allowed_services`, exactly as for an action.
- `run_script` and `activate_scene` are their own tools, so ticking them is the permission to run; they need no `allowed_services` entry of their own because they only ever run what passed the checks above.
- `call_service`'s checks moved into `_prepare_call` so `bulk_control` uses the very same rules. All earlier tests pass unchanged.

### Verified

35 tests in `tests/test_homeassistant_breadth_writes.py`; 16 mutation checks (one survived, a test that used a name that was refused for another reason; fixed and now caught).

### Not verified

On the real Home Assistant (checklist 10j): that the script and scene config API accept what is saved, that a saved scene's entity appears with the `id` attribute the plugin looks for, and the label registry commands.

## 2026-12-01: homeassistant 0.9.0 (breadth, part 1: read tools for the rest of the home)

Alex asked for the plugin to cover as much of Home Assistant as other full-featured connectors do. Plan and rules: design section 9f (tools added in three releases, what is deliberately not offered and why).

### Added (all read tier, all behind the visibility policy)

`get_overview`, `list_floors`, `list_labels`, `list_devices`, `get_device`, `list_helpers`, `list_todo_items`, `get_calendar_events`, `get_statistics`, `get_automation_traces`,
`get_script_definition`, `list_dashboards`, `get_dashboard`, `list_blueprints`, `render_template`, `list_updates`. Todo items and calendar events are changed with `call_service`.

### Decisions

- A device, label or area is named only through a visible entity: a device with no visible entity is "No such device." Counts never include hidden entities.
- Traces, dashboards and scripts are withheld whole when they name an entity the policy hides (the same test as the definition tools, using every domain Home Assistant has, so a hidden domain's ids are still recognised).
- `render_template` refuses unless `entity_allowlist`, `entity_denylist` and `domain_denylist` are all empty, because a template can read what they hide. The default `domain_denylist` is not empty, so it is off until the owner clears it.
- Trace commands need an administrator; a refusal pauses admin calls for 60 seconds, as for the definition tools.

### Changed

New `reads.py` (a mixin), a generic WebSocket runner and config-item REST calls in `client.py`, floors, labels and device data in the registry (two more optional registry commands), fake Home Assistant with data-driven WebSocket handlers, calendar, script and scene config routes. Version 0.9.0.

### Verified

17 tests in `tests/test_homeassistant_breadth_reads.py`; 15 mutation checks (one survivor, a redundant layer: a hidden automation's id is read from its visible state only, so removing the visibility test changes nothing). The base suite still passes.

### Not verified

On the real Home Assistant (checklist 10i): the exact shapes of the trace, statistics, dashboard, todo and blueprint replies were written from Home Assistant's documented commands and are not yet seen live.
## 2026-12-01: dockhand 0.1.2 (retest of 0.1.1: the profile fix failed live)

Retest through the connector on 0.1.1. `get_server_info` showed 0.1.1, but `self_check` reported the token as refused and `validate_config` failed. Cause, confirmed one call at a time: `GET /api/profile` answers an API token with 401 on Dockhand 1.0.60
(the API document lists bearerAuth for it; it behaves as a browser-session endpoint), while `/api/environments` with the same token works. Worse, the plugin treated that one 401 as a bad token and paused every call for 60 seconds, so one
unlucky endpoint made the whole connector look broken. My 0.1.1 test fake had profile accept tokens, so the tests passed.

Also checked in the same retest (on 0.1.1), all against Dockhand 1.0.60 and the PiZero environment: reads of registries, notifications, git repositories and stacks, users, general settings, licence, template sources, activity stats, dashboard stats,
pending updates and auto-update settings all worked, and a container download came back as a tar in `binary` form with the right content (a file written inside the container). Seen and not plugin faults: `create_container` answers 500 `Failed to create container`
when the image is not on the host yet (Dockhand says it pulls first; pulling with `pull_image` and retrying works); `list_backup_destinations` and `list_backup_configs` answer 404 on this Dockhand (the backup routes are in the API document it was built from;
unconfirmed whether this install has them off); `list_schedules` returns about 65 KB, more than some clients will show. `check_api_drift` still needs `FEAT_API_DOCS=true`. Still not run live: prune, load and export of images, volume export, the event-stream parser,
vulnerability scans, git deploys, notifications, backups, users and roles changes.

Fixed in 0.1.2:
- One 401 no longer pauses anything: the call fails with a message saying the endpoint may need a browser session; a second refusal in a row pauses for 60 seconds (Dockhand rate limits failed sign-ins), and any success clears the count.
- `self_check` and `validate_config` prove sign-in with a call that needs it (`/api/environments`) and never call the profile endpoint. With an API token the user is reported as unknown, with a note (Dockhand does not tell a token whose it is);
  with a username and password the user comes from the login. The fake's profile endpoint now refuses tokens like the real one.
- `remove_image` has the same image-id-not-name behaviour as `tag_image` (found while cleaning up); its argument text is corrected the same way.
- Tests: a single refused endpoint leaves other calls working, two in a row pause, the pause test, self_check and validate_config in token, login, wrong-token and auth-off cases. Mutation check: pausing on the first 401 fails two tests.

## 2026-12-01: dockhand 0.1.1 (first live test: PiZero, Dockhand 1.0.60)

Live test through the connector, on the PiZero environment (Podman, via a Hawser agent) only, with throwaway `mcptest-` resources that were all removed afterwards. Passed: reads (environments, host, containers, stacks, images,
networks, volumes, logs, stats, sizes, image history, a stack's compose and env), image pull, network and volume create and remove, container create, start, stop, restart, pause, unpause, rename, delete, one-shot exec (stdout,
stderr, exit code), file upload (multipart), file write and read, process list, stack validate, create, stop, start, restart, forced redeploy, env update, delete, batch stop, tag create and delete, tag an image, remove an image, and
error replies (a 404 with Dockhand's message labelled untrusted; a missing `env` refused before any request). Stack and image operations returned their final result directly, not a job id.

Found and fixed in 0.1.1:
- `self_check` and `validate_config` said `authenticated: false` and showed no user although every call worked. Dockhand's public `/api/auth/session` only recognises browser sessions, never a Bearer token. 0.1.1 switched both to `/api/profile`,
  which the API document says honours a token. **That was wrong on the real server (found by the retest below): see 0.1.2.**
- `tag_image` took an image name according to Dockhand's description, but Dockhand answers 400 `Invalid image ID` to a name. The tool's argument text now says an image id is needed (`ARG_DESC_OVERRIDES` in the generator, for corrections found by use).

Not run live: prune (it would have removed an untagged image on that host), users, roles, authentication and settings tools, backups, git stacks, registries, notifications, schedules, vulnerability scans, binary exports and downloads,
`load_image`, and `check_api_drift` (Dockhand's API document is off without `FEAT_API_DOCS=true`; Dockhand was 1.0.60, the plugin is built from 1.0.59). The event-stream parser was not exercised: the stack and pull calls returned plain results.

## 2026-11-28: dockhand 0.1.0 (first build)

DESIGN-dockhand.md. Verified on this date: the Dockhand manual (https://dockhand.pro/manual/, one page: API reference, authentication, the synchronous `Accept: application/json` mode, `/api/docs`
behind `FEAT_API_DOCS`) and the reference data (pinned OpenAPI document, API 1.0.59; a table of 393 tool-to-endpoint entries; the read/write sets; the list of omitted operations).
The plugin is 393 tools generated from that data by `tools/gen_dockhand_ops.py` into `operations.json` (read 151, write 139, admin 103) plus six helpers, built into one class at setup.
Tests (`tests/test_dockhand.py`, a fake Dockhand over real HTTP): 22; they cover the tier counts and that no DELETE or exec tool is readable, only read tools served by default, all 399 tools enabled with
schemas, token and session auth with renewal, a refused credential pausing calls, environment default and allow list (query and body), path escapes checked on the wire, synchronous jobs, event streams, tar and
multipart uploads, binary replies and the size limits, cleaned error text, and the helpers. Mutation checks: quoting `/` in a path segment and switching the environment allow list off each made tests fail.

### Decisions

- Generate the tools from the pinned spec rather than write 393 wrappers; the generator is a script run by a person and `operations.json` is committed and reviewed.
- Argument names follow the Dockhand API.
- `check_api_drift` asks the configured Dockhand for `/api/docs`; the plugin makes no request to anywhere else.
- The 30 operations left out (self-update, browser login flows, event streams, binary icon upload, Hawser connect) are listed in the design, section 9.

### Unverified

Everything against a real Dockhand (design, section 11): the synchronous header on every endpoint, event-stream shapes, Enterprise edition behaviour, Hawser environments, and how a client copes with 399 tool schemas.

## 2026-11-16: swarmui 0.1.5 (the image message: accept more shapes, log the names of the others)

DESIGN-swarmui.md section 15.2. The owner's SwarmUI log showed the generation finishing normally while the plugin reported `lost`, also with a warm model inside the wait, so the stream ended after the image and the plugin did not recognise the image message.
`generate_ws` now takes `{"image": {"image": path}}` (documented), `{"image": path}` and `{"images": [path or {"image": path}]}`, and the end-of-stream log line lists the other message names with their kinds, never values. Tests: three shapes (parametrised), one unknown
shape (lost, names logged, no value in the log), the earlier log assertions extended; the fake sends each shape. Mutation checks, each made tests fail on the intended assertions: documented shape only, no `images` list, values logged. **Not verified live:** which shape SwarmUI 0.9.8.4
sends; 0.1.5 itself. CI for this commit not yet seen.

## 2026-11-16: swarmui 0.1.4 (second live run: history ordering without SwarmUI's folder list; close code logged)

DESIGN-swarmui.md section 15.1. `list_images` with no folder reads the dated folders under `raw` named from the UTC clock (tomorrow to six days back; a missing folder, whether SwarmUI answers an error or an empty list, is skipped;
the root listing is the fallback) and sorts those files by name, newest first, itself, because SwarmUI's sort was not honoured even inside one folder. The generation WebSocket log line now includes the close code (number only; the close reason
is SwarmUI's text and is not logged). Tests: one rewritten and one extended; the fake now names its history folders from the clock, can answer an error for a missing folder, can ignore the sort, and can close with a chosen code and reason.
Mutation checks, each made a test fail on the intended assertion: no name sort, dated folders not tried, a missing folder raising, today-only, and the close reason logged. **Not verified live:** 0.1.4; why the stream closes before the image message
(the close code will show it); the quiet-connection hypothesis. No ping or recovery change was made because neither can be tested here. CI for this commit not yet seen.

## 2026-11-16: swarmui 0.1.3 (history: right links, newest images, display of zero values)

From the same live runs (DESIGN-swarmui.md section 15, findings 2 to 4). `list_images` builds links as `View/<user>/<folder>/<file>` (a folder listing's paths are relative to that folder; the working
form was confirmed by the owner opening `View/local/Wall/...`), and with no folder it reads the newest dated folders under `raw` (up to 7, names sorted in reverse) instead of the root listing, falling back to the
root when `raw` has no folders. A LoRA or model SwarmUI reports as 0x0 shows `-`; text and model parameters show `-` for min and max. The fake's history is now a real-shaped tree (paths relative to the listed folder,
a `folders` field, date sorting inside each folder only). Tests: two new in `tests/test_swarmui.py`, one updated. Mutation checks, each made a test fail: link without the user, dated folders ignored, folder dropped from the path,
zero sizes shown, zero limits shown. **Not verified live:** that `ListImages` with `depth` 0 on `raw` returns the date folders in `folders` (the documentation says it has that field; the reply's exact shape is assumed to
be plain folder names), and the new ordering against the owner's real history. If the folder names come back differently, `list_images` falls back to the root listing, which still works but is not newest-first.
CI for this commit not yet seen.

## 2026-11-16: swarmui 0.1.2 (first live runs: a finished generation was reported as failed)

Live runs on the owner's SwarmUI 0.9.8.4 are recorded in DESIGN-swarmui.md section 15 (what ran, what was found, what was not run). Fix in this version: a WebSocket
frame that is not JSON text (or text that is not valid JSON) is skipped and no longer ends the stream, and a stream that ends with no image and no error is the new job
state `lost` ("the connection closed before an image was reported ... look in list_images"), not `failed`. The end of every stream is logged by exception name and counts only.
A lost job does not hold a concurrency slot and nothing is ever started a second time. The HTTP route still reports `failed` for an empty reply.
Tests: two new in `tests/test_swarmui_generate.py` (the fake gained `ws_odd_frames` and `ws_drop_before_image`). Mutation checks, each made a test fail on the intended assertion:
non-JSON frames ending the stream again; `lost` reported as `failed`. **Not verified:** that a binary or non-JSON frame is what ended the owner's stream (the host log had no
websocket failure line, which fits a quiet end; the new log line will show the exact reason next time), and the fix against the real SwarmUI. History links and ordering are
the next version. CI for this commit not yet seen.

## 2026-11-11: homeassistant 0.8.0 (allow_own_helpers: use what Claude creates without list entries)

Alex asked whether Claude can use what it creates without adding it to the lists, or whether the lists could take wildcards.

### Decision

- `write_entity_allowlist` **already** takes globs: `input_boolean.claude_*` covers every helper Claude will create. Pinned by a test; the setting text now says so.
- `allowed_services` stays **exact pairs**, deliberately: a wildcard would also allow services nobody reviewed (including ones a later update adds), and `script.*`, `scene.*` or `homeassistant.*` would hand over arbitrary actions. Wildcard entries are still refused at load, naming the setting (tested).
- New opt-in `allow_own_helpers` (default off): one fixed rule. `input_boolean.turn_on`, `turn_off` and `toggle` are allowed on entities starting `input_boolean.` + `claude_prefix`, for `call_service` and for the actions of `save_automation`, with no list entries. Nothing else changes: the entity must exist and be visible, a denied `input_boolean` domain switches the rule off, data checks, the one-entity rule and the rate limit apply, other services or other entities still need the lists, and the owner's lists are added to the rule not replaced by it. It does not let Claude run or enable the automations it saves (still the category, design 9b). Design section 9e, checklist 10h.

### Changed

`allow_own_helpers` setting; fixed constants and `is_own_helper` in `policy.py`; the check in `call_service`, in the automation builder's `Context`, in `list_services`, `status` and the `create_helper` result; setting texts. Version 0.8.0.

### Verified

10 tests in `tests/test_homeassistant_own_helpers.py` (the fake gained `input_boolean` services): off by default changes nothing; on, a helper is switched on, toggled and off with no lists, and a saved automation can use it (still saved disabled); it reaches nothing else (a helper without the prefix, another prefix, `reload`, `set_value`, other domains, data targets, a multi-entity action); the prefix setting is the namespace; the read policy still hides helpers and a denied domain turns the rule off; the owner's lists work alongside and the implied services do not leak to listed entities; the rate limit applies; `create_helper` says whether the helper is usable at once; wildcards: the entity list takes globs, the service list refuses them. Fourteen mutation checks each made a test fail (setting ignored; denied domain ignored; prefix ignored; domain ignored, caught by a unit test added after the first run; a fourth service; implied services leaking; call_service or the automation builder ignoring the rule; the rule applying to any entity in automations; the builder given no services; status, `list_services` and `create_helper` text removed). One survivor by design: removing the visibility check inside `_own_entity`, because every caller only sees entities the read policy already allowed (two layers).

### Not verified

On the real Home Assistant (checklist 10h). That the helper's wiring (Alexa routine, Apple Home automation) works is outside the plugin.

## 2026-11-11: homeassistant 0.7.0 (create_helper creates the helpers category if it is missing)

Alex, after the 0.6.0 refusal ("no helper category"): the plugin should create the category itself.

### Decision and safety

Done for the helpers scope only, inside `create_helper`, because the name is the owner's `claude_category` setting (never an argument), an empty helpers category grants nothing (the plugin only uses it for placement), it is one registry entry the owner can delete, it is administrator-only like the helper creation, and every other check has already passed. **Not** done for the automation scope: membership of an automation category is a permission (design 9b), so the owner makes it and fills it. Verified in Core `components/config/category_registry.py` (read 11 Nov): `config/category_registry/create` takes `scope` and `name`, is administrator-only, and returns the new `category_id`.

### Changed

`create_helper` lists the helpers categories; if none has the configured name (case-insensitive) it creates one (scope `helpers`, that name, no icon) in the same WebSocket session before creating the helper, and the result says it did. If Home Assistant will not list categories, nothing is guessed or created. If creating the category fails or the token's user is not an administrator, nothing else is created (the latter shares the 60 second pause). The `status` line now says create_helper will make a missing helpers category. Design 9d control 3, 5b and checklist 10g updated. Version 0.7.0.

### Verified

Tests (fake Home Assistant extended with `config/category_registry/create`): a missing category is created first with the configured name in the helpers scope only, once, before the helper, and the helper lands in it; an existing one, in any case, is not created again; the setting still required; nothing is created if any earlier check fails (bad id, existing entity, policy-hidden id) even with the category missing; a refused category stops everything and Home Assistant's text is not repeated; unlistable categories are not guessed at; a non-administrator is refused and paused with no category made. Eight mutation checks each made a test fail: category created in the automation scope; created even when it exists; never created; created under another name; a failed creation not stopping the helper; the administrator refusal not mapped (found by the mutation run, test added); creation not reported; unlistable categories guessed at.

### Not verified

On the real Home Assistant: `config/category_registry/create` for the helpers scope and the reply shape; behaviour on a duplicate name raced by the owner (Home Assistant answers `invalid_info`, shown as the refusal above).

## 2026-11-11: homeassistant 0.6.1 (status shows whether the category exists for automations and for helpers)

Another session, asked to save the doorbell chime, found `input_boolean.doorbell_chime` missing and called `create_helper` (plugin 0.6.0), which refused: "No helper category with the name in the claude_category setting exists in Home Assistant, so nothing was created". It then stopped and asked the owner.

### Diagnosis

- The refusal is correct behaviour: the category list for the helpers scope came back fine (otherwise the message would have been "would not list its helper categories") and held no category with that name. Nothing was created.
- Live on 11 Nov (read tools only): plugin 0.6.0, `claude_category` is `Claude`, no old-settings line (the migration and the Save worked), `list_automations` for that category returns 0. So the settings are right; what is missing is a category named Claude **in the helpers scope**. Categories belong to one scope, so a Claude category made for automations does not satisfy it. The connector could not show this: neither the other session nor I could see which categories exist, and the 0.6.0 error did not say that the two scopes are separate.
- Not a defect in the lookup (case-insensitive, scope `"helpers"` confirmed from the frontend source). Not confirmed on the real home which of the two categories exists; the owner can see it on the Helpers page.

### Changed

- `status` adds, when `claude_category` is set, one line: whether a category of that name exists for automations (and how many automations are in it) and for helpers, or that it could not be checked (Home Assistant would not list categories). It names no other category. The registry fetch lists the helpers scope as well (one more optional WebSocket command in the existing read-only session).
- The `create_helper` refusal now says categories belong to one place, names the Helpers page and the Categories filter, says a same-named automations category does not count, and points at `status`.
- Checklist 10g: step 1 checks the new status line first; the set-up says where the category is made. Version 0.6.1.

### Verified

2 new tests in `tests/test_homeassistant_unified.py` (both exist; helpers category missing, which is the reported case; neither exists; categories unavailable reported as unknown, not missing; no line when no category is set; an empty category reported as such). Six mutation checks each made a test fail: helper categories not fetched; unknown reported as missing (helpers and automations); status line removed; the error not naming the Helpers page; other categories' names listed.

### Not verified

On the real Home Assistant: the new status line (needs 0.6.1 on the host); that its WebSocket answers the helpers-scope list as the frontend source implies. Not done: creating the helper. The two names are the owner's choice: the plugin can only make `input_boolean.claude_<name>` (the prefix is the fence), while the owner's write list names `input_boolean.doorbell_chime`.
## 2026-11-11: email notification tests made deterministic (no plugin change, still 0.3.0)

Two flaky tests: CI run 45 (commit afb0d05) failed `test_first_check_only_sets_a_baseline_then_new_mail_is_reported_once` (first event had count 1, INBOX [3] only, expected count 2 with Projects/work [11]); a local full run failed `test_only_two_hundred_ids_wait_and_the_oldest_go_first` (passes alone).

### Cause

The test helper `watched()` waited for `poller.ticks >= 1`. `Poller.tick` increments `ticks` as its first step, before the IMAP poll, so the helper returned while the baseline check was still running in the background task. The test then added mail, and a folder the baseline had not yet opened took the new message into its baseline (never reported); the test's own `tick()` call also queued behind the baseline on the lock. Under load the window is wide; alone it is rarely hit. Not a plugin defect: `ticks` is documented as checks started ("N checks so far" in `mailbox_status`), and each tick runs under a lock, one at a time.

### Changed

- `tests/test_email_notify.py`, `watched()`: after the first tick has started, take the poller's lock (held for the whole check), then assert the baseline is complete (`ticks == 1`, `last_result` set, `state` filled). It waits on the condition, not on time; the only timeout is a 30 s guard. No assertion in any test was changed or loosened.
- No plugin change, so `plugins/email/plugin.toml` stays at 0.3.0.

### Verified

Before: with 8 busy CPU loops running, the baseline test failed in 1 of 30 runs of the two tests. After: the whole file (25 tests) passed 30 of 30 runs under the same load, and the full suite (`python -m pytest -q`, 4 busy loops running) passed: 477 passed, 11 skipped, 4 min.

### Not verified

CI on GitHub after the push (see the session report). The second failure was not reproduced before the change (it shares the cause: it also starts from `watched()`); it did not fail in the 30 loaded runs after.

## 2026-11-11: homeassistant 0.6.0 (one prefix and one category for everything Claude works in)

Alex asked to unify the categories Claude works in into one field and one prefix, reused in all areas. Design section 5b; 0.6.0 is a settings change, no new tool.

### Changed

- `claude_prefix` (default `claude_`) replaces `automation_id_prefix` and `helper_id_prefix`: the prefix of automation config ids Claude may create, change or delete, and of the helpers `create_helper` makes. One rule, the stricter helper rule (single underscores).
- `claude_category` (default empty) replaces `automation_categories` (a list) and `helper_category`: one category name, looked up in the automation scope for `list_automations`, `trigger_automation` and `set_automation_enabled`, and in the helpers scope for `create_helper`. The owner creates a category with that name in each scope they use; the plugin never creates categories. A list of several categories is no longer supported.
- Migration so an update changes nothing silently: the host ignores stored settings a plugin no longer defines, so Alex's stored `automation_categories = claude` would have stopped applying without a word. A pre-validator copies an old value into an empty new setting when the old ones agree (case-insensitively); if they disagree the load is refused and the message names `claude_prefix` or `claude_category` (no values). The new value always wins. The model keeps the old keys (`extra="allow"`), so `status` lists them by name and asks the owner to open the plugin page and Save, which drops them.
- Not done on purpose: `save_automation` does not put the automation in the category, because that would make every Claude-written automation immediately triggerable and enable-able and remove the "starts disabled" safeguard. A separate decision for the owner.
- Messages and docs now say `claude_prefix` and `claude_category`; design settings table, 9b, 9c, 9d, checklists 10c, 10d, 10f, 10g updated. Version 0.6.0.

### Verified by tests

9 new tests in `tests/test_homeassistant_unified.py` (real host manager, fake Home Assistant): one category and one prefix drive automations and helpers alike (one running plugin, custom prefix and category); an empty category disables category control and helper creation; old stored settings keep working and `status` names them without values; a new value wins over an old one; disagreeing old settings refuse to load and name the new setting without values; agreeing old settings in different case are accepted; the settings form has only the two new fields. The settings in the older tests were renamed. Eleven mutation checks each made a test fail: helpers or automations ignoring the shared prefix; the automation fence or the helper category ignoring the shared category; the old prefix or category not migrated; either disagreement not refused; the new value not winning; the warning removed; the old keys dropped.

### Not verified

On the real host: that Alex's stored settings load and migrate (his stored `automation_categories` is the only old value I know of) and that the form shows `claude_category` as a text field. Read in the host code (0.3.0, not run live): the admin form is built from the model's declared fields only (`forms.describe`/`parse`), and `ConfigStore.save` replaces the stored values wholesale, so the first Save on the plugin page drops the old keys; a refused Save shows "Not saved: ... still running with its previous settings". Also seen once: `tests/test_email_notify.py::test_only_two_hundred_ids_wait_and_the_oldest_go_first` (another session's) failed in a full run and passes alone, with and without this change; it looks load-sensitive and was not investigated.

## 2026-11-11: homeassistant 0.5.0 (create_helper: input_boolean, with a prefix, in a category)

Alex asked for helper creation "with prefix and in a category". Design first: section 9d (promoted from the earlier proposal), settings `helper_id_prefix` (default `claude_`) and `helper_category` (empty means the tool refuses), checklist 10g.

### Verified (Core and frontend source, read 11 Nov 2026)

`input_boolean/create` is a WebSocket command, administrator-only, fields `name` (required), `initial`, `icon`; the id is the slug of the name with `_2` on a clash; `config/entity_registry/update` takes `categories` as a scope-to-id map and is administrator-only; the helper category scope is `"helpers"` (frontend helpers page). Live on 11 Nov: `input_boolean` has three entities and no `doorbell_chime`; `event.doorbell_doorbell` has state `unknown`; 0.4.4's new `status` write note correctly said no visible entity matched the write pattern.

### Built

- `create_helper(helper_id, initial=False)`, tier write, `input_boolean` only. Checks before anything is sent: category setting set; id well formed (single underscores, up to 40); the new id passes the read policy (the rule is named); no entity with that id exists, hidden or not (one answer); the category exists (checked in the same WebSocket session, before the create); the shared write rate limit. Then one session: authenticate, list helper categories, create, wait up to 3 seconds for the registry entry, assign the category. Never retried. The result says plainly if the helper exists but is not in the category, or if Home Assistant chose a different id, and whether the helper matches `write_entity_allowlist`: creating a helper never makes it changeable.
- Client: `create_helper` (the plugin's first WebSocket write), `_helper_refused` (shares the 60 second admin pause), caches dropped afterwards. Fake Home Assistant: `input_boolean/create`, entity registry get and update, helper categories, switches for a slow registry, a failing update, a create error, a forced suffix.
- 0.5.0 in `plugin.toml`; README and PLUGINS entries; `status` line for helpers.

### Verified by tests

28 tests in `tests/test_homeassistant_helpers.py` (real host manager and MCP client, fake Home Assistant over HTTP and WebSocket): off until ticked by name; the full create (prefixed name, category map `{"helpers": id}`, exactly two WebSocket writes, no existing entity changed, new helper visible at once); 13 malformed ids refused with no connection made; missing and non-existent category create nothing; existing and hidden ids; policy-hidden ids not created, rule named; non-administrator refused then paused with no second attempt; slow registry waited for, missing entry reported; refused category assignment and a different id reported; create rejected without repeating Home Assistant's text; shared rate limit; token never in output, log or audit; config rules. Mutation checks, each made a test fail: prefix not applied; category existence not enforced; policy check, collision check, rate limit, admin pause removed; wrong category scope; assignment failure reported as success; empty-category check removed (found by a mutation and the test tightened); id regex loosened; id mismatch not reported; caches kept; registry wait removed; refusal code not mapped.

### Not verified

Everything on the real Home Assistant (checklist 10g). Specifically: that `config/entity_registry/get` finds the entity within 3 seconds; the exact error code a non-administrator gets over the WebSocket (the plugin treats a refusal of the create command as the administrator case); how python-slugify treats ids with several underscores (the plugin only allows single underscores and checks the id it gets back). No update or delete tool: the owner removes helpers in Home Assistant.

## 2026-11-11: homeassistant 0.4.4 (doorbell chime report: allow lists explained, definition messages name the rule)

Owner report: `save_automation` for `claude_doorbell_chime` (trigger `event.doorbell_doorbell`, actions on `input_boolean.doorbell_chime`) failed twice. First with the `allowed_services` message (correct: nothing was allowed yet). Then, after the two input_boolean services were allowed, with "The entity event.doorbell_doorbell in a state trigger does not exist or is not available", while `status` showed `1 allow pattern(s)` and `Visible entities: 0`.

### Diagnosis (live `status` on 11 Nov, plus the code)

- Not a plugin defect in the trigger check. `entity_allowlist` is the READ filter: once it holds any pattern, everything not matching it is hidden, including the trigger entity. One pattern that matches nothing gives 0 visible entities. The pattern text cannot be read through the connector; the likely cause is the helper going into the read list to make it writable. `get_entity` for both entities answers `No such entity.`, so from outside the plugin it cannot be told whether they exist.
- The event entity trigger itself was accepted in the first attempt (the service check came after it), and the new test saves the whole chime. `write_entity_allowlist` was also empty, so the next failure would have been the write list.
- Read in Core on 11 Nov: an event entity's state is the timestamp of its last event, `None` before the first, never `on`/`off` (`components/event/entity.py`); a state trigger with only `entity_id` fires on every state change, attribute-only changes included (`components/homeassistant/triggers/state.py`). So the trigger must have no `to`.

### Changed

- `status`: says which setting is the read filter and which the write filter, warns when the allow list matches no entity, and reports how many visible entities match the write patterns (and warns when it is none).
- Setting descriptions for `entity_allowlist` and `write_entity_allowlist` rewritten (the plugin form shows them).
- `save_automation` messages name the rule that hides an entity (denied domain, deny pattern, outside the allow list) or say it does not exist. The rule depends on the id and the settings only, so a hidden entity and a made-up id behind the same rule get the same message (tested). This softens "indistinguishable from missing" for this tool only, at the owner's request; the other tools are unchanged. Design 9c control 9 records the trade-off and the one-line revert.
- Tool text for `save_automation` says to use a state trigger with no `to` for an event entity.
- Design: new section 5a (which setting does what, with the doorbell example), settings table, error table, 9c controls 9 and 10, section 9d (proposal for a helper-creation tool, not built).
- Version 0.4.4 in `plugin.toml`; tests in `tests/test_homeassistant_doorbell.py` (8) and updated wording in two older tests.

### Verified

Tests: the doorbell scenario against the fake (saved disabled, no `to`, nothing run, nothing enabled); the reported mistake (helper in the allow list hides the trigger; status says so; 0 visible warns); both entities in the allow list work; the write list hides nothing; each message names its rule; hidden-existing and made-up ids behind the same rule give the same message; a missing helper is reported as missing. Mutation checks, each made a test fail: the rule never named; the allow rule not reported; the deny rule reported as the domain rule; the reason not passed in; the status warning, allow note and write note removed; the event-entity guidance removed. Surviving by design: removing only `Context`'s own visibility check, because `save_automation` passes only visible states (two layers); removing both fails the tests.

### Not verified

Anything on the real Home Assistant: the owner's actual allow pattern; that the real doorbell event entity behaves as the Core source says; that the saved chime fires. The helper tool is design only.

## 2026-11-13: email plugin removed

Alex decided the email plugin was more trouble than it was worth and asked for it to be removed. Deleted: `plugins/email/` (0.3.1), `docs/email.md`, `docs/GUIDE_EMAIL.md`, `tests/test_email.py`, `tests/test_email_notify.py` and `tests/fake_imap.py`,
and the email rows in the README, `docs/PLUGINS.md` and `docs/DESIGN.md` (its section 5). `make_cert`, the one helper the Home Assistant and SwarmUI tests took from `fake_imap.py`, moved to `tests/tlscert.py`.
The email entries below stay as the record of what was built; their links to the deleted documents no longer resolve. The code and design are in the git history (last commit that holds them: `4d4ca8b`); `git revert` of the removal commit restores them.
State at removal: 0.3.0 and 0.3.1 passed one live notification test on the owner's mailbox (a new message started the scheduled task and was reported once); the design for sending, drafts and attachments (section 11 of `docs/email.md`) was never built.
The host's plugin list, the claude.ai connector and any scheduled task or credential made for it are outside this repository and still need removing by the owner.

## 2026-11-13: email 0.3.1, status warns when no folder is watched

First live run of 0.3.0 on the owner's mailbox (imap.agentmail.to, 4 visible folders: INBOX, Sent, Drafts, Archive): `mailbox_status` read "0 folders watched ... 23 checks so far,
last result: ok, nothing new waiting". With nothing watched no notification can ever be sent, so the "ok" was misleading and the owner's NOTIFYTEST message could not
have been reported. Not reproduced: with `notify_folders` empty the fake server gives every visible folder (asserted now, 3 of 3), so the cause on the real host is
probably a `notify_folders` value that matches no folder name; the owner's setting has not been seen. 0.3.1 changes the message only: with 0 watched the result says so,
and `mailbox_status` adds a WARNING naming the configured `notify_folders` values. No behaviour of polling or sending changed.

## 2026-11-11: email 0.3.0, new-mail notification (off by default)

Alex asked for the plugin to poll and call back to Claude. His decisions: an API call to Anthropic's endpoint, ids only, memory-only baseline, watch every
visible folder. Design is `docs/email.md` section 10.

### Verified

- The Fire endpoint, read from `code.claude.com/docs/en/routines` on 11 November 2026: `POST https://api.anthropic.com/v1/claude_code/routines/trig_.../fire`, bearer
  token, headers `anthropic-beta: experimental-cc-routine-2026-04-01` and `anthropic-version: 2023-06-01`, JSON `{"text": ...}`, text wrapped as untrusted by
  Anthropic, limits 30 fires an hour per task and 100 per account, research preview. The linked API reference page was not read.
- Host 0.3.0 `manager.py`: a plugin may run a task between `setup` and `teardown`.

### Changed

- New `notify.py` (poller, notifier, URL check). `imapbackend.poll`: `EXAMINE` and `UID SEARCH UID n:*` only. Three new settings plus `notify_folders`; no new tool.
- The URL is pinned by a validator to the exact Fire URL form on `api.anthropic.com`; redirects are not followed; payload is folder names and numeric ids.
- 24 new tests (fake IMAP over TLS, fake Fire endpoint over TLS; the plugin's client is redirected to the fake while the request still names Anthropic).
  17 mutation checks, each made a test fail (baseline, uid filter, blocked-folder rule, folder narrowing, UIDVALIDITY reset, redirects, URL pin, log filter,
  auth pause, batch cap, hourly cap, pending cap, token header, payload text, token required, interval floor, stop on unload). Two first survived; tests were added.
- The tests found a leak before release: `httpx2` logs each request URL at INFO, which would put the trigger id in the host log. A log filter now drops those records.

### Unverified

Delivery to the real endpoint, a real token, what the scheduled task does with the text, behaviour of real servers that omit `UIDNEXT` (tested on a fake only),
and whether Anthropic's API reference differs from the page read. Live check: `docs/email.md` section 10.7.

## 2026-11-10: homeassistant hand-over, corrected live checklist (no plugin change, still 0.4.3)

Took over the plugin. CI green on `main` (bb0f98a, run 33). 71 homeassistant and requirements tests pass locally against host 0.3.0. No behaviour change, so no version bump.

### Found, through the connector (read tools only)

- `status`: Home Assistant 2026.11.0, plugin 0.4.3, area information available, 674 visible entities. `call_service` allows **0 services and 0 patterns**; `automation_categories` is `claude`.
- `list_automations`: 8 automations, **none in a category called Claude** (they are in Car, System, Hoover and Lights), so none is controllable. Nothing named `claude_` exists, so the 10 Nov clean-up held.
- `list_areas`: 16 areas. Real entities for the tests were looked up (design section 10f): `binary_sensor.ev6_back_left_door`, `light.outside_porch`, `light.inside_porch`, `light.lights_red_light`, `light.nursery_light` (unavailable), `switch.ev6_charge_port`.
- Reading the code showed why step 8 failed to test three rules: `build_config` checks the service against `allowed_services` first, then the entity, then the domain, then the write list. A case only reaches a later rule if everything earlier is allowed. Step 12 had also been framed wrongly: the category, not the `claude_` prefix, is what lets an automation be triggered or switched (design 9b), so a `claude_` automation outside the category must be refused.
- The registry (areas, categories) is cached for 60 seconds, so a category assigned in Home Assistant can show as "controllable: no" for a minute.

### Added

- Design section 10f: settings to enter, real values, **Prompt A** (40 steps: read-only checks, 16 isolated refusal cases, create and read back, a pause for the owner to put one test automation in the Claude category, update, enable, trigger, a false condition, the fence on an uncategorised `claude_` automation, clean-up) and **Prompt B** (entity deny patterns on a real light and a real glob). Section 11 now records the 10 Nov results.
- `tests/test_homeassistant_live_prompt.py` (3 tests): replays the prompt's refusal and fence cases against a fake that mirrors this home, with the settings the checklist asks for. It asserts the message each case must reach, that the base definition and the later valid definitions are accepted (otherwise every refusal could pass for the wrong reason), and that nothing reaches Home Assistant.
- Mutation checks, each made a test fail and was restored: write list ignored; service allow-list ignored; domain match ignored; template in data allowed; self-trigger allowed; delay cap removed; prefix fence loosened; category fence opened; name clash ignored. Removing only the `visible()` check in `Context.entity` is survived, because `save_automation` already passes only visible states (two layers); removing both makes the test fail.

### Not verified

Everything in Prompt A and B against the real Home Assistant (waits for the owner). The revoked-token check and `entity_allowlist` live. Whether a disabled automation can be triggered by `automation.trigger` (the prompt enables it first). Whether an update through `save_automation` keeps the automation's category (a real-data check in step 26).

### Open for the owner

1. The 10 Nov settings change (7 services on `light.*` earlier, 0 after the update): intended or reset?
2. Use an explicit write list (outside and inside porch) instead of `light.*`, so the nursery light can never be a target?

## 2026-11-11: obsidian 0.6.1, second live run (kanban created; file.name not tested)

Run by a separate agent, relayed by the owner (DESIGN-bases.md 12.12). Kanban creation and its refusals, overwrite, edit and path refusals passed as reported. The vault had changed (the `Test/` fixtures and `Scratch/kanban.base` were gone, `writable_folders` widened to `scratch`, `claude`, `books`), so step 4, the live test of the 0.6.1 `file.name` rule, could not run. The build session checked the stored text and sha256 of both bases it could read after the run and they match the reported hashes. Open: that test with a fixture that exists now (filter `file.name == "kanban2.base"`), and Obsidian's view of the kanban base.

## 2026-11-11: obsidian 0.6.1 (file.name of non-notes, kanban views)

Owner findings: a filter `file.name == "Index.base"` gave one row in Obsidian (so a non-note keeps its extension in `file.name`; 0.5.1 to 0.6.0 used the basename for all files, which affected only the count of other files); `Scratch/Probe.base` opens on the phone and was deleted in Obsidian; the owner asked for a kanban base, and `Scratch/kanban.base` was already in the vault (Obsidian's shape: type, name, groupBy, order; the build session did not create it). Changes: `file.name` is the basename for notes and the full name otherwise; `kanban` is an accepted view type for `write_base` and `edit_base` and must have `groupBy`; `map` is still refused. Tests changed and added, each change with a mutation check that made a test fail (name always basename, name always with extension, kanban without groupBy accepted, `map` accepted). Section 12.11 of DESIGN-bases.md has the details and what is still unverified.

## 2026-11-11: obsidian 0.6.0, first live run of write_base and edit_base

Run by a separate agent through the connector, relayed by the owner (section 12.10 of DESIGN-bases.md has the table). Steps 0 to 6 passed as reported: create, overwrite refused by default and allowed with the flag, edits, and seven refusals (`Books/`, a nonexistent `Medical/` path, `.obsidian`, wrong extensions, invalid YAML, an unlisted view key) with nothing stored. Checked by the build session with read tools: `Scratch/Probe.base` holds the expected 205 bytes and its sha256 equals the hash the last edit reported. A connector refresh in claude.ai and a new session were needed before the new tools appeared (an existing session keeps the tool list it started with). Not verified: Obsidian desktop and phone, an edit made in Obsidian syncing back, no conflict file, deletion in Obsidian. The owner still has to delete `Scratch/Probe.base`.
Later the same day the owner opened the base in Obsidian and added a `file.size` column; the plugin read it back (223 bytes) and `query_base` evaluated it, so Obsidian to database to plugin works for a base. The owner's screenshot of Obsidian's table compared with `query_base`: the notes, paths, sizes, sort order and the count of other files agree; Obsidian lists non-note files as rows and applies the limit over all files (the known difference of 11.4). Obsidian displayed `Index.base` with its extension, which may mean `file.name` keeps the extension for non-notes: unverified, section 12.10 says how to settle it. The phone and the reverse direction are not confirmed.

## 2026-11-11: obsidian 0.6.0 (Bases phase 3: write_base and edit_base, off by default)

Built after the owner's go-ahead ("lets proceed with phase 3"). Design first: DESIGN-bases.md section 12 (committed before the code). Sources read on 11 Nov 2026: livesync-commonlib `main` `EntryManagerImpls.ts` (`putDBEntryInternal`: `type` is `plain` for a text blob and `newnote` otherwise, `size: data.size`) and `chunks.ts` (`splitPieces2V2`: binary chunks are the base64 of byte slices, each encoded alone), obsidian-help `Bases/Views.md` and `Bases syntax.md` (view layouts and keys). Tools: `write_base(path, content, overwrite=False)` refuses an existing base unless told to; `edit_base(path, old_text, content)` is an exact unique replace; both are tier `write`, return sha256 before and after, and never return or log the content. Checks, in order: path ends in exactly `.base` and has no dot segment (so never `.obsidian`), `writable_folders` and `blocked_folders`, the database gate of 4.9, size (`max_base_bytes` and `max_write_bytes`), text rules (no BOM or control characters, CRLF converted), the safe YAML loader, the verified structure (top keys, table/list/cards views, documented view keys, filter shapes; expressions are NOT checked), revision check, at most 10 base writes a minute. Documents: `newnote` entry, chunks of up to 24 000 bytes cut at newlines, base64, plain ids as the library computes them, or in an HKDF vault `h:+` keyed ids with `%=` ciphertext; the plugin reads its own documents back through the vault reader and refuses on any difference. Delete and move of a base are left out (owner's decision, 12.6).
Tests: `tests/test_write_base.py` (67), the interop job gains `tools/verify_written_base.mjs` (the real octagonal-wheels `decodeBinary`, `hkdf.decrypt` and xxhash read back what the writer produced, plain and encrypted; run locally with Node 22: both pass, 3 chunks, 62 629 bytes). Mutation checks, each made a test fail: overwrite allowed by default, structure not checked, folder check missing inside `put_base`, blocked folder ignored, dot-folders allowed, revision check dropped, `type` plain instead of `newnote`, `size` in characters, rate limit off, edit uniqueness dropped, internal read-back check dropped; for the JavaScript check, a chunk id computed over other text (3 problems reported) and base64 padding stripped (caught by the Python read-back). Two defects found by the tests and fixed before commit: my first "multi-chunk" tests produced one chunk (7.6 kB against a 24 kB chunk), and a patch of the writer module did not reach the copy that the vault calls.
Suite: 405 passed, 11 skipped locally (the interop tests need Node fixtures and run in CI). **Not run on the real vault**, and not run against Obsidian or the phone: that is the live checklist 12.8. Unverified: whether Obsidian accepts every accepted structure, how LiveSync resolves a simultaneous edit of the same base on two devices.

## 2026-11-10: obsidian 0.5.1 (first live run of query_base: `file.name` has no extension)

Live run on the owner's vault with plugin 0.5.0 (read-only, plus one fixture note `Test/zzqx.md`, created and deleted). Results: `Index.base` (no filters) listed 307 notes, equal to the readable notes, with 6 other files counted (4 bases + 3 yaml minus the blocked base), so the blocked folder is in no count; `Search.base` was refused by name for `file.backlinks` until the owner trimmed its columns, then ran (0 notes, header correct); `Large.base` refused as over `max_base_bytes`. The `zzqx` check: the plugin said 0 notes, the owner's Obsidian listed `zzqx.md`, so **`file.name` excludes the extension**; section 11.4's first choice was wrong. Fix: `file_value` returns the basename for `file.name` (filters, columns and sort); tests changed to match, and putting the old behaviour back fails two tests (mutation check). Suite: 335 passed, 10 skipped (local). Not verified: `file.name` for non-note files (same rule used), checklist items 2 to 4 (`inFolder`, property and tag filters, `mtime`), a direct query of the Medical base (declined by the session's classifier; blocked equals missing is shown by the counts instead).

## 2026-11-10: obsidian 0.5.0 (Bases phase 2: query_base, read-only)

Built after the owner's go-ahead. Design first: DESIGN-bases.md section 11 (subset, chosen meanings where the documentation is silent, refusals, live checklist).
`basequery.py`: a small tokenizer, parser and evaluator (no `eval`; length, node, depth and step budgets), the filter groups, the supported file and note
properties and functions, date arithmetic in UTC, table views with `order`, `sort` and `limit`, and refusal by name of everything else (formulas, `this`, unlisted functions,
`groupBy`, `groupOrder`, view `summaries`, other view types, any other view or top-level key). `vault.query_records` builds the rows over the policy-filtered view and
also the metadata of non-note files, which are counted and never listed. `query_base(path, view, limit, offset)`; the answer states that it is computed by mcpopus and may differ from Obsidian.
Tests: `tests/test_query_base.py` (125): the evaluator with a fixed clock, the refusal tables, and the tool through the real host manager and fake CouchDB (policy leakage
including a mutation check, hostile property text, no YAML library, scan bounds, unreadable notes, no writes). Further mutation checks (six edits, each made a test fail):
`not` as not-all, unknown view keys accepted, blocked other files counted, hidden folders counted, type problems silently false, a path-only test resetting the needs-contents flag.
Two defects found by the tests and fixed before commit: `file.inFolder` was treated as needing note contents; the depth counter charged every operator level.
Suite: 335 passed, 10 skipped. **Not run on the real vault.** Unverified against Obsidian (section 11.4): whether `file.name` includes the extension in the owner's Obsidian, equality and
missing-value rules, default sort, case rules, `today()` and time zones, link and tag matching. CI for this commit not yet seen.

## 2026-11-10: plugins declare their packages (host 0.3.0): homeassistant 0.4.3, swarmui 0.1.1, obsidian 0.4.2

Host 0.3.0 (read from its `docs/PLUGINS.md` "Dependencies" and `src/mcpopus/packages.py` at `origin/main` 1ddb64d) carries only what it needs and installs
exact-pinned wheels listed in a plugin's `requirements`. Scan of every `.py` file's imports (AST, including `find_spec` names): `email` imports nothing
outside the standard library and the host's list; `homeassistant` and `swarmui` use `wsproto` only through httpx2's WebSocket client; `obsidian` imports
`yaml` (the Bases parser from 0.4.0, which the host image never had).
Now listed, all with `--hash=sha256:` (wsproto and h11 are single pure wheels; PyYAML lists the two cp313 manylinux wheels, x86_64 and aarch64, the host being
`python:3.13-slim`): homeassistant and swarmui `wsproto==1.3.2`, `h11==0.16.0` (wsproto's dependency; hashed mode needs it listed, and it equals the host's version);
obsidian `PyYAML==6.0.3`. All three set `min_host_version = "0.3.0"`. `email` unchanged. "Library missing" messages now say "install the plugin's packages from its page".
Tests: `tests/test_requirements.py` (12): every manifest passes `mcpopus.packages.parse_requirements`; an import outside the host's list or the plugin's own requirements
fails (mutation-checked: removing PyYAML, a range instead of a pin, and an old `min_host_version` each fail); the pins match the test environment; the host refuses a plugin
whose packages are not installed. The harness gives the manager a `Packages` object and records the requirements as installed (the test environment already has them).
Suite: 210 passed, 10 skipped, against the real host 0.3.0.
Verified once by hand here: the host's own `Packages.install` (pip, `--require-hashes`, wheels only) installed exactly these pins from PyPI for all three plugins on
linux x86_64, Python 3.13. Not verified here: the aarch64 PyYAML hash (taken from PyPI's file list, not installed), and loading from the installed directory (the test venv already
has the packages and host-provided packages win).
**Confirmed on the owner's host (host 0.3.0, 10 Nov 2026, 10:00 UTC, from its log and the connector):** the host installed `wsproto 1.3.2` and `h11 0.16.0` for homeassistant and swarmui, and
`pyyaml 6.0.3` for obsidian, in hashed mode, in 3.5 to 3.9 s each, and loaded homeassistant 0.4.3, obsidian 0.4.2 and swarmui 0.1.1. Then, through the connectors:
`read_base` on a real base returns `parse: ok` with the view summary; Home Assistant `status` says "Area information: available" and `list_areas` returns 16 areas.
The host's CPU architecture was not stated, so which PyYAML hash it used is not known. SwarmUI live progress was not checked. CI for the commits: green.
Owner: on the Plugins page fetch and apply the three updates (tick the trust box; the host installs the packages), then reconnect the connector in claude.ai.
Also noted: host 0.2.0 refuses undeclared tool arguments, which settles the earlier open question about unknown arguments.

## 2026-11-10: obsidian 0.4.1 (first live run of Bases phase 1)

Owner's read-only run on the real vault. Confirmed: `.base` is stored as `newnote` (2 of 2); a blocked base, a missing base and a base in a missing
folder answer alike; path rules; counts. Found: `list_bases` said "showing 0 to 2" for an offset past the end; fixed with a test that fails on the old code.
Four steps of my test prompt were wrong (write tools are allowed by the owner's policy; one readable base cannot show paging; the embedding note was empty;
the search word occurred in a note). Link resolution is still untested live. Details: DESIGN-bases.md section 10. CI for this commit not yet seen.

## 2026-11-09: obsidian 0.4.0 (Bases phase 1, read-only)

Brief: let Claude see and maintain Obsidian Bases (`.base`), in three phases with stops. This is phase 1. Design: [DESIGN-bases.md](DESIGN-bases.md).

Verified by reading source on this date (details and sources in the design doc, section 1): the Bases file format and function reference
(obsidianmd/obsidian-help); that LiveSync's `isPlainText` list does not include `.base`, so a base is stored as a `newnote` document with
base64 chunks (livesync-commonlib at `6b59815` and `main` 0.4.1, obsidian-livesync `main`, octagonal-wheels `main`); that the existing reader
already received such documents and silently dropped them because the path did not end in `.md`; that `get_note_metadata` has no notion of a
link resolving, so any "broken link" report about a base comes from outside this repository.

Built: `bases.py` (safe YAML parsing: PyYAML SafeLoader, anchors and aliases refused, node and depth caps, object-constructing tags refused, one
document, mapping at the top; summary; link extraction), a separate base index in `vault.py`, `list_bases`, `read_base`, base counts and
extension counts in `vault_status`, a `bases:` line in `get_note_metadata`, setting `max_base_bytes`. 17 new tests (suite 198 passed, 10
skipped), including a mutation check that the policy leakage assertions fail when the policy is removed, and a side-effect check that an
object-constructing YAML tag does nothing.

Unverified: everything against a real LiveSync database; the view `sort` key and view-type keys; how the owner's audit reports base links;
whether the owner's vault stores `.base` as `newnote` (the live checklist in the design doc answers it); CI for this commit.

Needs from the host: PyYAML pinned in `pyproject.toml` and `requirements.lock` (not present today). Until then `read_base` returns the raw text with `parse: unavailable`.

## 2026-11-09: homeassistant 0.4.2 (comma-separated lists accepted)

The owner's `allowed_services` screenshot showed the cause of the unapplied settings: seven services on ONE comma-separated line, refused by the
validator, so the reload failed and the host kept the old settings. My own instructions had listed them with commas, which invited it.
List settings (allowed_services, the entity lists, domain_denylist, redact_attributes) now split pasted commas, semicolons and spaces into
entries. Category names are not split (they may contain spaces). A wildcard in a service is still refused. Test added.

## 2026-11-09: homeassistant 0.4.1 (status shows plugin version and settings load time)

First live test of 0.4.0: all refusals worked, but the owner's new `allowed_services` and `write_entity_allowlist` never reached the connector
(status kept saying 0 services) and `delete_automation` was not served. Not a plugin fault as far as can be seen: the host keeps the old
version running when a reload fails (for example a comma-separated list, which the validator rejects), and admin tools need their own tick.
Lesson: the plugin could not show whether a reload had applied. `status` now reports the plugin version, when the current settings were
loaded, and a hint. Design section 10e records the checks. Also found: the test prompt's placeholder entity made most step 8 refusals test
the wrong rule, so prompts must use real entities.

## 2026-11-09: homeassistant 0.4.0 (automation definitions, ported from ha-mcp's approach)

Alex asked whether `homeassistant-ai/ha-mcp` could be reused as a plugin and chose "port chosen capabilities" over a proxy or a separate
connector. Researched its README, `pyproject.toml`, `SECURITY.md` and automation tool source (MIT, Python 3.13 to 3.14, 87 tools, expects an
administrator token, trusts MCP clients). Built the automation definition tools into this plugin under its own policy model; ha-mcp is
credited in NOTICE.md for behaviours learned (reload lag and entity replacement, alias collision guard, config API, `initial_state` override).
No code copied.

Decisions (revised the same day): the first build had a separate optional `admin_token`; Alex asked to reuse the one `token`, so it was removed. A
non-administrator token now only loses the three definition tools (a refused config call pauses just those for 60 seconds, not the whole
plugin). Alex's mitigation for the larger blast radius: a dedicated administrator user marked "local access only", which Home Assistant
enforces by refusing that user's token from non-local addresses and over Nabu Casa (verified in Core `components/http/auth_util.py`).
Other decisions: id-prefix fence (`claude_`) so human automations are
never changed; a whitelist builder instead of passing YAML through; templates refused everywhere; new automations start disabled; defaults
taken from the 9c proposal because Alex's choice of option B and his earlier request for all four automation features pointed that way.

Verified: Home Assistant accepts `trigger:` and `platform:` for trigger types and `action:` for service calls; `initial_state` is a valid key.
Tests: 16 new (fake Home Assistant with a separate administrator token and a config API); the fake refuses a non-administrator on the config API, and
tests assert one refusal then a pause, and that everything else keeps working. Mutation checks: the prefix fence, the template rule in action data, the write
list, the service allow list, the self-trigger guard, starting disabled, the hidden-definition filter, sending the admin token everywhere,
and the alias guard each make at least one test fail. The template-in-data test found a real gap (templates in action `data` were accepted)
which is fixed.

Unverified: everything against the real Home Assistant (section 10d); older Home Assistant field names; whether a config write triggers a
reload that restores a previously enabled state.

## 2026-11-08: swarmui 0.1.0 (built: read tools, generation, optional WebSocket progress)

Alex asked to build all phases and test at the end. Built to the plan in `docs/DESIGN-swarmui.md` (section 14 lists what was built and what
was not): HTTP background jobs, least-privilege Swarm user as the main control, prompt tag syntax refused by default (LoRAs become
validated tags), size, rate, queue and concurrency limits, model allow and deny lists, an allow list for extra settings with image
inputs and output locations never allowed, image paths filtered, SwarmUI's own error text never repeated, interrupt scoped to this
connector's session. WebSocket progress only when `wsproto` exists, never as a silent second generation. Images are not returned to
Claude (host limitation). 33 new tests, all protections mutation-checked.

Lessons: the first WebSocket error path swallowed the real error because the client wraps failures in exception groups; both WebSocket
readers (swarmui and the homeassistant registry reader) now classify the first real exception, and the homeassistant one now reports a
refused token as such. A test that checked "prompts are not logged" failed because the test client's own debug output logged the
request, so it now looks at the plugin's loggers only.

Unverified: everything against a real SwarmUI; parameter ids and the LoRA parameter for the release in use; queue behaviour; the job
timeout path (untested, 30 seconds minimum).

## 2026-11-08: swarmui plan (design only)

Alex asked for a plan for a SwarmUI plugin. Written as `docs/DESIGN-swarmui.md`; no code. Verified from the SwarmUI repository's own API
and permission documentation: sessions and `swarm_token` accounts, per-route permission flags (so a least-privilege Swarm user is the main
control), the blocking `GenerateText2Image` route and the WebSocket variant, the parameter and model listing routes, and the prompt tag
syntax, which can load models, read server wildcard files and set any parameter (so prompt syntax is refused by default).
Host findings: tool results are text only, so Claude cannot see generated images (smallest host change written down, not assumed);
WebSocket progress would need `wsproto`, so version 1 is HTTP only with a background job. Unverified: everything against a real
SwarmUI, the parameter ids of the release in use, LoRA handling, queue behaviour. Phases: read-only, then generation, then optional.

## 2026-11-08: homeassistant 0.3.0 (automations)

Alex asked to integrate with automations: list and inspect, trigger, enable and disable, read definitions, and create, edit or delete, with
control limited to "those in a specified category". Built: the first three (the last two designed in section 9c, not built).

### Verified (Home Assistant core source, `dev` branch, 8 November 2026)

- Automation services and their field defaults; `skip_condition` defaults to true (conditions skipped). The plugin always sends false.
- Category registry list command and the `categories` field on entity-registry entries (read-only WebSocket, same as areas).
- The automation config API is administrator-only, replaces a whole automation, rewrites `automations.yaml`, reloads, and on delete
  also removes the registry entry. A category cannot be set through it.

### Decisions

- The category fence needs registry data over WebSocket, so the automation tools depend on `wsproto` in the host image, the same
  host change areas need. Without it they fail closed and say why. A write-pattern (`write_entity_allowlist`) fallback exists.
- Dedicated tools instead of letting `call_service` take automation services: each gets its own host tick, always respects conditions,
  and cannot be used to bypass the category rule. `automation.*` in `allowed_services` is refused at load.
- Reading and editing definitions is not built: it needs an administrator token, rewrites a YAML file, and a created automation runs
  outside the plugin's policy. Design and the open decisions are in section 9c.

### Verified by tests

Eleven new tests (fake Home Assistant, real host manager and client). Mutation checks: sending `skip_condition: true`, `stop_actions: true`,
ignoring the category fence, removing the hidden-entity check, and removing the rate limit each fail at least one test. Unverified: all
of it against the real Home Assistant (section 10c), and whether a disabled automation can still be triggered by the service.

## 2026-11-08: homeassistant 0.2.0 (call_service)

### Decisions

- Alex allowed seven services (light, switch, cover on/off or open/close, climate set_temperature) but only `light.*` as targets. A separate
  `write_entity_allowlist` (default empty) expresses that; the service list alone would have allowed cover and climate targets.
- Writes need three independent switches (host tick, service pair, entity pattern) and every refusal happens before a request is sent.
- A hidden entity and a missing one give the same answer even when the write list is involved: existence is checked against the visible
  states before the write list, so "not on the write list" is only ever said about an entity that is visible anyway.
- Targets cannot be widened: one `entity_id` string, target keys and foreign entity ids rejected in `data`, entity domain must equal the
  service domain.
- Changed states returned by Home Assistant are filtered by the read policy before being shown.
- The write tool is in the same plugin as the untrusted-content readers, as the brief specified; mitigations and the recommendation to
  set Needs approval are in the design, section 9.

### Verified

- Source of the REST service-call view (read on 6 November): `POST /api/services/<domain>/<service>`, JSON body is the service data,
  400 for validation or unknown service, 500 for Home Assistant errors, the reply lists changed states under the call's context.
- Eleven new tests (fake Home Assistant, real host manager and client) including a zero-write assertion at the fake when the tool is off.
  Mutation checks: ignoring the write list, the service allowlist, the target-key rule, the rate limit, the changed-state filter or the
  domain rule each makes at least one test fail.

### Unverified

Everything against the real Home Assistant (section 10b is the live check); the behaviour of slow devices whose state updates after the
call returns (the output tells the model to confirm with `get_entity`); services whose fields reference other entities by name.

## 2026-11-07: homeassistant 0.1.0, first live check

Ran the 18-step prompt against the real Home Assistant: no failures; area steps skipped (no `wsproto` in the host image). Details and gaps in
`docs/DESIGN-homeassistant.md` section 11. Lesson: a test prompt with unfilled placeholders produces a "pass" for the steps that need none and
silently stops on the rest, so the report said "not run" and had to be repeated with real values.

## 2026-11-06: homeassistant 0.1.0 (read-only)

### Verified

- Home Assistant developer documentation, read from `home-assistant/developers.home-assistant` on GitHub (`docs/api/rest.md`,
  `docs/api/websocket.md`, `docs/auth_api.md`): REST and WebSocket APIs, bearer token use, long-lived tokens valid for 10 years, the
  WebSocket auth handshake, the REST endpoint list (no areas, devices or entity registry), the template endpoint.
  `developers.home-assistant.io` itself could not be reached from the session's network, so the site was not read.
- Home Assistant core, `home-assistant/core` branch `dev` (version constant 2026.12.0.dev0, so unreleased): `components/api/__init__.py`,
  `components/history/__init__.py`, `components/logbook/rest_api.py`, `components/websocket_api/{auth,commands,const}.py`,
  `components/config/{area,device,entity}_registry.py`, `helpers/*_registry.py`, `components/http/ban.py`. Findings that shaped the
  design: the registry lists are read-only WebSocket commands open to non-administrators; the REST history view applies the user's read
  permissions and requires an entity filter; **the REST logbook view applies none and returns `context_*` fields naming other
  entities**; the services endpoint's shape differs between docs and source; a service call returns every state changed under its
  context; IP banning is off unless a threshold is configured.
- mcpopus host: `requirements.lock` has no WebSocket library. `httpx2` 2.16.0 has a WebSocket client that needs the optional
  `wsproto` package (read from the installed wheel). `wsproto` 1.3.2 is the newest release on PyPI (`pip index versions`).
- The host's plugin API (`PluginContext`, `ctx.stats`, per-plugin policy) is unchanged for this plugin's needs.

### Decisions

- REST for states, history, logbook and services; WebSocket only for the three registry lists. Reason in the design, section 2.
- The area features depend on a library the host image lacks. Not worked round with a hand-written WebSocket client: the plugin uses
  httpx2's own client, reports clearly when `wsproto` is missing, and the smallest host change is written down for Alex.
- The plugin builds its own HTTP client because the host's shared one cannot carry a custom certificate authority or a verify flag.
- A denied entity gets the same answer as a missing one by checking policy before any request, so Home Assistant is never asked about
  a denied entity and cannot be an oracle.
- Calls are paused for 60 seconds after a token refusal, so a revoked token cannot cause repeated failed logins.
- The logbook tool takes one entity, strips `context_*`, and drops entries that name a hidden entity id. It is a heuristic and the
  design says so.
- `docs/PLUGINS.md` and this log live in the plugins repository, because the host repository is read-only for this work.

### Lessons

- Read the implementation, not only the documentation: the logbook's missing permission filter and the services shape are in the
  source, not in the docs.
- A first draft of one "hidden entities are absent" test passed for the wrong reason (the output echoed the ids it was checking
  for). Mutation checks (policy forced open; logbook filters removed) now show the tests fail when the protections go.

### Unverified

Everything against a real Home Assistant; behaviour of the released version (the source read was a development branch); whether a
non-administrator user can be limited to certain entities inside Home Assistant; the behaviour when the recorder or logbook
integrations are off; reverse-proxy WebSocket forwarding. See the design doc, section 3.
