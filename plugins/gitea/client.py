"""Gitea access: one HTTP call per tool, with an access token.

Messages raised as GiteaError are safe to show the model. They name a setting or say what to check. Text Gitea sent in an error is
passed on only after it is cleaned, shortened and labelled (see `said`), because it can carry text a user of the instance wrote.
"""

from __future__ import annotations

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


class GiteaError(Exception):
    """A failure whose message is safe to show. `status` is Gitea's HTTP status when the failure is a reply from Gitea."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Settings:
    base_url: str
    token: str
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
    """Gitea's address. A path is allowed because Gitea can be served under one (https://example.com/gitea)."""
    u = url.strip()
    parts = urlsplit(u)
    if parts.scheme not in ("http", "https") or not parts.hostname or "://" not in u:
        raise ValueError("must start with http:// or https:// and name the host, for example https://git.example.com")
    if parts.username or parts.password or parts.query or parts.fragment or any(c.isspace() for c in u):
        raise ValueError("must not contain credentials, spaces, a query or a fragment")
    if parts.path.rstrip("/").endswith("/api/v1"):
        raise ValueError("is the address of Gitea itself, without /api/v1 (the plugin adds it)")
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
    """Text Gitea sent, made safe to quote: no control or direction characters, one line, shortened."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    text = re.sub(r"\s+", " ", _BIDI.sub("", _CTRL.sub(" ", text))).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def segment(value: Any) -> str:
    """One path segment, percent-encoded so it cannot add a slash, a dot-segment or a query."""
    s = str(value)
    if not s or s in (".", "..") or _CTRL.search(s):
        raise GiteaError("is empty, is . or .., or contains control characters")
    return quote(s, safe="")


def wildcard(value: Any) -> str:
    """A path argument Gitea's router treats as a wildcard (a branch, tag, ref or file path): its slashes stay, but every part is encoded and none may be empty, . or .."""
    s = str(value)
    if _CTRL.search(s) or s.startswith("/") or s.endswith("/"):
        raise GiteaError("starts or ends with a slash, or contains control characters")
    return "/".join(segment(part) for part in s.split("/"))


def fill_path(template: str, values: dict[str, Any], wildcards: frozenset[str] = frozenset()) -> str:
    def one(m: re.Match) -> str:
        name = m.group(1)
        try:
            return wildcard(values[name]) if name in wildcards else segment(values[name])
        except GiteaError as e:  # say which argument, and why; the value itself is not repeated
            extra = " (a path may contain slashes, but no empty part and no . or .. part)" if name in wildcards else ""
            raise GiteaError(f"The {name} argument is not usable: it {e}{extra}. Nothing was sent.") from None

    return re.sub(r"\{(\w+)\}", one, template)


def _query_value(v: Any) -> Any:
    if isinstance(v, (list, tuple)):
        return [_query_value(x) for x in v]  # sent as repeated parameters
    return "true" if v is True else "false" if v is False else str(v)


class Gitea:
    def __init__(self, http: httpx2.AsyncClient, get_settings: Callable[[], Settings], logger) -> None:
        self._http = http
        self._get = get_settings  # called per request so a changed setting applies at once
        self._log = logger
        self._blocked_until = 0.0
        self.stats: dict[str, Any] = {"requests": 0, "errors": 0, "by_status": {}}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---------------------------------------------------------------- errors
    def _refused(self, s: Settings) -> GiteaError:
        if not s.token:
            return GiteaError("Gitea wants a sign-in for that (status 401). Set api_token in the plugin settings.")
        self._blocked_until = time.monotonic() + AUTH_PAUSE
        return GiteaError("Gitea refused the access token (status 401). Check api_token in the plugin settings; the token may have expired or been deleted. "
                          f"Calls are paused for {int(AUTH_PAUSE)} seconds.")

    def _blocked(self) -> None:
        if time.monotonic() < self._blocked_until:
            raise GiteaError(f"Gitea refused the access token a moment ago. Check the plugin settings. Calls are paused for up to {int(AUTH_PAUSE)} seconds.")

    def _unreachable(self, e: BaseException) -> GiteaError:
        if isinstance(e, httpx2.TimeoutException):
            return GiteaError("Gitea did not answer in time. The operation may still have happened there: check before repeating it. See the timeout settings.")
        if isinstance(e, httpx2.UnsupportedProtocol):
            return GiteaError("The base_url setting is not usable: it must start with http:// or https://.")
        if isinstance(e, httpx2.ConnectError):
            if _tls(e):
                return GiteaError("Gitea's certificate was not accepted. Check base_url, or set ca_certificate for a private certificate authority.")
            return GiteaError("Cannot connect to Gitea. Check the base_url setting and that Gitea is running and reachable from this host.")
        self._log.warning("gitea request failed: %s", type(e).__name__)
        return GiteaError("Cannot reach Gitea (the connection failed). Check the base_url setting.")

    @staticmethod
    def _http_error(status: int, body: bytes) -> GiteaError:
        detail = ""
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                detail = said(data.get("message") or data.get("error") or "")
        except ValueError:
            pass
        hints = {400: "Gitea rejected the arguments", 403: "The Gitea account or its token may not do that (a permission, a token scope or a repository setting is missing)",
                 404: "Gitea has no such item or route, or the account cannot see it (check the names, and that Gitea is the version this plugin was built for)",
                 405: "Gitea does not allow that method here", 409: "That conflicts with the current state", 410: "That is gone",
                 413: "Gitea says the request is too large", 422: "Gitea could not process the arguments", 423: "That is locked",
                 429: "Gitea is rate limiting this client", 500: "Gitea failed while handling the request", 501: "Gitea does not support that",
                 502: "Gitea or a proxy in front of it is not answering", 503: "Gitea is unavailable", 504: "Gitea timed out"}
        head = hints.get(status, "Gitea rejected the request")
        return GiteaError(f"{head} (status {status})." + (f" Gitea said (untrusted text): {detail}" if detail else ""), status)

    # --------------------------------------------------------------- request
    async def request(self, method: str, path: str, *, query: dict[str, Any] | None = None, json_body: Any = None, files: dict[str, Any] | None = None,
                      accept: str = "application/json", long: bool = False, api: bool = True) -> Any:
        """`path` is relative to /api/v1 unless api is False (the swagger document is served from the root)."""
        self._blocked()
        s = self._get()
        params = {k: _query_value(v) for k, v in (query or {}).items() if v is not None}
        kw: dict[str, Any] = {}
        headers = {"Accept": accept}
        if s.token:
            headers["Authorization"] = f"token {s.token}"
        if json_body is not None:
            kw["content"] = json.dumps(json_body, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        elif files is not None:
            kw["files"] = files
        timeout = httpx2.Timeout(s.long_timeout if long else s.timeout)
        url = f"{s.base_url}{'/api/v1' if api else ''}{path}"
        self.stats["requests"] += 1
        try:
            async with self._http.stream(method, url, params=params, headers=headers, timeout=timeout, **kw) as r:
                status = r.status_code
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                cap = s.max_response_bytes if (ctype.startswith("text/") or "json" in ctype) else s.max_binary_bytes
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
        if status == 401:
            self.stats["errors"] += 1
            raise self._refused(s)
        if status in (301, 302, 303, 307, 308):
            raise GiteaError("Gitea redirected the request. Check the base_url setting (http versus https, a missing path prefix), or the repository or user may have been renamed: use its new name.")
        if status >= 400:
            self.stats["errors"] += 1
            raise self._http_error(status, bytes(raw))
        if over:
            which = "max_binary_bytes" if cap == s.max_binary_bytes else "max_response_bytes"
            raise GiteaError(f"Gitea's reply is larger than the {which} setting allows ({cap} bytes). Nothing was changed by the size limit.")
        return self._decode(status, ctype, bytes(raw))

    @staticmethod
    def _decode(status: int, ctype: str, raw: bytes) -> Any:
        if not raw:
            return {"ok": True, "status": status}
        if "json" in ctype or (not ctype and raw[:1] in (b"{", b"[")):
            try:
                return json.loads(raw)
            except ValueError:
                raise GiteaError("Gitea sent JSON that could not be read. Check that base_url points at Gitea, not a proxy page.") from None
        if ctype.startswith("text/") or ctype in ("application/yaml", "application/x-yaml", "application/xml"):
            return raw.decode("utf-8", "replace")
        return {"binary": True, "content_type": ctype or "unknown", "size": len(raw), "base64": base64.b64encode(raw).decode()}
