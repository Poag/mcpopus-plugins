#!/usr/bin/env python3
"""Build plugins/dockhand/operations.json from a directory of reference data.

    python tools/gen_dockhand_ops.py /path/to/reference

It reads three files from that directory and nothing else:
  docs/dockhand-openapi.json          the OpenAPI document generated from Dockhand's own routes (pinned there)
  src/openapi/tool-endpoint-map.ts    tool name -> (method, path), so the tool names are stable
  src/utils/tool-policy.ts            which GET/POST tools are NOT read-only (side effects), ADR-0003 there

The output is data only: one entry per tool with its endpoint, tier, and typed arguments. The plugin turns each entry into an MCP
tool at load time. Run it again when the pin in that repository moves, and read the diff.
"""

from __future__ import annotations

import json
import keyword
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "plugins" / "dockhand" / "operations.json"

# Tags whose every tool changes who can do what, or reaches secrets, licences or the Dockhand install itself.
ADMIN_TAGS = {"auth", "users", "roles", "license", "settings", "self-update", "secret-providers", "hawser", "debug", "audit"}
# Anything that runs code in, or changes files inside, a container, or creates a container (bind mounts reach the host).
ADMIN_PATHS = re.compile(r"/exec(/|$)|/files/(upload|delete|chmod|chown|create|rename|write|save)|^/api/containers$|/prune|/terminal|/shell")
ADMIN_TOOLS = {"create_container", "update_container", "create_environment", "update_environment", "load_image", "push_image"}
# GET tools that run a command inside the user's container (tool-policy.ts says so): not reads, and as sensitive as exec.
EXEC_GET = {"get_container_shells", "get_container_top", "list_container_files", "get_container_file_content", "get_volume_file_content", "browse_volume", "export_volume"}
# Where Dockhand's own description of an argument is wrong, found by using the tool (the text here replaces it).
ARG_DESC_OVERRIDES = {
    ("tag_image", "id"): "Image ID (sha256:..., from GET /api/images). Dockhand rejects a name here with 400 Invalid image ID.",
    ("remove_image", "id"): "Image ID (sha256:..., from GET /api/images). Dockhand rejects a name here with 400 Invalid image ID.",
}
# Never given an argument of this name: the host passes keyword arguments and a Python method has self.
RESERVED = {"self"}

PY = {"integer": "int", "number": "float", "boolean": "bool", "string": "str", "array": "list", "object": "dict"}


def read_sets(policy_ts: str) -> tuple[set[str], set[str]]:
    def block(name: str) -> set[str]:
        m = re.search(rf"export const {name}[^=]*=\s*\[(.*?)\];", policy_ts, re.S)
        return set(re.findall(r"'([a-z_0-9]+)'", m.group(1))) if m else set()

    write_get, read_post = block("WRITE_GET_TOOLS"), block("READ_ONLY_POST_TOOLS")
    if not write_get or not read_post:
        sys.exit("could not read WRITE_GET_TOOLS / READ_ONLY_POST_TOOLS from tool-policy.ts: the file changed shape")
    return write_get, read_post


def pytype(schema: dict) -> str:
    return PY.get(schema.get("type") or "", "any")


def clean_desc(text: str | None, limit: int = 400) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= limit else t[: limit - 1] + "…"


def ident(name: str, taken: set[str], prefix: str) -> str:
    base = re.sub(r"\W", "_", name)
    if not base or base[0].isdigit() or base.startswith("_") or keyword.iskeyword(base) or base in RESERVED:
        base = f"{prefix}_{base.lstrip('_')}"
    arg = base
    if arg in taken:
        arg = f"{prefix}_{base}"
    n = 2
    while arg in taken:
        arg, n = f"{prefix}_{base}{n}", n + 1
    return arg


def build(repo: Path) -> dict:
    spec = json.loads((repo / "docs/dockhand-openapi.json").read_text())
    ts = (repo / "src/openapi/tool-endpoint-map.ts").read_text()
    tools = {n: (m, p) for n, m, p in re.findall(r'"(\w+)": \{ method: "(\w+)", path: "([^"]+)" \}', ts)}
    write_get, read_post = read_sets((repo / "src/utils/tool-policy.ts").read_text())
    if len(tools) < 300:
        sys.exit(f"only {len(tools)} tools found in tool-endpoint-map.ts: the file changed shape")

    out: dict[str, dict] = {}
    for name in sorted(tools):
        method, path = tools[name]
        op = spec["paths"][path][method.lower()]
        taken: set[str] = set()
        args: list[dict] = []
        for prm in op.get("parameters", []):
            if prm["in"] not in ("path", "query"):
                continue
            sch = prm.get("schema", {})
            arg = ident(prm["name"], taken, prm["in"])
            taken.add(arg)
            a = {"arg": arg, "in": prm["in"], "name": prm["name"], "type": pytype(sch), "required": bool(prm.get("required")) or prm["in"] == "path",
                 "desc": clean_desc(prm.get("description"))}
            if sch.get("enum"):
                a["enum"] = sch["enum"]
            if (name, prm["name"]) in ARG_DESC_OVERRIDES:
                a["desc"] = ARG_DESC_OVERRIDES[(name, prm["name"])]
            args.append(a)
        body = (op.get("requestBody") or {}).get("content", {})
        mode = "none"
        if "application/json" in body:
            sch = body["application/json"].get("schema", {})
            props = sch.get("properties")
            if props:
                mode = "json"
                req = set(sch.get("required", []))
                for pname, ps in props.items():
                    arg = ident(pname, taken, "body")
                    if arg in taken:  # the same name as a query argument (container "env" against ?env=)
                        arg = f"body_{arg}"
                    taken.add(arg)
                    a = {"arg": arg, "in": "body", "name": pname, "type": pytype(ps), "required": pname in req, "desc": clean_desc(ps.get("description"))}
                    if ps.get("enum"):
                        a["enum"] = ps["enum"]
                    args.append(a)
            else:
                mode = "json-free"
                args.append({"arg": "body", "in": "body-all", "name": "body", "type": "dict", "required": False, "desc": "The JSON request body (see the Dockhand API documentation)."})
        elif "application/x-tar" in body:
            mode = "tar"
            args.append({"arg": "tar_base64", "in": "tar", "name": "tar_base64", "type": "str", "required": True,
                         "desc": "The image tar (the output of docker save), base64-encoded. Limited by the plugin's max_upload_bytes."})
        elif "multipart/form-data" in body:
            mode = "upload"
            args += [
                {"arg": "filename", "in": "upload", "name": "filename", "type": "str", "required": True, "desc": "Name for the uploaded file."},
                {"arg": "content", "in": "upload", "name": "content", "type": "str", "required": True, "desc": "The file content: plain text, or base64 when encoding is base64."},
                {"arg": "encoding", "in": "upload", "name": "encoding", "type": "str", "required": False, "enum": ["utf-8", "base64"], "desc": "utf-8 (default) or base64 for binary data."},
                {"arg": "owner", "in": "upload", "name": "owner", "type": "str", "required": False,
                 "desc": 'Optional owner to chown the file to ("user", "user:group", "uid" or "uid:gid"); defaults to the container\'s configured user.'},
            ]
        # read / write / admin
        tags = op.get("tags", [])
        tier = "read" if (method == "GET" and name not in write_get) or name in read_post else "write"
        if tier == "write" and (method == "DELETE" or any(t in ADMIN_TAGS for t in tags) or ADMIN_PATHS.search(path) or name in ADMIN_TOOLS or name in EXEC_GET):
            tier = "admin"
        out[name] = {
            "method": method, "path": path, "tier": tier, "tag": (tags or [""])[0], "mode": mode,
            "summary": clean_desc(op.get("summary"), 300), "args": args,
        }
    return {
        "source": "Dockhand OpenAPI document, tool-to-endpoint table and read/write sets (see NOTICE.md)",
        "dockhand_api_version": spec["info"]["version"],
        "tools": out,
    }


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    data = build(Path(sys.argv[1]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=False) + "\n")
    tiers: dict[str, int] = {}
    for t in data["tools"].values():
        tiers[t["tier"]] = tiers.get(t["tier"], 0) + 1
    print(f"{len(data['tools'])} tools, API {data['dockhand_api_version']}, tiers {tiers}, {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main()
