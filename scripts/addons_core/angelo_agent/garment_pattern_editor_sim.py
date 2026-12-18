# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live 2D<->3D GPU simulation & 3D force-grab helpers for Angelo's 2D Pattern CAD Editor."""

import json
import time

import numpy as np

from . import mesh_buffers
from .cloth_fabric_kes import write_panel_fabrics
from .cloth_refit_weights import find_body_armature
from .deformable_ortho_cloth import (
    apply_seam_puckering,
    build_per_panel_cloth_buffers,
    compute_uv_triangle_rest_data,
)
from .garment_pattern_graph_mesh import (
    PATTERN_GRAPH_PROP,
    PATTERN_META_PROP,
    sync_garment_fabric_materials,
)
from .garment_pattern_sim import build_pattern_sim_session


def detect_body_and_garment(context, body_name="", garment_name=""):
    """Locate body collider and pattern-graph garment (never silently overwrites unrelated meshes)."""
    scene = context.scene
    garment = scene.objects.get(garment_name) if garment_name else None
    body = scene.objects.get(body_name) if body_name else None
    sel = [o for o in (getattr(context, "selected_objects", None) or ()) if o.type == "MESH"]
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "MESH" and act not in sel:
        sel.insert(0, act)
    if garment is None:
        garment = next((o for o in sel if o.data and (PATTERN_GRAPH_PROP in o.data or PATTERN_META_PROP in o.data)), None)
    if body is None:
        cands = [o for o in sel if o != garment]
        if cands:
            rigged = [o for o in cands if find_body_armature(o) is not None]
            body = rigged[0] if rigged else max(cands, key=lambda o: float(o.dimensions[2]))
    return body, garment


def body_silhouette_mm(body_obj):
    """Extract a clean front-view X/Z silhouette outline (in mm, centered at waist) from ``body_obj``."""
    if body_obj is None or body_obj.type != "MESH" or not body_obj.data.vertices:
        return None
    mw = np.asarray(body_obj.matrix_world, dtype=np.float64)
    n = len(body_obj.data.vertices)
    raw = np.empty(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(body_obj.data, raw)
    pts = raw.reshape(n, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
    z0, z1 = float(pts[:, 2].min()), float(pts[:, 2].max())
    h = max(z1 - z0, 0.2)
    cx = float(0.5 * (pts[:, 0].min() + pts[:, 0].max()))
    z_waist = z0 + 0.54 * h
    left_pts, right_pts = [], []
    for bi in range(24):
        zb0, zb1 = z0 + (bi / 24.0) * h, z0 + ((bi + 1) / 24.0) * h
        m = (pts[:, 2] >= zb0) & (pts[:, 2] <= zb1)
        if not np.any(m):
            continue
        zm = ((0.5 * (zb0 + zb1)) - z_waist) * 1000.0
        right_pts.append((float(pts[m, 0].max() - cx) * 1000.0, zm))
        left_pts.append((float(pts[m, 0].min() - cx) * 1000.0, zm))
    return (right_pts + list(reversed(left_pts))) if len(right_pts) >= 4 else None


def build_live_session(garment, body, thicken_collision_only, view_layer):
    """Build a persistent GPU/CPU session using the exact same shared physics builder as ``SIMULATE``."""
    if garment is None or garment.data is None or len(garment.data.vertices) == 0 or len(garment.data.polygons) == 0:
        return None, None
    sess, ctx = build_pattern_sim_session(
        garment, body, thicken_collision_only=thicken_collision_only,
        compute_backend="AUTO", view_layer=view_layer, chebyshev_rho=0.92,
    )
    ctx["mw_inv"] = np.asarray(garment.matrix_world.inverted(), dtype=np.float64)
    ctx["default_preset"] = ctx["meta"].get("fabric_preset") or "COTTON_JERSEY"
    ctx["sew_ticks_left"] = 6 if len(ctx["stitches"]) > 0 else 0
    return sess, ctx


def sync_fabric_live(sess, sim_ctx, garment, st):
    """Push ALL KES fabric changes (mass, thickness, ortho, bend, puckering, shrink & BSDF color) live!"""
    if garment is None or garment.data is None:
        return
    write_panel_fabrics(garment.data, st.panel_fabrics)
    garment.data[PATTERN_GRAPH_PROP] = json.dumps(st.graph)
    sync_garment_fabric_materials(garment, [str(p["id"]) for p in st.panels()], st.panel_fabrics)
    st.dirty_fabric = False
    if sess is None or sim_ctx is None:
        return
    ctx = sim_ctx
    n_v = len(sess.pos)
    uvs = ctx.get("uvs")
    hinges = sess._native_hinges if sess._native_hinges is not None else np.zeros((0, 4), dtype=np.int32)
    buf = build_per_panel_cloth_buffers(
        n_v, ctx["tris"], hinges, uv_coords=uvs, tri_panel_ids=ctx["tri_pids"],
        panel_names=ctx["panel_names"], panel_fabrics=st.panel_fabrics,
        grain_angles_deg=ctx["grain_angles"], default_preset=ctx["default_preset"],
    )
    uv_sh = uvs.copy() if uvs is not None else None
    if uv_sh is not None and np.any(np.abs(buf["vert_elastic_shrink"] - 1.0) > 1e-4):
        for pid in range(max(1, len(ctx["panel_names"]))):
            p_verts = np.unique(ctx["tris"][ctx["tri_pids"] == pid])
            if len(p_verts) > 0:
                shr = float(np.median(buf["vert_elastic_shrink"][p_verts]))
                if abs(shr - 1.0) > 1e-4:
                    c_uv = uv_sh[p_verts].mean(axis=0)
                    uv_sh[p_verts] = c_uv[None, :] + (uv_sh[p_verts] - c_uv[None, :]) * shr
    dm_inv, area = compute_uv_triangle_rest_data(sess.rest_pos, ctx["tris"], uv_sh, ctx["grain_angles"], ctx["tri_pids"])
    sess._tri_dm_inv, sess._tri_area = dm_inv, area
    if buf["vert_mass_kg"] is not None:
        sess.set_vertex_mass(buf["vert_mass_kg"])
    max_th = max([float(f.get("thickness_mm", 1.0)) for f in st.panel_fabrics.values()] or [1.5])
    sess.body_thickness = ((5.0 + max_th * 1.4) if st.thicken_collision_only else max(4.2, max_th * 1.2)) * 0.001
    sess.self_friction = float(np.mean([float(f.get("friction_cloth", 0.35)) for f in st.panel_fabrics.values()] or [0.35]))
    sess.strain_limit = float(buf["strain_limit"])
    if uv_sh is not None and len(sess.edges):
        sess.rest_lens = np.maximum(np.linalg.norm(uv_sh[sess.edges[:, 1]] - uv_sh[sess.edges[:, 0]], axis=1), 1e-5)

    puck_map = dict(ctx["puck_map"])
    for vi, pv in buf["panel_puckering"].items():
        puck_map[vi] = max(puck_map.get(vi, 0.0), pv)
    new_hw = new_hr = None
    if len(hinges) > 0 and sess._base_native_hinge_weight is not None:
        # Fold per-panel bend base gain into hinge weights directly for live edits without rebuilding session.
        h_bg = 0.5 * (buf["vert_bend_scale"][hinges[:, 2]] + buf["vert_bend_scale"][hinges[:, 3]])
        orig_bg = 0.5 * (sess.bend_scale[hinges[:, 2]] + sess.bend_scale[hinges[:, 3]])
        bg_ratio = h_bg / np.maximum(orig_bg, 1e-4)
        new_hw = (sess._base_native_hinge_weight * buf["hinge_dir_mult"] * bg_ratio).astype(np.float32)
        wl = float(np.mean([float(f.get("puckering_wavelength_mm", 22.0)) for f in st.panel_fabrics.values()] or [22.0]))
        new_hr = apply_seam_puckering(hinges, np.zeros(len(hinges), dtype=np.float32), puck_map, uv_coords=uvs, wavelength_mm=wl, fold_edge_angles=ctx.get("fold_map"))
        sess._native_hinge_weight, sess._native_hinge_rest = new_hw, new_hr
    if sess.native is not None:
        sess.native.update_rest_state(
            tri_dm_inv=dm_inv, tri_area=area, hinge_rest=new_hr, hinge_weight=new_hw,
            edge_rest_len=sess.rest_lens.astype(np.float32) if len(sess.edges) else None,
        )
    sess.set_cloth_aniso(tri_ortho=buf["tri_ortho"], bend_nonlinear=buf["bend_nonlinear"])


def begin_live_grab(sess, world_pt, st, *, radius_m=0.032, stiffness=1200.0):
    if sess is None or world_pt is None or len(sess.pos) == 0:
        return False
    from .garment_live_drape import build_force_grab_patch
    patch = build_force_grab_patch(sess.pos, world_pt, radius_m=radius_m, pin_mask=sess.pin_mask)
    if patch is None:
        return False
    verts, weights, offsets = patch
    tgt = np.asarray(world_pt, dtype=np.float64).reshape(3)
    sess.set_grab(verts, tgt, weights=weights, offsets=offsets, stiffness=stiffness, max_force=st.grab_max_force_n)
    gp = np.sum(sess.pos[verts] * weights[:, None], axis=0)
    st.grab_active, st.grab_point, st.grab_target = True, tuple(float(v) for v in gp), tuple(float(v) for v in tgt)
    st.grab_force_n, st.grab_saturated = 0.0, False
    return True


def update_live_grab(sess, world_pt, st):
    if sess is None or not st.grab_active or len(sess._grab_verts) == 0 or world_pt is None:
        return
    tgt = np.asarray(world_pt, dtype=np.float64).reshape(3)
    st.grab_target = tuple(float(v) for v in tgt)
    sess.set_grab(sess._grab_verts, tgt, weights=sess._grab_weights, offsets=sess._grab_offsets, stiffness=sess._grab_k, max_force=st.grab_max_force_n)


def end_live_grab(sess, st):
    st.grab_active = st.grab_saturated = False
    st.grab_point = st.grab_target = None
    st.grab_force_n = 0.0
    if sess is not None:
        sess.clear_grab()


def step_live_session(sess, sim_ctx, garment, scene, st):
    """Advance one live GPU/CPU drape frame with zero-gravity seam zip warm-up and writeback."""
    t0 = time.perf_counter()
    fps = float(getattr(scene.render, "fps", 24)) if scene is not None else 24.0
    dt = min(1.0 / 30.0, 1.0 / max(1.0, fps))
    if sim_ctx.get("sew_ticks_left", 0) > 0:
        sess.gravity_z = 0.0
        sim_ctx["sew_ticks_left"] -= 1
    else:
        sess.gravity_z = -9.81
    stats = sess.step_frame(dt=dt, substeps=3, iterations=7, body_query=sim_ctx["body_q"], init_mode="ADAPTIVE")
    dt_ms = (time.perf_counter() - t0) * 1000.0
    mw_inv = sim_ctx["mw_inv"]
    local_co = (sess.pos @ mw_inv[:3, :3].T + mw_inv[:3, 3]).astype(np.float32).ravel()
    mesh_buffers.write_positions(garment.data, local_co)
    if garment.data.shape_keys and len(garment.data.shape_keys.key_blocks) > 0:
        garment.data.shape_keys.key_blocks[0].data.foreach_set("co", local_co)
    garment.data.update()
    if st.grab_active:
        st.grab_force_n = float(stats.get("grab_force_n", 0.0))
        st.grab_saturated = bool(stats.get("grab_saturated", False))
        gp = stats.get("grab_point")
        if gp is not None:
            st.grab_point = (float(gp[0]), float(gp[1]), float(gp[2]))
    st.sim_stats.update({
        "backend": stats.get("compute_backend", sess.active_backend),
        "step_ms": round(dt_ms, 2), "fps": round(1000.0 / max(dt_ms, 0.1), 1),
        "verts": len(garment.data.vertices), "p95_stretch": round(float(stats.get("p95_stretch_ratio", 1.0)), 4),
    })
