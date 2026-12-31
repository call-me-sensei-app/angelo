# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Track 1 — Coupled Cascade Sub-Executors (Rest Key, BVH Clearance, Hair & Deform Armature)."""

import colorsys
import json
import math

from . import anchors as bary_anchors
from .cross_section_math import transfer_displacement_knn
from .spec import CHAR_BASE_KEY, MULTITIER_SKIRT_META_PROP

PARAM_BASE_META_PROP = "_angelo_param_base_v1"
ARM_BASE_META_PROP = "_angelo_arm_param_base_v1"
HAIR_REST_RGB_PROP = "_angelo_hair_rest_rgb_v1"
HAIR_HUE_NODE_NAME = "Angelo_HairHueShift"
_NON_DEFORM_TOKENS = ("mch-", "org-", "wgt-", "ctrl", "_ctrl", "root", "ik_", "_ik", "pole", "target")


def _is_linked_or_shared_data(obj, *, allow_multi_user=False):
    if obj is None or getattr(obj, "library", None) is not None or getattr(obj, "override_library", None) is not None:
        return True
    data = getattr(obj, "data", None)
    if data is None or getattr(data, "library", None) is not None or getattr(data, "override_library", None) is not None:
        return True
    if not allow_multi_user and getattr(data, "users", 1) > 1:
        return True
    return False


def has_owned_param_base(obj):
    """Return True iff ``obj`` carries an Angelo-owned ``_Angelo_ParamBase`` matching vertex count."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return False
    sk = getattr(obj.data, "shape_keys", None)
    if sk is None or CHAR_BASE_KEY not in sk.key_blocks:
        return False
    raw = obj.data.get(PARAM_BASE_META_PROP)
    if not isinstance(raw, str) or not raw:
        return False
    try:
        meta = json.loads(raw)
        return isinstance(meta, dict) and int(meta.get("n_verts", -1)) == len(obj.data.vertices)
    except ValueError:
        return False


def ensure_param_base(obj, stage=None):
    """Ensure owned immutable ``_Angelo_ParamBase`` rest key exists and return its world positions."""
    import numpy as np
    from ...refusal_codes import RefusalError

    mesh = obj.data
    n_v = len(mesh.vertices)
    if mesh.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
        if stage is not None and hasattr(stage, "track_id"):
            stage.track_id(mesh.shape_keys)
    sk = mesh.shape_keys.key_blocks.get(CHAR_BASE_KEY)
    if sk is not None and not has_owned_param_base(obj):
        raise RefusalError(
            f"Mesh '{obj.name}' already has an unowned shape key named '{CHAR_BASE_KEY}'; rename it before coupled sculpting.",
            code="VALIDATION",
        )
    if sk is None:
        try:
            from ...char_body_eval import eval_shape_key_rest_local
            init_local = eval_shape_key_rest_local(obj)
        except Exception:
            buf_init = np.empty(n_v * 3, dtype=np.float64)
            mesh.shape_keys.reference_key.data.foreach_get("co", buf_init)
            init_local = buf_init.reshape(n_v, 3)
        sk = obj.shape_key_add(name=CHAR_BASE_KEY, from_mix=False)
        sk.data.foreach_set("co", np.ascontiguousarray(init_local, dtype=np.float32).ravel())
        sk.value = 0.0
        sk.mute = True
        mesh[PARAM_BASE_META_PROP] = json.dumps({
            "uid": bary_anchors.ensure_param_uid(obj),
            "n_verts": n_v,
        }, separators=(",", ":"))
    buf = np.empty(n_v * 3, dtype=np.float64)
    sk.data.foreach_get("co", buf)
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    return buf.reshape(n_v, 3) @ mw[:3, :3].T + mw[:3, 3]


def _is_skirt_object(g_obj):
    if g_obj is None:
        return False
    if MULTITIER_SKIRT_META_PROP in g_obj or (g_obj.data is not None and MULTITIER_SKIRT_META_PROP in g_obj.data):
        return True
    for k in ("angelo_garment_pattern", "angelo_pattern_meta"):
        raw = g_obj.get(k) or (g_obj.data.get(k) if g_obj.data is not None else None)
        if raw and "SKIRT" in str(raw).upper():
            return True
    return "skirt" in g_obj.name.lower()


def _apply_bvh_clearance(g_new, body_new, body_tris, clearance_mm):
    """Normal-aware body clearance using BVHTree on actual body triangles (or KNN fallback)."""
    import numpy as np

    clr_m = max(0.001, float(clearance_mm or 3.0) / 1000.0)
    pushed = 0
    if body_tris is not None and len(body_tris) > 0:
        try:
            from mathutils import Vector
            from mathutils.bvhtree import BVHTree

            bvh = BVHTree.FromPolygons(body_new.tolist(), body_tris.tolist())
            for i in range(len(g_new)):
                p = Vector((float(g_new[i, 0]), float(g_new[i, 1]), float(g_new[i, 2])))
                loc, nor, _fi, _dist = bvh.find_nearest(p)
                if loc is None or nor is None or nor.length < 1e-8:
                    continue
                n_u = nor.normalized()
                signed = (p - loc).dot(n_u)
                if -0.06 <= signed < clr_m:
                    push = clr_m - signed
                    g_new[i, 0] += n_u.x * push
                    g_new[i, 1] += n_u.y * push
                    g_new[i, 2] += n_u.z * push
                    pushed += 1
            return pushed
        except Exception:
            pass
    cx, cy = float(np.median(body_new[:, 0])), float(np.median(body_new[:, 1]))
    bn_s = body_new[::max(1, len(body_new) // 1600)]
    z_tol = max(0.025, 0.025 * float(np.ptp(body_new[:, 2])))
    for i in range(len(g_new)):
        p = g_new[i]
        band = bn_s[np.abs(bn_s[:, 2] - p[2]) <= z_tol]
        if len(band) < 3:
            continue
        d2 = np.sum((band - p) ** 2, axis=1)
        q = band[int(np.argmin(d2))]
        r_p, r_q = math.hypot(p[0] - cx, p[1] - cy), math.hypot(q[0] - cx, q[1] - cy)
        if r_p < r_q + clr_m and math.sqrt(float(np.min(d2))) < clr_m * 3.0:
            rn = max(r_p, 1e-6)
            push = (r_q + clr_m) - r_p
            g_new[i, 0] += ((p[0] - cx) / rn) * push
            g_new[i, 1] += ((p[1] - cy) / rn) * push
            pushed += 1
    return pushed


def _cascade_garment(g_obj, body_old, body_new, *, body_tris=None, skirt_length_scale=1.0, clearance_mm=3.0, stage=None):
    import numpy as np

    if g_obj is None or g_obj.type != "MESH" or _is_linked_or_shared_data(g_obj) or len(g_obj.data.vertices) < 4:
        return None
    mw = np.asarray(g_obj.matrix_world, dtype=np.float64)
    if abs(float(np.linalg.det(mw[:3, :3]))) <= 1e-12:
        return None
    g_base = ensure_param_base(g_obj, stage=stage)
    g_new = transfer_displacement_knn(body_old, body_new, g_base, k=8)

    l_sc = float(skirt_length_scale or 1.0)
    is_skirt = _is_skirt_object(g_obj)
    if is_skirt and abs(l_sc - 1.0) > 1e-4:
        z_waist = float(g_new[:, 2].max())
        span = max(z_waist - float(g_new[:, 2].min()), 0.05)
        band_z = z_waist - 0.04 * span
        below = g_new[:, 2] < band_z
        if np.any(below):
            g_new[below, 2] = band_z - (band_z - g_new[below, 2]) * l_sc

    pushed = _apply_bvh_clearance(g_new, body_new, body_tris, clearance_mm)
    inv_mw = np.linalg.inv(mw)
    loc = g_new @ inv_mw[:3, :3].T + inv_mw[:3, 3]
    bary_anchors.write_local_verts_preserving_keys(g_obj.data, loc)
    return {"object": g_obj.name, "pushed_verts": int(pushed), "skirt_scaled": bool(is_skirt and abs(l_sc - 1.0) > 1e-4)}


def _derive_private_hair_mat(hair_obj, slot_idx, mat, stage):
    """Return an isolated private material safe for both staged commit (via derived_material) and direct mode."""
    import bpy

    slot = hair_obj.material_slots[slot_idx]
    if stage is not None:
        from ...action_materials import derived_material
        if mat in getattr(stage, "owned_ids", ()):
            base_name = f"{mat.name}_Hue"
            cand_name = base_name
            k = 1
            while bpy.data.materials.get(cand_name) is not None:
                cand_name = f"{base_name}_{k}"
                k += 1
            mat = derived_material(stage, mat, cand_name, "char_proportion_sculpt")
        else:
            mat = mat.copy()
            if hasattr(stage, "track_id"):
                stage.track_id(mat)
    elif getattr(mat, "users", 1) > 1:
        mat = mat.copy()
    slot.material = mat
    if slot.link == "DATA" and slot_idx < len(hair_obj.data.materials):
        hair_obj.data.materials[slot_idx] = mat
    return mat


def _apply_hair_hue_to_mat(mat, dh):
    """Non-compounding HSV hue shift (supports unlinked RGB + linked textured inputs + exact 0.0 reset)."""
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        return False
    rest_map = {}
    raw_rest = mat.get(HAIR_REST_RGB_PROP)
    if isinstance(raw_rest, str) and raw_rest:
        try:
            rest_map = json.loads(raw_rest)
        except ValueError:
            rest_map = {}
    changed = False
    for node in list(nt.nodes):
        if node.type not in ("BSDF_PRINCIPLED", "BSDF_TOON", "EMISSION"):
            continue
        inp = node.inputs.get("Base Color") or node.inputs.get("Color")
        if inp is None:
            continue
        if inp.is_linked:
            hsv = nt.nodes.get(HAIR_HUE_NODE_NAME)
            if hsv is None and abs(dh) > 1e-4:
                src_sock = inp.links[0].from_socket
                hsv = nt.nodes.new("ShaderNodeHueSaturation")
                hsv.name = HAIR_HUE_NODE_NAME
                hsv.location = (node.location.x - 180.0, node.location.y)
                nt.links.remove(inp.links[0])
                nt.links.new(src_sock, hsv.inputs["Color"])
                nt.links.new(hsv.outputs["Color"], inp)
            if hsv is not None:
                hsv.inputs["Hue"].default_value = (0.5 + dh) % 1.0
                changed = True
        elif hasattr(inp, "default_value"):
            key = f"{node.name}:{inp.name}"
            if key not in rest_map:
                if abs(dh) <= 1e-4:
                    continue
                rest_map[key] = [float(c) for c in inp.default_value[:4]]
            r0, g0, b0, a0 = rest_map[key][:4]
            if abs(dh) <= 1e-4:
                inp.default_value = (r0, g0, b0, a0)
            else:
                h, s, v = colorsys.rgb_to_hsv(r0, g0, b0)
                nr, ng, nb = colorsys.hsv_to_rgb((h + dh) % 1.0, s, v)
                inp.default_value = (nr, ng, nb, a0)
            changed = True
    if rest_map:
        mat[HAIR_REST_RGB_PROP] = json.dumps(rest_map, separators=(",", ":"))
    return changed


def _cascade_hair(hair_obj, body_old, body_new, *, hair_length_scale=1.0, hair_hue_shift=0.0, stage=None):
    import numpy as np

    if hair_obj is None or hair_obj.type != "MESH" or _is_linked_or_shared_data(hair_obj) or len(hair_obj.data.vertices) < 4:
        return None
    mw = np.asarray(hair_obj.matrix_world, dtype=np.float64)
    if abs(float(np.linalg.det(mw[:3, :3]))) <= 1e-12:
        return None
    h_base = ensure_param_base(hair_obj, stage=stage)
    h_new = transfer_displacement_knn(body_old, body_new, h_base, k=8)

    l_sc = max(0.35, min(2.0, float(hair_length_scale or 1.0)))
    if abs(l_sc - 1.0) > 1e-4:
        z_top, z_bot = float(h_new[:, 2].max()), float(h_new[:, 2].min())
        crown_cut = z_top - 0.28 * max(z_top - z_bot, 0.05)
        below = h_new[:, 2] < crown_cut
        if np.any(below):
            h_new[below, 2] = crown_cut - (crown_cut - h_new[below, 2]) * l_sc

    inv_mw = np.linalg.inv(mw)
    bary_anchors.write_local_verts_preserving_keys(hair_obj.data, h_new @ inv_mw[:3, :3].T + inv_mw[:3, 3])

    hue_applied = False
    dh = float(hair_hue_shift or 0.0)
    for si, slot in enumerate(hair_obj.material_slots):
        mat = slot.material
        if mat is None or not getattr(mat, "node_tree", None):
            continue
        has_prev = (HAIR_REST_RGB_PROP in mat) or (mat.node_tree.nodes.get(HAIR_HUE_NODE_NAME) is not None)
        if abs(dh) <= 1e-4 and not has_prev:
            continue
        priv = _derive_private_hair_mat(hair_obj, si, mat, stage)
        if _apply_hair_hue_to_mat(priv, dh):
            hue_applied = True
    return {"object": hair_obj.name, "hair_length_scale": round(l_sc, 3), "hue_shifted": hue_applied}


def _is_eligible_deform_bone(bone):
    if not getattr(bone, "use_deform", True):
        return False
    low = bone.name.lower()
    return not any(tok in low for tok in _NON_DEFORM_TOKENS)


def _cascade_armature(arm_obj, body_old, body_new, *, stage=None):
    """Non-compounding deform-only armature refit from immutable ``_angelo_arm_param_base_v1`` snapshot."""
    import bpy
    import numpy as np
    from mathutils import Vector
    from ...refusal_codes import RefusalError

    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None or not arm_obj.data.bones:
        return None
    if _is_linked_or_shared_data(arm_obj):
        raise RefusalError(f"Armature '{arm_obj.name}' is linked, overridden, or multi-user", code="UNSUPPORTED")
    if getattr(arm_obj, "hide_viewport", False):
        raise RefusalError(f"Armature '{arm_obj.name}' is hidden in viewport; unhide before rig cascade", code="VALIDATION")
    mw = np.asarray(arm_obj.matrix_world, dtype=np.float64)
    if abs(float(np.linalg.det(mw[:3, :3]))) <= 1e-12:
        raise RefusalError(f"Armature '{arm_obj.name}' has a singular transform", code="VALIDATION")
    inv_mw = np.linalg.inv(mw)

    scene = getattr(stage, "scene", None) or bpy.context.scene
    vl = getattr(stage, "view_layer", None) or bpy.context.view_layer
    if arm_obj.name not in scene.objects:
        return None

    prev_act = vl.objects.active
    prev_mode = prev_act.mode if prev_act is not None else "OBJECT"
    prev_sel = [o for o in scene.objects if o.select_get(view_layer=vl)]
    moved = 0
    if prev_act is not None and prev_mode != "OBJECT":
        with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=prev_act, object=prev_act):
            bpy.ops.object.mode_set(mode="OBJECT")
    vl.objects.active = arm_obj
    try:
        with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=arm_obj, object=arm_obj, selected_objects=[arm_obj]):
            res_ed = bpy.ops.object.mode_set(mode="EDIT")
            if "FINISHED" not in res_ed:
                raise RefusalError(f"Could not enter Edit Mode on armature '{arm_obj.name}'", code="INTERNAL_ERROR")
            raw_snap = arm_obj.data.get(ARM_BASE_META_PROP)
            snap = json.loads(raw_snap) if isinstance(raw_snap, str) and raw_snap else {}
            if not isinstance(snap, dict) or not snap:
                snap = {
                    eb.name: {
                        "head": [float(eb.head.x), float(eb.head.y), float(eb.head.z)],
                        "tail": [float(eb.tail.x), float(eb.tail.y), float(eb.tail.z)],
                        "roll": float(eb.roll),
                        "use_connect": bool(eb.use_connect),
                    }
                    for eb in arm_obj.data.edit_bones
                }
                arm_obj.data[ARM_BASE_META_PROP] = json.dumps(snap, separators=(",", ":"))

            eligible = [eb.name for eb in arm_obj.data.edit_bones if eb.name in snap and _is_eligible_deform_bone(eb)]
            if eligible:
                heads_w = np.array([mw[:3, :3] @ np.array(snap[n]["head"]) + mw[:3, 3] for n in eligible], dtype=np.float64)
                tails_w = np.array([mw[:3, :3] @ np.array(snap[n]["tail"]) + mw[:3, 3] for n in eligible], dtype=np.float64)
                new_h = transfer_displacement_knn(body_old, body_new, heads_w, k=8)
                new_t = transfer_displacement_knn(body_old, body_new, tails_w, k=8)
                for idx, bname in enumerate(eligible):
                    eb = arm_obj.data.edit_bones.get(bname)
                    if eb is None:
                        continue
                    hl = inv_mw[:3, :3] @ new_h[idx] + inv_mw[:3, 3]
                    tl = inv_mw[:3, :3] @ new_t[idx] + inv_mw[:3, 3]
                    if float(np.linalg.norm(tl - hl)) < 1e-4:
                        orig_vec = np.array(snap[bname]["tail"]) - np.array(snap[bname]["head"])
                        tl = hl + (orig_vec if float(np.linalg.norm(orig_vec)) > 1e-4 else np.array([0.0, 0.0, 0.02]))
                    eb.head = Vector(hl.tolist())
                    eb.tail = Vector(tl.tolist())
                    eb.roll = float(snap[bname]["roll"])
                    moved += 1
                for bname in eligible:
                    eb = arm_obj.data.edit_bones.get(bname)
                    if eb is not None and eb.parent is not None and eb.use_connect and eb.parent.name in eligible:
                        eb.parent.tail = eb.head.copy()
    finally:
        with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=arm_obj, object=arm_obj, selected_objects=[arm_obj]):
            if arm_obj.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
        for o in scene.objects:
            o.select_set(o in prev_sel, view_layer=vl)
        vl.objects.active = prev_act
        if prev_act is not None and prev_mode != "OBJECT":
            try:
                with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=prev_act, object=prev_act):
                    bpy.ops.object.mode_set(mode=prev_mode)
            except Exception:
                pass
    return {"armature": arm_obj.name, "bones_refit": int(moved)}
