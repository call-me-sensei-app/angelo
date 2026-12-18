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
        def _ch(img_name, default_val):
            if img_name and bpy.data.images.get(img_name) is not None:
                return load_image_hw4(img_name, tex_res, tex_res)[..., 0]
            return np.full((tex_res, tex_res), float(default_val), dtype=np.float32)

        ao = _ch(p.get("ao_image"), 1.0)
        rgh = _ch(p.get("roughness_image"), 0.5)
        met = _ch(p.get("metallic_image"), 0.0)
        layout = p["orm_layout"]
        packed = np.ones((tex_res, tex_res, 4), dtype=np.float32)
        if layout == "RMA":
            packed[..., 0], packed[..., 1], packed[..., 2] = rgh, met, ao
        elif layout == "MRA":
            packed[..., 0], packed[..., 1], packed[..., 2] = met, rgh, ao
        else:  # ORM
            packed[..., 0], packed[..., 1], packed[..., 2] = ao, rgh, met
        from .scene_checkpoint_ops import _canonical_obj_name
        base_nm = _canonical_obj_name(obj.name)
        img = save_image_data(f"{base_nm}_{layout}", packed, non_color=True, context=context)
        saved_p = None
        if p.get("output_path"):
            out_f = require_write_path(p["output_path"])
            if hasattr(context, "track_id") and hasattr(context, "extras"):
                context.extras.setdefault("v300_image_saves", []).append((img.name, str(out_f), packed.copy()))
            else:
                out_f.parent.mkdir(parents=True, exist_ok=True)
                img.filepath_raw = str(out_f)
                img.file_format = "PNG"
                img.save()
            saved_p = str(out_f)
        _update_stage(context)
        return _readback(obj, operation, game_uv_kit={"operation": op, "layout": layout, "image": img.name, "output_path": saved_p})

    ensure_uv_map(obj)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()

    if op == "LIGHTMAP_UV2":
        # Create dedicated non-overlapping pixel-padded UVMap_Lightmap via deterministic box-projection shelf packing
        uv2 = bm.loops.layers.uv.get("UVMap_Lightmap") or bm.loops.layers.uv.new("UVMap_Lightmap")
        pad = float(p["lightmap_padding_px"]) / float(max(32, tex_res))
        faces = list(bm.faces)
        n_f = max(1, len(faces))
        cols = max(1, int(math.ceil(math.sqrt(n_f))))
        rows = max(1, int(math.ceil(n_f / float(cols))))
        cell_w = (1.0 - pad * (cols + 1)) / float(cols)
        cell_h = (1.0 - pad * (rows + 1)) / float(rows)
        chart_aabbs = []
        for idx, f in enumerate(faces):
            r, c = divmod(idx, cols)
            u_base = pad + c * (cell_w + pad)
            v_base = pad + r * (cell_h + pad)
            n = f.normal.normalized() if f.normal.length > 1e-6 else Vector((0, 0, 1))
            t1 = n.orthogonal().normalized()
            t2 = n.cross(t1).normalized()
            proj = [(lp.vert.co.dot(t1), lp.vert.co.dot(t2)) for lp in f.loops]
            mn_u, mx_u = min(q[0] for q in proj), max(q[0] for q in proj)
            mn_v, mx_v = min(q[1] for q in proj), max(q[1] for q in proj)
            du, dv = max(1e-6, mx_u - mn_u), max(1e-6, mx_v - mn_v)
            f_us, f_vs = [], []
            for lp, (pu, pv) in zip(f.loops, proj):
                u_val = u_base + ((pu - mn_u) / du) * cell_w
                v_val = v_base + ((pv - mn_v) / dv) * cell_h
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
            "operation": op, "uv_layer": "UVMap_Lightmap", "packed_charts": len(faces),
            "padding_px": int(p["lightmap_padding_px"]), "overlaps_detected": overlaps,
        })

    uv_lay = bm.loops.layers.uv.active
    if op == "EQUALIZE_TEXEL_DENSITY":
        target_td = float(p["target_texel_density_px_per_m"])
        area_3d = sum(f.calc_area() for f in bm.faces)
        area_uv = sum(_poly_uv_area([(lp[uv_lay].uv.x, lp[uv_lay].uv.y) for lp in f.loops]) for f in bm.faces)
        cur_td = math.sqrt(max(1e-12, area_uv) / max(1e-12, area_3d)) * float(tex_res)
        scale_f = max(0.05, min(20.0, target_td / max(1e-4, cur_td)))
        for f in bm.faces:
            for lp in f.loops:
                lp[uv_lay].uv *= scale_f
        new_uv = sum(_poly_uv_area([(lp[uv_lay].uv.x, lp[uv_lay].uv.y) for lp in f.loops]) for f in bm.faces)
        new_td = math.sqrt(max(1e-12, new_uv) / max(1e-12, area_3d)) * float(tex_res)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        _update_stage(context)
        return _readback(obj, operation, game_uv_kit={
            "operation": op, "before_px_per_m": round(cur_td, 2),
            "after_px_per_m": round(new_td, 2), "scale_factor": round(scale_f, 4),
        })

    # TRIM_SHEET_SNAP
    strips = max(2, int(p["trim_strips"]))
    s_idx = min(strips - 1, max(0, int(p["trim_strip_index"])))
    v0 = s_idx / float(strips)
    v1 = (s_idx + 1) / float(strips)
    all_u = [lp[uv_lay].uv.x for f in bm.faces for lp in f.loops]
    all_v = [lp[uv_lay].uv.y for f in bm.faces for lp in f.loops]
    if not all_u or not all_v:
        bm.free()
        _update_stage(context)
        return _readback(obj, operation, game_uv_kit={"operation": op, "trim_strips": strips, "strip_index": s_idx, "v_range": [round(v0, 4), round(v1, 4)]})
    mn_u, mx_u = min(all_u), max(all_u)
    mn_v, mx_v = min(all_v), max(all_v)
    du, dv = max(1e-6, mx_u - mn_u), max(1e-6, mx_v - mn_v)
    for f in bm.faces:
        for lp in f.loops:
            nu = (lp[uv_lay].uv.x - mn_u) / du
            nv = v0 + ((lp[uv_lay].uv.y - mn_v) / dv) * (v1 - v0)
            lp[uv_lay].uv = (nu, nv)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    _update_stage(context)
    return _readback(obj, operation, game_uv_kit={
        "operation": op, "trim_strips": strips, "strip_index": s_idx, "v_range": [round(v0, 4), round(v1, 4)],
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
    """Enforce hard <= max_inf bone weights per vertex and renormalize cleanly."""
    pruned_verts = 0
    for v in obj.data.vertices:
        if len(v.groups) <= max_inf:
            continue
        pairs = sorted([(g.group, g.weight) for g in v.groups], key=lambda x: -x[1])
        keep = pairs[:max_inf]
        drop = pairs[max_inf:]
        for gid, _w in drop:
            obj.vertex_groups[gid].remove([v.index])
        s = sum(w for _, w in keep)
        if s > 1e-6:
            for gid, w in keep:
                obj.vertex_groups[gid].add([v.index], w / s, "REPLACE")
        pruned_verts += 1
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
