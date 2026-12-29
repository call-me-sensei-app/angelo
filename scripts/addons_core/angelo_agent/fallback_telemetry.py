# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""AST-based fallback classifier and 3-lane execution telemetry (NO_NUMPY_OK).

Inspects ``angelo_execute_python`` scripts via ``ast`` without importing Blender
or executing code, tags fallback reasons, emits non-blocking ``native_hint``
suggestions, and tracks 3-lane telemetry (``native``, ``scripted-native``,
``raw-python``). Never retains raw user script source.
"""

import ast
from collections import Counter, OrderedDict
import threading

MAX_SESSIONS = 256
LANES = ("native", "scripted-native", "raw-python")
TAXONOMY_TAGS = (
    "MISSING", "PARTIAL", "ERGONOMIC_LOOP", "ERGONOMIC_MATH", "ERGONOMIC_BULK",
    "DISCOVERY", "RECOVERY_AFTER_REJECTION", "READ_ONLY", "ALGORITHMIC",
)

_PRIMITIVE_OPS = (
    "mesh.primitive_cube_add", "mesh.primitive_uv_sphere_add", "mesh.primitive_ico_sphere_add",
    "mesh.primitive_cylinder_add", "mesh.primitive_cone_add", "mesh.primitive_torus_add",
    "mesh.primitive_plane_add", "mesh.primitive_circle_add", "mesh.primitive_grid_add",
    "mesh.primitive_monkey_add",
)
DEFAULT_COVERED_OPS = {
    **dict.fromkeys(_PRIMITIVE_OPS, "create_primitive"),
    "mesh.extrude_region_move": "mesh_extrude", "mesh.extrude_faces_move": "mesh_extrude",
    "mesh.inset": "mesh_inset", "mesh.bevel": "mesh_bevel", "mesh.subdivide": "mesh_subdivide",
    "mesh.normals_make_consistent": "mesh_normals_recalculate", "mesh.remove_doubles": "mesh_merge_by_distance",
    "uv.smart_project": "uv_smart_project", "uv.pack_islands": "uv_pack",
    "object.join": "objects_join", "object.delete": "object_delete",
    "object.duplicate": "object_duplicate", "object.duplicate_move": "object_duplicate",
    "object.modifier_add": "modifier_add", "object.modifier_apply": "modifier_apply",
    "object.modifier_remove": "modifier_remove", "object.origin_set": "origin_set",
    "object.transform_apply": "transform_apply", "object.parent_set": "parent_set",
    "object.parent_clear": "parent_set", "object.shade_smooth": "mesh_shade_smooth",
    "object.shade_flat": "mesh_shade_smooth", "object.camera_add": "camera_create",
    "object.light_add": "light_create", "object.empty_add": "create_object",
    "object.armature_add": "armature_create", "object.convert": "object_convert",
    "outliner.orphans_purge": "orphans_purge",
}
DEFAULT_COVERED_DATA_NEW = {
    "meshes.new": "mesh_from_data", "objects.new": "create_object", "materials.new": "material_principled",
    "cameras.new": "camera_create", "lights.new": "light_create", "collections.new": "collection_create",
    "node_groups.new": "geometry_nodes", "armatures.new": "armature_create", "curves.new": "create_object",
}
DEFAULT_COVERED_RNA = {
    "location": "transform", "rotation_euler": "transform", "rotation_quaternion": "transform",
    "scale": "transform", "parent": "parent_set", "hide_viewport": "visibility_set",
    "hide_render": "visibility_set", "hide_select": "visibility_set", "active_material": "material_assign",
    "render.engine": "property_set", "render.resolution_x": "property_set", "render.resolution_y": "property_set",
    "cycles.samples": "property_set", "eevee.taa_render_samples": "property_set",
    "frame_start": "property_set", "frame_end": "property_set", "frame_current": "property_set",
    "world": "world_configure",
}
_COVERED_METHODS = {
    "modifiers.new": "modifier_add", "modifiers.remove": "modifier_remove",
    "constraints.new": "bone_constraint_manage", "materials.append": "material_assign",
    "objects.link": "collection_link", "objects.unlink": "collection_link",
    "keyframe_insert": "keyframes_set", "driver_add": "driver_add",
}
_BLENDER_APPEND_PARENTS = frozenset({
    "materials", "slots", "objects", "children", "modifiers", "constraints",
    "points", "bezier_points", "splines", "layers", "nodes", "links", "keyframe_points", "fcurves",
})
_DIRECT_MUT_METHODS = frozenset({
    "keyframe_insert", "keyframe_delete", "driver_add", "driver_remove", "select_set", "hide_set",
    "save_mainfile", "save_as_mainfile", "frame_set", "orphans_purge", "batch_remove", "recalc_face_normals",
})
_READONLY_OPS = frozenset({"wm.redraw_timer"})
_MATH_MODULES = frozenset({"math", "cmath", "random", "statistics", "mathutils"})
_MATH_FUNCS = frozenset({
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sqrt", "pow",
    "exp", "log", "hypot", "radians", "degrees", "lerp", "noise", "fbm", "voronoi", "cross", "dot",
})
_BULK_COLLECTIONS = frozenset({"objects", "selected_objects", "meshes", "materials", "lights", "collections"})
_LOCAL_VARS = frozenset({"result", "out", "output", "summary", "report", "data", "info", "stats"})
_VEC_COMPONENTS = frozenset({"x", "y", "z", "w", "r", "g", "b", "a"})
_CONTAINER_CALLS = frozenset({"dict", "list", "set", "Counter", "defaultdict", "OrderedDict"})


def _dotted(node):
    parts = []
    while True:
        if isinstance(node, ast.Attribute): parts.append(node.attr); node = node.value
        elif isinstance(node, ast.Subscript): node = node.value
        elif isinstance(node, ast.Call): node = node.func
        else: break
    return (parts + [node.id])[::-1] if isinstance(node, ast.Name) else []

def _resolve_path(path, aliases):
    return (aliases[path[0]] + path[1:]) if (path and path[0] in aliases) else path

def _iter_targets(nodes):
    for t in nodes:
        if isinstance(t, (ast.Tuple, ast.List)): yield from _iter_targets(t.elts)
        elif isinstance(t, ast.Starred): yield from _iter_targets([t.value])
        else: yield t

def _normalize_coverage(extra, defaults):
    merged = dict(defaults)
    if isinstance(extra, dict): merged.update({k: v for k, v in extra.items() if isinstance(k, str) and isinstance(v, str)})
    elif isinstance(extra, (list, tuple, set, frozenset)):
        for k in extra:
            if isinstance(k, str) and k not in merged: merged[k] = k
    return merged

def _match_rna(path_str, rna_map):
    if path_str in rna_map: return rna_map[path_str]
    parts = path_str.split(".")
    if len(parts) >= 2 and parts[-1] in _VEC_COMPONENTS:
        parts = parts[:-1]
        if ".".join(parts) in rna_map: return rna_map[".".join(parts)]
    if len(parts) >= 2 and ".".join(parts[-2:]) in rna_map: return rna_map[".".join(parts[-2:])]
    return rna_map.get(parts[-1])

def _extract_signals(tree):
    bpy_ops, data_new, data_mut, rna_writes, methods = set(), set(), set(), set(), set()
    uses_from_pydata = uses_bmesh = uses_bmesh_ops = uses_angelo_shim = has_math = has_bulk_iter = False
    loop_count = func_def_count = mutating_calls = 0
    aliases, cleared_receivers, local_containers = {}, set(), set()
    calls, writes = [], []
    # Single AST traversal: collect imports/local containers, calls, writes, and loops together.
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                root = a.name.split(".")[0]
                uses_bmesh |= (root == "bmesh"); has_math |= (root in _MATH_MODULES)
                if root in ("bpy", "bmesh") and a.asname: aliases[a.asname] = a.name.split(".")
        elif isinstance(node, ast.ImportFrom) and node.module:
            mod_parts = node.module.split("."); root = mod_parts[0]
            uses_bmesh |= (root == "bmesh"); has_math |= (root in _MATH_MODULES)
            if root in ("bpy", "bmesh"):
                for a in node.names:
                    if a.name != "*": aliases[a.asname or a.name] = mod_parts + [a.name]
        elif isinstance(node, (ast.For, ast.While)):
            loop_count += 1
            if isinstance(node, ast.For) and not has_bulk_iter:
                if any(isinstance(s, ast.Attribute) and s.attr in _BULK_COLLECTIONS for s in ast.walk(node.iter)):
                    has_bulk_iter = True
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func_def_count += 1
        elif isinstance(node, ast.Call):
            calls.append(node)
        elif isinstance(node, ast.Assign):
            if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                val = node.value
                if isinstance(val, (ast.Dict, ast.List, ast.DictComp, ast.ListComp)) or (
                    isinstance(val, ast.Call) and isinstance(val.func, ast.Name) and val.func.id in _CONTAINER_CALLS
                ):
                    local_containers.add(node.targets[0].id)
            writes.extend(_iter_targets(node.targets))
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            writes.extend(_iter_targets([node.target]))
        elif isinstance(node, ast.Delete):
            writes.extend(_iter_targets(node.targets))

    resolved_calls = []
    for node in calls:
        p = _resolve_path(_dotted(node.func), aliases)
        if len(p) >= 2 and p[-1] == "to_mesh_clear":
            cleared_receivers.add(tuple(p[:-1]))
        resolved_calls.append((node, p))

    for node, path in resolved_calls:
        if len(path) >= 4 and path[0] == "bpy" and path[1] == "ops":
            op_id = f"{path[2]}.{path[3]}"; bpy_ops.add(op_id); mutating_calls += (op_id not in _READONLY_OPS)
        elif len(path) == 4 and path[0] == "bpy" and path[1] == "data" and path[3] == "new":
            data_new.add(f"{path[2]}.{path[3]}"); mutating_calls += 1
        elif len(path) == 4 and path[0] == "bpy" and path[1] == "data" and path[3] in ("remove", "unlink", "link", "batch_remove", "orphans_purge"):
            data_mut.add(f"{path[2]}.{path[3]}"); mutating_calls += 1
        elif len(path) >= 2 and path[0] == "angelo" and path[1] in ("run", "query", "measure", "program"):
            uses_angelo_shim = True
        elif len(path) >= 2 and path[0] == "bmesh":
            uses_bmesh = True
            if path[1] == "ops": uses_bmesh_ops = True; mutating_calls += 1
        elif path:
            leaf, tail2 = path[-1], (".".join(path[-2:]) if len(path) >= 2 else path[-1])
            if leaf == "from_pydata": uses_from_pydata = True; mutating_calls += 1
            elif leaf == "to_mesh":
                if tuple(path[:-1]) not in cleared_receivers and not (path[0] in ("eval_obj", "evaluated") and not node.args):
                    mutating_calls += 1
            elif tail2 in _COVERED_METHODS: methods.add(tail2); mutating_calls += 1
            elif leaf in _COVERED_METHODS: methods.add(leaf); mutating_calls += 1
            elif leaf in _DIRECT_MUT_METHODS: mutating_calls += 1
            elif leaf in ("append", "new", "remove", "unlink", "link") and len(path) >= 2 and path[-2] in _BLENDER_APPEND_PARENTS:
                mutating_calls += 1
            if leaf in _MATH_FUNCS: has_math = True
            if path == ["setattr"] and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                rna_writes.add(node.args[1].value); mutating_calls += 1

    for target in writes:
        if isinstance(target, ast.Attribute):
            p = _resolve_path(_dotted(target), aliases)
            if p and p[0] not in _LOCAL_VARS and p[0] not in local_containers:
                rna_writes.add(".".join(p[1:]) if len(p) >= 2 else p[0])
        elif isinstance(target, ast.Subscript):
            p = _resolve_path(_dotted(target.value), aliases)
            if not p or p[0] in _LOCAL_VARS or p[0] in local_containers:
                continue
            if isinstance(target.value, ast.Attribute):
                rna_writes.add(".".join(p[1:]) if len(p) >= 2 else p[0])
            else:
                key = target.slice.value if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str) else None
                suffix = f"[{key}]" if key else p[-1]
                rna_writes.add((".".join(p[1:]) + "." + suffix) if len(p) >= 2 else suffix)

    return {
        "bpy_ops": sorted(bpy_ops), "bpy_data_new": sorted(data_new), "bpy_data_mut": sorted(data_mut),
        "rna_writes": sorted(rna_writes), "covered_methods": sorted(methods),
        "uses_from_pydata": uses_from_pydata, "uses_bmesh": uses_bmesh, "uses_bmesh_ops": uses_bmesh_ops,
        "uses_angelo_shim": uses_angelo_shim, "has_loops": loop_count > 0, "loop_count": loop_count,
        "has_math": has_math, "has_bulk_iter": has_bulk_iter, "func_def_count": func_def_count,
        "mutating_calls": mutating_calls,
    }


def classify_python_script(
    code,
    *,
    covered_ops=(),
    covered_rna=(),
    prior_rejection=False,
    visible_kinds=(),
    shim_ops_count=0,
):
    """Classify a Blender Python script via AST into taxonomy tags and a native hint."""
    uses_shim_arg = type(shim_ops_count) is int and shim_ops_count > 0
    if not isinstance(code, str) or not code.strip():
        return {"parse_ok": False, "is_read_only": True, "lane": "scripted-native" if uses_shim_arg else "raw-python",
                "tags": ["READ_ONLY"], "native_hint": None, "suggested_natives": [],
                "covered_signals": [], "uncovered_signals": [], "signals": {}}
    try:
        from . import script_source
        tree = script_source.parsed(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {"parse_ok": False, "is_read_only": False, "lane": "scripted-native" if uses_shim_arg else "raw-python",
                "tags": ["RECOVERY_AFTER_REJECTION"] if prior_rejection else ["MISSING"], "native_hint": None,
                "suggested_natives": [], "covered_signals": [], "uncovered_signals": ["syntax_error"], "signals": {}}

    sig = _extract_signals(tree)
    op_map = _normalize_coverage(covered_ops, DEFAULT_COVERED_OPS)
    rna_map = _normalize_coverage(covered_rna, DEFAULT_COVERED_RNA)
    visible_set = frozenset(k for k in (visible_kinds or ()) if isinstance(k, str))

    covered_hits, uncovered_hits, natives = [], [], []
    if sig["uses_from_pydata"]:
        covered_hits.append("from_pydata")
        natives.append("mesh_from_data")
    for op in sig["bpy_ops"]:
        if op in _READONLY_OPS:
            continue
        native = op_map.get(op)
        if native:
            covered_hits.append("bpy.ops." + op)
            natives.append(native)
        else:
            uncovered_hits.append("bpy.ops." + op)
    for dnew in sig["bpy_data_new"]:
        native = DEFAULT_COVERED_DATA_NEW.get(dnew)
        if native:
            covered_hits.append("bpy.data." + dnew)
            if not (dnew == "meshes.new" and sig["uses_from_pydata"]):
                natives.append(native)
        else:
            uncovered_hits.append("bpy.data." + dnew)
    for dmut in sig["bpy_data_mut"]:
        if dmut == "objects.remove":
            covered_hits.append("bpy.data." + dmut)
            natives.append("object_delete")
        elif dmut.endswith(".orphans_purge"):
            covered_hits.append("bpy.data." + dmut)
            natives.append("orphans_purge")
        else:
            uncovered_hits.append("bpy.data." + dmut)
    for m in sig["covered_methods"]:
        covered_hits.append("method:" + m)
        natives.append(_COVERED_METHODS[m])
    for rna in sig["rna_writes"]:
        native = _match_rna(rna, rna_map)
        if native:
            covered_hits.append("rna:" + rna)
            natives.append(native)
        else:
            uncovered_hits.append("rna:" + rna)
    if sig["uses_bmesh_ops"] or (sig["uses_bmesh"] and (sig["mutating_calls"] > 0 or sig["rna_writes"])):
        uncovered_hits.append("bmesh")

    is_mutating = bool(sig["mutating_calls"] > 0 or sig["rna_writes"] or sig["uses_from_pydata"] or sig["bpy_data_new"])
    is_read_only = not is_mutating
    uses_shim = bool(sig["uses_angelo_shim"] or uses_shim_arg)
    lane = "scripted-native" if uses_shim else "raw-python"
    suggested = list(dict.fromkeys(natives))

    tags = ["RECOVERY_AFTER_REJECTION"] if prior_rejection else []
    if is_read_only:
        tags.append("READ_ONLY")
        native_hint = "equivalent native: angelo_query / angelo_measure (read-only script)"
    else:
        has_cov, has_uncov = bool(covered_hits), bool(uncovered_hits)
        if (has_cov and has_uncov) or (uses_shim and has_uncov):
            tags.append("PARTIAL")
        elif has_uncov and not has_cov:
            tags.append("MISSING")
        if sig["has_loops"] and has_cov:
            tags.append("ERGONOMIC_LOOP")
        if sig["has_math"] and (has_cov or sig["uses_from_pydata"]):
            tags.append("ERGONOMIC_MATH")
        if (sig["has_bulk_iter"] or len(covered_hits) >= 4) and has_cov:
            tags.append("ERGONOMIC_BULK")
        if has_cov and not has_uncov and (not visible_set or any(k in visible_set for k in suggested)):
            tags.append("DISCOVERY")
        if (sig["uses_bmesh"] and sig["has_loops"]) or (sig["func_def_count"] >= 2 and sig["has_loops"] and has_uncov):
            tags.append("ALGORITHMIC")
        if not tags:
            tags.append("MISSING")
        native_hint = ("equivalent native: " + " / ".join(suggested[:6])) if suggested else None

    return {
        "parse_ok": True, "is_read_only": is_read_only, "lane": lane,
        "tags": list(dict.fromkeys(tags)), "native_hint": native_hint, "suggested_natives": suggested,
        "covered_signals": list(dict.fromkeys(covered_hits)),
        "uncovered_signals": list(dict.fromkeys(uncovered_hits)), "signals": sig,
    }


class ExecutionLaneTracker:
    """Thread-safe 3-lane execution telemetry accumulator (content-free)."""

    def __init__(self, max_sessions=MAX_SESSIONS):
        self._lock = threading.Lock()
        self._max_sessions = max(1, int(max_sessions))
        self._sessions = OrderedDict()

    def _bucket(self, session_id):
        key = str(session_id or "default")
        bucket = self._sessions.get(key)
        if bucket is not None:
            self._sessions.move_to_end(key)
            return bucket
        bucket = {
            "lanes": {lane: 0 for lane in LANES}, "ok_by_lane": {lane: 0 for lane in LANES},
            "native_ops_total": 0, "shim_ops_total": 0,
            "taxonomy_counts": Counter(), "suggested_natives": Counter(), "native_tools": Counter(),
            "prior_rejection_fallbacks": 0, "read_only_fallbacks": 0, "natively_coverable_fallbacks": 0,
        }
        self._sessions[key] = bucket
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)
        return bucket

    def record_native(self, tool_name, *, op_count=1, ok=True, session_id="default"):
        count = max(1, op_count) if type(op_count) is int else 1
        with self._lock:
            b = self._bucket(session_id)
            b["lanes"]["native"] += 1
            b["ok_by_lane"]["native"] += bool(ok)
            b["native_ops_total"] += count
            if isinstance(tool_name, str) and tool_name:
                b["native_tools"][tool_name[:64]] += 1

    def record_python(
        self, code, *, ok=True, session_id="default", covered_ops=(), covered_rna=(),
        prior_rejection=False, visible_kinds=(), shim_ops_count=0,
    ):
        report = classify_python_script(
            code, covered_ops=covered_ops, covered_rna=covered_rna,
            prior_rejection=prior_rejection, visible_kinds=visible_kinds, shim_ops_count=shim_ops_count,
        )
        lane = report["lane"]
        with self._lock:
            b = self._bucket(session_id)
            b["lanes"][lane] += 1
            b["ok_by_lane"][lane] += bool(ok)
            if type(shim_ops_count) is int and shim_ops_count > 0:
                b["shim_ops_total"] += shim_ops_count
            for tag in report["tags"]:
                b["taxonomy_counts"][tag] += 1
            for kind in report["suggested_natives"]:
                b["suggested_natives"][kind] += 1
            b["prior_rejection_fallbacks"] += bool(prior_rejection)
            b["read_only_fallbacks"] += bool(report["is_read_only"])
            b["natively_coverable_fallbacks"] += (report["native_hint"] is not None)
        return report

    def session_summary(self, session_id=None):
        """Export a content-free JSON-serializable 3-lane telemetry summary."""
        with self._lock:
            buckets = (
                ([self._sessions[str(session_id)]] if str(session_id) in self._sessions else [])
                if session_id is not None else list(self._sessions.values())
            )
            lanes = {lane: sum(b["lanes"][lane] for b in buckets) for lane in LANES}
            ok_lanes = {lane: sum(b["ok_by_lane"][lane] for b in buckets) for lane in LANES}
            total = sum(lanes.values())
            tax, natives, tools = Counter(), Counter(), Counter()
            for b in buckets:
                tax.update(b["taxonomy_counts"])
                natives.update(b["suggested_natives"])
                tools.update(b["native_tools"])
            return {
                "session_id": session_id, "lanes": lanes, "ok_by_lane": ok_lanes, "total_executions": total,
                "native_share": round(lanes["native"] / total, 4) if total else 0.0,
                "scripted_native_share": round(lanes["scripted-native"] / total, 4) if total else 0.0,
                "raw_python_share": round(lanes["raw-python"] / total, 4) if total else 0.0,
                "native_ops_total": sum(b["native_ops_total"] for b in buckets),
                "shim_ops_total": sum(b["shim_ops_total"] for b in buckets),
                "taxonomy_counts": {k: tax[k] for k in TAXONOMY_TAGS if tax[k]},
                "prior_rejection_fallbacks": sum(b["prior_rejection_fallbacks"] for b in buckets),
                "read_only_fallbacks": sum(b["read_only_fallbacks"] for b in buckets),
                "natively_coverable_fallbacks": sum(b["natively_coverable_fallbacks"] for b in buckets),
                "top_suggested_natives": natives.most_common(10),
                "native_tools": dict(tools),
            }

    def reset(self, session_id=None):
        with self._lock:
            if session_id is None:
                self._sessions.clear()
            else:
                self._sessions.pop(str(session_id), None)


DEFAULT_TRACKER = ExecutionLaneTracker()
