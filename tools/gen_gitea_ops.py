#!/usr/bin/env python3
"""Build plugins/gitea/operations.json from Gitea's own swagger document.

    python tools/gen_gitea_ops.py /path/to/gitea-checkout

It reads one file from that checkout, templates/swagger/v1-swagger.generated.json (the API document generated from Gitea's route comments),
and the checkout's git commit if it is a git checkout. The output is data only: one entry per operation with its endpoint, tier and
typed arguments. The plugin turns each entry into an MCP tool at load time. Run it again when Gitea's API moves, and read the diff.
"""

from __future__ import annotations

import json
import keyword
import re
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "plugins" / "gitea" / "operations.json"
SPEC = "templates/swagger/v1-swagger.generated.json"

# Left out because they do not fit a request and reply tool, or add nothing: text/plain request body, and the raw-text markdown renderer.
SKIP = {("POST", "/markdown/raw")}
# A POST that changes nothing: it renders the text it is given, or returns the files it is asked for (a POST only because the list of paths is long).
READ_POST = {("POST", "/markdown"), ("POST", "/markup"), ("POST", "/repos/{owner}/{repo}/file-contents")}

# Admin tier whatever the method (a read of these shows keys, tokens, hook targets, secrets or runner credentials, or is site administration).
ADMIN_ANY = re.compile(r"^/admin(/|$)|/hooks(/|$)|/keys(/|$)|/gpg_key|/applications(/|$)|/tokens(/|$)|/actions/(secrets|runners)(/|$)|/push_mirrors(/|$)")
# Admin tier when the method changes something: who may do what, moving or reaching out from the server, and anything that runs CI.
ADMIN_WRITE = re.compile(r"/collaborators(/|$)|/branch_protections(/|$)|/teams(/|$)|^/teams(/|$)|/members(/|$)|/transfer$|/actions/|^/repos/migrate$|/mirror-sync$|/rename$|"
                         r"^/repos/\{owner\}/\{repo\}$|^/orgs/\{org\}$|/tag_protections(/|$)|^/user/blocks/|^/orgs/\{org\}/blocks/|^/user/emails$")
# Path arguments that are wildcards in Gitea's router (a branch, tag, ref or file path may contain slashes).
WILDCARD = {"filepath", "branch", "tag", "ref", "basehead", "archive", "head"}
RESERVED = {"self"}
# Where Gitea's own description of an argument is wrong or misleading, found by using the tool (the text here replaces it).
ARG_DESC_OVERRIDES = {
    ("repo_get_raw_file", "filepath"): "Path of the file in the repository, for example src/main.py (slashes are fine). Name the branch, tag or commit in ref; without it the default branch is used.",
    ("repo_get_raw_file_or_lfs", "filepath"): "Path of the file in the repository, for example src/main.py (slashes are fine). Name the branch, tag or commit in ref; without it the default branch is used.",
}
PY = {"integer": "int", "number": "float", "boolean": "bool", "string": "str", "array": "list", "object": "dict"}


def clean_desc(text: str | None, limit: int = 400) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= limit else t[: limit - 1] + "…"


def snake(op_id: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", op_id)
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", s)
    return re.sub(r"\W+", "_", s).strip("_").lower()


def ident(name: str, taken: set[str], prefix: str) -> str:
    base = re.sub(r"\W", "_", name)
    if not base or base[0].isdigit() or base.startswith("_") or keyword.iskeyword(base) or base in RESERVED:
        base = f"{prefix}_{base.lstrip('_')}"
    arg, n = base, 2
    while arg in taken:
        arg, n = f"{prefix}_{base}" if n == 2 else f"{prefix}_{base}{n}", n + 1
    return arg


def pytype(schema: dict) -> str:
    return PY.get(schema.get("type") or "", "any")


class Resolver:
    def __init__(self, defs: dict):
        self.defs = defs

    def __call__(self, s: dict) -> dict:
        seen = 0
        while "$ref" in s and seen < 10:
            s, seen = self.defs[s["$ref"].rsplit("/", 1)[-1]], seen + 1
        return s


def tier_of(method: str, path: str, tag: str) -> str:
    if (method, path) in READ_POST:
        return "read"
    if method == "DELETE" or tag == "admin" or ADMIN_ANY.search(path):
        return "admin"
    if method == "GET":
        return "read"
    return "admin" if ADMIN_WRITE.search(path) else "write"


def build(repo: Path) -> dict:
    spec = json.loads((repo / SPEC).read_text())
    res = Resolver(spec.get("definitions", {}))
    out: dict[str, dict] = {}
    for path, item in sorted(spec["paths"].items()):
        for m, op in item.items():
            method = m.upper()
            if method not in ("GET", "POST", "PUT", "PATCH", "DELETE") or (method, path) in SKIP:
                continue
            name = snake(op["operationId"])
            if name in out:
                sys.exit(f"duplicate tool name {name}")
            taken: set[str] = set()
            args: list[dict] = []
            for prm in list(item.get("parameters", [])) + list(op.get("parameters", [])):
                loc = prm["in"]
                if loc not in ("path", "query"):
                    continue
                sch = prm if "type" in prm else res(prm.get("schema", {}))
                arg = ident(prm["name"], taken, loc)
                taken.add(arg)
                a = {"arg": arg, "in": loc, "name": prm["name"], "type": pytype(sch), "required": bool(prm.get("required")) or loc == "path", "desc": clean_desc(prm.get("description"))}
                if sch.get("enum"):
                    a["enum"] = sch["enum"]
                if (name, prm["name"]) in ARG_DESC_OVERRIDES:
                    a["desc"] = ARG_DESC_OVERRIDES[(name, prm["name"])]
                if loc == "path" and prm["name"] in WILDCARD:
                    a["wildcard"] = True
                args.append(a)
            mode = "none"
            for prm in op.get("parameters", []):
                if prm["in"] == "body":
                    sch = res(prm["schema"])
                    props = sch.get("properties")
                    if sch.get("type") != "object" or not props:
                        sys.exit(f"{name}: body is not an object with properties; handle it or add it to SKIP")
                    mode = "json"
                    req = set(sch.get("required", []))
                    for pname, ps in props.items():
                        ps = res(ps) if "$ref" in ps else ps
                        arg = ident(pname, taken, "body")
                        taken.add(arg)
                        a = {"arg": arg, "in": "body", "name": pname, "type": pytype(ps), "required": pname in req, "desc": clean_desc(ps.get("description"))}
                        if ps.get("enum"):
                            a["enum"] = ps["enum"]
                        args.append(a)
                elif prm["in"] == "formData":
                    mode = "upload"
            if mode == "upload":
                args += [
                    {"arg": "filename", "in": "upload", "name": "filename", "type": "str", "required": True, "desc": "Name for the uploaded file."},
                    {"arg": "content", "in": "upload", "name": "content", "type": "str", "required": True, "desc": "The file content: plain text, or base64 when encoding is base64."},
                    {"arg": "encoding", "in": "upload", "name": "encoding", "type": "str", "required": False, "enum": ["utf-8", "base64"], "desc": "utf-8 (default) or base64 for binary data."},
                ]
            tag = (op.get("tags") or [""])[0]
            out[name] = {"method": method, "path": path, "tier": tier_of(method, path, tag), "tag": tag, "mode": mode,
                         "summary": clean_desc(op.get("summary"), 300), "args": args}
    try:
        commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        when = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%cs"], capture_output=True, text=True, check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        commit = when = "unknown"
    return {"source": "Gitea's swagger document (see NOTICE.md)", "gitea_commit": commit, "gitea_commit_date": when, "tools": dict(sorted(out.items()))}


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    data = build(Path(sys.argv[1]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    tiers: dict[str, int] = {}
    for t in data["tools"].values():
        tiers[t["tier"]] = tiers.get(t["tier"], 0) + 1
    print(f"{len(data['tools'])} tools, gitea {data['gitea_commit'][:10]} ({data['gitea_commit_date']}), tiers {tiers}, {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main()
