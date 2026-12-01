"""Dockhand access: one HTTP call per tool, with a Bearer API token or a session login.

Messages raised as DockhandError are safe to show the model. They name a setting or say what to check. Text Dockhand sent in an error is
passed on only after it is cleaned, shortened and labelled (see `said`), because it can carry text from a registry, a container or a git remote.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import ssl
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote, urlsplit

import httpx2

AUTH_PAUSE = 60.0
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BIDI = re.compile("[‪-‮⁦-⁩​-‏﻿]")
SESSION_COOKIE = "dockhand_session"


class DockhandError(Exception):
    """A failure whose message is safe to show."""


@dataclass(frozen=True)
class Settings:
    base_url: str
    token: str
    username: str
    password: str
    timeout: float
    long_timeout: float
    max_response_bytes: int
    max_binary_bytes: int


def ssl_context(verify: bool, ca_pem: str) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if ca_pem:
        ctx.load_verify_locations(cadata=ca_pem)
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def check_base_url(url: str) -> str:
    u = url.strip()
    parts = urlsplit(u)
    if parts.scheme not in ("http", "https") or not parts.hostname or "://" not in u:
        raise ValueError("must start with http:// or https:// and name the host, for example http://dockhand.local:3000")
    if parts.username or parts.password or parts.query or parts.fragment or any(c.isspace() for c in u):
        raise ValueError("must not contain credentials, spaces, a query or a fragment")
    return u.rstrip("/")


def _tls(exc: BaseException | None) -> bool:
    n = 0
    while exc is not None and n < 6:
        if isinstance(exc, ssl.SSLError):
            return True
        exc = exc.__cause__ or exc.__context__
        n += 1
    return False


def said(value: Any, limit: int = 240) -> str:
    """Text Dockhand sent, made safe to quote: no control or direction characters, one line, shortened."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    text = re.sub(r"\s+", " ", _BIDI.sub("", _CTRL.sub(" ", text))).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def segment(value: Any) -> str:
    """One path segment, percent-encoded so it cannot add a slash, a dot-segment or a query."""
    s = str(value)
    if not s or s in (".", "..") or _CTRL.search(s):
        raise DockhandError("A path argument is empty or not usable.")
    return quote(s, safe="")


def fill_path(template: str, values: dict[str, Any]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: segment(values[m.group(1)]), template)


def _query_value(v: Any) -> str:
    return "true" if v is True else "false" if v is False else str(v)


def parse_sse(text: str) -> list[Any]:
    """The data of each Server-Sent Event, parsed as JSON when it is JSON."""
    events: list[Any] = []
    for block in re.split(r"\r?\n\r?\n", text):
        data = [ln[5:].lstrip() for ln in block.splitlines() if ln.startswith("data:")]
        if not data:
            continue
        raw = "\n".join(data)
        try:
            events.append(json.loads(raw))
        except ValueError:
            events.append(raw)
    return events


class Dockhand:
    def __init__(self, http: httpx2.AsyncClient, get_settings: Callable[[], Settings], logger) -> None:
        self._http = http
        self._get = get_settings  # called per request so a changed setting applies at once
        self._log = logger
        self._cookie = ""
        self._blocked_until = 0.0
        self.user = ""  # the username, known only after the plugin signs in itself
        self._refusals = 0  # credential refusals in a row; one 401 can be an endpoint that wants a browser session, not a bad token
        self._lock = asyncio.Lock()
        self.stats: dict[str, Any] = {"requests": 0, "errors": 0, "logins": 0, "by_status": {}}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ----------------------------------------------------------------- auth
    def _refused(self, why: str = "") -> DockhandError:
        self._blocked_until = time.monotonic() + AUTH_PAUSE
        self._cookie = ""
        return DockhandError("Dockhand refused the credentials. Check api_token (or username and password) in the plugin settings; the token may have expired or been revoked."
                             + why + f" Calls are paused for {int(AUTH_PAUSE)} seconds.")

    def _blocked(self) -> None:
        if time.monotonic() < self._blocked_until:
            raise DockhandError(f"Dockhand refused the credentials a moment ago. Check the plugin settings. Calls are paused for up to {int(AUTH_PAUSE)} seconds.")

    async def login(self, s: Settings | None = None) -> dict[str, Any]:
        """Sign in with the username and password (not used with an API token). Returns Dockhand's answer."""
        s = s or self._get()
        if not s.username or not s.password:
            raise DockhandError("No credentials are set. Add an api_token (recommended) or a username and password in the plugin settings, unless Dockhand has authentication off.")
        self.stats["logins"] += 1
        try:
            r = await self._http.post(f"{s.base_url}/api/auth/login", content=json.dumps({"username": s.username, "password": s.password}).encode(),
                                      headers={"Content-Type": "application/json", "Accept": "application/json"}, timeout=httpx2.Timeout(s.timeout))
        except httpx2.HTTPError as e:
            raise self._unreachable(e) from None
        if r.status_code in (400, 401, 403, 429):
            raise self._refused(" Accounts with two-factor authentication cannot sign in this way: use an api_token." if r.status_code != 429 else " Dockhand is rate limiting sign-ins.")
        if r.status_code >= 400:
            raise DockhandError(f"Dockhand could not sign in (status {r.status_code}).")
        try:
            data = r.json()
        except ValueError:
            data = {}
        if isinstance(data, dict) and data.get("requiresMfa"):
            raise self._refused(" This account needs a second factor, which cannot be given here: use an api_token.")
        cookie = r.cookies.get(SESSION_COOKIE) or ""
        if not cookie:
            m = re.search(rf"{SESSION_COOKIE}=([^;]+)", r.headers.get("set-cookie", ""))
            cookie = m.group(1) if m else ""
        if not cookie:
            raise DockhandError("Dockhand accepted the sign-in but sent no session. Check that base_url points at Dockhand.")
        self._cookie = cookie
        u = data.get("user") if isinstance(data, dict) else None
        self.user = str(u.get("username", "")) if isinstance(u, dict) else ""
        return data if isinstance(data, dict) else {}

    def _headers(self, s: Settings, accept: str, content_type: str | None) -> dict[str, str]:
        h = {"Accept": accept}
        if content_type:
            h["Content-Type"] = content_type
        if s.token:
            h["Authorization"] = f"Bearer {s.token}"
        elif self._cookie:
            h["Cookie"] = f"{SESSION_COOKIE}={self._cookie}"
        return h

    # ---------------------------------------------------------------- errors
    def _unreachable(self, e: BaseException) -> DockhandError:
        if isinstance(e, httpx2.TimeoutException):
            return DockhandError("Dockhand did not answer in time. The operation may still be running there: check before repeating it. See the timeout settings.")
        if isinstance(e, httpx2.UnsupportedProtocol):
            return DockhandError("The base_url setting is not usable: it must start with http:// or https://.")
        if isinstance(e, httpx2.ConnectError):
            if _tls(e):
                return DockhandError("Dockhand's certificate was not accepted. Check base_url, or set ca_certificate for a private certificate authority.")
            return DockhandError("Cannot connect to Dockhand. Check the base_url setting and that Dockhand is running and reachable from this host.")
        self._log.warning("dockhand request failed: %s", type(e).__name__)
        return DockhandError("Cannot reach Dockhand (the connection failed). Check the base_url setting.")

    @staticmethod
    def _http_error(status: int, body: bytes) -> DockhandError:
        detail = ""
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                detail = said(data.get("error") or data.get("message") or "")
        except ValueError:
            pass
        hints = {400: "Dockhand rejected the arguments", 403: "The Dockhand account may not do that (a permission or environment access is missing)",
                 404: "Dockhand has no such item or route (check the id, the env, and that Dockhand is the version this plugin was built for)",
                 409: "That conflicts with the current state", 422: "Dockhand could not process the arguments", 429: "Dockhand is rate limiting this client",
                 500: "Dockhand failed while handling the request", 501: "Dockhand does not support that on this environment",
                 502: "Dockhand could not reach the Docker host or agent", 503: "Dockhand or the Docker host is unavailable", 504: "Dockhand timed out talking to the Docker host"}
        head = hints.get(status, "Dockhand rejected the request")
        return DockhandError(f"{head} (status {status})." + (f" Dockhand said (untrusted text): {detail}" if detail else ""))

    # --------------------------------------------------------------- request
    async def request(self, method: str, path: str, *, query: dict[str, Any] | None = None, json_body: Any = None, raw_body: bytes | None = None,
                      content_type: str | None = None, form: dict[str, Any] | None = None, files: dict[str, tuple[str, bytes]] | None = None,
                      accept: str = "application/json", long: bool = False, _retry: bool = True) -> Any:
        self._blocked()
        s = self._get()
        if not s.token and not self._cookie and (s.username or s.password):
            async with self._lock:
                if not self._cookie:
                    await self.login(s)
        params = {k: _query_value(v) for k, v in (query or {}).items() if v is not None}
        kw: dict[str, Any] = {}
        ctype = None
        if json_body is not None:
            kw["content"], ctype = json.dumps(json_body, ensure_ascii=False).encode(), "application/json"
        elif raw_body is not None:
            kw["content"], ctype = raw_body, content_type or "application/octet-stream"
        elif files is not None:
            kw["files"], kw["data"] = files, {k: str(v) for k, v in (form or {}).items() if v is not None}
        elif method in ("POST", "PUT", "PATCH"):
            kw["content"], ctype = b"{}", "application/json"  # some handlers read a body even when nothing is sent
        headers = self._headers(s, accept, ctype)
        timeout = httpx2.Timeout(s.long_timeout if long else s.timeout)
        self.stats["requests"] += 1
        try:
            async with self._http.stream(method, f"{s.base_url}{path}", params=params, headers=headers, timeout=timeout, **kw) as r:
                status = r.status_code
                ctype_in = r.headers.get("content-type", "").split(";")[0].strip().lower()
                cap = s.max_response_bytes if (ctype_in.startswith("text/") or "json" in ctype_in or ctype_in == "text/event-stream") else s.max_binary_bytes
                raw = bytearray()
                over = False
                async for chunk in r.aiter_bytes():
                    raw += chunk
                    if len(raw) > cap:
                        over = True
                        break
        except httpx2.HTTPError as e:
            self.stats["errors"] += 1
            raise self._unreachable(e) from None
        by = self.stats["by_status"]
        by[str(status)] = by.get(str(status), 0) + 1
        if status < 400:
            self._refusals = 0
        if status == 401:
            if s.token or not _retry or not (s.username and s.password):
                self._refusals += 1
                if self._refusals >= 2:
                    self._refusals = 0
                    raise self._refused()
                raise DockhandError("Dockhand refused the credentials for this request (status 401). If other calls work, this endpoint needs a browser session rather than an API token "
                                    f"(seen with Dockhand's profile endpoint). A second refusal in a row pauses all calls for {int(AUTH_PAUSE)} seconds.")
            self._cookie = ""
            return await self.request(method, path, query=query, json_body=json_body, raw_body=raw_body, content_type=content_type, form=form, files=files,
                                      accept=accept, long=long, _retry=False)
        if status in (301, 302, 303, 307, 308):
            raise DockhandError("Dockhand redirected the request. Check the base_url setting (http versus https, or a missing port), and that it is not a login page.")
        if status >= 400:
            self.stats["errors"] += 1
            raise self._http_error(status, bytes(raw))
        if over:
            kind = "binary" if cap == s.max_binary_bytes else "text"
            raise DockhandError(f"Dockhand's reply is larger than the {'max_binary_bytes' if kind == 'binary' else 'max_response_bytes'} setting allows ({cap} bytes). Nothing was changed by the size limit.")
        return self._decode(status, ctype_in, bytes(raw))

    @staticmethod
    def _decode(status: int, ctype: str, raw: bytes) -> Any:
        if not raw:
            return {"ok": True, "status": status}
        if ctype == "text/event-stream":
            events = parse_sse(raw.decode("utf-8", "replace"))
            for ev in events:
                if isinstance(ev, dict) and (ev.get("type") == "error" or (ev.get("success") is False and ev.get("error"))):
                    raise DockhandError(f"The operation failed. Dockhand said (untrusted text): {said(ev.get('error') or ev.get('message') or ev)}")
            return {"stream": True, "event_count": len(events), "last_event": events[-1] if events else None, "events": events[-40:]}
        if "json" in ctype or (not ctype and raw[:1] in (b"{", b"[")):
            try:
                return json.loads(raw)
            except ValueError:
                raise DockhandError("Dockhand sent JSON that could not be read. Check that base_url points at Dockhand, not a proxy page.") from None
        if ctype.startswith("text/") or ctype in ("application/yaml", "application/x-yaml", "application/xml"):
            return raw.decode("utf-8", "replace")
        return {"binary": True, "content_type": ctype or "unknown", "size": len(raw), "base64": base64.b64encode(raw).decode()}
