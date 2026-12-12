# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Unified Cloth & Volumetric Soft-Body Incremental-Potential Physics Engine.

Supports 2D cloth + 3D Stable Neo-Hookean tet cages, DAT collision truncation, plasticity/tearing,
native Metal/Accelerate/C++ bridge, optional .npz neural step optimizer, and .pc2 cache export.
"""

import math

import numpy as np

from .cloth_fabric_library import resolve_fabric_physics
from .cloth_st_knn import SpatioTemporalKnnDetector
from .deformable_native_bridge import NativeDeformableSession, native_backend_info
from .deformable_solver_helpers import (  # noqa: F401
    apply_dat_truncation, build_edge_and_bend_tri_maps, initial_overstretch,
    refresh_tear_masks, scale_rest_state, update_plasticity_and_tearing,
)
from .deformable_solver_motion import cloth_vertex_masses, limit_learned_step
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
    n1 = np.cross(p2 - p0, e)
    n2 = np.cross(e, p3 - p0)
    l1, l2 = float(np.linalg.norm(n1)), float(np.linalg.norm(n2))
    if l1 < 1e-10 or l2 < 1e-10:
        return 0.0
    n1 /= l1
    n2 /= l2
    cos_a = max(-1.0, min(1.0, float(np.dot(n1, n2))))
    sin_a = float(np.dot(np.cross(n1, n2), e / el))
    return math.atan2(sin_a, cos_a)


class DeformableSimSession:
    """Unified incremental-potential Cloth & Volumetric Soft-Body solver with DAT, plasticity & tearing."""

    def __init__(
        self, verts, tris, edges, *, role="CLOTH", loose_stitch_edges=(),
        fabric_preset="COTTON_POPLIN", soft_body_preset="SQUISHY_RUBBER", tet_resolution=4,
        fabric_overrides=None, coupled_fabrics=(),
        pin_indices=(), pin_targets=None, soft_attach=False, attach_stiffness=600.0,
        stiffness_map=None, density_map=None, bending_map=None,
        gravity_z=-9.81, air_damping=0.12, wind_strength=0.0, wind_dir=(0.0, 1.0, 0.0),
        preserve_rest_shape=True, body_thickness_mm=3.0, self_collision=True,
        enable_dat=True, joint_body_dat=True, dat_gamma=0.85, stitch_stiffness=400.0,
        enable_plasticity=False, yield_strain=0.12, plastic_flow_rate=0.35,
        enable_tearing=False, tear_stretch_ratio=1.65, weights_npz=None,
        compute_backend="AUTO", optimizer_mode="AUTO",
    ):
        self.role = str(role or "CLOTH").upper()
        self.surface_rest = np.asarray(verts, dtype=np.float64).copy()
        self.tris = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
        self.gravity = np.array([0.0, 0.0, float(gravity_z)], dtype=np.float64)
        self.air_damping = max(0.0, min(0.95, float(air_damping)))
        self.wind_vec = np.asarray(wind_dir, dtype=np.float64)
        wlen = float(np.linalg.norm(self.wind_vec))
        self.wind_vec = (self.wind_vec / wlen) * float(wind_strength) if (wlen > 1e-6 and wind_strength > 0.0) else np.zeros(3)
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
        self.native = None
        self.requested_backend = self.compute_backend
        self.active_backend = "NUMPY"
        self.device_name = "NumPy CPU"
        self.fallback_reason = ""

        self.tet_cage = None
        if self.role == "SOFT_BODY":
            spec = SOFT_BODY_SPECS.get(soft_body_preset, SOFT_BODY_SPECS["SQUISHY_RUBBER"])
            self.tet_cage = build_tet_cage(self.surface_rest, resolution=tet_resolution)
            self.pos = self.tet_cage["verts"].copy()
            self.rest_pos = self.pos.copy()
            self.tets = self.tet_cage["tets"]
            self.dm_inv = self.tet_cage["dm_inv"].copy()
            self.tet_vols = self.tet_cage["vols"]
            e_mod, nu = spec.youngs_modulus_pa, spec.poisson_ratio
            self.mu = e_mod / (2.0 * (1.0 + nu))
            self.lam = (e_mod * nu) / ((1.0 + nu) * max(1e-4, 1.0 - 2.0 * nu))
            self.mass = np.full(len(self.pos), max(1e-4, spec.density_kg_m3 * float(self.tet_vols.mean())), dtype=np.float64)
            self.edges = np.zeros((0, 2), dtype=np.int32)
            self.bends = np.zeros((0, 4), dtype=np.int32)
            self.stitches = np.zeros((0, 2), dtype=np.int32)
            self.torn_faces = np.zeros(len(self.tris), dtype=bool)
            self.pin_mask = np.zeros(len(self.pos), dtype=bool)
            if len(pin_indices):
                p_pts = self.surface_rest[list(pin_indices)]
                for p in p_pts:
                    self.pin_mask[int(np.argmin(np.linalg.norm(self.pos - p, axis=1)))] = True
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
            self.rest_lens = np.linalg.norm(self.pos[self.edges[:, 1]] - self.pos[self.edges[:, 0]], axis=1) if len(self.edges) else np.zeros(0)
            self.stitches = np.asarray(loose_stitch_edges, dtype=np.int32).reshape(-1, 2) if len(loose_stitch_edges) else np.zeros((0, 2), dtype=np.int32)
            self.stiff_scale = np.asarray(stiffness_map, dtype=np.float64) if stiffness_map is not None else np.ones(nv)
            self.bend_scale = np.asarray(bending_map, dtype=np.float64) if bending_map is not None else np.ones(nv)
            dens_scale = np.asarray(density_map, dtype=np.float64) if density_map is not None else np.ones(nv)
            gsm = np.full(nv, fab["gsm"]) if coupled_fabrics else fab["gsm"]
            self.cloth_k = 120.0 * float(fab["stiffness"])
            self.bend_k = 18.0 * float(fab["bend_stiffness"])
            # DAT uses one pair of spring constants. Fold each additional mesh's
            # material into the same vertex maps consumed by CPU and Metal.
            if coupled_fabrics:
                self.stiff_scale = self.stiff_scale.copy()
                self.bend_scale = self.bend_scale.copy()
            for start, stop, preset, overrides in coupled_fabrics:
                other = resolve_fabric_physics(preset, overrides=overrides)
                sl = slice(start, stop)
                self.stiff_scale[sl] *= other["stiffness"] / fab["stiffness"]
                self.bend_scale[sl] *= other["bend_stiffness"] / fab["bend_stiffness"]
                gsm[sl] = other["gsm"]
            self.mass = cloth_vertex_masses(self.pos, self.tris, gsm, dens_scale)
            self.torn_faces = np.zeros(len(self.tris), dtype=bool)
            self.pin_mask = np.zeros(nv, dtype=bool)
            for idx in pin_indices:
                if 0 <= int(idx) < nv:
                    self.pin_mask[int(idx)] = True
            # Build interior dihedral hinge quads (e0, e1, opp0, opp1).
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
        self.exclude_pairs = set()
        for a, b in self.edges:
            self.exclude_pairs.add((min(int(a), int(b)), max(int(a), int(b))))
        for a, b in self.stitches:
            self.exclude_pairs.add((min(int(a), int(b)), max(int(a), int(b))))
        # CSR adjacency for optional learned step optimizer.
        src, dst = [], []
        src_edges = self.edges if len(self.edges) else (self.tets[:, [0, 1]] if self.tet_cage else np.zeros((0, 2), dtype=np.int32))
        for a, b in src_edges:
            src.extend((int(a), int(b)))
            dst.extend((int(b), int(a)))
        self.adj_src = np.asarray(src, dtype=np.int32)
        self.adj_dst = np.asarray(dst, dtype=np.int32)
        self.st_knn = (
            SpatioTemporalKnnDetector(self.pos, self.tris, query_radius=self.body_thickness * 2.5, hash_stride=2, stitch_pairs=self.stitches)
            if (self.self_collision and self.tet_cage is None and len(self.tris) > 0)
            else None
        )
        self.grad_prev, self.prev_dx = np.zeros_like(self.pos), np.zeros_like(self.pos)
        self._tri_dm_inv = self._tri_area = self._base_tri_dm_inv = self._base_tri_area = None
        self._native_hinges = self._native_hinge_rest = self._native_hinge_weight = self._base_native_hinge_weight = None
        self._native_hinge_tris, self._native_hinge_dead = [], np.zeros(0, dtype=bool)
        self._base_rest_lens = self.rest_lens.copy() if hasattr(self, "rest_lens") else np.zeros(0)
        self._base_bend_rest_dist = self.bend_rest_dist.copy() if hasattr(self, "bend_rest_dist") else np.zeros(0)
        self._edge_tris, self._bend_tris = (
            build_edge_and_bend_tri_maps(self.tris, self.edges, self.bends) if self.tet_cage is None else ([], [])
        )
        refresh_tear_masks(self)
        self._last_synced_torn = self.torn_faces.copy()
        self._last_native_pos = self._last_native_vel = None
        self._init_native_session()

    def _init_native_session(self):
        if self.compute_backend == "NUMPY" or len(self.pos) == 0:
            return
        # Route legacy 12-key custom .npz weights cleanly to NumPy fallback so they are never ignored.
        if self.weights is not None and self.weights.get("_schema") != "full_24" and self.optimizer_mode != "ANALYTICAL":
            self.fallback_reason = "legacy_weights_require_numpy"
            return
        info = native_backend_info()
        if not info.get("available"):
            self.fallback_reason = "native_library_unavailable"
            return
        z0i2, z0i3, z0i4 = np.zeros((0, 2), np.int32), np.zeros((0, 3), np.int32), np.zeros((0, 4), np.int32)
        z0f, z0f4, z0f9 = np.zeros(0, np.float32), np.zeros((0, 4), np.float32), np.zeros((0, 9), np.float32)
        if self.tet_cage is not None:
            te = {(min(int(u), int(v)), max(int(u), int(v))) for t0, t1, t2, t3 in self.tets
                  for u, v in ((t0, t1), (t0, t2), (t0, t3), (t1, t2), (t1, t3), (t2, t3))}
            row_ptr, nbrs = build_csr_graph(len(self.pos), sorted(te))
            args = (z0i3, z0f4, z0f, z0i4, z0f, z0f, z0i2, z0f, self.stitches, self.tets, self.dm_inv.reshape(-1, 9), self.tet_vols)
        else:
            row_ptr, nbrs = build_csr_graph(len(self.pos), self.edges)
            tri_dm, tri_area = compute_triangle_rest_data(self.rest_pos, self.tris)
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
            args = (self.tris, tri_dm, tri_area, hinges, h_rest, h_wt, self.edges, self.rest_lens, self.stitches, z0i4, z0f9, z0f)
        try:
            w24 = self.weights if (self.weights and self.weights.get("_schema") == "full_24") else None
            self.native = NativeDeformableSession(
                self.pos, self.mass, self.pin_mask, self.pin_targets, self.stiff_scale, self.bend_scale,
                *args, row_ptr, nbrs, weights=w24, backend=self.compute_backend,
            )
            self._last_native_pos = self.pos.copy()
            self._last_native_vel = self.vel.copy()
            self.active_backend = info.get("recommended_backend", "CPU") if self.compute_backend == "AUTO" else self.compute_backend
            self.device_name = info.get("device_name", self.active_backend)
        except RuntimeError as err:
            self.native = None
            self.fallback_reason = "native_init_failed: %s" % err

    def apply_rest_scale(self, scale_factor):
        """Scale rest cloth metrics (for elastic shrinkage) on both NumPy and native GPU/CPU."""
        scale_rest_state(self, scale_factor)

    def set_collider_mesh(self, verts, tris):
        """Upload static or moving collider triangle mesh into the native GPU/CPU BVH."""
        if self.native is not None:
            self.native.set_colliders(verts, tris)

    def close(self):
        if self.native is not None:
            self.native.close()
            self.native = None

    def current_surface_positions(self):
        if self.tet_cage is not None:
            return eval_tet_skinning(self.pos, self.tets, self.tet_cage["skin_tet"], self.tet_cage["skin_bary"])
        return self.pos.copy()

    def _compute_gradient(self, x, x_tilde, dt):
        inv_dt2 = 1.0 / max(dt * dt, 1e-8)
        grad = (self.mass[:, None] * inv_dt2) * (x - x_tilde)
        diag_h = self.mass * inv_dt2 + 1e-4

        if self.tet_cage is not None:
            # 3D Stable Neo-Hookean tetrahedral volumetric elasticity.
            p0, p1, p2, p3 = x[self.tets[:, 0]], x[self.tets[:, 1]], x[self.tets[:, 2]], x[self.tets[:, 3]]
            ds = np.stack([p1 - p0, p2 - p0, p3 - p0], axis=-1)
            F = ds @ self.dm_inv  # (T, 3, 3)
            J = np.linalg.det(F)
            # Cofactor matrix of F (adjugate transpose).
            cof = np.empty_like(F)
            cof[:, :, 0] = np.cross(F[:, :, 1], F[:, :, 2])
            cof[:, :, 1] = np.cross(F[:, :, 2], F[:, :, 0])
            cof[:, :, 2] = np.cross(F[:, :, 0], F[:, :, 1])
            alpha_nh = 1.0 + self.mu / max(self.lam, 1e-6)
            P = self.mu * F + (self.lam * (J - alpha_nh))[:, None, None] * cof
            H = (self.tet_vols[:, None, None] * (P @ np.swapaxes(self.dm_inv, 1, 2)))  # (T, 3, 3)
            g1, g2, g3 = H[:, :, 0], H[:, :, 1], H[:, :, 2]
            g0 = -(g1 + g2 + g3)
            for col, gcol in enumerate((g0, g1, g2, g3)):
                np.add.at(grad, self.tets[:, col], gcol)
            k_eff = (self.mu + self.lam) * self.tet_vols / np.maximum(np.cbrt(self.tet_vols) ** 2, 1e-5)
            for col in range(4):
                np.add.at(diag_h, self.tets[:, col], k_eff)
        else:
            # 2D cloth stretch, bending, stitch, and wind forces.
            if len(self.edges):
                a, b = self.edges[:, 0], self.edges[:, 1]
                d = x[b] - x[a]
                dist = np.linalg.norm(d, axis=1)
                ok = (dist > 1e-7) & (~self._edge_dead)
                if np.any(ok):
                    va, vb = a[ok], b[ok]
                    ks = self.cloth_k * 0.5 * (self.stiff_scale[va] + self.stiff_scale[vb])
                    f_mag = ks * (dist[ok] - self.rest_lens[ok]) / dist[ok]
                    g_e = d[ok] * f_mag[:, None]
                    np.add.at(grad, va, -g_e)
                    np.add.at(grad, vb, g_e)
                    np.add.at(diag_h, va, ks)
                    np.add.at(diag_h, vb, ks)
            if len(self.bends):
                a, b = self.bends[:, 2], self.bends[:, 3]
                d = x[b] - x[a]
                dist = np.linalg.norm(d, axis=1)
                ok = (dist > 1e-7) & (~self._bend_dead)
                if np.any(ok):
                    va, vb = a[ok], b[ok]
                    kb = self.bend_k * 0.5 * (self.bend_scale[va] + self.bend_scale[vb])
                    g_b = d[ok] * (kb * (dist[ok] - self.bend_rest_dist[ok]) / dist[ok])[:, None]
                    np.add.at(grad, va, -g_b)
                    np.add.at(grad, vb, g_b)
                    np.add.at(diag_h, va, kb)
                    np.add.at(diag_h, vb, kb)
            if len(self.stitches):
                a, b = self.stitches[:, 0], self.stitches[:, 1]
                d = x[b] - x[a]
                g_s = d * self.stitch_k
                np.add.at(grad, a, -g_s)
                np.add.at(grad, b, g_s)
                np.add.at(diag_h, a, self.stitch_k)
                np.add.at(diag_h, b, self.stitch_k)
            if np.any(self.wind_vec != 0.0) and len(self.tris):
                live_t = self.tris[~self.torn_faces]
                if len(live_t):
                    fn = np.cross(x[live_t[:, 1]] - x[live_t[:, 0]], x[live_t[:, 2]] - x[live_t[:, 0]])
                    area = 0.5 * np.linalg.norm(fn, axis=1, keepdims=True)
                    nrm = fn / np.maximum(2.0 * area, 1e-8)
                    f_w = -(area * np.einsum("ij,j->i", nrm, self.wind_vec)[:, None] * nrm) / 3.0
                    for col in range(3):
                        np.add.at(grad, live_t[:, col], f_w)

        if self.soft_attach and np.any(self.pin_mask):
            grad[self.pin_mask] += self.attach_k * (x[self.pin_mask] - self.pin_targets[self.pin_mask])
            diag_h[self.pin_mask] += self.attach_k
        return grad, diag_h

    def step_frame(self, dt=1.0 / 24.0, *, substeps=4, iterations=6, body_query=None,
                   init_mode="ADAPTIVE", has_floor=True, floor_z=0.0):
        """Advance one timeline frame with interleaved DAT collision truncation, plasticity & tearing."""
        sub_dt = float(dt) / max(1, int(substeps))
        free_mask = np.ones(len(self.pos), dtype=bool) if self.soft_attach else (~self.pin_mask)
        total_dat, step_ms = 0, 0.0
        used_backend = "NUMPY"
        initial_over = initial_overstretch(self)
        use_native = (self.native is not None) and (body_query is None)
        max_ls = math.log(max(1e-4, 0.5 * self.dat_gamma * max(self.body_thickness * 2.5, 0.007)))
        if len(self.torn_faces) and not np.array_equal(self.torn_faces, self._last_synced_torn):
            refresh_tear_masks(self)
            if self.native is not None:
                self.native.update_rest_state(
                    hinge_weight=self._native_hinge_weight,
                    torn_faces=self.torn_faces.astype(np.uint8),
                )
            self._last_synced_torn = self.torn_faces.copy()

        if use_native:
            if (self._last_native_pos is None or not np.array_equal(self.pos, self._last_native_pos)
                    or self._last_native_vel is None or not np.array_equal(self.vel, self._last_native_vel)):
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
                floor_z=float(floor_z), max_log_scale=max_ls,
            )
            self.vel = self.native.get_velocities()
            self._last_native_pos = self.pos.copy()
            self._last_native_vel = self.vel.copy()
            total_dat = nst["dat_truncations"]
            step_ms = nst["step_ms"]
            used_backend = nst["backend"]
            self.active_backend = used_backend
            self.log_scale = np.asarray(nst["log_scale"], dtype=np.float64)
        else:
            for _ in range(max(1, int(substeps))):
                pos_prev = self.pos.copy()
                mode_u = str(init_mode or "ADAPTIVE").upper()
                x, x_tilde = cloth_prediction(
                    pos_prev, self.vel, self._prev_vz, self.gravity, self.air_damping, sub_dt, mode_u, self.role,
                )
                if self.role == "CLOTH" and mode_u == "ADAPTIVE" and self.weights is not None and self.optimizer_mode != "ANALYTICAL":
                    x[:, 2] = .5 * (x[:, 2] + x_tilde[:, 2])
                self._prev_vz[:] = self.vel[:, 2]
                contact = body_query(pos_prev) if body_query and self.role == "CLOTH" and self.enable_dat else None
                if not self.soft_attach and np.any(self.pin_mask):
                    x_tilde[self.pin_mask] = self.pin_targets[self.pin_mask]
                    x[self.pin_mask] = self.pin_targets[self.pin_mask]

                vt_pairs, ee_pairs = (), ()
                if self.st_knn is not None and not (len(self.torn_faces) and np.all(self.torn_faces)):
                    st_res = self.st_knn.detect(x, query_radius=self.body_thickness * 2.5)
                    vt_pairs, ee_pairs = st_res["vt_pairs"], st_res["ee_pairs"]
                    if len(self.torn_faces) and np.any(self.torn_faces):
                        vt_pairs = [p for p in vt_pairs if not self.torn_faces[p[1]]]
                        dead_e = {(min(int(a), int(b)), max(int(a), int(b))) for (a, b), d in zip(self.edges, self._edge_dead) if d}
                        if dead_e:
                            sk_e = self.st_knn.edges
                            ee_pairs = [
                                p for p in ee_pairs
                                if (min(int(sk_e[p[0], 0]), int(sk_e[p[0], 1])), max(int(sk_e[p[0], 0]), int(sk_e[p[0], 1]))) not in dead_e
                                and (min(int(sk_e[p[1], 0]), int(sk_e[p[1], 1])), max(int(sk_e[p[1], 0]), int(sk_e[p[1], 1]))) not in dead_e
                            ]

                for _it in range(max(2, int(iterations))):
                    grad, diag_h = self._compute_gradient(x, x_tilde, sub_dt)
                    if contact is not None:
                        add_body_friction(grad, diag_h, x, pos_prev, contact, self.body_thickness, self.body_friction)
                    if self.weights is not None and self.optimizer_mode != "ANALYTICAL":
                        dx, self.log_scale = neural_step_forward(
                            grad, self.grad_prev, self.prev_dx, self.log_scale,
                            self.adj_src, self.adj_dst, self.weights,
                            pinned_mask=None if self.soft_attach else self.pin_mask,
                            max_log_scale=max_ls,
                        )
                        dx = limit_learned_step(dx, grad, diag_h) if self.role == "CLOTH" else np.clip(dx, -.05, .05)
                    else:
                        dx = -0.65 * (grad / np.maximum(diag_h[:, None], 1e-4))
                        dx = np.clip(dx, -0.04, 0.04)
                    x_cand = x.copy()
                    x_cand[free_mask] += dx[free_mask]
                    if self.enable_dat:
                        x_next, n_tr = apply_dat_truncation(
                            x, x_cand, free_mask, body_query=body_query, body_thickness=self.body_thickness,
                            vt_pairs=vt_pairs, ee_pairs=ee_pairs, faces=self.tris,
                            edges=self.st_knn.edges if self.st_knn is not None else self.edges,
                            self_thickness=self.body_thickness * 0.85, gamma=self.dat_gamma,
                        )
                        total_dat += n_tr
                    else:
                        x_next = x_cand
                    if has_floor:
                        floor_hit = (x_next[:, 2] < float(floor_z)) & free_mask
                        if np.any(floor_hit):
                            x_next[floor_hit, 2] = float(floor_z)
                    self.prev_dx = x_next - x
                    self.grad_prev = grad
                    x = x_next

                self.vel[free_mask] = (x[free_mask] - pos_prev[free_mask]) / max(sub_dt, 1e-6)
                speeds = np.linalg.norm(self.vel, axis=1)
                fast = speeds > 6.0
                if np.any(fast):
                    self.vel[fast] *= (6.0 / speeds[fast])[:, None]
                self.pos = x

        new_tears, max_stretch = update_plasticity_and_tearing(self, initial_over)
        return {
            "dat_truncations": int(total_dat),
            "torn_faces": int(np.sum(self.torn_faces)),
            "new_tears": int(new_tears),
            "max_stretch_ratio": round(max_stretch, 4),
            "tet_count": int(len(self.tets)) if self.tet_cage is not None else 0,
            "compute_backend": used_backend,
            "device_name": self.device_name if used_backend != "NUMPY" else "NumPy CPU",
            "step_ms": round(float(step_ms), 3),
        }
