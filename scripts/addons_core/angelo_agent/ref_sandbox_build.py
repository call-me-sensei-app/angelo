# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 builders for Angelo Reference & Fold Sandbox (mannequin, reference hands & quick garment)."""

import json

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from . import action_edit_context, material_display_sync, rig_edit
from .action_object_management import MASTER_COLLECTION
from .anime_char_shaders import srgb_to_linear_rgba
from .garment_studio_pipeline import create_pattern_garment_obj, sew_and_drape_garment
from .program_names import name_created
from .ref_hand_math import build_reference_hand_data
from .ref_mannequin_math import build_mannequin_data
from .ref_sandbox_spec import (
    FIT_EASE_MM,
    GARMENT_SHORTCUTS,
    REF_ROLE_PROP,
    REF_SANDBOX_PROP,
)


def _track(ctx, datablock):
    if ctx is not None and hasattr(ctx, "track_id"):
        ctx.track_id(datablock)
    return datablock


def _link_obj(scene, obj, *, stage_context=None, alias=None, wanted_name=None):
    if stage_context is not None:
        alias_raw = alias.lstrip("$") if isinstance(alias, str) and alias else None
        stage_context.track_id(obj)
        stage_context.add_object(obj, alias_raw)
        alias_str = ("$" + alias_raw) if alias_raw else None
        committed = name_created(stage_context, obj, wanted_name or obj.name, alias_str, bpy.data.objects.get)
        key, slot = ("memberships", alias_str) if alias_str else ("named_memberships", committed)
        stage_context.extras.setdefault(key, {})[slot] = [MASTER_COLLECTION]
        return committed
    scene.collection.objects.link(obj)
    return obj.name


def _make_principled_mat(name, base_srgb, *, roughness=0.65, stage_context=None):
    mat = _track(stage_context, bpy.data.materials.new(name))
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = srgb_to_linear_rgba(base_srgb)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def _build_mesh_from_data(name, verts, faces, *, mat_indices=None, smooth=True, stage_context=None):
    bm = bmesh.new()
    try:
        bm_v = [bm.verts.new(Vector((float(p[0]), float(p[1]), float(p[2])))) for p in verts]
        for fi, poly in enumerate(faces):
            try:
                f = bm.faces.new(tuple(bm_v[int(i)] for i in poly))
                f.smooth = bool(smooth)
                if mat_indices is not None and fi < len(mat_indices):
                    f.material_index = int(mat_indices[fi])
            except ValueError:
                pass
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = _track(stage_context, bpy.data.meshes.new(f"{name}_Mesh"))
        bm.to_mesh(mesh)
    finally:
        bm.free()
    return mesh


def _populate_armature_bones(arm_obj, bones, *, stage_context=None):
    ctx = action_edit_context._edit_override(stage_context, arm_obj) if stage_context is not None else rig_edit.edit_bones(arm_obj)
    with ctx:
        ebones = arm_obj.data.edit_bones
        created = {}
        for bname, head, tail, _parent in bones:
            eb = ebones.new(bname)
            eb.head = Vector(head)
            eb.tail = Vector(tail)
            if (eb.tail - eb.head).length < 1e-4:
                eb.tail = eb.head + Vector((0.0, 0.0, 0.02))
            eb.use_deform = True
            created[bname] = eb
        for bname, _h, _t, parent in bones:
            if parent and parent in created:
                created[bname].parent = created[parent]


def _apply_weights_and_bind(mesh_obj, arm_obj, weights):
    vgs = {}
    for vi, bw in enumerate(weights):
        for bname, w in bw.items():
            if w <= 1e-5:
                continue
            vg = vgs.get(bname)
            if vg is None:
                vg = mesh_obj.vertex_groups.new(name=bname)
                vgs[bname] = vg
            vg.add([vi], float(w), "REPLACE")
    mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    mod.use_vertex_groups = True
    mesh_obj.parent = arm_obj


def spawn_studio_mannequin(scene, *, cut="MENS", mode="TOPS", name="Angelo_Ref_Mannequin",
                           stage_context=None, alias=None):
    """Spawn a clean, rigged studio mannequin (+ circular floor disc for BOTTOMS)."""
    is_bottoms = str(mode or "TOPS").upper() == "BOTTOMS"
    data = build_mannequin_data(cut=cut, mode=mode, include_floor_disc=is_bottoms)

    arm_data = _track(stage_context, bpy.data.armatures.new(f"{name}_RigData"))
    arm_data.display_type = "STICK"
    arm_obj = _track(stage_context, bpy.data.objects.new(f"{name}_Rig", arm_data))
    arm_obj.show_in_front = True
    _link_obj(scene, arm_obj, stage_context=stage_context)
    _populate_armature_bones(arm_obj, data["bones"], stage_context=stage_context)

    mesh = _build_mesh_from_data(name, data["verts"], data["faces"], smooth=True, stage_context=stage_context)
    clay_mat = _make_principled_mat(f"{name}_Clay", (0.76, 0.74, 0.71, 1.0), roughness=0.72, stage_context=stage_context)
    mesh.materials.append(clay_mat)
    body_obj = _track(stage_context, bpy.data.objects.new(name, mesh))
    _link_obj(scene, body_obj, stage_context=stage_context, alias=alias, wanted_name=name)
    _apply_weights_and_bind(body_obj, arm_obj, data["weights"])

    meta = json.dumps({"subject": mode, "cut": data["cut"], "armature": arm_obj.name})
    body_obj[REF_SANDBOX_PROP] = meta
    body_obj[REF_ROLE_PROP] = "MANNEQUIN_BODY"
    arm_obj[REF_SANDBOX_PROP] = meta
    arm_obj[REF_ROLE_PROP] = "MANNEQUIN_ARMATURE"

    floor_obj = None
    if data["floor_disc"] is not None:
        dv, df = data["floor_disc"]
        f_mesh = _build_mesh_from_data(f"{name}_Floor", dv, df, smooth=True, stage_context=stage_context)
        f_mat = _make_principled_mat(f"{name}_FloorMat", (0.82, 0.80, 0.76, 1.0), roughness=0.82, stage_context=stage_context)
        f_mesh.materials.append(f_mat)
        floor_obj = _track(stage_context, bpy.data.objects.new(f"{name}_Floor", f_mesh))
        _link_obj(scene, floor_obj, stage_context=stage_context)
        floor_obj[REF_SANDBOX_PROP] = meta
        floor_obj[REF_ROLE_PROP] = "FLOOR_DISC"

    return arm_obj, body_obj, floor_obj


def spawn_reference_hand(scene, *, hand_mode="ONE_HAND", hand_side="RIGHT", style="REALISTIC",
                         name="Angelo_Ref_Hand", stage_context=None, alias=None):
    """Spawn 1 or 2 rigged 16-bone Reference Hands in Realistic, BJD, or color-coded Planar style."""
    st = str(style or "REALISTIC").upper()
    both = str(hand_mode or "ONE_HAND").upper() == "BOTH_HANDS"
    specs = (
        [("RIGHT", -0.105), ("LEFT", 0.105)] if both
        else [(str(hand_side or "RIGHT").upper(), 0.0)]
    )
    parts_v, parts_f, parts_m, parts_w, all_bones = [], [], [], [], []
    off = 0
    for sd, x_off in specs:
        hd = build_reference_hand_data(side=sd, style=st, offset_x=x_off)
        parts_v.append(hd["verts"])
        parts_f.extend(tuple(int(i) + off for i in p) for p in hd["faces"])
        parts_m.extend(hd["mat_indices"])
        parts_w.extend(hd["weights"])
        all_bones.extend(hd["bones"])
        off += len(hd["verts"])
    verts = np.vstack(parts_v)

    arm_data = _track(stage_context, bpy.data.armatures.new(f"{name}_RigData"))
    arm_data.display_type = "STICK"
    arm_obj = _track(stage_context, bpy.data.objects.new(f"{name}_Rig", arm_data))
    arm_obj.show_in_front = True
    _link_obj(scene, arm_obj, stage_context=stage_context, alias=alias, wanted_name=f"{name}_Rig")
    _populate_armature_bones(arm_obj, all_bones, stage_context=stage_context)

    mesh = _build_mesh_from_data(name, verts, parts_f, mat_indices=parts_m, smooth=(st != "PLANAR"), stage_context=stage_context)
    if st == "PLANAR":
        palette = (
            ("Wrist", (0.91, 0.88, 0.72, 1.0)),
            ("Palm", (0.72, 0.78, 0.86, 1.0)),
            ("Thenar", (0.92, 0.72, 0.75, 1.0)),
            ("Fingers", (0.93, 0.81, 0.70, 1.0)),
        )
        for lbl, col in palette:
            mesh.materials.append(_make_principled_mat(f"{name}_{lbl}", col, roughness=0.78, stage_context=stage_context))
    elif st == "BJD":
        mesh.materials.append(_make_principled_mat(f"{name}_Porcelain", (0.90, 0.86, 0.82, 1.0), roughness=0.45, stage_context=stage_context))
        mesh.materials.append(_make_principled_mat(f"{name}_Joints", (0.68, 0.62, 0.58, 1.0), roughness=0.55, stage_context=stage_context))
    else:
        mesh.materials.append(_make_principled_mat(f"{name}_Skin", (0.92, 0.77, 0.65, 1.0), roughness=0.56, stage_context=stage_context))

    hand_obj = _track(stage_context, bpy.data.objects.new(name, mesh))
    _link_obj(scene, hand_obj, stage_context=stage_context)
    _apply_weights_and_bind(hand_obj, arm_obj, parts_w)

    meta = json.dumps({"subject": "HANDS", "hand_mode": "BOTH_HANDS" if both else "ONE_HAND",
                       "hand_side": hand_side, "style": st, "armature": arm_obj.name, "mesh": hand_obj.name})
    arm_obj[REF_SANDBOX_PROP] = meta
    arm_obj[REF_ROLE_PROP] = "HAND_ARMATURE"
    hand_obj[REF_SANDBOX_PROP] = meta
    hand_obj[REF_ROLE_PROP] = "HAND_MESH"
    return arm_obj, hand_obj


def _tag_shirt_button_pairs(garment_obj, n_buttons=7):
    """Find 7 top-to-bottom paired center-front placket vertices for live unbuttoning (1..7)."""
    mesh = garment_obj.data
    nv = len(mesh.vertices)
    if nv < 8:
        return []
    cos = np.array([[v.co.x, v.co.y, v.co.z] for v in mesh.vertices], dtype=np.float64)
    # Front-most vertices near x=0 (left & right placket edges facing -Y).
    y_min = float(cos[:, 1].min())
    y_span = max(float(cos[:, 1].max() - y_min), 1e-4)
    front_mask = (cos[:, 1] <= y_min + 0.35 * y_span) & (np.abs(cos[:, 0]) <= 0.08)
    left_ids = np.flatnonzero(front_mask & (cos[:, 0] > 0.002))
    right_ids = np.flatnonzero(front_mask & (cos[:, 0] < -0.002))
    if not len(left_ids) or not len(right_ids):
        return []
    z_hi = float(max(cos[left_ids, 2].max(), cos[right_ids, 2].max()))
    z_lo = float(min(cos[left_ids, 2].min(), cos[right_ids, 2].min()))
    z_targets = np.linspace(z_hi - 0.03, z_lo + 0.04, max(2, int(n_buttons)))
    pairs = []
    used = set()
    for zt in z_targets:
        li = int(left_ids[np.argmin(np.abs(cos[left_ids, 2] - zt) + np.abs(cos[left_ids, 0]) * 2.0)])
        ri = int(right_ids[np.argmin(np.abs(cos[right_ids, 2] - zt) + np.abs(cos[right_ids, 0]) * 2.0)])
        if li != ri and (li, ri) not in used:
            used.add((li, ri))
            pairs.append({"button_vert": li, "hole_vert": ri})
    if pairs:
        garment_obj.data["angelo_fastener_pairs"] = json.dumps(pairs)
    return pairs


def draft_and_drape_sandbox_garment(
    scene, body_obj, arm_obj, *, garment="SHIRT", fit="REGULAR", sleeves="LONG",
    skirt_length=0.5, unbutton_top=0, sim_steps=18, stage_context=None, alias=None,
):
    """One-step draft + sew + drape a Reference Sandbox garment onto ``body_obj``."""
    gkey = str(garment or "SHIRT").upper()
    spec = GARMENT_SHORTCUTS[gkey]
    ease_mm = float(FIT_EASE_MM.get(str(fit or "REGULAR").upper(), 14.0))
    hem_off_mm = 0.0
    if spec["has_length"]:
        # 0.0 = short (+120 mm higher hem), 0.5 = mid (0), 1.0 = long (-220 mm lower hem).
        sl = max(0.0, min(1.0, float(skirt_length)))
        hem_off_mm = (0.5 - sl) * 340.0 if gkey == "PLEATED_SKIRT" else -180.0 - sl * 120.0
    elif gkey == "COAT":
        hem_off_mm = -160.0

    g_name = f"Angelo_Ref_{gkey.title()}"
    g_obj, draft_rec = create_pattern_garment_obj(
        body_obj,
        name=g_name,
        block=spec["block"],
        armature_obj=arm_obj,
        fabric_preset=spec["default_fabric"],
        ease_mm=ease_mm,
        hem_offset_mm=hem_off_mm,
        quad_density_cm=3.0,
        open_front=(True if gkey in ("SHIRT", "COAT") else None),
        collection=None if stage_context is not None else scene.collection,
        link_to_collection=stage_context is None,
        track_id=(stage_context.track_id if stage_context is not None else None),
    )
    if stage_context is not None:
        _link_obj(scene, g_obj, stage_context=stage_context, alias=alias, wanted_name=g_name)

    if spec["has_buttons"]:
        _tag_shirt_button_pairs(g_obj, n_buttons=7)
    # Neutral warm off-white cotton material so folds read clearly in all lighting/shading modes.
    fab_mat = _make_principled_mat(f"{g_name}_StudioFabric", (0.91, 0.89, 0.85, 1.0), roughness=0.80, stage_context=stage_context)
    g_obj.data.materials.clear()
    g_obj.data.materials.append(fab_mat)

    drape_rec = sew_and_drape_garment(
        g_obj, body_obj, armature_obj=arm_obj, fabric_preset=spec["default_fabric"],
        sim_steps=max(0, int(sim_steps)), self_collision=True, transfer_weights=(arm_obj is not None),
    )
    g_obj[REF_SANDBOX_PROP] = json.dumps({
        "subject": spec["subject"], "garment": gkey, "fit": fit, "sleeves": sleeves,
        "body": body_obj.name, "armature": arm_obj.name if arm_obj else "", "unbutton_top": int(unbutton_top),
    })
    g_obj[REF_ROLE_PROP] = "SANDBOX_GARMENT"
    return g_obj, {"draft": draft_rec, "drape": drape_rec}
