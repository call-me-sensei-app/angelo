# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""IFC placement hierarchy resolver, 2D/3D curve samplers & profile evaluators."""

import math
import re

from .arch_ifc_brep import _dedup_ring_2d, _signed_area_2d
from .arch_ifc_parse import (
    _mat4_from_axis2_2d,
    _mat4_from_axis2_3d,
    _mat4_from_cartesian_op,
    _mat4_identity,
    _mat4_mul,
    _mat4_transform_pt,
    _parse_bool,
    _parse_float,
    _parse_float_list,
    _parse_ref,
    _parse_ref_list,
    _split_ifc_args,
)


class _IfcPlacementProfileMixin:
    """Stateful IFCLOCALPLACEMENT, curve & 2D profile resolver mixin."""

    def __init__(self, entities, length_scale, angle_scale):
        self.entities = entities
        self.scale = float(length_scale)
        self.ang_scale = float(angle_scale)
        self._pts_cache = {}
        self._dir_cache = {}
        self._ptlist3_cache = {}
        self._ptlist2_cache = {}
        self._axis_cache = {}
        self._placement_cache = {}
        self._rep_item_cache = {}

    def get_point(self, eid):
        if eid is None:
            return None
        if eid in self._pts_cache:
            return self._pts_cache[eid]
        ent = self.entities.get(eid)
        if not ent or ent[0] != "IFCCARTESIANPOINT":
            return None
        nums = _parse_float_list(ent[1])
        if len(nums) < 2:
            return None
        pt = (nums[0] * self.scale, nums[1] * self.scale, (nums[2] * self.scale) if len(nums) >= 3 else 0.0)
        self._pts_cache[eid] = pt
        return pt

    def get_direction(self, eid):
        if eid is None:
            return None
        if eid in self._dir_cache:
            return self._dir_cache[eid]
        ent = self.entities.get(eid)
        if not ent or ent[0] != "IFCDIRECTION":
            return None
        nums = _parse_float_list(ent[1])
        if len(nums) < 2:
            return None
        d = (nums[0], nums[1], nums[2] if len(nums) >= 3 else 0.0)
        self._dir_cache[eid] = d
        return d

    def get_point_list_3d(self, eid):
        if eid in self._ptlist3_cache:
            return self._ptlist3_cache[eid]
        ent = self.entities.get(eid)
        if not ent or ent[0] != "IFCCARTESIANPOINTLIST3D":
            return []
        pts = []
        for a, b, c in re.findall(r"\(\s*([-+0-9.eEdD]+)\s*,\s*([-+0-9.eEdD]+)\s*,\s*([-+0-9.eEdD]+)\s*\)", ent[1]):
            try:
                pt = (
                    float(a.replace("D", "E").replace("d", "e")) * self.scale,
                    float(b.replace("D", "E").replace("d", "e")) * self.scale,
                    float(c.replace("D", "E").replace("d", "e")) * self.scale,
                )
            except ValueError:
                continue
            if all(math.isfinite(x) for x in pt):
                pts.append(pt)
        self._ptlist3_cache[eid] = pts
        return pts

    def get_point_list_2d(self, eid):
        if eid in self._ptlist2_cache:
            return self._ptlist2_cache[eid]
        ent = self.entities.get(eid)
        if not ent or ent[0] != "IFCCARTESIANPOINTLIST2D":
            return []
        pts = []
        for a, b in re.findall(r"\(\s*([-+0-9.eEdD]+)\s*,\s*([-+0-9.eEdD]+)\s*\)", ent[1]):
            try:
                pt = (
                    float(a.replace("D", "E").replace("d", "e")) * self.scale,
                    float(b.replace("D", "E").replace("d", "e")) * self.scale,
                )
            except ValueError:
                continue
            if all(math.isfinite(x) for x in pt):
                pts.append(pt)
        self._ptlist2_cache[eid] = pts
        return pts

    def get_axis2_matrix(self, eid):
        if eid is None:
            return _mat4_identity()
        if eid in self._axis_cache:
            return self._axis_cache[eid]
        ent = self.entities.get(eid)
        if not ent:
            return _mat4_identity()
        etype, args_str = ent
        args = _split_ifc_args(args_str)
        if etype == "IFCAXIS2PLACEMENT3D":
            loc = self.get_point(_parse_ref(args[0])) if len(args) >= 1 else None
            axis = self.get_direction(_parse_ref(args[1])) if len(args) >= 2 else None
            refd = self.get_direction(_parse_ref(args[2])) if len(args) >= 3 else None
            mat = _mat4_from_axis2_3d(loc or (0.0, 0.0, 0.0), axis, refd)
        elif etype == "IFCAXIS2PLACEMENT2D":
            loc = self.get_point(_parse_ref(args[0])) if len(args) >= 1 else None
            refd = self.get_direction(_parse_ref(args[1])) if len(args) >= 2 else None
            mat = _mat4_from_axis2_2d((loc[0], loc[1]) if loc else (0.0, 0.0),
                                      (refd[0], refd[1]) if refd else None)
        else:
            mat = _mat4_identity()
        self._axis_cache[eid] = mat
        return mat

    def get_cartesian_op_matrix(self, eid):
        if eid is None:
            return _mat4_identity()
        ent = self.entities.get(eid)
        if not ent:
            return _mat4_identity()
        etype, args_str = ent
        args = _split_ifc_args(args_str)
        if etype in {"IFCCARTESIANTRANSFORMATIONOPERATOR3D", "IFCCARTESIANTRANSFORMATIONOPERATOR3DNONUNIFORM"}:
            a1 = self.get_direction(_parse_ref(args[0])) if len(args) >= 1 else None
            a2 = self.get_direction(_parse_ref(args[1])) if len(args) >= 2 else None
            loc = self.get_point(_parse_ref(args[2])) if len(args) >= 3 else None
            s1 = _parse_float(args[3], 1.0) if len(args) >= 4 else 1.0
            a3 = self.get_direction(_parse_ref(args[4])) if len(args) >= 5 else None
            s2 = _parse_float(args[5], s1) if (etype.endswith("NONUNIFORM") and len(args) >= 6) else s1
            s3 = _parse_float(args[6], s1) if (etype.endswith("NONUNIFORM") and len(args) >= 7) else s1
            return _mat4_from_cartesian_op(a1, a2, loc or (0.0, 0.0, 0.0), s1, s2, s3, a3)
        if etype in {"IFCCARTESIANTRANSFORMATIONOPERATOR2D", "IFCCARTESIANTRANSFORMATIONOPERATOR2DNONUNIFORM"}:
            a1 = self.get_direction(_parse_ref(args[0])) if len(args) >= 1 else None
            a2 = self.get_direction(_parse_ref(args[1])) if len(args) >= 2 else None
            loc = self.get_point(_parse_ref(args[2])) if len(args) >= 3 else None
            s1 = _parse_float(args[3], 1.0) if len(args) >= 4 else 1.0
            s2 = _parse_float(args[4], s1) if (etype.endswith("NONUNIFORM") and len(args) >= 5) else s1
            return _mat4_from_cartesian_op(a1, a2, loc or (0.0, 0.0, 0.0), s1, s2, 1.0, (0.0, 0.0, 1.0))
        return _mat4_identity()

    def resolve_local_placement(self, pl_id, visited=frozenset()):
        """Recursively compose IFCLOCALPLACEMENT hierarchy up to world space."""
        if pl_id is None or pl_id in visited:
            return _mat4_identity()
        if pl_id in self._placement_cache:
            return self._placement_cache[pl_id]
        ent = self.entities.get(pl_id)
        if not ent or ent[0] != "IFCLOCALPLACEMENT":
            return _mat4_identity()
        args = _split_ifc_args(ent[1])
        parent_id = _parse_ref(args[0]) if len(args) >= 1 else None
        rel_ax_id = _parse_ref(args[1]) if len(args) >= 2 else None
        local_m = self.get_axis2_matrix(rel_ax_id)
        if parent_id is not None:
            parent_m = self.resolve_local_placement(parent_id, visited | {pl_id})
            world_m = _mat4_mul(parent_m, local_m)
        else:
            world_m = local_m
        self._placement_cache[pl_id] = world_m
        return world_m

    # ---- 2D & 3D Curves + Profiles ----
    @staticmethod
    def _sample_3pt_arc_2d(p0, p1, p2, segs=12):
        """Sample circular arc through 3 ordered 2D points (p0 -> p1 -> p2)."""
        x1, y1 = p0
        x2, y2 = p1
        x3, y3 = p2
        d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
        if abs(d) < 1e-10:
            return [p0, p1, p2]
        ux = ((x1 * x1 + y1 * y1) * (y2 - y3) + (x2 * x2 + y2 * y2) * (y3 - y1) + (x3 * x3 + y3 * y3) * (y1 - y2)) / d
        uy = ((x1 * x1 + y1 * y1) * (x3 - x2) + (x2 * x2 + y2 * y2) * (x1 - x3) + (x3 * x3 + y3 * y3) * (x2 - x1)) / d
        r = math.hypot(x1 - ux, y1 - uy)
        a0 = math.atan2(y1 - uy, x1 - ux)
        a1 = math.atan2(y2 - uy, x2 - ux)
        a2 = math.atan2(y3 - uy, x3 - ux)
        # Choose CCW or CW sweep that passes through a1 between a0 and a2
        ccw_1 = (a1 - a0) % (2.0 * math.pi)
        ccw_2 = (a2 - a0) % (2.0 * math.pi)
        if ccw_1 < ccw_2:
            da = ccw_2
        else:
            da = ccw_2 - 2.0 * math.pi
        return [(ux + r * math.cos(a0 + da * (k / float(segs))), uy + r * math.sin(a0 + da * (k / float(segs)))) for k in range(segs + 1)]

    def eval_curve_2d(self, cid, depth=0):
        """Evaluate IFC 2D profile boundary curve into a list of (x, y) points in meters."""
        if cid is None or depth > 6 or cid not in self.entities:
            return []
        etype, args_str = self.entities[cid]
        args = _split_ifc_args(args_str)
        if etype == "IFCPOLYLINE":
            pts = []
            for pid in _parse_ref_list(args[0] if args else args_str):
                p = self.get_point(pid)
                if p is not None:
                    pts.append((p[0], p[1]))
            return _dedup_ring_2d(pts)
        if etype == "IFCINDEXEDPOLYCURVE":
            plist_id = _parse_ref(args[0]) if len(args) >= 1 else None
            base_pts = self.get_point_list_2d(plist_id)
            if not base_pts:
                # Some IFC4 files supply a 3D point list here
                p3 = self.get_point_list_3d(plist_id)
                base_pts = [(p[0], p[1]) for p in p3]
            if not base_pts:
                return []
            seg_tok = args[1] if len(args) >= 2 else "$"
            if seg_tok.strip() in ("$", "*", ""):
                return _dedup_ring_2d(base_pts)
            out = []
            for kind, inner in re.findall(r"(IFCLINEINDEX|IFCARCINDEX)\s*\(\s*\(([^)]+)\)\s*\)", seg_tok.upper()):
                idxs = [int(x) - 1 for x in re.findall(r"\d+", inner)]
                if kind == "IFCLINEINDEX":
                    seg = [base_pts[i] for i in idxs if 0 <= i < len(base_pts)]
                else:
                    if len(idxs) >= 3 and all(0 <= i < len(base_pts) for i in idxs[:3]):
                        seg = self._sample_3pt_arc_2d(base_pts[idxs[0]], base_pts[idxs[1]], base_pts[idxs[2]])
                    else:
                        seg = []
                for p in seg:
                    if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1e-8:
                        out.append(p)
            return _dedup_ring_2d(out) if out else _dedup_ring_2d(base_pts)
        if etype == "IFCCIRCLE":
            ax_id = _parse_ref(args[0]) if len(args) >= 1 else None
            r = (_parse_float(args[1], 0.0) or 0.0) * self.scale if len(args) >= 2 else 0.0
            if r <= 1e-9:
                return []
            mat = self.get_axis2_matrix(ax_id)
            pts = []
            for k in range(24):
                th = 2.0 * math.pi * k / 24.0
                p = _mat4_transform_pt(mat, (r * math.cos(th), r * math.sin(th), 0.0))
                pts.append((p[0], p[1]))
            return pts
        if etype == "IFCCOMPOSITECURVE":
            seg_ids = _parse_ref_list(args[0]) if args else []
            out = []
            for sid in seg_ids:
                sent = self.entities.get(sid)
                if not sent or sent[0] != "IFCCOMPOSITECURVESEGMENT":
                    continue
                sargs = _split_ifc_args(sent[1])
                same_s = _parse_bool(sargs[1], True) if len(sargs) >= 2 else True
                pc_id = _parse_ref(sargs[2]) if len(sargs) >= 3 else None
                seg = self.eval_curve_2d(pc_id, depth + 1)
                if not same_s:
                    seg = list(reversed(seg))
                for p in seg:
                    if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1e-8:
                        out.append(p)
            return _dedup_ring_2d(out)
        if etype == "IFCTRIMMEDCURVE":
            basis_id = _parse_ref(args[0]) if len(args) >= 1 else None
            sense = _parse_bool(args[3], True) if len(args) >= 4 else True
            # Handle trimmed circle/line cleanly
            bent = self.entities.get(basis_id)
            if bent and bent[0] == "IFCCIRCLE":
                bargs = _split_ifc_args(bent[1])
                mat = self.get_axis2_matrix(_parse_ref(bargs[0]) if bargs else None)
                r = (_parse_float(bargs[1], 0.0) or 0.0) * self.scale if len(bargs) >= 2 else 0.0
                t1 = _parse_float(args[1], None) if len(args) >= 2 else None
                t2 = _parse_float(args[2], None) if len(args) >= 3 else None
                if r > 1e-9 and t1 is not None and t2 is not None:
                    a0, a1 = t1 * self.ang_scale, t2 * self.ang_scale
                    if sense:
                        da = (a1 - a0) % (2.0 * math.pi)
                        if da < 1e-7:
                            da = 2.0 * math.pi
                    else:
                        da = -((a0 - a1) % (2.0 * math.pi))
                        if abs(da) < 1e-7:
                            da = -2.0 * math.pi
                    ns = max(4, int(math.ceil(abs(da) / (2.0 * math.pi) * 24)))
                    return [
                        _mat4_transform_pt(mat, (r * math.cos(a0 + da * (k / float(ns))), r * math.sin(a0 + da * (k / float(ns))), 0.0))[:2]
                        for k in range(ns + 1)
                    ]
            # Try point-trimmed endpoints
            p_refs1 = _parse_ref_list(args[1]) if len(args) >= 2 else []
            p_refs2 = _parse_ref_list(args[2]) if len(args) >= 3 else []
            if p_refs1 and p_refs2:
                pa, pb = self.get_point(p_refs1[0]), self.get_point(p_refs2[0])
                if pa and pb:
                    return [(pa[0], pa[1]), (pb[0], pb[1])]
            return self.eval_curve_2d(basis_id, depth + 1)
        return []

    def eval_curve_3d(self, cid, depth=0):
        """Evaluate IFC 3D directrix curve (for IFCSWEPTDISKSOLID) into [(x, y, z), ...]."""
        if cid is None or depth > 6 or cid not in self.entities:
            return []
        etype, args_str = self.entities[cid]
        args = _split_ifc_args(args_str)
        if etype == "IFCPOLYLINE":
            pts = [p for pid in _parse_ref_list(args[0] if args else args_str) if (p := self.get_point(pid)) is not None]
            return pts
        if etype == "IFCINDEXEDPOLYCURVE":
            plist_id = _parse_ref(args[0]) if len(args) >= 1 else None
            pts3 = self.get_point_list_3d(plist_id)
            if pts3:
                return pts3
            return [(p[0], p[1], 0.0) for p in self.eval_curve_2d(cid, depth + 1)]
        if etype == "IFCCIRCLE":
            ax_id = _parse_ref(args[0]) if len(args) >= 1 else None
            r = (_parse_float(args[1], 0.0) or 0.0) * self.scale if len(args) >= 2 else 0.0
            if r <= 1e-9:
                return []
            mat = self.get_axis2_matrix(ax_id)
            return [_mat4_transform_pt(mat, (r * math.cos(2.0 * math.pi * k / 24.0), r * math.sin(2.0 * math.pi * k / 24.0), 0.0)) for k in range(25)]
        if etype == "IFCTRIMMEDCURVE":
            p_refs1 = _parse_ref_list(args[1]) if len(args) >= 2 else []
            p_refs2 = _parse_ref_list(args[2]) if len(args) >= 3 else []
            if p_refs1 and p_refs2:
                pa, pb = self.get_point(p_refs1[0]), self.get_point(p_refs2[0])
                if pa and pb:
                    return [pa, pb]
            return self.eval_curve_3d(_parse_ref(args[0]) if args else None, depth + 1)
        pts2 = self.eval_curve_2d(cid, depth + 1)
        return [(p[0], p[1], 0.0) for p in pts2]

    def eval_profile_2d(self, pid):
        """Evaluate IFC 2D profile definition -> (outer_ccw_2d, [hole_cw_2d, ...])."""
        if pid is None or pid not in self.entities:
            return [], []
        etype, args_str = self.entities[pid]
        args = _split_ifc_args(args_str)

        def _xform_ring(ring, pos_id):
            if pos_id is None:
                return ring
            mat = self.get_axis2_matrix(pos_id)
            return [_mat4_transform_pt(mat, (p[0], p[1], 0.0))[:2] for p in ring]

        outer = []
        holes = []

        if etype == "IFCRECTANGLEPROFILEDEF" and len(args) >= 5:
            pos_id = _parse_ref(args[2])
            xd = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            yd = (_parse_float(args[4], 0.0) or 0.0) * self.scale
            if xd > 1e-9 and yd > 1e-9:
                hx, hy = 0.5 * xd, 0.5 * yd
                outer = _xform_ring([(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)], pos_id)

        elif etype == "IFCRECTANGLEHOLLOWPROFILEDEF" and len(args) >= 6:
            pos_id = _parse_ref(args[2])
            xd = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            yd = (_parse_float(args[4], 0.0) or 0.0) * self.scale
            wt = (_parse_float(args[5], 0.0) or 0.0) * self.scale
            if xd > 1e-9 and yd > 1e-9:
                hx, hy = 0.5 * xd, 0.5 * yd
                outer = _xform_ring([(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)], pos_id)
                ix, iy = hx - wt, hy - wt
                if ix > 1e-6 and iy > 1e-6:
                    holes.append(_xform_ring([(-ix, -iy), (-ix, iy), (ix, iy), (ix, -iy)], pos_id))

        elif etype == "IFCCIRCLEPROFILEDEF" and len(args) >= 4:
            pos_id = _parse_ref(args[2])
            r = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            if r > 1e-9:
                ring = [(r * math.cos(2.0 * math.pi * k / 24.0), r * math.sin(2.0 * math.pi * k / 24.0)) for k in range(24)]
                outer = _xform_ring(ring, pos_id)

        elif etype == "IFCCIRCLEHOLLOWPROFILEDEF" and len(args) >= 5:
            pos_id = _parse_ref(args[2])
            r = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            wt = (_parse_float(args[4], 0.0) or 0.0) * self.scale
            if r > 1e-9:
                outer = _xform_ring([(r * math.cos(2.0 * math.pi * k / 24.0), r * math.sin(2.0 * math.pi * k / 24.0)) for k in range(24)], pos_id)
                ri = r - wt
                if ri > 1e-6:
                    holes.append(_xform_ring([(ri * math.cos(-2.0 * math.pi * k / 24.0), ri * math.sin(-2.0 * math.pi * k / 24.0)) for k in range(24)], pos_id))

        elif etype == "IFCARBITRARYCLOSEDPROFILEDEF" and len(args) >= 3:
            outer = self.eval_curve_2d(_parse_ref(args[2]))

        elif etype == "IFCARBITRARYPROFILEDEFWITHVOIDS" and len(args) >= 4:
            outer = self.eval_curve_2d(_parse_ref(args[2]))
            for hid in _parse_ref_list(args[3]):
                hr = self.eval_curve_2d(hid)
                if len(hr) >= 3:
                    holes.append(hr)

        elif etype == "IFCISHAPEPROFILEDEF" and len(args) >= 7:
            pos_id = _parse_ref(args[2])
            w = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            d = (_parse_float(args[4], 0.0) or 0.0) * self.scale
            tw = (_parse_float(args[5], 0.0) or 0.0) * self.scale
            tf = (_parse_float(args[6], 0.0) or 0.0) * self.scale
            if w > 1e-9 and d > 1e-9 and tw > 0 and tf > 0:
                hw, hd, htw = 0.5 * w, 0.5 * d, 0.5 * tw
                pts = [
                    (-hw, -hd), (hw, -hd), (hw, -hd + tf), (htw, -hd + tf),
                    (htw, hd - tf), (hw, hd - tf), (hw, hd), (-hw, hd),
                    (-hw, hd - tf), (-htw, hd - tf), (-htw, -hd + tf), (-hw, -hd + tf),
                ]
                outer = _xform_ring(pts, pos_id)

        elif etype == "IFCLSHAPEPROFILEDEF" and len(args) >= 6:
            pos_id = _parse_ref(args[2])
            d = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            w = (_parse_float(args[4], d / self.scale) or 0.0) * self.scale
            t = (_parse_float(args[5], 0.0) or 0.0) * self.scale
            if w > 1e-9 and d > 1e-9 and t > 0:
                hw, hd = 0.5 * w, 0.5 * d
                pts = [(-hw, -hd), (hw, -hd), (hw, -hd + t), (-hw + t, -hd + t), (-hw + t, hd), (-hw, hd)]
                outer = _xform_ring(pts, pos_id)

        outer = _dedup_ring_2d(outer)
        if len(outer) < 3:
            return [], []
        if _signed_area_2d(outer) < 0.0:
            outer.reverse()
        clean_holes = []
        for h in holes:
            ch = _dedup_ring_2d(h)
            if len(ch) < 3:
                continue
            if _signed_area_2d(ch) > 0.0:
                ch.reverse()
            clean_holes.append(ch)
        return outer, clean_holes
