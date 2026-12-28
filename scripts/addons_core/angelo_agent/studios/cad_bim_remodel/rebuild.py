# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Semantic Architectural Rebuild engine for ``cad_bim_remodel_ops`` (walls/windows/curtain-walls/doors/slabs/columns)."""

from __future__ import annotations

import math

import bmesh
from mathutils import Matrix
import numpy as np

from .remodel import apply_metric_arch_uv, canonical_shape_frame, mesh_world_volume, world_vertices_np

# A genuine solid un-holed rectangular wall/slab/column fills >=99.5% of its upright OBB volume,
# has Euler characteristic 2 (zero tunnels/through-holes) and has EVERY face lying on one of its 6 outer OBB planes.
_MIN_SOLID_BOX_FILL_RATIO = 0.995


def _is_solid_rectangular_prism(obj, c: np.ndarray, R_upright: np.ndarray, lmn: np.ndarray, lmx: np.ndarray) -> bool:
    """Return True only if ``obj`` is a closed genus-0 solid box with ZERO openings, niches, or interior jamb faces."""
    me = obj.data
    if me is None or len(me.polygons) < 6:
        return False
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        # Weld split/unwelded export seams (e.g. DXF 3DFACE or SketchUp box faces) on this temp copy so solid
        # walls still rebuild cleanly while genuine through-holes/openings/niches are strictly refused!
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-4)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        if any(e.is_boundary or not e.is_manifold for e in bm.edges):
            return False
        # Closed manifold genus-0 prism has Euler characteristic V - E + F == 2 (any through-hole drops chi <= 0!)
        chi = len(bm.verts) - len(bm.edges) + len(bm.faces)
        if chi != 2:
            return False
        mw = np.array(obj.matrix_world, dtype=np.float64)
        ext = lmx - lmn
        plane_tol = max(0.002, 0.005 * float(min(ext[0], ext[1], ext[2])))
        for f in bm.faces:
            fc = np.array(f.calc_center_median(), dtype=np.float64)
            fc_w = fc @ mw[:3, :3].T + mw[:3, 3]
            fc_loc = (fc_w - c) @ R_upright
            d_plane = min(
                abs(fc_loc[0] - lmn[0]), abs(fc_loc[0] - lmx[0]),
                abs(fc_loc[1] - lmn[1]), abs(fc_loc[1] - lmx[1]),
                abs(fc_loc[2] - lmn[2]), abs(fc_loc[2] - lmx[2]),
            )
            if d_plane > plane_tol:
                return False
        return True
    finally:
        bm.free()


def _infer_arch_role(obj, ext, fill_ratio: float):
    cls = str(obj.get("angelo_ifc_class") or "").upper()
    nm = obj.name.lower()
    if "CURTAIN" in cls or "curtain" in nm:
        return "CURTAIN_WALL"
    if "WINDOW" in cls or "window" in nm or "glaz" in nm:
        return "WINDOW"
    if "DOOR" in cls or "door" in nm:
        return "DOOR"
    if "COLUMN" in cls or "column" in nm or "pillar" in nm:
        return "COLUMN"
    if "SLAB" in cls or "FLOOR" in cls or "slab" in nm or "floor" in nm:
        return "SLAB"
    if "WALL" in cls or "wall" in nm:
        return "WALL"
    # Without explicit IFC/name semantics, refuse non-box shapes instead of blindly labeling as COLUMN.
    if fill_ratio < _MIN_SOLID_BOX_FILL_RATIO:
        return "UNKNOWN_NON_BOX"
    if ext[2] < min(ext[0], ext[1]) * 0.35:
        return "SLAB"
    if min(ext[0], ext[1]) < max(ext[0], ext[1]) * 0.35:
        return "WALL"
    return "COLUMN"


def _add_box_bm(bm, mn, mx, mat_idx=0):
    cx, cy, cz = 0.5 * (mn[0] + mx[0]), 0.5 * (mn[1] + mx[1]), 0.5 * (mn[2] + mx[2])
    sx, sy, sz = max(1e-4, mx[0] - mn[0]), max(1e-4, mx[1] - mn[1]), max(1e-4, mx[2] - mn[2])
    mat = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
    ret = bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
    for v in ret["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def rebuild_architectural_element(
    scene, targets, *, role="AUTO", frame_width_m=0.06, frame_depth_m=0.08,
    mullion_cols=2, mullion_rows=1, bevel_width_m=0.003, force=False, dry_run=True,
) -> dict:
    """Rebuild sloppy CAD walls/windows/curtain-walls/doors/slabs/columns into clean beveled quad archviz meshes."""
    from ...arch_ifc_materialize import ensure_ifc_material

    rebuilt = []
    skipped = []
    changed = []
    for obj in targets:
        pts_w = world_vertices_np(obj)
        if len(pts_w) < 4:
            continue
        c, _R, _ext, _sh = canonical_shape_frame(pts_w, tol_m=0.005)
        mn_w = pts_w.min(axis=0)
        mx_w = pts_w.max(axis=0)
        w_ext = mx_w - mn_w

        rel_xy = pts_w[:, :2] - pts_w[:, :2].mean(axis=0)
        cov_xy = (rel_xy.T @ rel_xy) / max(1, len(rel_xy))
        ev2, evec2 = np.linalg.eigh(cov_xy)
        ux = evec2[:, int(np.argmax(ev2))]
        uy = np.array([-ux[1], ux[0]], dtype=np.float64)
        R_upright = np.array([
            [ux[0], uy[0], 0.0],
            [ux[1], uy[1], 0.0],
            [0.0, 0.0, 1.0],
        ], dtype=np.float64)
        local_p = (pts_w - c) @ R_upright
        lmn = local_p.min(axis=0)
        lmx = local_p.max(axis=0)
        lx, ly, lz = float(lmx[0] - lmn[0]), float(lmx[1] - lmn[1]), float(lmx[2] - lmn[2])
        obb_vol = max(1e-9, lx * ly * lz)
        raw_vol = mesh_world_volume(obj)
        fill_ratio = (raw_vol / obb_vol) if raw_vol > 1e-9 else 1.0

        eff_role = str(role or "AUTO").upper()
        if eff_role == "AUTO":
            eff_role = _infer_arch_role(obj, w_ext, fill_ratio)

        # Refuse replacing walls with ANY window/door opening, niche, L-shape, curve, or non-box geometry
        # with a solid box unless force=True (WINDOW/CURTAIN_WALL/DOOR frames naturally have low solid fill ratios).
        solid_box_ok = (
            raw_vol > 1e-6
            and fill_ratio >= _MIN_SOLID_BOX_FILL_RATIO
            and _is_solid_rectangular_prism(obj, c, R_upright, lmn, lmx)
        )
        if not force and (
            eff_role == "UNKNOWN_NON_BOX"
            or (eff_role in {"WALL", "SLAB", "COLUMN"} and not solid_box_ok)
        ):
            skipped.append({
                "object": obj.name, "role": eff_role, "fill_ratio": round(fill_ratio, 3),
                "reason": "Non-box shape or wall/slab with openings detected; use CLEAN_PLANAR to preserve openings or pass force=True.",
            })
            continue

        rebuilt.append({"object": obj.name, "role": eff_role, "dims_m": [round(lx, 3), round(ly, 3), round(lz, 3)]})
        if dry_run:
            continue

        # Make mesh datablock single-user BEFORE mutating so sibling instances are never silently overwritten
        if obj.data.users > 1:
            obj.data = obj.data.copy()

        bm = bmesh.new()
        try:
            fw = min(float(frame_width_m), lx * 0.25, lz * 0.25)
            fd = max(float(frame_depth_m), ly)
            hx, hy, hz = 0.5 * lx, 0.5 * fd, 0.5 * lz

            if eff_role in {"WINDOW", "CURTAIN_WALL"}:
                _add_box_bm(bm, (-hx, -hy, -hz), (hx, hy, -hz + fw), 0)
                _add_box_bm(bm, (-hx, -hy, hz - fw), (hx, hy, hz), 0)
                _add_box_bm(bm, (-hx, -hy, -hz + fw), (-hx + fw, hy, hz - fw), 0)
                _add_box_bm(bm, (hx - fw, -hy, -hz + fw), (hx, hy, hz - fw), 0)
                cols = max(1, int(mullion_cols))
                rows = max(1, int(mullion_rows))
                mw_bar = fw * 0.7
                for ci in range(1, cols):
                    mx_p = -hx + lx * (ci / float(cols))
                    _add_box_bm(bm, (mx_p - 0.5 * mw_bar, -hy * 0.85, -hz + fw), (mx_p + 0.5 * mw_bar, hy * 0.85, hz - fw), 0)
                for ri in range(1, rows):
                    mz_p = -hz + lz * (ri / float(rows))
                    _add_box_bm(bm, (-hx + fw, -hy * 0.85, mz_p - 0.5 * mw_bar), (hx - fw, hy * 0.85, mz_p + 0.5 * mw_bar), 0)
                _add_box_bm(bm, (-hx + fw * 0.9, -0.006, -hz + fw * 0.9), (hx - fw * 0.9, 0.006, hz - fw * 0.9), 1)
                mat_names = ("Arch_Frame_Metal", "Arch_Glazing_Glass")
            elif eff_role == "DOOR":
                _add_box_bm(bm, (-hx, -hy, hz - fw), (hx, hy, hz), 0)
                _add_box_bm(bm, (-hx, -hy, -hz), (-hx + fw, hy, hz - fw), 0)
                _add_box_bm(bm, (hx - fw, -hy, -hz), (hx, hy, hz - fw), 0)
                leaf_t = min(0.045, hy * 0.8)
                _add_box_bm(bm, (-hx + fw + 0.003, -leaf_t * 0.5, -hz + 0.005), (hx - fw - 0.003, leaf_t * 0.5, hz - fw - 0.003), 1)
                mat_names = ("Arch_Door_Frame", "Arch_Door_Wood")
            else:
                _add_box_bm(bm, (-hx, -0.5 * ly, -hz), (hx, 0.5 * ly, hz), 0)
                mat_names = ("Arch_Concrete_Wall",)

            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            for f in bm.faces:
                f.smooth = True
            sharp_rad = math.radians(30.0)
            for e in bm.edges:
                if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= sharp_rad:
                    e.smooth = False
            bm.to_mesh(obj.data)
        finally:
            bm.free()

        center_loc = 0.5 * (lmn + lmx)
        world_center = c + R_upright @ center_loc
        M_new = Matrix((
            (R_upright[0, 0], R_upright[0, 1], R_upright[0, 2], world_center[0]),
            (R_upright[1, 0], R_upright[1, 1], R_upright[1, 2], world_center[1]),
            (R_upright[2, 0], R_upright[2, 1], R_upright[2, 2], world_center[2]),
            (0.0, 0.0, 0.0, 1.0),
        ))
        obj.data.update()
        obj.matrix_world = M_new

        # Ensure ALL required material slots exist (e.g. append glazing slot 1 even if raw mesh had 1 material)
        for slot_idx, mn in enumerate(mat_names):
            if slot_idx < len(obj.data.materials):
                if obj.data.materials[slot_idx] is None:
                    mt = ensure_ifc_material(mn)
                    if mt is not None:
                        obj.data.materials[slot_idx] = mt
            else:
                mt = ensure_ifc_material(mn)
                if mt is not None:
                    obj.data.materials.append(mt)

        if not any(m.type == "BEVEL" for m in obj.modifiers):
            bv = obj.modifiers.new("Angelo_ArchBevel", "BEVEL")
            bv.limit_method = "ANGLE"
            bv.angle_limit = math.radians(30.0)
            bv.width = float(bevel_width_m)
            bv.segments = 2
            bv.use_clamp_overlap = True
        if not any(m.type == "WEIGHTED_NORMAL" for m in obj.modifiers):
            wn = obj.modifiers.new("Angelo_WeightedNormal", "WEIGHTED_NORMAL")
            wn.keep_sharp = True
        apply_metric_arch_uv(scene, [obj], tile_size_m=1.0, dry_run=False)
        obj["angelo_remodel_state"] = "REMODELED"
        changed.append(obj.name)

    return {
        "dry_run": dry_run, "rebuilt_count": len(rebuilt), "elements": rebuilt[:20],
        "skipped_count": len(skipped), "skipped": skipped[:16], "changed": changed,
    }
