# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact rest-armature bind fingerprinting, two-mesh relative shape-key library diffs, and wearer recipe checks.

Pure Python for all comparison and recipe validation logic; Blender data readers lazy-import ``bpy``/``numpy``.
"""

from array import array
import hashlib
import json
import math
import sys


def _canon_hash(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _vec(values):
    return [float(x) for x in values]


def _mat(matrix):
    return [_vec(row) for row in matrix]


# -- 1. Exact rest-armature bind fingerprinting & diff ------------------------------------------------------------

def fingerprint_armature_data(name, bones, unit_scale, matrix_world):
    """Build a canonical rest-bind fingerprint from pure-Python bone descriptors.

    ``bones``: iterable of dicts ``{name, parent, head_local, tail_local, matrix_local, use_deform}``.
    """
    unit = float(unit_scale)
    if not math.isfinite(unit) or unit <= 0.0:
        raise ValueError("Armature unit_scale must be positive and finite")
    ordered = sorted(bones, key=lambda b: str(b["name"]))
    parents = {str(b["name"]): (None if b.get("parent") is None else str(b["parent"])) for b in ordered}
    rest = {
        str(b["name"]): {
            "head": _vec(b["head_local"]),
            "tail": _vec(b["tail_local"]),
            "matrix": _mat(b["matrix_local"]),
            "deform": bool(b.get("use_deform", True)),
        }
        for b in ordered
    }
    world = _mat(matrix_world)
    return {
        "name": str(name),
        "bones": len(ordered),
        "parents": parents,
        "rest": rest,
        "unit_scale": unit,
        "matrix_world": world,
        "structure": _canon_hash(parents),
        "bind": _canon_hash([parents, rest, unit, world]),
    }


def compare_armature_binds(first, second):
    """Compare two rest-armature bind fingerprints and report exact structural/matrix/unit/transform differences."""
    p_a, p_b = first["parents"], second["parents"]
    names_a, names_b = set(p_a), set(p_b)
    missing = sorted(names_a - names_b)
    added = sorted(names_b - names_a)
    common = sorted(names_a & names_b)
    reparented = [n for n in common if p_a[n] != p_b[n]]
    rest_a, rest_b = first.get("rest") or {}, second.get("rest") or {}
    changed_rest = [n for n in common if n in rest_a and n in rest_b and rest_a[n] != rest_b[n]]
    unit_mismatch = first.get("unit_scale") != second.get("unit_scale")
    transform_mismatch = first.get("matrix_world") != second.get("matrix_world")
    structure_match = first["structure"] == second["structure"]
    bind_match = first["bind"] == second["bind"]
    if not structure_match:
        status = "Different names or parents"
    elif not bind_match:
        status = "Different bind, units or transform"
    else:
        status = "Same rest rig"
    return {
        "match": bind_match,
        "status": status,
        "structure_match": structure_match,
        "bind_match": bind_match,
        "missing_bones": missing,
        "added_bones": added,
        "reparented_bones": reparented,
        "changed_rest_bones": changed_rest,
        "unit_mismatch": unit_mismatch,
        "transform_mismatch": transform_mismatch,
    }


# -- 2. Exact two-mesh relative shape-key library comparison ------------------------------------------------------

def shape_key_order_delta(expected, actual):
    """Report missing, added, and reordered channel names between two unique nonempty channel sequences."""
    a, b = list(expected), list(actual)
    for row in (a, b):
        if not row or not all(isinstance(s, str) and s.strip() for s in row) or len(set(row)) != len(row):
            raise ValueError("Expect unique nonempty shape-key channel names.")
    aa, bb = set(a), set(b)
    return {
        "missing": [s for s in a if s not in bb],
        "added": [s for s in b if s not in aa],
        "reordered": [s for s in a if s in bb] != [s for s in b if s in aa],
    }


def compare_shape_key_libraries(first, second):
    """Compare two exact relative shape-key library snapshots (basis, topology, units, order, coords, masks, mute)."""
    ids_a = [s[0] for s in first["keys"]]
    ids_b = [s[0] for s in second["keys"]]
    changed = shape_key_order_delta(ids_a, ids_b)
    older = {s[0]: s[1:] for s in first["keys"]}
    changed.update(
        base=(first["rest"] != second["rest"] or first["vertices"] != second["vertices"]),
        topology=(first["topology"] != second["topology"]),
        units=(first["unit"] != second["unit"]),
        channels=[s[0] for s in second["keys"] if s[0] in older and older[s[0]] != s[1:]],
    )
    changed["match"] = not any(changed.values())
    return changed


# -- 3. Blender readers (lazy bpy / numpy) ------------------------------------------------------------------------

def _digest_rna_array(items, attr, count, typecode):
    try:
        import numpy as np
        if typecode == "f":
            dt = np.dtype(np.float32) if sys.byteorder == "little" else np.dtype("<f4")
        else:
            dt = np.dtype(np.intc) if (sys.byteorder == "little" and np.dtype(np.intc).itemsize == 4) else np.dtype("<i4")
        buf = np.empty(count, dtype=dt)
        items.foreach_get(attr, buf)
        if typecode == "f" and not np.isfinite(buf).all():
            raise ValueError(f"Non-finite coordinates in {attr}")
        return hashlib.sha256(memoryview(buf).cast("B")).hexdigest()
    except ImportError:
        pass
    buf = array(typecode, [0]) * count
    items.foreach_get(attr, buf)
    if typecode == "f" and not all(math.isfinite(v) for v in buf):
        raise ValueError(f"Non-finite coordinates in {attr}")
    if sys.byteorder != "little":
        buf.byteswap()
    return hashlib.sha256(buf.tobytes()).hexdigest()


def read_armature_bind(obj, *, scene=None):
    """Read an exact rest-armature bind fingerprint from an Armature or bound Mesh outside Armature Edit Mode."""
    import bpy
    target = obj
    if target is not None and target.type == "MESH":
        target = target.find_armature()
    if target is None or target.type != "ARMATURE":
        raise ValueError("Choose a bound mesh or armature.")
    if getattr(target, "mode", "OBJECT") == "EDIT":
        raise ValueError("Exit armature Edit Mode before reading rest bind.")
    sc = scene or bpy.context.scene
    unit = float(sc.unit_settings.scale_length)
    bones = [
        {
            "name": b.name,
            "parent": b.parent.name if b.parent else None,
            "head_local": b.head_local,
            "tail_local": b.tail_local,
            "matrix_local": b.matrix_local,
            "use_deform": bool(b.use_deform),
        }
        for b in target.data.bones
    ]
    return fingerprint_armature_data(target.name, bones, unit, target.matrix_world)


def read_shape_key_library(obj, *, scene=None):
    """Read an exact relative shape-key library snapshot from a Blender mesh in Object Mode."""
    import bpy
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a mesh object.")
    if getattr(obj, "mode", "OBJECT") != "OBJECT":
        raise ValueError("Switch to Object Mode before reading shape-key library.")
    sc = scene or bpy.context.scene
    unit = float(sc.unit_settings.scale_length)
    if not math.isfinite(unit) or unit <= 0.0:
        raise ValueError("Check scene units.")
    data = obj.data
    sk = data.shape_keys
    if sk is None or not sk.use_relative or len(sk.key_blocks) < 2:
        raise ValueError("Choose a mesh with relative shape keys.")
    keys = list(sk.key_blocks)
    if sk.reference_key != keys[0]:
        raise ValueError("Unexpected basis key.")
    total = len(data.vertices)

    def _geom(kb):
        if len(kb.data) != total:
            raise ValueError("Inconsistent shape-key vertex count.")
        return _digest_rna_array(kb.data, "co", 3 * total, "f")

    topology = [
        _digest_rna_array(data.loops, "vertex_index", len(data.loops), "i"),
        _digest_rna_array(data.polygons, "loop_start", len(data.polygons), "i"),
        _digest_rna_array(data.polygons, "loop_total", len(data.polygons), "i"),
    ]
    needed_vgs = sorted({k.vertex_group for k in keys[1:] if k.vertex_group})
    masks = {}
    if needed_vgs:
        vg_by_idx = {}
        hashers = {}
        for vg_name in needed_vgs:
            g = obj.vertex_groups.get(vg_name)
            if g is None:
                raise ValueError(f"Missing vertex mask {vg_name!r}")
            vg_by_idx[g.index] = vg_name
            hashers[vg_name] = hashlib.sha256()
        # Single pass over mesh vertices hashes every referenced shape-key mask simultaneously.
        for v in data.vertices:
            vi = v.index
            for link in v.groups:
                nm = vg_by_idx.get(link.group)
                if nm is not None:
                    hashers[nm].update(f"{vi}={float(link.weight).hex()};".encode("ascii"))
        masks = {nm: h.hexdigest() for nm, h in hashers.items()}

    def _mask_digest(vg_name):
        return masks.get(vg_name, "") if vg_name else ""

    entries = [
        [
            k.name,
            _geom(k),
            k.relative_key.name if k.relative_key else "",
            k.vertex_group or "",
            _mask_digest(k.vertex_group or ""),
            float(k.slider_min),
            float(k.slider_max),
            bool(k.mute),
        ]
        for k in keys[1:]
    ]
    row = {
        "rest": [keys[0].name, _geom(keys[0])],
        "vertices": total,
        "topology": topology,
        "unit": unit,
        "keys": entries,
    }
    row["digest"] = _canon_hash(row)
    row["name"] = obj.name
    return row


def read_mesh_geom_uv_digests(obj, *, scene=None, mesh_cache=None):
    """Read only authored mesh geometry and UV digests (byte-identical to ``read_mesh_bind_inventory``).

    Skips per-vertex skin-weight hashing, shape-key library traversal, and triangle summation,
    and optionally memoizes per-datablock arrays across instanced mesh objects in ``mesh_cache``.
    """
    import bpy
    if obj is None or obj.type != "MESH":
        raise ValueError("Expected a mesh object.")
    sc = scene or bpy.context.scene
    unit = float(sc.unit_settings.scale_length)
    m = obj.data
    m_key = getattr(m, "session_uid", None) or id(m)
    cached = mesh_cache.get(m_key) if mesh_cache is not None else None
    if cached is not None:
        raw_geom, uv_digest = cached
    else:
        raw_geom = (
            _digest_rna_array(m.vertices, "co", len(m.vertices) * 3, "f"),
            _digest_rna_array(m.loops, "vertex_index", len(m.loops), "i"),
            _digest_rna_array(m.polygons, "loop_start", len(m.polygons), "i"),
            _digest_rna_array(m.polygons, "loop_total", len(m.polygons), "i"),
        )
        uv_digest = _canon_hash([
            _digest_rna_array(layer.uv, "vector", len(layer.uv) * 2, "f")
            for layer in m.uv_layers
        ])
        if mesh_cache is not None:
            mesh_cache[m_key] = (raw_geom, uv_digest)
    geom_sig = _canon_hash([*raw_geom, _mat(obj.matrix_world), unit])
    return {"mesh_digest": geom_sig, "uv_digest": uv_digest}


def read_mesh_bind_inventory(obj, *, scene=None):
    """Read authored mesh geometry, UV, shape-key, and skin-weight integrity fingerprint."""
    import bpy
    if obj is None or obj.type != "MESH":
        raise ValueError("Expected a mesh object.")
    sc = scene or bpy.context.scene
    m = obj.data
    digests = read_mesh_geom_uv_digests(obj, scene=sc)
    geom_sig = digests["mesh_digest"]
    arm = obj.find_armature()
    skin = None
    if arm is not None:
        groups = {
            g.index: g.name
            for g in obj.vertex_groups
            if g.name in arm.data.bones and arm.data.bones[g.name].use_deform
        }
        h = hashlib.sha256()
        bad = missing = max_inf = 0
        for v in m.vertices:
            row = sorted((groups[a.group], float(a.weight)) for a in v.groups if a.group in groups and a.weight > 0.0)
            h.update(json.dumps(row, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n")
            if not row:
                missing += 1
            elif abs(sum(x[1] for x in row) - 1.0) > 1e-4:
                bad += 1
            max_inf = max(max_inf, len(row))
        skin = {
            "sha256": h.hexdigest(),
            "max_influences": max_inf,
            "empty_verts": missing,
            "unnormalized_verts": bad,
        }
    shapes = None
    if m.shape_keys is not None and m.shape_keys.use_relative and len(m.shape_keys.key_blocks) >= 2:
        shapes = read_shape_key_library(obj, scene=sc)
    return {
        "name": obj.name,
        "rig": arm.name if arm else None,
        "mesh_digest": geom_sig,
        "vertices": len(m.vertices),
        "authored_triangles": sum(max(0, p.loop_total - 2) for p in m.polygons),
        "uv_sets": len(m.uv_layers),
        "uv_digest": digests["uv_digest"],
        "skin": skin,
        "shape_library_digest": shapes["digest"] if shapes else None,
    }


# -- 4. Form-aware Character Kit wearer / recipe compatibility ----------------------------------------------------

def validate_character_recipe(recipe, catalog):
    """Verify a Character Kit avatar recipe only selects items compatible with the chosen form, wearer, and rig.

    Returns ``{ok, errors, warnings, contact_test_inputs, exposed_options}``.
    """
    errors, warnings = [], []
    form = str(recipe.get("form") or "")
    body_id = str(recipe.get("body_id") or "")
    rig_bind = recipe.get("rig_bind_hash")
    bodies = catalog.get("bodies") or {}
    items_cat = catalog.get("items") or {}
    if body_id not in bodies:
        errors.append(f"Unknown body_id {body_id!r}")
        return {"ok": False, "errors": errors, "warnings": warnings, "contact_test_inputs": {}, "exposed_options": []}
    body = bodies[body_id]
    if form and body.get("form") and body["form"] != form:
        errors.append(f"Body {body_id!r} belongs to form {body['form']!r}, not {form!r}")
    if rig_bind and body.get("rig_bind_hash") and body["rig_bind_hash"] != rig_bind:
        errors.append(f"Rig bind mismatch for {body_id!r}: recipe {rig_bind[:10]} vs catalog {body['rig_bind_hash'][:10]}")

    body_meas = dict(body.get("measurements") or {})
    recipe_meas = recipe.get("body_measurements") or {}
    retest_reasons = []
    for k, v in recipe_meas.items():
        if k in body_meas and abs(float(v) - float(body_meas[k])) > 1e-3:
            retest_reasons.append(f"body_measurement:{k}")
    selected_ids = list(recipe.get("item_ids") or ()) + list(recipe.get("accessory_ids") or ())
    occupied_sockets = {}
    for item_id in selected_ids:
        entry = items_cat.get(item_id)
        if entry is None:
            errors.append(f"Unknown catalog item {item_id!r}")
            continue
        allowed_forms = entry.get("forms")
        if allowed_forms and body.get("form") not in allowed_forms:
            errors.append(f"Item {item_id!r} is incompatible with form {body.get('form')!r}")
        allowed_bodies = entry.get("approved_bodies")
        if allowed_bodies and body_id not in allowed_bodies:
            errors.append(f"Item {item_id!r} has no approved fit for wearer {body_id!r}")
        if entry.get("rig_bind_hash") and body.get("rig_bind_hash") and entry["rig_bind_hash"] != body["rig_bind_hash"]:
            errors.append(f"Item {item_id!r} targets a different rig bind than {body_id!r}")
        sock = entry.get("socket")
        if sock:
            if sock in occupied_sockets:
                errors.append(f"Socket {sock!r} conflict between {occupied_sockets[sock]!r} and {item_id!r}")
            occupied_sockets[sock] = item_id
        if entry.get("kind") == "GARMENT" and entry.get("asset_mode") == "LAYOUT_PROVIDER_SOLID":
            warnings.append(f"Item {item_id!r} is a layout provider mesh; a draped garment requires a sewn simulated asset")
        if entry.get("hair_volume_mm") or entry.get("ornament_mass_g") or entry.get("occupies_hand"):
            retest_reasons.append(f"contact_input:{item_id}")

    exposed = [
        iid for iid, entry in sorted(items_cat.items())
        if (not entry.get("forms") or body.get("form") in entry["forms"])
        and (not entry.get("approved_bodies") or body_id in entry["approved_bodies"])
        and (not entry.get("rig_bind_hash") or entry["rig_bind_hash"] == body.get("rig_bind_hash"))
    ]
    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "occupied_sockets": occupied_sockets,
        "contact_test_inputs": {
            "body_measurements": {**body_meas, **recipe_meas},
            "occupied_hands": [s for s in occupied_sockets if "hand" in s.lower()],
            "retest_reasons": retest_reasons,
        },
        "exposed_options": exposed,
    }
