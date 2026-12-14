"""gitea: access to a Gitea server, one MCP tool per API operation. Design: docs/DESIGN-gitea.md."""

from __future__ import annotations

import base64
import binascii
import inspect
import json
import re
import ssl
import time
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx2
from mcpopus.plugin import MARK, BaseModel, Field, Meta, Plugin, PluginHost, SecretStr, ToolError
from pydantic import field_validator

from .client import Gitea, GiteaError, Settings, check_base_url, fill_path, said, ssl_context, wildcard

VERSION = "0.2.0"
OPS_FILE = Path(__file__).with_name("operations.json")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
OWNER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
PYTYPES: dict[str, Any] = {"int": int, "float": float, "bool": bool, "str": str, "list": list[Any], "dict": dict[str, Any], "any": Any}
# Arguments that name a user or organisation, checked against allowed_owners. Path arguments by name; body fields by their Gitea name.
OWNER_PATH = frozenset({"owner", "org", "username", "template_owner"})
OWNER_BODY = frozenset({"owner", "repo_owner", "new_owner", "organization"})

# Tools whose answer is a status, not a document: Gitea says "yes" with 204 and "no" with 404.
YES_NO = {"repo_pull_request_is_merged": ("merged", "Gitea answers 404 both for a pull request that is not merged and for one that does not exist: check the number with repo_get_pull_request.")}

INSTRUCTIONS = (
    "Gitea hosts git repositories with issues, pull requests, releases, packages, wikis and projects. A repository is addressed by `owner` (a user or an organisation) and `repo`; "
    "issues and pull requests by their `index` (the number shown in the web page). List tools take `page` and `limit` (Gitea caps `limit`, 50 by default): page until a short or empty reply. "
    "A branch, tag or file path argument may contain slashes. File contents come back base64-encoded in `content` from the contents tools, and as plain text from the raw tool. "
    "Tools are grouped by risk: read tools change nothing; write tools create and change repository content, issues and pull requests; admin tools delete things, change who has access, "
    "hooks, keys, tokens, secrets, CI runs and settings, or administer the site. Only the tools the owner enabled are listed."
)


def load_operations() -> dict[str, Any]:
    return json.loads(OPS_FILE.read_text())


OPS_DOC = load_operations()
OPS: dict[str, dict[str, Any]] = OPS_DOC["tools"]


class Config(BaseModel):
    base_url: str = Field(description="Gitea's address, for example https://git.example.com (no /api/v1, no credentials; a path is fine if Gitea is served under one)")
    api_token: SecretStr | None = Field(None, description="A Gitea access token (Settings, Applications, Generate New Token), sent as 'Authorization: token ...'. Make it for a dedicated user and give it only the scopes needed, for example read:repository and read:issue. Leave empty to read a public site anonymously")
    verify_tls: bool = Field(True, description="Check the server certificate for https. Turn off only on a trusted network, and prefer ca_certificate")
    ca_certificate: str = Field("", max_length=20_000, description="Extra certificate authority in PEM form, for a private certificate. Leave empty for a public certificate")
    default_owner: str = Field("", description="User or organisation used when a repository tool is called without owner. Leave empty to require owner on every call")
    allowed_owners: list[str] = Field([], description="If not empty, calls naming any other user or organisation as owner, org, username or new owner are refused (one name per line). A guard on what this connector asks for, not isolation: use the token's user and scopes for that")
    timeout_seconds: int = Field(30, ge=3, le=300, description="Seconds to wait on ordinary requests")
    long_timeout_seconds: int = Field(180, ge=10, le=3600, description="Seconds to wait on requests that change things (merge, migrate, fork, generate)")
    max_response_bytes: int = Field(4_000_000, ge=100_000, le=100_000_000, description="Largest text or JSON reply accepted from Gitea")
    max_binary_bytes: int = Field(5_000_000, ge=100_000, le=100_000_000, description="Largest file or archive reply accepted (it is returned base64-encoded, a third larger)")
    max_upload_bytes: int = Field(10_000_000, ge=1_000, le=200_000_000, description="Largest attachment accepted from the AI client (before base64 decoding)")
    instructions: str = Field("", max_length=4000, description="Text shown to the AI client with this connector (for example which organisation to prefer). Do not put secrets here")

    @field_validator("base_url", "ca_certificate", "default_owner", mode="before")
    @classmethod
    def _trim(cls, v):
        return v.strip() if isinstance(v, str) else v

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return check_base_url(v)

    @field_validator("api_token")
    @classmethod
    def _token(cls, v):
        if v is None:
            return v
        raw = v.get_secret_value().strip()
        if not raw:
            return None
        if re.search(r"\s", raw) or _CTRL.search(raw):
            raise ValueError("must be the token only: no spaces or line breaks (copy the whole token)")
        return v

    @field_validator("ca_certificate")
    @classmethod
    def _ca(cls, v: str) -> str:
        if v:
            try:
                ssl.create_default_context().load_verify_locations(cadata=v)
            except (ssl.SSLError, ValueError):
                raise ValueError("must be one or more PEM certificates (-----BEGIN CERTIFICATE-----)") from None
        return v

    @field_validator("default_owner")
    @classmethod
    def _default_owner(cls, v: str) -> str:
        if v and not OWNER_RE.fullmatch(v):
            raise ValueError("is not a Gitea user or organisation name (letters, digits, - _ .)")
        return v

    @field_validator("allowed_owners", mode="before")
    @classmethod
    def _owners(cls, v):
        if not isinstance(v, list):
            return v
        out = [x.strip() for x in v if isinstance(x, str) and x.strip()]
        for x in out:
            if not OWNER_RE.fullmatch(x):
                raise ValueError("names are Gitea users or organisations (letters, digits, - _ .), one per line")
        return out


def _annotation(a: dict[str, Any], optional: bool) -> Any:
    base = PYTYPES[a["type"]]
    if a.get("enum") and all(isinstance(x, (str, int)) and not isinstance(x, bool) for x in a["enum"]):
        base = Literal[tuple(a["enum"])]  # type: ignore[valid-type]
    ann = base | None if optional else base
    desc = a.get("desc") or ""
    if a["in"] == "body":
        desc = (desc + " " if desc else "") + "(request body field)"
    return Annotated[ann, Field(description=desc or a["name"])]


def _signature(op: dict[str, Any], default_owner: bool) -> inspect.Signature:
    params = [inspect.Parameter("self", inspect.Parameter.POSITIONAL_OR_KEYWORD)]
    required, optional = [], []
    for a in op["args"]:
        is_req = a["required"] and not (default_owner and a["in"] == "path" and a["name"] == "owner")
        p = inspect.Parameter(a["arg"], inspect.Parameter.KEYWORD_ONLY, default=inspect.Parameter.empty if is_req else None, annotation=_annotation(a, not is_req))
        (required if is_req else optional).append(p)
    return inspect.Signature(params + required + optional, return_annotation=str)


def _describe(name: str, op: dict[str, Any]) -> str:
    return f"{op['summary'] or name.replace('_', ' ')}. [{op['method']} {op['path']}]"


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path)


class GiteaPlugin(Plugin):
    """The tools are added to a subclass of this at setup time, one per entry of operations.json."""

    def __init__(self, ctx, http: httpx2.AsyncClient) -> None:
        super().__init__(ctx)
        self.gt = Gitea(http, self._settings, ctx.logger)
        self.started = time.time()
        self.instructions = " ".join(x for x in (INSTRUCTIONS, (ctx.config.instructions or "").strip()) if x)

    def _settings(self) -> Settings:
        c = self.ctx.config
        return Settings(c.base_url, c.api_token.get_secret_value().strip() if c.api_token else "", float(c.timeout_seconds), float(c.long_timeout_seconds),
                        c.max_response_bytes, c.max_binary_bytes)

    # ------------------------------------------------------------ dispatch
    def _check_owner(self, value: Any) -> None:
        allowed = self.ctx.config.allowed_owners
        if allowed and value is not None and str(value).casefold() not in {x.casefold() for x in allowed}:
            raise ToolError("That user or organisation is not allowed by this connector's allowed_owners setting.")

    async def call_op(self, name: str, kw: dict[str, Any]) -> Any:
        op = OPS[name]
        cfg = self.ctx.config
        path_vals: dict[str, Any] = {}
        query: dict[str, Any] = {}
        body: dict[str, Any] = {}
        upload: dict[str, Any] = {}
        wild: set[str] = set()
        for a in op["args"]:
            v = kw.get(a["arg"])
            if a["in"] == "path" and a["name"] == "owner" and v is None:
                v = cfg.default_owner or None
                if v is None:
                    raise ToolError("owner is required: name the user or organisation, or set default_owner in the plugin settings.")
            if v is None:
                continue
            if a["in"] == "path":
                if a["name"] in OWNER_PATH:
                    self._check_owner(v)
                path_vals[a["name"]] = v
                if a.get("wildcard"):
                    wild.add(a["name"])
            elif a["in"] == "query":
                query[a["name"]] = v
            elif a["in"] == "body":
                if a["name"] in OWNER_BODY:
                    self._check_owner(v)
                body[a["name"]] = v
            elif a["in"] == "upload":
                upload[a["name"]] = v
        files: dict[str, Any] | None = None
        if op["mode"] == "upload":
            data = upload["content"].encode() if upload.get("encoding", "utf-8") == "utf-8" else self._decode(upload["content"], "content")
            if len(data) > cfg.max_upload_bytes:
                raise ToolError("The file is larger than the max_upload_bytes setting allows.")
            files = {"attachment": (upload["filename"], data, "application/octet-stream")}
        try:
            path = fill_path(op["path"], path_vals, frozenset(wild))
            result = await self.gt.request(op["method"], path, query=query, json_body=body if op["mode"] == "json" else None, files=files, long=op["method"] != "GET")
        except GiteaError as e:
            if name in YES_NO and e.status == 404:
                return {YES_NO[name][0]: False, "note": YES_NO[name][1]}
            raise ToolError(str(e)) from None
        return {YES_NO[name][0]: True} if name in YES_NO else result

    def _decode(self, text: str, what: str) -> bytes:
        try:
            data = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            raise ToolError(f"{what} is not valid base64.") from None
        if len(data) > self.ctx.config.max_upload_bytes:
            raise ToolError("The data is larger than the max_upload_bytes setting allows.")
        return data

    # --------------------------------------------------------------- upload links (host 1.1.0 and later)
    async def create_upload_link(self, repo: str, path: str, owner: str | None = None, message: str | None = None, branch: str | None = None, overwrite: bool = False) -> str:
        """Get a one-time link for putting a file into a repository without sending its contents through a tool call. Use it for any file that already exists on disk, especially binary or large ones: run `curl -T <file> <url>` within ten minutes, and the file is committed to owner/repo at path. The link works once. An existing file is only replaced if overwrite is true."""
        uploads = getattr(self.ctx, "uploads", None)
        if uploads is None:
            raise ToolError("Upload links need MCP Octopus 1.1.0 or later.")
        cfg = self.ctx.config
        owner = owner or cfg.default_owner or None
        if owner is None:
            raise ToolError("owner is required: name the user or organisation, or set default_owner in the plugin settings.")
        self._check_owner(owner)
        try:
            fill_path("/repos/{owner}/{repo}/contents/{filepath}", {"owner": owner, "repo": repo, "filepath": path}, frozenset({"filepath"}))
        except GiteaError as e:
            raise ToolError(str(e)) from None
        target = {"owner": owner, "repo": repo, "path": path, "message": message or f"Upload {path}", "branch": branch, "overwrite": overwrite}
        url = uploads.create(target, max_bytes=cfg.max_upload_bytes)
        return json.dumps({"url": url, "method": "PUT", "command": f"curl --fail-with-body -sS -T FILE '{url}'", "max_bytes": cfg.max_upload_bytes,
                           "expires_in_seconds": 600, "destination": f"{owner}/{repo}/{path}"})

    async def receive_upload(self, target: dict[str, Any], data: bytes) -> dict[str, Any]:
        """Commit the bytes sent to an upload link. The destination was fixed and checked when the link was made."""
        url = fill_path("/repos/{owner}/{repo}/contents/{filepath}", {"owner": target["owner"], "repo": target["repo"], "filepath": target["path"]},
                        frozenset({"filepath"}))
        body: dict[str, Any] = {"message": target["message"], "content": base64.b64encode(data).decode()}
        if target["branch"]:
            body["branch"] = target["branch"]
        try:
            method = "POST"
            try:
                current = await self.gt.request("GET", url, query={"ref": target["branch"]})
            except GiteaError as e:
                if e.status != 404:
                    raise
            else:
                if not isinstance(current, dict) or current.get("type") != "file":
                    raise ToolError("That path is a folder or a link, not a file. Nothing was changed.")
                if not target["overwrite"]:
                    raise ToolError("A file already exists at that path. Ask for a new link with overwrite set to replace it.")
                method, body["sha"] = "PUT", current.get("sha")
            await self.gt.request(method, url, json_body=body, long=True)
        except GiteaError as e:
            raise ToolError(str(e)) from None
        return {"destination": f"{target['owner']}/{target['repo']}/{target['path']}", "size": len(data), "replaced": method == "PUT"}

    # --------------------------------------------------------------- meta tools (no single Gitea endpoint)
    async def get_server_info(self) -> str:
        """Describe this connector: plugin version, the Gitea commit its tools were built from, the Gitea version it is talking to, who it signs in as, and how many tools exist per tier."""
        cfg = self.ctx.config
        try:
            v = await self.gt.request("GET", "/version")
            live = v.get("version") if isinstance(v, dict) else None
        except GiteaError:
            live = None
        tiers: dict[str, int] = {}
        for o in OPS.values():
            tiers[o["tier"]] = tiers.get(o["tier"], 0) + 1
        return json.dumps({
            "plugin_version": VERSION, "built_from_gitea_commit": OPS_DOC["gitea_commit"], "built_from_gitea_commit_date": OPS_DOC["gitea_commit_date"],
            "gitea_version": said(live or "unknown", 40), "auth": "api_token" if cfg.api_token else "none (anonymous)",
            "default_owner": cfg.default_owner or None, "allowed_owners": cfg.allowed_owners,
            "tools_defined": len(OPS) + len(META), "tools_by_tier": tiers, "note": "Which tools are listed is decided by the owner's policy for this plugin.",
        })

    async def get_tool_manifest(self, tier: Literal["read", "write", "admin"] | None = None, tag: str | None = None, search: str | None = None, offset: int = 0, limit: int = 100) -> str:
        """List the tools this plugin defines with their tier, tag and the Gitea endpoint each calls, including tools the owner has not enabled. Filter by tier, by tag (repository, issue, organization, user, admin, package, notification, settings, miscellaneous) or by text in the name or path; the list is paged (limit at most 300)."""
        rows = [{"name": n, "tier": o["tier"], "method": o["method"], "path": o["path"], "tag": o["tag"]} for n, o in sorted(OPS.items())]
        rows += [{"name": n, "tier": t, "method": None, "path": None, "tag": "meta"} for n, t in sorted(META.items())]
        if tier:
            rows = [r for r in rows if r["tier"] == tier]
        if tag:
            rows = [r for r in rows if r["tag"] == tag]
        if search:
            q = search.casefold()
            rows = [r for r in rows if q in r["name"] or q in (r["path"] or "").casefold()]
        off, lim = max(0, offset), min(max(1, limit), 300)
        return json.dumps({"built_from_gitea_commit": OPS_DOC["gitea_commit"], "matching": len(rows), "offset": off, "returned": len(rows[off:off + lim]), "tools": rows[off:off + lim]})

    async def get_runtime_stats(self) -> str:
        """Counters since this connector loaded: requests sent to Gitea, errors, replies by HTTP status."""
        return json.dumps({"uptime_seconds": int(time.time() - self.started), **self.gt.stats})

    async def self_check(self) -> str:
        """Check the connection without changing anything: Gitea answers, which version, whether the token works and as which user, and whether the live API document is available for check_api_drift."""
        out: dict[str, Any] = {}
        try:
            v = await self.gt.request("GET", "/version")
            out["gitea_version"] = said(v.get("version") if isinstance(v, dict) else "unexpected reply", 40)
        except GiteaError as e:
            return json.dumps({"reachable": False, "problem": str(e)})
        out["reachable"] = True
        if self.ctx.config.api_token:
            try:
                u = await self.gt.request("GET", "/user")
                out["authenticated"] = True
                if isinstance(u, dict):
                    out["user"] = said(u.get("login", ""), 60)
                    out["is_site_admin"] = bool(u.get("is_admin"))
            except GiteaError as e:
                out.update({"authenticated": False, "auth_problem": str(e)})
        else:
            out["authenticated"] = False
            out["auth_note"] = "No api_token is set: only what is public can be read."
        try:
            await self.gt.request("GET", "/swagger.v1.json", api=False)
            out["api_document"] = "available"
        except GiteaError:
            out["api_document"] = "not served (check_api_drift needs it)"
        return json.dumps(out)

    async def check_api_drift(self) -> str:
        """Compare the live Gitea API document with the operations this plugin was built from: endpoints Gitea has that no tool covers (a newer Gitea), and tools whose endpoint this Gitea lacks (an older Gitea)."""
        try:
            spec = await self.gt.request("GET", "/swagger.v1.json", api=False)
        except GiteaError as e:
            raise ToolError("Gitea's API document is not available at /swagger.v1.json. " + str(e)) from None
        if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
            raise ToolError("Gitea's /swagger.v1.json did not return an API document.")
        live = {(m.upper(), _norm(p)) for p, v in spec["paths"].items() if isinstance(v, dict) for m in v if m.lower() in ("get", "post", "put", "delete", "patch")}
        mine = {(o["method"], _norm(o["path"])) for o in OPS.values()}
        return json.dumps({"built_from_gitea_commit": OPS_DOC["gitea_commit"],
                           "live_not_covered_count": len(live - mine), "live_not_covered": sorted(f"{m} {p}" for m, p in live - mine)[:200],
                           "covered_but_missing_here_count": len(mine - live), "covered_but_missing_here": sorted(f"{m} {p}" for m, p in mine - live)[:300],
                           "note": "Parameter names are ignored in the comparison. Tools built for a newer Gitea answer 404 on an older one."})


META: dict[str, str] = {"get_server_info": "read", "get_tool_manifest": "read", "get_runtime_stats": "read", "self_check": "read", "check_api_drift": "read", "create_upload_link": "write"}
# The helper tools say nothing a user of the instance wrote, so their output is not wrapped as untrusted. The generated tools' output is.
for _n, _t in META.items():
    _fn = GiteaPlugin.__dict__[_n]
    setattr(_fn, MARK, Meta("tool", _n, _t, False, inspect.getdoc(_fn)))


def build_class(default_owner: bool) -> type[GiteaPlugin]:
    """A subclass of GiteaPlugin with one method per operation. Built per load because the signatures depend on the settings."""
    ns: dict[str, Any] = {}
    for name, op in OPS.items():
        async def method(self, _n=name, **kw):  # noqa: ANN001
            return await self.call_op(_n, kw)

        method.__name__ = method.__qualname__ = name
        method.__signature__ = _signature(op, default_owner)  # type: ignore[attr-defined]
        method.__annotations__ = {}
        method.__doc__ = _describe(name, op)
        setattr(method, MARK, Meta("tool", name, op["tier"], True, _describe(name, op)))
        ns[name] = method
    return type("GiteaTools", (GiteaPlugin,), ns)


async def setup(host: PluginHost) -> None:
    ctx = host.context
    cfg = ctx.config
    http = httpx2.AsyncClient(verify=ssl_context(cfg.verify_tls, cfg.ca_certificate), timeout=httpx2.Timeout(float(cfg.timeout_seconds)),
                              follow_redirects=False, limits=httpx2.Limits(max_connections=8))
    await host.add_plugin(build_class(bool(cfg.default_owner))(ctx, http))  # no network work here: problems surface on use


async def teardown(host: PluginHost) -> None:
    plugin = next(iter(getattr(host, "_registered", [])), None)
    if plugin is not None:
        await plugin.gt.aclose()
