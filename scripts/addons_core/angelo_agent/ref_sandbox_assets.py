# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sculpted CC0 studio mannequin and realistic hand loaders + geodesic skinning for Reference Studio.

Uses Angelo's bundled CC0 ``human_base_meshes`` (``body_female_stylized.blend``,
``body_male_stylized.blend``, ``hand_realistic.blend``) across macOS, Windows, and Linux so
Reference Studio delivers sculpted, studio-grade anatomy with zero external downloads.
"""

import collections
import heapq
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
import numpy as np

_MESH_DIR = Path(__file__).resolve().parent / "human_base_meshes"


def _geodesic_skin_weights(verts, edges, bone_segments, *, side_filter=None, smooth_iters=5, sigma=0.055):
    """Compute edge-graph geodesic bone weights with zero cross-limb / cross-finger bleed."""
    nv = len(verts)
    if nv == 0 or not bone_segments:
        return [{"Hips": 1.0} for _ in range(nv)]

    adj = [[] for _ in range(nv)]
    for a, b in edges:
        if a != b and 0 <= a < nv and 0 <= b < nv:
            d = float(np.linalg.norm(verts[b] - verts[a]))
            if d > 1e-7:
                adj[a].append((b, d))
                adj[b].append((a, d))

    nb = len(bone_segments)
    bnames = [b[0] for b in bone_segments]
    # Point-to-segment Euclidean distance for initial core seed assignment.
    seg_dist = np.full((nv, nb), np.inf, dtype=np.float64)
    for bi, (bname, p0, p1) in enumerate(bone_segments):
        a = np.asarray(p0, dtype=np.float64)
        ab = np.asarray(p1, dtype=np.float64) - a
        ab2 = max(float(np.dot(ab, ab)), 1e-9)
        t = np.clip(np.dot(verts - a[None, :], ab) / ab2, 0.0, 1.0)
        proj = a[None, :] + t[:, None] * ab[None, :]
        dist = np.linalg.norm(verts - proj, axis=1)
        if side_filter is not None:
            mask = side_filter(bname, verts)
            dist = np.where(mask, dist, np.inf)
        seg_dist[:, bi] = dist

    # Multi-source Dijkstra along mesh edges from core bone rings prevents Euclidean jumping
    # across air gaps (between fingers, arms-to-torso, thigh-to-thigh).
    geo_dist = np.full((nv, nb), np.inf, dtype=np.float64)
    nearest_b = np.argmin(seg_dist, axis=1)
    nearest_d = seg_dist[np.arange(nv), nearest_b]

    for bi in range(nb):
        # Seed vertices where bone bi is the closest bone and within tight proximity.
        seeds = np.flatnonzero(nearest_b == bi)
        if len(seeds) == 0:
            best = int(np.argmin(seg_dist[:, bi]))
            if math.isfinite(float(seg_dist[best, bi])):
                seeds = np.array([best], dtype=np.int32)
        if len(seeds) == 0:
            continue
        # Prioritize tight core vertices near the bone axis.
        d_seeds = seg_dist[seeds, bi]
        thresh = float(np.percentile(d_seeds, 60)) + 0.012
        core = seeds[d_seeds <= thresh]
        if len(core) == 0:
            core = seeds
        pq = []
        for vi in core.tolist():
            d0 = float(seg_dist[vi, bi]) * 0.35
            geo_dist[vi, bi] = d0
            heapq.heappush(pq, (d0, vi))
        max_reach = sigma * 6.5
        while pq:
            cd, u = heapq.heappop(pq)
            if cd > geo_dist[u, bi] + 1e-9 or cd > max_reach:
                continue
            for nb_v, elen in adj[u]:
                nd = cd + elen
                if nd < geo_dist[nb_v, bi]:
                    geo_dist[nb_v, bi] = nd
                    heapq.heappush(pq, (nd, nb_v))

    # Fallback for any isolated vertex not reached by Dijkstra.
    unreached = np.all(~np.isfinite(geo_dist), axis=1)
    if np.any(unreached):
        geo_dist[unreached] = seg_dist[unreached]

    # Convert geodesic distances to soft sharp-falloff weights.
    min_d = np.min(geo_dist, axis=1, keepdims=True)
    rel = np.maximum(0.0, geo_dist - min_d)
    w_mat = np.exp(-((rel / max(sigma, 1e-4)) ** 2))
    # Zero out distant bones cleanly before smoothing.
    w_mat = np.where(rel < sigma * 2.4, w_mat, 0.0)
    row_sum = np.sum(w_mat, axis=1, keepdims=True)
    bad = row_sum[:, 0] <= 1e-9
    if np.any(bad):
        for vi in np.flatnonzero(bad).tolist():
            w_mat[vi, int(nearest_b[vi])] = 1.0
        row_sum = np.sum(w_mat, axis=1, keepdims=True)
    w_mat /= np.maximum(row_sum, 1e-9)

    # Topological Laplacian smoothing along mesh edges produces organic joint bending.
    for _ in range(max(0, int(smooth_iters))):
        nxt = w_mat.copy()
        for vi in range(nv):
            nbs = adj[vi]
            if not nbs:
                continue
            acc = w_mat[vi] * 0.55
            inv_n = 0.45 / float(len(nbs))
            for nb_v, _el in nbs:
                acc += w_mat[nb_v] * inv_n
            nxt[vi] = acc
        w_mat = nxt

    out = []
    for vi in range(nv):
        row = w_mat[vi]
        top = np.argsort(row)[-4:][::-1]
        items = [(bnames[int(bi)], float(row[int(bi)])) for bi in top if row[int(bi)] > 1e-4]
        if not items:
            items = [(bnames[int(nearest_b[vi])], 1.0)]
        tot = sum(w for _, w in items) or 1.0
        out.append({bn: w / tot for bn, w in items})
    return out


def _load_mesh_datablock(blend_path, *, skip_substrings=("eye",)):
    """Load the primary mesh object from a bundled CC0 ``.blend`` file cleanly."""
    if not blend_path.is_file():
        return None
    with bpy.data.libraries.load(str(blend_path), link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    loaded = [o for o in data_to.objects if o is not None]
    primary = None
    for o in loaded:
        low = o.name.lower()
        if o.type == "MESH" and not any(s in low for s in skip_substrings):
            if primary is None or len(o.data.vertices) > len(primary.data.vertices):
                primary = o
    for o in loaded:
        if o is not primary:
            bpy.data.objects.remove(o, do_unlink=True)
    if primary is None:
        return None
    if primary.animation_data is not None:
        primary.animation_data_clear()
    if primary.data.animation_data is not None:
        primary.data.animation_data_clear()
    return primary


def _bisect_cap_mesh(bm, z_plane, *, clear_above=True):
    """Slice ``bm`` cleanly at ``z_plane`` and cap the cut opening flat."""
    geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
    res = bmesh.ops.bisect_plane(
        bm,
        geom=geom,
        plane_co=Vector((0.0, 0.0, float(z_plane))),
        plane_no=Vector((0.0, 0.0, 1.0 if clear_above else -1.0)),
        clear_outer=True,
        clear_inner=False,
    )
    cut_edges = [el for el in res.get("geom_cut", ()) if isinstance(el, bmesh.types.BMEdge)]
    if cut_edges:
        bmesh.ops.holes_fill(bm, edges=cut_edges, sides=0)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)


def _keep_largest_component(bm):
    """Keep only the primary connected mesh component (removes detached forearms in BOTTOMS mode)."""
    bm.verts.ensure_lookup_table()
    visited = set()
    best = []
    for v in bm.verts:
        if v.index in visited:
            continue
        q, comp = [v], []
        visited.add(v.index)
        while q:
            u = q.pop()
            comp.append(u)
            for e in u.link_edges:
                nb = e.other_vert(u)
                if nb.index not in visited:
                    visited.add(nb.index)
                    q.append(nb)
        if len(comp) > len(best):
            best = comp
    keep = {v.index for v in best}
    drop = [v for v in bm.verts if v.index not in keep]
    if drop:
        bmesh.ops.delete(bm, geom=drop, context="VERTS")
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)


def _load_studio_head_mesh(*, scale=1.0, center_xyz=(0.0, 0.0, 1.46)):
    """Load Blender Studio CC0 Loomis studio mannequin head (cranium + nose + ears) smoothly subdivided."""
    head_path = _MESH_DIR / "head_primitives.blend"
    if not head_path.is_file():
        return None
    with bpy.data.libraries.load(str(head_path), link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    loaded = [o for o in data_to.objects if o is not None]
    want_tokens = ("head", "nose", "ear")
    obj_by_name = {o.name: o for o in loaded}

    def _world_mat(o):
        chain = []
        cur = o
        seen = set()
        while cur is not None and id(cur) not in seen:
            seen.add(id(cur))
            chain.append(cur)
            cur = cur.parent if cur.parent in loaded else obj_by_name.get(getattr(cur.parent, "name", ""))
        m = chain[-1].matrix_basis.copy()
        for child in reversed(chain[:-1]):
            m = m @ child.matrix_parent_inverse @ child.matrix_basis
        return m

    parts_v = []
    parts_f = []
    v_off = 0
    try:
        for o in loaded:
            low = o.name.lower()
            if o.type != "MESH" or not any(tok in low for tok in want_tokens):
                continue
            if "eye" in low:
                continue
            bm = bmesh.new()
            bm.from_mesh(o.data)
            mw = _world_mat(o)
            for v in bm.verts:
                v.co = mw @ v.co
            bmesh.ops.subdivide_edges(
                bm, edges=list(bm.edges), smooth=1.0, cuts=1, use_grid_fill=True,
            )
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.verts.ensure_lookup_table()
            co = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float64)
            co = co * float(scale)
            co[:, 0] += float(center_xyz[0])
            co[:, 1] += float(center_xyz[1])
            co[:, 2] += float(center_xyz[2])
            parts_v.append(co)
            parts_f.extend(tuple(v.index + v_off for v in f.verts) for f in bm.faces)
            v_off += len(co)
            bm.free()
    finally:
        for o in loaded:
            md = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if md is not None and md.users == 0 and isinstance(md, bpy.types.Mesh):
                bpy.data.meshes.remove(md)

    if not parts_v:
        return None
    # Append a smooth tapered skull-base neck plug extending slightly down into the sculpted neck column
    # so steep head pitches/tilts rotate cleanly like a studio ball joint with zero visible seam gap.
    from .ref_mannequin_math import _orient_faces_outward, _tube_mesh
    r_plug = 0.036 * float(scale)
    cx, cy, cz = float(center_xyz[0]), float(center_xyz[1]), float(center_xyz[2])
    pv, pf, _pw = _tube_mesh(
        [
            (cx, cy + 0.012 * float(scale), cz - 0.140 * float(scale)),
            (cx, cy + 0.010 * float(scale), cz - 0.100 * float(scale)),
            (cx, cy + 0.006 * float(scale), cz - 0.055 * float(scale)),
        ],
        [r_plug * 0.94, r_plug * 1.00, r_plug * 0.95],
        [r_plug * 0.96, r_plug * 1.04, r_plug * 0.98],
        segs=24, axis_mode="Z", cap_start=True, cap_end=True,
    )
    pf = _orient_faces_outward(pv, pf)
    parts_v.append(pv)
    parts_f.extend(tuple(int(i) + v_off for i in poly) for poly in pf)
    return np.vstack(parts_v), parts_f


def build_sculpted_mannequin_mesh_and_rig(*, cut="MENS", mode="TOPS"):
    """Load bundled CC0 body, fit proportionate studio mannequin head (POSES) or dress-form neck (TOPS/BOTTOMS)."""
    is_f = str(cut or "MENS").upper() == "WOMENS"
    blend_path = _MESH_DIR / ("body_female_stylized.blend" if is_f else "body_male_stylized.blend")
    src = _load_mesh_datablock(blend_path)
    if src is None:
        return None

    try:
        bm = bmesh.new()
        bm.from_mesh(src.data)
        mw = src.matrix_world.copy()
        for v in bm.verts:
            v.co = mw @ v.co
        co0 = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float64)
        z_min = float(co0[:, 2].min())
        cx = 0.5 * (float(co0[:, 0].min()) + float(co0[:, 0].max()))
        for v in bm.verts:
            v.co.x -= cx
            v.co.z -= z_min
        h = float(co0[:, 2].max() - z_min)

        mkey = str(mode or "TOPS").upper()
        full_body = mkey in ("POSES", "FULL")
        # Trim cartoon oversized head cleanly at upper neck.
        # TOPS/BOTTOMS stay headless dress-forms; POSES/FULL mounts the proportionate 7.5-head CC0 Loomis studio head!
        z_neck_cut = (0.844 if is_f else 0.842) * h
        z_cut = (0.680 * h) if mkey == "BOTTOMS" else (z_neck_cut - (0.004 if full_body else 0.0))
        _bisect_cap_mesh(bm, z_cut, clear_above=True)
        if mkey == "BOTTOMS":
            _keep_largest_component(bm)
        elif not full_body:
            # Subtle tailored dress-form bevel on the top neck cut so the mannequin cap looks sculpted.
            top_edges = [e for e in bm.edges if all(abs(v.co.z - z_cut) < 0.004 for v in e.verts)]
            if top_edges:
                bmesh.ops.bevel(bm, geom=top_edges, offset=0.008, segments=2, affect="EDGES", clamp_overlap=True)
        for f in bm.faces:
            f.smooth = True

        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        verts = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float64)
        faces = [tuple(v.index for v in f.verts) for f in bm.faces]
        edges = [(e.verts[0].index, e.verts[1].index) for e in bm.edges]
        neck_ring = verts[verts[:, 2] >= z_cut - 0.025]
        neck_y = float(np.mean(neck_ring[:, 1])) if len(neck_ring) else -0.005
        bm.free()
    finally:
        mesh_data = src.data
        bpy.data.objects.remove(src, do_unlink=True)
        if mesh_data.users == 0:
            bpy.data.meshes.remove(mesh_data)

    head_verts_n = 0
    h_final = h
    if full_body:
        head_scale = 0.89 if is_f else 0.99
        head_cz = z_cut + 0.084 * head_scale
        head_loaded = _load_studio_head_mesh(scale=head_scale, center_xyz=(0.0, neck_y - 0.010, head_cz))
        if head_loaded is not None:
            hv, hf = head_loaded
            v_off = len(verts)
            head_verts_n = len(hv)
            verts = np.vstack([verts, hv])
            faces.extend(tuple(int(i) + v_off for i in poly) for poly in hf)
            h_final = float(hv[:, 2].max())

    # Canonical anatomical skeleton matched to measured landmarks of body_{female,male}_stylized.blend.
    # Include a non-skinning Head bone extending to full height ``h_final`` so Garment Studio's
    # ``infer_body_frame`` always knows true full-body height even on headless/lower-body mannequins!
    if is_f:
        z_hip, z_waist, z_chest, z_neck, z_head = 0.785, 0.995, 1.150, 1.245, z_cut - 0.008
        sh_x, sh_y, sh_z = 0.160, 0.012, 1.190
        el_x, el_y, el_z = 0.255, 0.010, 1.015
        wr_x, wr_y, wr_z = 0.315, -0.018, 0.840
        ht_x, ht_y, ht_z = 0.348, -0.012, 0.720
        th_x, th_y, th_z = 0.078, -0.020, 0.755
        kn_x, kn_y, kn_z = 0.079, -0.020, 0.437
        an_x, an_y, an_z = 0.072, -0.015, 0.068
        ft_x, ft_y, ft_z = 0.072, -0.125, 0.020
    else:
        z_hip, z_waist, z_chest, z_neck, z_head = 0.875, 1.105, 1.290, 1.390, z_cut - 0.008
        sh_x, sh_y, sh_z = 0.205, 0.020, 1.340
        el_x, el_y, el_z = 0.315, 0.026, 1.140
        wr_x, wr_y, wr_z = 0.388, -0.005, 0.900
        ht_x, ht_y, ht_z = 0.428, 0.000, 0.755
        th_x, th_y, th_z = 0.092, -0.015, 0.845
        kn_x, kn_y, kn_z = 0.088, -0.008, 0.485
        an_x, an_y, an_z = 0.104, -0.016, 0.072
        ft_x, ft_y, ft_z = 0.104, -0.145, 0.022

    bones = [
        ("Hips", (0.0, -0.01, z_hip), (0.0, -0.01, z_waist), None),
        ("Spine", (0.0, -0.01, z_waist), (0.0, -0.005, z_chest), "Hips"),
        ("Chest", (0.0, -0.005, z_chest), (0.0, 0.0, z_neck), "Spine"),
        ("Neck", (0.0, 0.0, z_neck), (0.0, neck_y, z_head), "Chest"),
        ("Head", (0.0, neck_y, z_head), (0.0, neck_y, h_final), "Neck"),
    ]
    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        bones.extend([
            (f"Clavicle{sfx}", (sgn * 0.035, 0.005, sh_z + 0.01), (sgn * sh_x, sh_y, sh_z), "Chest"),
            (f"UpperArm{sfx}", (sgn * sh_x, sh_y, sh_z), (sgn * el_x, el_y, el_z), f"Clavicle{sfx}"),
            (f"Forearm{sfx}", (sgn * el_x, el_y, el_z), (sgn * wr_x, wr_y, wr_z), f"UpperArm{sfx}"),
            (f"Hand{sfx}", (sgn * wr_x, wr_y, wr_z), (sgn * ht_x, ht_y, ht_z), f"Forearm{sfx}"),
            (f"Thigh{sfx}", (sgn * th_x, th_y, th_z), (sgn * kn_x, kn_y, kn_z), "Hips"),
            (f"Shin{sfx}", (sgn * kn_x, kn_y, kn_z), (sgn * an_x, an_y, an_z), f"Thigh{sfx}"),
            (f"Foot{sfx}", (sgn * an_x, an_y, an_z), (sgn * ft_x, ft_y, ft_z), f"Shin{sfx}"),
            (f"Toe{sfx}", (sgn * ft_x, ft_y, ft_z), (sgn * ft_x, ft_y - 0.062, ft_z * 0.72), f"Foot{sfx}"),
        ])

    # Geodesic skin body vertices only; mounted studio head shell gets rigid Head=1.0 weight (zero distortion on tilt).
    active_segs = [
        (bn, p0, p1) for bn, p0, p1, _par in bones
        if (bn != "Head")
        and ((mkey != "BOTTOMS") or (bn in ("Hips", "Spine") or bn.startswith(("Thigh", "Shin", "Foot", "Toe"))))
    ]

    def _body_side_filter(bname, pts):
        if bname.endswith(".L"):
            return pts[:, 0] >= -0.012
        if bname.endswith(".R"):
            return pts[:, 0] <= 0.012
        return np.ones(len(pts), dtype=bool)

    body_verts = verts[: len(verts) - head_verts_n] if head_verts_n > 0 else verts
    weights = _geodesic_skin_weights(
        body_verts, edges, active_segs, side_filter=_body_side_filter, smooth_iters=6, sigma=0.065,
    )
    if head_verts_n > 0:
        weights.extend([{"Head": 1.0} for _ in range(head_verts_n)])

    floor_disc = None
    if mkey == "BOTTOMS":
        from .ref_mannequin_math import _orient_faces_outward, _tube_mesh
        dv, df, _dw = _tube_mesh(
            [(0.0, 0.0, -0.028), (0.0, 0.0, -0.004), (0.0, 0.0, 0.0)],
            [0.58, 0.58, 0.565], [0.58, 0.58, 0.565], segs=48, axis_mode="Z",
        )
        floor_disc = (dv, _orient_faces_outward(dv, df))

    return {
        "verts": verts,
        "faces": faces,
        "weights": weights,
        "bones": bones,
        "height": h_final,
        "cut": "WOMENS" if is_f else "MENS",
        "floor_disc": floor_disc,
    }


def build_sculpted_realistic_hand_data(*, side="RIGHT", offset_x=0.0):
    """Load bundled CC0 ``hand_realistic.blend`` with Multires detail and fit anatomical 17-bone rig."""
    blend_path = _MESH_DIR / "hand_realistic.blend"
    src = _load_mesh_datablock(blend_path, skip_substrings=())
    if src is None:
        return None

    is_left = str(side or "RIGHT").upper() == "LEFT"
    sgn = -1.0 if is_left else 1.0
    sfx = ".L" if is_left else ".R"

    try:
        # Subdivide 1 level (matching bundled Multires level 1) so knuckles/fingernails render smooth.
        bm = bmesh.new()
        bm.from_mesh(src.data)
        mw = src.matrix_world.copy()
        for v in bm.verts:
            v.co = mw @ v.co
        # Smooth Catmull-Clark 1-step via temporary subsurf on evaluated copy for clean sculpted contours.
        tmp_mesh = bpy.data.meshes.new("_tmp_ref_hand")
        bm.to_mesh(tmp_mesh)
        bm.free()
        tmp_obj = bpy.data.objects.new("_tmp_ref_hand_obj", tmp_mesh)
        sub = tmp_obj.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = 1
        sub.render_levels = 1
        bpy.context.scene.collection.objects.link(tmp_obj)
        dg = bpy.context.evaluated_depsgraph_get()
        ev = tmp_obj.evaluated_get(dg)
        emesh = bpy.data.meshes.new_from_object(ev)
        bpy.data.objects.remove(tmp_obj, do_unlink=True)
        bpy.data.meshes.remove(tmp_mesh)

        verts = np.array([[v.co.x, v.co.y, v.co.z] for v in emesh.vertices], dtype=np.float64)
        faces = [tuple(p.vertices) for p in emesh.polygons]
        edges = [(int(e.vertices[0]), int(e.vertices[1])) for e in emesh.edges]
        bpy.data.meshes.remove(emesh)
    finally:
        mesh_data = src.data
        bpy.data.objects.remove(src, do_unlink=True)
        if mesh_data.users == 0:
            bpy.data.meshes.remove(mesh_data)

    # Canonical orientation: flip 180° around X -> fingers point +Z, palm faces -Y, thumb on +X (RIGHT).
    verts[:, 1] *= -1.0
    verts[:, 2] *= -1.0
    wrist_pts = verts[(verts[:, 2] > -0.02) & (verts[:, 2] < 0.02)]
    cx = float(wrist_pts[:, 0].mean()) if len(wrist_pts) else float(verts[:, 0].mean())
    cy = float(wrist_pts[:, 1].mean()) if len(wrist_pts) else float(verts[:, 1].mean())
    verts[:, 0] -= cx
    verts[:, 1] -= cy
    verts[:, 2] -= float(verts[:, 2].min())

    # Uniform scale to match ~0.235 m Reference Studio hand framing cleanly.
    scale = 0.235 / max(float(verts[:, 2].max()), 1e-4)
    verts *= scale

    if is_left:
        verts[:, 0] *= -1.0
        faces = [tuple(reversed(poly)) for poly in faces]
    verts[:, 0] += float(offset_x)

    # Fit exact 17-bone anatomical hand skeleton to scaled ``hand_realistic.blend`` landmarks!
    s = scale
    def _pt(x, y, z):
        return (float(offset_x + sgn * x * s), float(y * s), float(z * s))

    wrist = _pt(0.0, -0.002, 0.088)
    forearm_h = _pt(0.0, 0.004, 0.005)
    palm_top = _pt(0.002, -0.006, 0.188)

    bones = [
        (f"Forearm{sfx}", forearm_h, wrist, None),
        (f"Hand{sfx}", wrist, palm_top, f"Forearm{sfx}"),
    ]

    # Measured exact finger chains from ``hand_realistic.blend`` with anatomical MCP knuckle heads
    # seated cleanly at the base of each finger cylinder so 90° curls bend without dorsal pinching.
    finger_chains = (
        ("Index",  [(0.041, -0.004, 0.186), (0.046, -0.006, 0.224), (0.050, -0.010, 0.249), (0.052, -0.016, 0.268)]),
        ("Middle", [(0.010, -0.002, 0.188), (0.013, -0.004, 0.232), (0.015, -0.010, 0.260), (0.017, -0.018, 0.282)]),
        ("Ring",   [(-0.017, -0.006, 0.185), (-0.015, -0.009, 0.226), (-0.014, -0.016, 0.252), (-0.013, -0.024, 0.271)]),
        ("Little", [(-0.042, -0.013, 0.178), (-0.047, -0.018, 0.210), (-0.051, -0.021, 0.229), (-0.054, -0.024, 0.244)]),
    )
    for role, pts in finger_chains:
        p0, p1, p2, p3 = (_pt(*p) for p in pts)
        b1, b2, b3 = f"{role}_MCP{sfx}", f"{role}_PIP{sfx}", f"{role}_DIP{sfx}"
        bones.extend([
            (b1, p0, p1, f"Hand{sfx}"),
            (b2, p1, p2, b1),
            (b3, p2, p3, b2),
        ])

    # Thumb chain from CMC at radial wrist base through MCP and IP to thumb tip.
    t0, t1, t2, t3 = (
        _pt(0.019, -0.011, 0.104),
        _pt(0.049, -0.015, 0.136),
        _pt(0.072, -0.021, 0.164),
        _pt(0.091, -0.026, 0.187),
    )
    tb1, tb2, tb3 = f"Thumb_CMC{sfx}", f"Thumb_MCP{sfx}", f"Thumb_IP{sfx}"
    bones.extend([
        (tb1, t0, t1, f"Hand{sfx}"),
        (tb2, t1, t2, tb1),
        (tb3, t2, t3, tb2),
    ])

    # Strict anatomical digit-zone masking prevents Hand bone from pulling curled dorsal knuckles
    # and guarantees zero bleed across adjacent finger cylinders.
    web_z = 0.200 * s
    wrist_z = 0.088 * s

    def _hand_zone_filter(bname, pts):
        z = pts[:, 2]
        if bname.startswith("Forearm"):
            return z <= wrist_z + 0.022 * s
        if bname.startswith("Hand"):
            return z <= web_z + 0.006 * s
        if bname.startswith("Thumb"):
            return ((pts[:, 0] - float(offset_x)) * sgn) >= 0.002 * s
        return z >= 0.166 * s

    bone_segs = [(bn, p0, p1) for bn, p0, p1, _par in bones]
    weights = _geodesic_skin_weights(
        verts, edges, bone_segs, side_filter=_hand_zone_filter, smooth_iters=4, sigma=0.015,
    )
    mats = [0] * len(faces)
    return {
        "verts": verts,
        "faces": faces,
        "mat_indices": mats,
        "weights": weights,
        "bones": bones,
        "side": "LEFT" if is_left else "RIGHT",
        "style": "REALISTIC",
    }
