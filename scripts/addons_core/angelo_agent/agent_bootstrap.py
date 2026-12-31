# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-command coding-agent bootstrap (``angelo init-agent``) and static schema generator
(``angelo schema --format json-schema|typescript|pyi``) (NO_NUMPY_OK, macOS/Windows/Linux).
"""

import json
import os
import sys
from pathlib import Path

from .blender_release import RELEASE
from .cli_client_support import find_angelo_lite

AGENT_SKILL_MD = """# Angelo 4.0.0 Coding-Agent Playbook

Use Angelo's unified 12-tool headless MCP (`--mode headless`, incl. `angelo_call_tool` for unlisted mode-supported tools) + `angelo-lite` for fast, low-token 3D authoring.

## Fast-Path Rules
1. **Parametric CAD / CSG -> GLB (<15 ms, zero Blender/GPU):** Use `angelo-lite cad` (`angelo_lite_cad` MCP tool) for boxes, cylinders, cones, spheres, tori, extrudes, revolves, and boolean CSG solids.
2. **Full 3D / Studios / Cycles / EEVEE:** Call `angelo_open_file(file="/abs/scene.blend")` once (returns the core+studio action card).
3. **Scene-as-Code Files (zero resend waste):** Save reusable programs as `.ang.json` (supporting `{"$include": "part.ang.json", "vars": {...}}`) and run `angelo_scene_program(file="/abs/part.ang.json")`, or compose with `import angelo_sdk`.
4. **Static Preflight (<5 ms):** Run `angelo_scene_program(mode="VALIDATE", ...)` (or `angelo check file.ang.json`) to catch all schema/alias/target mistakes in 1 pass before mutating.
5. **Single-Call Build + Assert + Save + Export:** Batch 1-128 ops + `on_error: "SKIP"|"COMMIT_PREFIX"` + `post: {save: true, checkpoint: "v1", assert: [{kind:"watertight"}, {kind:"grounded"}], export: {output:"out.glb", format:"GLB"}, render: {output:"hero.png", resolution:[1024,1024], samples:64}}`.
6. **Lean Context (`detail="delta"`):** Receipts default to delta mode with `$res_N` handles; inspect slices on demand via `angelo_query(kind="SLICE", ref="$res_N", path="...")`.
7. **Visual Debugging & Diffs:** Use `angelo_view(views=["ISO"], shading="LIT", annotate=["handles","axes","dimensions","grid"])` or `crop="B2"`, and `angelo_query(kind="SCENE_DIFF", against="v1")` / `angelo diff a.blend b.blend`.
8. **CI 3D Testing:** Run `angelo test scene.blend --spec checks.json` (exit 0 pass / 1 fail).
"""


def _resolve_install_paths(environ=None):
    env = os.environ if environ is None else environ
    agent_dir = Path(__file__).resolve().parent
    scripts_dir = agent_dir.parents[1]
    mcp_script = scripts_dir / "angelo" / "angelo_mcp.py"
    py_exe = Path(sys.executable).resolve()
    lite_bin = find_angelo_lite(env)
    return {
        "python": str(py_exe),
        "mcp_script": str(mcp_script),
        "angelo_lite": str(lite_bin) if lite_bin else "angelo-lite",
    }


def build_mcp_config(*, client="claude-code", environ=None):
    paths = _resolve_install_paths(environ)
    servers = {
        "angelo": {
            "command": paths["python"],
            "args": ["-I", paths["mcp_script"], "--mode", "headless", "--client", str(client)],
            "env": {"ANGELO_MCP_MODE": "headless"},
        },
        "angelo-lite": {
            "command": paths["angelo_lite"],
            "args": ["mcp"],
        },
    }
    return {"mcpServers": servers}


def init_agent(*, target="all", directory=".", client=None, environ=None, force=False):
    """Write ``.mcp.json`` and coding-agent skill/playbook files into ``directory``."""
    root = Path(directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    tgt = str(target or "all").strip().lower()
    if tgt not in {"claude", "codex", "antigravity", "cursor", "all"}:
        raise ValueError("target must be one of claude, codex, antigravity, cursor, all")

    written = []
    client_label = client or ("claude-code" if tgt in ("claude", "all") else tgt)
    mcp_cfg = build_mcp_config(client=client_label, environ=environ)

    def _write_json_merge(path: Path, cfg: dict):
        if path.is_file() and not force:
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    merged = dict(existing)
                    merged_servers = dict(existing.get("mcpServers") or {})
                    merged_servers.update(cfg.get("mcpServers") or {})
                    merged["mcpServers"] = merged_servers
                    cfg = merged
            except ValueError:
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        written.append(str(path))

    def _write_text(path: Path, content: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(str(path))

    if tgt in ("claude", "all"):
        _write_json_merge(root / ".mcp.json", mcp_cfg)
        _write_text(root / ".claude" / "skills" / "angelo" / "SKILL.md", AGENT_SKILL_MD)
    if tgt in ("codex", "all"):
        _write_text(root / "AGENTS.angelo.md", AGENT_SKILL_MD)
    if tgt in ("antigravity", "all"):
        _write_text(root / ".agent" / "skills" / "angelo" / "SKILL.md", AGENT_SKILL_MD)
    if tgt in ("cursor", "all"):
        _write_json_merge(root / ".cursor" / "mcp.json", mcp_cfg)
        _write_text(root / ".cursor" / "rules" / "angelo.mdc", AGENT_SKILL_MD)

    return {
        "ok": True,
        "target": tgt,
        "directory": str(root),
        "angelo_release": RELEASE,
        "written": written,
    }


def _json_type_to_ts(schema):
    if not isinstance(schema, dict):
        return "unknown"
    if "enum" in schema and isinstance(schema["enum"], list) and schema["enum"]:
        return " | ".join(json.dumps(v) for v in schema["enum"][:16])
    t = schema.get("type")
    if isinstance(t, list):
        return " | ".join(_json_type_to_ts({"type": x}) for x in t)
    if t == "string": return "string"
    if t in ("integer", "number"): return "number"
    if t == "boolean": return "boolean"
    if t == "null": return "null"
    if t == "array":
        return f"Array<{_json_type_to_ts(schema.get('items') or {})}>"
    if t == "object":
        return "Record<string, unknown>"
    return "unknown"


def _json_type_to_py(schema):
    if not isinstance(schema, dict):
        return "Any"
    if "enum" in schema and isinstance(schema["enum"], list) and schema["enum"]:
        lits = ", ".join(repr(v) for v in schema["enum"][:16])
        return f"Literal[{lits}]"
    t = schema.get("type")
    if isinstance(t, list):
        return " | ".join(_json_type_to_py({"type": x}) for x in t)
    if t == "string": return "str"
    if t == "integer": return "int"
    if t == "number": return "float"
    if t == "boolean": return "bool"
    if t == "null": return "None"
    if t == "array":
        return f"list[{_json_type_to_py(schema.get('items') or {})}]"
    if t == "object":
        return "dict[str, Any]"
    return "Any"


def generate_schema_text(fmt="json-schema"):
    """Generate static schema / TypeScript .d.ts / Python .pyi stubs from live OPERATION_SCHEMAS."""
    from . import action_schemas, action_signature_card, headless_mcp_contract

    norm = str(fmt or "json-schema").strip().lower()
    op_schemas = action_schemas.OPERATION_SCHEMAS
    kinds = sorted(op_schemas.keys())

    if norm == "json-schema":
        doc = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": f"Angelo {RELEASE} Headless Scene Program & Tool Contract",
            "headless_tools": headless_mcp_contract.build_headless_manifest_standalone()["tools"],
            "action_count": len(kinds),
            "actions": {
                k: {
                    "signature": action_signature_card.signature_for_kind(k),
                    "required": sorted(action_signature_card._param_object(op_schemas[k])[1]),
                    "parameters": action_signature_card._param_object(op_schemas[k])[0],
                }
                for k in kinds
            },
        }
        return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"

    if norm in ("typescript", "ts", "dts"):
        lines = [
            f"// Auto-generated Angelo {RELEASE} Scene Program TypeScript definitions ({len(kinds)} actions)",
            "export type AngeloTarget = string | null;",
            "",
        ]
        union_names = []
        for k in kinds:
            p_props, p_req, _ = action_signature_card._param_object(op_schemas[k])
            iface = "Op_" + "".join(part.capitalize() for part in k.split("_"))
            union_names.append(iface)
            lines.append(f"export interface {iface} {{")
            lines.append(f"  kind: {json.dumps(k)};")
            lines.append("  target?: AngeloTarget;")
            lines.append("  parameters?: {")
            for pk in sorted(p_props):
                opt = "" if pk in p_req else "?"
                lines.append(f"    {json.dumps(pk)}{opt}: {_json_type_to_ts(p_props[pk])};")
            lines.append("  };")
            lines.append("}")
        lines.append("")
        lines.append("export type AngeloOperation = " + " | ".join(union_names) + ";")
        return "\n".join(lines) + "\n"

    if norm in ("pyi", "python"):
        lines = [
            f"# Auto-generated Angelo {RELEASE} Scene Program Python typing stubs ({len(kinds)} actions)",
            "from typing import Any, Literal, TypedDict",
            "",
        ]
        for k in kinds:
            p_props, p_req, _ = action_signature_card._param_object(op_schemas[k])
            cls = "Params_" + "".join(part.capitalize() for part in k.split("_"))
            lines.append(f"class {cls}(TypedDict, total=False):")
            if not p_props:
                lines.append("    pass")
            else:
                for pk in sorted(p_props):
                    if pk.isidentifier():
                        lines.append(f"    {pk}: {_json_type_to_py(p_props[pk])}")
            lines.append("")
        lines.append("ACTION_KINDS: tuple[str, ...] = (" + ", ".join(repr(k) for k in kinds) + ",)")
        return "\n".join(lines) + "\n"

    raise ValueError(f"Unsupported schema format {fmt!r}: choose json-schema, typescript, or pyi")


def export_schema(fmt="json-schema", out_path=None):
    text = generate_schema_text(fmt)
    if out_path:
        dst = Path(out_path).resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding="utf-8")
        return {"ok": True, "format": fmt, "path": str(dst), "bytes": len(text.encode("utf-8"))}
    return {"ok": True, "format": fmt, "bytes": len(text.encode("utf-8")), "schema": text}
