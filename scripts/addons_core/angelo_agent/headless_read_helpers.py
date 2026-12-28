# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared read-target resolution, field/kind aliases, and compact post-commit mesh telemetry (NO_NUMPY_OK).

Pure standard library + Angelo spec/refusal modules at import time (zero ``bpy``/``bmesh``/``numpy``);
cross-platform across macOS, Windows, and Linux.
"""

from itertools import islice
import math
import re
import time

from .refusal_codes import RefusalError
from .scene_spec import HANDLE_PATTERN

MAX_TARGET_NAME_CHARS = 128
MAX_MESH_SUMMARY_OBJECTS = 16
MAX_EXACT_SUMMARY_TRIS = 50_000
MAX_MESH_SUMMARY_SECONDS = 0.015

OBJECT_FIELD_ALIASES = {
    "TOPOLOGY": "MESH",
    "GEOMETRY": "MESH",
    "VERTS": "MESH",
    "VERTICES": "MESH",
    "TRIS": "MESH",
    "TRIANGLES": "MESH",
    "FACES": "MESH",
    "POLYS": "MESH",
    "EDGES": "MESH",
    "COUNTS": "MESH",
    "MESH_COUNTS": "MESH",
    "BBOX": "TRANSFORM",
    "BOUNDS": "TRANSFORM",
    "BOUNDING_BOX": "TRANSFORM",
    "DIMENSIONS": "TRANSFORM",
    "DIMS": "TRANSFORM",
    "LOCATION": "TRANSFORM",
    "ROTATION": "TRANSFORM",
    "SCALE": "TRANSFORM",
    "MATRIX": "TRANSFORM",
    "MODS": "MODIFIERS",
    "MODIFIER": "MODIFIERS",
    "MATS": "MATERIALS",
    "MATERIAL": "MATERIALS",
    "SHADERS": "MATERIALS",
    "SHADER": "MATERIALS",
    "UVS": "UV",
    "UV_MAPS": "UV",
    "ARMATURE": "RIG",
    "BONES": "RIG",
    "SKELETON": "RIG",
    "WEIGHTS": "RIG",
    "ANIM": "ANIMATION",
    "KEYFRAMES": "ANIMATION",
    "ACTIONS": "ANIMATION",
    "RELATIONS": "RELATIONSHIPS",
    "PARENT": "RELATIONSHIPS",
    "CHILDREN": "RELATIONSHIPS",
    "DEPS": "RELATIONSHIPS",
    "CAMERA": "CAMERA_LIGHT",
    "LIGHT": "CAMERA_LIGHT",
}

RELATION_FIELD_ALIASES = {
    "PARENTS": "PARENT",
    "CHILDREN": "PARENT",
    "MATS": "MATERIAL",
    "MATERIALS": "MATERIAL",
    "SHADERS": "MATERIAL",
    "MODS": "MODIFIER",
    "MODIFIERS": "MODIFIER",
    "CONSTRAINTS": "CONSTRAINT",
    "COLLECTIONS": "INSTANCE_COLLECTION",
    "COLLECTION": "INSTANCE_COLLECTION",
    "ANIM": "ANIMATION",
    "BONES": "RIG",
}

MEASURE_KIND_ALIASES = {
    "BBOX": "BOUNDS",
    "BOUNDING_BOX": "BOUNDS",
    "AABB": "BOUNDS",
    "DIMS": "DIMENSIONS",
    "SIZE": "DIMENSIONS",
    "EXTENTS": "DIMENSIONS",
    "WATERTIGHT": "MANIFOLD",
    "MANIFOLDNESS": "MANIFOLD",
    "CLOSED": "MANIFOLD",
    "SURFACE_AREA": "AREA",
    "RAYCAST": "RAY_CAST",
    "OVERLAP": "GAP_OVERLAP",
    "GAP": "GAP_OVERLAP",
    "INTERSECTION": "GAP_OVERLAP",
    "UV": "UV_AUDIT",
}


def is_valid_read_target(value):
    """Return True if ``value`` is a canonical scene handle OR a safe plain scene object name."""
    if type(value) is not str:
        return False
    if re.fullmatch(HANDLE_PATTERN, value) is not None:
        return True
    if not value.strip() or len(value) > MAX_TARGET_NAME_CHARS:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    # Reject malformed handles, unresolved aliases, and path-like strings (fail closed).
    if value.startswith(("scn:", "$")) or "/" in value or "\\" in value or ".." in value:
        return False
    return True


def validate_read_target(value, label):
    """Validate a read-only ``target`` / ``target_b`` / ``targets[i]`` (handle or plain object name)."""
    if not is_valid_read_target(value):
        raise ValueError("%s requires an exact observed scene object handle or unambiguous object name" % label)
    return value


def resolve_read_target(window, ref):
    """Resolve an exact scene handle OR unambiguous live object name to ``(obj, canonical_handle)``."""
    from . import scene_queries
    if type(ref) is str and re.fullmatch(HANDLE_PATTERN, ref) is not None:
        return scene_queries.resolve_object(window, ref), ref
    validate_read_target(ref, "target")
    scene = getattr(window, "scene", None)
    objects = getattr(scene, "objects", None) or ()
    matches = [obj for obj in islice(objects, scene_queries.MAX_OBJECTS) if getattr(obj, "name", None) == ref]
    if len(matches) == 1:
        obj = matches[0]
        return obj, scene_queries.object_handle(obj)
    if len(matches) > 1:
        raise RefusalError(
            "Object name %r matches %d objects in the bound scene; pass an exact handle" % (ref, len(matches)),
            code="VALIDATION",
        )
    raise RefusalError("Object %r was not found in the bound scene" % ref, code="VALIDATION")


def normalize_choice_list(values, allowed, label, *, nonempty=True, aliases=None):
    """Validate & normalize a list of enum options with case-insensitive matching and optional aliases."""
    max_len = max(len(allowed), 16) if aliases else len(allowed)
    if type(values) is not list or (nonempty and not values) or len(values) > max_len:
        raise ValueError("%s requires a bounded list of distinct options (allowed: %s)" % (label, ", ".join(allowed)))
    all_upper = all(isinstance(a, str) and a == a.upper() for a in allowed)
    raw_norm = [(v.strip().upper() if all_upper and type(v) is str else v) for v in values]
    mapped = [(aliases.get(v, v) if (aliases and isinstance(v, str)) else v) for v in raw_norm]
    bad = [str(v) for v in mapped if type(v) is not str or v not in allowed]
    if bad:
        raise ValueError("%s contains an unknown or repeated option (unknown: %s; allowed: %s)" % (
            label, ", ".join(bad[:6]), ", ".join(allowed),
        ))
    # Reject exact literal duplicates (e.g. ["MESH", "MESH"]), but cleanly dedup alias collisions (e.g. ["TOPOLOGY", "MESH"]).
    if len(set(raw_norm)) != len(raw_norm):
        raise ValueError("%s contains an unknown or repeated option (duplicate option; allowed: %s)" % (
            label, ", ".join(allowed),
        ))
    dedup = list(dict.fromkeys(mapped))
    return dedup


def normalize_measure_kind(raw, allowed, prefix):
    """Case-insensitive normalization + intuitive aliases for ``angelo_measure`` item ``kind``."""
    if type(raw) is not str:
        raise ValueError("%s.kind must be one of: %s" % (prefix, ", ".join(allowed)))
    norm = raw.strip().upper()
    canon = MEASURE_KIND_ALIASES.get(norm, norm)
    if canon not in allowed:
        raise ValueError("%s.kind must be one of: %s" % (prefix, ", ".join(allowed)))
    return canon


def _clean_float(val, digits=4):
    r = round(float(val), digits)
    return 0.0 if r == 0.0 else r


def _mat_rows(mat):
    if mat is None:
        return ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))
    return tuple(tuple(float(mat[r][c]) for c in range(4)) for r in range(3))


def _apply_mat(rows, pt):
    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
    return (
        rows[0][0] * x + rows[0][1] * y + rows[0][2] * z + rows[0][3],
        rows[1][0] * x + rows[1][1] * y + rows[1][2] * z + rows[1][3],
        rows[2][0] * x + rows[2][1] * y + rows[2][2] * z + rows[2][3],
    )


def _bbox_from_points(pts):
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    zs = [p[2] for p in pts]
    lo = [_clean_float(min(xs)), _clean_float(min(ys)), _clean_float(min(zs))]
    hi = [_clean_float(max(xs)), _clean_float(max(ys)), _clean_float(max(zs))]
    dims = [_clean_float(hi[i] - lo[i]) for i in range(3)]
    return [lo, hi], dims


def _py_mesh_stats(me, rows):
    """Pure-Python watertight + signed-volume + world-bbox fallback for compact meshes when ``bmesh`` is absent."""
    verts = [_apply_mat(rows, v.co) for v in getattr(me, "vertices", ())]
    polys = [tuple(int(i) for i in p.vertices) for p in getattr(me, "polygons", ()) if len(getattr(p, "vertices", ())) >= 3]
    tris = []
    for poly in polys:
        for k in range(1, len(poly) - 1):
            tris.append((poly[0], poly[k], poly[k + 1]))
    edge_uses, dir_edges, used_verts = {}, {}, set()
    for e in getattr(me, "edges", ()):
        ev = getattr(e, "vertices", ())
        if len(ev) == 2:
            u, v = int(ev[0]), int(ev[1])
            edge_uses.setdefault((u, v) if u <= v else (v, u), 0)
            used_verts.update((u, v))
    for poly in polys:
        used_verts.update(poly)
        n = len(poly)
        for i in range(n):
            u, v = poly[i], poly[(i + 1) % n]
            key = (u, v) if u <= v else (v, u)
            edge_uses[key] = edge_uses.get(key, 0) + 1
            dir_edges[(u, v)] = dir_edges.get((u, v), 0) + 1
    is_manifold = bool(
        polys
        and len(used_verts) == len(verts)
        and all(c == 2 for c in edge_uses.values())
        and all(dir_edges.get((u, v), 0) == 1 and dir_edges.get((v, u), 0) == 1 for u, v in edge_uses)
    )
    vol = 0.0
    for a, b, c in tris:
        va, vb, vc = verts[a], verts[b], verts[c]
        cx = vb[1] * vc[2] - vb[2] * vc[1]
        cy = vb[2] * vc[0] - vb[0] * vc[2]
        cz = vb[0] * vc[1] - vb[1] * vc[0]
        vol += (va[0] * cx + va[1] * cy + va[2] * cz) / 6.0
    box = _bbox_from_points(verts)
    return len(tris), is_manifold, _clean_float(abs(vol)), box


def _summarize_one_mesh(obj, handle, depsgraph, *, alias=None, exact_allowed=True, max_exact_tris=MAX_EXACT_SUMMARY_TRIS):
    ev = obj.evaluated_get(depsgraph) if (depsgraph is not None and callable(getattr(obj, "evaluated_get", None))) else obj
    clear_ev, me = None, getattr(obj, "data", None)
    try:
        if ev is not obj and callable(getattr(ev, "to_mesh", None)):
            cand = ev.to_mesh()
            if cand is not None:
                me, clear_ev = cand, ev
        if me is None:
            return None
        verts_seq = getattr(me, "vertices", None)
        polys_seq = getattr(me, "polygons", None)
        if verts_seq is None or polys_seq is None:
            return None
        v_count, f_count = len(verts_seq), len(polys_seq)
        mw = getattr(ev, "matrix_world", None)
        if mw is None:
            mw = getattr(obj, "matrix_world", None)
        rows = _mat_rows(mw)

        tris_count = None
        lt = getattr(me, "loop_triangles", None)
        if lt is not None:
            if not lt and f_count > 0 and callable(getattr(me, "calc_loop_triangles", None)):
                try:
                    me.calc_loop_triangles()
                except Exception:  # noqa: BLE001
                    pass
            tris_count = len(me.loop_triangles) if getattr(me, "loop_triangles", None) is not None else None

        watertight, volume, box = None, None, None
        compact_mesh = exact_allowed and 0 < f_count <= max_exact_tris and v_count <= max_exact_tris
        if compact_mesh and (tris_count is None or tris_count <= max_exact_tris):
            try:
                import bmesh  # noqa: PLC0415
            except ImportError:
                bmesh = None
            if bmesh is not None and hasattr(bmesh, "new"):
                bm = bmesh.new()
                try:
                    bm.from_mesh(me)
                    if mw is not None:
                        bm.transform(mw)
                    if tris_count is None:
                        tris_count = sum(max(0, len(f.verts) - 2) for f in bm.faces)
                    watertight = bool(
                        bm.faces
                        and all(e.is_manifold and e.is_contiguous for e in bm.edges)
                        and all(bool(v.link_faces) for v in bm.verts)
                    )
                    vol_val = abs(float(bm.calc_volume(signed=True)))
                    volume = _clean_float(vol_val) if math.isfinite(vol_val) else None
                    box = _bbox_from_points([(float(v.co[0]), float(v.co[1]), float(v.co[2])) for v in bm.verts])
                finally:
                    bm.free()
            else:
                tris_py, wt_py, vol_py, box_py = _py_mesh_stats(me, rows)
                if tris_count is None:
                    tris_count = tris_py
                watertight, volume, box = wt_py, vol_py, box_py
        elif tris_count is None and f_count <= max_exact_tris:
            tris_count = sum(max(0, len(getattr(p, "vertices", ())) - 2) for p in polys_seq)

        if box is None:
            corners = getattr(ev, "bound_box", None) or getattr(obj, "bound_box", None)
            if corners and len(corners) >= 2:
                box = _bbox_from_points([_apply_mat(rows, c) for c in corners])
            elif v_count > 0 and v_count <= max_exact_tris:
                box = _bbox_from_points([_apply_mat(rows, v.co) for v in verts_seq])

        row = {"name": str(getattr(obj, "name", ""))[:64], "handle": handle}
        if alias:
            row["alias"] = alias
        row["verts"] = v_count
        row["faces"] = f_count
        if tris_count is not None:
            row["tris"] = tris_count
        if box is not None:
            row["bbox"] = box[0]
            row["dims"] = box[1]
        if watertight is not None:
            row["watertight"] = watertight
        if volume is not None:
            row["volume"] = volume
        mats = [str(m.name)[:48] for m in (getattr(me, "materials", ()) or ()) if m is not None and getattr(m, "name", None)][:4]
        if mats:
            row["materials"] = mats
        return row
    finally:
        if clear_ev is not None and callable(getattr(clear_ev, "to_mesh_clear", None)):
            try:
                clear_ev.to_mesh_clear()
            except Exception:  # noqa: BLE001
                pass


_ASSEMBLY_ROOT_KEYS = ("_angelo_assembly_root", "_angelo_assembly_id")
_ASSEMBLY_MEMBER_KEY = "_angelo_assembly_key"


def _prop_get(obj, key):
    getter = getattr(obj, "get", None)
    if callable(getter):
        try: return getter(key)
        except (TypeError, KeyError, AttributeError, RuntimeError): pass
    custom = getattr(obj, "custom_properties", None)
    return custom.get(key) if isinstance(custom, dict) else None


def assembly_membership(obj):
    root_val = next((v for k in _ASSEMBLY_ROOT_KEYS if (v := _prop_get(obj, k)) is not None), None)
    member_key = _prop_get(obj, _ASSEMBLY_MEMBER_KEY)
    if root_val is None and member_key is None: return None
    is_root = False
    if isinstance(root_val, bool):
        is_root, assembly_id = root_val, (str(member_key) if isinstance(member_key, str) and member_key else str(obj.name))
    elif isinstance(root_val, str) and root_val.strip():
        assembly_id = root_val.strip()
        is_root = (not member_key) or (str(member_key) in ("root", "__root__", assembly_id))
    else:
        key_str = str(member_key)
        assembly_id = key_str.split(":", 1)[0] if ":" in key_str else str(getattr(getattr(obj, "parent", None), "name", obj.name))
    key_out = str(member_key)[:128] if member_key else ("root" if is_root else str(obj.name)[:128])
    return assembly_id[:128], key_out, is_root


def collect_mesh_summary(targets, depsgraph, *, aliases=None, max_objects=MAX_MESH_SUMMARY_OBJECTS,
                         max_exact_tris=MAX_EXACT_SUMMARY_TRIS, budget_seconds=MAX_MESH_SUMMARY_SECONDS):
    """Collect concise bounded inline geometry telemetry for committed MESH objects (<1 ms typical)."""
    alias_map = aliases or {}
    deadline = time.monotonic() + float(budget_seconds)
    out, seen = [], set()
    for obj, handle in targets:
        if len(out) >= max_objects:
            break
        if handle in seen or getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
            continue
        seen.add(handle)
        exact_ok = (not out) or (time.monotonic() < deadline)
        try:
            row = _summarize_one_mesh(
                obj, handle, depsgraph, alias=alias_map.get(handle),
                exact_allowed=exact_ok, max_exact_tris=max_exact_tris,
            )
            if row is not None:
                out.append(row)
        except Exception:  # noqa: BLE001 - optional telemetry must never fail a commit.
            continue
    return out
