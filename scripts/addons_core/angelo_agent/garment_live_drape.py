# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live XPBD garment drape with Grab, Smooth and Pin. Enter commits and Esc restores the mesh."""

import math

import bpy
import gpu
import numpy as np
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import canvas_rtl, card_scene, input_policy, ui_tokens as tk, viewport_hud
from .cloth_fabric_library import resolve_fabric_physics
from .cloth_fabric_settings import motion_fabric
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .cloth_st_knn import SpatioTemporalKnnDetector
from .deformable_solver_core import DeformableSimSession
from .deformable_solver_colliders import _extract_evaluated_colliders, _make_evaluated_collider_query, _resolve_sim_target_and_colliders
from .garment_pattern_tools import read_piece_physics
from .ui_text import iface_, n_, rpt_
from .display_text import error_message

HUD_TITLE = n_("Live Drape ({engine}) · {mode} · R:{rad} mm · {sim} · Grav:{grav} · Pins:{pins}")
HUD_HINT = n_("Drag: Grab · Shift+Drag: Smooth · Alt+Drag: Pass-Through · Space: Pause/Resume · P: Pin · G: Grav · F: Floor · S: Strong · K: Rec · [/]: Radius · Enter: Commit · Esc: Cancel")
HUD_ON = n_("On")
HUD_OFF = n_("Off")
HUD_RUNNING = n_("Running")
HUD_PAUSED = n_("Paused")
HUD_MODE_GRAB = n_("Grab")
HUD_MODE_SMOOTH = n_("Smooth")
HUD_MODE_PASS = n_("Pass-Through")


def _extract_cloth_topology(mesh_obj):
    mesh, mw = mesh_obj.data, mesh_obj.matrix_world
    pos = np.array([tuple(mw @ v.co) for v in mesh.vertices], dtype=np.float64)
    edge_set, adj = set(), [set() for _ in range(len(mesh.vertices))]
    for e in mesh.edges:
        a, b = int(e.vertices[0]), int(e.vertices[1])
        if a != b:
            edge_set.add((a, b) if a < b else (b, a))
            adj[a].add(b)
            adj[b].add(a)
    edges = np.array(sorted(edge_set), dtype=np.int32) if edge_set else np.zeros((0, 2), dtype=np.int32)
    rest_lens = np.linalg.norm(pos[edges[:, 1]] - pos[edges[:, 0]], axis=1) if len(edges) else np.zeros(0, dtype=np.float64)
    ef = {}
    for p in mesh.polygons:
        vs = list(p.vertices)
        for k, a in enumerate(vs):
            b = vs[(k + 1) % len(vs)]
            ef.setdefault((a, b) if a < b else (b, a), []).append(vs)
    bp = [(o0[0], o1[0]) for (a, b), fl in ef.items() if len(fl) == 2
          for o0 in ([v for v in fl[0] if v != a and v != b],)
          for o1 in ([v for v in fl[1] if v != a and v != b],) if o0 and o1 and o0[0] != o1[0]]
    bends = np.array(bp, dtype=np.int32) if bp else np.zeros((0, 2), dtype=np.int32)
    bend_rest = np.linalg.norm(pos[bends[:, 1]] - pos[bends[:, 0]], axis=1) if len(bends) else np.zeros(0, dtype=np.float64)
    return pos, edges, rest_lens, bends, bend_rest, [sorted(s) for s in adj]


def _xpbd_project(pos, pairs, rest, pin_mask, factor):
    if not len(pairs):
        return
    a, b = pairs[:, 0], pairs[:, 1]
    diff = pos[b] - pos[a]
    cur_len = np.linalg.norm(diff, axis=1)
    if not np.any(valid := cur_len > 1e-7):
        return
    va, vb = a[valid], b[valid]
    corr = diff[valid] * (((cur_len[valid] - rest[valid]) / cur_len[valid]) * factor)[:, None]
    wa, wb = (~pin_mask[va]).astype(np.float64)[:, None], (~pin_mask[vb]).astype(np.float64)[:, None]
    wsum = np.maximum(wa + wb, 1.0)
    np.add.at(pos, va, corr * (2.0 * wa / wsum))
    np.add.at(pos, vb, -corr * (2.0 * wb / wsum))


class LiveDrapeSession:
    """Stateful real-time XPBD cloth solver supporting interactive Grab, Smooth brush, and Pins."""

    def __init__(self, garment_obj, body_obj=None, *, obstacles=(), depsgraph=None, fabric_preset=None, clearance_mm=None):
        fabric_preset, overrides = motion_fabric(garment_obj, fabric_preset)
        self.garment, self.body, self.fabric_preset = garment_obj, body_obj, fabric_preset
        self.phys, self.piece_cfg = resolve_fabric_physics(fabric_preset, overrides=overrides), read_piece_physics(garment_obj)
        self.pos, self.edges, self.rest_lens, self.bends, self.bend_rest, self.adj = _extract_cloth_topology(garment_obj)
        self.initial_pos, self.prev_pos, self.vel = self.pos.copy(), self.pos.copy(), np.zeros_like(self.pos)
        self.pinned, self.gravity_on, self.floor_on, self.recording, self.recorded_frames = set(), True, True, False, 0
        self.strengthen_on, self.frozen = self.piece_cfg["strengthen_factor"] > 1.05, (self.piece_cfg["piece_state"] == "FROZEN")
        self.elastic_shrink = float(self.piece_cfg["elastic_shrink"])
        self.interlining_bend_mult = float(self.piece_cfg.get("bend_mult", 1.0)) if isinstance(self.piece_cfg, dict) else 1.0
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
        clearance_mm = overrides.get("clearance_mm", 3.5) if clearance_mm is None else clearance_mm
        self.clearance_m = max(0.0005, float(clearance_mm) * 0.001)
        surfaces = ([body_obj] if body_obj is not None else []) + list(obstacles)
        check_readable_meshes(surfaces)
        cv, ct = _extract_evaluated_colliders(surfaces, depsgraph)
        self.body_query, self.mw_inv = _make_evaluated_collider_query(cv, ct), garment_obj.matrix_world.inverted()
        self._mw_inv_np = np.asarray(self.mw_inv, dtype=np.float64)
        tris = [(p.vertices[0], p.vertices[k], p.vertices[k + 1]) for p in garment_obj.data.polygons for k in range(1, len(p.vertices) - 1)]
        self.tris = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if tris else np.zeros((0, 3), dtype=np.int32)
        self.st_knn = SpatioTemporalKnnDetector(self.pos, self.tris, query_radius=max(0.006, self.clearance_m * 2.0), hash_stride=2) if len(self.tris) else None
        self.pass_through, self._gpu_sim, self.engine_label = False, None, "NumPy"
        self._native_dirty, self._applied_shrink, self._created_basis, self._recorded_sk_names = False, 1.0, False, []
        sks_init = garment_obj.data.shape_keys
        self._initial_active_sk_index = int(getattr(garment_obj, "active_shape_key_index", 0))
        self._initial_sk_values = {kb.name: float(kb.value) for kb in sks_init.key_blocks} if sks_init is not None else {}
        self._initial_basis_co = None
        if sks_init is not None and len(sks_init.key_blocks) > 0:
            self._initial_basis_co = np.empty(len(garment_obj.data.vertices) * 3, dtype=np.float32)
            sks_init.key_blocks[0].data.foreach_get("co", self._initial_basis_co)
        if len(self.tris) > 0:
            sim = DeformableSimSession(
                self.pos, self.tris, self.edges, loose_stitch_edges=self.button_pairs, fabric_preset=fabric_preset, fabric_overrides=overrides,
                body_thickness_mm=clearance_mm, air_damping=overrides.get("damping", 0.12), self_collision=True, enable_dat=True, compute_backend="AUTO", optimizer_mode="AUTO")
            if sim.native is not None:
                if cv is not None:
                    sim.set_collider_mesh(cv, ct)
                if abs(self.elastic_shrink - 1.0) > 1e-6:
                    sim.apply_rest_scale(self.elastic_shrink)
                    self._applied_shrink = self.elastic_shrink
                self._gpu_sim = sim
                self.engine_label = f"{sim.active_backend} · {sim.device_name}" if sim.active_backend == "METAL" else sim.active_backend

    def close(self):
        if self._gpu_sim is not None:
            self._gpu_sim.close()
            self._gpu_sim = None

    def record_frame_shape_key(self):
        """Record current draped vertex positions as a timeline Shape Key for scrubbing & Fix This Frame."""
        if self.garment.data.shape_keys is None:
            self.garment.shape_key_add(name="Basis", from_mix=False)
            self._created_basis = True
        self.recorded_frames += 1
        existing, idx = set(self.garment.data.shape_keys.key_blocks.keys()), self.recorded_frames
        while (name := f"LiveDrape_F{idx:04d}") in existing:
            idx += 1
        sk = self.garment.shape_key_add(name=name, from_mix=False)
        sk.data.foreach_set("co", (self.pos @ self._mw_inv_np[:3, :3].T + self._mw_inv_np[:3, 3]).astype(np.float32).ravel())
        sk.value = 0.0
        self._recorded_sk_names.append(sk.name)
        return sk.name

    def toggle_pin(self, vert_index):
        idx = int(vert_index)
        if not (0 <= idx < len(self.pos)):
            return False
        if idx in self.pinned:
            self.pinned.remove(idx)
            return False
        self.pinned.add(idx)
        self.vel[idx] = 0.0
        return True

    def nearest_vertex(self, world_pt, max_dist=0.15):
        dists = np.linalg.norm(self.pos - np.array([world_pt.x, world_pt.y, world_pt.z], dtype=np.float64), axis=1)
        idx = int(np.argmin(dists))
        return idx if float(dists[idx]) <= float(max_dist) else -1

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
            if len(hit_ids := np.where((dists < float(smooth_radius_m)) & free_mask)[0]) > 0:
                new_p = self.pos.copy()
                for idx in hit_ids:
                    if self.adj[idx]:
                        w = float(smooth_strength) * 0.5 * (1.0 + math.cos(math.pi * float(dists[idx]) / max(float(smooth_radius_m), 1e-4)))
                        new_p[idx] = self.pos[idx] * (1.0 - w) + np.mean(self.pos[self.adj[idx]], axis=0) * w
                self.pos[hit_ids], modified = new_p[hit_ids], True
        return modified

    def step(self, dt=1.0 / 60.0, *, substeps=3, grab_center=None, grab_delta=None,
             grab_radius_m=0.06, smooth_center=None, smooth_radius_m=0.08, smooth_strength=0.35):
        """Advance cloth physics with optional live Grab pull, Smooth brush, and body collision."""
        if self.frozen or len(self.pos) == 0:
            return
        sub_dt = float(dt) / max(1, int(substeps))
        damping = max(0.05, min(0.92, float(self.phys["damping"])))
        str_mult = max(5.0 if self.strengthen_on else 1.0, float(self.piece_cfg["strengthen_factor"]) if self.strengthen_on else 1.0)
        stretch_k = min(0.98, float(self.phys["stiffness"]) * (1.0 + 0.15 * math.log10(str_mult)))
        bend_k = min(0.96, float(self.phys["bend_stiffness"]) * self.interlining_bend_mult * (1.0 + 0.35 * math.log10(str_mult)))
        eff_rest = self.rest_lens * self.elastic_shrink
        pin_mask = np.zeros(len(self.pos), dtype=bool)
        if self.pinned:
            pin_mask[list(self.pinned)] = True
        free_mask = ~pin_mask
        if self._gpu_sim is not None and not self.pass_through:
            brush_hit = self._apply_brushes(free_mask, grab_center, grab_delta, grab_radius_m, smooth_center, smooth_radius_m, smooth_strength)
            if abs(self.elastic_shrink - self._applied_shrink) > 1e-6:
                self._gpu_sim.apply_rest_scale(self.elastic_shrink)
                self._applied_shrink = self.elastic_shrink
            self._gpu_sim.native.set_pins(pin_mask, self.pos)
            if brush_hit or self._native_dirty:
                self._gpu_sim.pos[:], self._gpu_sim.vel[:] = self.pos, self.vel
                self._gpu_sim.native.set_positions(self.pos, self.vel)
                self._gpu_sim._last_native_pos, self._native_dirty = self.pos.copy(), False
            self._gpu_sim.gravity = np.array([0.0, 0.0, -9.81 if self.gravity_on else 0.0])
            self._gpu_sim.cloth_k = 120.0 * float(self.phys["stiffness"]) * str_mult
            self._gpu_sim.bend_k = 18.0 * float(self.phys["bend_stiffness"]) * self.interlining_bend_mult * str_mult
            self._gpu_sim.step_frame(dt=dt, substeps=max(1, int(substeps)), iterations=5, init_mode="ADAPTIVE",
                                     has_floor=self.floor_on, floor_z=0.002)
            self.pos[:], self.vel[:] = self._gpu_sim.pos, self._gpu_sim.vel
            return
        for _ in range(max(1, int(substeps))):
            self.prev_pos[:] = self.pos
            if self.gravity_on:
                self.vel[free_mask, 2] -= 9.81 * sub_dt
            self.vel *= (1.0 - damping * 0.25)
            self.pos[free_mask] += self.vel[free_mask] * sub_dt
            self._apply_brushes(free_mask, grab_center, grab_delta, grab_radius_m, smooth_center, smooth_radius_m, smooth_strength, div=substeps)
            _xpbd_project(self.pos, self.edges, eff_rest, pin_mask, 0.5 * stretch_k)
            _xpbd_project(self.pos, self.bends, self.bend_rest, pin_mask, 0.35 * bend_k)
            # Button-to-hole fastener pull springs (when fastener row is authored on placket).
            for va, vb in self.button_pairs:
                diff = self.pos[vb] - self.pos[va]
                if (dist := float(np.linalg.norm(diff))) > 0.002:
                    corr = diff * ((dist - 0.002) / dist) * 0.35
                    if free_mask[va]:
                        self.pos[va] += corr
                    if free_mask[vb]:
                        self.pos[vb] -= corr
            # Avatar body BVH collision push-out + optional floor Z >= 0.
            if self.body_query is not None:
                near_pts, near_nrms, _dists = self.body_query(self.pos)
                sd = np.einsum("ij,ij->i", self.pos - near_pts, near_nrms)  # i18n: numpy einsum subscript string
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
        self._native_dirty = True

    def write_to_mesh(self):
        mesh = self.garment.data
        flat = (self.pos @ self._mw_inv_np[:3, :3].T + self._mw_inv_np[:3, 3]).astype(np.float32).ravel()
        mesh.vertices.foreach_set("co", flat)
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
            self._gpu_sim._last_native_pos = self.pos.copy()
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


def _draw_drape_hud(op, context):
    region, s = getattr(context, "region", None), getattr(op, "_session", None)
    if region is None or s is None:
        return
    mlbl = iface_({"PASS": HUD_MODE_PASS, "SMOOTH": HUD_MODE_SMOOTH}.get(getattr(op, "_ui_mode", "GRAB"), HUD_MODE_GRAB))
    title = iface_(HUD_TITLE, engine=s.engine_label, mode=mlbl, rad=int(round(op._radius_m * 1000.0)),
                   sim=iface_(HUD_PAUSED if getattr(op, "_paused", False) else HUD_RUNNING),
                   grav=iface_(HUD_ON if s.gravity_on else HUD_OFF), pins=len(s.pinned))
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(HUD_HINT)), accent_warn=bool(getattr(op, "_paused", False)))
    finally:
        canvas_rtl.end()


def _draw_drape_pins_3d(op):
    if (sess := getattr(op, "_session", None)) is None:
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    prev_depth, prev_blend = gpu.state.depth_test_get(), gpu.state.blend_get()
    try:
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("NONE")
        shader.bind()
        with tk.themed():
            if pts := [tuple(float(v) for v in sess.pos[i]) for i in sess.pinned if 0 <= i < len(sess.pos)]:
                gpu.state.point_size_set(9.0)
                shader.uniform_float("color", tk.AMBER)
                batch_for_shader(shader, "POINTS", {"pos": pts}).draw(shader)
            center = getattr(op, "_grab_anchor", None) if getattr(op, "_dragging", False) else getattr(op, "_hover_pt", None)
            if center is not None:
                c, n = Vector(center), Vector(getattr(op, "_hover_nrm", (0.0, 0.0, 1.0)))
                n = n.normalized() if n.length > 1e-6 else Vector((0.0, 0.0, 1.0))
                ref = Vector((0.0, 0.0, 1.0)) if abs(n.z) < 0.9 else Vector((1.0, 0.0, 0.0))
                u = (ref - n * ref.dot(n)).normalized()
                v, r = n.cross(u).normalized(), float(getattr(op, "_radius_m", 0.07))
                ring = [tuple(c + (u * math.cos(math.tau * k / 32) + v * math.sin(math.tau * k / 32)) * r) for k in range(33)]
                gpu.state.line_width_set(2.0)
                shader.uniform_float("color", {"PASS": tk.AMBER, "SMOOTH": tk.TEAL_HOVER}.get(getattr(op, "_ui_mode", "GRAB"), tk.TEAL))
                batch_for_shader(shader, "LINE_STRIP", {"pos": ring}).draw(shader)
    finally:
        for fn, val in ((gpu.state.line_width_set, 1.0), (gpu.state.point_size_set, 1.0),
                        (gpu.state.depth_test_set, prev_depth), (gpu.state.blend_set, prev_blend)):
            fn(val)


class ANGELO_OT_garment_live_drape(bpy.types.Operator):
    """Interactive live XPBD cloth drape with real-time mouse Grab, Smooth brush, and Pin locking"""
    bl_idname = "angelo.garment_live_drape"
    bl_label = "Live Interactive Cloth Drape"
    bl_description = "Interactively drape, grab, smooth, and pin cloth with live real-time physics"
    bl_options = {"REGISTER", "UNDO"}
    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Body", default="")
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="AUTO", options={"SKIP_SAVE"})
    clearance_mm: bpy.props.FloatProperty(name="Body Clearance (mm)", default=3.5, min=0.5, max=20.0)

    def _cleanup(self, context):
        viewport_hud.clear_status(context)
        if getattr(self, "_timer", None) is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        for attr in ("_h2d", "_h3d"):
            if (h := getattr(self, attr, None)) is not None:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
                setattr(self, attr, None)
        if getattr(self, "_session", None) is not None:
            self._session.close()
        viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        if getattr(self, "_session", None) is not None:
            self._session.restore_initial()
        self._cleanup(context)

    def _ray_hit(self, context, event, depth_ref=None):
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return None, None
        coord = (event.mouse_region_x, event.mouse_region_y)
        if depth_ref is not None:
            return view3d_utils.region_2d_to_location_3d(region, rv3d, coord, Vector(depth_ref)), None
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        mw, mw_inv = self._session.garment.matrix_world, self._session.garment.matrix_world.inverted()
        hit, loc_l, nrm_l, _f = self._session.garment.ray_cast(mw_inv @ origin, (mw_inv.to_3x3() @ direction).normalized())
        return (mw @ Vector(loc_l), (mw.to_3x3() @ Vector(nrm_l)).normalized()) if hit else (None, None)

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Run Live Cloth Drape from a 3D Viewport"))
            return {"CANCELLED"}
        try:
            _, _, layer, garment, surfaces = _resolve_sim_target_and_colliders(context, self.garment_name, body_name=self.body_name)
            check_writable_targets([garment])
            clearance = self.clearance_mm if self.properties.is_property_set("clearance_mm") else None
            self._session = LiveDrapeSession(garment, surfaces[0] if surfaces else None, obstacles=surfaces[1:],
                                             depsgraph=getattr(layer, "depsgraph", None), fabric_preset=self.fabric_preset, clearance_mm=clearance)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self._radius_m, self._dragging, self._drag_mode, self._ui_mode = 0.07, False, "GRAB", "GRAB"
        self._grab_anchor, self._hover_pt, self._hover_nrm, self._paused = None, None, Vector((0.0, 0.0, 1.0)), False
        self._armed = False
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_drape_pins_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(_draw_drape_hud, (self, context), "WINDOW", "POST_PIXEL")
        self._timer = context.window_manager.event_timer_add(1.0 / 30.0, window=context.window)
        viewport_hud.set_status(context, iface_(HUD_HINT))
        context.window_manager.modal_handler_add(self)
        viewport_hud.tag_3d_redraw(context)
        return {"RUNNING_MODAL"}

    def _ui_mode_for(self, event, fallback=None):
        return "PASS" if event.alt else (fallback if fallback is not None else ("SMOOTH" if event.shift else "GRAB"))

    def modal(self, context, event):
        if event.type == "TIMER":
            if not self._paused:
                self._session.step(substeps=2)
                self._session.write_to_mesh()
                if self._session.recording and self._session.recorded_frames < 120:
                    self._session.record_frame_shape_key()
            if context.area:
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        if event.type in viewport_hud.NAV_EVENTS or input_policy.overlay_passes(event, context.window_manager):
            if event.type == "WINDOW_DEACTIVATE" and self._dragging:
                self._dragging, self._session.pass_through, self._grab_anchor = False, False, None
            return {"PASS_THROUGH"}
        if context.area:
            context.area.tag_redraw()
        if event.type == "ESC" and event.value == "PRESS":
            self.cancel(context)
            return {"CANCELLED"}
        if event.type in {"LEFTMOUSE", "MOUSEMOVE"}:
            self._armed = True
        if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            if not getattr(self, "_armed", False):
                return {"RUNNING_MODAL"}
            self._session.write_to_mesh()
            self._cleanup(context)
            self.report({"INFO"}, rpt_("Committed live cloth drape on '{name}'", name=self._session.garment.name))
            return {"FINISHED"}
        if event.value == "PRESS":
            t, s = event.type, self._session
            if t == "SPACE":
                self._paused = not self._paused
                return {"RUNNING_MODAL"}
            if t in {"G", "F", "K", "S"}:
                attr = {"G": "gravity_on", "F": "floor_on", "K": "recording", "S": "strengthen_on"}[t]
                setattr(s, attr, not getattr(s, attr))
                return {"RUNNING_MODAL"}
            if t in {"LEFT_BRACKET", "RIGHT_BRACKET"}:
                self._radius_m = max(0.02, self._radius_m - 0.015) if t == "LEFT_BRACKET" else min(0.25, self._radius_m + 0.015)
                return {"RUNNING_MODAL"}
            if t == "P":
                hit, _n = self._ray_hit(context, event)
                if hit is not None and (idx := s.nearest_vertex(hit, max_dist=self._radius_m)) >= 0:
                    s.toggle_pin(idx)
                return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            hit, nrm = self._ray_hit(context, event)
            if hit is not None:
                self._dragging, self._drag_mode = True, ("SMOOTH" if event.shift else "GRAB")
                self._session.pass_through, self._ui_mode = bool(event.alt), self._ui_mode_for(event, self._drag_mode)
                self._grab_anchor, self._hover_nrm = (float(hit.x), float(hit.y), float(hit.z)), (nrm if nrm is not None else self._hover_nrm)
                return {"RUNNING_MODAL"}
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE" and self._dragging:
            self._dragging, self._session.pass_through, self._grab_anchor = False, False, None
            self._ui_mode = self._ui_mode_for(event)
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            self._ui_mode = self._ui_mode_for(event)
            if self._dragging and self._grab_anchor is not None:
                if (cur := self._ray_hit(context, event, depth_ref=self._grab_anchor)[0]) is not None:
                    cur_t = (float(cur.x), float(cur.y), float(cur.z))
                    if self._drag_mode == "SMOOTH":
                        self._session.step(substeps=2, smooth_center=cur_t, smooth_radius_m=self._radius_m)
                    else:
                        delta = tuple(cur_t[i] - self._grab_anchor[i] for i in range(3))
                        self._session.step(substeps=2, grab_center=self._grab_anchor, grab_delta=delta, grab_radius_m=self._radius_m)
                        self._grab_anchor = cur_t
                    self._session.write_to_mesh()
                return {"RUNNING_MODAL"}
            hit, nrm = self._ray_hit(context, event)
            self._hover_pt = (float(hit.x), float(hit.y), float(hit.z)) if hit is not None else None
            self._hover_nrm = nrm if nrm is not None else self._hover_nrm
        return {"PASS_THROUGH"}
