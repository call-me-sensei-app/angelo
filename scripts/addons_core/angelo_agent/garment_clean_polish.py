# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tailored garment surface polish: clamped rolled hems, collars, seam piping, rigid hardware & Seam AO.

All geometry builders operate cleanly on Blender ``bmesh`` data with clamped offsets so sharp corners
never invert or explode, keeping triangle counts within mobile/real-time budgets.
"""

import json
import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from .cloth_refit_pipeline import _mesh_world_arrays
from .garment_quad_transfer import compute_seam_ao_and_fold_masks
from .garment_studio_spec import (
    ATTR_FOLD_MASK,
    ATTR_PANEL_ID,
    ATTR_SEAM_AO,
    PATTERN_META_PROP,
    PHONE_TRI_BUDGET,
)

_UTILITY_VGROUPS = frozenset({
    "angelo_hem", "angelo_cuff", "angelo_collar", "angelo_seam",
    "angelo_pleat", "angelo_pin", "angelo_outline_weight",
})


def _utility_group_indices(obj):
    return {vg.index for vg in obj.vertex_groups if vg.name in _UTILITY_VGROUPS}

def _copy_vert_deform_and_shapes(src_v, dst_v, deform_layer, shape_layers, skip_groups=()):
    """Copy deform weights and relative shape-key deltas from ``src_v`` onto newly created ``dst_v``."""
    if deform_layer is not None:
        dst_d = dst_v[deform_layer]
        for gid, w in src_v[deform_layer].items():
            if gid not in skip_groups and w > 1e-6:
                dst_d[gid] = w
    for sk_layer in shape_layers:
        dst_v[sk_layer] = dst_v.co + (src_v[sk_layer] - src_v.co)


def _garment_forward_xy(garment_obj):
    """Return unit ``(fx, fy)`` world front direction from pattern metadata (canonical fallback ``(0, -1)``)."""
    raw = garment_obj.data.get(PATTERN_META_PROP)
    if raw:
        try:
            fwd = json.loads(str(raw)).get("forward_xy")
            if isinstance(fwd, (list, tuple)) and len(fwd) >= 2:
                fx, fy = float(fwd[0]), float(fwd[1])
                ln = math.hypot(fx, fy)
                if ln > 1e-5:
                    return fx / ln, fy / ln
        except (TypeError, ValueError):
            pass
    return 0.0, -1.0

_PANEL_PALETTE = (
    (0.85, 0.25, 0.25, 1.0), (0.25, 0.72, 0.35, 1.0), (0.25, 0.48, 0.88, 1.0),
    (0.88, 0.68, 0.20, 1.0), (0.70, 0.30, 0.82, 1.0), (0.22, 0.78, 0.78, 1.0),
)


def _group_vertex_set(obj, group_name):
    vg = obj.vertex_groups.get(group_name)
    if vg is None:
        return set()
    idx = vg.index
    return {v.index for v in obj.data.vertices if any(g.group == idx and g.weight > 0.1 for g in v.groups)}


def weld_pattern_seams(garment_obj, seam_pairs, merge_dist_m=0.012):
    """Merge closed seam vertex pairs (including 3/4-way armhole/shoulder junctions) via Union-Find."""
    if not seam_pairs or len(garment_obj.data.vertices) == 0:
        return 0
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    n = len(bm.verts)
    parent = {}

    def _find(i):
        while parent.get(i, i) != i:
            parent[i] = parent.get(parent[i], parent[i])
            i = parent[i]
        return i

    gate = max(float(merge_dist_m) * 4.5, 0.065)
    for pair in seam_pairs:
        a, b = int(pair[0]), int(pair[1])
        if 0 <= a < n and 0 <= b < n and a != b:
            if (bm.verts[a].co - bm.verts[b].co).length <= gate:
                ra, rb = _find(a), _find(b)
                if ra != rb:
                    parent[rb] = ra

    groups = {}
    for idx in parent:
        r = _find(idx)
        groups.setdefault(r, []).append(idx)
    for r in list(groups.keys()):
        if r not in groups[r]:
            groups[r].append(r)

    shape_layers = list(bm.verts.layers.shape.values())
    targetmap = {}
    welded = 0
    for root, members in groups.items():
        if len(members) < 2:
            continue
        centroid = sum((bm.verts[m].co for m in members), Vector((0.0, 0.0, 0.0))) / float(len(members))
        v_root = bm.verts[root]
        v_root.co = centroid
        for sk in shape_layers:
            sk_c = sum((bm.verts[m][sk] for m in members), Vector((0.0, 0.0, 0.0))) / float(len(members))
            v_root[sk] = sk_c
        for m in members:
            if m != root:
                vm = bm.verts[m]
                vm.co = centroid
                targetmap[vm] = v_root
                welded += 1

    if targetmap:
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(garment_obj.data)
        garment_obj.data.update()
    bm.free()
    return welded


def apply_rolled_hem_rim(garment_obj, rim_mm=2.4):
    """Extrude open cloth boundary loops into a clamped 2-ring rolled return lip (zero full inner-wall waste)."""
    rim_m = max(0.0, float(rim_mm) * 0.001)
    if rim_m <= 1e-5 or len(garment_obj.data.polygons) == 0:
        return 0
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.normal_update()

    boundary_edges = [e for e in bm.edges if e.is_boundary and len(e.link_faces) == 1]
    if not boundary_edges:
        bm.free()
        return 0

    # Clamp rim thickness to <= 45% of shortest incident boundary edge so corners never self-intersect.
    min_edge = min((e.calc_length() for e in boundary_edges if e.calc_length() > 1e-6), default=rim_m * 4.0)
    eff_rim = min(rim_m, max(0.0005, min_edge * 0.45))

    # Ring 1: rounded lip inward along negative vertex normal.
    shape_layers = list(bm.verts.layers.shape.values())
    res1 = bmesh.ops.extrude_edge_only(bm, edges=boundary_edges)
    verts1 = [el for el in res1["geom"] if isinstance(el, bmesh.types.BMVert)]
    edges1 = [el for el in res1["geom"] if isinstance(el, bmesh.types.BMEdge)]
    for v in verts1:
        off = (v.normal if v.normal.length > 1e-6 else Vector((0.0, -1.0, 0.0))).normalized() * eff_rim
        v.co -= off
        for sk in shape_layers:
            v[sk] = v[sk] - off

    # Ring 2: clean tucked return parallel to adjacent face tangent (gives solid silhouette rim at 2x fewer tris).
    res2 = bmesh.ops.extrude_edge_only(bm, edges=edges1)
    verts2 = [el for el in res2["geom"] if isinstance(el, bmesh.types.BMVert)]
    for v in verts2:
        off = (v.normal if v.normal.length > 1e-6 else Vector((0.0, -1.0, 0.0))).normalized() * (eff_rim * 0.65)
        v.co -= off
        for sk in shape_layers:
            v[sk] = v[sk] - off

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(garment_obj.data)
    garment_obj.data.update()
    bm.free()
    return len(verts1) + len(verts2)


def add_structured_collar(garment_obj, height_mm=20.0, fold_mm=11.0):
    """Build a smooth manifold folded collar band stitched onto ``angelo_collar``."""
    collar_set = _group_vertex_set(garment_obj, "angelo_collar")
    if len(collar_set) < 4:
        return 0
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    deform_layer = bm.verts.layers.deform.active
    shape_layers = list(bm.verts.layers.shape.values())

    collar_edges = [
        e for e in bm.edges
        if e.is_boundary and e.verts[0].index in collar_set and e.verts[1].index in collar_set
    ]
    if len(collar_edges) < 2:
        bm.free()
        return 0

    h_m = max(0.008, float(height_mm) * 0.001)
    f_m = max(0.004, float(fold_mm) * 0.001)
    # Stitch structured collar band directly onto the manifold neckline loop so it never floats loose.
    # Order boundary chain vertices along connected edges.
    adj = {}
    for e in collar_edges:
        a, b = e.verts[0], e.verts[1]
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    visited = set()
    added_faces = 0
    for start in sorted(adj, key=lambda v: v.index):
        if start in visited:
            continue
        # Walk open chain from endpoint if possible.
        cur = start
        if len(adj[cur]) == 2:
            # Find endpoint in component if chain is open.
            comp, q = [], [cur]
            seen_c = {cur}
            while q:
                u = q.pop()
                comp.append(u)
                for nb in adj[u]:
                    if nb not in seen_c:
                        seen_c.add(nb)
                        q.append(nb)
            end_v = next((u for u in comp if len(adj[u]) == 1), None)
            if end_v is not None:
                cur = end_v
        chain = []
        prev = None
        while cur is not None and cur not in visited:
            visited.add(cur)
            chain.append(cur)
            nxt = next((nb for nb in adj[cur] if nb != prev and nb not in visited), None)
            prev, cur = cur, nxt
        if len(chain) < 3:
            continue
        is_closed = chain[0] in adj.get(chain[-1], ())
        n_ch = len(chain)
        raw_n = []
        for v in chain:
            nrm = v.normal.normalized() if v.normal.length > 1e-6 else Vector((0.0, -1.0, 0.0))
            n_xy = Vector((nrm.x, nrm.y, 0.0))
            raw_n.append(n_xy.normalized() if n_xy.length > 0.15 else nrm)
        # Smooth outward normals along the collar loop so shoulder corners never twist or spike.
        sm_n = []
        for i in range(n_ch):
            im = (i - 1) % n_ch if is_closed else max(0, i - 1)
            ip = (i + 1) % n_ch if is_closed else min(n_ch - 1, i + 1)
            nv = raw_n[im] * 0.25 + raw_n[i] * 0.50 + raw_n[ip] * 0.25
            sm_n.append(nv.normalized() if nv.length > 1e-5 else raw_n[i])
        ring_base = list(chain)
        ring_top, ring_fold = [], []
        for i, v in enumerate(chain):
            n_out = sm_n[i]
            if is_closed:
                taper = 1.0
            else:
                et = min(i, n_ch - 1 - i) / max(1.5, 0.25 * n_ch)
                et = max(0.0, min(1.0, et))
                taper = 0.28 + 0.72 * (et * et * (3.0 - 2.0 * et))
            hl, fl = h_m * taper, f_m * taper
            p1 = v.co + Vector((0.0, 0.0, hl)) + n_out * 0.003
            p2 = p1 + n_out * (fl * 0.78) - Vector((0.0, 0.0, fl * 0.55))
            vt = bm.verts.new(p1)
            vf = bm.verts.new(p2)
            _copy_vert_deform_and_shapes(v, vt, deform_layer, shape_layers)
            _copy_vert_deform_and_shapes(v, vf, deform_layer, shape_layers)
            ring_top.append(vt)
            ring_fold.append(vf)
        seg_count = len(chain) if is_closed else (len(chain) - 1)
        for i in range(seg_count):
            j = (i + 1) % len(chain)
            try:
                bm.faces.new((ring_base[i], ring_base[j], ring_top[j], ring_top[i]))
                bm.faces.new((ring_top[i], ring_top[j], ring_fold[j], ring_fold[i]))
                added_faces += 2
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(garment_obj.data)
    garment_obj.data.update()
    bm.free()
    return added_faces


def add_seam_piping_tubes(garment_obj, radius_mm=1.4, sides=6):
    """Sweep lightweight uniform-radius tubular piping beads along ``angelo_seam`` edge chains."""
    r_m = max(0.0, float(radius_mm) * 0.001)
    if r_m <= 1e-5:
        return 0
    seam_set = _group_vertex_set(garment_obj, "angelo_seam")
    if len(seam_set) < 2:
        return 0
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    deform_layer = bm.verts.layers.deform.active
    shape_layers = list(bm.verts.layers.shape.values())

    seam_edges = [e for e in bm.edges if e.verts[0].index in seam_set and e.verts[1].index in seam_set]
    if not seam_edges:
        bm.free()
        return 0

    added_faces = 0
    s_n = max(4, min(8, int(sides)))
    for e in seam_edges:
        a, b = e.verts[0], e.verts[1]
        seg = b.co - a.co
        if seg.length < 1e-5:
            continue
        t_dir = seg.normalized()
        n_avg = (a.normal + b.normal)
        n_dir = n_avg.normalized() if n_avg.length > 1e-6 else Vector((0.0, -1.0, 0.0))
        b_dir = t_dir.cross(n_dir)
        if b_dir.length < 1e-6:
            b_dir = t_dir.cross(Vector((0.0, 0.0, 1.0)))
        if b_dir.length < 1e-6:
            continue
        b_dir.normalize()
        n_orth = b_dir.cross(t_dir).normalized()
        c0 = a.co + n_orth * (r_m * 0.65)
        c1 = b.co + n_orth * (r_m * 0.65)
        ring0, ring1 = [], []
        for k in range(s_n):
            ang = 2.0 * math.pi * k / float(s_n)
            off = (b_dir * math.cos(ang) + n_orth * math.sin(ang)) * r_m
            v0 = bm.verts.new(c0 + off)
            v1 = bm.verts.new(c1 + off)
            _copy_vert_deform_and_shapes(a, v0, deform_layer, shape_layers)
            _copy_vert_deform_and_shapes(b, v1, deform_layer, shape_layers)
            ring0.append(v0)
            ring1.append(v1)
        for k in range(s_n):
            k1 = (k + 1) % s_n
            try:
                bm.faces.new((ring0[k], ring0[k1], ring1[k1], ring1[k]))
                added_faces += 1
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(garment_obj.data)
    garment_obj.data.update()
    bm.free()
    return added_faces


def add_rigid_hardware(garment_obj, mode="BUTTONS", count=4):
    """Attach crisp disconnected rigid-frame hardware islands (BUTTONS, ZIPPER, BUCKLES) along front edge."""
    mode_u = str(mode or "NONE").upper()
    if mode_u == "NONE" or len(garment_obj.data.vertices) < 4:
        return 0
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    deform_layer = bm.verts.layers.deform.active
    shape_layers = list(bm.verts.layers.shape.values())

    # Select outward front-facing main-panel placket vertices (orient-aware; exclude rolled-hem tucked lips).
    fx, fy = _garment_forward_xy(garment_obj)
    skip_util = _utility_group_indices(garment_obj)
    e_lens = sorted(e.calc_length() for e in bm.edges if e.calc_length() > 1e-6)
    med_e = e_lens[len(e_lens) // 2] if e_lens else 0.01
    front_cands = [
        v for v in bm.verts
        if (v.normal.x * fx + v.normal.y * fy) > 0.25 and any(e.calc_length() >= med_e * 0.45 for e in v.link_edges)
    ]
    if len(front_cands) < 6:
        front_cands = list(bm.verts)
    if mode_u == "BUTTONS":
        # Keep buttons aligned cleanly along one consistent front placket (left/+lat side on open-front garments).
        pos_lat = [v for v in front_cands if (-fy * v.co.x + fx * v.co.y) >= -0.004]
        if len(pos_lat) >= 4:
            front_cands = pos_lat
    front_verts = sorted(
        front_cands,
        key=lambda v: (abs(-fy * v.co.x + fx * v.co.y) * 2.5 - (v.co.x * fx + v.co.y * fy)),
    )[:max(12, len(front_cands) // 5)]
    if not front_verts:
        bm.free()
        return 0
    zs = sorted(v.co.z for v in front_verts)
    z_lo, z_hi = zs[0], zs[-1]
    span = max(z_hi - z_lo, 0.04)

    n_items = max(2, min(8, int(count))) if mode_u == "BUTTONS" else (1 if mode_u == "BUCKLES" else 5)
    placed = 0
    for k in range(n_items):
        t = 0.22 + 0.58 * (k / float(max(1, n_items - 1))) if n_items > 1 else 0.5
        zt = z_lo + t * span
        anchor = min(front_verts, key=lambda v: abs(v.co.z - zt) + abs(-fy * v.co.x + fx * v.co.y) * 0.6)
        nrm = anchor.normal.normalized() if anchor.normal.length > 1e-6 else Vector((fx, fy, 0.0))
        up = Vector((0.0, 0.0, 1.0))
        side = up.cross(nrm)
        side = side.normalized() if side.length > 1e-5 else Vector((1.0, 0.0, 0.0))
        up_o = nrm.cross(side).normalized()
        rot = Matrix((side, up_o, nrm)).transposed().to_4x4()
        center = anchor.co + nrm * 0.0032
        if mode_u == "BUTTONS":
            mat = Matrix.Translation(center) @ rot @ Matrix.Diagonal((0.0065, 0.0065, 0.0022, 1.0))
            created = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=8, radius1=1.0, radius2=0.88, depth=1.0, matrix=mat)
        elif mode_u == "ZIPPER":
            sx, sy, sz = (0.0055, 0.011, 0.0026) if k == n_items - 1 else (0.004, 0.004, 0.002)
            mat = Matrix.Translation(center) @ rot @ Matrix.Diagonal((sx, sy, sz, 1.0))
            created = bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
        else:  # BUCKLES
            mat = Matrix.Translation(center) @ rot @ Matrix.Diagonal((0.022, 0.016, 0.0035, 1.0))
            created = bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
        for nv in created.get("verts", ()):
            _copy_vert_deform_and_shapes(anchor, nv, deform_layer, shape_layers, skip_groups=skip_util)
        placed += 1

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(garment_obj.data)
    garment_obj.data.update()
    bm.free()
    return placed


def write_garment_bake_attributes(garment_obj, panel_ids=None):
    """Write ``angelo_seam_ao``, ``angelo_panel_id``, and ``angelo_fold_mask`` color attributes for shaders & bakes."""
    mesh = garment_obj.data
    n_v = len(mesh.vertices)
    if n_v == 0:
        return {"seam_ao_min": 1.0, "fold_mask_max": 0.0}
    verts, edges, tris = _mesh_world_arrays(garment_obj)
    seam_v = _group_vertex_set(garment_obj, "angelo_seam")
    pleat_v = _group_vertex_set(garment_obj, "angelo_pleat")
    seam_ao, fold_mask = compute_seam_ao_and_fold_masks(verts, edges, tris, seam_verts=seam_v, pleat_verts=pleat_v)

    def _ensure_col(name, domain):
        attr = mesh.color_attributes.get(name)
        if attr is not None and (attr.domain != domain or attr.data_type != "BYTE_COLOR"):
            mesh.color_attributes.remove(attr)
            attr = None
        if attr is None:
            attr = mesh.color_attributes.new(name=name, type="BYTE_COLOR", domain=domain)
        return attr

    ao_attr = _ensure_col(ATTR_SEAM_AO, "POINT")
    fold_attr = _ensure_col(ATTR_FOLD_MASK, "POINT")
    for i in range(n_v):
        v_ao = float(seam_ao[i])
        v_fm = float(fold_mask[i])
        ao_attr.data[i].color = (v_ao, v_ao, v_ao, 1.0)
        fold_attr.data[i].color = (v_fm, v_fm, v_fm, 1.0)

    pid_attr = _ensure_col(ATTR_PANEL_ID, "CORNER")
    n_p = len(mesh.polygons)
    for pi, poly in enumerate(mesh.polygons):
        pid = int(panel_ids[pi]) if (panel_ids is not None and pi < len(panel_ids)) else int(poly.material_index)
        col = _PANEL_PALETTE[pid % len(_PANEL_PALETTE)]
        for li in poly.loop_indices:
            pid_attr.data[li].color = col

    mesh.update()
    return {
        "seam_ao_min": round(float(seam_ao.min()), 4) if n_v else 1.0,
        "fold_mask_max": round(float(fold_mask.max()), 4) if n_v else 0.0,
    }


def audit_garment_topology(garment_obj):
    """Return quantitative topology, UV, manifold, and phone-budget metrics for ``garment_obj``."""
    mesh = garment_obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    n_faces = len(bm.faces)
    n_quads = sum(1 for f in bm.faces if len(f.verts) == 4)
    n_tris_raw = sum(1 for f in bm.faces if len(f.verts) == 3)
    n_ngons = sum(1 for f in bm.faces if len(f.verts) > 4)
    tri_count = sum(max(1, len(f.verts) - 2) for f in bm.faces)
    non_manifold = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
    degen_faces = sum(1 for f in bm.faces if f.calc_area() <= 1e-10)
    bm.free()
    quad_ratio = round(n_quads / float(max(1, n_faces)), 4)
    return {
        "verts": len(mesh.vertices),
        "faces": n_faces,
        "quads": n_quads,
        "tris_raw": n_tris_raw,
        "ngons": n_ngons,
        "tri_count": tri_count,
        "quad_ratio": quad_ratio,
        "non_manifold_edges": non_manifold,
        "degenerate_faces": degen_faces,
        "within_phone_budget": tri_count <= PHONE_TRI_BUDGET,
        "phone_tri_budget": PHONE_TRI_BUDGET,
    }
