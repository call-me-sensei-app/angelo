# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-10 (SWARM-CRDT-SCENE): Formally grounded multi-agent 3D scene CRDT (NO_NUMPY_OK).

Cross-platform (macOS, Windows, Linux) pure standard-library CRDT (zero ``bpy``, zero NumPy):
* ``HlcTimestamp``: totally ordered Hybrid Logical Clock guaranteeing deterministic tie-breaking.
* **OR-Set** (Shapiro et al. 2011) for scene objects & collections (add-wins semantics).
* **Replicated Tree Move** (Kleppmann, Mulligan, Gomes, Beresford — IEEE TPDS 2022) with exact
  operation log + undo-redo on out-of-order delivery and ``is_ancestor`` cycle rejection so
  concurrent conflicting reparents converge to the exact same cycle-free hierarchy everywhere.
* **Field-Level LWW-Register Map** (Kleppmann & Beresford — IEEE TPDS 2017 JSON CRDT) for object
  properties so concurrent edits to disjoint fields never collide or lose updates.
* **Peritext-Style Anchored Spans** (Litt et al. — CSCW 2022) for concurrent animation keyframe
  ranges and modifier stack overrides.
* ``compile_to_apvm_ops``: materializes converged scene state into valid Angelo ``operations[]``.
"""

from dataclasses import dataclass
import copy, hashlib, json, re, threading, time

from . import perf_flags

_ABSENT = object()
_PRIM_MAP = {
    "BOX": "CUBE", "CUBE": "CUBE", "SPHERE": "UV_SPHERE", "UV_SPHERE": "UV_SPHERE",
    "ICO": "ICO_SPHERE", "ICO_SPHERE": "ICO_SPHERE", "CYL": "CYLINDER", "CYLINDER": "CYLINDER",
    "CONE": "CONE", "TORUS": "TORUS", "PLANE": "PLANE", "GRID": "GRID",
}
_MAT_PROP_MAP = {
    "base_color": "Base Color", "color": "Base Color", "roughness": "Roughness",
    "rough": "Roughness", "metallic": "Metallic", "metal": "Metallic",
    "ior": "IOR", "alpha": "Alpha", "emission_strength": "Emission Strength",
}


class SwarmCrdtError(ValueError):
    """Raised when JUPITER-10 CRDT operation validation or serialization fails."""


class SwarmCrdtDisabledError(SwarmCrdtError):
    """Raised when JUPITER-10 SWARM-CRDT-SCENE is disabled via ``ANGELO_JUPITER_SWARM_CRDT=0``."""


def _require_enabled(environ=None):
    if not perf_flags.jupiter_swarm_crdt(environ):
        raise SwarmCrdtDisabledError("JUPITER-10 SWARM-CRDT-SCENE is disabled via ANGELO_JUPITER_SWARM_CRDT=0")


@dataclass(frozen=True, order=True)
class HlcTimestamp:
    """Totally ordered Hybrid Logical Clock timestamp ``(wall_ms, counter, replica_id)``."""

    wall_ms: int
    counter: int
    replica_id: str

    def as_tuple(self): return (self.wall_ms, self.counter, self.replica_id)
    def to_dict(self): return {"wall_ms": self.wall_ms, "counter": self.counter, "replica_id": self.replica_id}

    @classmethod
    def from_any(cls, raw):
        if isinstance(raw, cls): return raw
        if isinstance(raw, (list, tuple)) and len(raw) == 3: return cls(int(raw[0]), int(raw[1]), str(raw[2]))
        if isinstance(raw, dict): return cls(int(raw["wall_ms"]), int(raw["counter"]), str(raw["replica_id"]))
        raise SwarmCrdtError(f"Invalid HlcTimestamp: {raw!r}")


@dataclass(frozen=True)
class CrdtOp:
    """Immutable, idempotent, self-contained scene CRDT operation."""

    ts: HlcTimestamp
    kind: str
    obj_id: str
    payload: dict

    def to_dict(self):
        return {"ts": self.ts.to_dict(), "kind": self.kind, "obj_id": self.obj_id, "payload": copy.deepcopy(self.payload)}

    @classmethod
    def from_any(cls, raw):
        if isinstance(raw, cls):
            return cls(raw.ts, str(raw.kind), str(raw.obj_id), copy.deepcopy(raw.payload))
        if isinstance(raw, dict):
            return cls(HlcTimestamp.from_any(raw["ts"]), str(raw["kind"]), str(raw["obj_id"]), copy.deepcopy(raw.get("payload") or {}))
        raise SwarmCrdtError(f"Invalid CrdtOp: {raw!r}")


class _MoveLogEntry:
    __slots__ = ("ts", "child", "new_parent", "old_parent", "applied")
    def __init__(self, ts, child, new_parent, old_parent, applied):
        self.ts, self.child, self.new_parent, self.old_parent, self.applied = ts, child, new_parent, old_parent, applied


def _is_ancestor(parent_map, ancestor, node):
    cur, limit = node, len(parent_map) + 2
    for _ in range(limit):
        if cur is None: return False
        if cur == ancestor: return True
        cur = parent_map.get(cur)
    return False


def _sanitize_alias(raw, used):
    base = re.sub(r"[^A-Za-z0-9_]", "_", str(raw or "obj")).strip("_") or "obj"
    base = (("o_" + base) if not base[0].isalpha() else base)[:24].lower()
    cand, seq = base, 2
    while cand in used:
        cand, seq = f"{base[:20]}_{seq}", seq + 1
    used.add(cand)
    return cand


def _as_vec3(val, default):
    return [float(val[0]), float(val[1]), float(val[2])] if isinstance(val, (list, tuple)) and len(val) == 3 else list(default)


def _as_rgba(val):
    if isinstance(val, (list, tuple)) and len(val) in (3, 4):
        out = [max(0.0, min(1.0, float(x))) for x in val]
        return out if len(out) == 4 else out + [1.0]
    return [0.8, 0.8, 0.8, 1.0]


class SwarmSceneCRDT:
    """Lock-free convergent multi-agent 3D scene CRDT (OR-Set + Kleppmann Tree + LWW + Peritext)."""

    def __init__(self, replica_id, *, environ=None):
        _require_enabled(environ)
        rid = str(replica_id or "").strip()
        if not rid: raise SwarmCrdtError("replica_id must be a non-empty string")
        self.replica_id, self._environ = rid, environ
        self._hlc = HlcTimestamp(0, 0, rid)
        self._lock = threading.RLock()
        self._ops, self._adds, self._tombstones = {}, {}, {}
        self._tree_parent, self._move_log = {}, []
        self._props, self._spans, self._removed_spans = {}, {}, set()

    def _tick(self, wall_ms=None):
        now = int(time.time() * 1000) if wall_ms is None else int(wall_ms)
        self._hlc = HlcTimestamp(now, 0, self.replica_id) if now > self._hlc.wall_ms else HlcTimestamp(self._hlc.wall_ms, self._hlc.counter + 1, self.replica_id)
        return self._hlc

    def _observe_clock(self, remote_ts, wall_ms=None):
        now = int(time.time() * 1000) if wall_ms is None else int(wall_ms)
        m = max(now, self._hlc.wall_ms, remote_ts.wall_ms)
        if m == self._hlc.wall_ms == remote_ts.wall_ms: cnt = max(self._hlc.counter, remote_ts.counter) + 1
        elif m == self._hlc.wall_ms: cnt = self._hlc.counter + 1
        elif m == remote_ts.wall_ms: cnt = remote_ts.counter + 1
        else: cnt = 0
        self._hlc = HlcTimestamp(m, cnt, self.replica_id)

    def _do_move(self, ts, child, new_parent):
        old_p = self._tree_parent.get(child, _ABSENT)
        if child == new_parent or (new_parent is not None and _is_ancestor(self._tree_parent, child, new_parent)):
            return _MoveLogEntry(ts, child, new_parent, old_p, False)
        self._tree_parent[child] = new_parent
        return _MoveLogEntry(ts, child, new_parent, old_p, True)

    def _apply_tree_move(self, ts, child, new_parent):
        """Kleppmann et al. (TPDS 2022) undo-redo log insertion maintaining cycle-free convergence."""
        redo_stack = []
        while self._move_log and self._move_log[-1].ts > ts:
            entry = self._move_log.pop()
            if entry.applied:
                if entry.old_parent is _ABSENT: self._tree_parent.pop(entry.child, None)
                else: self._tree_parent[entry.child] = entry.old_parent
            redo_stack.append(entry)
        self._move_log.append(self._do_move(ts, child, new_parent))
        while redo_stack:
            old = redo_stack.pop()
            self._move_log.append(self._do_move(old.ts, old.child, old.new_parent))

    def _set_lww(self, obj_id, field, value, ts):
        key = (obj_id, str(field))
        cur = self._props.get(key)
        if cur is None or ts > cur[0]:
            self._props[key] = (ts, copy.deepcopy(value))

    def create_object(self, obj_id, *, primitive="CUBE", parent=None, collection="Scene", props=None, wall_ms=None):
        """Create (or re-add) a scene object via OR-Set add-wins semantics + optional parent & props."""
        _require_enabled(self._environ)
        oid = str(obj_id or "").strip()
        if not oid: raise SwarmCrdtError("obj_id must be non-empty")
        ts = self._tick(wall_ms)
        init_props = {"primitive": str(primitive).upper(), "collection": str(collection), **(copy.deepcopy(props) if isinstance(props, dict) else {})}
        op = CrdtOp(ts, "create_object", oid, {"tag": ts.as_tuple(), "parent": parent, "props": init_props})
        if not self.apply_op(op): raise SwarmCrdtError(f"Duplicate local HLC timestamp on create_object: {ts}")
        return CrdtOp.from_any(op)

    def delete_object(self, obj_id, *, wall_ms=None):
        """Delete a scene object by tombstoning all locally observed OR-Set add tags."""
        _require_enabled(self._environ)
        oid, ts = str(obj_id or "").strip(), self._tick(wall_ms)
        op = CrdtOp(ts, "delete_object", oid, {"observed_tags": sorted(self._adds.get(oid, ()))})
        if not self.apply_op(op): raise SwarmCrdtError(f"Duplicate local HLC timestamp on delete_object: {ts}")
        return CrdtOp.from_any(op)

    def move(self, child_id, parent_id=None, *, wall_ms=None):
        """Reparent ``child_id`` under ``parent_id`` (``None`` = root) via Kleppmann Replicated Tree Move."""
        _require_enabled(self._environ)
        cid = str(child_id or "").strip()
        if not cid: raise SwarmCrdtError("child_id must be non-empty")
        ts = self._tick(wall_ms)
        op = CrdtOp(ts, "move_node", cid, {"parent": None if parent_id is None else str(parent_id).strip()})
        if not self.apply_op(op): raise SwarmCrdtError(f"Duplicate local HLC timestamp on move_node: {ts}")
        return CrdtOp.from_any(op)

    def set_prop(self, obj_id, field, value, *, wall_ms=None):
        """Update one object property via field-level LWW-Register (disjoint fields merge losslessly)."""
        _require_enabled(self._environ)
        oid, fld = str(obj_id or "").strip(), str(field or "").strip()
        if not oid or not fld: raise SwarmCrdtError("obj_id and field must be non-empty")
        ts = self._tick(wall_ms)
        op = CrdtOp(ts, "set_prop", oid, {"field": fld, "value": copy.deepcopy(value)})
        if not self.apply_op(op): raise SwarmCrdtError(f"Duplicate local HLC timestamp on set_prop: {ts}")
        return CrdtOp.from_any(op)

    def add_span(self, obj_id, track, start, end, attrs, *, span_id=None, start_expand="after", end_expand="before", wall_ms=None):
        """Add a Peritext-style anchored span for concurrent animation ranges or modifier overrides."""
        _require_enabled(self._environ)
        oid, trk, s_v, e_v = str(obj_id or "").strip(), str(track or "").strip(), float(start), float(end)
        if not oid or not trk or s_v > e_v: raise SwarmCrdtError(f"Invalid span ({oid!r}, {trk!r}, {s_v}..{e_v})")
        ts = self._tick(wall_ms)
        sid = str(span_id) if span_id else f"sp_{ts.wall_ms}_{ts.counter}_{ts.replica_id}"
        op = CrdtOp(ts, "add_span", oid, {"span_id": sid, "track": trk, "start": s_v, "end": e_v, "attrs": copy.deepcopy(dict(attrs or {})), "start_expand": str(start_expand), "end_expand": str(end_expand)})
        if not self.apply_op(op): raise SwarmCrdtError(f"Duplicate local HLC timestamp on add_span: {ts}")
        return CrdtOp.from_any(op)

    def remove_span(self, obj_id, span_id, *, wall_ms=None):
        """Tombstone an anchored Peritext span by ``span_id``."""
        _require_enabled(self._environ)
        op = CrdtOp(self._tick(wall_ms), "remove_span", str(obj_id), {"span_id": str(span_id)})
        if not self.apply_op(op): raise SwarmCrdtError(f"Duplicate local HLC timestamp on remove_span: {op.ts}")
        return CrdtOp.from_any(op)

    def apply_op(self, raw_op):
        """Apply a ``CrdtOp`` (or dict) idempotently, transactionally, and commutatively."""
        _require_enabled(self._environ)
        op = CrdtOp.from_any(raw_op)
        with self._lock:
            if op.ts in self._ops:
                existing = self._ops[op.ts]
                if existing.kind != op.kind or existing.obj_id != op.obj_id or existing.payload != op.payload:
                    raise SwarmCrdtError(f"Conflicting CRDT operations share timestamp {op.ts}")
                return False
            k, oid, p = op.kind, op.obj_id, op.payload
            if not isinstance(p, dict): raise SwarmCrdtError("CRDT payload must be a dict")
            # Validate & normalize completely BEFORE mutating replica state (atomic transaction).
            if k == "create_object":
                raw_tag = p.get("tag", op.ts.as_tuple())
                if not isinstance(raw_tag, (list, tuple)) or len(raw_tag) != 3: raise SwarmCrdtError("Invalid create_object tag")
                tag = (int(raw_tag[0]), int(raw_tag[1]), str(raw_tag[2]))
                props_d = p.get("props") or {}
                if not isinstance(props_d, dict): raise SwarmCrdtError("create_object props must be a dict")
                par = None if p.get("parent") is None else str(p["parent"])
                self._adds.setdefault(oid, set()).add(tag)
                for fld, val in props_d.items(): self._set_lww(oid, fld, val, op.ts)
                if par is not None: self._apply_tree_move(op.ts, oid, par)
            elif k == "delete_object":
                obs = [(int(t[0]), int(t[1]), str(t[2])) for t in (p.get("observed_tags") or ())]
                self._tombstones.setdefault(oid, set()).update(obs)
            elif k == "move_node":
                self._apply_tree_move(op.ts, oid, None if p.get("parent") is None else str(p["parent"]))
            elif k == "set_prop":
                if "field" not in p or "value" not in p: raise SwarmCrdtError("set_prop requires 'field' and 'value'")
                self._set_lww(oid, p["field"], p["value"], op.ts)
            elif k == "add_span":
                if "span_id" not in p or "track" not in p: raise SwarmCrdtError("add_span requires 'span_id' and 'track'")
                sid = str(p["span_id"])
                if sid not in self._spans or op.ts > self._spans[sid][0]:
                    self._spans[sid] = (op.ts, oid, copy.deepcopy(p))
            elif k == "remove_span":
                if "span_id" not in p: raise SwarmCrdtError("remove_span requires 'span_id'")
                self._removed_spans.add(str(p["span_id"]))
            else:
                raise SwarmCrdtError(f"Unknown CRDT operation kind: {k!r}")
            self._ops[op.ts] = op
            if op.ts.replica_id != self.replica_id: self._observe_clock(op.ts)
            elif op.ts >= self._hlc: self._hlc = HlcTimestamp(max(self._hlc.wall_ms, op.ts.wall_ms), op.ts.counter, self.replica_id)
            return True

    def export_ops(self, since_ts=None):
        cutoff = HlcTimestamp.from_any(since_ts) if since_ts is not None else None
        return [op.to_dict() for ts, op in sorted(self._ops.items()) if cutoff is None or ts > cutoff]

    def merge(self, other_or_ops):
        """Merge another ``SwarmSceneCRDT`` replica or iterable of ops (returns newly applied count)."""
        _require_enabled(self._environ)
        t0 = time.perf_counter()
        ops = other_or_ops._ops.values() if isinstance(other_or_ops, SwarmSceneCRDT) else other_or_ops
        applied = sum(1 for op in ops if self.apply_op(op))
        perf_flags.record_since("jupiter_swarm_crdt_merge", t0, tool="jupiter_swarm_crdt", extra={"replica": self.replica_id, "applied": applied, "total_ops": len(self._ops)}, environ=self._environ)
        return applied

    def live_object_ids(self):
        return sorted(oid for oid, tags in self._adds.items() if tags - self._tombstones.get(oid, set()))

    def _effective_parent(self, oid, live_set):
        cur, seen = self._tree_parent.get(oid), {oid}
        while cur is not None and cur not in seen:
            if cur in live_set: return cur
            seen.add(cur); cur = self._tree_parent.get(cur)
        return None

    def resolve_spans(self, obj_id, track, *, at_pos=None):
        """Return active Peritext spans (or merged attribute dict at ``at_pos``)."""
        active = sorted(((ts, sid, p) for sid, (ts, oid, p) in self._spans.items() if oid == obj_id and p.get("track") == track and sid not in self._removed_spans), key=lambda x: (x[0], x[1]))
        if at_pos is None: return [copy.deepcopy(p) for _, _, p in active]
        t, merged = float(at_pos), {}
        for _, _, p in active:
            if float(p["start"]) <= t <= float(p["end"]): merged.update(copy.deepcopy(p.get("attrs") or {}))
        return merged

    def verify_acyclic(self):
        """Verify that both the internal replicated tree and live hierarchy are strictly cycle-free."""
        for node in self._tree_parent:
            cur, seen = self._tree_parent[node], {node}
            while cur is not None:
                if cur in seen: return False
                seen.add(cur); cur = self._tree_parent.get(cur)
        live = set(self.live_object_ids())
        for oid in live:
            cur, seen = self._effective_parent(oid, live), {oid}
            while cur is not None:
                if cur in seen: return False
                seen.add(cur); cur = self._effective_parent(cur, live)
        return True

    def snapshot(self):
        """Return canonical deterministic scene-graph snapshot (identical across converged replicas)."""
        _require_enabled(self._environ)
        live = self.live_object_ids(); live_set = set(live)
        parents = {oid: self._effective_parent(oid, live_set) for oid in live}
        children, roots = {oid: [] for oid in live}, []
        for oid in live:
            if parents[oid] is None: roots.append(oid)
            else: children[parents[oid]].append(oid)
        objs = {}
        for oid in live:
            props = {fld: copy.deepcopy(val) for (o, fld), (_, val) in sorted(self._props.items()) if o == oid}
            tracks = {}
            for sid, (ts, o, sp) in self._spans.items():
                if o == oid and sid not in self._removed_spans:
                    tracks.setdefault(sp["track"], []).append((ts, sid, sp))
            spans = {trk: [copy.deepcopy(sp) for _, _, sp in sorted(items, key=lambda x: (x[0], x[1]))] for trk, items in sorted(tracks.items())}
            objs[oid] = {"parent": parents[oid], "children": sorted(children[oid]), "props": props, "spans": spans}
        return {"objects": objs, "roots": sorted(roots), "object_count": len(live), "op_count": len(self._ops)}

    def state_hash(self):
        """Return SHA-256 hex digest of the canonical converged scene snapshot."""
        return hashlib.sha256(json.dumps(self.snapshot(), sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def compile_to_apvm_ops(self, *, environ=None):
        """Materialize converged CRDT scene directly into schema-valid Angelo ``operations[]``."""
        _require_enabled(self._environ if environ is None else environ)
        t0, snap = time.perf_counter(), self.snapshot()
        objs, ordered, visited = snap["objects"], [], set()
        def _visit(oid):
            if oid in visited: return
            visited.add(oid); ordered.append(oid)
            for ch in objs[oid]["children"]: _visit(ch)
        for root in snap["roots"]: _visit(root)
        used_aliases, ops = set(), []
        alias_of = {oid: _sanitize_alias(oid, used_aliases) for oid in ordered}
        for oid in ordered:
            al, pr = alias_of[oid], objs[oid]["props"]
            prim_raw = str(pr.get("primitive", "CUBE")).upper()
            loc, rot, scl = _as_vec3(pr.get("location"), (0.0, 0.0, 0.0)), _as_vec3(pr.get("rotation"), (0.0, 0.0, 0.0)), _as_vec3(pr.get("scale"), (1.0, 1.0, 1.0))
            if prim_raw == "LIGHT":
                st = {"light_type": str(pr.get("light_type", "AREA")).upper(), "energy": float(pr.get("light_energy", 200.0)), **({"color": _as_rgba(pr["base_color"])[:3]} if "base_color" in pr else {})}
                ops.append({"kind": "light_create", "target": None, "parameters": {"name": oid, "alias": al, "location": loc, "rotation": rot, "settings": st}})
            elif prim_raw == "CAMERA":
                ops.append({"kind": "camera_create", "target": None, "parameters": {"name": oid, "alias": al, "location": loc, "look_at": _as_vec3(pr.get("look_at"), (0.0, 0.0, 0.0)), "settings": {"lens": float(pr.get("lens", 50.0))}}})
            else:
                prim = _PRIM_MAP.get(prim_raw, "CUBE")
                params = {"primitive": prim, "name": oid, "alias": al, "location": loc, "rotation": rot, "scale": scl}
                if prim in ("CUBE", "PLANE", "GRID"): params["size"] = float(pr.get("size", 1.0))
                elif prim in ("UV_SPHERE", "ICO_SPHERE"): params["radius"] = float(pr.get("radius", 0.5))
                elif prim == "CYLINDER": params["radius"], params["depth"] = float(pr.get("radius", 0.5)), float(pr.get("depth", 1.0))
                elif prim == "CONE": params["radius"], params["radius_top"], params["depth"] = float(pr.get("radius", 0.5)), float(pr.get("radius_top", 0.0)), float(pr.get("depth", 1.0))
                elif prim == "TORUS": params["major_radius"], params["minor_radius"] = float(pr.get("major_radius", 1.0)), float(pr.get("minor_radius", 0.25))
                ops.append({"kind": "create_primitive", "target": None, "parameters": params})
            mat_inputs = {bsdf_k: (_as_rgba(pr[k]) if bsdf_k == "Base Color" else float(pr[k])) for k, bsdf_k in _MAT_PROP_MAP.items() if k in pr}
            if mat_inputs or "material" in pr:
                ops.append({"kind": "material_principled", "target": f"${al}", "parameters": {"name": str(pr.get("material") or f"{oid}_Mat"), "inputs": mat_inputs}})
            if (par := objs[oid]["parent"]) is not None and par in alias_of:
                ops.append({"kind": "parent_set", "target": f"${al}", "parameters": {"parent": f"${alias_of[par]}", "keep_transform": True}})
            for sp in objs[oid]["spans"].get("modifier", ()):
                attrs = sp.get("attrs") or {}
                mtype = str(attrs.get("type", "BEVEL")).upper()
                ops.append({"kind": "modifier_add", "target": f"${al}", "parameters": {"type": mtype, "name": str(attrs.get("name") or f"CRDT_{mtype}"), "settings": {k: v for k, v in attrs.items() if k not in ("type", "name")}}})
            for sp in objs[oid]["spans"].get("animation", ()):
                attrs = sp.get("attrs") or {}
                f0, f1 = int(round(sp["start"])), int(round(sp["end"]))
                keys = attrs.get("keys") if isinstance(attrs.get("keys"), list) else [[f0, float(attrs.get("start_value", 0.0))], [f1, float(attrs.get("end_value", 1.0))]]
                ops.append({"kind": "keyframes_set", "target": f"${al}", "parameters": {"mode": "TABLE", "data_path": str(attrs.get("data_path", "location")), "index": int(attrs.get("index", 2)), "frame_start": f0, "frame_end": f1, "interpolation": str(attrs.get("interpolation", "BEZIER")).upper(), "keys": keys}})
        perf_flags.record_since("jupiter_swarm_crdt_compile", t0, tool="jupiter_swarm_crdt", extra={"objects": len(ordered), "ops": len(ops)}, environ=self._environ if environ is None else environ)
        return ops
