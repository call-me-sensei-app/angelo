# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 lifecycle, auto-discovery, shape-key/texture-preserving overlay & ops for Through-Bangs Transparency."""

from __future__ import annotations

import json
import math
import uuid

import numpy as np

from ... import material_display_sync
from ...anime_char_shaders import srgb_to_linear_rgba
from ...engine_asset_ops import get_gn_input, set_gn_input
from .camera_flatten_math import CAMERA_FLATTEN_MOD_NAME
from .camera_flatten_nodes import socket_id_map
from .camera_flatten_ops import (
    _find_head_arm_and_bone_extended,
    _object_rest_matrix_world,
    _resolve_best_primary_for_fresh_setup,
)
from .rig_helpers import purge_orphan_datablock, safe_json_prop
from .through_bangs_math import (
    THROUGH_BANGS_ALPHA_ATTR,
    THROUGH_BANGS_HAIR_COL_PROP,
    THROUGH_BANGS_META_PROP,
    THROUGH_BANGS_MOD_NAME,
    THROUGH_BANGS_NG_NAME,
    THROUGH_BANGS_OVERLAY_PROP,
    THROUGH_BANGS_PARTS,
    THROUGH_BANGS_ROLE_PROP,
    THROUGH_BANGS_UID_PROP,
    is_bangs_hair_name,
    is_eye_lash_brow_name,
    match_overlay_part_name,
)
from .through_bangs_nodes import (
    configure_through_bangs_modifier,
    keep_through_bangs_modifier_last,
    patch_through_bangs_modifier_inputs,
    read_live_through_bangs_state,
)

_SUBDIV_MOD_NAME = "Angelo_ThroughBangs_Subdiv"
_NON_EYE_SLOT_WORDS = frozenset({"skin", "body", "face", "head", "hair", "cloth", "shirt", "dress", "pants", "shoes"})


def is_through_bangs_helper(obj) -> bool:
    """Return True for Angelo-managed Through-Bangs overlay, pivot, or hair-proxy helper objects."""
    if obj is None:
        return False
    return (THROUGH_BANGS_OVERLAY_PROP in obj) or (THROUGH_BANGS_ROLE_PROP in obj)


def _primary_collection(scene, obj):
    cols = getattr(obj, "users_collection", None)
    if cols:
        return cols[0]
    return scene.collection


def _is_duplicated_tb_primary(scene, primary_obj, meta: dict) -> bool:
    """Return True if another primary in ``scene`` already owns ``meta['setup_uid']`` (Shift+D duplicate)."""
    uid = str((meta or {}).get("setup_uid") or "")
    if not uid or scene is None:
        return False
    for other in scene.objects:
        if other == primary_obj:
            continue
        om = safe_json_prop(other, THROUGH_BANGS_META_PROP)
        if om and str(om.get("setup_uid") or "") == uid:
            return True
    return False


def _find_owned_object(scene, name: str | None, uid: str, role: str):
    """Resolve an existing helper object ONLY if its ownership UID + role match ``(uid, role)``."""
    if not name or not uid or scene is None:
        return None
    obj = scene.objects.get(str(name))
    if obj is None:
        return None
    if str(obj.get(THROUGH_BANGS_UID_PROP, "") or "") != uid:
        return None
    stored_role = str(obj.get(THROUGH_BANGS_ROLE_PROP, "") or "")
    if stored_role and stored_role != role:
        return None
    return obj


def _same_rig_or_family(scene, a, b) -> bool:
    if a is None or b is None or a == b:
        return False
    arm_a, _ = _find_head_arm_and_bone_extended(a)
    arm_b, _ = _find_head_arm_and_bone_extended(b)
    if arm_a is not None and arm_b is not None and arm_a == arm_b:
        return True
    if a.parent == b or b.parent == a:
        return True
    if a.parent is not None and a.parent == b.parent:
        return True
    # Check ancestor chain (e.g., Stylized Hair root Empty parented to Head/Armature)
    cur = b.parent
    hops = 0
    while cur is not None and hops < 8:
        if cur == a or (arm_a is not None and cur == arm_a):
            return True
        if str(cur.get("angelo_hair_scalp_ref") or "") == a.name:
            return True
        spec_raw = cur.get("angelo_hair_spec_json")
        if isinstance(spec_raw, str) and a.name in spec_raw:
            return True
        cur = cur.parent
        hops += 1
    if str(b.get("angelo_hair_scalp_ref") or "") == a.name or str(a.get("angelo_hair_scalp_ref") or "") == b.name:
        return True
    return False


def _find_family_meshes(scene, primary_obj, predicate, *, exclude=()) -> list:
    """Strictly character-scoped auto-discovery (never grabs unrelated characters across the scene)."""
    excl = {o for o in exclude if o is not None}
    hits = []
    for cand in scene.objects:
        if cand in excl or cand.type != "MESH" or cand.data is None:
            continue
        if THROUGH_BANGS_OVERLAY_PROP in cand or str(cand.get(THROUGH_BANGS_ROLE_PROP, "")) in ("overlay", "hair_proxy"):
            continue
        if cand.hide_viewport and cand.hide_render:
            continue
        if not predicate(cand):
            continue
        if _same_rig_or_family(scene, primary_obj, cand):
            hits.append(cand)
    hits.sort(key=lambda o: len(o.data.polygons), reverse=True)
    return hits


def _collect_descendant_meshes(scene, root_obj) -> list:
    """Collect all visible MESH descendants of a Stylized Hair / character root Empty or object."""
    if root_obj is None:
        return []
    if root_obj.type == "MESH":
        return [root_obj]
    found = []
    for cand in scene.objects:
        if cand.type != "MESH" or cand.data is None:
            continue
        if THROUGH_BANGS_OVERLAY_PROP in cand or str(cand.get(THROUGH_BANGS_ROLE_PROP, "")) in ("overlay", "hair_proxy"):
            continue
        if cand.hide_viewport and cand.hide_render:
            continue
        cur = cand.parent
        hops = 0
        while cur is not None and hops < 8:
            if cur == root_obj:
                found.append(cand)
                break
            cur = cur.parent
            hops += 1
    return found


def _is_hair_candidate(obj) -> bool:
    if obj.get("angelo_hair_wall") or obj.get("angelo_hair_highlight") or obj.get("angelo_hair_spec_json"):
        return True
    if is_bangs_hair_name(obj.name):
        return True
    for vg in getattr(obj, "vertex_groups", ()):
        if vg.name.lower() in ("bangs", "side_l", "side_r", "back"):
            return True
    if obj.data is not None:
        for mat in getattr(obj.data, "materials", ()):
            if mat is not None and is_bangs_hair_name(mat.name):
                return True
    return False


def _is_eye_candidate(obj) -> bool:
    if "angelo_cornea_eye_v1" in obj:
        return True
    if is_eye_lash_brow_name(obj.name):
        return True
    for vg in getattr(obj, "vertex_groups", ()):
        if match_overlay_part_name(vg.name, "EYES_AND_BROWS"):
            return True
    if obj.data is not None:
        for mat in getattr(obj.data, "materials", ()):
            if mat is not None and match_overlay_part_name(mat.name, "EYES_AND_BROWS"):
                return True
    return False


def _is_dedicated_eye_mesh(obj, parts: str) -> bool:
    """Return True ONLY when ``obj`` is positively a dedicated eye/lash/brow mesh (never a full body/head mesh)."""
    mesh = getattr(obj, "data", None)
    if mesh is None:
        return False
    if "angelo_cornea_eye_v1" in obj:
        return parts == "EYES_AND_BROWS"
    # Reject if any material slot clearly belongs to skin/body/head/hair/clothing
    for mat in getattr(mesh, "materials", ()):
        if mat is None:
            continue
        low = mat.name.lower()
        if any(w in low for w in _NON_EYE_SLOT_WORDS) and not match_overlay_part_name(mat.name, "EYES_AND_BROWS"):
            return False
    if parts == "LASHES_ONLY":
        return match_overlay_part_name(obj.name, "LASHES_ONLY")
    if parts == "LASHES_BROWS":
        return is_eye_lash_brow_name(obj.name) and len(mesh.polygons) <= 4000
    return is_eye_lash_brow_name(obj.name) and len(mesh.polygons) <= 8000


def _select_overlay_polygon_indices(eye_obj, parts: str) -> list[int]:
    """Select polygon indices on ``eye_obj`` matching ``parts`` (lashes/brows/eyes) without ever capturing a full body."""
    mesh = eye_obj.data
    if mesh is None or not len(mesh.polygons):
        return []
    matched_vgs = {
        vg.index for vg in getattr(eye_obj, "vertex_groups", ())
        if match_overlay_part_name(vg.name, parts)
    }
    matched_mats = {
        idx for idx, mat in enumerate(mesh.materials)
        if mat is not None and match_overlay_part_name(mat.name, parts)
    }
    matched_verts = set()
    if matched_vgs:
        for v in mesh.vertices:
            for g in v.groups:
                if g.group in matched_vgs and g.weight > 0.25:
                    matched_verts.add(v.index)
                    break

    chosen = []
    for p in mesh.polygons:
        if matched_mats and p.material_index in matched_mats:
            chosen.append(p.index)
        elif matched_verts and any(vi in matched_verts for vi in p.vertices):
            chosen.append(p.index)
    if chosen:
        return chosen
    if _is_dedicated_eye_mesh(eye_obj, parts):
        return list(range(len(mesh.polygons)))
    return []


def _select_hair_polygon_indices(mesh) -> list[int]:
    """Select polygons belonging to hair material slots on a single-mesh character (e.g. merged VRoid/VRM)."""
    if mesh is None or not len(mesh.polygons):
        return []
    hair_mats = {
        idx for idx, mat in enumerate(mesh.materials)
        if mat is not None and is_bangs_hair_name(mat.name)
    }
    if not hair_mats:
        return []
    return [p.index for p in mesh.polygons if p.material_index in hair_mats]


def _extract_source_color_and_alpha(mat):
    """Inspect a source Blender material for its Base Color image/color and Alpha image (e.g. VRoid lash cards)."""
    base_img, alpha_img = None, None
    base_col = None
    uv_name = ""
    if mat is None or not getattr(mat, "use_nodes", False) or mat.node_tree is None:
        return base_col, base_img, alpha_img, uv_name
    nodes = mat.node_tree.nodes

    def _trace_image(sock, depth=0):
        if sock is None or not sock.is_linked or depth > 6:
            return None, ""
        nd = sock.links[0].from_node
        if nd.type == "TEX_IMAGE" and getattr(nd, "image", None) is not None:
            uv_n = ""
            vec_in = nd.inputs.get("Vector")
            if vec_in is not None and vec_in.is_linked:
                v_nd = vec_in.links[0].from_node
                if v_nd.type == "UVMAP":
                    uv_n = str(getattr(v_nd, "uv_map", "") or "")
            return nd.image, uv_n
        for inp in getattr(nd, "inputs", ()):
            if inp.is_linked and inp.name in ("Color", "Color1", "A", "Base Color", "Value", "Fac"):
                img, uv_n = _trace_image(inp, depth + 1)
                if img is not None:
                    return img, uv_n
        return None, ""

    for nd in nodes:
        if nd.type == "BSDF_PRINCIPLED":
            bc = nd.inputs.get("Base Color")
            if bc is not None:
                if bc.is_linked:
                    base_img, uv_name = _trace_image(bc)
                else:
                    c = bc.default_value
                    base_col = (float(c[0]), float(c[1]), float(c[2]), 1.0)
            al = nd.inputs.get("Alpha")
            if al is not None and al.is_linked:
                alpha_img, a_uv = _trace_image(al)
                if not uv_name and a_uv:
                    uv_name = a_uv
            break
        if nd.type == "GROUP" and "Base Color" in nd.inputs:
            bc = nd.inputs["Base Color"]
            if bc.is_linked:
                base_img, uv_name = _trace_image(bc)
            else:
                c = bc.default_value
                base_col = (float(c[0]), float(c[1]), float(c[2]), 1.0)
        if nd.type == "EMISSION" and "Color" in nd.inputs and base_col is None and base_img is None:
            bc = nd.inputs["Color"]
            if bc.is_linked:
                base_img, uv_name = _trace_image(bc)
            else:
                c = bc.default_value
                base_col = (float(c[0]), float(c[1]), float(c[2]), 1.0)
    # Also detect MixShader(Transparent, ...) alpha masks (standard VRM / MToon ShaderNodeMixShader graphs!)
    if alpha_img is None:
        for nd in nodes:
            if nd.type == "MIX_SHADER":
                has_transp = any(
                    inp.is_linked and inp.links[0].from_node.type == "BSDF_TRANSPARENT"
                    for inp in nd.inputs[1:3]
                )
                if has_transp and nd.inputs[0].is_linked:
                    alpha_img, a_uv = _trace_image(nd.inputs[0])
                    if not uv_name and a_uv:
                        uv_name = a_uv
                    if alpha_img is not None:
                        break
    return base_col, base_img, alpha_img, uv_name


def _build_through_bangs_material(
    name: str,
    color_lin: tuple[float, float, float, float],
    *,
    uid: str,
    source_mat=None,
    use_tint_override: bool = False,
    existing_mat=None,
):
    """Build EEVEE Next + Cycles camera-ray-only transparent/emissive overlay material preserving textures & alpha cutouts."""
    import bpy

    can_reuse = (
        existing_mat is not None
        and existing_mat.name in bpy.data.materials
        and str(existing_mat.get(THROUGH_BANGS_UID_PROP, "") or "") == uid
    )
    mat = existing_mat if can_reuse else bpy.data.materials.new(name)
    mat[THROUGH_BANGS_UID_PROP] = uid
    mat[THROUGH_BANGS_ROLE_PROP] = "overlay_material"
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()

    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = True
    mat.use_backface_culling = False

    src_col, src_img, src_alpha_img, uv_name = _extract_source_color_and_alpha(source_mat)
    eff_col = color_lin if use_tint_override else (src_col or color_lin)

    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.name = attr.label = "ThroughBangsAlpha"
    attr.attribute_name = THROUGH_BANGS_ALPHA_ATTR
    attr.location = (-780, 180)

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.name = lp.label = "CameraRayOnly"
    lp.location = (-780, -40)

    gate = tree.nodes.new("ShaderNodeMath")
    gate.name = gate.label = "CameraAlphaGate"
    gate.operation = "MULTIPLY"
    gate.use_clamp = True
    gate.location = (-500, 100)
    tree.links.new(attr.outputs["Fac"], gate.inputs[0])
    tree.links.new(lp.outputs["Is Camera Ray"], gate.inputs[1])

    alpha_out = gate.outputs["Value"]
    uv_node = None
    if (src_img is not None or src_alpha_img is not None) and uv_name:
        uv_node = tree.nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = uv_name
        uv_node.location = (-1040, -280)

    tex_color_out = None
    tex_alpha_out = None
    if src_img is not None and not use_tint_override:
        t_nd = tree.nodes.new("ShaderNodeTexImage")
        t_nd.name = t_nd.label = "SourceOverlayTex"
        t_nd.image = src_img
        t_nd.location = (-780, -300)
        if uv_node is not None:
            tree.links.new(uv_node.outputs["UV"], t_nd.inputs["Vector"])
        tex_color_out = t_nd.outputs["Color"]
        if src_alpha_img is None or src_alpha_img == src_img:
            tex_alpha_out = t_nd.outputs["Alpha"]
    if src_alpha_img is not None and tex_alpha_out is None:
        a_nd = tree.nodes.new("ShaderNodeTexImage")
        a_nd.name = a_nd.label = "SourceOverlayAlpha"
        a_nd.image = src_alpha_img
        a_nd.location = (-780, -560)
        if uv_node is not None:
            tree.links.new(uv_node.outputs["UV"], a_nd.inputs["Vector"])
        tex_alpha_out = a_nd.outputs["Alpha"]

    if tex_alpha_out is not None:
        al_mul = tree.nodes.new("ShaderNodeMath")
        al_mul.name = al_mul.label = "CutoutAlphaGate"
        al_mul.operation = "MULTIPLY"
        al_mul.use_clamp = True
        al_mul.location = (-260, 100)
        tree.links.new(alpha_out, al_mul.inputs[0])
        tree.links.new(tex_alpha_out, al_mul.inputs[1])
        alpha_out = al_mul.outputs["Value"]

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.name = transp.label = "ClearPass"
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (-260, -100)

    emit = tree.nodes.new("ShaderNodeEmission")
    emit.name = emit.label = "OverlayColor"
    emit.inputs["Color"].default_value = eff_col
    emit.inputs["Strength"].default_value = 0.90
    emit.location = (-260, -300)
    if tex_color_out is not None:
        tree.links.new(tex_color_out, emit.inputs["Color"])

    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.name = mix.label = "ThroughBangsMix"
    mix.location = (60, -60)
    tree.links.new(alpha_out, mix.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], mix.inputs[1])
    tree.links.new(emit.outputs["Emission"], mix.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.name = out.label = "Material Output"
    out.location = (320, -60)
    tree.links.new(mix.outputs["Shader"], out.inputs["Surface"])

    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def _build_overlay_mesh_from_subset(source_obj, poly_indices: list[int], mesh_name: str, *, uid: str, existing_mesh=None):
    """Extract subset faces preserving UVs, deform layers, per-face material slots, and exact source vertex indices."""
    import bmesh
    import bpy

    src_mesh = source_obj.data
    keep_polys = set(poly_indices)
    bm = bmesh.new()
    src_vidx_list: list[int] = []
    max_edge_len = 0.0
    used_mat_slots: list[int] = []
    try:
        bm.from_mesh(src_mesh)
        bm.verts.ensure_lookup_table()
        idx_layer = bm.verts.layers.int.new("angelo_src_vidx")
        for v in bm.verts:
            v[idx_layer] = v.index
        bm.faces.ensure_lookup_table()
        drop = [f for f in bm.faces if f.index not in keep_polys]
        if drop:
            bmesh.ops.delete(bm, geom=drop, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        bm.verts.ensure_lookup_table()
        src_vidx_list = [int(v[idx_layer]) for v in bm.verts]
        bm.verts.layers.int.remove(idx_layer)

        # Compactly remap used material indices while preserving multi-material assignments
        seen_slots: dict[int, int] = {}
        for f in bm.faces:
            smi = int(f.material_index)
            if smi not in seen_slots:
                seen_slots[smi] = len(used_mat_slots)
                used_mat_slots.append(smi)
            f.material_index = seen_slots[smi]
        for e in bm.edges:
            el = float(e.calc_length())
            if el > max_edge_len:
                max_edge_len = el

        can_reuse = (
            existing_mesh is not None
            and existing_mesh.name in bpy.data.meshes
            and existing_mesh.users <= 1
            and str(existing_mesh.get(THROUGH_BANGS_UID_PROP, "") or "") == uid
        )
        mesh = existing_mesh if can_reuse else bpy.data.meshes.new(mesh_name)
        mesh[THROUGH_BANGS_UID_PROP] = uid
        mesh[THROUGH_BANGS_ROLE_PROP] = "overlay_mesh"
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.shade_smooth()
    return mesh, src_vidx_list, used_mat_slots, max_edge_len


def _copy_camera_flatten_modifier(src_mod, dst_obj) -> None:
    """Copy ``Angelo_CameraFlatten_GN`` inputs onto ``dst_obj`` using Blender 5.3 GN socket helpers (never mod.keys())."""
    if src_mod is None or src_mod.type != "NODES" or src_mod.node_group is None:
        return
    ng = src_mod.node_group
    sids = socket_id_map(ng)
    dst_m = dst_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
    if dst_m is None or dst_m.type != "NODES":
        if dst_m is not None:
            dst_obj.modifiers.remove(dst_m)
        dst_m = dst_obj.modifiers.new(CAMERA_FLATTEN_MOD_NAME, "NODES")
    dst_m.node_group = ng
    for sid in sids.values():
        val = get_gn_input(src_mod, sid)
        set_gn_input(dst_m, sid, val)
    dst_m.show_viewport = bool(src_mod.show_viewport)
    dst_m.show_render = bool(src_mod.show_render)
    if hasattr(dst_m, "use_pin_to_last"):
        dst_m.use_pin_to_last = False


def sync_overlay_camera_flatten_from_source(scene, primary_obj) -> None:
    """Keep any owned Through-Bangs overlay's CameraFlatten modifier synced BEFORE ``Angelo_ThroughBangs_GN``."""
    if scene is None or primary_obj is None:
        return
    meta = safe_json_prop(primary_obj, THROUGH_BANGS_META_PROP)
    if not meta:
        return
    uid = str(meta.get("setup_uid") or "")
    ov_obj = _find_owned_object(scene, meta.get("overlay_object"), uid, "overlay")
    eye_obj = scene.objects.get(str(meta.get("eye_object") or ""))
    if ov_obj is None or eye_obj is None:
        return
    src_cf = eye_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME) or primary_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
    if src_cf is not None and src_cf.type == "NODES" and src_cf.node_group is not None:
        _copy_camera_flatten_modifier(src_cf, ov_obj)
    else:
        old_cf = ov_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
        if old_cf is not None:
            ov_obj.modifiers.remove(old_cf)
    keep_through_bangs_modifier_last(ov_obj)
    ov_obj.update_tag()


def _sync_overlay_rig_and_shapekeys(
    source_obj,
    overlay_obj,
    src_vidx_list: list[int],
    *,
    max_edge_len: float = 0.0,
    is_hair_proxy: bool = False,
) -> None:
    """Copy exact O(N) vertex groups, Shape Keys + pure-C drivers, full transforms, and deformation modifiers."""
    from mathutils import Matrix

    # 1. Vertex groups: exact O(N) mapping via preserved source vertex indices
    src_mesh = source_obj.data
    for vg in list(overlay_obj.vertex_groups):
        overlay_obj.vertex_groups.remove(vg)
    if source_obj.vertex_groups and src_vidx_list:
        dst_vgs = [overlay_obj.vertex_groups.new(name=vg.name) for vg in source_obj.vertex_groups]
        n_src = len(src_mesh.vertices)
        for d_idx, s_idx in enumerate(src_vidx_list):
            if 0 <= s_idx < n_src:
                for g in src_mesh.vertices[s_idx].groups:
                    if 0 <= g.group < len(dst_vgs) and g.weight > 0.0:
                        dst_vgs[g.group].add([d_idx], float(g.weight), "REPLACE")

    # 2. Shape Keys + Pure-C AVERAGE RNA drivers (tracks blinking, ARKit 52, VRM/MMD expressions & 2D-Look Cheats!)
    if overlay_obj.data.shape_keys is not None:
        overlay_obj.shape_key_clear()
    src_sk = getattr(source_obj.data, "shape_keys", None)
    if src_sk is not None and len(src_sk.key_blocks) > 1 and src_vidx_list:
        n_src = len(src_mesh.vertices)
        for kb_idx, src_kb in enumerate(src_sk.key_blocks):
            dst_kb = overlay_obj.shape_key_add(name=src_kb.name, from_mix=False)
            dst_kb.slider_min = src_kb.slider_min
            dst_kb.slider_max = src_kb.slider_max
            dst_kb.value = src_kb.value
            dst_kb.mute = src_kb.mute
            for d_i, s_i in enumerate(src_vidx_list):
                if 0 <= s_i < n_src and d_i < len(dst_kb.data):
                    dst_kb.data[d_i].co = src_kb.data[s_i].co.copy()
            if kb_idx > 0:
                fcu = dst_kb.driver_add("value")
                drv = fcu.driver
                drv.type = "AVERAGE"
                var = drv.variables.new()
                var.name = "sk"
                var.type = "SINGLE_PROP"
                tgt = var.targets[0]
                tgt.id_type = "KEY"
                tgt.id = src_sk
                escaped = src_kb.name.replace("\\", "\\\\").replace('"', '\\"')
                tgt.data_path = f'key_blocks["{escaped}"].value'

    # 3. Parent & full transform lockstep (all rotation modes!)
    overlay_obj.parent = source_obj.parent
    if source_obj.parent is not None:
        overlay_obj.parent_type = source_obj.parent_type
        if source_obj.parent_type == "BONE":
            overlay_obj.parent_bone = source_obj.parent_bone
        overlay_obj.matrix_parent_inverse = source_obj.matrix_parent_inverse.copy()
    overlay_obj.location = source_obj.location.copy()
    overlay_obj.rotation_mode = source_obj.rotation_mode
    overlay_obj.rotation_euler = source_obj.rotation_euler.copy()
    overlay_obj.rotation_quaternion = source_obj.rotation_quaternion.copy()
    overlay_obj.rotation_axis_angle = tuple(source_obj.rotation_axis_angle)
    overlay_obj.scale = source_obj.scale.copy()

    # 4. Sync deformation & topology modifiers (Armature, Mirror, Subsurf, Lattice, Shrinkwrap, CameraFlatten)
    keep_mod_names = {THROUGH_BANGS_MOD_NAME, _SUBDIV_MOD_NAME}
    for mod in source_obj.modifiers:
        if mod.type == "ARMATURE" and mod.object is not None:
            dst_m = overlay_obj.modifiers.get(mod.name) or overlay_obj.modifiers.new(mod.name, "ARMATURE")
            dst_m.object = mod.object
            dst_m.use_vertex_groups = mod.use_vertex_groups
            dst_m.use_bone_envelopes = mod.use_bone_envelopes
            dst_m.show_viewport = mod.show_viewport
            dst_m.show_render = mod.show_render
            keep_mod_names.add(dst_m.name)
        elif mod.type == "MIRROR":
            dst_m = overlay_obj.modifiers.get(mod.name) or overlay_obj.modifiers.new(mod.name, "MIRROR")
            dst_m.use_axis = tuple(mod.use_axis)
            dst_m.use_bisect_axis = tuple(mod.use_bisect_axis)
            dst_m.mirror_object = mod.mirror_object
            dst_m.show_viewport = mod.show_viewport
            dst_m.show_render = mod.show_render
            keep_mod_names.add(dst_m.name)
        elif mod.type == "SUBSURF":
            dst_m = overlay_obj.modifiers.get(mod.name) or overlay_obj.modifiers.new(mod.name, "SUBSURF")
            dst_m.subdivision_type = mod.subdivision_type
            dst_m.levels = min(int(mod.levels), 2)
            dst_m.render_levels = min(int(mod.render_levels), 2)
            dst_m.show_viewport = mod.show_viewport
            dst_m.show_render = mod.show_render
            keep_mod_names.add(dst_m.name)
        elif mod.type == "LATTICE" and mod.object is not None:
            dst_m = overlay_obj.modifiers.get(mod.name) or overlay_obj.modifiers.new(mod.name, "LATTICE")
            dst_m.object = mod.object
            dst_m.vertex_group = mod.vertex_group
            dst_m.strength = mod.strength
            keep_mod_names.add(dst_m.name)
        elif mod.type == "SHRINKWRAP" and mod.target is not None:
            dst_m = overlay_obj.modifiers.get(mod.name) or overlay_obj.modifiers.new(mod.name, "SHRINKWRAP")
            dst_m.target = mod.target
            dst_m.offset = mod.offset
            dst_m.wrap_method = mod.wrap_method
            keep_mod_names.add(dst_m.name)
        elif mod.type == "NODES" and mod.name == CAMERA_FLATTEN_MOD_NAME and mod.node_group is not None:
            _copy_camera_flatten_modifier(mod, overlay_obj)
            keep_mod_names.add(CAMERA_FLATTEN_MOD_NAME)

    # Light non-destructive simple subdivision on coarse low-poly lash/brow quads so thin bangs never slip between vertices
    if not is_hair_proxy:
        has_sub = any(m.type == "SUBSURF" and m.name != _SUBDIV_MOD_NAME for m in overlay_obj.modifiers)
        sub_m = overlay_obj.modifiers.get(_SUBDIV_MOD_NAME)
        if not has_sub and max_edge_len > 0.008 and len(overlay_obj.data.polygons) <= 1500:
            if sub_m is None or sub_m.type != "SUBSURF":
                if sub_m is not None:
                    overlay_obj.modifiers.remove(sub_m)
                sub_m = overlay_obj.modifiers.new(_SUBDIV_MOD_NAME, "SUBSURF")
            sub_m.subdivision_type = "SIMPLE"
            sub_m.levels = 1
            sub_m.render_levels = 1
        elif sub_m is not None:
            overlay_obj.modifiers.remove(sub_m)

    # Parent directly to source_obj when source has no Armature modifier and no parent so rigid transforms follow
    has_arm = any(m.type == "ARMATURE" and m.object is not None for m in overlay_obj.modifiers)
    if not has_arm and source_obj.parent is None:
        overlay_obj.parent = source_obj
        overlay_obj.parent_type = "OBJECT"
        overlay_obj.matrix_parent_inverse = Matrix.Identity(4)
        overlay_obj.location = (0.0, 0.0, 0.0)
        overlay_obj.rotation_mode = "XYZ"
        overlay_obj.rotation_euler = (0.0, 0.0, 0.0)
        overlay_obj.scale = (1.0, 1.0, 1.0)


def _ensure_head_pivot(
    scene,
    primary_obj,
    *,
    uid: str,
    existing_name: str | None = None,
    explicit_head_bone: str | None = None,
):
    """Create or reuse an owner-verified Head-bone-parented Empty whose -Y axis points along true world facial forward."""
    import bpy
    from mathutils import Matrix, Vector

    piv = _find_owned_object(scene, existing_name, uid, "pivot")
    created = False
    if piv is None or piv.type != "EMPTY":
        piv = bpy.data.objects.new(f"{primary_obj.name[:44]}_ThroughBangs_Pivot", None)
        piv.empty_display_type = "PLAIN_AXES"
        piv.empty_display_size = 0.06
        piv.hide_viewport = True
        piv.hide_render = True
        _primary_collection(scene, primary_obj).objects.link(piv)
        created = True
    piv[THROUGH_BANGS_UID_PROP] = uid
    piv[THROUGH_BANGS_ROLE_PROP] = "pivot"

    arm, detected_bone = _find_head_arm_and_bone_extended(primary_obj)
    head_bone = detected_bone
    if explicit_head_bone:
        req = str(explicit_head_bone).strip()
        if arm is None or arm.data is None:
            raise ValueError(f"head_bone={req!r} requested, but '{primary_obj.name}' has no bound Armature")
        if req not in arm.data.bones:
            head_like = [b.name for b in arm.data.bones if any(k in b.name.lower() for k in ("head", "neck", "spine", "頭"))]
            raise ValueError(
                f"head_bone={req!r} not found on Armature '{arm.name}'. Candidates: {(head_like or [b.name for b in arm.data.bones])[:8]}"
            )
        head_bone = req

    # Use world-space rest facial frame (immune to FBX +90 deg X object rotation and already-posed bone parents!)
    # Standard Blender character face-forward is world -Y (0, -1, 0), up is world +Z (0, 0, 1).
    prim_rest = _object_rest_matrix_world(primary_obj)
    world_target_rot = Matrix.Identity(3)  # local -Y == world -Y, local +Z == world +Z
    if arm is not None and head_bone and head_bone in arm.data.bones:
        b_rest = arm.data.bones[head_bone]
        bone_tail_offset = Matrix.Identity(4) if getattr(b_rest, "use_relative_parent", False) else Matrix.Translation((0.0, float(b_rest.length), 0.0))
        bone_rest_w = arm.matrix_world @ b_rest.matrix_local @ bone_tail_offset
        bone_rest_rot = bone_rest_w.to_3x3().normalized()
        local_rot = (bone_rest_rot.inverted() @ world_target_rot).to_euler("XYZ")
        piv.parent = arm
        piv.parent_type = "BONE"
        piv.parent_bone = head_bone
        piv.matrix_parent_inverse = Matrix.Identity(4)
        piv.location = (0.0, 0.0, 0.0)
        piv.rotation_mode = "XYZ"
        piv.rotation_euler = local_rot
        piv.scale = (1.0, 1.0, 1.0)
    else:
        prim_rot = prim_rest.to_3x3().normalized()
        local_rot = (prim_rot.inverted() @ world_target_rot).to_euler("XYZ")
        piv.parent = primary_obj
        piv.parent_type = "OBJECT"
        piv.matrix_parent_inverse = Matrix.Identity(4)
        piv.location = (0.0, 0.0, 0.0)
        piv.rotation_mode = "XYZ"
        piv.rotation_euler = local_rot
        piv.scale = (1.0, 1.0, 1.0)
    return piv, head_bone or None, created


def _ensure_hair_lock_collection(scene, primary_obj, hair_meshes: list, *, uid: str, existing_name: str | None = None):
    """Create or update an owned Blender Collection holding all hair lock meshes for multi-lock raycasting."""
    import bpy

    col = None
    if existing_name:
        cand = bpy.data.collections.get(str(existing_name))
        if cand is not None and str(cand.get(THROUGH_BANGS_UID_PROP, "") or "") == uid:
            col = cand
    created = False
    if col is None:
        col = bpy.data.collections.new(f"{primary_obj.name[:40]}_ThroughBangs_Hair")
        col[THROUGH_BANGS_UID_PROP] = uid
        col[THROUGH_BANGS_ROLE_PROP] = "hair_collection"
        created = True
    # Sync membership without disturbing the meshes' primary scene collections
    desired = set(hair_meshes)
    for o in list(col.objects):
        if o not in desired:
            col.objects.unlink(o)
    for o in hair_meshes:
        if o.name not in col.objects:
            col.objects.link(o)
    return col, created


def resolve_through_bangs_primary(scene, obj):
    """Resolve an overlay mesh, eye mesh, hair mesh, or Armature to its owned Through-Bangs primary."""
    if obj is None or scene is None:
        return None
    if THROUGH_BANGS_META_PROP in obj:
        return obj
    ov_meta = safe_json_prop(obj, THROUGH_BANGS_OVERLAY_PROP)
    if ov_meta:
        uid = str(ov_meta.get("setup_uid") or "")
        for cand in scene.objects:
            cm = safe_json_prop(cand, THROUGH_BANGS_META_PROP)
            if cm and ((uid and cm.get("setup_uid") == uid) or cm.get("overlay_object") == obj.name):
                return cand
    for cand in scene.objects:
        cm = safe_json_prop(cand, THROUGH_BANGS_META_PROP)
        if cm and obj.name in (cm.get("eye_object"), cm.get("hair_object"), cm.get("overlay_object"), cm.get("hair_proxy_object")):
            return cand
    return _resolve_best_primary_for_fresh_setup(scene, obj) or obj


def setup_through_bangs(context, target_obj, params: dict) -> dict:
    """Install or update live Blender 5.3 Through-Bangs (透過前髪) eye/lash/brow transparency."""
    import bpy

    scene = context.scene
    primary = resolve_through_bangs_primary(scene, target_obj)
    if primary is None or primary.type != "MESH":
        raise ValueError("SETUP_THROUGH_BANGS requires a character head/eye MESH object")

    raw_prev_meta = safe_json_prop(primary, THROUGH_BANGS_META_PROP) or {}
    is_dup = bool(raw_prev_meta and _is_duplicated_tb_primary(scene, primary, raw_prev_meta))
    prev_meta = {} if is_dup else raw_prev_meta
    uid = str(prev_meta.get("setup_uid") or uuid.uuid4().hex[:12])

    parts = str(params.get("through_bangs_parts") or prev_meta.get("parts") or "LASHES_BROWS").upper()
    if parts not in THROUGH_BANGS_PARTS:
        parts = "LASHES_BROWS"

    # 1. Resolve eye source object (explicit -> existing meta -> target -> family-scoped auto-discover -> primary)
    eye_obj = None
    if params.get("eye_object"):
        eye_obj = scene.objects.get(str(params["eye_object"]))
        if eye_obj is None or eye_obj.type != "MESH":
            raise LookupError(f"Through-Bangs eye_object {params['eye_object']!r} not found or not a MESH")
    elif prev_meta.get("eye_object") and scene.objects.get(str(prev_meta["eye_object"])) is not None:
        eye_obj = scene.objects[str(prev_meta["eye_object"])]
    elif _is_eye_candidate(target_obj) and target_obj.type == "MESH":
        eye_obj = target_obj
    else:
        eye_hits = _find_family_meshes(scene, primary, _is_eye_candidate, exclude=(primary,))
        eye_obj = eye_hits[0] if eye_hits else primary

    # 2. Resolve hair / bangs occluder (single mesh, Stylized Hair root Empty / multi-lock family, or single-mesh VRM)
    hair_obj = None
    hair_meshes: list = []
    hair_source_label = ""
    if params.get("hair_object"):
        raw_h = scene.objects.get(str(params["hair_object"]))
        if raw_h is None or raw_h.type not in ("MESH", "EMPTY"):
            raise LookupError(f"Through-Bangs hair_object {params['hair_object']!r} not found or not a MESH/EMPTY hair root")
        hair_source_label = raw_h.name
        if raw_h.type == "EMPTY":
            hair_meshes = _collect_descendant_meshes(scene, raw_h)
            if not hair_meshes:
                raise ValueError(f"Hair root '{raw_h.name}' contains no visible child MESH hair locks")
        else:
            hair_obj = raw_h
            hair_meshes = [raw_h]
    elif prev_meta.get("hair_object") and scene.objects.get(str(prev_meta["hair_object"])) is not None:
        raw_h = scene.objects[str(prev_meta["hair_object"])]
        hair_source_label = raw_h.name
        if raw_h.type == "EMPTY":
            hair_meshes = _collect_descendant_meshes(scene, raw_h)
        elif raw_h.type == "MESH":
            hair_obj = raw_h
            hair_meshes = [raw_h]
    else:
        hair_meshes = _find_family_meshes(scene, primary, _is_hair_candidate, exclude=(primary, eye_obj))
        if not hair_meshes and _select_hair_polygon_indices(eye_obj.data):
            hair_obj = eye_obj
            hair_meshes = [eye_obj]
        elif len(hair_meshes) == 1:
            hair_obj = hair_meshes[0]
        if hair_meshes:
            hair_source_label = hair_meshes[0].name if len(hair_meshes) == 1 else (
                hair_meshes[0].parent.name if hair_meshes[0].parent is not None else hair_meshes[0].name
            )

    if not hair_meshes:
        raise ValueError(
            "SETUP_THROUGH_BANGS could not auto-detect a hair/bangs mesh on this character; "
            "specify hair_object explicitly (or select both Hair and Eyes/Head in the viewport)."
        )

    # 3. Validate face selection on eye_obj BEFORE mutating any scene datablocks!
    poly_indices = _select_overlay_polygon_indices(eye_obj, parts)
    if not poly_indices:
        avail_mats = [m.name for m in getattr(eye_obj.data, "materials", ()) if m is not None][:8]
        avail_vgs = [vg.name for vg in getattr(eye_obj, "vertex_groups", ())][:8]
        raise ValueError(
            f"SETUP_THROUGH_BANGS found no faces matching parts={parts!r} on '{eye_obj.name}' "
            f"(materials={avail_mats}, vertex_groups={avail_vgs}); specify eye_object pointing to your "
            f"eye/lash/brow mesh or try parts='EYES_AND_BROWS'."
        )

    # Single-mesh character where hair & eyes are material slots on the same mesh -> require distinct hair slots
    needs_hair_proxy = (len(hair_meshes) == 1 and hair_meshes[0] == eye_obj)
    hair_poly_indices: list[int] = []
    if needs_hair_proxy:
        hair_poly_indices = _select_hair_polygon_indices(eye_obj.data)
        if not hair_poly_indices:
            raise ValueError(
                f"SETUP_THROUGH_BANGS hair_object and eye_object both resolved to '{eye_obj.name}' "
                f"with no distinct hair material slots; specify a separate hair_object mesh."
            )

    # 4. Validate camera, fade, opacity & head_bone BEFORE mutating scene!
    cam_obj = None
    cam_arg = params.get("camera_object")
    if cam_arg is not None:
        cam_str = str(cam_arg).strip()
        if cam_str and cam_str.upper() != "ACTIVE":
            cam_obj = scene.objects.get(cam_str)
            if cam_obj is None or cam_obj.type != "CAMERA":
                raise LookupError(f"Camera {cam_arg!r} not found")
    elif prev_meta.get("camera_object"):
        cand_cam = scene.objects.get(str(prev_meta["camera_object"]))
        if cand_cam is not None and cand_cam.type == "CAMERA":
            cam_obj = cand_cam

    opacity = float(params.get("through_bangs_opacity") if params.get("through_bangs_opacity") is not None else prev_meta.get("opacity", 0.48))
    surface_offset_m = float(params.get("through_bangs_offset_mm") if params.get("through_bangs_offset_mm") is not None else prev_meta.get("surface_offset_mm", 1.5)) * 0.001
    max_hair_depth_m = float(params.get("max_hair_depth_m") if params.get("max_hair_depth_m") is not None else prev_meta.get("max_hair_depth_m", 0.14))
    fade_start_deg = float(params.get("profile_fade_start_deg") if params.get("profile_fade_start_deg") is not None else prev_meta.get("fade_start_deg", 45.0))
    fade_end_deg = float(params.get("profile_fade_end_deg") if params.get("profile_fade_end_deg") is not None else prev_meta.get("fade_end_deg", 78.0))
    if fade_start_deg >= fade_end_deg:
        raise ValueError(f"profile_fade_start_deg ({fade_start_deg}) must be less than profile_fade_end_deg ({fade_end_deg})")
    enabled = bool(params.get("enabled") if params.get("enabled") is not None else prev_meta.get("enabled", True))
    tint_color = params.get("tint_color") if params.get("tint_color") is not None else prev_meta.get("tint_color")
    explicit_head_bone = params.get("head_bone") if params.get("head_bone") is not None else prev_meta.get("head_bone")

    # Track newly allocated datablocks so any unexpected error cleans up atomically
    created_objs: list = []
    created_cols: list = []
    target_col = _primary_collection(scene, primary)
    try:
        # 5. Build or update owned overlay mesh & object (never overwrites unowned user objects!)
        ov_obj = _find_owned_object(scene, prev_meta.get("overlay_object"), uid, "overlay")
        existing_mesh = ov_obj.data if (ov_obj is not None and ov_obj.type == "MESH") else None
        ov_mesh, src_vidx_list, used_mat_slots, max_edge_len = _build_overlay_mesh_from_subset(
            eye_obj, poly_indices, f"{eye_obj.name[:42]}_ThroughBangsMesh", uid=uid, existing_mesh=existing_mesh,
        )
        if ov_obj is None or ov_obj.type != "MESH":
            ov_obj = bpy.data.objects.new(f"{eye_obj.name[:44]}_ThroughBangsOverlay", ov_mesh)
            target_col.objects.link(ov_obj)
            created_objs.append(ov_obj)
        else:
            ov_obj.data = ov_mesh
        ov_obj[THROUGH_BANGS_UID_PROP] = uid
        ov_obj[THROUGH_BANGS_ROLE_PROP] = "overlay"

        # Camera-ray-only visibility: zero shadow/diffuse/glossy/transmission pollution!
        for vis_prop in ("visible_shadow", "visible_diffuse", "visible_glossy", "visible_transmission", "visible_volume_scatter"):
            if hasattr(ov_obj, vis_prop):
                setattr(ov_obj, vis_prop, False)
        if hasattr(ov_obj, "visible_camera"):
            ov_obj.visible_camera = True

        _sync_overlay_rig_and_shapekeys(eye_obj, ov_obj, src_vidx_list, max_edge_len=max_edge_len)

        # 6. Build per-slot overlay materials preserving source Base Color textures & alpha cutouts!
        use_tint = tint_color is not None and len(tint_color) >= 3
        fallback_col = srgb_to_linear_rgba(tint_color) if use_tint else srgb_to_linear_rgba((0.12, 0.09, 0.14, 1.0))
        old_mats = list(ov_mesh.materials)
        new_mats = []
        src_mats = getattr(eye_obj.data, "materials", ())
        for slot_pos, src_mi in enumerate(used_mat_slots):
            s_mat = src_mats[src_mi] if (0 <= src_mi < len(src_mats)) else None
            ex_m = old_mats[slot_pos] if slot_pos < len(old_mats) else None
            m_name = f"{(s_mat.name if s_mat else eye_obj.name)[:38]}_ThroughBangsMat"
            new_mats.append(_build_through_bangs_material(
                m_name, fallback_col, uid=uid, source_mat=s_mat, use_tint_override=use_tint, existing_mat=ex_m,
            ))
        ov_mesh.materials.clear()
        for nm in new_mats:
            ov_mesh.materials.append(nm)
        for om in old_mats:
            if om not in new_mats and str(om.get(THROUGH_BANGS_UID_PROP, "") or "") == uid:
                purge_orphan_datablock(bpy.data.materials, om)

        # 7. Optional hair proxy (single-mesh VRM) or managed Hair Collection (multi-lock Stylized Hair)
        hair_proxy_obj = None
        hair_col = None
        gn_hair_obj = hair_obj
        if needs_hair_proxy:
            hair_proxy_obj = _find_owned_object(scene, prev_meta.get("hair_proxy_object"), uid, "hair_proxy")
            ex_hp_mesh = hair_proxy_obj.data if (hair_proxy_obj is not None and hair_proxy_obj.type == "MESH") else None
            hp_mesh, hp_vidx, _, _ = _build_overlay_mesh_from_subset(
                eye_obj, hair_poly_indices, f"{eye_obj.name[:40]}_TBHairProxyMesh", uid=uid, existing_mesh=ex_hp_mesh,
            )
            if hair_proxy_obj is None or hair_proxy_obj.type != "MESH":
                hair_proxy_obj = bpy.data.objects.new(f"{eye_obj.name[:40]}_TBHairProxy", hp_mesh)
                target_col.objects.link(hair_proxy_obj)
                created_objs.append(hair_proxy_obj)
            else:
                hair_proxy_obj.data = hp_mesh
            hair_proxy_obj[THROUGH_BANGS_UID_PROP] = uid
            hair_proxy_obj[THROUGH_BANGS_ROLE_PROP] = "hair_proxy"
            hair_proxy_obj.hide_viewport = True
            hair_proxy_obj.hide_render = True
            if hasattr(hair_proxy_obj, "visible_camera"):
                hair_proxy_obj.visible_camera = False
            _sync_overlay_rig_and_shapekeys(eye_obj, hair_proxy_obj, hp_vidx, is_hair_proxy=True)
            gn_hair_obj = hair_proxy_obj
        elif len(hair_meshes) > 1 or (params.get("hair_object") and scene.objects.get(str(params["hair_object"])).type == "EMPTY"):
            hair_col, col_created = _ensure_hair_lock_collection(
                scene, primary, hair_meshes, uid=uid, existing_name=prev_meta.get("hair_collection"),
            )
            if col_created:
                created_cols.append(hair_col)
            gn_hair_obj = None

        pivot_obj, resolved_head_bone, piv_created = _ensure_head_pivot(
            scene, primary, uid=uid, existing_name=prev_meta.get("pivot_object"), explicit_head_bone=explicit_head_bone,
        )
        if piv_created:
            created_objs.append(pivot_obj)

        configure_through_bangs_modifier(
            ov_obj,
            hair_obj=gn_hair_obj,
            hair_collection=hair_col,
            pivot_obj=pivot_obj,
            camera_obj=cam_obj,
            enabled=enabled,
            opacity=opacity,
            surface_offset_m=surface_offset_m,
            max_hair_depth_m=max_hair_depth_m,
            fade_start_deg=fade_start_deg,
            fade_end_deg=fade_end_deg,
        )
    except Exception:
        for co in created_objs:
            try:
                cdata = getattr(co, "data", None)
                bpy.data.objects.remove(co, do_unlink=True)
                if cdata is not None and isinstance(cdata, bpy.types.Mesh):
                    purge_orphan_datablock(bpy.data.meshes, cdata)
            except Exception:
                pass
        for cc in created_cols:
            try:
                bpy.data.collections.remove(cc)
            except Exception:
                pass
        raise

    meta = {
        "schema": "angelo_through_bangs_v1",
        "setup_uid": uid,
        "primary_object": primary.name,
        "eye_object": eye_obj.name,
        "hair_object": hair_source_label or (hair_obj.name if hair_obj is not None else ""),
        "hair_objects": [o.name for o in hair_meshes],
        "hair_collection": hair_col.name if hair_col is not None else None,
        "hair_proxy_object": hair_proxy_obj.name if hair_proxy_obj is not None else None,
        "overlay_object": ov_obj.name,
        "overlay_material": new_mats[0].name if new_mats else "",
        "overlay_materials": [m.name for m in new_mats],
        "pivot_object": pivot_obj.name,
        "head_bone": resolved_head_bone,
        "parts": parts,
        "opacity": round(opacity, 4),
        "surface_offset_mm": round(surface_offset_m * 1000.0, 3),
        "max_hair_depth_m": round(max_hair_depth_m, 4),
        "fade_start_deg": round(fade_start_deg, 2),
        "fade_end_deg": round(fade_end_deg, 2),
        "enabled": enabled,
        "camera_object": cam_obj.name if cam_obj is not None else None,
        "tint_color": [round(float(c), 4) for c in tint_color[:4]] if use_tint else None,
        "overlay_faces": len(ov_mesh.polygons),
        "overlay_verts": len(ov_mesh.vertices),
        "shape_keys_synced": max(0, len(ov_obj.data.shape_keys.key_blocks) - 1) if ov_obj.data.shape_keys else 0,
    }
    primary[THROUGH_BANGS_META_PROP] = json.dumps(meta, sort_keys=True)
    primary[THROUGH_BANGS_UID_PROP] = uid
    ov_obj[THROUGH_BANGS_OVERLAY_PROP] = json.dumps({
        "setup_uid": uid, "primary_object": primary.name, "eye_object": eye_obj.name,
    }, sort_keys=True)

    if context.view_layer is not None:
        context.view_layer.update()

    return {
        **meta,
        "modifier": THROUGH_BANGS_MOD_NAME,
        "has_camera": bool(scene.camera is not None or cam_obj is not None),
        "supported_engines": "eevee_and_cycles",
    }


def toggle_through_bangs(context, target_obj, enabled=None) -> dict:
    """Instant Before/After toggle patching ONLY the live Enabled socket (preserving keyframes/drivers on other inputs)."""
    scene = context.scene
    primary = resolve_through_bangs_primary(scene, target_obj)
    if primary is None or THROUGH_BANGS_META_PROP not in primary:
        raise ValueError("TOGGLE_THROUGH_BANGS target has no Through-Bangs setup")
    meta = json.loads(primary[THROUGH_BANGS_META_PROP])
    uid = str(meta.get("setup_uid") or "")
    ov_obj = _find_owned_object(scene, meta.get("overlay_object"), uid, "overlay")
    if ov_obj is None:
        raise LookupError("Through-Bangs overlay object is missing; re-run SETUP_THROUGH_BANGS")
    live = read_live_through_bangs_state(ov_obj) or {}
    cur = bool(live.get("enabled", meta.get("enabled", True)))
    nxt = (not cur) if enabled is None else bool(enabled)

    patch_through_bangs_modifier_inputs(ov_obj, {"Enabled": nxt})
    meta["enabled"] = nxt
    primary[THROUGH_BANGS_META_PROP] = json.dumps(meta, sort_keys=True)
    if context.view_layer is not None:
        context.view_layer.update()
    return {
        "target": primary.name,
        "overlay_object": ov_obj.name,
        "enabled": nxt,
    }


def update_through_bangs_params(context, target_obj, params: dict) -> dict:
    """Live non-destructive partial parameter update patching ONLY requested GN sockets."""
    scene = context.scene
    primary = resolve_through_bangs_primary(scene, target_obj)
    if primary is None or THROUGH_BANGS_META_PROP not in primary:
        raise ValueError("SET_PARAMS(THROUGH_BANGS) target has no Through-Bangs setup")
    meta = json.loads(primary[THROUGH_BANGS_META_PROP])
    if _is_duplicated_tb_primary(scene, primary, meta):
        res = setup_through_bangs(context, primary, params)
        return {"target": primary.name, "overlay_object": res["overlay_object"], "updated": res}

    if any(params.get(k) is not None for k in ("through_bangs_parts", "eye_object", "hair_object", "tint_color", "head_bone")):
        res = setup_through_bangs(context, primary, params)
        return {"target": primary.name, "overlay_object": res["overlay_object"], "updated": res}

    uid = str(meta.get("setup_uid") or "")
    ov_obj = _find_owned_object(scene, meta.get("overlay_object"), uid, "overlay")
    if ov_obj is None:
        res = setup_through_bangs(context, primary, params)
        return {"target": primary.name, "overlay_object": res["overlay_object"], "updated": res}

    live = read_live_through_bangs_state(ov_obj) or {}
    cur_fstart = float(live.get("fade_start_deg", meta.get("fade_start_deg", 45.0)))
    cur_fend = float(live.get("fade_end_deg", meta.get("fade_end_deg", 78.0)))
    f_start = float(params["profile_fade_start_deg"]) if params.get("profile_fade_start_deg") is not None else cur_fstart
    f_end = float(params["profile_fade_end_deg"]) if params.get("profile_fade_end_deg") is not None else cur_fend
    if f_start >= f_end:
        raise ValueError(f"profile_fade_start_deg ({f_start}) must be less than profile_fade_end_deg ({f_end})")

    patch: dict = {}
    if params.get("enabled") is not None:
        en = bool(params["enabled"])
        patch["Enabled"] = en
        meta["enabled"] = en
    if params.get("through_bangs_opacity") is not None:
        op = float(max(0.0, min(1.0, float(params["through_bangs_opacity"]))))
        patch["Opacity"] = op
        meta["opacity"] = round(op, 4)
    if params.get("through_bangs_offset_mm") is not None:
        off_mm = float(max(0.0, min(20.0, float(params["through_bangs_offset_mm"]))))
        patch["Surface Offset (m)"] = off_mm * 0.001
        meta["surface_offset_mm"] = round(off_mm, 3)
    if params.get("max_hair_depth_m") is not None:
        md = float(max(0.01, min(0.50, float(params["max_hair_depth_m"]))))
        patch["Max Hair Depth (m)"] = md
        meta["max_hair_depth_m"] = round(md, 4)
    if params.get("profile_fade_start_deg") is not None or params.get("profile_fade_end_deg") is not None:
        patch["Profile Fade Start Cos"] = float(math.cos(math.radians(f_start)))
        patch["Profile Fade End Cos"] = float(math.cos(math.radians(f_end)))
        meta["fade_start_deg"] = round(f_start, 2)
        meta["fade_end_deg"] = round(f_end, 2)
    if params.get("camera_object") is not None:
        raw_c = str(params["camera_object"]).strip()
        if raw_c == "" or raw_c.upper() == "ACTIVE":
            patch["Use Active Camera"] = True
            patch["Camera"] = None
            meta["camera_object"] = None
        else:
            cam_obj = scene.objects.get(raw_c)
            if cam_obj is None or cam_obj.type != "CAMERA":
                raise LookupError(f"Camera {raw_c!r} not found")
            patch["Use Active Camera"] = False
            patch["Camera"] = cam_obj
            meta["camera_object"] = cam_obj.name

    if patch:
        patch_through_bangs_modifier_inputs(ov_obj, patch)
    primary[THROUGH_BANGS_META_PROP] = json.dumps(meta, sort_keys=True)
    if context.view_layer is not None:
        context.view_layer.update()
    return {"target": primary.name, "overlay_object": ov_obj.name, "updated": meta}


def inspect_through_bangs(scene, target_obj=None) -> list[dict]:
    """Read-only inspection of live Through-Bangs setups with live GN sockets as authoritative top-level values."""
    if scene is None:
        return []
    prim_filter = resolve_through_bangs_primary(scene, target_obj) if target_obj is not None else None
    out = []
    for obj in scene.objects:
        if THROUGH_BANGS_META_PROP not in obj:
            continue
        if prim_filter is not None and obj != prim_filter:
            continue
        meta = safe_json_prop(obj, THROUGH_BANGS_META_PROP) or {}
        uid = str(meta.get("setup_uid") or "")
        ov_obj = _find_owned_object(scene, meta.get("overlay_object"), uid, "overlay")
        live = read_live_through_bangs_state(ov_obj) if ov_obj is not None else None
        merged = {**meta}
        if live:
            for k in ("enabled", "opacity", "surface_offset_mm", "max_hair_depth_m", "fade_start_deg", "fade_end_deg", "camera_object"):
                if k in live:
                    merged[k] = live[k]
        out.append({
            **merged,
            "primary_object": obj.name,
            "overlay_exists": ov_obj is not None,
            "live": live,
        })
    return out


def remove_through_bangs(context, target_obj) -> dict:
    """Safely remove ONLY owner-verified Through-Bangs helpers, owned materials/collections & orphaned GN tree."""
    import bpy

    scene = context.scene
    primary = resolve_through_bangs_primary(scene, target_obj)
    if primary is None or THROUGH_BANGS_META_PROP not in primary:
        raise ValueError("REMOVE(THROUGH_BANGS) target has no Through-Bangs setup")
    meta = safe_json_prop(primary, THROUGH_BANGS_META_PROP) or {}
    uid = str(meta.get("setup_uid") or "")
    is_dup = _is_duplicated_tb_primary(scene, primary, meta)
    removed_objs = []

    if not is_dup and uid:
        for role, key in (("overlay", "overlay_object"), ("hair_proxy", "hair_proxy_object"), ("pivot", "pivot_object")):
            helper = _find_owned_object(scene, meta.get(key), uid, role)
            if helper is None:
                continue
            h_mesh = helper.data if helper.type == "MESH" else None
            h_mats = list(h_mesh.materials) if h_mesh is not None else []
            removed_objs.append(helper.name)
            bpy.data.objects.remove(helper, do_unlink=True)
            if h_mesh is not None and str(h_mesh.get(THROUGH_BANGS_UID_PROP, "") or "") == uid:
                purge_orphan_datablock(bpy.data.meshes, h_mesh)
            for m in h_mats:
                if m is not None and str(m.get(THROUGH_BANGS_UID_PROP, "") or "") == uid:
                    purge_orphan_datablock(bpy.data.materials, m)

        hcol_name = meta.get("hair_collection")
        if hcol_name:
            hcol = bpy.data.collections.get(str(hcol_name))
            if hcol is not None and str(hcol.get(THROUGH_BANGS_UID_PROP, "") or "") == uid:
                bpy.data.collections.remove(hcol)

    for prop in (THROUGH_BANGS_META_PROP, THROUGH_BANGS_UID_PROP):
        if prop in primary:
            del primary[prop]

    ng = bpy.data.node_groups.get(THROUGH_BANGS_NG_NAME)
    if ng is not None:
        purge_orphan_datablock(bpy.data.node_groups, ng)

    if context.view_layer is not None:
        context.view_layer.update()
    return {"removed": primary.name, "removed_objects": removed_objs, "scope": "THROUGH_BANGS"}
