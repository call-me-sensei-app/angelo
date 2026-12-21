# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Game UV Pro (Lightmap UV2, Texel Density Lock, Trim Sheets, ORM Packer) & Engine Preflight/Retarget/Pivot Painter."""

import json
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .pbr_bake_maps import ensure_uv_map, load_image_hw4, save_image_data
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    return getattr(context, "objects", {}).get(ref) or getattr(context, "aliases", {}).get(ref) or scene.objects.get(ref)


def _count_uv_chart_overlaps(aabbs, eps=1e-7):
    """Count strictly overlapping UV chart AABB pairs via X-axis sweep-and-prune."""
    if len(aabbs) < 2:
        return 0
    boxes = sorted(
        (min(float(a[0]), float(a[2])), min(float(a[1]), float(a[3])),
         max(float(a[0]), float(a[2])), max(float(a[1]), float(a[3])))
        for a in aabbs
    )
    overlaps = 0
    n = len(boxes)
    for i in range(n):
        u0, v0, u1, v1 = boxes[i]
        if (u1 - u0) <= eps or (v1 - v0) <= eps:
            continue
        for j in range(i + 1, n):
            bu0, bv0, bu1, bv1 = boxes[j]
            if bu0 >= u1 - eps:
                break
            if (bu1 - bu0) <= eps or (bv1 - bv0) <= eps:
                continue
            if bv0 < v1 - eps and v0 < bv1 - eps:
                overlaps += 1
    return overlaps


def _poly_uv_area(uvs):
    a = 0.0
    n = len(uvs)
    for i in range(n):
        x1, y1 = uvs[i]
        x2, y2 = uvs[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return abs(0.5 * a)


def apply_game_uv_kit(context, obj, operation):
    """Execute Lightmap UV2 Packing, Texel Density Equalization, Trim Sheet Mapping, or ORM Channel Packing."""
    _mesh(context, obj)
    p = operation["parameters"]
    op = p["operation"]
    tex_res = int(p["texture_resolution"])

    if op == "PACK_ORM_CHANNELS":
        layout = p["orm_layout"]
        packed = np.ones((tex_res, tex_res, 4), dtype=np.float32)
        slots = (
            ((0, p.get("roughness_image"), 0.5), (1, p.get("metallic_image"), 0.0), (2, p.get("ao_image"), 1.0))
            if layout == "RMA" else
            ((0, p.get("metallic_image"), 0.0), (1, p.get("roughness_image"), 0.5), (2, p.get("ao_image"), 1.0))
            if layout == "MRA" else
            ((0, p.get("ao_image"), 1.0), (1, p.get("roughness_image"), 0.5), (2, p.get("metallic_image"), 0.0))
        )
        for ch_idx, img_name, default_val in slots:
            if img_name and bpy.data.images.get(img_name) is not None:
                packed[..., ch_idx] = load_image_hw4(img_name, tex_res, tex_res)[..., 0]
            else:
                packed[..., ch_idx] = float(default_val)
        from .scene_checkpoint_ops import _canonical_obj_name
        base_nm = _canonical_obj_name(obj.name)
        img = save_image_data(f"{base_nm}_{layout}", packed, non_color=True, context=context)
        saved_p = None
        if p.get("output_path"):
            out_f = require_write_path(p["output_path"])
            if hasattr(context, "track_id") and hasattr(context, "extras"):
                context.extras.setdefault("v300_image_saves", []).append((img.name, str(out_f), packed))
            else:
                out_f.parent.mkdir(parents=True, exist_ok=True)
                img.filepath_raw = str(out_f)
                img.file_format = "PNG"
                img.save()
            saved_p = str(out_f)
        _update_stage(context)
        return _readback(obj, operation, game_uv_kit={"operation": op, "layout": layout, "image": img.name, "output_path": saved_p})

    ensure_uv_map(obj)
    if op == "TRIM_SHEET_SNAP":
        strips = max(2, int(p["trim_strips"]))
        s_idx = min(strips - 1, max(0, int(p["trim_strip_index"])))
        v0, v1 = s_idx / float(strips), (s_idx + 1) / float(strips)
        uv_layer = obj.data.uv_layers.active
        nl = len(obj.data.loops)
        if uv_layer is not None and nl > 0:
            uvs = np.empty(nl * 2, dtype=np.float32)
            uv_layer.data.foreach_get("uv", uvs)
            uvs = uvs.reshape(nl, 2)
            mn_u, mx_u = float(uvs[:, 0].min()), float(uvs[:, 0].max())
            mn_v, mx_v = float(uvs[:, 1].min()), float(uvs[:, 1].max())
            uvs[:, 0] = (uvs[:, 0] - mn_u) / max(1e-6, mx_u - mn_u)
            uvs[:, 1] = v0 + ((uvs[:, 1] - mn_v) / max(1e-6, mx_v - mn_v)) * (v1 - v0)
            uv_layer.data.foreach_set("uv", uvs.ravel())
            obj.data.update()
        _update_stage(context)
        return _readback(obj, operation, game_uv_kit={
            "operation": op, "trim_strips": strips, "strip_index": s_idx, "v_range": [round(v0, 4), round(v1, 4)],
        })

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()

    if op == "LIGHTMAP_UV2":
        # Group connected coplanar/low-angle faces into UV charts before GPU/C++ bit-packed occupancy packing.
        uv2 = bm.loops.layers.uv.get("UVMap_Lightmap") or bm.loops.layers.uv.new("UVMap_Lightmap")
        pad = float(p["lightmap_padding_px"]) / float(max(32, tex_res))
        faces = list(bm.faces)
        bm.faces.index_update()
        visited = [False] * len(faces)
        charts = []
        cos_thresh = 0.7071  # ~45 deg chart split
        for f in faces:
            if visited[f.index]:
                continue
            seed_n = f.normal.normalized() if f.normal.length > 1e-6 else Vector((0, 0, 1))
            stack, chart = [f], []
            visited[f.index] = True
            while stack:
                cur = stack.pop()
                chart.append(cur)
                for e in cur.edges:
                    if e.seam:
                        continue
                    for nf in e.link_faces:
                        if not visited[nf.index]:
                            nn = nf.normal.normalized() if nf.normal.length > 1e-6 else seed_n
                            if nn.dot(seed_n) >= cos_thresh:
                                visited[nf.index] = True
                                stack.append(nf)
            charts.append((seed_n, chart))
        proj_charts = []
        tri_uvs, island_offs = [], [0]
        for seed_n, chart in charts:
            t1 = seed_n.orthogonal().normalized()
            t2 = seed_n.cross(t1).normalized()
            c_faces = []
            for f in chart:
                pts = [(lp.vert.co.dot(t1), lp.vert.co.dot(t2)) for lp in f.loops]
                c_faces.append((f, pts))
                for k in range(1, len(pts) - 1):
                    tri_uvs.append([pts[0][0], pts[0][1], pts[k][0], pts[k][1], pts[k + 1][0], pts[k + 1][1]])
            proj_charts.append(c_faces)
            island_offs.append(len(tri_uvs))
        packed_backend = "SHELF"
        chart_aabbs = []
        from .gpu_sim_v31_bridge import run_uv_pack_native
        nat_pack = run_uv_pack_native(tri_uvs, island_offs, grid_res=min(256, max(64, tex_res // 4)),
                                      rotation_steps=4, margin=min(0.08, pad), allow_rotate=True) if tri_uvs else None
        if nat_pack is not None:
            xforms, _eff, packed_backend = nat_pack
            for idx, c_faces in enumerate(proj_charts):
                tx, ty, ang, sc = (float(xforms[idx, 0]), float(xforms[idx, 1]), float(xforms[idx, 2]), float(xforms[idx, 3]))
                ca, sa = math.cos(ang), math.sin(ang)
                f_us, f_vs = [], []
                for f, pts in c_faces:
                    for lp, (pu, pv) in zip(f.loops, pts):
                        u_val = tx + (pu * ca - pv * sa) * sc
                        v_val = ty + (pu * sa + pv * ca) * sc
                        lp[uv2].uv = (u_val, v_val)
                        f_us.append(u_val)
                        f_vs.append(v_val)
                if f_us and f_vs:
                    chart_aabbs.append((min(f_us), min(f_vs), max(f_us), max(f_vs)))
        else:
            n_c = max(1, len(proj_charts))
            cols = max(1, int(math.ceil(math.sqrt(n_c))))
            rows = max(1, int(math.ceil(n_c / float(cols))))
            cell_w = (1.0 - pad * (cols + 1)) / float(cols)
            cell_h = (1.0 - pad * (rows + 1)) / float(rows)
            for idx, c_faces in enumerate(proj_charts):
                r, c = divmod(idx, cols)
                u_base, v_base = pad + c * (cell_w + pad), pad + r * (cell_h + pad)
                all_p = [q for _f, pts in c_faces for q in pts]
                mn_u, mx_u = min(q[0] for q in all_p), max(q[0] for q in all_p)
                mn_v, mx_v = min(q[1] for q in all_p), max(q[1] for q in all_p)
                du, dv = max(1e-6, mx_u - mn_u), max(1e-6, mx_v - mn_v)
                f_us, f_vs = [], []
                for f, proj in c_faces:
                    for lp, (pu, pv) in zip(f.loops, proj):
                        u_val, v_val = u_base + ((pu - mn_u) / du) * cell_w, v_base + ((pv - mn_v) / dv) * cell_h
                        lp[uv2].uv = (u_val, v_val)
                        f_us.append(u_val)
                        f_vs.append(v_val)
                if f_us and f_vs:
                    chart_aabbs.append((min(f_us), min(f_vs), max(f_us), max(f_vs)))
        overlaps = _count_uv_chart_overlaps(chart_aabbs)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        _update_stage(context)
        return _readback(obj, operation, game_uv_kit={
            "operation": op, "uv_layer": "UVMap_Lightmap", "packed_charts": len(proj_charts),
            "padding_px": int(p["lightmap_padding_px"]), "overlaps_detected": overlaps,
            "backend": packed_backend,
        })

    uv_lay = bm.loops.layers.uv.active
    # EQUALIZE_TEXEL_DENSITY
    target_td = float(p["target_texel_density_px_per_m"])
    area_3d = sum(f.calc_area() for f in bm.faces)
    area_uv = sum(_poly_uv_area([(lp[uv_lay].uv.x, lp[uv_lay].uv.y) for lp in f.loops]) for f in bm.faces)
    cur_td = math.sqrt(max(1e-12, area_uv) / max(1e-12, area_3d)) * float(tex_res)
    scale_f = max(0.05, min(20.0, target_td / max(1e-4, cur_td)))
    for f in bm.faces:
        for lp in f.loops:
            lp[uv_lay].uv *= scale_f
    new_uv = area_uv * (scale_f * scale_f)
    new_td = math.sqrt(max(1e-12, new_uv) / max(1e-12, area_3d)) * float(tex_res)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    _update_stage(context)
    return _readback(obj, operation, game_uv_kit={
        "operation": op, "before_px_per_m": round(cur_td, 2),
        "after_px_per_m": round(new_td, 2), "scale_factor": round(scale_f, 4),
    })


_HUMANOID_BONE_MAPS = {
    "UE5_HUMANOID": {"Hips": "pelvis", "Spine": "spine_01", "Chest": "spine_03", "Neck": "neck_01", "Head": "head",
                     "UpperArm.L": "upperarm_l", "LowerArm.L": "lowerarm_l", "Hand.L": "hand_l",
                     "UpperArm.R": "upperarm_r", "LowerArm.R": "lowerarm_r", "Hand.R": "hand_r",
                     "Thigh.L": "thigh_l", "Shin.L": "calf_l", "Foot.L": "foot_l",
                     "Thigh.R": "thigh_r", "Shin.R": "calf_r", "Foot.R": "foot_r"},
    "UNITY_HUMANOID": {"Hips": "Hips", "Spine": "Spine", "Chest": "Chest", "Neck": "Neck", "Head": "Head",
                       "UpperArm.L": "LeftUpperArm", "LowerArm.L": "LeftLowerArm", "Hand.L": "LeftHand",
                       "UpperArm.R": "RightUpperArm", "LowerArm.R": "RightLowerArm", "Hand.R": "RightHand",
                       "Thigh.L": "LeftUpperLeg", "Shin.L": "LeftLowerLeg", "Foot.L": "LeftFoot",
                       "Thigh.R": "RightUpperLeg", "Shin.R": "RightLowerLeg", "Foot.R": "RightFoot"},
    "GODOT_HUMANOID": {"Hips": "Hips", "Spine": "Spine", "Chest": "UpperChest", "Neck": "Neck", "Head": "Head",
                       "UpperArm.L": "LeftUpperArm", "LowerArm.L": "LeftLowerArm", "Hand.L": "LeftHand",
                       "UpperArm.R": "RightUpperArm", "LowerArm.R": "RightLowerArm", "Hand.R": "RightHand",
                       "Thigh.L": "LeftUpperLeg", "Shin.L": "LeftLowerLeg", "Foot.L": "LeftFoot",
                       "Thigh.R": "RightUpperLeg", "Shin.R": "RightLowerLeg", "Foot.R": "RightFoot"},
    "VRM_HUMANOID": {"Hips": "hips", "Spine": "spine", "Chest": "chest", "Neck": "neck", "Head": "head",
                     "UpperArm.L": "leftUpperArm", "LowerArm.L": "leftLowerArm", "Hand.L": "leftHand",
                     "UpperArm.R": "rightUpperArm", "LowerArm.R": "rightLowerArm", "Hand.R": "rightHand",
                     "Thigh.L": "leftUpperLeg", "Shin.L": "leftLowerLeg", "Foot.L": "leftFoot",
                     "Thigh.R": "rightUpperLeg", "Shin.R": "rightLowerLeg", "Foot.R": "rightFoot"},
}


def _prune_max_bone_influences(obj, max_inf):
    """Enforce hard <= max_inf bone weights per vertex and renormalize cleanly (batched per group)."""
    pruned_verts = 0
    to_remove = {}
    for v in obj.data.vertices:
        if len(v.groups) <= max_inf:
            continue
        pairs = sorted([(g.group, g.weight) for g in v.groups], key=lambda x: -x[1])
        keep = pairs[:max_inf]
        for gid, _w in pairs[max_inf:]:
            to_remove.setdefault(gid, []).append(v.index)
        s = sum(w for _, w in keep)
        if s > 1e-6:
            for gid, w in keep:
                obj.vertex_groups[gid].add([v.index], w / s, "REPLACE")
        pruned_verts += 1
    for gid, vids in to_remove.items():
        obj.vertex_groups[gid].remove(vids)
    return pruned_verts


def apply_game_preflight_export(context, operation):
    """Run Game Engine Preflight Budget Gate, Auto-Fix, Humanoid Skeleton Retargeter, or Foliage Pivot Painter."""
    p = operation["parameters"]
    op = p["operation"]
    scene = context.scene
    targets = [o for h in p.get("target_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None]
    if not targets:
        targets = [o for o in scene.objects if o.type == "MESH"]

    if op == "RETARGET_SKELETON":
        arm = _resolve_obj(context, scene, p.get("armature")) or next((o for o in scene.objects if o.type == "ARMATURE"), None)
        if arm is None or arm.type != "ARMATURE":
            raise RefusalError("RETARGET_SKELETON requires an Armature in scene", code="VALIDATION")
        bmap = _HUMANOID_BONE_MAPS[p["target_profile"]]
        renamed = {}
        for bone in arm.data.bones:
            for src_k, dst_k in bmap.items():
                if bone.name.lower() == src_k.lower() or bone.name.lower().endswith(src_k.lower()):
                    renamed[bone.name] = dst_k
                    bone.name = dst_k
                    break
        if renamed and hasattr(context, "track_id") and hasattr(context, "extras"):
            arm_ref = p.get("armature") or arm.name
            context.extras.setdefault("v300_bone_renames", []).append((arm_ref, dict(renamed)))
        _update_stage(context)
        return {"operation": op, "profile": p["target_profile"], "armature": arm.name,
                "mapped_bones": len(renamed), "bone_map": renamed}

    if op == "BAKE_PIVOT_PAINTER":
        # Pack each mesh/island's world-space pivot XYZ + extent into vertex color attribute `Angelo_PivotPainter`
        baked = []
        for mo in targets:
            if mo.type != "MESH" or not mo.data.vertices:
                continue
            piv = mo.matrix_world.translation
            ext = max(0.01, max(mo.dimensions) if any(mo.dimensions) else 1.0)
            ca = mo.data.color_attributes.get("Angelo_PivotPainter") or mo.data.color_attributes.new(
                name="Angelo_PivotPainter", type="FLOAT_COLOR", domain="POINT",
            )
            nv = len(mo.data.vertices)
            cols = np.empty((nv, 4), dtype=np.float32)
            cols[:, 0] = (piv.x * 0.05) + 0.5
            cols[:, 1] = (piv.y * 0.05) + 0.5
            cols[:, 2] = (piv.z * 0.05) + 0.5
            cols[:, 3] = min(1.0, ext * 0.1)
            ca.data.foreach_set("color", cols.ravel())
            baked.append({"object": mo.name, "pivot": [round(float(x), 4) for x in piv], "extent_m": round(float(ext), 4)})
        _update_stage(context)
        return {"operation": op, "baked_objects": len(baked), "items": baked}

    # PREFLIGHT_AUDIT or AUTO_FIX_AND_EXPORT
    max_tris = int(p["max_triangles"])
    max_inf = int(p["max_bone_influences"])
    issues = []
    fixes = []
    total_tris = 0
    for mo in targets:
        if mo.type != "MESH":
            continue
        nt = sum(max(1, len(poly.vertices) - 2) for poly in mo.data.polygons)
        total_tris += nt
        over_inf = sum(1 for v in mo.data.vertices if len(v.groups) > max_inf)
        if over_inf > 0:
            issues.append({"object": mo.name, "code": "EXCESS_BONE_INFLUENCES", "verts": over_inf, "limit": max_inf})
            if op == "AUTO_FIX_AND_EXPORT":
                fixes.append({"object": mo.name, "pruned_verts": _prune_max_bone_influences(mo, max_inf)})
        if nt > 0 and not mo.data.uv_layers:
            issues.append({"object": mo.name, "code": "MISSING_UV"})
            if op == "AUTO_FIX_AND_EXPORT":
                ensure_uv_map(mo)
                fixes.append({"object": mo.name, "added_uv": True})
        if any(abs(s - 1.0) > 1e-3 for s in mo.scale):
            issues.append({"object": mo.name, "code": "UNAPPLIED_SCALE", "scale": [round(float(s), 4) for s in mo.scale]})

    if total_tris > max_tris:
        issues.append({"code": "OVER_TRI_BUDGET", "triangles": total_tris, "limit": max_tris})

    exported_report = None
    if op == "AUTO_FIX_AND_EXPORT" and p.get("output_dir"):
        od = require_write_path(p["output_dir"])
        rp = od / "game_preflight_report.json"
        payload = json.dumps({"profile": p["target_profile"], "total_tris": total_tris, "issues": issues, "fixes": fixes}, indent=2)
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v300_file_writes", []).append((str(rp), payload))
        else:
            od.mkdir(parents=True, exist_ok=True)
            rp.write_text(payload, encoding="utf-8")
        exported_report = str(rp)

    _update_stage(context)
    return {
        "operation": op, "profile": p["target_profile"], "total_triangles": total_tris,
        "within_budget": total_tris <= max_tris, "issue_count": len(issues),
        "issues": issues, "fixes": fixes, "report_path": exported_report,
    }
