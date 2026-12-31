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
from .garment_clean_polish import add_structured_collar, weld_pattern_seams
from .garment_darts import filter_weldable_seam_pairs
from .garment_studio_helpers import read_fastener_pairs, remap_garment_meta_after_weld
from .garment_studio_pipeline import create_pattern_garment_obj, sew_and_drape_garment
from .garment_studio_spec import PATTERN_META_PROP
from .program_names import name_created
from .ref_hand_math import build_reference_hand_data
from .ref_mannequin_math import build_mannequin_data
from .ref_sandbox_assets import (
    build_sculpted_mannequin_mesh_and_rig,
    build_sculpted_realistic_hand_data,
)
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


def _make_principled_mat(name, base_srgb, *, roughness=0.65, subsurface=0.0, sheen=0.0, stage_context=None):
    mat = _track(stage_context, bpy.data.materials.new(name))
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = srgb_to_linear_rgba(base_srgb)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    if subsurface > 0.0 and "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = float(subsurface)
    if sheen > 0.0 and "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = float(sheen)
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
    """Spawn a sculpted, geodesically rigged studio mannequin (+ studio pedestal disc for BOTTOMS)."""
    is_bottoms = str(mode or "TOPS").upper() == "BOTTOMS"
    data = build_sculpted_mannequin_mesh_and_rig(cut=cut, mode=mode)
    if data is None:
        data = build_mannequin_data(cut=cut, mode=mode, include_floor_disc=is_bottoms)

    arm_data = _track(stage_context, bpy.data.armatures.new(f"{name}_RigData"))
    arm_data.display_type = "STICK"
    arm_obj = _track(stage_context, bpy.data.objects.new(f"{name}_Rig", arm_data))
    arm_obj.show_in_front = True
    _link_obj(scene, arm_obj, stage_context=stage_context)
    _populate_armature_bones(arm_obj, data["bones"], stage_context=stage_context)

    mesh = _build_mesh_from_data(name, data["verts"], data["faces"], smooth=True, stage_context=stage_context)
    clay_mat = _make_principled_mat(
        f"{name}_Clay", (0.72, 0.70, 0.67, 1.0), roughness=0.66, subsurface=0.0, stage_context=stage_context,
    )
    mesh.materials.append(clay_mat)
    body_obj = _track(stage_context, bpy.data.objects.new(name, mesh))
    if hasattr(body_obj, "shadow_terminator_geometry_offset"):
        body_obj.shadow_terminator_geometry_offset = 0.14
    _link_obj(scene, body_obj, stage_context=stage_context, alias=alias, wanted_name=name)
    _apply_weights_and_bind(body_obj, arm_obj, data["weights"])
    if str(mode or "").upper() in ("POSES", "FULL"):
        # Smooth joint-bend volume preservation on deep squats, kicks, and seated poses (matches sculpted hand quality)
        cs = body_obj.modifiers.new("Angelo_Pose_Smooth", "CORRECTIVE_SMOOTH")
        cs.factor = 0.55
        cs.iterations = 6
        cs.smooth_type = "LENGTH_WEIGHTED"
        cs.use_only_smooth = False
        # Install live toggleable anatomical LIMIT_ROTATION & IK limits so manual posing can never snap joints backward
        from .studios.pose_library.pose_bank_guards import install_pose_rom_constraints
        install_pose_rom_constraints(arm_obj)

    meta = json.dumps({"subject": mode, "cut": data["cut"], "armature": arm_obj.name})
    body_obj[REF_SANDBOX_PROP] = meta
    body_obj[REF_ROLE_PROP] = "MANNEQUIN_BODY"
    arm_obj[REF_SANDBOX_PROP] = meta
    arm_obj[REF_ROLE_PROP] = "MANNEQUIN_ARMATURE"

    floor_obj = None
    if data["floor_disc"] is not None:
        dv, df = data["floor_disc"]
        f_mesh = _build_mesh_from_data(f"{name}_Floor", dv, df, smooth=True, stage_context=stage_context)
        f_mat = _make_principled_mat(
            f"{name}_FloorMat", (0.78, 0.76, 0.73, 1.0), roughness=0.78, stage_context=stage_context,
        )
        f_mesh.materials.append(f_mat)
        floor_obj = _track(stage_context, bpy.data.objects.new(f"{name}_Floor", f_mesh))
        _link_obj(scene, floor_obj, stage_context=stage_context)
        floor_obj[REF_SANDBOX_PROP] = meta
        floor_obj[REF_ROLE_PROP] = "FLOOR_DISC"

    return arm_obj, body_obj, floor_obj


def spawn_duo_mannequins(scene, *, cut="MENS", partner_cut="WOMENS", name="Angelo_Ref_Duo",
                         stage_context=None, alias=None):
    """Spawn a pair of full-body sculpted studio mannequins for two-character Duo poses."""
    arm_a, body_a, floor_a = spawn_studio_mannequin(
        scene, cut=cut, mode="POSES", name=f"{name}_A", stage_context=stage_context, alias=alias,
    )
    arm_b, body_b, _floor_b = spawn_studio_mannequin(
        scene, cut=partner_cut, mode="POSES", name=f"{name}_B", stage_context=stage_context,
    )
    body_b[REF_ROLE_PROP] = "MANNEQUIN_PARTNER_BODY"
    arm_b[REF_ROLE_PROP] = "MANNEQUIN_PARTNER_ARMATURE"
    # Give Actor B a subtle warm-cool clay value tint so silhouettes read distinctly in Clay & Notan views!
    if body_b.data and body_b.data.materials:
        mat_b = _make_principled_mat(
            f"{name}_B_Clay", (0.64, 0.68, 0.72, 1.0), roughness=0.66, subsurface=0.0, stage_context=stage_context,
        )
        body_b.data.materials[0] = mat_b
    return arm_a, body_a, arm_b, body_b, floor_a


def spawn_reference_hand(scene, *, hand_mode="ONE_HAND", hand_side="RIGHT", style="REALISTIC",
                         name="Angelo_Ref_Hand", stage_context=None, alias=None):
    """Spawn 1 or 2 rigged 17-bone Reference Hands (sculpted CC0 Realistic, porcelain BJD, or Loomis Planar)."""
    st = str(style or "REALISTIC").upper()
    both = str(hand_mode or "ONE_HAND").upper() == "BOTH_HANDS"
    specs = (
        [("RIGHT", -0.105), ("LEFT", 0.105)] if both
        else [(str(hand_side or "RIGHT").upper(), 0.0)]
    )
    parts_v, parts_f, parts_m, parts_w, all_bones = [], [], [], [], []
    off = 0
    for sd, x_off in specs:
        hd = build_sculpted_realistic_hand_data(side=sd, offset_x=x_off) if st == "REALISTIC" else None
        if hd is None:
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
        for lbl, col in (("Wrist", (0.90, 0.87, 0.75, 1.0)), ("Palm", (0.68, 0.76, 0.85, 1.0)),
                         ("Thenar", (0.89, 0.69, 0.72, 1.0)), ("Fingers", (0.92, 0.80, 0.68, 1.0))):
            mesh.materials.append(_make_principled_mat(f"{name}_{lbl}", col, roughness=0.76, stage_context=stage_context))
    elif st == "BJD":
        mesh.materials.append(_make_principled_mat(f"{name}_Porcelain", (0.91, 0.88, 0.84, 1.0), roughness=0.42, subsurface=0.0, stage_context=stage_context))
        mesh.materials.append(_make_principled_mat(f"{name}_Joints", (0.58, 0.53, 0.49, 1.0), roughness=0.52, stage_context=stage_context))
    else:
        mesh.materials.append(_make_principled_mat(f"{name}_Skin", (0.89, 0.76, 0.67, 1.0), roughness=0.56, subsurface=0.0, stage_context=stage_context))

    hand_obj = _track(stage_context, bpy.data.objects.new(name, mesh))
    if hasattr(hand_obj, "shadow_terminator_geometry_offset"):
        hand_obj.shadow_terminator_geometry_offset = 0.14
    _link_obj(scene, hand_obj, stage_context=stage_context)
    _apply_weights_and_bind(hand_obj, arm_obj, parts_w)
    if st == "REALISTIC":
        cs = hand_obj.modifiers.new("Angelo_Hand_Smooth", "CORRECTIVE_SMOOTH")
        cs.factor = 0.55
        cs.iterations = 5
        cs.smooth_type = "LENGTH_WEIGHTED"

    meta = json.dumps({"subject": "HANDS", "hand_mode": "BOTH_HANDS" if both else "ONE_HAND",
                       "hand_side": hand_side, "style": st, "armature": arm_obj.name, "mesh": hand_obj.name})
    arm_obj[REF_SANDBOX_PROP] = meta
    arm_obj[REF_ROLE_PROP] = "HAND_ARMATURE"
    hand_obj[REF_SANDBOX_PROP] = meta
    hand_obj[REF_ROLE_PROP] = "HAND_MESH"
    return arm_obj, hand_obj


def _collect_geometric_placket_pairs(garment_obj, max_dz=0.045, max_x=0.095):
    """Find top-to-bottom paired center-front placket boundary vertices on ``garment_obj``."""
    mesh = garment_obj.data
    if len(mesh.vertices) < 8:
        return []
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bverts = [v for v in bm.verts if v.is_boundary] or list(bm.verts)
        cos = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float64)
        y_min = float(cos[:, 1].min())
        y_span = max(float(cos[:, 1].max() - y_min), 1e-4)
        z_lo, z_hi = float(cos[:, 2].min()), float(cos[:, 2].max())
        z_m = 0.02 * max(z_hi - z_lo, 0.1)
        left_ids, right_ids = [], []
        for v in bverts:
            x, y, z = float(v.co.x), float(v.co.y), float(v.co.z)
            if y <= y_min + 0.42 * y_span and abs(x) <= max_x and (z_lo + z_m <= z <= z_hi - z_m):
                if x > 0.001:
                    left_ids.append(v.index)
                elif x < -0.001:
                    right_ids.append(v.index)
    finally:
        bm.free()
    if not left_ids or not right_ids:
        return []
    left_ids.sort(key=lambda i: (-float(cos[i, 2]), abs(float(cos[i, 0]))))
    right_ids.sort(key=lambda i: (-float(cos[i, 2]), abs(float(cos[i, 0]))))
    pairs, used_r = [], set()
    for li in left_ids:
        lz = float(cos[li, 2])
        best_r, best_dz = None, float(max_dz)
        for ri in right_ids:
            if ri in used_r:
                continue
            dz = abs(float(cos[ri, 2]) - lz)
            if dz < best_dz:
                best_dz, best_r = dz, ri
        if best_r is not None and best_r != li:
            used_r.add(best_r)
            pairs.append((int(li), int(best_r)))
    return pairs


def _prepare_pre_drape_placket(garment_obj, gkey):
    """Ensure shirt/coat front closures are sewn straight during initial drape & tracked across seam weld."""
    raw = garment_obj.data.get(PATTERN_META_PROP)
    meta = json.loads(str(raw)) if raw else {}
    pairs = []
    if gkey == "SHIRT":
        pairs = _collect_geometric_placket_pairs(garment_obj, max_dz=0.030, max_x=0.090)
    else:
        pairs = [(int(a), int(b)) for a, b in (meta.get("button_pairs") or ()) if len((a, b)) == 2]
        if not pairs:
            all_p = _collect_geometric_placket_pairs(garment_obj, max_dz=0.030, max_x=0.095)
            # Button lower waist half of open coat front while keeping upper chest lapels open in a V.
            pairs = all_p[int(len(all_p) * 0.48):] if len(all_p) >= 4 else all_p
    if pairs:
        meta["button_pairs"] = [[int(a), int(b)] for a, b in pairs]
        garment_obj.data[PATTERN_META_PROP] = json.dumps(meta)
        vg_l = garment_obj.vertex_groups.get("angelo_placket_l") or garment_obj.vertex_groups.new(name="angelo_placket_l")
        vg_r = garment_obj.vertex_groups.get("angelo_placket_r") or garment_obj.vertex_groups.new(name="angelo_placket_r")
        vg_l.add([a for a, _ in pairs], 1.0, "REPLACE")
        vg_r.add([b for _, b in pairs], 1.0, "REPLACE")
    return pairs


def _tag_shirt_button_pairs(garment_obj, n_buttons=7):
    """Pair continuous center-front placket vertices top-to-bottom for crisp live buttoning (0..7)."""
    mesh = garment_obj.data
    if len(mesh.vertices) < 8:
        return []
    vg_l = garment_obj.vertex_groups.get("angelo_placket_l")
    vg_r = garment_obj.vertex_groups.get("angelo_placket_r")
    raw_pairs = []
    if vg_l is not None and vg_r is not None:
        il, ir = vg_l.index, vg_r.index
        l_ids = [v.index for v in mesh.vertices if any(g.group == il and g.weight > 0.4 for g in v.groups)]
        r_ids = [v.index for v in mesh.vertices if any(g.group == ir and g.weight > 0.4 for g in v.groups)]
        l_ids.sort(key=lambda i: -float(mesh.vertices[i].co.z))
        r_ids.sort(key=lambda i: -float(mesh.vertices[i].co.z))
        used_r = set()
        for li in l_ids:
            lz = float(mesh.vertices[li].co.z)
            best_r, best_dz = None, 0.045
            for ri in r_ids:
                if ri in used_r or ri == li:
                    continue
                dz = abs(float(mesh.vertices[ri].co.z) - lz)
                if dz < best_dz:
                    best_dz, best_r = dz, ri
            if best_r is not None:
                used_r.add(best_r)
                raw_pairs.append((int(li), int(best_r)))
    if not raw_pairs:
        raw_pairs = _collect_geometric_placket_pairs(garment_obj, max_dz=0.065, max_x=0.095)
    pairs = [{"button_vert": int(a), "hole_vert": int(b)} for a, b in raw_pairs]
    if pairs:
        garment_obj.data["angelo_fastener_pairs"] = json.dumps(pairs)
    return pairs


def _ensure_sandbox_pin_anchors(garment_obj, subject, *, extra_collar_from=None):
    """Ensure ``angelo_pin`` holds reliable waistband (BOTTOMS) or collar/shoulder ridge (TOPS) anchors."""
    mesh = garment_obj.data
    nv = len(mesh.vertices)
    if nv < 8:
        return
    pin_vg = garment_obj.vertex_groups.get("angelo_pin") or garment_obj.vertex_groups.new(name="angelo_pin")
    cos = np.array([[v.co.x, v.co.y, v.co.z] for v in mesh.vertices], dtype=np.float64)
    z_hi = float(cos[:, 2].max())
    if str(subject).upper() == "BOTTOMS":
        # Anchor top waistband band (top 3.2 cm) cleanly so skirts & trousers never slip off the waist.
        waist_ids = np.flatnonzero(cos[:, 2] >= z_hi - 0.032)
        if len(waist_ids):
            pin_vg.add([int(i) for i in waist_ids.tolist()], 1.0, "REPLACE")
        return
    # For TOPS: replace initial draft pins (which included rigid wrist cuffs) with clean back/side neckline
    # and upper shoulder anchors only, keeping all front placket/collar vertices free for crisp V-neck unbuttoning.
    pin_vg.remove(list(range(nv)))
    placket_ids = set()
    for pname in ("angelo_placket_l", "angelo_placket_r"):
        pvg = garment_obj.vertex_groups.get(pname)
        if pvg is not None:
            pidx = pvg.index
            placket_ids.update(v.index for v in mesh.vertices if any(g.group == pidx and g.weight > 0.25 for g in v.groups))
    collar_vg = garment_obj.vertex_groups.get("angelo_collar")
    anchor_ids = set()
    front_open = (np.abs(cos[:, 0]) < 0.072) & (cos[:, 1] < -0.005)
    if collar_vg is not None:
        cidx = collar_vg.index
        for v in mesh.vertices:
            if any(g.group == cidx and g.weight > 0.25 for g in v.groups) and not front_open[v.index]:
                anchor_ids.add(int(v.index))
    if extra_collar_from is not None and extra_collar_from < nv:
        for vi in range(int(extra_collar_from), nv):
            if not front_open[vi]:
                anchor_ids.add(vi)
    shoulder_ids = np.flatnonzero((cos[:, 2] >= z_hi - 0.030) & (np.abs(cos[:, 0]) <= 0.19) & (~front_open))
    anchor_ids.update(int(i) for i in shoulder_ids.tolist())
    anchor_ids.difference_update(placket_ids)
    if anchor_ids:
        pin_vg.add(sorted(anchor_ids), 1.0, "REPLACE")


def _weld_closed_sandbox_seams(garment_obj):
    """Weld closed structural pattern seams into one continuous cloth sheet while preserving open plackets."""
    raw = garment_obj.data.get(PATTERN_META_PROP)
    if not raw: return 0
    try: meta = json.loads(str(raw))
    except (ValueError, TypeError): return 0
    seam_pairs, seam_ids = filter_weldable_seam_pairs(meta, extra_fasteners=read_fastener_pairs(garment_obj))
    if not seam_pairs: return 0
    res = weld_pattern_seams(garment_obj, seam_pairs, merge_dist_m=0.014, seam_ids=seam_ids or None, return_details=True)
    meta["seam_pairs"] = seam_pairs
    if meta.get("seam_pair_ids") is not None: meta["seam_pair_ids"] = seam_ids
    meta["seams_welded"] = (int(res["skipped_pairs"]) == 0)
    remap_garment_meta_after_weld(garment_obj, meta, res["old_to_new"])
    garment_obj.data[PATTERN_META_PROP] = json.dumps(meta)
    return int(res["welded_verts"])


def draft_and_drape_sandbox_garment(
    scene, body_obj, arm_obj, *, garment="SHIRT", fit="REGULAR", sleeves="LONG",
    skirt_length=0.5, unbutton_top=0, sim_steps=26, stage_context=None, alias=None,
):
    """One-step draft + sew + weld + drape a Reference Sandbox garment onto ``body_obj``."""
    gkey = str(garment or "SHIRT").upper()
    spec = GARMENT_SHORTCUTS[gkey]
    ease_mm = float(FIT_EASE_MM.get(str(fit or "REGULAR").upper(), 14.0))
    hem_off_mm = 0.0
    if spec["has_length"]:
        sl = max(0.0, min(1.0, float(skirt_length)))
        hem_off_mm = (0.5 - sl) * 340.0 if gkey == "PLEATED_SKIRT" else -180.0 - sl * 120.0
    elif gkey == "COAT":
        hem_off_mm = -205.0
    elif gkey == "SHIRT":
        hem_off_mm = -75.0

    g_name = f"Angelo_Ref_{gkey.title()}"
    g_obj, draft_rec = create_pattern_garment_obj(
        body_obj,
        name=g_name,
        block=spec["block"],
        armature_obj=arm_obj,
        fabric_preset=spec["default_fabric"],
        ease_mm=ease_mm,
        hem_offset_mm=hem_off_mm,
        quad_density_cm=1.45,
        open_front=(True if gkey in ("SHIRT", "COAT") else None),
        collection=None if stage_context is not None else scene.collection,
        link_to_collection=stage_context is None,
        track_id=(stage_context.track_id if stage_context is not None else None),
    )
    if stage_context is not None:
        _link_obj(scene, g_obj, stage_context=stage_context, alias=alias, wanted_name=g_name)

    if gkey in ("SHIRT", "COAT"):
        _prepare_pre_drape_placket(g_obj, gkey)

    drape_rec = sew_and_drape_garment(
        g_obj, body_obj, armature_obj=arm_obj, fabric_preset=spec["default_fabric"],
        sim_steps=max(38, int(sim_steps)), seam_stiffness=0.98, self_collision=True,
        transfer_weights=(arm_obj is not None),
    )

    # Weld closed structural seams into one tear-proof continuous cloth mesh, adding a pinned collar if none drafted.
    _weld_closed_sandbox_seams(g_obj)
    extra_collar_from = None
    if gkey in ("SHIRT", "COAT"):
        raw_m = g_obj.data.get(PATTERN_META_PROP)
        pnames = (json.loads(str(raw_m)).get("panel_names") or ()) if raw_m else ()
        if "Collar_Panel" not in pnames:
            extra_collar_from = len(g_obj.data.vertices)
            add_structured_collar(g_obj, height_mm=24.0 if gkey == "SHIRT" else 30.0, fold_mm=12.0 if gkey == "SHIRT" else 16.0)
    _ensure_sandbox_pin_anchors(g_obj, spec["subject"], extra_collar_from=extra_collar_from)
    if spec["has_buttons"] or gkey == "COAT":
        _tag_shirt_button_pairs(g_obj, n_buttons=7)

    # Keep vertex weights for incremental pose advection, but mute the live ARMATURE modifier so
    # world-space simulated cloth vertices are never double-transformed when posing the mannequin.
    for mod in g_obj.modifiers:
        if mod.type == "ARMATURE":
            mod.show_viewport = False
            mod.show_render = False
    if hasattr(g_obj, "shadow_terminator_geometry_offset"):
        g_obj.shadow_terminator_geometry_offset = 0.14
    if gkey == "PLEATED_SKIRT":
        pvg = g_obj.vertex_groups.get("angelo_pleat")
        if pvg is not None:
            pidx = pvg.index
            pverts = {v.index for v in g_obj.data.vertices if any(g.group == pidx and g.weight > 0.4 for g in v.groups)}
            for e in g_obj.data.edges:
                if e.vertices[0] in pverts and e.vertices[1] in pverts:
                    e.use_edge_sharp = True
    # Crisp 0.9 mm outward tailoring thickness for sharp cuffs/lapels without pillowy bloat.
    thick_mod = g_obj.modifiers.get("Angelo_Ref_Thickness") or g_obj.modifiers.new("Angelo_Ref_Thickness", "SOLIDIFY")
    thick_mod.thickness = 0.0009
    thick_mod.offset = 1.0
    thick_mod.use_even_offset = False
    thick_mod.use_rim = True

    fab_col = {
        "SHIRT": (0.94, 0.93, 0.90, 1.0), "COAT": (0.86, 0.82, 0.76, 1.0),
        "HOODIE": (0.84, 0.87, 0.90, 1.0), "PLEATED_SKIRT": (0.88, 0.89, 0.92, 1.0),
        "LONG_SKIRT": (0.91, 0.88, 0.85, 1.0), "TROUSERS": (0.82, 0.84, 0.87, 1.0),
    }.get(gkey, (0.92, 0.90, 0.87, 1.0))
    fab_mat = _make_principled_mat(f"{g_name}_StudioFabric", fab_col, roughness=0.78, sheen=0.25, stage_context=stage_context)
    g_obj.data.materials.clear()
    g_obj.data.materials.append(fab_mat)
    g_obj[REF_SANDBOX_PROP] = json.dumps({
        "subject": spec["subject"], "garment": gkey, "fit": fit, "sleeves": sleeves,
        "body": body_obj.name, "armature": arm_obj.name if arm_obj else "", "unbutton_top": int(unbutton_top),
    })
    g_obj[REF_ROLE_PROP] = "SANDBOX_GARMENT"
    return g_obj, {"draft": draft_rec, "drape": drape_rec}
