# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Cloth & Volumetric Soft-Body Incremental-Potential Physics Engine.

Supports 2D cloth + 3D Stable Neo-Hookean tet cages, orthotropic + KES-inspired cloth mechanics,
DAT collision truncation, plasticity/tearing, interactive force-capped grabbing, native
Metal/CUDA/Accelerate/C++17 bridge, and vectorized NumPy fallback.
"""

import math
import numpy as np

from .cloth_fabric_library import resolve_fabric_physics
from .cloth_st_knn import SpatioTemporalKnnDetector
from .deformable_native_bridge import NativeDeformableSession, native_backend_info
from .deformable_ortho_cloth import compute_uv_triangle_rest_data, configure_session_aniso
from .deformable_solver_helpers import (  # noqa: F401
    apply_dat_truncation, build_edge_and_bend_tri_maps, initial_overstretch,
    refresh_tear_masks, scale_rest_state, update_plasticity_and_tearing,
)
from .deformable_solver_motion import cloth_vertex_masses
from .deformable_solver_numpy import compute_numpy_gradient, step_numpy_frame
from .deformable_solver_spec import SOFT_BODY_SPECS
from .deformable_solver_utils import (  # noqa: F401
    add_body_friction, blender_to_yup, build_csr_graph, build_tet_cage, cloth_prediction,
    compute_dihedral_hinges, compute_triangle_rest_data, eval_tet_skinning,
    load_default_neural_weights, load_neural_step_weights, neural_step_forward,
    write_pc2_point_cache, yup_to_blender,
)


def _dihedral_angle(p0, p1, p2, p3):
    e = p1 - p0
    el = float(np.linalg.norm(e))
    if el < 1e-8:
        return 0.0
    n1, n2 = np.cross(p2 - p0, e), np.cross(e, p3 - p0)
    l1, l2 = float(np.linalg.norm(n1)), float(np.linalg.norm(n2))
    if l1 < 1e-10 or l2 < 1e-10:
        return 0.0
    n1, n2 = n1 / l1, n2 / l2
    cos_a = max(-1.0, min(1.0, float(np.dot(n1, n2))))
    sin_a = float(np.dot(np.cross(n1, n2), e / el))
    return math.atan2(sin_a, cos_a)


def _f32_bits_equal(a, b):
    if b is None or a.shape != b.shape:
        return False
    a32 = np.ascontiguousarray(a, dtype=np.float32).view(np.uint32)
    b32 = np.ascontiguousarray(b, dtype=np.float32).view(np.uint32)
    return bool(np.array_equal(a32, b32))


class DeformableSimSession:
    """Unified incremental-potential Cloth & Volumetric Soft-Body solver with DAT, plasticity & tearing."""

    def __init__(
        self, verts, tris, edges, *, role="CLOTH", loose_stitch_edges=(),
        fabric_preset="COTTON_POPLIN", soft_body_preset="SQUISHY_RUBBER", tet_resolution=4,
        fabric_overrides=None, coupled_fabrics=(),
        pin_indices=(), pin_targets=None, soft_attach=False, attach_stiffness=600.0,
        stiffness_map=None, density_map=None, bending_map=None, mass_override=None,
        gravity_z=-9.81, air_damping=0.12, wind_strength=0.0, wind_dir=(0.0, 1.0, 0.0),
        preserve_rest_shape=True, body_thickness_mm=3.0, self_collision=True,
        enable_dat=True, joint_body_dat=True, dat_gamma=0.85, stitch_stiffness=400.0,
        enable_plasticity=False, yield_strain=0.12, plastic_flow_rate=0.35,
        enable_tearing=False, tear_stretch_ratio=1.65, weights_npz=None,
        compute_backend="AUTO", optimizer_mode="AUTO",
        tri_ortho=None, stitch_rest=None, stitch_scale=None, bend_nonlinear=0.0,
        uv_coords=None, grain_angles_deg=None, tri_panel_ids=None,
        self_friction=0.0, attach_max_force=0.0, chebyshev_rho=0.0, strain_limit=0.0,
        enable_crossing_repair=False, report_crossings=False,
        anchor_weights=None, anchor_targets=None, settle_damping=0.0, vel_sleep_eps=0.0,
    ):
        self.role = str(role or "CLOTH").upper()
        self.surface_rest = np.asarray(verts, dtype=np.float64).copy()
        self.tris = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
        self.gravity = np.array([0.0, 0.0, float(gravity_z)], dtype=np.float64)
        self.air_damping = max(0.0, min(0.95, float(air_damping)))
        wvec = np.asarray(wind_dir, dtype=np.float64)
        wlen = float(np.linalg.norm(wvec))
        self.wind_vec = (wvec / wlen) * float(wind_strength) if (wlen > 1e-6 and wind_strength > 0.0) else np.zeros(3)
        self.body_thickness = max(0.0005, float(body_thickness_mm) * 0.001)
        self.body_friction = 0.3
        self.self_collision = bool(self_collision)
        self.enable_dat = bool(enable_dat)
        self.joint_body_dat = bool(joint_body_dat)
        self.dat_gamma = float(dat_gamma)
        self.stitch_k = float(stitch_stiffness)
        self.enable_plasticity = bool(enable_plasticity)
        self.yield_strain = max(0.01, float(yield_strain))
        self.plastic_flow_rate = max(0.01, min(1.0, float(plastic_flow_rate)))
        self.enable_tearing = bool(enable_tearing)
        self.tear_stretch_ratio = max(1.1, float(tear_stretch_ratio))
        self.soft_attach = bool(soft_attach)
        self.attach_k = float(attach_stiffness)
        self.self_friction = max(0.0, float(self_friction))
        self.attach_max_force = max(0.0, float(attach_max_force))
        self.chebyshev_rho = max(0.0, min(0.992, float(chebyshev_rho)))
        self.strain_limit = float(strain_limit) if float(strain_limit) > 1.0 else 0.0
        self.enable_crossing_repair, self.report_crossings = bool(enable_crossing_repair), bool(report_crossings)
        self.settle_damping, self.vel_sleep_eps = max(0.0, min(1.0, float(settle_damping))), max(0.0, float(vel_sleep_eps))
        self.anchor_weights = self.anchor_targets = None
        self._grab_verts = np.zeros(0, dtype=np.int32)
        self._grab_weights = np.zeros(0, dtype=np.float64)
        self._grab_offsets = np.zeros((0, 3), dtype=np.float64)
        self._grab_target = np.zeros(3, dtype=np.float64)
        self._grab_k, self._grab_max_f = 1200.0, 2.0
        self.optimizer_mode = str(optimizer_mode or "AUTO").upper()
        self.compute_backend = str(compute_backend or "AUTO").upper()
        if weights_npz is not None:
            self.weights = weights_npz
        elif self.optimizer_mode in ("AUTO", "NEURAL"):
            self.weights = load_default_neural_weights()
        else:
            self.weights = None
        self.log_scale = np.full(3, math.log(1e-4), dtype=np.float64)
        self.preserve_rest_shape = bool(preserve_rest_shape)
        self.uv_coords, self.grain_angles_deg, self.tri_panel_ids = uv_coords, grain_angles_deg, tri_panel_ids
        self.tri_ortho = self.stitch_rest = self.stitch_scale = None
        self.bend_nonlinear = max(0.0, float(bend_nonlinear))
        self.native = None
        self.requested_backend = self.compute_backend
        self.active_backend, self.device_name, self.fallback_reason = "NUMPY", "NumPy CPU", ""

        self.tet_cage = None
        if self.role == "SOFT_BODY":
            spec = SOFT_BODY_SPECS.get(soft_body_preset, SOFT_BODY_SPECS["SQUISHY_RUBBER"])
            self.tet_cage = build_tet_cage(self.surface_rest, resolution=tet_resolution)
            self.pos = self.tet_cage["verts"].copy()
            self.rest_pos = self.pos.copy()
            self.tets, self.dm_inv, self.tet_vols = self.tet_cage["tets"], self.tet_cage["dm_inv"].copy(), self.tet_cage["vols"]
            e_mod, nu = spec.youngs_modulus_pa, spec.poisson_ratio
            self.mu = e_mod / (2.0 * (1.0 + nu))
            self.lam = (e_mod * nu) / ((1.0 + nu) * max(1e-4, 1.0 - 2.0 * nu))
            self.mass = np.full(len(self.pos), max(1e-4, spec.density_kg_m3 * float(self.tet_vols.mean())), dtype=np.float64)
            self.edges, self.bends, self.stitches = np.zeros((0, 2), np.int32), np.zeros((0, 4), np.int32), np.zeros((0, 2), np.int32)
            self.torn_faces = np.zeros(len(self.tris), dtype=bool)
            self.pin_mask = np.zeros(len(self.pos), dtype=bool)
            for p_pt in (self.surface_rest[list(pin_indices)] if len(pin_indices) else ()):
                self.pin_mask[int(np.argmin(np.linalg.norm(self.pos - p_pt, axis=1)))] = True
            self.stiff_scale = np.ones(len(self.pos), dtype=np.float64)
            self.bend_scale = np.ones(len(self.pos), dtype=np.float64)
        else:
            fab = resolve_fabric_physics(fabric_preset, overrides=fabric_overrides)
            if fabric_overrides and "friction_skin" in fabric_overrides:
                self.body_friction = fab["friction_skin"]
            self.pos = self.surface_rest.copy()
            self.rest_pos = self.pos.copy()
            nv = len(self.pos)
            self.edges = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if len(edges) else np.zeros((0, 2), dtype=np.int32)
            if len(self.edges):
                if uv_coords is not None and len(uv_coords) >= nv:
                    uv_a = np.asarray(uv_coords, dtype=np.float64)
                    uv_l = np.linalg.norm(uv_a[self.edges[:, 1]] - uv_a[self.edges[:, 0]], axis=1)
                    p3_l = np.linalg.norm(self.pos[self.edges[:, 1]] - self.pos[self.edges[:, 0]], axis=1)
                    self.rest_lens = np.where(uv_l > 1e-6, uv_l, p3_l)
                else:
                    self.rest_lens = np.linalg.norm(self.pos[self.edges[:, 1]] - self.pos[self.edges[:, 0]], axis=1)
            else:
                self.rest_lens = np.zeros(0)
            self.stitches = np.asarray(loose_stitch_edges, dtype=np.int32).reshape(-1, 2) if len(loose_stitch_edges) else np.zeros((0, 2), dtype=np.int32)
            self.stiff_scale = np.asarray(stiffness_map, dtype=np.float64) if stiffness_map is not None else np.ones(nv)
            self.bend_scale = np.asarray(bending_map, dtype=np.float64) if bending_map is not None else np.ones(nv)
            dens_scale = np.asarray(density_map, dtype=np.float64) if density_map is not None else np.ones(nv)
            gsm = np.full(nv, fab["gsm"]) if coupled_fabrics else fab["gsm"]
            self.cloth_k = 120.0 * float(fab["stiffness"])
            self.bend_k = 18.0 * float(fab["bend_stiffness"])
            if coupled_fabrics:
                self.stiff_scale, self.bend_scale = self.stiff_scale.copy(), self.bend_scale.copy()
            for start, stop, preset, overrides in coupled_fabrics:
                other = resolve_fabric_physics(preset, overrides=overrides)
                sl = slice(start, stop)
                self.stiff_scale[sl] *= other["stiffness"] / fab["stiffness"]
                self.bend_scale[sl] *= other["bend_stiffness"] / fab["bend_stiffness"]
                gsm[sl] = other["gsm"]
            if mass_override is not None and len(mass_override) == nv:
                self.mass = np.maximum(np.asarray(mass_override, dtype=np.float64), 1e-5)
            else:
                self.mass = cloth_vertex_masses(self.pos, self.tris, gsm, dens_scale)
            self.torn_faces = np.zeros(len(self.tris), dtype=bool)
            self.pin_mask = np.zeros(nv, dtype=bool)
            for idx in pin_indices:
                if 0 <= int(idx) < nv:
                    self.pin_mask[int(idx)] = True
            edge_tri = {}
            for a, b, c in self.tris:
                for u, w, opp in ((a, b, c), (b, c, a), (c, a, b)):
                    edge_tri.setdefault((min(int(u), int(w)), max(int(u), int(w))), []).append(int(opp))
            hinges = [(u, w, o[0], o[1]) for (u, w), o in edge_tri.items() if len(o) == 2 and o[0] != o[1]]
            self.bends = np.asarray(hinges, dtype=np.int32).reshape(-1, 4) if hinges else np.zeros((0, 4), dtype=np.int32)
            self.bend_rest_ang = np.asarray(
                [_dihedral_angle(self.pos[u], self.pos[w], self.pos[o0], self.pos[o1]) if preserve_rest_shape else 0.0
                 for u, w, o0, o1 in hinges], dtype=np.float64,
            )
            self.bend_rest_dist = np.linalg.norm(self.pos[self.bends[:, 3]] - self.pos[self.bends[:, 2]], axis=1) if len(self.bends) else np.zeros(0)

        self.vel = np.zeros_like(self.pos)
        self._prev_vz = self.vel[:, 2].copy()
        self.pin_targets = self.pos.copy() if pin_targets is None else np.asarray(pin_targets, dtype=np.float64).copy()
        self.exclude_pairs = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in self.edges}
        for si, (a, b) in enumerate(self.stitches):
            if stitch_scale is None or si >= len(stitch_scale) or float(stitch_scale[si]) > 0.0:
                self.exclude_pairs.add((min(int(a), int(b)), max(int(a), int(b))))
        src, dst = [], []
        src_edges = self.edges if len(self.edges) else (self.tets[:, [0, 1]] if self.tet_cage else np.zeros((0, 2), dtype=np.int32))
        for a, b in src_edges:
            src.extend((int(a), int(b)))
            dst.extend((int(b), int(a)))
        self.adj_src, self.adj_dst = np.asarray(src, dtype=np.int32), np.asarray(dst, dtype=np.int32)
        self._active_stitches = (
            self.stitches[np.asarray(stitch_scale[:len(self.stitches)], dtype=np.float64) > 0.0]
            if (stitch_scale is not None and len(self.stitches) and len(stitch_scale) >= len(self.stitches)) else self.stitches
        )
        self._st_knn, self._st_knn_ready = None, False
        self.grad_prev, self.prev_dx = np.zeros_like(self.pos), np.zeros_like(self.pos)
        self._tri_dm_inv = self._tri_area = self._base_tri_dm_inv = self._base_tri_area = None
        self._native_hinges = self._native_hinge_rest = self._native_hinge_weight = self._base_native_hinge_weight = None
        self._native_hinge_tris, self._native_hinge_dead = [], np.zeros(0, dtype=bool)
        self._base_rest_lens = self.rest_lens.copy() if hasattr(self, "rest_lens") else np.zeros(0)
        self._base_bend_rest_dist = self.bend_rest_dist.copy() if hasattr(self, "bend_rest_dist") else np.zeros(0)
        self._edge_tris, self._bend_tris = build_edge_and_bend_tri_maps(self.tris, self.edges, self.bends) if self.tet_cage is None else ([], [])
        refresh_tear_masks(self)
        self._last_synced_torn = self.torn_faces.copy()
        self._last_native_pos = self._last_native_vel = None
        self._init_native_session()
        if anchor_weights is not None:
            self.set_anchor_weights(anchor_weights, anchor_targets)
        if tri_ortho is not None or stitch_rest is not None or stitch_scale is not None or self.bend_nonlinear > 0.0:
            configure_session_aniso(self, tri_ortho=tri_ortho, stitch_rest=stitch_rest, stitch_scale=stitch_scale, bend_nonlinear=self.bend_nonlinear)

    @property
    def gravity_z(self): return float(self.gravity[2])
    @gravity_z.setter
    def gravity_z(self, value): self.gravity[2] = float(value)

    def set_vertex_mass(self, mass):
        """Update per-vertex mass (kg) on both NumPy and live native GPU/CPU session."""
        arr = np.maximum(np.asarray(mass, dtype=np.float64).reshape(-1), 1e-5)
        if len(arr) != len(self.pos):
            raise ValueError("mass length mismatch (%d != %d)" % (len(arr), len(self.pos)))
        self.mass = arr
        if self.native is not None: self.native.set_vertex_mass(arr)

    @property
    def st_knn(self):
        if not self._st_knn_ready:
            self._st_knn_ready = True
            self._st_knn = (
                SpatioTemporalKnnDetector(self.pos, self.tris, query_radius=self.body_thickness * 2.5, hash_stride=2, stitch_pairs=self._active_stitches)
                if (self.self_collision and self.tet_cage is None and len(self.tris) > 0) else None
            )
        return self._st_knn
    @st_knn.setter
    def st_knn(self, value): self._st_knn_ready, self._st_knn = True, value

    def _init_native_session(self):
        if self.tet_cage is None and len(self.tris):
            tri_dm, tri_area = (
                compute_uv_triangle_rest_data(self.rest_pos, self.tris, self.uv_coords, self.grain_angles_deg, self.tri_panel_ids)
                if self.uv_coords is not None else compute_triangle_rest_data(self.rest_pos, self.tris)
            )
            hinges, h_rest, h_wt = compute_dihedral_hinges(self.rest_pos, self.tris, self.preserve_rest_shape)
            self._tri_dm_inv, self._tri_area = tri_dm.copy(), tri_area.copy()
            self._base_tri_dm_inv, self._base_tri_area = tri_dm.copy(), tri_area.copy()
            self._native_hinges, self._native_hinge_rest = hinges.copy(), h_rest.copy()
            self._native_hinge_weight, self._base_native_hinge_weight = h_wt.copy(), h_wt.copy()
            e_map = {}
            for ti, (ta, tb, tc) in enumerate(self.tris):
                ia, ib, ic = int(ta), int(tb), int(tc)
                for u, v in ((ia, ib), (ib, ic), (ic, ia)):
                    e_map.setdefault((min(u, v), max(u, v)), []).append(ti)
            self._native_hinge_tris = [e_map.get((min(int(x2), int(x3)), max(int(x2), int(x3))), []) for _x0, _x1, x2, x3 in hinges]
            refresh_tear_masks(self)
        if self.compute_backend == "NUMPY" or len(self.pos) == 0:
            return
        if self.weights is not None and self.weights.get("_schema") != "full_24" and self.optimizer_mode != "ANALYTICAL":
            self.fallback_reason = "legacy_weights_require_numpy"
            return
        info = native_backend_info()
        if not info.get("available"):
            self.fallback_reason = info.get("load_error") or "native_library_unavailable"
            return
        z0i2, z0i3, z0i4 = np.zeros((0, 2), np.int32), np.zeros((0, 3), np.int32), np.zeros((0, 4), np.int32)
        z0f, z0f4, z0f9 = np.zeros(0, np.float32), np.zeros((0, 4), np.float32), np.zeros((0, 9), np.float32)
        if self.tet_cage is not None:
            te = {(min(int(u), int(v)), max(int(u), int(v))) for t0, t1, t2, t3 in self.tets for u, v in ((t0, t1), (t0, t2), (t0, t3), (t1, t2), (t1, t3), (t2, t3))}
            row_ptr, nbrs = build_csr_graph(len(self.pos), sorted(te))
            args = (z0i3, z0f4, z0f, z0i4, z0f, z0f, z0i2, z0f, self.stitches, self.tets, self.dm_inv.reshape(-1, 9), self.tet_vols)
        else:
            row_ptr, nbrs = build_csr_graph(len(self.pos), self.edges)
            args = (self.tris, self._tri_dm_inv if self._tri_dm_inv is not None else z0f4, self._tri_area if self._tri_area is not None else z0f,
                    self._native_hinges if self._native_hinges is not None else z0i4, self._native_hinge_rest if self._native_hinge_rest is not None else z0f,
                    self._native_hinge_weight if self._native_hinge_weight is not None else z0f, self.edges, self.rest_lens, self.stitches, z0i4, z0f9, z0f)
        try:
            w24 = self.weights if (self.weights and self.weights.get("_schema") == "full_24") else None
            self.native = NativeDeformableSession(self.pos, self.mass, self.pin_mask, self.pin_targets, self.stiff_scale, self.bend_scale, *args, row_ptr, nbrs, weights=w24, backend=self.compute_backend)
            self._last_native_pos, self._last_native_vel = self.pos.copy(), self.vel.copy()
            if (reason := self.native.last_fallback_reason()): self.fallback_reason = reason
            _avail = {"METAL": info.get("has_metal"), "CUDA": info.get("has_cuda"), "ACCELERATE": info.get("has_accelerate"), "CPU": True}
            req_b = info.get("recommended_backend", "CPU") if self.compute_backend == "AUTO" else self.compute_backend
            self.active_backend = req_b if (not reason and _avail.get(req_b, False)) else ("ACCELERATE" if info.get("has_accelerate") else "CPU")
            self.device_name = info.get("device_name", self.active_backend)
        except RuntimeError as err:
            self.native, self.fallback_reason = None, "native_init_failed: %s" % err

    def set_cloth_aniso(self, *, tri_ortho=None, stitch_rest=None, stitch_scale=None, bend_nonlinear=None, clear_ortho=False):
        configure_session_aniso(self, tri_ortho=tri_ortho, stitch_rest=stitch_rest, stitch_scale=stitch_scale, bend_nonlinear=bend_nonlinear, clear_ortho=clear_ortho)

    def set_anchor_weights(self, anchor_weights=None, anchor_targets=None):
        """Set per-vertex continuous soft shape-retention anchor weights (scaled by attach_k)."""
        if anchor_weights is None:
            self.anchor_weights = self.anchor_targets = None
            if self.native is not None and not self.native.set_anchor_weights(None, None):
                self.fallback_reason = self.native.last_fallback_reason() or "missing_symbol:angelo_def_set_anchor_weights"
            return
        aw = np.maximum(0.0, np.asarray(anchor_weights, dtype=np.float64).reshape(-1))
        if len(aw) != len(self.pos): raise ValueError("anchor_weights length mismatch")
        self.anchor_weights = aw
        self.anchor_targets = self.pin_targets.copy() if anchor_targets is None else np.asarray(anchor_targets, dtype=np.float64).reshape(len(self.pos), 3).copy()
        if self.native is not None and not self.native.set_anchor_weights(self.anchor_weights, self.anchor_targets):
            self.fallback_reason = self.native.last_fallback_reason() or "missing_symbol:angelo_def_set_anchor_weights"

    def settle_until_rest(self, **kwargs):
        from .garment_interlining import step_session_until_settled
        return step_session_until_settled(self, **kwargs)

    def clear_grab(self): self.set_grab()
    def apply_rest_scale(self, scale_factor): scale_rest_state(self, scale_factor)
    def set_collider_mesh(self, verts, tris):
        if self.native is not None: self.native.set_colliders(verts, tris)
    def set_local_sleep(self, quiet_steps): return bool(self.native is not None and self.native.set_local_sleep(quiet_steps))
    @property
    def is_sleeping(self): return bool(self.native is not None and self.native.is_sleeping)

    def set_grab(self, vert_ids=None, target=None, *, weights=None, offsets=None, stiffness=1200.0, max_force=2.0):
        if vert_ids is None or target is None or len(vert_ids) == 0:
            self._grab_verts, self._grab_weights, self._grab_offsets = np.zeros(0, np.int32), np.zeros(0), np.zeros((0, 3))
            if self.native is not None: self.native.set_grab()
            return
        nv = len(self.pos)
        v_raw = np.asarray(vert_ids, dtype=np.int32).reshape(-1)[:256]
        w_raw = np.ones(len(v_raw), dtype=np.float64) if weights is None else np.asarray(weights, dtype=np.float64).reshape(-1)[:len(v_raw)]
        o_raw = np.zeros((len(v_raw), 3), dtype=np.float64) if offsets is None else np.asarray(offsets, dtype=np.float64).reshape(-1, 3)[:len(v_raw)]
        valid = (v_raw >= 0) & (v_raw < nv) & np.isfinite(w_raw) & (w_raw > 0.0)
        if not np.any(valid): self.set_grab(); return
        v_ok, w_ok, o_ok = v_raw[valid], w_raw[valid], o_raw[valid]
        self._grab_verts, self._grab_weights, self._grab_offsets = v_ok, w_ok / float(np.sum(w_ok)), o_ok
        self._grab_target = np.asarray(target, dtype=np.float64).reshape(3).copy()
        self._grab_k, self._grab_max_f = max(0.0, float(stiffness)), max(0.0, float(max_force))
        if self.native is not None: self.native.set_grab(v_ok, self._grab_target, weights=self._grab_weights, offsets=o_ok, stiffness=self._grab_k, max_force=self._grab_max_f)

    def count_crossings(self, *, max_pairs=0):
        if self.native is not None:
            if not _f32_bits_equal(self.pos, self._last_native_pos) or not _f32_bits_equal(self.vel, self._last_native_vel):
                self.native.set_positions(self.pos, self.vel); self._last_native_pos, self._last_native_vel = self.pos.copy(), self.vel.copy()
            return self.native.count_crossings(max_pairs=max_pairs)
        return (-1, np.zeros((0, 2), dtype=np.int32)) if max_pairs > 0 else -1

    def repair_crossings(self, *, max_passes=4):
        if self.native is not None:
            if not _f32_bits_equal(self.pos, self._last_native_pos) or not _f32_bits_equal(self.vel, self._last_native_vel):
                self.native.set_positions(self.pos, self.vel); self._last_native_vel = self.vel.copy()
            pos_rep, rem = self.native.repair_crossings(max_passes=max_passes, body_thickness=self.body_thickness)
            self.pos[:], self._last_native_pos = pos_rep, self.pos.copy(); return rem
        return -1

    def close(self):
        if self.native is not None: self.native.close(); self.native = None

    def capture_checkpoint(self, path, frame, *, prefix_hash, pose_digest="", constraints_digest="",
                           attachment_state=None, solver_revision="v3.0.0", settings_digest=""):
        """Save exact physical state (pos, vel, pin_targets) to a signed simulation checkpoint."""
        from .sim_checkpoint import save_sim_checkpoint

        if self.native is not None:
            self.vel = self.native.get_velocities()
        return save_sim_checkpoint(
            path, frame=frame, prefix_hash=prefix_hash, pose_digest=pose_digest,
            pos=self.pos, vel=self.vel, pin_targets=self.pin_targets,
            constraints_digest=constraints_digest, attachment_state=attachment_state,
            solver_revision=solver_revision, settings_digest=settings_digest,
        )

    def restore_checkpoint(self, path, *, expected_prefix_hash, expected_frame=None,
                           expected_solver_revision=None, expected_settings_digest=None,
                           expected_constraints_digest=None):
        """Restore checkpoint ONLY if the exact animation/constraint prefix matches."""
        from .sim_checkpoint import load_sim_checkpoint, verify_prefix_match

        ckpt = load_sim_checkpoint(path)
        check = verify_prefix_match(ckpt, expected_prefix_hash=expected_prefix_hash, expected_frame=expected_frame, expected_solver_revision=expected_solver_revision, expected_settings_digest=expected_settings_digest, expected_constraints_digest=expected_constraints_digest)
        if not check["ok"]:
            raise ValueError(f"Simulation checkpoint prefix mismatch: {check['first_changed_input']}")
        if ckpt["pos"].shape != self.pos.shape:
            raise ValueError("Simulation checkpoint vertex count does not match session")
        self.pos, self.vel = ckpt["pos"].copy(), ckpt["vel"].copy()
        if ckpt["pin_targets"] is not None: self.pin_targets = ckpt["pin_targets"].copy()
        if self.native is not None:
            self.native.set_positions(self.pos, self.vel)
            if ckpt["pin_targets"] is not None: self.native.set_pins(self.pin_mask, self.pin_targets)
            self._last_native_pos, self._last_native_vel = self.pos.copy(), self.vel.copy()
        return ckpt

    def current_surface_positions(self):
        return eval_tet_skinning(self.pos, self.tets, self.tet_cage["skin_tet"], self.tet_cage["skin_bary"]) if self.tet_cage is not None else self.pos.copy()

    def _compute_gradient(self, x, x_tilde, dt): return compute_numpy_gradient(self, x, x_tilde, dt)

    def step_frame(self, dt=1.0 / 24.0, *, substeps=4, iterations=6, body_query=None,
                   init_mode="ADAPTIVE", has_floor=True, floor_z=0.0):
        """Advance one timeline frame with interleaved DAT collision truncation, plasticity & tearing."""
        sub_dt = float(dt) / max(1, int(substeps))
        free_mask = np.ones(len(self.pos), dtype=bool) if self.soft_attach else (~self.pin_mask)
        total_dat, step_ms, used_backend, nst = 0, 0.0, "NUMPY", {}
        initial_over = initial_overstretch(self)
        use_native = (self.native is not None) and (body_query is None)
        max_ls = math.log(max(1e-4, 0.5 * self.dat_gamma * max(self.body_thickness * 2.5, 0.007)))
        if len(self.torn_faces) and not np.array_equal(self.torn_faces, self._last_synced_torn):
            refresh_tear_masks(self)
            if self.native is not None:
                self.native.update_rest_state(hinge_weight=self._native_hinge_weight, torn_faces=self.torn_faces.astype(np.uint8))
            self._last_synced_torn = self.torn_faces.copy()

        if use_native:
            if (not _f32_bits_equal(self.pos, self._last_native_pos)
                    or not _f32_bits_equal(self.vel, self._last_native_vel)):
                self.native.set_positions(self.pos, self.vel)
            use_nn = bool(self.weights is not None and self.weights.get("_schema") == "full_24" and self.optimizer_mode != "ANALYTICAL")
            tri_ke = float(getattr(self, "cloth_k", 120.0))
            bend_k = float(getattr(self, "bend_k", 18.0)) * 1e-4
            self.pos, nst = self.native.step_frame(
                dt=float(dt), substeps=int(substeps), iterations=int(iterations), init_mode=init_mode,
                use_neural=use_nn, soft_attach=self.soft_attach, self_collision=self.self_collision,
                enable_dat=self.enable_dat, has_floor=bool(has_floor), joint_body_dat=self.joint_body_dat,
                tri_ke=tri_ke, tri_ka=tri_ke, bend_k=bend_k,
                tet_mu=float(getattr(self, "mu", 1.5e4)), tet_lam=float(getattr(self, "lam", 1.0e5)),
                stitch_k=self.stitch_k, attach_k=self.attach_k,
                gravity=tuple(float(v) for v in self.gravity), wind=tuple(float(v) for v in self.wind_vec),
                air_damping=self.air_damping, body_thickness=self.body_thickness, body_friction=self.body_friction,
                self_thickness=self.body_thickness * 0.85, dat_gamma=self.dat_gamma,
                floor_z=float(floor_z), max_log_scale=max_ls, self_friction=self.self_friction,
                attach_max_force=self.attach_max_force, chebyshev_rho=self.chebyshev_rho,
                strain_limit=self.strain_limit, enable_crossing_repair=self.enable_crossing_repair,
                report_crossings=self.report_crossings, settle_damping=self.settle_damping, vel_sleep_eps=self.vel_sleep_eps,
            )
            self.vel = self.native.get_velocities()
            self._last_native_pos, self._last_native_vel = self.pos.copy(), self.vel.copy()
            total_dat, step_ms, used_backend = nst["dat_truncations"], nst["step_ms"], nst["backend"]
            self.active_backend = used_backend
            self.log_scale = np.asarray(nst["log_scale"], dtype=np.float64)
            native_fb = self.native.last_fallback_reason()
            if native_fb:
                self.fallback_reason = native_fb
            elif self.requested_backend not in ("AUTO", "NUMPY") and used_backend != self.requested_backend:
                self.fallback_reason = self.fallback_reason or f"{self.requested_backend.lower()}_fallback_to_{used_backend.lower()}"
        else:
            total_dat = step_numpy_frame(
                self, sub_dt, substeps=substeps, iterations=iterations, free_mask=free_mask,
                body_query=body_query, init_mode=init_mode, has_floor=has_floor, floor_z=floor_z, max_ls=max_ls,
            )

        new_tears, max_stretch = update_plasticity_and_tearing(self, initial_over)
        p95_stretch = float(nst.get("p95_stretch_ratio", 0.0)) if use_native else 0.0
        if p95_stretch <= 0.0:
            if len(self.edges) and hasattr(self, "rest_lens") and len(self.rest_lens) == len(self.edges):
                live = ~self._edge_dead
                p95_stretch = float(np.percentile(
                    np.linalg.norm(self.pos[self.edges[live, 1]] - self.pos[self.edges[live, 0]], axis=1) / np.maximum(self.rest_lens[live], 1e-6), 95,
                )) if np.any(live) else 1.0
            else:
                p95_stretch = 1.0
        if use_native:
            grab_force_n, grab_point = float(nst.get("grab_force_n", 0.0)), list(nst.get("grab_point", [0.0, 0.0, 0.0]))
            grab_sat, crossing_edges = bool(nst.get("grab_saturated", False)), int(nst.get("crossing_edges", -1))
        else:
            grab_force_n, grab_sat, grab_point, crossing_edges = 0.0, False, [0.0, 0.0, 0.0], -1
            if len(self._grab_verts) > 0 and self._grab_k > 0.0:
                gv, wa, oa = self._grab_verts, self._grab_weights, self._grab_offsets
                gp = np.sum(self.pos[gv] * wa[:, None], axis=0)
                grab_point = [float(gp[0]), float(gp[1]), float(gp[2])]
                active = np.ones(len(gv), dtype=bool) if self.soft_attach else (~self.pin_mask[gv])
                if np.any(active):
                    f_sum = float(np.sum(np.linalg.norm(self.pos[gv[active]] - (self._grab_target[None, :] + oa[active]), axis=1) * (wa[active] * self._grab_k)))
                    grab_sat = bool(self._grab_max_f > 0.0 and f_sum >= self._grab_max_f * 0.985)
                    grab_force_n = min(f_sum, self._grab_max_f) if grab_sat else f_sum
        return {
            "dat_truncations": int(total_dat), "torn_faces": int(np.sum(self.torn_faces)), "new_tears": int(new_tears),
            "max_stretch_ratio": round(max_stretch, 4), "p95_stretch_ratio": round(p95_stretch, 4),
            "grab_force_n": round(grab_force_n, 4), "grab_point": grab_point, "grab_saturated": grab_sat,
            "crossing_edges": crossing_edges, "crossings_available": bool(crossing_edges >= 0),
            "tet_count": int(len(self.tets)) if self.tet_cage is not None else 0, "compute_backend": used_backend,
            "device_name": self.device_name if used_backend != "NUMPY" else "NumPy CPU", "step_ms": round(float(step_ms), 3),
            "degraded_fallback": (not use_native) or bool(self.fallback_reason), "fallback_reason": self.fallback_reason,
            "is_sleeping": bool(nst.get("is_sleeping", False)),
        }
