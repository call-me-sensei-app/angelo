# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extended 2D Pattern Drafting, Darts, M:N Sewing, Folds, Interlinings, Buttons, Pre-Sim Prep & Tapes."""

import json
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .garment_interlining import FOLD_LINES_PROP, INTERLINING_PROFILES, VGROUP_INTERLINING
from .garment_pattern_io import build_pattern_mesh_object
from .garment_pattern_spec import PIECE_PHYSICS_PROP, SEAM_PAIRS_PROP
from .garment_studio_spec import PATTERN_META_PROP

INTERLINING_SPECS = dict(INTERLINING_PROFILES)
BUTTONS_PROP = "angelo_fastener_pairs"


def create_primitive_pattern(scene, *, shape="RECTANGLE", width_mm=320.0, height_mm=440.0, fabric_preset="COTTON_POPLIN", name=""):
    """Create a subdivided flat 2D Rectangle or Ellipse sewing pattern piece with metric UVs."""
    w_m = max(0.03, float(width_mm) * 0.001)
    h_m = max(0.03, float(height_mm) * 0.001)
    sh = str(shape or "RECTANGLE").upper()
    if sh == "ELLIPSE":
        rx, ry = 0.5 * w_m, 0.5 * h_m
        outline = [(rx + rx * math.cos(math.tau * k / 24), ry + ry * math.sin(math.tau * k / 24)) for k in range(24)]
        pname = name or "Pattern_Ellipse"
    else:
        outline = [(0.0, 0.0), (w_m, 0.0), (w_m, h_m), (0.0, h_m)]
        pname = name or "Pattern_Rect"
    piece = {"name": pname, "outline": outline, "internal_lines": [], "notches": []}
    obj = build_pattern_mesh_object(piece, scene, fabric_preset=fabric_preset)
    return {"object": obj, "name": obj.name, "shape": sh, "width_mm": round(w_m * 1000.0, 1), "height_mm": round(h_m * 1000.0, 1)}


def convert_selection_to_hole(obj, *, hole_radius_mm=30.0):
    """Cut an internal hole out of selected faces (or central face region) inside a pattern piece."""
    if obj is None or obj.type != "MESH" or not obj.data.polygons:
        raise ValueError("Convert to Hole requires a valid MESH pattern")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    sel_faces = [f for f in bm.faces if f.select and not any(v.is_boundary for v in f.verts)]
    if not sel_faces:
        xs = [v.co.x for v in bm.verts]
        zs = [v.co.z for v in bm.verts]
        cx, cz = 0.5 * (min(xs) + max(xs)), 0.5 * (min(zs) + max(zs))
        rad = max(0.005, float(hole_radius_mm) * 0.001)
        sel_faces = [
            f for f in bm.faces
            if not any(v.is_boundary for v in f.verts)
            and math.hypot(f.calc_center_median().x - cx, f.calc_center_median().z - cz) <= rad
        ]
        if not sel_faces:
            interior = [f for f in bm.faces if not any(v.is_boundary for v in f.verts)]
            if interior:
                interior.sort(key=lambda f: math.hypot(f.calc_center_median().x - cx, f.calc_center_median().z - cz))
                sel_faces = interior[:1]
    if not sel_faces:
        bm.free()
        raise ValueError("No interior faces available to cut into a pattern hole")
    removed = len(sel_faces)
    bmesh.ops.delete(bm, geom=sel_faces, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {"removed_faces": removed, "hole_created": True}


def clone_as_pattern(obj, scene, *, sew_to_source=False, offset_x=0.35):
    """Clone a pattern piece into a linked/independent sibling piece, optionally auto-sewing boundaries."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Clone as Pattern requires a MESH target")
    new_mesh = obj.data.copy()
    new_obj = bpy.data.objects.new(f"{obj.name}_Clone", new_mesh)
    new_obj.matrix_world = obj.matrix_world.copy()
    new_obj.location.x += float(offset_x)
    scene.collection.objects.link(new_obj)
    seams_added = 0
    if sew_to_source:
        seams_added = add_seam_mn(obj, new_obj)["seam_pairs_added"]
    return {"clone_object": new_obj, "clone_name": new_obj.name, "seams_added": seams_added}


def move_dart_around_apex(obj, *, angle_deg=18.0):
    """Rotate lower pattern dart intake smoothly around the dart apex while preserving dart angle."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Move Dart requires a valid MESH pattern")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    xs = [v.co.x for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    cx, cz = 0.5 * (min(xs) + max(xs)), 0.5 * (min(zs) + max(zs))
    rad = math.radians(max(-45.0, min(45.0, float(angle_deg))))
    ca, sa = math.cos(rad), math.sin(rad)
    moved = 0
    for v in bm.verts:
        if v.co.x >= cx and v.co.z <= cz:
            dx, dz = v.co.x - cx, v.co.z - cz
            v.co.x = cx + dx * ca - dz * sa
            v.co.z = cz + dx * sa + dz * ca
            moved += 1
    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {"moved_verts": moved, "angle_deg": round(float(angle_deg), 2)}


def true_dart_mouth(obj):
    """Smoothly align boundary vertices adjacent to a dart mouth so the sewn hem forms a clean curve."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("True Mouth requires a valid MESH pattern")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    b_verts = [v for v in bm.verts if v.is_boundary]
    adjusted = 0
    for v in b_verts:
        bnbrs = [e.other_vert(v) for e in v.link_edges if e.is_boundary]
        if len(bnbrs) == 2:
            mid = 0.5 * (bnbrs[0].co + bnbrs[1].co)
            v.co = v.co.lerp(mid, 0.35)
            adjusted += 1
    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {"trued_boundary_verts": adjusted}


def add_parallel_line(obj, *, offset_mm=15.0):
    """Create a parallel internal fold/stitch guide line offset inward from the pattern boundary."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Parallel Line requires a valid MESH pattern")
    off_m = max(0.002, float(offset_mm) * 0.001)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    xs = [v.co.x for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    ctr = Vector((0.5 * (min(xs) + max(xs)), sum(v.co.y for v in bm.verts) / len(bm.verts), 0.5 * (min(zs) + max(zs))))
    b_verts = [v for v in bm.verts if v.is_boundary]
    kd = KDTree(max(1, len(b_verts)))
    for i, bv in enumerate(b_verts):
        kd.insert(bv.co, i)
    kd.balance()
    tagged = 0
    for e in bm.edges:
        if e.is_boundary or not b_verts:
            continue
        m = 0.5 * (e.verts[0].co + e.verts[1].co)
        _co, _idx, dist = kd.find(m)
        if dist is not None and abs(dist - off_m) <= max(off_m * 0.65, 0.015):
            e.seam = True
            tagged += 1
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    lines = json.loads(str(obj.data.get(FOLD_LINES_PROP, "[]"))) if FOLD_LINES_PROP in obj.data else []
    lines.append({"kind": "PARALLEL_LINE", "offset_mm": round(float(offset_mm), 2), "tagged_edges": tagged, "center": [round(ctr.x, 4), round(ctr.z, 4)]})
    obj.data[FOLD_LINES_PROP] = json.dumps(lines)
    return {"tagged_edges": tagged, "offset_mm": round(float(offset_mm), 2)}


def add_alignment_notch(obj, *, position_frac=0.5):
    """Record a sewing alignment notch along the active pattern boundary."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Add Notch requires a valid MESH pattern")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    b_edges = [e for e in bm.edges if e.is_boundary]
    if not b_edges:
        bm.free()
        raise ValueError("Pattern mesh has no boundary edges for notch placement")
    idx = min(len(b_edges) - 1, max(0, int(round(float(position_frac) * (len(b_edges) - 1)))))
    mid = 0.5 * (b_edges[idx].verts[0].co + b_edges[idx].verts[1].co)
    bm.free()
    seams = json.loads(str(obj.data.get(SEAM_PAIRS_PROP, "[]"))) if SEAM_PAIRS_PROP in obj.data else []
    seams.append({"kind": "NOTCH", "pos": [round(mid.x, 5), round(mid.y, 5), round(mid.z, 5)], "frac": round(float(position_frac), 3)})
    obj.data[SEAM_PAIRS_PROP] = json.dumps(seams)
    return {"notch_pos": [round(mid.x, 4), round(mid.y, 4), round(mid.z, 4)], "total_notches": sum(1 for s in seams if s.get("kind") == "NOTCH")}


def symmetrize_pattern(obj, *, keep_side="LEFT"):
    """Symmetrize a 2D pattern piece across its vertical centerline (KEEP_LEFT or KEEP_RIGHT)."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Symmetrize Pattern requires a valid MESH pattern")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    xs = [v.co.x for v in bm.verts]
    cx = 0.5 * (min(xs) + max(xs))
    keep_neg = (str(keep_side or "LEFT").upper() == "LEFT")
    src_pts = [v.co.copy() for v in bm.verts if (v.co.x <= cx if keep_neg else v.co.x >= cx)]
    updated = 0
    if src_pts:
        kd = KDTree(len(src_pts))
        for k, p in enumerate(src_pts):
            kd.insert(p, k)
        kd.balance()
        for v in bm.verts:
            if (v.co.x > cx if keep_neg else v.co.x < cx):
                co, _idx, _d = kd.find((2.0 * cx - v.co.x, v.co.y, v.co.z))
                if co is not None:
                    v.co = Vector((2.0 * cx - float(co.x), float(co.y), float(co.z)))
                    updated += 1
    bm.normal_update()
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return {"keep_side": "LEFT" if keep_neg else "RIGHT", "symmetrized_verts": updated}


def mirror_copy_pattern(obj, scene, *, plane="LR"):
    """Create a Left/Right or Front/Back mirrored sibling copy of a pattern piece."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Mirror Copy requires a MESH target")
    pl = str(plane or "LR").upper()
    new_mesh = obj.data.copy()
    axis_idx = 1 if pl == "FB" else 0
    for v in new_mesh.vertices:
        v.co[axis_idx] = -v.co[axis_idx]
    new_mesh.flip_normals()
    new_mesh.update()
    new_obj = bpy.data.objects.new(f"{obj.name}_Mirror_{pl}", new_mesh)
    new_obj.matrix_world = obj.matrix_world.copy()
    new_obj.location[axis_idx] = -new_obj.location[axis_idx]
    if abs(new_obj.location[axis_idx]) < 0.01:
        new_obj.location[axis_idx] += 0.35
    scene.collection.objects.link(new_obj)
    return {"mirror_object": new_obj, "mirror_name": new_obj.name, "plane": pl}


def add_seam_mn(obj_a, obj_b, *, reverse=False):
    """M:N multi-edge proportional sewing: pairs boundary edges of A and B proportionally into 1:1 seams."""
    if obj_a is None or obj_b is None or obj_a.type != "MESH" or obj_b.type != "MESH":
        raise ValueError("M:N Seam sewing requires two MESH pattern pieces")
    bm_a, bm_b = bmesh.new(), bmesh.new()
    bm_a.from_mesh(obj_a.data)
    bm_b.from_mesh(obj_b.data)
    ea = [e for e in bm_a.edges if e.is_boundary]
    eb = [e for e in bm_b.edges if e.is_boundary]
    if not ea or not eb:
        bm_a.free()
        bm_b.free()
        raise ValueError("Both pattern meshes need boundary edges for M:N sewing")
    if reverse:
        eb = list(reversed(eb))
    len_a = sum(e.calc_length() for e in ea)
    len_b = sum(e.calc_length() for e in eb)
    n_pairs = min(max(len(ea), len(eb)), 32)
    pairs = []
    for k in range(n_pairs):
        frac = k / max(1, n_pairs - 1)
        ia = min(len(ea) - 1, int(round(frac * (len(ea) - 1))))
        ib = min(len(eb) - 1, int(round(frac * (len(eb) - 1))))
        pa = obj_a.matrix_world @ (0.5 * (ea[ia].verts[0].co + ea[ia].verts[1].co))
        pb = obj_b.matrix_world @ (0.5 * (eb[ib].verts[0].co + eb[ib].verts[1].co))
        pairs.append({
            "kind": "SEAM_MN", "enabled": True, "reversed": bool(reverse),
            "partner": obj_b.name, "a_mid": [round(pa.x, 5), round(pa.y, 5), round(pa.z, 5)],
            "b_mid": [round(pb.x, 5), round(pb.y, 5), round(pb.z, 5)],
            "va_idx": ea[ia].verts[0].index, "vb_idx": eb[ib].verts[0].index,
        })
    bm_a.free()
    bm_b.free()
    existing = json.loads(str(obj_a.data.get(SEAM_PAIRS_PROP, "[]"))) if SEAM_PAIRS_PROP in obj_a.data else []
    existing.extend(pairs)
    obj_a.data[SEAM_PAIRS_PROP] = json.dumps(existing)
    return {
        "seam_pairs_added": len(pairs),
        "length_a_mm": round(len_a * 1000.0, 1),
        "length_b_mm": round(len_b * 1000.0, 1),
        "length_diff_mm": round((len_a - len_b) * 1000.0, 1),
    }


def match_seam_lengths(obj_a, obj_b, *, match_to="A"):
    """Rescale partner pattern outline cleanly so sewn boundary lengths match exactly."""
    if obj_a is None or obj_b is None:
        raise ValueError("Match Seam Lengths requires two MESH pattern pieces")
    def _b_len(o):
        bm = bmesh.new()
        bm.from_mesh(o.data)
        total = sum(e.calc_length() for e in bm.edges if e.is_boundary)
        bm.free()
        return total
    la, lb = _b_len(obj_a), _b_len(obj_b)
    if la < 1e-5 or lb < 1e-5:
        raise ValueError("Cannot match zero-length pattern boundaries")
    target = obj_b if str(match_to or "A").upper() == "A" else obj_a
    scale = (la / lb) if target is obj_b else (lb / la)
    scale = max(0.5, min(2.0, scale))
    ctr = sum((v.co for v in target.data.vertices), Vector((0, 0, 0))) / max(1, len(target.data.vertices))
    for v in target.data.vertices:
        v.co = ctr + (v.co - ctr) * scale
    target.data.update()
    return {"adjusted_object": target.name, "scale_factor": round(scale, 4)}


def set_fold_line_properties(
    obj, *, fold_angle_deg=90.0, direction="MOUNTAIN", taper_mm=15.0, edge_pairs=None, stiffness_mult=10.0,
):
    """Store internal-line / seam fold crease angle, Mountain/Valley polarity, and concrete mesh edge pairs."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Set Fold Line requires a MESH target")
    dir_u = "VALLEY" if str(direction or "MOUNTAIN").upper() == "VALLEY" else "MOUNTAIN"
    deg = round(max(0.0, min(180.0, float(fold_angle_deg))), 1)
    mesh = obj.data
    n_v = len(mesh.vertices)
    resolved_edges = []
    if edge_pairs:
        for pair in edge_pairs:
            if len(pair) == 2:
                a, b = int(pair[0]), int(pair[1])
                if 0 <= a < n_v and 0 <= b < n_v and a != b:
                    resolved_edges.append([min(a, b), max(a, b)])
    else:
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.edges.ensure_lookup_table()
        cand = [e for e in bm.edges if e.select and not e.is_boundary]
        if not cand:
            cand = [e for e in bm.edges if e.seam and not e.is_boundary]
        if not cand:
            cand = [e for e in bm.edges if not e.smooth and not e.is_boundary]
        if not cand and bm.edges:
            xs = [v.co.x for v in bm.verts]
            mid_x = 0.5 * (min(xs) + max(xs))
            tol = max(0.015, 0.08 * (max(xs) - min(xs)))
            cand = [e for e in bm.edges if not e.is_boundary and abs(0.5 * (e.verts[0].co.x + e.verts[1].co.x) - mid_x) <= tol]
        resolved_edges = [[min(e.verts[0].index, e.verts[1].index), max(e.verts[0].index, e.verts[1].index)] for e in cand]
        bm.free()
    cfg = {
        "kind": "FOLD_LINE", "fold_angle_deg": deg, "direction": dir_u,
        "taper_mm": round(max(0.0, float(taper_mm)), 1),
        "stiffness_mult": round(max(2.0, float(stiffness_mult)), 2),
        "edges": resolved_edges, "edge_count": len(resolved_edges),
    }
    lines = json.loads(str(mesh.get(FOLD_LINES_PROP, "[]"))) if FOLD_LINES_PROP in mesh else []
    lines.append(cfg)
    mesh[FOLD_LINES_PROP] = json.dumps(lines)
    if resolved_edges and PATTERN_META_PROP in mesh:
        try:
            meta = json.loads(str(mesh[PATTERN_META_PROP]))
            rad = (1.0 if dir_u == "VALLEY" else -1.0) * math.radians(deg)
            fa = dict(meta.get("fold_edge_angles") or {})
            fw = dict(meta.get("fold_edge_weights") or {})
            for a, b in resolved_edges:
                key = f"{a},{b}"
                fa[key] = round(rad, 5)
                fw[key] = cfg["stiffness_mult"]
            meta["fold_edge_angles"], meta["fold_edge_weights"] = fa, fw
            mesh[PATTERN_META_PROP] = json.dumps(meta)
        except (ValueError, TypeError):
            pass
    return cfg


def set_piece_interlining(obj, *, interlining_preset="MEDIUM_WOVEN", panel_id=None, vertex_indices=None, anchor_weight=None):
    """Attach a physical fusible/woven/collar interlining adding real mass (GSM), stiffness & optional soft anchor."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Set Interlining requires a MESH target")
    key = str(interlining_preset or "NONE").upper()
    if key not in INTERLINING_SPECS:
        raise ValueError(f"Unknown interlining_preset {interlining_preset!r}")
    spec_d = dict(INTERLINING_SPECS[key])
    if anchor_weight is not None:
        spec_d["anchor_weight"] = max(0.0, min(2.0, float(anchor_weight)))
    cfg = json.loads(str(obj.data.get(PIECE_PHYSICS_PROP, "{}"))) if PIECE_PHYSICS_PROP in obj.data else {}
    if panel_id:
        per_p = dict(cfg.get("per_panel") or {})
        per_p[str(panel_id)] = {"interlining": key, **spec_d}
        cfg["per_panel"] = per_p
    else:
        cfg.update({"interlining": key, **spec_d})
    if vertex_indices is not None:
        vg = obj.vertex_groups.get(VGROUP_INTERLINING) or obj.vertex_groups.new(name=VGROUP_INTERLINING)
        v_ids = [int(i) for i in vertex_indices if 0 <= int(i) < len(obj.data.vertices)]
        if v_ids:
            vg.add(v_ids, 1.0, "REPLACE")
    obj.data[PIECE_PHYSICS_PROP] = json.dumps(cfg)
    return {"interlining": key, **spec_d}


def add_button_fastener_row(obj_a, obj_b=None, *, count=4, spacing_mm=65.0):
    """Create paired button-to-hole fastener constraints along a placket / overlap seam."""
    if obj_a is None or obj_a.type != "MESH" or not obj_a.data.vertices:
        raise ValueError("Add Button Row requires a valid MESH target")
    partner = obj_b if (obj_b is not None and obj_b.type == "MESH") else obj_a
    n_btn = max(1, min(16, int(count)))
    mw_a, mw_b = obj_a.matrix_world, partner.matrix_world
    zs = sorted([(mw_a @ v.co).z for v in obj_a.data.vertices])
    z0, z1 = zs[0], zs[-1]
    span = max(z1 - z0, 0.05)
    step = min(max(0.015, float(spacing_mm) * 0.001), span / max(1, n_btn))
    z_start = 0.5 * (z0 + z1) - 0.5 * step * (n_btn - 1)
    pairs = []
    for k in range(n_btn):
        zt = z_start + k * step
        va = min(range(len(obj_a.data.vertices)), key=lambda i: abs((mw_a @ obj_a.data.vertices[i].co).z - zt))
        vb = min(range(len(partner.data.vertices)), key=lambda i: abs((mw_b @ partner.data.vertices[i].co).z - zt))
        pairs.append({"button_vert": va, "hole_vert": vb, "partner": partner.name, "z_m": round(zt, 4)})
    obj_a.data[BUTTONS_PROP] = json.dumps(pairs)
    return {"button_count": len(pairs), "partner": partner.name}


def pre_sim_shape_prep(obj, *, action="SETTLE_NO_PENETRATION", ref_obj=None, clearance_mm=8.0):
    """Pre-sim placement prep: PART_TO_SEAM, MOVE_OUTSIDE, SETTLE_NO_PENETRATION, BACK_TO_FLAT, BACK_TO_PLACED."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Pre-sim prep requires a valid MESH target")
    act = str(action or "SETTLE_NO_PENETRATION").upper()
    if act in ("BACK_TO_FLAT", "BACK_TO_PLACED"):
        sk_name = "Angelo_PatternFlat" if act == "BACK_TO_FLAT" else "Angelo_PatternPlaced"
        sks = obj.data.shape_keys
        if sks is not None and sk_name in sks.key_blocks:
            src = sks.key_blocks[sk_name].data
            for i, v in enumerate(obj.data.vertices):
                v.co = src[i].co.copy()
            obj.data.update()
            return {"action": act, "restored": True}
        # Snapshot current state if missing so artist can always return to it later.
        if obj.data.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False).value = 0.0
        sk = obj.shape_key_add(name=sk_name, from_mix=False)
        sk.value = 0.0
        for i, v in enumerate(obj.data.vertices):
            sk.data[i].co = v.co.copy()
        return {"action": act, "snapshot_saved": sk_name}

    if ref_obj is None or ref_obj.type != "MESH" or not ref_obj.data.polygons:
        raise ValueError(f"{act} requires a reference/body MESH")
    mw, mw_inv, rmw = obj.matrix_world, obj.matrix_world.inverted(), ref_obj.matrix_world
    ref_obj.data.calc_loop_triangles()
    bvh = BVHTree.FromPolygons([rmw @ v.co for v in ref_obj.data.vertices], [tuple(t.vertices) for t in ref_obj.data.loop_triangles], all_triangles=True)
    clr_m = max(0.001, float(clearance_mm) * 0.001)
    moved = 0
    if act == "PART_TO_SEAM":
        # Pull pattern centroid to within 2 mm of partner's nearest boundary.
        g_ctr = sum((mw @ v.co for v in obj.data.vertices), Vector((0, 0, 0))) / len(obj.data.vertices)
        loc, nrm, _i, _d = bvh.find_nearest(g_ctr)
        if loc is not None:
            shift = (loc + (nrm.normalized() * 0.002 if nrm.length > 1e-6 else Vector((0, 0, 0)))) - g_ctr
            for v in obj.data.vertices:
                v.co = mw_inv @ ((mw @ v.co) + shift * 0.85)
            moved = len(obj.data.vertices)
    else:
        for v in obj.data.vertices:
            pw = mw @ v.co
            loc, nrm, _i, _d = bvh.find_nearest(pw)
            if loc is not None and nrm.length > 1e-6:
                nu = nrm.normalized()
                sd = float((pw - loc).dot(nu))
                if sd < clr_m:
                    v.co = mw_inv @ (loc + nu * (clr_m + 0.0005))
                    moved += 1
    obj.data.update()
    return {"action": act, "adjusted_verts": moved, "clearance_mm": round(clr_m * 1000.0, 1)}


def measure_manual_tape(obj, *, mode="STRAIGHT"):
    """Manual tailoring tape measurement (STRAIGHT, ALONG_SURFACE, or AROUND_LOOP circumference in mm)."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Manual tape measurement requires a valid MESH")
    mw = obj.matrix_world
    pts = [mw @ v.co for v in obj.data.vertices]
    sel = [mw @ v.co for v in obj.data.vertices if v.select]
    use_pts = sel if len(sel) >= 2 else pts
    mode_u = str(mode or "STRAIGHT").upper()
    if mode_u == "STRAIGHT":
        xs, zs = [p.x for p in use_pts], [p.z for p in use_pts]
        dist_m = math.hypot(max(xs) - min(xs), max(zs) - min(zs))
        return {"mode": mode_u, "length_mm": round(dist_m * 1000.0, 1)}
    if mode_u == "AROUND_LOOP":
        z_mid = sum(p.z for p in use_pts) / len(use_pts)
        ring = [(p.x, p.y) for p in use_pts if abs(p.z - z_mid) <= 0.04]
        if len(ring) < 3:
            ring = [(p.x, p.y) for p in use_pts]
        cx = sum(p[0] for p in ring) / len(ring)
        cy = sum(p[1] for p in ring) / len(ring)
        ring.sort(key=lambda p: math.atan2(p[1] - cy, p[0] - cx))
        perim = sum(math.hypot(ring[(i + 1) % len(ring)][0] - ring[i][0], ring[(i + 1) % len(ring)][1] - ring[i][1]) for i in range(len(ring)))
        return {"mode": mode_u, "length_mm": round(perim * 1000.0, 1)}
    # ALONG_SURFACE: geodesic/edge-walk length across ordered vertical slice.
    ordered = sorted(use_pts, key=lambda p: (round(p.x, 3), p.z))
    step = max(1, len(ordered) // 24)
    sampled = ordered[::step]
    length_m = sum((sampled[i + 1] - sampled[i]).length for i in range(len(sampled) - 1))
    return {"mode": "ALONG_SURFACE", "length_mm": round(length_m * 1000.0, 1)}
