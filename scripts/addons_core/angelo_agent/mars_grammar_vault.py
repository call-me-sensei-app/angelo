# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-13 (GRAMMAR-VAULT): Content-addressed SQLite + BM25/trigram parametric APVM macro vault.

Pure Python standard library (``sqlite3``, ``ast``, ``hashlib``; zero ``bpy``, cross-platform across
macOS, Windows, and Linux). Every stored macro is verified against APVM-Lite AST safety rules BEFORE
insertion, content-addressed by SHA-256, searchable in <2ms via BM25 + character trigrams, and
instantiated into safe APVM snippets and compiled operation lists.
"""

import ast
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path

from . import apvm_lite, perf_flags

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}\Z")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class VaultSecurityError(apvm_lite.ApvmError):
    """Raised when a macro source fails APVM-Lite AST safety verification."""


class VaultDisabledError(apvm_lite.ApvmError):
    """Raised when ANGELO_MARS_VAULT is explicitly disabled."""


def default_vault_path():
    """Return cross-platform user cache path for a persistent GrammarVault SQLite database."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Angelo" / "grammar_vault.sqlite3"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "Angelo" / "grammar_vault.sqlite3"
    return Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "angelo" / "grammar_vault.sqlite3"


def validate_macro_source(source):
    """Parse and verify macro source with APVM-Lite AST safety rules; returns ``ast.Module``."""
    if (not isinstance(source, str) or not source.strip()
            or len(source) > apvm_lite.MAX_SCRIPT_CHARS
            or any(ord(c) < 32 and c not in "\n\r\t" for c in source)):
        raise VaultSecurityError(f"Macro source must be printable text (<= {apvm_lite.MAX_SCRIPT_CHARS} chars)")
    try:
        tree = ast.parse(source, filename="<vault_macro>", mode="exec")
    except SyntaxError as exc:
        raise VaultSecurityError(f"Macro syntax error: {exc.msg}", lineno=exc.lineno) from None
    try:
        apvm_lite._validate_ast(tree)
    except apvm_lite.ApvmError as exc:
        raise VaultSecurityError(str(exc), lineno=exc.lineno) from None
    return tree


def _compute_content_id(source, params_schema):
    blob = json.dumps({"source": source.strip(), "params_schema": params_schema or {}},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _infer_build_defaults(tree):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "build":
            args, defs = [a.arg for a in node.args.args], node.args.defaults
            off, schema = len(args) - len(defs), {}
            for idx, nm in enumerate(args):
                if idx >= off:
                    try: schema[nm] = {"default": ast.literal_eval(defs[idx - off])}
                    except (ValueError, TypeError): schema[nm] = {}
                else:
                    schema[nm] = {"required": True}
            return True, schema
    return False, {}


def _format_apvm_literal(value, label="param"):
    if value is None or isinstance(value, bool): return repr(value)
    if isinstance(value, int): return str(value)
    if isinstance(value, float):
        if not math.isfinite(value): raise ValueError(f"Parameter {label!r} must be finite")
        return repr(round(value, 6))
    if isinstance(value, str):
        if len(value) > 256 or any(ord(c) < 32 for c in value): raise ValueError(f"Parameter {label!r} string invalid")
        return repr(value)
    if isinstance(value, (list, tuple)):
        if len(value) > 64: raise ValueError(f"Parameter {label!r} sequence exceeds 64 items")
        inner = ", ".join(_format_apvm_literal(x, label) for x in value)
        return (f"({inner},)" if len(value) == 1 else f"({inner})") if isinstance(value, tuple) else f"[{inner}]"
    raise ValueError(f"Unsupported parameter type for {label!r}: {type(value).__name__}")


def _tokenize(text): return _TOKEN_RE.findall(str(text or "").lower().replace("_", " ").replace("-", " "))
def _trigrams(text):
    clean = " " + " ".join(_tokenize(text)) + " "
    return {clean[i:i + 3] for i in range(len(clean) - 2)} if len(clean) >= 3 else set()


def _schema(*items):
    out = {}
    for item in items:
        nm, tp, dflt = item[0], item[1], item[2]
        spec = {"type": tp, "default": dflt}
        if len(item) >= 5:
            spec["min"], spec["max"] = item[3], item[4]
        out[nm] = spec
    return out


# Core Parametric Primitives Pack (6 universal CAD / architectural building blocks).
CORE_PARAMETRIC_MACROS = (
    {
        "name": "fluted_column", "domain": "ARCHITECTURE",
        "tags": ("column", "pillar", "fluted", "classical", "architecture", "plinth", "capital"),
        "params_schema": _schema(
            ("name", "str", "Column"), ("radius", "float", 0.35, 0.05, 5.0), ("height", "float", 3.6, 0.5, 30.0),
            ("flutes", "int", 12, 6, 32), ("flute_depth", "float", 0.025, 0.0, 0.25),
            ("at", "vec3", [0.0, 0.0, 0.0]), ("mat_color", "str", "#D8D2C5"),
        ),
        "source": '''"""Classical fluted architectural column with plinth, torus base, entasis shaft, and capital."""
def build(name="Column", radius=0.35, height=3.6, flutes=12, flute_depth=0.025, at=(0.0, 0.0, 0.0), mat_color="#D8D2C5"):
    ox, oy, oz = at[0], at[1], at[2]
    stone = mat(f"{name}_Stone", color=mat_color, rough=0.72, metal=0.0)
    plinth_h, base_h, cap_h = height * 0.07, height * 0.05, height * 0.08
    shaft_h = max(0.2, height - plinth_h - base_h - cap_h)
    box(f"{name}_Plinth", (radius * 2.5, radius * 2.5, plinth_h), at=(ox, oy, oz + plinth_h * 0.5), mat=stone)
    torus(f"{name}_BaseRing", major=radius * 1.06, minor=base_h * 0.45, major_segs=32, minor_segs=12, at=(ox, oy, oz + plinth_h + base_h * 0.5), mat=stone)
    segs, rings, verts, faces, z0 = max(12, int(flutes) * 2), 3, [], [], oz + plinth_h + base_h
    ring_cs = [(cos(tau * si / segs), sin(tau * si / segs), 0.5 * (1.0 - cos(flutes * tau * si / segs))) for si in range(segs)]
    for ri in range(rings + 1):
        t = ri / rings
        r_base, f_amp, z = radius * (1.0 - 0.12 * t + 0.03 * sin(pi * t)), flute_depth * sin(pi * t), z0 + shaft_h * t
        for ca, sa, fl in ring_cs:
            rr = r_base - f_amp * fl
            verts.append((ox + rr * ca, oy + rr * sa, z))
    for ri in range(rings):
        r0, r1 = ri * segs, (ri + 1) * segs
        faces.extend([(r0 + si, r0 + (si + 1) % segs, r1 + (si + 1) % segs, r1 + si) for si in range(segs)])
    mesh(f"{name}_Shaft", verts=verts, faces=faces, mat=stone)
    top_z = z0 + shaft_h
    torus(f"{name}_Astragal", major=radius * 0.90, minor=radius * 0.06, major_segs=28, minor_segs=10, at=(ox, oy, top_z), mat=stone)
    cone(f"{name}_Echinus", r1=radius * 0.88, r2=radius * 1.18, h=cap_h * 0.55, segs=28, at=(ox, oy, top_z + cap_h * 0.28), mat=stone)
    box(f"{name}_Abacus", (radius * 2.45, radius * 2.45, cap_h * 0.45), at=(ox, oy, top_z + cap_h * 0.78), mat=stone)
''',
    },
    {
        "name": "stone_arch", "domain": "ARCHITECTURE",
        "tags": ("arch", "voussoir", "keystone", "masonry", "doorway", "architecture"),
        "params_schema": _schema(
            ("name", "str", "Arch"), ("span", "float", 2.4, 0.6, 20.0), ("rise", "float", 1.2, 0.3, 12.0),
            ("thickness", "float", 0.45, 0.1, 3.0), ("depth", "float", 0.5, 0.1, 4.0),
            ("voussoirs", "int", 11, 5, 25), ("pier_height", "float", 1.6, 0.0, 12.0),
            ("at", "vec3", [0.0, 0.0, 0.0]), ("mat_color", "str", "#C9BFA9"),
        ),
        "source": '''"""Masonry stone arch with flanking piers, radial voussoirs, and raised central keystone."""
def build(name="Arch", span=2.4, rise=1.2, thickness=0.45, depth=0.5, voussoirs=11, pier_height=1.6, at=(0.0, 0.0, 0.0), mat_color="#C9BFA9"):
    ox, oy, oz = at[0], at[1], at[2]
    masonry = mat(f"{name}_Stone", color=mat_color, rough=0.82, metal=0.0)
    rx = span * 0.5
    if pier_height > 0.01:
        px = rx + thickness * 0.5
        box(f"{name}_PierL", (thickness, depth, pier_height), at=(ox - px, oy, oz + pier_height * 0.5), mat=masonry)
        box(f"{name}_PierR", (thickness, depth, pier_height), at=(ox + px, oy, oz + pier_height * 0.5), mat=masonry)
        box(f"{name}_ImpostL", (thickness * 1.18, depth * 1.12, 0.12), at=(ox - px, oy, oz + pier_height + 0.06), mat=masonry)
        box(f"{name}_ImpostR", (thickness * 1.18, depth * 1.12, 0.12), at=(ox + px, oy, oz + pier_height + 0.06), mat=masonry)
    spring_z, count = oz + pier_height + (0.12 if pier_height > 0.01 else 0.0), max(5, int(voussoirs))
    mid, arc_step = count // 2, pi / count
    for i in range(count):
        ang, is_key = pi - (i + 0.5) * arc_step, (i == mid)
        k_rad = thickness * (0.55 if is_key else 0.5)
        w = (arc_step * (rx + rise) * 0.52) * (1.08 if is_key else 0.94)
        box(f"{name}_Voussoir_{i}", (w, depth * (1.12 if is_key else 1.0), thickness * (1.22 if is_key else 1.0)),
            at=(ox + (rx + k_rad) * cos(ang), oy, spring_z + (rise + k_rad) * sin(ang)), rot=(0.0, ang - pi * 0.5, 0.0), mat=masonry)
''',
    },
    {
        "name": "involute_gear", "domain": "MECHANICAL",
        "tags": ("gear", "cog", "involute", "mechanical", "cad", "transmission"),
        "params_schema": _schema(
            ("name", "str", "Gear"), ("teeth", "int", 10, 6, 64), ("module", "float", 0.08, 0.01, 1.0),
            ("thickness", "float", 0.14, 0.02, 2.0), ("bore_radius", "float", 0.12, 0.02, 4.0),
            ("at", "vec3", [0.0, 0.0, 0.0]), ("mat_color", "str", "#8E969E"),
        ),
        "source": '''"""Parametric extruded involute-profile spur gear with central shaft bore."""
def build(name="Gear", teeth=10, module=0.08, thickness=0.14, bore_radius=0.12, at=(0.0, 0.0, 0.0), mat_color="#8E969E"):
    ox, oy, oz = at[0], at[1], at[2]
    steel = mat(f"{name}_Steel", color=mat_color, rough=0.32, metal=0.92)
    z_cnt = max(6, int(teeth))
    pitch_r = 0.5 * module * z_cnt
    root_r, tip_r = max(bore_radius + 0.04, pitch_r - 1.15 * module), pitch_r + module
    bore, step, hz = min(bore_radius, root_r * 0.72), tau / z_cnt, thickness * 0.5
    ob, ot, ib, it_v = [], [], [], []
    for i in range(z_cnt):
        a0 = i * step
        for rr, df in ((root_r, 0.0), (root_r, 0.22), (tip_r, 0.34), (tip_r, 0.66)):
            ca, sa = cos(a0 + step * df), sin(a0 + step * df)
            rx, ry, bx, by = ox + rr * ca, oy + rr * sa, ox + bore * ca, oy + bore * sa
            ob.append((rx, ry, oz - hz)); ot.append((rx, ry, oz + hz))
            ib.append((bx, by, oz - hz)); it_v.append((bx, by, oz + hz))
    n, verts, faces = len(ob), ob + ot + ib + it_v, []
    for i in range(n):
        j = (i + 1) % n
        faces.extend(((i, j, n + j, n + i), (2 * n + j, 2 * n + i, 3 * n + i, 3 * n + j),
                      (n + i, n + j, 3 * n + j, 3 * n + i), (j, i, 2 * n + i, 2 * n + j)))
    mesh(f"{name}_Body", verts=verts, faces=faces, mat=steel)
''',
    },
    {
        "name": "spiral_stair", "domain": "ARCHITECTURE",
        "tags": ("stair", "spiral", "helical", "steps", "handrail", "architecture"),
        "params_schema": _schema(
            ("name", "str", "SpiralStair"), ("steps", "int", 14, 4, 40), ("inner_r", "float", 0.16, 0.05, 1.5),
            ("outer_r", "float", 1.1, 0.4, 6.0), ("height", "float", 3.2, 0.8, 18.0), ("turns", "float", 0.75, 0.25, 3.0),
            ("at", "vec3", [0.0, 0.0, 0.0]), ("mat_color", "str", "#A8896C"),
        ),
        "source": '''"""Helical spiral staircase with central newel column, radial treads, and vertical balusters."""
def build(name="SpiralStair", steps=14, inner_r=0.16, outer_r=1.1, height=3.2, turns=0.75, at=(0.0, 0.0, 0.0), mat_color="#A8896C"):
    ox, oy, oz = at[0], at[1], at[2]
    wood = mat(f"{name}_Wood", color=mat_color, rough=0.58, metal=0.0)
    iron = mat(f"{name}_Iron", color="#2C2F33", rough=0.4, metal=0.85)
    cnt = max(4, int(steps))
    cyl(f"{name}_Newel", r=inner_r, h=height + 0.9, segs=24, at=(ox, oy, oz + (height + 0.9) * 0.5), mat=iron)
    tread_len, tread_w = max(0.2, outer_r - inner_r), max(0.18, (tau * turns * outer_r) / cnt * 1.05)
    mid_r, post_r = inner_r + tread_len * 0.5, outer_r - 0.05
    for i in range(cnt):
        ang, z = tau * turns * (i / cnt), oz + height * ((i + 1) / cnt)
        box(f"{name}_Tread_{i}", (tread_len, tread_w, 0.06), at=(ox + mid_r * cos(ang), oy + mid_r * sin(ang), z), rot=(0.0, 0.0, ang), mat=wood)
        cyl(f"{name}_Baluster_{i}", r=0.018, h=0.92, segs=10, at=(ox + post_r * cos(ang), oy + post_r * sin(ang), z + 0.46), mat=iron)
''',
    },
    {
        "name": "radial_medallion", "domain": "ORNAMENT",
        "tags": ("medallion", "rosette", "radial", "ornament", "relief", "carving"),
        "params_schema": _schema(
            ("name", "str", "Medallion"), ("radius", "float", 0.6, 0.1, 5.0), ("petals", "int", 12, 4, 32),
            ("depth", "float", 0.08, 0.01, 0.8), ("at", "vec3", [0.0, 0.0, 0.0]), ("mat_color", "str", "#C8A96B"),
        ),
        "source": '''"""Sculpted radial rosette medallion with molded rim, petal array, and central boss."""
def build(name="Medallion", radius=0.6, petals=12, depth=0.08, at=(0.0, 0.0, 0.0), mat_color="#C8A96B"):
    ox, oy, oz = at[0], at[1], at[2]
    gilt = mat(f"{name}_Bronze", color=mat_color, rough=0.36, metal=0.78)
    cyl(f"{name}_Disc", r=radius, h=depth * 0.5, segs=36, at=(ox, oy, oz + depth * 0.25), mat=gilt)
    torus(f"{name}_Rim", major=radius * 0.94, minor=depth * 0.34, major_segs=36, minor_segs=12, at=(ox, oy, oz + depth * 0.55), mat=gilt)
    sphere(f"{name}_Boss", r=radius * 0.22, segs=24, rings=12, at=(ox, oy, oz + depth * 0.65), scale=(1.0, 1.0, 0.55), mat=gilt)
    cnt, pr, plen = max(4, int(petals)), radius * 0.54, radius * 0.30
    pw = max(0.03, (tau * pr / cnt) * 0.38)
    for i in range(cnt):
        ang = tau * i / cnt
        sphere(f"{name}_Petal_{i}", r=1.0, segs=12, rings=8, at=(ox + pr * cos(ang), oy + pr * sin(ang), oz + depth * 0.56), rot=(0.0, 0.0, ang), scale=(plen, pw, depth * 0.36), mat=gilt)
''',
    },
    {
        "name": "hanging_lantern", "domain": "LIGHTING",
        "tags": ("lantern", "lamp", "light", "pendant", "fixture", "chain"),
        "params_schema": _schema(
            ("name", "str", "Lantern"), ("radius", "float", 0.22, 0.06, 1.5), ("body_height", "float", 0.42, 0.12, 2.5),
            ("chain_links", "int", 5, 1, 16), ("at", "vec3", [0.0, 0.0, 2.4]),
            ("frame_color", "str", "#2A2B2E"), ("glow_color", "str", "#FFB85C"),
        ),
        "source": '''"""Suspended architectural pendant lantern with chain, frame mullions, emissive core, and point light."""
def build(name="Lantern", radius=0.22, body_height=0.42, chain_links=5, at=(0.0, 0.0, 2.4), frame_color="#2A2B2E", glow_color="#FFB85C"):
    ox, oy, oz = at[0], at[1], at[2]
    frame = mat(f"{name}_Frame", color=frame_color, rough=0.42, metal=0.88)
    glass = mat(f"{name}_Glass", color=glow_color, rough=0.18, metal=0.0, emission=glow_color, emission_strength=3.5)
    links = max(1, int(chain_links))
    canopy_z = oz + body_height * 0.5 + 0.14 + links * 0.085
    cyl(f"{name}_Canopy", r=radius * 0.45, h=0.04, segs=20, at=(ox, oy, canopy_z), mat=frame)
    for i in range(links):
        torus(f"{name}_Link_{i}", major=0.032, minor=0.008, major_segs=14, minor_segs=6, at=(ox, oy, canopy_z - 0.06 - i * 0.085), rot=(pi * 0.5, 0.0, (pi * 0.5) if (i % 2) else 0.0), mat=frame)
    cone(f"{name}_Cap", r1=radius * 1.15, r2=radius * 0.16, h=body_height * 0.36, segs=6, at=(ox, oy, oz + body_height * 0.62), mat=frame)
    cyl(f"{name}_Core", r=radius * 0.68, h=body_height * 0.84, segs=6, at=(ox, oy, oz), mat=glass)
    for k in range(6):
        ang = tau * k / 6.0
        cyl(f"{name}_Mullion_{k}", r=radius * 0.06, h=body_height * 0.92, segs=8, at=(ox + radius * 0.88 * cos(ang), oy + radius * 0.88 * sin(ang), oz), mat=frame)
    cone(f"{name}_Finial", r1=radius * 0.55, r2=0.015, h=body_height * 0.28, segs=6, at=(ox, oy, oz - body_height * 0.58), rot=(pi, 0.0, 0.0), mat=frame)
    light(f"{name}_Light", kind="POINT", energy=60.0, at=(ox, oy, oz), color=glow_color)
''',
    },
)


class GrammarVault:
    """Content-addressed SQLite + BM25/trigram searchable verified parametric APVM macro store."""

    def __init__(self, db_path=None, *, seed_core=True, environ=None):
        self.db_path = ":memory:" if db_path is None else os.fspath(db_path)
        self.environ, self._lock = environ, threading.RLock()
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._index, self._df, self._avg_dl = {}, {}, 1.0
        self._conn.executescript(
            "CREATE TABLE IF NOT EXISTS macros (name TEXT PRIMARY KEY, content_id TEXT NOT NULL,"
            "source TEXT NOT NULL, params_schema TEXT NOT NULL, tags TEXT NOT NULL, domain TEXT NOT NULL,"
            "doc TEXT NOT NULL, verified INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);"
            "CREATE INDEX IF NOT EXISTS idx_macros_domain ON macros(domain);"
            "CREATE INDEX IF NOT EXISTS idx_macros_cid ON macros(content_id);"
        )
        self._conn.commit()
        if seed_core:
            existing = {r["name"] for r in self._conn.execute("SELECT name FROM macros").fetchall()}
            for spec in CORE_PARAMETRIC_MACROS:
                if spec["name"] not in existing:
                    self.save_macro(spec["name"], spec["source"], params_schema=spec["params_schema"],
                                    tags=spec["tags"], domain=spec["domain"], verified=True, _refresh_index=False)
        self._rebuild_index()

    def __enter__(self): return self
    def __exit__(self, _exc_type, _exc, _tb): self.close(); return False

    def close(self):
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _row_to_dict(self, r):
        return {"name": r["name"], "content_id": r["content_id"], "source": r["source"],
                "params_schema": json.loads(r["params_schema"]), "tags": json.loads(r["tags"]),
                "domain": r["domain"], "doc": r["doc"], "verified": bool(r["verified"]),
                "created_at": r["created_at"], "updated_at": r["updated_at"]}

    def _rebuild_index(self):
        with self._lock:
            index, df, total_len = {}, {}, 0.0
            for row in self._conn.execute("SELECT * FROM macros").fetchall():
                rec, wtf = self._row_to_dict(row), {}
                for toks, w in ((_tokenize(rec["name"]), 3.0), ([t for g in rec["tags"] for t in _tokenize(g)], 2.5),
                                (_tokenize(rec["domain"]), 1.5), (_tokenize(rec["doc"]), 1.5),
                                ([t for k in rec["params_schema"] for t in _tokenize(k)], 1.0)):
                    for tok in toks: wtf[tok] = wtf.get(tok, 0.0) + w
                dl = sum(wtf.values()) or 1.0
                total_len += dl
                for tok in wtf: df[tok] = df.get(tok, 0) + 1
                trigs = _trigrams(" ".join([rec["name"], *rec["tags"], rec["domain"], rec["doc"]]))
                index[rec["name"]] = {"rec": rec, "tf": wtf, "dl": dl, "trigs": trigs}
            self._index, self._df, self._avg_dl = index, df, ((total_len / len(index)) if index else 1.0)

    def save_macro(self, name, source, *, params_schema=None, tags=(),
                   domain="GENERAL", verified=True, doc=None, _refresh_index=True):
        """Validate ``source`` via APVM AST safety rules, compute SHA-256 content ID, and upsert."""
        t0 = time.perf_counter()
        if not isinstance(name, str) or not _NAME_RE.match(name):
            raise ValueError(f"Invalid macro name {name!r}; must match [A-Za-z][A-Za-z0-9_-]{{0,63}}")
        tree = validate_macro_source(source)
        _has_build, inferred = _infer_build_defaults(tree)
        schema = {**inferred, **(params_schema if isinstance(params_schema, dict) else {})}
        clean_tags = sorted({str(t).strip().lower() for t in (tags or ()) if str(t).strip()})
        clean_domain = str(domain or "GENERAL").strip().upper()
        clean_doc = str(doc if doc is not None else (ast.get_docstring(tree) or "")).strip()
        cid, now = _compute_content_id(source, schema), time.time()
        with self._lock:
            prev = self._conn.execute("SELECT created_at FROM macros WHERE name = ?", (name,)).fetchone()
            self._conn.execute(
                "INSERT INTO macros (name,content_id,source,params_schema,tags,domain,doc,verified,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET content_id=excluded.content_id,"
                "source=excluded.source,params_schema=excluded.params_schema,tags=excluded.tags,"
                "domain=excluded.domain,doc=excluded.doc,verified=excluded.verified,updated_at=excluded.updated_at",
                (name, cid, source, json.dumps(schema, sort_keys=True), json.dumps(clean_tags),
                 clean_domain, clean_doc, 1 if verified else 0, prev["created_at"] if prev else now, now),
            )
            self._conn.commit()
        if _refresh_index:
            self._rebuild_index()
        perf_flags.record_since("mars_grammar_vault", t0, tool="save_macro",
                                extra={"name": name, "domain": clean_domain, "content_id": cid[:12]}, environ=self.environ)
        return {"name": name, "content_id": cid, "domain": clean_domain, "tags": clean_tags,
                "doc": clean_doc, "verified": bool(verified), "params_schema": schema}

    def get_macro(self, name):
        with self._lock:
            row = self._conn.execute("SELECT * FROM macros WHERE name = ?", (str(name),)).fetchone()
            return self._row_to_dict(row) if row is not None else None

    def list_macros(self, *, domain=None, verified_only=False):
        with self._lock:
            cl, p = ([], [])
            if domain: cl.append("domain = ?"); p.append(str(domain).strip().upper())
            if verified_only: cl.append("verified = 1")
            sql = "SELECT * FROM macros" + (f" WHERE {' AND '.join(cl)}" if cl else "") + " ORDER BY name"
            return [self._row_to_dict(r) for r in self._conn.execute(sql, p).fetchall()]

    def delete_macro(self, name):
        with self._lock:
            removed = self._conn.execute("DELETE FROM macros WHERE name = ?", (str(name),)).rowcount > 0
            self._conn.commit()
        if removed: self._rebuild_index()
        return removed

    def search_macros(self, query, *, domain=None, limit=8, verified_only=False):
        """Fast (<2ms) BM25 + character-trigram ranked retrieval over name/tags/domain/docstring."""
        t0 = time.perf_counter()
        if not perf_flags.mars_vault(self.environ):
            return []
        dom_filter = str(domain).strip().upper() if domain else None
        q_toks, q_trigs, q_low = _tokenize(query), _trigrams(query), str(query or "").strip().lower()
        with self._lock:
            n_docs, k1, b, scored = max(1, len(self._index)), 1.5, 0.75, []
            for entry in self._index.values():
                rec = entry["rec"]
                if (dom_filter and rec["domain"] != dom_filter) or (verified_only and not rec["verified"]):
                    continue
                if not q_toks and not q_trigs:
                    scored.append((1.0, rec))
                    continue
                bm25, tf_map, dl = 0.0, entry["tf"], entry["dl"]
                for qt in q_toks:
                    if (tf := tf_map.get(qt, 0.0)) > 0.0:
                        df_q = self._df.get(qt, 0)
                        idf = math.log(1.0 + (n_docs - df_q + 0.5) / (df_q + 0.5))
                        bm25 += idf * ((tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * dl / self._avg_dl)))
                trig_sim = (len(q_trigs & entry["trigs"]) / len(q_trigs)) if q_trigs else 0.0
                exact_bonus = 2.0 if (q_low and (q_low == rec["name"].lower() or q_low in rec["tags"])) else 0.0
                if (score := bm25 + 1.2 * trig_sim + exact_bonus) > 0.08:
                    scored.append((score, rec))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
        results = [
            {"name": r["name"], "content_id": r["content_id"], "domain": r["domain"], "tags": r["tags"],
             "doc": r["doc"], "verified": r["verified"], "params_schema": r["params_schema"], "score": round(s, 4)}
            for s, r in scored[: max(1, int(limit))]
        ]
        perf_flags.record_since("mars_grammar_vault", t0, tool="search_macros",
                                extra={"query": str(query)[:64], "hits": len(results)}, environ=self.environ)
        return results

    def instantiate_macro(self, name, /, *, compile_ops=True, optimize=True, environ=None, **kwargs):
        """Safely bind parameters, render APVM snippet, and compile macro into operations."""
        t0, env = time.perf_counter(), (self.environ if environ is None else environ)
        if not perf_flags.mars_vault(env): raise VaultDisabledError("GrammarVault is disabled via ANGELO_MARS_VAULT=0")
        macro = self.get_macro(name)
        if macro is None: raise KeyError(f"Macro {name!r} not found in GrammarVault")
        tree = validate_macro_source(macro["source"])
        has_build, inferred = _infer_build_defaults(tree)
        schema = {**inferred, **macro["params_schema"]}
        for k in kwargs:
            if not isinstance(k, str) or k.startswith("_") or (schema and k not in schema):
                raise ValueError(f"Unknown or forbidden parameter {k!r} for macro {name!r}")
        resolved = {}
        for pname, pspec in schema.items():
            if pname in kwargs: val = kwargs[pname]
            elif isinstance(pspec, dict) and "default" in pspec: val = pspec["default"]
            elif isinstance(pspec, dict) and pspec.get("required"):
                raise ValueError(f"Missing required parameter {pname!r} for macro {name!r}")
            else: continue
            if isinstance(pspec, dict) and isinstance(val, (int, float)) and not isinstance(val, bool):
                if ("min" in pspec and val < pspec["min"]) or ("max" in pspec and val > pspec["max"]):
                    raise ValueError(f"Parameter {pname!r}={val} out of bounds [{pspec.get('min')}, {pspec.get('max')}]")
            resolved[pname] = val
        if has_build:
            args_s = ", ".join(f"{k}={_format_apvm_literal(v, k)}" for k, v in resolved.items())
            snippet = f"{macro['source'].rstrip()}\nbuild({args_s})\n"
        else:
            hdr = "\n".join(f"{k} = {_format_apvm_literal(v, k)}" for k, v in resolved.items())
            snippet = f"{hdr}\n{macro['source'].rstrip()}\n" if hdr else f"{macro['source'].rstrip()}\n"
        program, meta, ops = None, {}, []
        if compile_ops:
            program, meta = apvm_lite.compile_script_with_meta(snippet, optimize=optimize, environ=env)
            ops = program["operations"] if "operations" in program else [
                op for ch in program.get("programs", ()) for op in ch.get("operations", ())
            ]
        perf_flags.record_since("mars_grammar_vault", t0, tool="instantiate_macro",
                                extra={"name": name, "ops": len(ops), "compiled": bool(compile_ops)}, environ=env)
        return {"name": name, "content_id": macro["content_id"], "params": resolved,
                "snippet": snippet, "program": program, "operations": ops, "meta": meta}
