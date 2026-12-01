"""dockhand: full access to a Dockhand (Docker/Podman fleet manager) server, one MCP tool per API operation. Design: docs/DESIGN-dockhand.md."""

from __future__ import annotations

import base64
import binascii
import inspect
import json
import re
import time
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx2
from mcpopus.plugin import MARK, BaseModel, Field, Meta, Plugin, PluginHost, SecretStr, ToolError
from pydantic import field_validator

from .client import Dockhand, DockhandError, Settings, check_base_url, fill_path, said, ssl_context

VERSION = "0.1.1"
OPS_FILE = Path(__file__).with_name("operations.json")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
PYTYPES: dict[str, Any] = {"int": int, "float": float, "bool": bool, "str": str, "list": list[Any], "dict": dict[str, Any], "any": Any}
ENV_BODY_KEYS = ("envId", "environmentId")

INSTRUCTIONS = (
    "Dockhand manages Docker and Podman hosts, called environments. Almost every container, stack, image, network and volume tool takes `env`, the environment id: "
    "call list_environments first. Stacks are addressed by name, containers by id or name. Tools that deploy, pull or scan run to the end and return the result. "
    "Binary results come back as base64. Tools are grouped by risk: read tools change nothing; write tools change state; admin tools delete things, run code in containers, "
    "or change users, roles, settings and secrets. Only the tools the owner enabled are listed."
)


def load_operations() -> dict[str, Any]:
    return json.loads(OPS_FILE.read_text())


OPS_DOC = load_operations()
OPS: dict[str, dict[str, Any]] = OPS_DOC["tools"]


class Config(BaseModel):
    base_url: str = Field(description="Dockhand address, for example http://dockhand.local:3000 (no path, no credentials)")
    api_token: SecretStr | None = Field(None, description="A Dockhand API token (profile, API tokens; starts with dh_), sent as a Bearer token. Preferred: it works with accounts that use two-factor sign-in and needs no login. It acts as the user who made it, so make it for a dedicated user with only the roles needed (Community edition tokens carry full access)")
    username: str = Field("", description="Only if there is no api_token: the Dockhand user to sign in as (a session is opened and renewed). Accounts with two-factor sign-in cannot be used this way")
    password: SecretStr | None = Field(None, description="The password for username")
    verify_tls: bool = Field(True, description="Check the server certificate for https. Turn off only on a trusted network, and prefer ca_certificate")
    ca_certificate: str = Field("", max_length=20_000, description="Extra certificate authority in PEM form, for a private certificate. Leave empty for a public certificate")
    default_environment_id: int | None = Field(None, ge=0, description="Environment used when a tool call names none. Leave empty to require env on every call")
    allowed_environment_ids: list[int] = Field([], description="If not empty, calls naming any other environment are refused (one id per line). A guard on what this connector asks for, not isolation: use Dockhand roles for that")
    timeout_seconds: int = Field(30, ge=3, le=300, description="Seconds to wait on ordinary requests")
    long_timeout_seconds: int = Field(300, ge=10, le=3600, description="Seconds to wait on requests that change things or run a job (deploy, pull, scan, backup, prune, exec)")
    max_response_bytes: int = Field(4_000_000, ge=100_000, le=100_000_000, description="Largest text or JSON reply accepted from Dockhand")
    max_binary_bytes: int = Field(5_000_000, ge=100_000, le=100_000_000, description="Largest file or archive reply accepted (it is returned base64-encoded, a third larger)")
    max_upload_bytes: int = Field(10_000_000, ge=1_000, le=200_000_000, description="Largest image tar or uploaded file accepted from the AI client (before base64 decoding)")
    instructions: str = Field("", max_length=4000, description="Text shown to the AI client with this connector (for example which environment to prefer). Do not put secrets here")

    @field_validator("base_url", "username", "ca_certificate", mode="before")
    @classmethod
    def _trim(cls, v):
        return v.strip() if isinstance(v, str) else v

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return check_base_url(v)

    @field_validator("api_token", "password")
    @classmethod
    def _secret(cls, v):
        if v is None:
            return v
        raw = v.get_secret_value().strip()
        if not raw:
            return None
        if _CTRL.search(raw):
            raise ValueError("must not contain line breaks or control characters")
        return v

    @field_validator("api_token")
    @classmethod
    def _token(cls, v):
        if v is not None and re.search(r"\s", v.get_secret_value().strip()):
            raise ValueError("must be the token only: no spaces or line breaks (copy the whole token)")
        return v

    @field_validator("ca_certificate")
    @classmethod
    def _ca(cls, v: str) -> str:
        if v:
            import ssl

            try:
                ssl.create_default_context().load_verify_locations(cadata=v)
            except (ssl.SSLError, ValueError):
                raise ValueError("must be one or more PEM certificates (-----BEGIN CERTIFICATE-----)") from None
        return v

    @field_validator("allowed_environment_ids", mode="before")
    @classmethod
    def _ids(cls, v):
        return [int(str(x).strip()) for x in v if str(x).strip() != ""] if isinstance(v, list) else v


def _annotation(a: dict[str, Any], optional: bool) -> Any:
    base = PYTYPES[a["type"]]
    if a.get("enum") and all(isinstance(x, (str, int)) and not isinstance(x, bool) for x in a["enum"]):
        base = Literal[tuple(a["enum"])]  # type: ignore[valid-type]
    ann = base | None if optional else base
    desc = a.get("desc") or ""
    if a["in"] == "body":
        desc = (desc + " " if desc else "") + "(request body field)"
    return Annotated[ann, Field(description=desc or a["name"])]


def _signature(op: dict[str, Any], default_env: bool) -> inspect.Signature:
    params = [inspect.Parameter("self", inspect.Parameter.POSITIONAL_OR_KEYWORD)]
    required, optional = [], []
    for a in op["args"]:
        is_req = a["required"] and not (default_env and a["in"] == "query" and a["name"] == "env")
        p = inspect.Parameter(a["arg"], inspect.Parameter.KEYWORD_ONLY, default=inspect.Parameter.empty if is_req else None, annotation=_annotation(a, not is_req))
        (required if is_req else optional).append(p)
    return inspect.Signature(params + required + optional, return_annotation=str)


def _describe(name: str, op: dict[str, Any]) -> str:
    return f"{op['summary'] or name.replace('_', ' ')}. [{op['method']} {op['path']}]"


class DockhandPlugin(Plugin):
    """The tools are added to a subclass of this at setup time, one per entry of operations.json."""

    def __init__(self, ctx, http: httpx2.AsyncClient) -> None:
        super().__init__(ctx)
        self.dh = Dockhand(http, self._settings, ctx.logger)
        self.started = time.time()
        self.instructions = " ".join(x for x in (INSTRUCTIONS, (ctx.config.instructions or "").strip()) if x)

    def _settings(self) -> Settings:
        c = self.ctx.config
        return Settings(c.base_url, c.api_token.get_secret_value().strip() if c.api_token else "", c.username, c.password.get_secret_value() if c.password else "",
                        float(c.timeout_seconds), float(c.long_timeout_seconds), c.max_response_bytes, c.max_binary_bytes)

    # ------------------------------------------------------------ dispatch
    def _check_env(self, value: Any) -> None:
        allowed = self.ctx.config.allowed_environment_ids
        if allowed and value is not None and value not in allowed:
            raise ToolError("That environment is not allowed by this connector's allowed_environment_ids setting.")

    async def call_op(self, name: str, kw: dict[str, Any]) -> Any:
        op = OPS[name]
        cfg = self.ctx.config
        path_vals: dict[str, Any] = {}
        query: dict[str, Any] = {}
        body: dict[str, Any] = {}
        raw_body: bytes | None = None
        files: dict[str, Any] | None = None
        form: dict[str, Any] = {}
        upload: dict[str, Any] = {}
        json_body: Any = None
        for a in op["args"]:
            v = kw.get(a["arg"])
            if a["in"] == "query" and a["name"] == "env" and v is None:
                v = cfg.default_environment_id
                if v is None and a["required"]:
                    raise ToolError("env is required: name the environment id (list_environments shows them), or set default_environment_id in the plugin settings.")
            if v is None:
                continue
            if a["in"] == "path":
                path_vals[a["name"]] = v
            elif a["in"] == "query":
                if a["name"] == "env":
                    self._check_env(v)
                query[a["name"]] = v
            elif a["in"] == "body":
                if a["name"] in ENV_BODY_KEYS:
                    self._check_env(v)
                body[a["name"]] = v
            elif a["in"] == "body-all":
                json_body = v
            elif a["in"] == "tar":
                raw_body = self._decode(v, "tar_base64")
            elif a["in"] == "upload":
                upload[a["name"]] = v
        if op["mode"] == "json":
            json_body = body
        elif op["mode"] == "json-free" and json_body is None:
            json_body = {}
        if op["mode"] == "upload":
            data = upload["content"].encode() if upload.get("encoding", "utf-8") == "utf-8" else self._decode(upload["content"], "content")
            if len(data) > cfg.max_upload_bytes:
                raise ToolError("The file is larger than the max_upload_bytes setting allows.")
            files = {"files": (upload["filename"], data, "application/octet-stream")}
            if upload.get("owner"):
                form["owner"] = upload["owner"]
        accept = "text/event-stream" if "stream" in op["path"] else "application/json"
        try:
            return await self.dh.request(op["method"], fill_path(op["path"], path_vals), query=query, json_body=json_body, raw_body=raw_body,
                                         content_type="application/x-tar" if raw_body is not None else None, form=form, files=files, accept=accept,
                                         long=op["method"] != "GET" or op["tier"] != "read")
        except DockhandError as e:
            raise ToolError(str(e)) from None

    def _decode(self, text: str, what: str) -> bytes:
        try:
            data = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            raise ToolError(f"{what} is not valid base64.") from None
        if len(data) > self.ctx.config.max_upload_bytes:
            raise ToolError("The data is larger than the max_upload_bytes setting allows.")
        return data

    async def _whoami(self) -> dict[str, Any]:
        """Who the credentials sign in as, from the profile endpoint (which honours a Bearer token; the session endpoint does not)."""
        p = await self.dh.request("GET", "/api/profile")
        if not isinstance(p, dict) or "username" not in p:
            raise DockhandError("Dockhand did not say who the credentials belong to. Check that base_url points at Dockhand.")
        return {"user": said(p.get("username", ""), 60) or None, "is_admin": p.get("isAdmin")}

    async def _get(self, path: str, **query: Any) -> Any:
        try:
            return await self.dh.request("GET", path, query=query)
        except DockhandError as e:
            raise ToolError(str(e)) from None

    # --------------------------------------------------------------- meta tools (no single Dockhand endpoint)
    async def get_server_info(self) -> str:
        """Describe this connector: plugin and bundled API version, the Dockhand version it is talking to, how it signs in, and how many tools exist per tier."""
        cfg = self.ctx.config
        try:
            log = await self.dh.request("GET", "/api/changelog")
            live = log[0].get("version") if isinstance(log, list) and log and isinstance(log[0], dict) else None
        except DockhandError:
            live = None
        tiers: dict[str, int] = {}
        for o in OPS.values():
            tiers[o["tier"]] = tiers.get(o["tier"], 0) + 1
        return json.dumps({
            "plugin_version": VERSION, "bundled_api_version": OPS_DOC["dockhand_api_version"], "dockhand_version": said(live or "unknown", 40),
            "auth": "api_token" if cfg.api_token else "session login" if cfg.username else "none",
            "default_environment_id": cfg.default_environment_id, "allowed_environment_ids": cfg.allowed_environment_ids,
            "tools_defined": len(OPS) + len(META), "tools_by_tier": tiers, "note": "Which tools are listed is decided by the owner's policy for this plugin.",
        })

    async def get_tool_manifest(self) -> str:
        """List every tool this plugin defines with its tier, tag and the Dockhand endpoint it calls (including tools the owner has not enabled)."""
        rows = [{"name": n, "tier": o["tier"], "method": o["method"], "path": o["path"], "tag": o["tag"]} for n, o in sorted(OPS.items())]
        rows += [{"name": n, "tier": t, "method": None, "path": None, "tag": "meta"} for n, t in sorted(META.items())]
        return json.dumps({"bundled_api_version": OPS_DOC["dockhand_api_version"], "count": len(rows), "tools": rows})

    async def get_runtime_stats(self) -> str:
        """Counters since this connector loaded: requests sent to Dockhand, errors, sign-ins, replies by HTTP status."""
        return json.dumps({"uptime_seconds": int(time.time() - self.started), **self.dh.stats})

    async def self_check(self) -> str:
        """Check the connection without changing anything: Dockhand answers, the credentials work, how many environments exist, and whether the live API document is available for check_api_drift."""
        out: dict[str, Any] = {}
        try:
            h = await self.dh.request("GET", "/api/health")
            out["health"] = said(h.get("status") if isinstance(h, dict) else "unexpected reply", 40)
        except DockhandError as e:
            return json.dumps({"health": "unreachable", "problem": str(e)})
        try:
            s = await self.dh.request("GET", "/api/auth/session")  # public, and it only recognises browser sessions, so it says nothing about a token
            out["auth_enabled"] = s.get("authEnabled") if isinstance(s, dict) else None
        except DockhandError:
            out["auth_enabled"] = None
        try:
            who = await self._whoami()
            out.update({"authenticated": True, "user": who["user"], "is_admin": who["is_admin"]})
        except DockhandError as e:
            if out.get("auth_enabled") is False:
                out["authenticated"] = "not required (Dockhand has authentication off)"
            else:
                out.update({"authenticated": False, "auth_problem": str(e)})
        try:
            envs = await self.dh.request("GET", "/api/environments")
            if isinstance(envs, list):
                out["environments"] = [{"id": e.get("id"), "name": said(e.get("name", ""), 60)} for e in envs[:50] if isinstance(e, dict)]
        except DockhandError as e:
            out["environments_problem"] = str(e)
        try:
            await self.dh.request("GET", "/api/docs")
            out["api_docs"] = "available"
        except DockhandError:
            out["api_docs"] = "off (Dockhand serves it only with FEAT_API_DOCS=true); check_api_drift needs it"
        return json.dumps(out)

    async def validate_config(self) -> str:
        """Test the credentials. With a username and password this really signs in (Dockhand records a session and an audit entry); with an API token it reads the current session."""
        cfg = self.ctx.config
        try:
            if not cfg.api_token:
                await self.dh.login()
            who = await self._whoami()
        except DockhandError as e:
            raise ToolError(str(e)) from None
        return json.dumps({"ok": True, "mode": "api_token" if cfg.api_token else "session login", **who})

    async def check_api_drift(self) -> str:
        """Compare the live Dockhand API document (needs FEAT_API_DOCS=true on Dockhand) with the operations this plugin was built from: endpoints Dockhand has that no tool covers, and tools whose endpoint is gone."""
        try:
            spec = await self.dh.request("GET", "/api/docs")
        except DockhandError as e:
            raise ToolError("Dockhand's API document is not available. Set FEAT_API_DOCS=true on the Dockhand container to serve it. " + str(e)) from None
        if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
            raise ToolError("Dockhand's /api/docs did not return an OpenAPI document.")
        live = {(m.upper(), p) for p, v in spec["paths"].items() if isinstance(v, dict) for m in v if m.lower() in ("get", "post", "put", "delete", "patch")}
        mine = {(o["method"], o["path"]) for o in OPS.values()}
        return json.dumps({"dockhand_api_version": said((spec.get("info") or {}).get("version", "unknown"), 40), "bundled_api_version": OPS_DOC["dockhand_api_version"],
                           "live_not_covered": sorted(f"{m} {p}" for m, p in live - mine)[:200], "covered_but_gone": sorted(f"{m} {p}" for m, p in mine - live)[:200]})


META: dict[str, str] = {"get_server_info": "read", "get_tool_manifest": "read", "get_runtime_stats": "read", "self_check": "read", "check_api_drift": "read", "validate_config": "write"}
# Meta tools say nothing a person's containers or registries wrote, so their output is not wrapped as untrusted. The generated tools' output is.
for _n, _t in META.items():
    _fn = DockhandPlugin.__dict__[_n]
    setattr(_fn, MARK, Meta("tool", _n, _t, False, inspect.getdoc(_fn)))


def build_class(default_env: bool) -> type[DockhandPlugin]:
    """A subclass of DockhandPlugin with one method per operation. Built per load because the signatures depend on the settings."""
    ns: dict[str, Any] = {}
    for name, op in OPS.items():
        async def method(self, _n=name, **kw):  # noqa: ANN001
            return await self.call_op(_n, kw)

        method.__name__ = method.__qualname__ = name
        method.__signature__ = _signature(op, default_env)  # type: ignore[attr-defined]
        method.__annotations__ = {}
        method.__doc__ = _describe(name, op)
        setattr(method, MARK, Meta("tool", name, op["tier"], True, _describe(name, op)))
        ns[name] = method
    return type("DockhandTools", (DockhandPlugin,), ns)


async def setup(host: PluginHost) -> None:
    ctx = host.context
    cfg = ctx.config
    http = httpx2.AsyncClient(verify=ssl_context(cfg.verify_tls, cfg.ca_certificate), timeout=httpx2.Timeout(float(cfg.timeout_seconds)),
                              follow_redirects=False, limits=httpx2.Limits(max_connections=8))
    await host.add_plugin(build_class(cfg.default_environment_id is not None)(ctx, http))  # no network work here: problems surface on use


async def teardown(host: PluginHost) -> None:
    plugin = next(iter(getattr(host, "_registered", [])), None)
    if plugin is not None:
        await plugin.dh.aclose()
