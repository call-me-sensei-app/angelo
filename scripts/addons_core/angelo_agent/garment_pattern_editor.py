# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python state, undo/redo, seam-safe editing & snapping for Angelo's 2D Pattern CAD Editor (``NO_NUMPY_OK``)."""

import copy
import math
import time

from .cloth_fabric_kes import DIRECTIONAL_BOUNDS, FABRIC_BEHAVIORS, resolve_directional_fabric
from .cloth_fabric_library import FABRIC_PRESETS
from .garment_pattern_editor_layout import (  # noqa: F401
    DEFAULT_SILHOUETTE_MM,
    FABRIC_PARAMS,
    OVERLAY_KEYS,
    OVERLAY_LABELS,
    SEAM_PALETTE,
    SNAP_KEYS,
    SNAP_LABELS,
    SNAP_TOOLTIPS,
    TEMPLATE_LABELS,
    TOOL_HINTS,
    TOOL_LABELS,
    TOOLS,
    auto_canvas_positions as _auto_canvas_positions,
    clamp as _clamp,
    dist_pt_seg as _dist_pt_seg,
    editor_layout,
    in_rect,
    point_in_poly as _point_in_poly,
    remap_seams_on_delete as _remap_seams_on_delete,
    remap_seams_on_insert as _remap_seams_on_insert,
    seam_edge_polyline_indices,
    snap_point_2d,
)
from .garment_pattern_graph_spec import SEAM_KINDS
from .garment_pattern_templates import PATTERN_TEMPLATES, build_template_graph, edge_length_mm, polygon_area_cm2


class PatternEditorState:
    """Host-testable pure-Python state for Angelo's interactive split-pane 2D Pattern CAD Editor."""

    def __init__(self, graph=None, panel_fabrics=None, template="PULLOVER_HOODIE", silhouette_mm=None, snapshots=(), body_frame=None):
        self._body_frame = body_frame
        self.template_idx = PATTERN_TEMPLATES.index(template) if template in PATTERN_TEMPLATES else 0
        self.graph = copy.deepcopy(graph) if graph else build_template_graph(PATTERN_TEMPLATES[self.template_idx], body_frame=body_frame)
        _auto_canvas_positions(self.graph.get("panels") or [])
        self.panel_fabrics = {}
        self._init_fabrics(panel_fabrics or {})
        self.silhouette_mm = list(silhouette_mm) if silhouette_mm else list(DEFAULT_SILHOUETTE_MM)

        self.tool = "SELECT"
        self.snap_flags = {k: True for k in SNAP_KEYS}
        self.grid_mm = 10.0
        self.overlays = {k: True for k in OVERLAY_KEYS}
        self.active_panel_idx = 0
        self.selected_vert = self.selected_edge = self.hover_vert = self.hover_edge = self.sew_first = None
        self.selected_seam_idx = -1
        self.dragging = None
        self.drag_origin_px = (0.0, 0.0)
        self.drag_moved = False
        self.drag_last_mm = (0.0, 0.0)
        self.scrub_param = None
        self.scrub_start_val = 0.0
        self.cursor_mm = None
        self.snap_target_mm = None
        self.hover_tooltip = ""
        self.draft_pts_mm = []
        self.pan_mm = [0.0, 0.0]
        self.zoom = 0.28
        self.sim_running = False
        self.thicken_collision_only = True
        self.dirty_mesh = self.dirty_fabric = self.dirty_layout = False
        self.snapshots = list(snapshots or ())
        self.grab_max_force_n = 2.0
        self.grab_active = False
        self.grab_point = self.grab_target = None
        self.grab_force_n = 0.0
        self.grab_saturated = False
        self.sim_stats = {"backend": "CPU", "fps": 0.0, "verts": 0, "step_ms": 0.0, "stitches": 0, "p95_stretch": 1.0, "crossings": -1}
        self.notice = ""
        self.notice_until = 0.0
        self.template_confirm_until = 0.0
        self._undo_stack = []
        self._redo_stack = []

    def set_notice(self, text, duration_s=3.5):
        self.notice = str(text or "")
        self.notice_until = (time.monotonic() + float(duration_s)) if self.notice else 0.0

    def active_notice(self):
        if self.notice and (self.notice_until <= 0.0 or time.monotonic() <= self.notice_until):
            return self.notice
        if self.notice and time.monotonic() > self.notice_until:
            self.notice = ""
        return ""

    def push_undo(self):
        self._undo_stack.append((copy.deepcopy(self.graph), copy.deepcopy(self.panel_fabrics), int(self.active_panel_idx)))
        if len(self._undo_stack) > 32:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self):
        if not self._undo_stack:
            return False
        self._redo_stack.append((copy.deepcopy(self.graph), copy.deepcopy(self.panel_fabrics), int(self.active_panel_idx)))
        self.graph, self.panel_fabrics, self.active_panel_idx = self._undo_stack.pop()
        self.selected_vert = self.sew_first = None
        self.selected_seam_idx = min(self.selected_seam_idx, len(self.seams()) - 1)
        self.dirty_mesh = self.dirty_fabric = True
        return True

    def redo(self):
        if not self._redo_stack:
            return False
        self._undo_stack.append((copy.deepcopy(self.graph), copy.deepcopy(self.panel_fabrics), int(self.active_panel_idx)))
        self.graph, self.panel_fabrics, self.active_panel_idx = self._redo_stack.pop()
        self.selected_vert = self.sew_first = None
        self.selected_seam_idx = min(self.selected_seam_idx, len(self.seams()) - 1)
        self.dirty_mesh = self.dirty_fabric = True
        return True

    def _init_fabrics(self, existing):
        for p in self.graph.get("panels") or []:
            pid = str(p["id"])
            src = existing.get(pid) or {}
            preset = src.get("fabric_preset") or p.get("fabric_preset") or "COTTON_JERSEY"
            beh = src.get("behavior") or p.get("behavior") or "NON_LINEAR"
            ov = dict(src)
            for k in ("color", "puckering", "elastic_shrink"):
                if k not in ov and p.get(k) is not None:
                    ov[k] = p[k]
            self.panel_fabrics[pid] = resolve_directional_fabric(preset, behavior=beh, overrides=ov)

    def reload_from_graph(self, graph, panel_fabrics=None, snapshots=None):
        self.graph = copy.deepcopy(graph)
        _auto_canvas_positions(self.graph.get("panels") or [])
        self.panel_fabrics.clear()
        self._init_fabrics(panel_fabrics or {})
        if snapshots is not None:
            self.snapshots = list(snapshots)
        self.active_panel_idx = min(self.active_panel_idx, max(0, len(self.panels()) - 1))
        self.selected_vert = self.sew_first = None
        self.selected_seam_idx = -1
        self.dirty_mesh = self.dirty_fabric = self.dirty_layout = False

    def panels(self):
        return self.graph.get("panels") or []

    def seams(self):
        return self.graph.get("seams") or []

    def active_panel(self):
        ps = self.panels()
        if not ps:
            return None
        self.active_panel_idx = self.active_panel_idx % len(ps)
        return ps[self.active_panel_idx]

    def active_fabric(self):
        p = self.active_panel()
        if p is None:
            return resolve_directional_fabric("COTTON_JERSEY", behavior="NON_LINEAR")
        pid = str(p["id"])
        if pid not in self.panel_fabrics:
            self.panel_fabrics[pid] = resolve_directional_fabric(p.get("fabric_preset") or "COTTON_JERSEY")
        return self.panel_fabrics[pid]

    def panel_world_outline_mm(self, panel_idx):
        p = self.panels()[panel_idx]
        ox, oy = p.get("canvas_pos_mm") or (0.0, 0.0)
        return [(float(pt[0]) + float(ox), float(pt[1]) + float(oy)) for pt in p["outline_mm"]]

    def world_mm_to_canvas(self, pt_mm, rect):
        rx, ry, rw, rh = rect
        return (rx + 0.5 * rw + (float(pt_mm[0]) - self.pan_mm[0]) * self.zoom,
                ry + 0.5 * rh + (float(pt_mm[1]) - self.pan_mm[1]) * self.zoom)

    def canvas_to_world_mm(self, x, y, rect):
        rx, ry, rw, rh = rect
        z = max(self.zoom, 0.04)
        return (self.pan_mm[0] + (float(x) - (rx + 0.5 * rw)) / z,
                self.pan_mm[1] + (float(y) - (ry + 0.5 * rh)) / z)

    def fit_view(self, canvas_rect):
        ps = self.panels()
        if not ps:
            return
        pts = [pt for idx in range(len(ps)) for pt in self.panel_world_outline_mm(idx)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
        self.pan_mm = [0.5 * (min_x + max_x), 0.5 * (min_y + max_y)]
        rw, rh = max(canvas_rect[2] - 48.0, 80.0), max(canvas_rect[3] - 48.0, 80.0)
        self.zoom = _clamp(min(rw / max(max_x - min_x, 200.0), rh / max(max_y - min_y, 200.0)), 0.06, 2.5)

    def snap_point_with_hit(self, wx, wy, *, ignore_vert=None, bypass=False, scale=1.0):
        outlines = [self.panel_world_outline_mm(pi) for pi in range(len(self.panels()))]
        return snap_point_2d(outlines, wx, wy, self.snap_flags, self.grid_mm, self.zoom,
                             ignore_vert=ignore_vert, bypass=bypass, scale=scale)

    def snap_point_mm(self, wx, wy, *, ignore_vert=None, bypass=False, scale=1.0):
        pt, _hit = self.snap_point_with_hit(wx, wy, ignore_vert=ignore_vert, bypass=bypass, scale=scale)
        return pt

    def pick_vertex(self, mx, my, canvas_rect, *, pick_px=10.0):
        best, best_d = None, float(pick_px)
        for pi in range(len(self.panels())):
            for vi, pt in enumerate(self.panel_world_outline_mm(pi)):
                px, py = self.world_mm_to_canvas(pt, canvas_rect)
                d = math.hypot(mx - px, my - py)
                if d < best_d:
                    best_d, best = d, (pi, vi)
        return best

    def pick_edge(self, mx, my, canvas_rect, *, pick_px=8.0):
        best, best_d = None, float(pick_px)
        for pi in range(len(self.panels())):
            poly = [self.world_mm_to_canvas(p, canvas_rect) for p in self.panel_world_outline_mm(pi)]
            n = len(poly)
            for ei in range(n):
                d, _q = _dist_pt_seg(mx, my, poly[ei][0], poly[ei][1], poly[(ei + 1) % n][0], poly[(ei + 1) % n][1])
                if d < best_d:
                    best_d, best = d, (pi, ei)
        return best

    def pick_seam(self, mx, my, canvas_rect, *, pick_px=9.0):
        eh = self.pick_edge(mx, my, canvas_rect, pick_px=pick_px)
        if eh is None:
            return -1
        pid, ei = str(self.panels()[eh[0]]["id"]), eh[1]
        n = len(self.panels()[eh[0]]["outline_mm"])
        for si, s in enumerate(self.seams()):
            for pkey, ekey, ikey in (("panel_a", "edge_a", "internal_line_a"), ("panel_b", "edge_b", "internal_line_b")):
                if str(s.get(pkey)) == pid and not s.get(ikey) and s.get(ekey) is not None:
                    idxs = seam_edge_polyline_indices(n, s[ekey])
                    if ei in idxs[:-1]:
                        return si
        return -1

    def pick_panel(self, mx, my, canvas_rect):
        wx, wy = self.canvas_to_world_mm(mx, my, canvas_rect)
        for pi in reversed(range(len(self.panels()))):
            if _point_in_poly(wx, wy, self.panel_world_outline_mm(pi)):
                return pi
        return -1

    def drag_vertex_to(self, panel_idx, vert_idx, mx, my, canvas_rect, *, bypass_snap=False, scale=1.0):
        wx, wy = self.canvas_to_world_mm(mx, my, canvas_rect)
        (sx, sy), hit = self.snap_point_with_hit(wx, wy, ignore_vert=(panel_idx, vert_idx), bypass=bypass_snap, scale=scale)
        self.snap_target_mm = (sx, sy) if hit else None
        p = self.panels()[panel_idx]
        ox, oy = p.get("canvas_pos_mm") or (0.0, 0.0)
        p["outline_mm"][vert_idx] = [round(sx - float(ox), 2), round(sy - float(oy), 2)]
        self.dirty_mesh = True
        return p["outline_mm"][vert_idx]

    def move_panel_by_mm(self, panel_idx, dx_mm, dy_mm):
        p = self.panels()[panel_idx]
        ox, oy = p.get("canvas_pos_mm") or (0.0, 0.0)
        p["canvas_pos_mm"] = [round(float(ox) + dx_mm, 2), round(float(oy) + dy_mm, 2)]
        self.dirty_layout = True

    def insert_vertex_on_edge(self, panel_idx, edge_idx, mx, my, canvas_rect, *, scale=1.0):
        self.push_undo()
        wx, wy = self.canvas_to_world_mm(mx, my, canvas_rect)
        sx, sy = self.snap_point_mm(wx, wy, scale=scale)
        p = self.panels()[panel_idx]
        ox, oy = p.get("canvas_pos_mm") or (0.0, 0.0)
        ins_at = edge_idx + 1
        p["outline_mm"].insert(ins_at, [round(sx - float(ox), 2), round(sy - float(oy), 2)])
        _remap_seams_on_insert(self.seams(), str(p["id"]), ins_at)
        self.selected_vert = (panel_idx, ins_at)
        self.dirty_mesh = True
        return len(p["outline_mm"])

    def delete_selected_vertex(self):
        if self.selected_vert is None:
            return False
        pi, vi = self.selected_vert
        p = self.panels()[pi]
        pts = p["outline_mm"]
        if len(pts) <= 3:
            return False
        self.push_undo()
        old_n = len(pts)
        pts.pop(vi)
        _remap_seams_on_delete(self.seams(), str(p["id"]), vi, old_n)
        self.selected_vert = (pi, vi % len(pts))
        self.dirty_mesh = True
        return True

    def add_draft_point(self, mx, my, canvas_rect, *, bypass_snap=False, scale=1.0):
        wx, wy = self.canvas_to_world_mm(mx, my, canvas_rect)
        sx, sy = self.snap_point_mm(wx, wy, bypass=bypass_snap, scale=scale)
        if self.tool == "DRAW_PANEL" and len(self.draft_pts_mm) >= 3:
            fx, fy = self.world_mm_to_canvas(self.draft_pts_mm[0], canvas_rect)
            if math.hypot(mx - fx, my - fy) <= 12.0 * scale:
                return self.commit_draft()
        self.draft_pts_mm.append((sx, sy))
        return False

    def commit_draft(self):
        if self.tool == "DRAW_PANEL" and len(self.draft_pts_mm) >= 3:
            self.push_undo()
            pts = list(self.draft_pts_mm)
            cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            if sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts))) < 0.0:
                pts.reverse()
            existing_ids = {p["id"] for p in self.panels()}
            idx = len(existing_ids) + 1
            while ("Panel_%d" % idx) in existing_ids:
                idx += 1
            pid = "Panel_%d" % idx
            fab = copy.deepcopy(self.active_fabric())
            self.graph.setdefault("panels", []).append({
                "id": pid, "outline_mm": [[round(x - cx, 2), round(y - cy, 2)] for x, y in pts],
                "canvas_pos_mm": [round(cx, 2), round(cy, 2)], "placement": "TORSO_FRONT",
                "fabric_preset": fab["fabric_preset"], "behavior": fab["behavior"], "grain_angle_deg": 0.0, "layer_order": 1,
            })
            self.panel_fabrics[pid] = fab
            self.active_panel_idx = len(self.panels()) - 1
            self.draft_pts_mm.clear()
            self.dirty_mesh = True
            return True
        if self.tool == "INTERNAL_LINE" and len(self.draft_pts_mm) >= 2:
            p = self.active_panel()
            if p is None:
                return False
            self.push_undo()
            ox, oy = p.get("canvas_pos_mm") or (0.0, 0.0)
            lines = p.setdefault("internal_lines", [])
            lines.append({
                "name": "line_%d" % (len(lines) + 1),
                "points_mm": [[round(x - float(ox), 2), round(y - float(oy), 2)] for x, y in self.draft_pts_mm],
            })
            self.draft_pts_mm.clear()
            self.dirty_mesh = True
            return True
        return False

    def click_sew_edge(self, panel_idx, edge_idx):
        if self.sew_first is None:
            self.sew_first = (panel_idx, edge_idx)
            return None
        p_a, e_a = self.sew_first
        self.sew_first = None
        if (p_a, e_a) == (panel_idx, edge_idx):
            return None
        pa_obj, pb_obj = self.panels()[p_a], self.panels()[panel_idx]
        na, nb = len(pa_obj["outline_mm"]), len(pb_obj["outline_mm"])
        ea, eb = [e_a % na, (e_a + 1) % na], [edge_idx % nb, (edge_idx + 1) % nb]
        pa_id, pb_id = str(pa_obj["id"]), str(pb_obj["id"])
        for ex in self.seams():
            if (ex.get("panel_a"), ex.get("edge_a"), ex.get("panel_b"), ex.get("edge_b")) in (
                (pa_id, ea, pb_id, eb), (pb_id, eb, pa_id, ea)
            ):
                return None
        self.push_undo()
        used = {str(s.get("id") or "") for s in self.seams()}
        n_id = len(self.seams()) + 1
        while f"seam_{n_id}" in used:
            n_id += 1
        seam = {"id": f"seam_{n_id}", "panel_a": pa_id, "edge_a": ea, "panel_b": pb_id, "edge_b": eb, "seam_kind": "STITCH", "reversed": "AUTO", "puckering": 0.0}
        self.graph.setdefault("seams", []).append(seam)
        self.selected_seam_idx = len(self.seams()) - 1
        self.dirty_mesh = True
        return seam

    def reverse_last_seam(self):
        seams = self.seams()
        if not seams:
            return False
        self.push_undo()
        idx = self.selected_seam_idx if 0 <= self.selected_seam_idx < len(seams) else len(seams) - 1
        cur = seams[idx].get("reversed", False)
        seams[idx]["reversed"] = False if (isinstance(cur, str) or cur) else True
        self.dirty_mesh = True
        return True

    def delete_selected_seam(self):
        seams = self.seams()
        if not (0 <= self.selected_seam_idx < len(seams)):
            return False
        self.push_undo()
        seams.pop(self.selected_seam_idx)
        self.selected_seam_idx = min(self.selected_seam_idx, len(seams) - 1)
        self.dirty_mesh = True
        return True

    def cycle_selected_seam_kind(self):
        seams = self.seams()
        if not (0 <= self.selected_seam_idx < len(seams)):
            return None
        self.push_undo()
        cur = str(seams[self.selected_seam_idx].get("seam_kind") or "STITCH").upper()
        nxt = SEAM_KINDS[(SEAM_KINDS.index(cur) + 1) % len(SEAM_KINDS)] if cur in SEAM_KINDS else "STITCH"
        seams[self.selected_seam_idx]["seam_kind"] = nxt
        self.dirty_mesh = True
        return nxt

    def cycle_panel(self, delta=1):
        ps = self.panels()
        if ps:
            self.active_panel_idx = (self.active_panel_idx + int(delta)) % len(ps)

    def cycle_fabric_preset(self, delta=1):
        cur = self.active_fabric()["fabric_preset"]
        idx = FABRIC_PRESETS.index(cur) if cur in FABRIC_PRESETS else 0
        nxt = FABRIC_PRESETS[(idx + int(delta)) % len(FABRIC_PRESETS)]
        self.set_active_fabric(fabric_preset=nxt)
        return nxt

    def set_active_fabric(self, *, fabric_preset=None, behavior=None, **params):
        p = self.active_panel()
        if p is None:
            return None
        pid, cur = str(p["id"]), self.active_fabric()
        preset = fabric_preset or cur["fabric_preset"]
        beh = behavior if behavior in FABRIC_BEHAVIORS else cur["behavior"]
        if fabric_preset is not None and fabric_preset != cur["fabric_preset"]:
            p["fabric_overrides"] = {}
        ov = dict(p.get("fabric_overrides") or {})
        if beh != cur["behavior"]:
            ov.pop("nonlinear_beta", None)
            ov.pop("bend_nonlinear", None)
        for k, v in params.items():
            lo, hi = DIRECTIONAL_BOUNDS.get(k, (-1e9, 1e9))
            ov[k] = round(_clamp(float(v), lo, hi), 4)
        p["fabric_overrides"] = ov
        updated = resolve_directional_fabric(preset, behavior=beh, overrides=ov)
        self.panel_fabrics[pid] = updated
        p["fabric_preset"], p["behavior"] = updated["fabric_preset"], updated["behavior"]
        p["puckering"], p["elastic_shrink"] = updated["puckering"], updated["elastic_shrink"]
        self.dirty_fabric = True
        return updated

    def set_fabric_param_scrub(self, key, start_val, delta_px, *, fine=False):
        spec = next((ps for ps in FABRIC_PARAMS if ps[0] == key), None)
        step = spec[2] if spec else 1.0
        is_log = spec[4] if (spec and len(spec) > 4) else False
        steps = (float(delta_px) / 14.0) * (0.25 if fine else 1.0)
        if is_log and float(start_val) > 0.0:
            nxt = float(start_val) * (1.12 ** steps)
        else:
            nxt = float(start_val) + step * steps
        return self.set_active_fabric(**{key: nxt})

    def nudge_fabric_param(self, key, delta_steps, *, fine=False):
        return self.set_fabric_param_scrub(key, float(self.active_fabric().get(key, 0.0)), float(delta_steps) * 14.0, fine=fine)

    def cycle_template(self, canvas_rect=None):
        self.push_undo()
        self.template_idx = (self.template_idx + 1) % len(PATTERN_TEMPLATES)
        tname = PATTERN_TEMPLATES[self.template_idx]
        self.graph = build_template_graph(tname, body_frame=self._body_frame)
        _auto_canvas_positions(self.graph.get("panels") or [])
        self.panel_fabrics.clear()
        self._init_fabrics({})
        self.active_panel_idx = 0
        self.selected_vert = self.selected_edge = self.sew_first = None
        self.selected_seam_idx = -1
        self.draft_pts_mm.clear()
        self.dirty_mesh = True
        if canvas_rect is not None:
            self.fit_view(canvas_rect)
        return tname

    def summary_metrics(self):
        ps = self.panels()
        ap = ps[self.active_panel_idx] if ps else None
        out = ap["outline_mm"] if ap else ()
        return {
            "panels": len(ps), "seams": len(self.seams()),
            "area_cm2": round(sum(polygon_area_cm2(p["outline_mm"]) for p in ps), 1),
            "active_panel": ap["id"] if ap else "",
            "active_edges_mm": [round(edge_length_mm(out[i], out[(i + 1) % len(out)]), 1) for i in range(len(out))],
        }
