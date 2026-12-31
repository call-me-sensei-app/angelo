# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real-time XPBD / native-GPU live garment drape solver session and force-grab helpers."""

import math

import numpy as np

from . import mesh_buffers
from .cloth_fabric_library import resolve_fabric_physics
from .cloth_fabric_settings import motion_fabric
from .cloth_refit_ops import check_readable_meshes
from .cloth_st_knn import SpatioTemporalKnnDetector
from .deformable_solver_colliders import _extract_evaluated_colliders, _make_evaluated_collider_query
from .deformable_solver_core import DeformableSimSession
from .garment_live_drape_controls import (
    apply_live_wind_drag, apply_unbutton_lapel_bias, format_live_engine_label, get_or_init_cloth_rest_pos,
    load_fold_shape_key, redrape_session, refresh_live_colliders, save_fold_shape_key, set_live_macro_fabric,
    set_live_unbutton_count, set_live_wind, update_live_idle_state, wake_live_idle, xpbd_project as _xpbd_project,
)
from .garment_pattern_tools import read_piece_physics
from .garment_sewing_helpers import (
    extract_mesh_sewing_stitches, init_live_sew_ramp, load_pin_group_indices,
    resolve_floor_enabled, split_mesh_face_and_loose_edges, step_live_sew_ramp,
)


def build_force_grab_patch(pos, world_pt, *, radius_m=0.035, pin_mask=None, max_verts=256):
    """Select a single pinch vertex or smooth cosine-weighted patch around ``world_pt``."""
    nv = len(pos)
    if nv == 0 or world_pt is None:
        return None
    anchor = np.asarray(world_pt, dtype=np.float64).reshape(3)
    dists = np.linalg.norm(pos - anchor[None, :], axis=1)
    if pin_mask is not None and len(pin_mask) == nv:
        dists = np.where(pin_mask, np.inf, dists)
    nearest = int(np.argmin(dists))
    if not math.isfinite(float(dists[nearest])):
        return None
    r = max(0.0, float(radius_m))
    if r <= 0.015:
        return (
            np.array([nearest], dtype=np.int32),
            np.array([1.0], dtype=np.float64),
            np.zeros((1, 3), dtype=np.float64),
        )
    center = pos[nearest]
    cdists = np.linalg.norm(pos - center[None, :], axis=1)
    if pin_mask is not None and len(pin_mask) == nv:
        cdists = np.where(pin_mask, np.inf, cdists)
    hit = np.flatnonzero(cdists < r)
    if len(hit) == 0:
        hit = np.array([nearest], dtype=np.int32)
    elif len(hit) > max_verts:
        order = np.argsort(cdists[hit])[:max_verts]
        hit = hit[order]
    w = 0.5 * (1.0 + np.cos(math.pi * np.clip(cdists[hit] / max(r, 1e-4), 0.0, 1.0)))
    w = np.maximum(w, 1e-4)
    w /= float(np.sum(w))
    offsets = pos[hit] - center[None, :]
    return hit.astype(np.int32), w.astype(np.float64), offsets.astype(np.float64)


def _extract_cloth_topology(mesh_obj):
    mesh, mw = mesh_obj.data, mesh_obj.matrix_world
    nv = len(mesh.vertices)
    if nv:
        raw = np.empty(nv * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, raw)
        mw_np = np.asarray(mw, dtype=np.float64)
        pos = raw.reshape(-1, 3).astype(np.float64) @ mw_np[:3, :3].T + mw_np[:3, 3]
    else:
        pos = np.zeros((0, 3), dtype=np.float64)
    fe_list, loose_edges, ef = split_mesh_face_and_loose_edges(mesh)
    edges = np.array(fe_list, dtype=np.int32).reshape(-1, 2) if fe_list else np.zeros((0, 2), dtype=np.int32)
    adj = [[] for _ in range(nv)]
    for a, b in edges.tolist():
        adj[a].append(b); adj[b].append(a)
    rest_lens = np.linalg.norm(pos[edges[:, 1]] - pos[edges[:, 0]], axis=1) if len(edges) else np.zeros(0, dtype=np.float64)
    bp = [(o0[0], o1[0]) for (a, b), fl in ef.items() if len(fl) == 2
          for o0 in ([v for v in fl[0] if v != a and v != b],)
          for o1 in ([v for v in fl[1] if v != a and v != b],) if o0 and o1 and o0[0] != o1[0]]
    bends = np.array(bp, dtype=np.int32) if bp else np.zeros((0, 2), dtype=np.int32)
    bend_rest = np.linalg.norm(pos[bends[:, 1]] - pos[bends[:, 0]], axis=1) if len(bends) else np.zeros(0, dtype=np.float64)
    return pos, edges, loose_edges, rest_lens, bends, bend_rest, [sorted(s) for s in adj]


class LiveDrapeSession:
    """Stateful real-time XPBD cloth solver supporting interactive Grab, Smooth brush, and Pins."""

    def __init__(self, garment_obj, body_obj=None, *, obstacles=(), depsgraph=None, fabric_preset=None,
                 clearance_mm=None, grab_max_force_n=2.0, crossing_repair=False):
        fabric_preset, overrides = motion_fabric(garment_obj, fabric_preset)
        self.garment, self.body, self.obstacles, self.fabric_preset = garment_obj, body_obj, tuple(obstacles), fabric_preset
        self.wind_vec, self.wind_speed, self.wind_dir = np.zeros(3, dtype=np.float64), 0.0, "FRONT"
        self.macro_stretch_mult, self.macro_bend_mult, self.macro_damping, self.unbutton_top = 1.0, 1.0, None, 0
        self.phys, self.piece_cfg = resolve_fabric_physics(fabric_preset, overrides=overrides), read_piece_physics(garment_obj)
        self.pos, self.edges, self.loose_stitch_edges, self.rest_lens, self.bends, self.bend_rest, self.adj = _extract_cloth_topology(garment_obj)
        self.rest_pos = get_or_init_cloth_rest_pos(garment_obj, self.pos)
        if len(self.edges): self.rest_lens = np.linalg.norm(self.rest_pos[self.edges[:, 1]] - self.rest_pos[self.edges[:, 0]], axis=1)
        if len(self.bends): self.bend_rest = np.linalg.norm(self.rest_pos[self.bends[:, 1]] - self.rest_pos[self.bends[:, 0]], axis=1)
        self.initial_pos, self.prev_pos, self.vel = self.pos.copy(), self.pos.copy(), np.zeros_like(self.pos)
        self.pinned = set(load_pin_group_indices(garment_obj))
        self.gravity_on, self.recording, self.recorded_frames = True, False, 0
        self.floor_on = resolve_floor_enabled("AUTO", self.pos)
        self.strengthen_on, self.frozen = self.piece_cfg["strengthen_factor"] > 1.05, (self.piece_cfg["piece_state"] == "FROZEN")
        self.elastic_shrink = float(self.piece_cfg["elastic_shrink"])
        self.interlining_bend_mult = float(self.piece_cfg.get("bend_mult", 1.0)) if isinstance(self.piece_cfg, dict) else 1.0
        self.grab_max_force_n = max(0.0, float(grab_max_force_n))
        self.crossing_repair = bool(crossing_repair)
        self.grab_active, self.grab_saturated = False, False
        self._grab_verts, self._grab_weights, self._grab_offsets = np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.float64), np.zeros((0, 3), dtype=np.float64)
        self.grab_target = self.grab_point = None
        self.grab_stiffness, self.grab_force_n, self.p95_stretch_ratio, self.crossing_edges = 1200.0, 0.0, 1.0, 0
        self.button_pairs = []
        if raw_btn := garment_obj.data.get("angelo_fastener_pairs"):
            try:
                import json
                nv = len(self.pos)
                self.button_pairs = [(a, b) for it in json.loads(str(raw_btn))
                                     for a, b in ((int(it.get("button_vert", -1)), int(it.get("hole_vert", -1))),)
                                     if 0 <= a < nv and 0 <= b < nv and a != b]
            except (ValueError, TypeError, KeyError):
                pass
        self._all_button_pairs = list(self.button_pairs)
        self._seam_pairs, self._seam_stitch_rest, self._seam_stitch_scale = [], [], []
        seen_st = {(min(a, b), max(a, b)) for a, b in self.button_pairs}
        m_pairs, m_rests, m_scales, _m_prim = extract_mesh_sewing_stitches(garment_obj.data, loose_edge_filter="TAGGED_FIRST")
        for (a, b), rv, sv in zip(m_pairs, m_rests, m_scales):
            if 0 <= a < len(self.pos) and 0 <= b < len(self.pos) and a != b and (min(a, b), max(a, b)) not in seen_st:
                seen_st.add((min(a, b), max(a, b)))
                self._seam_pairs.append((a, b))
                self._seam_stitch_rest.append(float(rv))
                self._seam_stitch_scale.append(float(sv))
                self.button_pairs.append((a, b))
        n_btn0 = len(self._all_button_pairs)
        self._stitch_rest = np.asarray([0.002] * n_btn0 + self._seam_stitch_rest, dtype=np.float32) if self.button_pairs else None
        self._stitch_scale = np.asarray([1.0] * n_btn0 + self._seam_stitch_scale, dtype=np.float32) if self.button_pairs else None
        self._gpu_base_stitch_scale = list(self._stitch_scale.tolist()) if self._stitch_scale is not None else []
        clearance_mm = overrides.get("clearance_mm", 3.5) if clearance_mm is None else clearance_mm
        self.clearance_m = max(0.0005, float(clearance_mm) * 0.001)
        surfaces = ([body_obj] if body_obj is not None else []) + list(obstacles)
        check_readable_meshes(surfaces)
        cv, ct = _extract_evaluated_colliders(surfaces, depsgraph)
        self._last_col_verts = cv.copy() if (cv is not None and len(cv)) else None
        self._last_col_tris = ct.copy() if (ct is not None and len(ct)) else None
        self.body_query, self.mw_inv = _make_evaluated_collider_query(cv, ct), garment_obj.matrix_world.inverted()
        self._mw_inv_np = np.asarray(self.mw_inv, dtype=np.float64)
        tris = [(p.vertices[0], p.vertices[k], p.vertices[k + 1]) for p in garment_obj.data.polygons for k in range(1, len(p.vertices) - 1)]
        self.tris = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if tris else np.zeros((0, 3), dtype=np.int32)
        self._st_knn, self._st_knn_ready, self._last_synced_pins = None, False, None
        self.pass_through, self._gpu_sim, self.engine_label = False, None, "NumPy"
        self._idle_quiet_frames, self.is_settled_idle = 0, False
        self._native_dirty, self._applied_shrink, self._created_basis, self._recorded_sk_names = False, 1.0, False, []
        sks_init = garment_obj.data.shape_keys
        self._initial_active_sk_index = int(getattr(garment_obj, "active_shape_key_index", 0))
        self._initial_sk_values = {kb.name: float(kb.value) for kb in sks_init.key_blocks} if sks_init is not None else {}
        self._initial_basis_co = None
        if sks_init is not None and len(sks_init.key_blocks) > 0:
            self._initial_basis_co = np.empty(len(garment_obj.data.vertices) * 3, dtype=np.float32)
            sks_init.key_blocks[0].data.foreach_get("co", self._initial_basis_co)
        self._is_pleated = (garment_obj.vertex_groups.get("angelo_pleat") is not None) or ("pleated" in garment_obj.name.lower())
        if len(self.tris) > 0:
            sim = DeformableSimSession(
                self.rest_pos, self.tris, self.edges, loose_stitch_edges=self.button_pairs, fabric_preset=fabric_preset, fabric_overrides=overrides,
                preserve_rest_shape=self._is_pleated, body_thickness_mm=clearance_mm, air_damping=overrides.get("damping", 0.12), self_collision=True,
                self_friction=float(self.phys.get("friction_cloth", 0.35)), enable_dat=True, stitch_stiffness=900.0,
                chebyshev_rho=0.96, strain_limit=1.06, enable_crossing_repair=self.crossing_repair,
                report_crossings=False, compute_backend="AUTO", optimizer_mode="ANALYTICAL",
            )
            sim.body_friction = float(self.phys.get("friction_skin", 0.35))
            if sim.native is not None:
                from .deformable_ortho_cloth import apply_mesh_panel_fabrics_to_session
                apply_mesh_panel_fabrics_to_session(sim, garment_obj, fallback_preset=fabric_preset or "COTTON_POPLIN")
                if cv is not None: sim.set_collider_mesh(cv, ct)
                if abs(self.elastic_shrink - 1.0) > 1e-6:
                    sim.apply_rest_scale(self.elastic_shrink); self._applied_shrink = self.elastic_shrink
                sim.pos[:], sim.vel[:] = self.pos, self.vel
                sim.native.set_positions(self.pos, self.vel); sim._last_native_pos = self.pos.copy()
                if self._stitch_rest is not None and len(sim.stitches) == len(self._stitch_rest):
                    sim.set_cloth_aniso(stitch_rest=self._stitch_rest, stitch_scale=self._stitch_scale)
                sim.set_local_sleep(8)
                self._gpu_sim = sim
                self.engine_label = format_live_engine_label(sim)
        init_live_sew_ramp(self)

    @property
    def is_sleeping(self):
        return bool(self.is_settled_idle or (self._gpu_sim is not None and self._gpu_sim.is_sleeping))

    wake_idle = wake_live_idle

    @property
    def st_knn(self):
        if not self._st_knn_ready:
            self._st_knn_ready = True
            self._st_knn = SpatioTemporalKnnDetector(self.pos, self.tris, query_radius=max(0.006, self.clearance_m * 2.0), hash_stride=2) if len(self.tris) else None
        return self._st_knn

    @st_knn.setter
    def st_knn(self, value):
        self._st_knn_ready, self._st_knn = True, value

    def close(self):
        if self._gpu_sim is not None:
            self._gpu_sim.close(); self._gpu_sim = None

    refresh_colliders = refresh_live_colliders
    set_wind = set_live_wind
    set_macro_fabric = set_live_macro_fabric
    set_unbutton_count = set_live_unbutton_count
    redrape = redrape_session

    def save_fold_snapshot(self, name="Fold_01"):
        return save_fold_shape_key(self.garment, name=name, world_pos=self.pos)

    def load_fold_snapshot(self, name):
        self.wake_idle()
        self.pos[:] = load_fold_shape_key(self.garment, name)
        self.vel[:] = 0.0; self._native_dirty = True

    def record_frame_shape_key(self):
        """Record current draped vertex positions as a timeline Shape Key for scrubbing & Fix This Frame."""
        if self.garment.data.shape_keys is None:
            self.garment.shape_key_add(name="Basis", from_mix=False); self._created_basis = True
        self.recorded_frames += 1
        existing, idx = set(self.garment.data.shape_keys.key_blocks.keys()), self.recorded_frames
        while (name := f"LiveDrape_F{idx:04d}") in existing:
            idx += 1
        sk = self.garment.shape_key_add(name=name, from_mix=False)
        sk.data.foreach_set("co", (self.pos @ self._mw_inv_np[:3, :3].T + self._mw_inv_np[:3, 3]).astype(np.float32).ravel())
        sk.value = 0.0; self._recorded_sk_names.append(sk.name); return sk.name

    def toggle_pin(self, vert_index):
        idx = int(vert_index)
        if not (0 <= idx < len(self.pos)):
            return False
        self.wake_idle()
        if idx in self.pinned:
            self.pinned.remove(idx); return False
        self.pinned.add(idx); self.vel[idx] = 0.0; return True

    def nearest_vertex(self, world_pt, max_dist=0.15):
        dists = np.linalg.norm(self.pos - np.array([world_pt.x, world_pt.y, world_pt.z], dtype=np.float64), axis=1)
        idx = int(np.argmin(dists))
        return idx if float(dists[idx]) <= float(max_dist) else -1

    def begin_grab(self, world_pt, *, radius_m=0.035, max_force_n=None, stiffness=1200.0):
        """Start a force-limited continuous cloth grab handle at ``world_pt``."""
        pin_mask = np.zeros(len(self.pos), dtype=bool)
        if self.pinned:
            pin_mask[list(self.pinned)] = True
        patch = build_force_grab_patch(self.pos, world_pt, radius_m=radius_m, pin_mask=pin_mask)
        if patch is None:
            self.end_grab()
            return False
        self._grab_verts, self._grab_weights, self._grab_offsets = patch
        self.grab_stiffness = max(50.0, float(stiffness))
        if max_force_n is not None:
            self.grab_max_force_n = max(0.0, float(max_force_n))
        tgt = np.asarray(world_pt, dtype=np.float64).reshape(3)
        self.grab_target = (float(tgt[0]), float(tgt[1]), float(tgt[2]))
        gp = np.sum(self.pos[self._grab_verts] * self._grab_weights[:, None], axis=0)
        self.grab_point = (float(gp[0]), float(gp[1]), float(gp[2]))
        self.grab_active = True
        self.grab_force_n, self.grab_saturated = 0.0, False
        self.wake_idle()
        if self._gpu_sim is not None:
            self._gpu_sim.set_grab(self._grab_verts, tgt, weights=self._grab_weights, offsets=self._grab_offsets, stiffness=self.grab_stiffness, max_force=self.grab_max_force_n)
        return True

    def update_grab_target(self, world_pt, *, max_force_n=None):
        """Move the active force-limited grab cursor target while holding the cloth handle."""
        if not self.grab_active or len(self._grab_verts) == 0:
            return
        self.wake_idle()
        if max_force_n is not None:
            self.grab_max_force_n = max(0.0, float(max_force_n))
        tgt = np.asarray(world_pt, dtype=np.float64).reshape(3)
        self.grab_target = (float(tgt[0]), float(tgt[1]), float(tgt[2]))
        if self._gpu_sim is not None:
            self._gpu_sim.set_grab(self._grab_verts, tgt, weights=self._grab_weights, offsets=self._grab_offsets, stiffness=self.grab_stiffness, max_force=self.grab_max_force_n)

    def end_grab(self):
        """Release the active cloth grab so the garment settles naturally under gravity and friction."""
        self.wake_idle()
        self.grab_active, self.grab_target, self.grab_point = False, None, None
        self._grab_verts, self._grab_weights, self._grab_offsets = np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.float64), np.zeros((0, 3), dtype=np.float64)
        self.grab_force_n, self.grab_saturated = 0.0, False
        if self._gpu_sim is not None:
            self._gpu_sim.clear_grab()

    def _apply_force_grab_xpbd(self, free_mask, sub_dt):
        if not self.grab_active or len(self._grab_verts) == 0 or self.grab_target is None:
            return
        gv = self._grab_verts
        ok = free_mask[gv]
        if not np.any(ok):
            return
        va, wa, oa = gv[ok], self._grab_weights[ok], self._grab_offsets[ok]
        tgt = np.asarray(self.grab_target, dtype=np.float64)
        d = (tgt[None, :] + oa) - self.pos[va]
        f_raw = d * (wa * self.grab_stiffness)[:, None]
        f_sum = float(np.sum(np.linalg.norm(f_raw, axis=1)))
        fmax = self.grab_max_force_n
        scale = (fmax / f_sum) if (fmax > 0.0 and f_sum > fmax) else 1.0
        eff_k = wa * self.grab_stiffness * scale
        # Implicit damped pull step matching exact Huber force cap in Newtons.
        m_v = np.maximum(1e-4, float(self.phys["gsm"]) * 1e-3 * 0.002)
        step = (f_raw * scale) / (m_v / max(sub_dt * sub_dt, 1e-6) + eff_k)[:, None]
        sl = np.linalg.norm(step, axis=1)
        too = sl > 0.03
        if np.any(too):
            step[too] *= (0.03 / sl[too])[:, None]
        self.pos[va] += step
        gp = np.sum(self.pos[va] * (wa / max(float(np.sum(wa)), 1e-8))[:, None], axis=0)
        self.grab_point = (float(gp[0]), float(gp[1]), float(gp[2]))
        self.grab_saturated = bool(fmax > 0.0 and f_sum >= fmax * 0.985)
        self.grab_force_n = min(f_sum, fmax) if self.grab_saturated else f_sum

    def _update_stretch_telemetry(self):
        if len(self.edges) and len(self.rest_lens) == len(self.edges):
            r = np.linalg.norm(self.pos[self.edges[:, 1]] - self.pos[self.edges[:, 0]], axis=1) / np.maximum(self.rest_lens * self.elastic_shrink, 1e-6)
            self.p95_stretch_ratio = float(np.percentile(r, 95))
        else:
            self.p95_stretch_ratio = 1.0

    def _apply_brushes(self, free_mask, grab_center, grab_delta, grab_radius_m, smooth_center, smooth_radius_m, smooth_strength, div=1):
        modified = False
        if grab_center is not None and grab_delta is not None:
            gc, gd = np.asarray(grab_center, dtype=np.float64), np.asarray(grab_delta, dtype=np.float64) / max(1, int(div))
            dists = np.linalg.norm(self.pos - gc, axis=1)
            if np.any(hit := (dists < float(grab_radius_m)) & free_mask):
                w = 0.5 * (1.0 + np.cos(math.pi * dists[hit] / max(float(grab_radius_m), 1e-4)))
                self.pos[hit] += gd[None, :] * w[:, None]
                modified = True
        if smooth_center is not None:
            dists = np.linalg.norm(self.pos - np.asarray(smooth_center, dtype=np.float64), axis=1)
            hit_mask = (dists < float(smooth_radius_m)) & free_mask
            if np.any(hit_mask) and len(self.edges):
                ea, eb = self.edges[:, 0], self.edges[:, 1]
                if np.any(touch := hit_mask[ea] | hit_mask[eb]):
                    ta, tb, nv = ea[touch], eb[touch], len(self.pos)
                    deg = np.bincount(ta, minlength=nv) + np.bincount(tb, minlength=nv)
                    if len(hit_ids := np.flatnonzero(hit_mask & (deg > 0))):
                        w = (float(smooth_strength) * 0.5 * (1.0 + np.cos(math.pi * dists[hit_ids] / max(float(smooth_radius_m), 1e-4))))[:, None]
                        inv_d = 1.0 / deg[hit_ids].astype(np.float64)
                        avg = np.column_stack([(np.bincount(ta, weights=self.pos[tb, c], minlength=nv)[hit_ids] + np.bincount(tb, weights=self.pos[ta, c], minlength=nv)[hit_ids]) * inv_d for c in range(3)])
                        self.pos[hit_ids], modified = self.pos[hit_ids] * (1.0 - w) + avg * w, True
        return modified

    def step(self, dt=1.0 / 60.0, *, substeps=3, grab_center=None, grab_delta=None,
             grab_radius_m=0.06, smooth_center=None, smooth_radius_m=0.08, smooth_strength=0.35):
        """Advance cloth physics with optional live Grab pull, Smooth brush, and body collision."""
        if self.frozen or len(self.pos) == 0:
            return
        sub_dt = float(dt) / max(1, int(substeps))
        damping = max(0.05, min(0.92, float(self.macro_damping if self.macro_damping is not None else self.phys["damping"])))
        str_mult = max(5.0 if self.strengthen_on else 1.0, float(self.piece_cfg["strengthen_factor"]) if self.strengthen_on else 1.0)
        stretch_k = min(0.98, float(self.phys["stiffness"]) * self.macro_stretch_mult * (1.0 + 0.15 * math.log10(str_mult)))
        bend_k = min(0.96, float(self.phys["bend_stiffness"]) * self.interlining_bend_mult * self.macro_bend_mult * (1.0 + 0.35 * math.log10(str_mult)))
        eff_rest = self.rest_lens * self.elastic_shrink
        pin_mask = np.zeros(len(self.pos), dtype=bool)
        if self.pinned:
            pin_mask[list(self.pinned)] = True
        free_mask = ~pin_mask
        apply_live_wind_drag(self, free_mask, dt)
        apply_unbutton_lapel_bias(self, free_mask, dt)
        sew_rest = step_live_sew_ramp(self)
        if self._gpu_sim is not None and not self.pass_through:
            prev_step_pos = self.pos.copy()
            brush_hit = self._apply_brushes(free_mask, grab_center, grab_delta, grab_radius_m, smooth_center, smooth_radius_m, smooth_strength)
            if brush_hit:
                self.wake_idle()
            if abs(self.elastic_shrink - self._applied_shrink) > 1e-6:
                self.wake_idle()
                self._gpu_sim.apply_rest_scale(self.elastic_shrink); self._applied_shrink = self.elastic_shrink
            cur_pins = frozenset(self.pinned)
            if cur_pins != self._last_synced_pins or (cur_pins and (brush_hit or self._native_dirty)):
                self.wake_idle()
                self._gpu_sim.native.set_pins(pin_mask, self.pos); self._last_synced_pins = cur_pins
            if brush_hit or self._native_dirty:
                self.wake_idle()
                self._gpu_sim.pos[:], self._gpu_sim.vel[:] = self.pos, self.vel
                self._gpu_sim.native.set_positions(self.pos, self.vel)
                self._gpu_sim._last_native_pos, self._gpu_sim._last_native_vel, self._native_dirty = self.pos.copy(), self.vel.copy(), False
            self._gpu_sim.gravity = np.array([0.0, 0.0, -9.81 if self.gravity_on else 0.0])
            self._gpu_sim.wind_vec = self.wind_vec.copy()
            self._gpu_sim.cloth_k = 120.0 * float(self.phys["stiffness"]) * self.macro_stretch_mult * str_mult
            self._gpu_sim.bend_k = (18.0 if self._is_pleated else 11.0) * float(self.phys["bend_stiffness"]) * self.interlining_bend_mult * self.macro_bend_mult * str_mult
            self._gpu_sim.enable_crossing_repair = self._gpu_sim.report_crossings = bool(self.crossing_repair)
            stats = self._gpu_sim.step_frame(
                dt=dt, substeps=max(1, int(substeps), int(math.ceil(float(dt) * 240.0))), iterations=10,
                init_mode="GRAVITY", has_floor=self.floor_on, floor_z=0.002,
            )
            self.pos[:], self.vel[:] = self._gpu_sim.pos, self._gpu_sim.vel
            self.engine_label = format_live_engine_label(self._gpu_sim)
            self.p95_stretch_ratio = float(stats.get("p95_stretch_ratio", 1.0))
            if self.grab_active:
                self.grab_force_n = float(stats.get("grab_force_n", 0.0))
                if (gp := stats.get("grab_point")) is not None:
                    self.grab_point = (float(gp[0]), float(gp[1]), float(gp[2]))
                self.grab_saturated = bool(stats.get("grab_saturated", False))
            if int(stats.get("crossing_edges", -1)) >= 0:
                self.crossing_edges = int(stats["crossing_edges"])
            update_live_idle_state(self, prev_step_pos, brush_hit=brush_hit)
            return
        prev_step_pos = self.pos.copy()
        brush_any = False
        for _ in range(max(1, int(substeps))):
            self.prev_pos[:] = self.pos
            if self.gravity_on:
                self.vel[free_mask, 2] -= 9.81 * sub_dt
            self.vel *= (1.0 - damping * 0.25)
            self.pos[free_mask] += self.vel[free_mask] * sub_dt
            self._apply_force_grab_xpbd(free_mask, sub_dt)
            if self._apply_brushes(free_mask, grab_center, grab_delta, grab_radius_m, smooth_center, smooth_radius_m, smooth_strength, div=substeps):
                brush_any = True
            _xpbd_project(self.pos, self.edges, eff_rest, pin_mask, 0.5 * stretch_k)
            _xpbd_project(self.pos, self.bends, self.bend_rest, pin_mask, 0.35 * bend_k)
            # Button-to-hole & loose sewing springs (ramped progressively for wide gather gaps).
            st_sc = getattr(self, "_stitch_scale", None)
            st_rr = getattr(self, "_stitch_rest", None)
            for si, (va, vb) in enumerate(self.button_pairs):
                s_wt = float(st_sc[si]) if (st_sc is not None and si < len(st_sc)) else 1.0
                if s_wt <= 0.0:
                    continue
                base_r = float(st_rr[si]) if (st_rr is not None and si < len(st_rr)) else 0.002
                tgt_r = float(sew_rest[si]) if (sew_rest is not None and si < len(sew_rest)) else base_r
                diff = self.pos[vb] - self.pos[va]
                if (dist := float(np.linalg.norm(diff))) > tgt_r:
                    corr = diff * ((dist - tgt_r) / dist) * min(0.5, 0.35 * s_wt)
                    if free_mask[va]:
                        self.pos[va] += corr
                    if free_mask[vb]:
                        self.pos[vb] -= corr
            # Avatar body BVH collision push-out + optional floor Z >= 0.
            if self.body_query is not None:
                near_pts, near_nrms, _dists = self.body_query(self.pos)
                sd = np.einsum("ij,ij->i", self.pos - near_pts, near_nrms)
                if np.any(pen := (sd < self.clearance_m) & free_mask):
                    self.pos[pen] += near_nrms[pen] * (self.clearance_m - sd[pen])[:, None]
            if self.floor_on:
                self.pos[(self.pos[:, 2] < 0.002) & free_mask, 2] = 0.002
            # ST-kNN VT self-collision resolution unless user holds Alt (pass-through drag).
            if self.st_knn is not None and not self.pass_through and len(self.pos) <= 2500:
                for vi, _fi, _d2, q_pt, _b in self.st_knn.detect(self.pos, query_radius=self.clearance_m * 1.8)["vt_pairs"]:
                    diff = self.pos[vi] - q_pt
                    if 1e-6 < (dist := float(np.linalg.norm(diff))) < self.clearance_m * 0.8 and free_mask[vi]:
                        self.pos[vi] += (diff / dist) * (self.clearance_m * 0.8 - dist) * 0.5
            self.vel[free_mask] = (self.pos[free_mask] - self.prev_pos[free_mask]) / max(sub_dt, 1e-5)
            speeds = np.linalg.norm(self.vel, axis=1)
            if np.any(too_fast := speeds > 3.5):
                self.vel[too_fast] *= (3.5 / speeds[too_fast])[:, None]
        self._update_stretch_telemetry()
        self._native_dirty = True
        update_live_idle_state(self, prev_step_pos, brush_hit=brush_any)

    def write_to_mesh(self):
        mesh = self.garment.data
        flat = (self.pos @ self._mw_inv_np[:3, :3].T + self._mw_inv_np[:3, 3]).astype(np.float32).ravel()
        mesh_buffers.write_positions(mesh, flat)
        if (sks := mesh.shape_keys) is not None and len(sks.key_blocks) > 0:
            sks.key_blocks[0].data.foreach_set("co", flat)
            for nm in self._recorded_sk_names:
                if (kb := sks.key_blocks.get(nm)) is not None:
                    kb.value = 0.0
            self.garment.active_shape_key_index = 0
        mesh.update()

    def restore_initial(self):
        if (sks := self.garment.data.shape_keys) is not None:
            # Remove ONLY shape keys recorded during THIS session, never previous sessions' recordings.
            for nm in list(self._recorded_sk_names):
                if (kb := sks.key_blocks.get(nm)) is not None:
                    self.garment.shape_key_remove(kb)
            if self._created_basis and self.garment.data.shape_keys is not None and len(self.garment.data.shape_keys.key_blocks) == 1:
                self.garment.shape_key_remove(self.garment.data.shape_keys.key_blocks[0])
        self._recorded_sk_names.clear()
        self.recorded_frames, self._created_basis = 0, False
        self.pos[:], self.vel[:], self._native_dirty = self.initial_pos, 0.0, True
        if self._gpu_sim is not None and self._gpu_sim.native is not None:
            self._gpu_sim.pos[:], self._gpu_sim.vel[:] = self.initial_pos, 0.0
            self._gpu_sim.native.set_positions(self.pos, self.vel)
            self._gpu_sim._last_native_pos, self._gpu_sim._last_native_vel = self.pos.copy(), self.vel.copy()
        self.write_to_mesh()
        sks_after = self.garment.data.shape_keys
        if sks_after is not None and len(sks_after.key_blocks) > 0:
            if self._initial_basis_co is not None and len(self._initial_basis_co) == len(self.garment.data.vertices) * 3:
                sks_after.key_blocks[0].data.foreach_set("co", self._initial_basis_co)
            for nm, val in self._initial_sk_values.items():
                if (kb := sks_after.key_blocks.get(nm)) is not None:
                    kb.value = val
            self.garment.active_shape_key_index = max(0, min(self._initial_active_sk_index, len(sks_after.key_blocks) - 1))
            self.garment.data.update()
