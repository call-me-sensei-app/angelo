# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""IFC2x3/IFC4/IFC4.3 solid, B-rep, swept disk, revolved, clipped & mapped geometry builders."""

import math
import re

from .arch_ifc_brep import (
    _clip_mesh_halfspace,
    _ear_clip_2d,
    _triangulate_face_3d,
    _triangulate_polygon_2d_with_holes,
)
from .arch_ifc_parse import (
    _mat4_from_axis2_3d,
    _mat4_mul,
    _mat4_rigid_inv,
    _parse_bool,
    _parse_enum,
    _parse_float,
    _parse_ref,
    _parse_ref_list,
    _parse_str,
    _split_ifc_args,
    _transform_mesh,
    _v3_add,
    _v3_cross,
    _v3_dot,
    _v3_len,
    _v3_norm,
    _v3_scale,
    _v3_sub,
)
from .arch_ifc_profiles import _IfcPlacementProfileMixin


class _IfcGeometryResolver(_IfcPlacementProfileMixin):
    """Stateful IFC2x3/IFC4/IFC4.3 placement & solid geometry resolver."""

    def __init__(self, entities, length_scale, angle_scale):
        super().__init__(entities, length_scale, angle_scale)
        self.unsupported_booleans = []

    @staticmethod
    def _mesh_aabb(verts):
        if not verts:
            return None
        return (tuple(min(p[k] for p in verts) for k in range(3)), tuple(max(p[k] for p in verts) for k in range(3)))

    @staticmethod
    def _aabb_disjoint(a, b, eps=1e-7):
        return a is None or b is None or any(a[1][k] < b[0][k] - eps or b[1][k] < a[0][k] - eps for k in range(3))

    @staticmethod
    def _merge_meshes(v1, t1, v2, t2):
        verts, tris = list(v1 or ()), list(t1 or ())
        if v2 and t2:
            base = len(verts)
            verts.extend(v2)
            tris.extend([(a + base, b + base, c + base) for a, b, c in t2])
        return verts, tris

    def _eval_halfspace_plane(self, hs_id):
        sent = self.entities.get(hs_id)
        if not sent or sent[0] not in {"IFCHALFSPACESOLID", "IFCPOLYGONALBOUNDEDHALFSPACE"}:
            return None
        sargs = _split_ifc_args(sent[1])
        pl_ent = self.entities.get(_parse_ref(sargs[0]) if sargs else None)
        if not pl_ent or pl_ent[0] != "IFCPLANE":
            return None
        agree = _parse_bool(sargs[1], False) if len(sargs) >= 2 else False
        pm = self.get_axis2_matrix(_parse_ref(_split_ifc_args(pl_ent[1])[0]))
        return (pm[0][3], pm[1][3], pm[2][3]), (pm[0][2], pm[1][2], pm[2][2]), agree

    def _note_unsupported_bool(self, eid, etype, op, first_id, second_id, sec_type, reason):
        self.unsupported_booleans.append({
            "entity_id": eid, "entity_type": etype, "operation": op, "first_operand": first_id,
            "second_operand": second_id, "second_type": sec_type, "reason": reason,
        })

    def _build_extruded_solid(self, outer_ccw, holes_cw, ext_dir, depth, solid_mat):
        if len(outer_ccw) < 3 or abs(depth) <= 1e-9:
            return [], []
        d_unit = _v3_norm(ext_dir, (0.0, 0.0, 1.0))
        delta = _v3_scale(d_unit, depth)
        ext_sign = 1 if delta[2] >= 0.0 else -1

        cap_pts2, cap_tris = _triangulate_polygon_2d_with_holes(outer_ccw, holes_cw)
        if not cap_pts2 or not cap_tris:
            return [], []

        n_cap = len(cap_pts2)
        verts = [(p[0], p[1], 0.0) for p in cap_pts2] + [(p[0] + delta[0], p[1] + delta[1], delta[2]) for p in cap_pts2]
        tris = []

        # Bottom cap (outward normal = -d_unit) & Top cap (outward normal = +d_unit)
        if ext_sign > 0:
            for a, b, c in cap_tris:
                tris.append((a, c, b))  # bottom CW -> -Z outward
                tris.append((a + n_cap, b + n_cap, c + n_cap))  # top CCW -> +Z outward
        else:
            for a, b, c in cap_tris:
                tris.append((a, b, c))
                tris.append((a + n_cap, c + n_cap, b + n_cap))

        # Side walls for outer ring (CCW -> outward) and each inner void ring (CW -> inward into void)
        ring_ranges = [(0, len(outer_ccw))]
        off = len(outer_ccw)
        for h in holes_cw:
            ring_ranges.append((off, len(h)))
            off += len(h)

        for start_i, r_len in ring_ranges:
            for k in range(r_len):
                i0 = start_i + k
                i1 = start_i + ((k + 1) % r_len)
                t0 = i0 + n_cap
                t1 = i1 + n_cap
                if ext_sign > 0:
                    tris.append((i0, i1, t1))
                    tris.append((i0, t1, t0))
                else:
                    tris.append((i0, t1, i1))
                    tris.append((i0, t0, t1))

        return _transform_mesh(verts, tris, solid_mat)

    def _build_shell_mesh(self, shell_id):
        """Parse IFCCLOSEDSHELL / IFCOPENSHELL / IFCCONNECTEDFACESET -> (verts, tris)."""
        ent = self.entities.get(shell_id)
        if not ent:
            return [], []
        face_ids = _parse_ref_list(ent[1])
        verts, tris = [], []
        verts_map = {}
        for fid in face_ids:
            fent = self.entities.get(fid)
            if not fent or not fent[0].startswith("IFCFACE"):
                continue
            bound_ids = _parse_ref_list(fent[1])
            outer_loops, inner_loops = [], []
            for bid in bound_ids:
                bent = self.entities.get(bid)
                if not bent:
                    continue
                btype, bargs_str = bent
                if btype not in {"IFCFACEOUTERBOUND", "IFCFACEBOUND"}:
                    continue
                bargs = _split_ifc_args(bargs_str)
                lp_id = _parse_ref(bargs[0]) if bargs else None
                ori = _parse_bool(bargs[1], True) if len(bargs) >= 2 else True
                lpent = self.entities.get(lp_id)
                if not lpent or lpent[0] != "IFCPOLYLOOP":
                    continue
                pts3 = [p for pid in _parse_ref_list(lpent[1]) if (p := self.get_point(pid)) is not None]
                if not ori:
                    pts3.reverse()
                if len(pts3) >= 3:
                    if btype == "IFCFACEOUTERBOUND":
                        outer_loops.append(pts3)
                    else:
                        inner_loops.append(pts3)
            if not outer_loops and inner_loops:
                outer_loops = [inner_loops.pop(0)]
            for oloop in outer_loops:
                fv, ft = _triangulate_face_3d(oloop, inner_loops)
                if fv and ft:
                    # Weld shared B-Rep shell vertices (1e-6 m grid) so IFC walls/slabs arrive manifold instead of soup.
                    local_map = []
                    for pt in fv:
                        key = (int(round(pt[0] * 1e6)), int(round(pt[1] * 1e6)), int(round(pt[2] * 1e6)))
                        idx = verts_map.get(key)
                        if idx is None:
                            idx = len(verts)
                            verts_map[key] = idx
                            verts.append(pt)
                        local_map.append(idx)
                    for a, b, c in ft:
                        ia, ib, ic = local_map[a], local_map[b], local_map[c]
                        if ia != ib and ib != ic and ic != ia:
                            tris.append((ia, ib, ic))
        return verts, tris

    def _build_swept_disk_solid(self, directrix_id, radius_m, segs=12):
        pts = self.eval_curve_3d(directrix_id)
        clean = []
        for p in pts:
            if not clean or math.dist(p, clean[-1]) > 1e-7:
                clean.append(p)
        if len(clean) < 2 or radius_m <= 1e-9:
            return [], []
        # Parallel-transport (Bishop) frames along polyline
        t0 = _v3_norm(_v3_sub(clean[1], clean[0]), (0.0, 0.0, 1.0))
        ref = (1.0, 0.0, 0.0) if abs(t0[0]) < 0.9 else (0.0, 1.0, 0.0)
        n_ax = _v3_norm(_v3_sub(ref, _v3_scale(t0, _v3_dot(ref, t0))), (1.0, 0.0, 0.0))
        b_ax = _v3_norm(_v3_cross(t0, n_ax), (0.0, 1.0, 0.0))

        verts, tris = [], []
        rings = []
        for i, p in enumerate(clean):
            if i == 0:
                tang = t0
            elif i == len(clean) - 1:
                tang = _v3_norm(_v3_sub(clean[i], clean[i - 1]), t0)
            else:
                ta = _v3_norm(_v3_sub(clean[i], clean[i - 1]), t0)
                tb = _v3_norm(_v3_sub(clean[i + 1], clean[i]), ta)
                tang = _v3_norm(_v3_add(ta, tb), ta)
            # Re-orthogonalize Bishop normal to new tangent
            n_proj = _v3_sub(n_ax, _v3_scale(tang, _v3_dot(n_ax, tang)))
            if _v3_len(n_proj) > 1e-8:
                n_ax = _v3_norm(n_proj, n_ax)
            b_ax = _v3_norm(_v3_cross(tang, n_ax), b_ax)
            ring_base = len(verts)
            for k in range(segs):
                th = 2.0 * math.pi * k / float(segs)
                off = _v3_add(_v3_scale(n_ax, math.cos(th) * radius_m), _v3_scale(b_ax, math.sin(th) * radius_m))
                verts.append(_v3_add(p, off))
            rings.append(ring_base)

        for i in range(len(rings) - 1):
            r0, r1 = rings[i], rings[i + 1]
            for k in range(segs):
                nk = (k + 1) % segs
                tris.append((r0 + k, r0 + nk, r1 + nk))
                tris.append((r0 + k, r1 + nk, r1 + k))
        # Start & end caps
        c_start = len(verts)
        verts.append(clean[0])
        c_end = len(verts)
        verts.append(clean[-1])
        r_first, r_last = rings[0], rings[-1]
        for k in range(segs):
            nk = (k + 1) % segs
            tris.append((c_start, r_first + nk, r_first + k))
            tris.append((c_end, r_last + k, r_last + nk))
        return verts, tris

    def _build_revolved_solid(self, outer_ccw, axis_pt, axis_dir, angle_rad, solid_mat):
        if len(outer_ccw) < 3 or abs(angle_rad) <= 1e-7:
            return [], []
        ax_d = _v3_norm(axis_dir, (0.0, 1.0, 0.0))
        closed = abs(angle_rad) >= 2.0 * math.pi - 1e-4
        n_steps = max(4, int(math.ceil(abs(angle_rad) / (math.pi / 12.0))))
        n_rings = n_steps if closed else (n_steps + 1)
        m = len(outer_ccw)

        def _rot(p3, theta):
            v = _v3_sub(p3, axis_pt)
            ct, st = math.cos(theta), math.sin(theta)
            kxv = _v3_cross(ax_d, v)
            kdv = _v3_dot(ax_d, v)
            rv = (
                v[0] * ct + kxv[0] * st + ax_d[0] * kdv * (1.0 - ct),
                v[1] * ct + kxv[1] * st + ax_d[1] * kdv * (1.0 - ct),
                v[2] * ct + kxv[2] * st + ax_d[2] * kdv * (1.0 - ct),
            )
            return _v3_add(axis_pt, rv)

        verts, tris = [], []
        for s in range(n_rings):
            th = angle_rad * (s / float(n_steps))
            for px, py in outer_ccw:
                verts.append(_rot((px, py, 0.0), th))
        for s in range(n_steps):
            ns = (s + 1) % n_rings if closed else (s + 1)
            r0, r1 = s * m, ns * m
            for k in range(m):
                nk = (k + 1) % m
                tris.append((r0 + k, r0 + nk, r1 + nk))
                tris.append((r0 + k, r1 + nk, r1 + k))
        if not closed:
            cap_tris = _ear_clip_2d(outer_ccw)
            r_end = n_steps * m
            for a, b, c in cap_tris:
                tris.append((a, c, b))
                tris.append((r_end + a, r_end + b, r_end + c))
        return _transform_mesh(verts, tris, solid_mat)

    def eval_rep_item(self, eid, depth=0):
        """Recursively evaluate any IFC geometric representation item -> (verts, tris)."""
        if eid is None or depth > 12 or eid not in self.entities:
            return [], []
        if eid in self._rep_item_cache:
            return self._rep_item_cache[eid]
        etype, args_str = self.entities[eid]
        args = _split_ifc_args(args_str)
        verts, tris = [], []

        if etype == "IFCTRIANGULATEDFACESET":
            pl_id = _parse_ref(args[0]) if len(args) >= 1 else None
            pts_ref = self.get_point_list_3d(pl_id)
            if pts_ref:
                n_pts = len(pts_ref)
                idx_tok = args[3] if len(args) >= 4 else args_str
                pn_idx = [int(x) - 1 for x in re.findall(r"\d+", args[4])] if (len(args) >= 5 and args[4].strip() not in ("$", "*")) else None
                raw_tris = re.findall(r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", idx_tok)
                out_t = []
                for a, b, c in raw_tris:
                    ia, ib, ic = int(a) - 1, int(b) - 1, int(c) - 1
                    if pn_idx is not None:
                        if 0 <= ia < len(pn_idx) and 0 <= ib < len(pn_idx) and 0 <= ic < len(pn_idx):
                            ia, ib, ic = pn_idx[ia], pn_idx[ib], pn_idx[ic]
                        else:
                            continue
                    if 0 <= ia < n_pts and 0 <= ib < n_pts and 0 <= ic < n_pts:
                        out_t.append((ia, ib, ic))
                verts, tris = list(pts_ref), out_t

        elif etype == "IFCPOLYGONALFACESET":
            pl_id = _parse_ref(args[0]) if len(args) >= 1 else None
            pts_ref = self.get_point_list_3d(pl_id)
            face_ids = _parse_ref_list(args[2]) if len(args) >= 3 else []
            for fid in face_ids:
                fent = self.entities.get(fid)
                if not fent:
                    continue
                fargs = _split_ifc_args(fent[1])
                outer_ids = [int(x) - 1 for x in re.findall(r"\d+", fargs[0])] if fargs else []
                outer3 = [pts_ref[i] for i in outer_ids if 0 <= i < len(pts_ref)]
                holes3 = []
                if fent[0] == "IFCINDEXEDPOLYGONALFACEWITHVOIDS" and len(fargs) >= 2:
                    for h_tok in re.findall(r"\(([^()]+)\)", fargs[1]):
                        h_ids = [int(x) - 1 for x in re.findall(r"\d+", h_tok)]
                        h3 = [pts_ref[i] for i in h_ids if 0 <= i < len(pts_ref)]
                        if len(h3) >= 3:
                            holes3.append(h3)
                if len(outer3) >= 3:
                    fv, ft = _triangulate_face_3d(outer3, holes3)
                    if fv and ft:
                        base = len(verts)
                        verts.extend(fv)
                        tris.extend([(a + base, b + base, c + base) for a, b, c in ft])

        elif etype == "IFCEXTRUDEDAREASOLID" and len(args) >= 4:
            prof_id = _parse_ref(args[0])
            pos_id = _parse_ref(args[1])
            dir_id = _parse_ref(args[2])
            depth_val = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            outer_ccw, holes_cw = self.eval_profile_2d(prof_id)
            ext_dir = self.get_direction(dir_id) or (0.0, 0.0, 1.0)
            solid_mat = self.get_axis2_matrix(pos_id)
            verts, tris = self._build_extruded_solid(outer_ccw, holes_cw, ext_dir, depth_val, solid_mat)

        elif etype in {"IFCFACETEDBREP", "IFCFACETEDBREPWITHVOIDS"} and len(args) >= 1:
            shell_ids = [_parse_ref(args[0])]
            if etype == "IFCFACETEDBREPWITHVOIDS" and len(args) >= 2:
                shell_ids.extend(_parse_ref_list(args[1]))
            for sid in shell_ids:
                if sid is None:
                    continue
                sv, st = self._build_shell_mesh(sid)
                if sv and st:
                    base = len(verts)
                    verts.extend(sv)
                    tris.extend([(a + base, b + base, c + base) for a, b, c in st])

        elif etype in {"IFCSHELLBASEDSURFACEMODEL", "IFCFACEBASEDSURFACEMODEL"} and len(args) >= 1:
            for sid in _parse_ref_list(args[0]):
                sv, st = self._build_shell_mesh(sid)
                if sv and st:
                    base = len(verts)
                    verts.extend(sv)
                    tris.extend([(a + base, b + base, c + base) for a, b, c in st])

        elif etype == "IFCSWEPTDISKSOLID" and len(args) >= 2:
            dir_curve_id = _parse_ref(args[0])
            rad_m = (_parse_float(args[1], 0.0) or 0.0) * self.scale
            verts, tris = self._build_swept_disk_solid(dir_curve_id, rad_m)

        elif etype == "IFCREVOLVEDAREASOLID" and len(args) >= 4:
            prof_id = _parse_ref(args[0])
            pos_id = _parse_ref(args[1])
            ax1_id = _parse_ref(args[2])
            ang_rad = (_parse_float(args[3], 0.0) or 0.0) * self.ang_scale
            outer_ccw, _holes = self.eval_profile_2d(prof_id)
            solid_mat = self.get_axis2_matrix(pos_id)
            ax_pt, ax_dir = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
            ax_ent = self.entities.get(ax1_id)
            if ax_ent and ax_ent[0] == "IFCAXIS1PLACEMENT":
                a1args = _split_ifc_args(ax_ent[1])
                ax_pt = self.get_point(_parse_ref(a1args[0])) or ax_pt
                ax_dir = self.get_direction(_parse_ref(a1args[1])) or ax_dir
            verts, tris = self._build_revolved_solid(outer_ccw, ax_pt, ax_dir, ang_rad, solid_mat)

        elif etype in {"IFCBOOLEANCLIPPINGRESULT", "IFCBOOLEANRESULT"} and len(args) >= 3:
            op, first_id, second_id = _parse_enum(args[0]), _parse_ref(args[1]), _parse_ref(args[2])
            fv, ft = self.eval_rep_item(first_id, depth + 1)
            sec_type = self.entities[second_id][0] if second_id in self.entities else None
            if op == "UNION":
                sv, st = self.eval_rep_item(second_id, depth + 1)
                verts, tris = self._merge_meshes(fv, ft, sv, st)
            elif op in {"DIFFERENCE", "INTERSECTION"}:
                hs = self._eval_halfspace_plane(second_id)
                if hs is not None:
                    if fv and ft:
                        p0, z_n, agree = hs
                        # AgreementFlag=.T. => half-space is -Z => DIFFERENCE keeps +Z, INTERSECTION keeps -Z
                        keep_pos = agree if op == "DIFFERENCE" else (not agree)
                        verts, tris = _clip_mesh_halfspace(fv, ft, p0, z_n if keep_pos else _v3_scale(z_n, -1.0))
                elif fv and ft:
                    sv, st = self.eval_rep_item(second_id, depth + 1)
                    disjoint = (not sv or not st) or self._aabb_disjoint(self._mesh_aabb(fv), self._mesh_aabb(sv))
                    if disjoint:
                        verts, tris = (fv, ft) if (op == "DIFFERENCE" and sv and st) else ([], [])
                        if op == "DIFFERENCE" and (not sv or not st):
                            self._note_unsupported_bool(eid, etype, op, first_id, second_id, sec_type, "unsupported_solid_difference")
                    else:
                        reason = "unsupported_solid_difference" if op == "DIFFERENCE" else "unsupported_solid_intersection"
                        self._note_unsupported_bool(eid, etype, op, first_id, second_id, sec_type, reason)
            else:
                self._note_unsupported_bool(eid, etype, op, first_id, second_id, sec_type, "unsupported_boolean_op")

        elif etype == "IFCMAPPEDITEM" and len(args) >= 2:
            src_id = _parse_ref(args[0])
            tgt_id = _parse_ref(args[1])
            sent = self.entities.get(src_id)
            if sent and sent[0] == "IFCREPRESENTATIONMAP":
                sargs = _split_ifc_args(sent[1])
                orig_ax = _parse_ref(sargs[0]) if len(sargs) >= 1 else None
                mapped_rep = _parse_ref(sargs[1]) if len(sargs) >= 2 else None
                m_orig = self.get_axis2_matrix(orig_ax)
                m_tgt = self.get_cartesian_op_matrix(tgt_id)
                m_map = _mat4_mul(m_tgt, _mat4_rigid_inv(m_orig))
                rv, rt = self.eval_shape_representation(mapped_rep, depth + 1)
                if rv and rt:
                    verts, tris = _transform_mesh(rv, rt, m_map)

        elif etype == "IFCBOUNDINGBOX" and len(args) >= 4:
            corner = self.get_point(_parse_ref(args[0])) or (0.0, 0.0, 0.0)
            xd = (_parse_float(args[1], 0.0) or 0.0) * self.scale
            yd = (_parse_float(args[2], 0.0) or 0.0) * self.scale
            zd = (_parse_float(args[3], 0.0) or 0.0) * self.scale
            if xd > 1e-9 and yd > 1e-9 and zd > 1e-9:
                outer = [(corner[0], corner[1]), (corner[0] + xd, corner[1]), (corner[0] + xd, corner[1] + yd), (corner[0], corner[1] + yd)]
                mat = _mat4_from_axis2_3d((0.0, 0.0, corner[2]))
                verts, tris = self._build_extruded_solid(outer, [], (0.0, 0.0, 1.0), zd, mat)

        self._rep_item_cache[eid] = (verts, tris)
        return verts, tris

    def eval_shape_representation(self, sr_id, depth=0):
        """Evaluate an IFCSHAPEREPRESENTATION's Items list -> merged (verts, tris)."""
        if sr_id is None or depth > 12 or sr_id not in self.entities:
            return [], []
        ent = self.entities[sr_id]
        if ent[0] != "IFCSHAPEREPRESENTATION":
            return [], []
        args = _split_ifc_args(ent[1])
        item_ids = _parse_ref_list(args[3]) if len(args) >= 4 else _parse_ref_list(ent[1])
        verts, tris = [], []
        for iid in item_ids:
            iv, it = self.eval_rep_item(iid, depth + 1)
            if iv and it:
                base = len(verts)
                verts.extend(iv)
                tris.extend([(a + base, b + base, c + base) for a, b, c in it])
        return verts, tris

    def eval_product_shape(self, pds_id):
        """Evaluate IFCPRODUCTDEFINITIONSHAPE, prioritizing 3D 'Body' representations over 2D 'Axis'/'FootPrint'."""
        if pds_id is None or pds_id not in self.entities:
            return None
        ent = self.entities[pds_id]
        if ent[0] != "IFCPRODUCTDEFINITIONSHAPE":
            return None
        args = _split_ifc_args(ent[1])
        rep_ids = _parse_ref_list(args[2]) if len(args) >= 3 else _parse_ref_list(ent[1])
        primary_reps, fallback_reps = [], []
        for rid in rep_ids:
            rent = self.entities.get(rid)
            if not rent or rent[0] != "IFCSHAPEREPRESENTATION":
                continue
            rargs = _split_ifc_args(rent[1])
            rep_ident = (_parse_str(rargs[1], "") or "").upper() if len(rargs) >= 2 else ""
            rep_type = (_parse_str(rargs[2], "") or "").upper() if len(rargs) >= 3 else ""
            if rep_ident in {"AXIS", "FOOTPRINT", "COGM", "REFERENCE"} or rep_type in {"CURVE2D", "GEOMETRICCURVESET", "BOUNDINGBOX"}:
                fallback_reps.append(rid)
            else:
                primary_reps.append(rid)
        verts, tris = [], []
        for group in (primary_reps, fallback_reps):
            for rid in group:
                rv, rt = self.eval_shape_representation(rid)
                if rv and rt:
                    base = len(verts)
                    verts.extend(rv)
                    tris.extend([(a + base, b + base, c + base) for a, b, c in rt])
            if verts and tris:
                break
        return (verts, tris) if (verts and tris) else None
