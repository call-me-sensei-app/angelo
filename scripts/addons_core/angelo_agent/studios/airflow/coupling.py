# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two-way coupled Airflow <-> Exact IPC Cloth & Cosserat Hair execution coordinator."""

from pathlib import Path

import numpy as np

from .bridge import AirflowSession
from .cache import AirflowCacheWriter, verify_safe_cache_destination
from .emitters import (
    estimate_airflow_domain,
    extract_closed_mesh_triangles,
    extract_collider_triangles_world,
    resolve_frame_nozzles,
)
from .recipe import compile_physics_recipe, evaluate_recipe_binding
from .spec import resolve_airflow_settings


def compute_cloth_vertex_masses(verts, tris, areal_density_kg_m2=0.22, pinned_mask=None,
                                tri_areal_densities=None):
    """Compute Voronoi/barycentric lumped cloth vertex masses (0 for hard kinematic pinned vertices)."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    masses = np.zeros(len(v), dtype=np.float32)
    if len(t) > 0:
        e1 = v[t[:, 1]] - v[t[:, 0]]
        e2 = v[t[:, 2]] - v[t[:, 0]]
        areas = 0.5 * np.linalg.norm(np.cross(e1, e2), axis=1)
        if tri_areal_densities is not None and len(tri_areal_densities) == len(t):
            rho_t = np.asarray(tri_areal_densities, dtype=np.float64)
        else:
            rho_t = float(areal_density_kg_m2)
        m_tri = (areas * rho_t / 3.0).astype(np.float32)
        np.add.at(masses, t[:, 0], m_tri)
        np.add.at(masses, t[:, 1], m_tri)
        np.add.at(masses, t[:, 2], m_tri)
    masses = np.maximum(masses, 0.0)
    if pinned_mask is not None:
        pm = np.asarray(pinned_mask, dtype=bool).reshape(-1)
        if len(pm) == len(masses):
            masses[pm] = 0.0
    return masses


def compute_solid_or_cloth_vertex_masses(verts, tris, *, fabrics_list=(), fabric_of=None,
                                         solids_list=(), solid_of=None, pinned_mask=None):
    """Compute physical lumped vertex masses across mixed cloth sheets AND volumetric solids."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    n_v, n_t = len(v), len(t)
    masses = np.zeros(n_v, dtype=np.float64)
    if n_t > 0:
        f_of = np.asarray(fabric_of, dtype=np.int32) if (fabric_of is not None and len(fabric_of) == n_t) else np.full(n_t, -1, dtype=np.int32)
        s_of = np.asarray(solid_of, dtype=np.int32) if (solid_of is not None and len(solid_of) == n_t) else np.full(n_t, -1, dtype=np.int32)
        # Sheet / cloth triangles: Voronoi area * areal density.
        sheet_mask = (s_of < 0)
        if np.any(sheet_mask):
            st = t[sheet_mask]
            areas = 0.5 * np.linalg.norm(np.cross(v[st[:, 1]] - v[st[:, 0]], v[st[:, 2]] - v[st[:, 0]]), axis=1)
            rhos = np.array([
                float(fabrics_list[fi]["density"]) if (0 <= fi < len(fabrics_list)) else 0.22
                for fi in f_of[sheet_mask]
            ], dtype=np.float64)
            m_tri = areas * rhos / 3.0
            for col in range(3):
                np.add.at(masses, st[:, col], m_tri)
        # Volumetric solid triangles: centroid-relative signed volume * bulk density distributed by surface area.
        for si in range(len(solids_list or ())):
            smask = (s_of == si)
            if not np.any(smask):
                continue
            st = t[smask]
            rho_v = max(1.0, float(solids_list[si].get("density", 1000.0)))
            s_verts = np.unique(st)
            ctr = np.mean(v[s_verts], axis=0)
            p0, p1, p2 = v[st[:, 0]] - ctr, v[st[:, 1]] - ctr, v[st[:, 2]] - ctr
            vol = abs(float(np.sum(np.einsum("ij,ij->i", p0, np.cross(p1, p2)))) / 6.0)
            areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
            total_a = float(np.sum(areas))
            if vol > 1e-12 and total_a > 1e-12:
                m_tri = (vol * rho_v) * (areas / total_a) / 3.0
            else:
                m_tri = areas * (rho_v * 0.005) / 3.0
            for col in range(3):
                np.add.at(masses, st[:, col], m_tri)
    masses_f32 = np.maximum(masses, 0.0).astype(np.float32)
    if pinned_mask is not None:
        pm = np.asarray(pinned_mask, dtype=bool).reshape(-1)
        if len(pm) == len(masses_f32):
            masses_f32[pm] = 0.0
    return masses_f32


def compute_strand_segments_and_masses(first, pts, diameter_m=7.4e-5, density_kg_m3=1320.0,
                                       diameters_m=None):
    """Build strand segment index pairs [S, 2] and physical lumped masses matching Groomed (roots pinned -> 0)."""
    f = np.asarray(first, dtype=np.int32)
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    d_arr = (
        np.asarray(diameters_m, dtype=np.float64).reshape(-1)
        if (diameters_m is not None and len(diameters_m) == len(p))
        else None
    )
    segs = []
    masses = np.zeros(len(p), dtype=np.float32)
    rho = max(1.0, float(density_kg_m3))
    base_d = max(1e-9, float(diameter_m))
    for hi in range(len(f) - 1):
        a0, a1 = int(f[hi]), int(f[hi + 1])
        for pi in range(a0, a1 - 1):
            segs.append((pi, pi + 1))
            seg_len = float(np.linalg.norm(p[pi + 1] - p[pi]))
            d_seg = 0.5 * (float(d_arr[pi]) + float(d_arr[pi + 1])) if d_arr is not None else base_d
            d_seg = max(1e-9, d_seg)
            cross_area = 0.25 * np.pi * (d_seg * d_seg)
            rho_l = max(1e-18, rho * cross_area)
            half_m = 0.5 * rho_l * seg_len
            if pi > a0:
                masses[pi] += half_m
            masses[pi + 1] += half_m
        if a0 < len(masses):
            masses[a0] = 0.0
    seg_arr = np.asarray(segs, dtype=np.int32).reshape(-1, 2) if segs else np.zeros((0, 2), dtype=np.int32)
    return seg_arr, masses


class CoupledAirflowDriver:
    """Manages an active native AirflowSession alongside Exact IPC cloth or Cosserat hair."""

    def __init__(self, airflow_cfg, *, scene=None, resolver=None, participants=None,
                 points_list=(), colliders=(), fps=24.0, start_frame=1, frames=24, cache_path=None):
        self.cfg = resolve_airflow_settings(airflow_cfg)
        if cache_path:
            verify_safe_cache_destination(Path(cache_path).resolve())
        if self.cfg.get("cache_path"):
            cfg_cp = Path(str(self.cfg["cache_path"])).resolve()
            if not cache_path or cfg_cp != Path(cache_path).resolve():
                verify_safe_cache_destination(cfg_cp)
        self.scene = scene
        self.resolver = resolver
        self.fps = max(1.0, float(fps))
        self.start_frame = int(start_frame)
        self.end_frame = int(start_frame) + max(1, int(frames)) - 1
        self.domain = estimate_airflow_domain(
            points_list=points_list,
            nozzles=self.cfg["nozzles"],
            scene=scene,
            resolver=resolver,
            cell_size_m=self.cfg["cell_size_m"],
            max_cells=self.cfg["max_cells"],
            padding_m=self.cfg["domain_padding_m"],
            domain_bounds=self.cfg["domain_bounds"],
        )
        compiled = compile_physics_recipe(self.cfg, participants=participants)
        self.recipe_digest = compiled["digest"]
        self.bindings = {b["parameter"]: b for b in compiled["recipe"]["bindings"]}
        self.session = AirflowSession(
            nx=self.domain["nx"], ny=self.domain["ny"], nz=self.domain["nz"],
            dx=self.domain["cell_size_m"], domain_min=self.domain["domain_min"],
            air_density=self.cfg["air_density"], ambient_wind=self.cfg["ambient_wind"],
            vorticity=self.cfg["vorticity"], viscosity=self.cfg["viscosity"],
            cloth_permeability=self.cfg["cloth_permeability"],
            cloth_drag_coeff=self.cfg["cloth_drag_coeff"],
            hair_drag_coeff=self.cfg["hair_drag_coeff"],
            hair_sheltering=self.cfg["hair_sheltering"],
            substeps=self.cfg["substeps"], pressure_iters=self.cfg["pressure_iters"],
            use_bfecc=self.cfg["use_bfecc"], two_way=self.cfg["two_way"],
            backend=self.cfg["backend"],
        )
        self._mesh_slots = {}
        self._frozen_xforms = {}
        self._prev_origins = {}
        self._prev_col_tris = None
        self._prev_col_sig = None
        self._pending_commit = None
        self._register_mesh_nozzles()
        self._colliders = list(colliders or ())
        self._cache_writer = None
        if cache_path:
            self._cache_writer = AirflowCacheWriter(
                cache_path,
                nx=self.domain["nx"], ny=self.domain["ny"], nz=self.domain["nz"],
                dx=self.domain["cell_size_m"], domain_min=self.domain["domain_min"],
                recipe_digest=self.recipe_digest, fps=self.fps,
                backend=self.cfg["backend"],
            )
        self.frame_stats = []
        self.last_field = None

    def _register_mesh_nozzles(self):
        from .emitters import _lookup_scene_obj

        slot = 0
        for idx, raw in enumerate(self.cfg["nozzles"]):
            if not isinstance(raw, dict):
                continue
            if str(raw.get("shape") or "").upper() != "MESH":
                continue
            ref_name = raw.get("object")
            ref_obj = _lookup_scene_obj(self.scene, ref_name, resolver=self.resolver)
            if ref_obj is None:
                raise ValueError(f"MESH airflow nozzle {ref_name!r} was not found in scene")
            mesh_info = extract_closed_mesh_triangles(ref_obj, world_space=False)
            if not mesh_info["closed"] or mesh_info["volume_m3"] <= 1e-9:
                raise ValueError(
                    f"MESH airflow nozzle {ref_obj.name!r} must be a closed positive-volume mesh "
                    f"(non_manifold_edges={mesh_info['non_manifold_edges']}, "
                    f"non_contiguous={mesh_info.get('non_contiguous_edges', 0)}, volume={mesh_info['volume_m3']:.6f})"
                )
            key = str(raw.get("id") or ref_name or f"nozzle_{idx}")
            self.session.set_nozzle_mesh(slot, mesh_info["tris"])
            self._mesh_slots[key] = slot
            slot += 1

    def prime_history(self, *, frame, depsgraph=None):
        """Seed initial collider geometry, signature, solid mask & nozzle origins at ``frame`` for exact frame-1 velocity."""
        if self._colliders and self._prev_col_tris is None:
            col_tris = extract_collider_triangles_world(self._colliders, depsgraph=depsgraph)
            col_sig = tuple(
                (getattr(o, "name", ""), len(o.data.vertices), len(o.data.polygons))
                for o in self._colliders if getattr(o, "type", None) == "MESH" and getattr(o, "data", None) is not None
            )
            if len(col_tris) > 0:
                self._prev_col_tris = col_tris
                self._prev_col_sig = col_sig
                self.session.set_solid_mesh(col_tris, vel_xyz=None, wall_thickness_m=self.domain["cell_size_m"] * 0.6)
        if self.cfg["nozzles"] and not self._prev_origins:
            _nozs, origs = resolve_frame_nozzles(
                self.cfg["nozzles"],
                scene=self.scene, resolver=self.resolver, frame=frame, depsgraph=depsgraph,
                prev_origins=None, dt=1.0 / max(1.0, self.fps), mesh_slot_map=self._mesh_slots,
                strength_mult=1.0, frozen_xforms=self._frozen_xforms,
            )
            self._prev_origins = origs

    def snapshot(self):
        self.session.snapshot()

    def restore(self):
        self.session.restore()
        self._pending_commit = None

    def rollback_step(self):
        """Restore native airflow state AND discard pending Python stats/origins/cache frame."""
        self._pending_commit = None
        self.session.restore()

    def commit_step(self):
        """Commit previously staged airflow step stats, emitter origins, collider history & cache frame."""
        pend = self._pending_commit
        self._pending_commit = None
        if pend is None:
            return
        self._prev_origins = pend["next_origins"]
        self._prev_col_tris = pend["col_tris"]
        self._prev_col_sig = pend.get("col_sig")
        self.frame_stats.append(pend["stats"])
        if pend["record_cache"] and self._cache_writer is not None:
            vel, press, solid = self.session.read_field()
            self.last_field = (vel, press, solid)
            self._cache_writer.append_frame(pend["frame"], vel, press, solid, stats=pend["stats"])

    def record_initial_frame(self, frame):
        """Write frame-0 resting/initial field sample into the AGAF cache so start_frame is never missing."""
        if self._cache_writer is None:
            return
        vel, press, solid = self.session.read_field()
        self.last_field = (vel, press, solid)
        self._cache_writer.append_frame(int(frame), vel, press, solid, stats={"initial_frame": True})

    def step_frame(
        self,
        *,
        frame,
        dt,
        sim_time,
        depsgraph=None,
        cloth_pos=None,
        cloth_vel=None,
        cloth_tris=None,
        cloth_vert_mass=None,
        strand_pos=None,
        strand_vel=None,
        strand_segs=None,
        strand_diam_m=None,
        strand_vert_mass=None,
        attributes=None,
        record_cache=True,
        auto_commit=True,
    ):
        col_tris = None
        col_sig = None
        if self._colliders:
            col_tris = extract_collider_triangles_world(self._colliders, depsgraph=depsgraph)
            col_sig = tuple(
                (getattr(o, "name", ""), len(o.data.vertices), len(o.data.polygons))
                for o in self._colliders if getattr(o, "type", None) == "MESH" and getattr(o, "data", None) is not None
            )
            col_vel = None
            if (
                self._prev_col_tris is not None
                and self._prev_col_sig == col_sig
                and len(col_tris) > 0
                and len(col_tris) == len(self._prev_col_tris)
                and float(dt) > 1e-6
            ):
                c_cur = (col_tris[:, 0:3] + col_tris[:, 3:6] + col_tris[:, 6:9]) / 3.0
                c_prv = (self._prev_col_tris[:, 0:3] + self._prev_col_tris[:, 3:6] + self._prev_col_tris[:, 6:9]) / 3.0
                col_vel = np.ascontiguousarray((c_cur - c_prv) / float(dt), dtype=np.float32)
            self.session.set_solid_mesh(col_tris, vel_xyz=col_vel, wall_thickness_m=self.domain["cell_size_m"] * 0.6)

        # Evaluate declarative physics recipe overrides at current frame (bind scene custom props including 3-vectors).
        eff_attrs = dict(attributes or {})
        if self.scene is not None and self.bindings:
            for b in self.bindings.values():
                for aname in b.get("attributes") or ():
                    if aname not in eff_attrs and aname in self.scene:
                        val = self.scene[aname]
                        if isinstance(val, (int, float)):
                            eff_attrs[aname] = float(val)
                        elif hasattr(val, "__len__") and not isinstance(val, (str, bytes)) and len(val) == 3:
                            try:
                                eff_attrs[aname] = [float(val[0]), float(val[1]), float(val[2])]
                            except (TypeError, ValueError):
                                pass
        amb_wind = list(self.cfg["ambient_wind"])
        ev_kw = dict(frame=frame, frame_start=self.start_frame, frame_end=self.end_frame, attributes=eff_attrs)
        if "wind_vec" in self.bindings:
            amb_wind = list(evaluate_recipe_binding(self.bindings["wind_vec"], **ev_kw))
        if "wind_speed" in self.bindings:
            ws = float(evaluate_recipe_binding(self.bindings["wind_speed"], **ev_kw))
            mag = float(np.linalg.norm(amb_wind))
            if mag > 1e-6:
                amb_wind = [c * (ws / mag) for c in amb_wind]
            else:
                amb_wind = [ws, 0.0, 0.0]
        air_dens_ov = float(evaluate_recipe_binding(self.bindings["air_density"], **ev_kw)) if "air_density" in self.bindings else None
        vort_ov = float(evaluate_recipe_binding(self.bindings["vorticity"], **ev_kw)) if "vorticity" in self.bindings else None
        noz_mult = float(evaluate_recipe_binding(self.bindings["nozzle_strength"], **ev_kw)) if "nozzle_strength" in self.bindings else 1.0

        nozzles, next_origins = resolve_frame_nozzles(
            self.cfg["nozzles"],
            scene=self.scene, resolver=self.resolver, frame=frame, depsgraph=depsgraph,
            prev_origins=self._prev_origins, dt=dt, mesh_slot_map=self._mesh_slots,
            strength_mult=noz_mult, frozen_xforms=self._frozen_xforms,
        )

        res = self.session.step_coupled(
            frame_dt=dt, sim_time=sim_time, nozzles=nozzles,
            cloth_pos=cloth_pos, cloth_vel=cloth_vel, cloth_tris=cloth_tris, cloth_vert_mass=cloth_vert_mass,
            strand_pos=strand_pos, strand_vel=strand_vel, strand_segs=strand_segs,
            strand_diam_m=strand_diam_m, strand_vert_mass=strand_vert_mass,
            ambient_wind=amb_wind, air_density_override=air_dens_ov, vorticity_override=vort_ov,
        )
        self._pending_commit = {
            "frame": int(frame),
            "stats": res["stats"],
            "next_origins": next_origins,
            "col_tris": col_tris,
            "col_sig": col_sig,
            "record_cache": bool(record_cache),
        }
        if auto_commit:
            if not res["stats"].get("converged", True):
                self._pending_commit = None
                raise RuntimeError(
                    f"Coupled airflow frame {int(frame)} failed to converge "
                    f"(pressure_residual={res['stats'].get('pressure_residual')})"
                )
            self.commit_step()
        return res

    def finalize_cache(self, *, publish=True):
        if self._cache_writer is None:
            return None
        return self._cache_writer.finalize(publish=publish)

    def summary(self):
        if not self.frame_stats:
            return {"domain": self.domain, "frames_stepped": 0, "recipe_digest": self.recipe_digest}
        max_spd = max(s["max_speed_mps"] for s in self.frame_stats)
        max_div = max(s["max_div"] for s in self.frame_stats)
        max_imb = max(s["impulse_balance_rel"] for s in self.frame_stats)
        return {
            "backend_used": self.frame_stats[-1]["backend_used"],
            "two_way": bool(self.cfg["two_way"]),
            "domain": self.domain,
            "frames_stepped": len(self.frame_stats),
            "peak_air_speed_mps": round(float(max_spd), 4),
            "max_divergence": round(float(max_div), 6),
            "max_impulse_balance_rel": round(float(max_imb), 6),
            "all_converged": all(bool(s["converged"]) for s in self.frame_stats),
            "nozzle_cells_last": int(self.frame_stats[-1]["nozzle_cells"]),
            "coupled_cloth_cells_last": int(self.frame_stats[-1]["coupled_cloth_cells"]),
            "coupled_strand_cells_last": int(self.frame_stats[-1]["coupled_strand_cells"]),
            "recipe_digest": self.recipe_digest,
        }

    def close(self):
        self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
