# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Disk sim-cache baker, Hand-Sweep Collision Test demo & staged CURVES budget guard for Strand Hair Dynamics."""

import json
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from ...refusal_codes import RefusalError
from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_write_path, safe_filename
from ..sim_cache.store import SimCacheStore
from .graph import is_child_strand_modifier, is_verified_hair_dynamics_tree
from .measure import compute_scene_staleness_hash, read_recipe
from .spec import (
    HAIR_CHILD_PUSHOUT_MOD_NAME,
    HAIR_DYNAMICS_MOD_NAME,
    HAIR_DYNAMICS_NG_TAG,
    HAIR_DYNAMICS_PROP,
    HAIR_EFF_COLLECTION_PREFIX,
)


def verified_curves_modifier_budget(obj, max_evaluated_vertices):
    """Return bounded point count if every modifier on ``CURVES`` object ``obj`` is a verified Angelo hair modifier.

    Raises ``RefusalError(code='UNSUPPORTED')`` for any unverified/unknown curve modifier and
    ``RefusalError(code='LIMIT_EXCEEDED')`` when the evaluated guide/child point bound exceeds ``max_evaluated_vertices``.
    """
    base_pts = len(obj.data.points) if (obj.data is not None and hasattr(obj.data, "points")) else 0
    mult = 1
    for mod in obj.modifiers:
        if mod.type != "NODES" or mod.node_group is None:
            raise RefusalError(
                "Existing Grease Pencil or hair-curve modifiers are outside the bounded native capability",
                code="UNSUPPORTED",
            )
        ng = mod.node_group
        if ng.library is not None or not ng.is_editable:
            raise RefusalError("Hair-curve modifier requires a local editable node tree", code="UNSUPPORTED")
        verified_hd, _why = is_verified_hair_dynamics_tree(ng)
        if verified_hd and ng.get(HAIR_DYNAMICS_NG_TAG) == 1:
            continue
        if is_child_strand_modifier(mod) and verified_hd and ng.get("angelo_mesh_hair_children_v1") == 1:
            # Estimate child duplication count from Duplicate Elements node if present (bounded defensively)
            child_n = 8
            for nd in ng.nodes:
                if nd.bl_idname == "GeometryNodeDuplicateElements":
                    amt = nd.inputs.get("Amount")
                    if amt is not None and hasattr(amt, "default_value"):
                        child_n = max(1, min(64, int(amt.default_value)))
            mult *= child_n
            continue
        raise RefusalError(
            "Existing Grease Pencil or hair-curve modifiers are outside the bounded native capability",
            code="UNSUPPORTED",
        )
    bound = int(base_pts) * int(mult)
    if bound > int(max_evaluated_vertices):
        raise RefusalError(
            f"Hair-curve evaluated points ({bound}) exceed the bounded work limit ({max_evaluated_vertices})",
            code="LIMIT_EXCEEDED",
        )
    return bound


def bake_hair_dynamics_to_sim_cache(scene, groom_obj, *, cache_root=None):
    """Interactive/UI disk bake into ``SimCacheStore('HAIR')`` using Blender's native Simulation Zone baker."""
    mod = groom_obj.modifiers.get(HAIR_DYNAMICS_MOD_NAME)
    recipe = read_recipe(groom_obj)
    if mod is None or recipe is None:
        raise RefusalError(f"Hair Dynamics is not set up on '{groom_obj.name}'", code="VALIDATION")
    root = Path(cache_root) if cache_root else Path(resolve_project_output_dir("Exports/SimCache"))
    require_write_path(root)
    store = SimCacheStore(root)
    sim_name = safe_filename(groom_obj.name, fallback="HairSim")
    bake_dir = store.domain_dir("HAIR", sim_name)
    require_write_path(bake_dir)
    bake_dir.mkdir(parents=True, exist_ok=True)

    mod.bake_target = "DISK"
    mod.bake_directory = str(bake_dir)
    fs = int(recipe.get("frame_start") or scene.frame_start)
    fe = int(recipe.get("frame_end") or scene.frame_end)
    for bk in getattr(mod, "bakes", ()):
        bk.bake_target = "DISK"
        bk.use_custom_simulation_frame_range = True
        bk.frame_start = fs
        bk.frame_end = fe

    vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer
    prev_act = vl.objects.active
    prev_sel = [o for o in vl.objects if o.select_get()]
    try:
        for o in prev_sel:
            o.select_set(False)
        groom_obj.select_set(True)
        vl.objects.active = groom_obj
        vl.update()
        if scene == bpy.context.scene:
            bpy.ops.object.simulation_nodes_cache_bake(selected=True)
        else:
            with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=groom_obj, object=groom_obj, selected_objects=[groom_obj]):
                bpy.ops.object.simulation_nodes_cache_bake(selected=True)
    finally:
        groom_obj.select_set(False)
        for o in prev_sel:
            if o.name in vl.objects:
                o.select_set(True)
        if prev_act is not None and prev_act.name in vl.objects:
            vl.objects.active = prev_act

    written = sorted(
        p for p in bake_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in {".blob", ".json"}
    )
    blob_count = sum(1 for p in written if p.suffix.lower() == ".blob")
    if blob_count == 0:
        raise RefusalError(
            "Blender finished baking without writing any .blob cache frames; check write permissions or save the .blend file.",
            code="INTERNAL_ERROR",
        )

    cur_hash = compute_scene_staleness_hash(groom_obj, scene, recipe)
    recipe["baked_hash"] = cur_hash
    groom_obj[HAIR_DYNAMICS_PROP] = json.dumps(recipe, sort_keys=True, separators=(",", ":"))

    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    manifest = store.write_manifest(
        "HAIR", sim_name,
        params=recipe.get("params") or {},
        frame_files=written,
        frame_start=fs,
        fps=fps,
        backend="BLENDER_XPBD",
        params_hash=cur_hash,
        extra={"groom_object": groom_obj.name, "blob_frames": blob_count},
    )
    return {
        "groom_object": groom_obj.name,
        "bake_dir": str(bake_dir),
        "blob_frames": blob_count,
        "files": len(written),
        "cache_hash": cur_hash,
        "manifest": manifest,
    }


def _cleanup_collection(col_name):
    col = bpy.data.collections.get(col_name)
    if col is None:
        return
    for o in list(col.objects):
        old_data = o.data
        for m in list(o.modifiers):
            o.modifiers.remove(m)
        bpy.data.objects.remove(o, do_unlink=True)
        if old_data is not None and old_data.users == 0:
            for pool in (bpy.data.meshes, bpy.data.hair_curves, bpy.data.armatures):
                try:
                    if old_data.name in pool and pool[old_data.name] == old_data:
                        pool.remove(old_data)
                        break
                except Exception:
                    pass
    bpy.data.collections.remove(col)


def build_hand_sweep_demo_fixture(scene, *, preset="NATURAL", quality="GOOD", name_prefix="Angelo_HairSweepDemo"):
    """Spawn a self-contained Hand-Sweep Collision Test fixture without modifying any existing scene objects."""
    from .ops import apply_hair_dynamics_sim

    demo_col_name = f"{name_prefix}_Collection"
    hair_name = f"{name_prefix}_Hair"
    _cleanup_collection(f"{HAIR_EFF_COLLECTION_PREFIX}{safe_filename(hair_name, fallback='Groom')[:32]}")
    _cleanup_collection(demo_col_name)

    demo_col = bpy.data.collections.new(demo_col_name)
    scene.collection.children.link(demo_col)
    vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer

    # 1. Head armature + skinned closed head
    arm_data = bpy.data.armatures.new(f"{name_prefix}_Rig")
    arm = bpy.data.objects.new(f"{name_prefix}_Rig", arm_data)
    demo_col.objects.link(arm)
    vl.update()
    prev_act = vl.objects.active
    try:
        vl.objects.active = arm
        arm.select_set(True)
        if scene == bpy.context.scene:
            bpy.ops.object.mode_set(mode="EDIT")
            eb_h = arm_data.edit_bones.new("Head")
            eb_h.head = (0.0, 0.0, -0.10)
            eb_h.tail = (0.0, 0.0, 0.10)
            bpy.ops.object.mode_set(mode="OBJECT")
        else:
            with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=arm, object=arm):
                bpy.ops.object.mode_set(mode="EDIT")
                eb_h = arm_data.edit_bones.new("Head")
                eb_h.head = (0.0, 0.0, -0.10)
                eb_h.tail = (0.0, 0.0, 0.10)
                bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        if prev_act is not None and prev_act.name in vl.objects:
            vl.objects.active = prev_act

    pb = arm.pose.bones["Head"]
    pb.rotation_mode = "XYZ"
    for f, rot in ((1, (0.0, 0.0, 0.0)), (26, (0.0, 0.0, 0.0)), (40, (0.18, 0.0, 0.35)), (60, (0.08, 0.0, 0.12))):
        pb.rotation_euler = rot
        pb.keyframe_insert("rotation_euler", frame=f)

    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=14, radius=0.10)
    me_h = bpy.data.meshes.new(f"{name_prefix}_HeadMesh")
    bm.to_mesh(me_h)
    bm.free()
    uv_l = me_h.uv_layers.new(name="UVMap")
    for poly in me_h.polygons:
        for li in poly.loop_indices:
            co = me_h.vertices[me_h.loops[li].vertex_index].co
            az = math.atan2(co.y, co.x) / (2.0 * math.pi) + 0.5
            el = math.asin(max(-1.0, min(1.0, co.z / max(1e-5, co.length)))) / math.pi + 0.5
            uv_l.data[li].uv = (az, el)

    head = bpy.data.objects.new(f"{name_prefix}_Head", me_h)
    head.display_type = "WIRE"
    demo_col.objects.link(head)
    head.vertex_groups.new(name="Head").add(list(range(len(me_h.vertices))), 1.0, "REPLACE")
    am_h = head.modifiers.new("Armature", "ARMATURE")
    am_h.object = arm

    # 2. Layered wavy blonde CURVES hair (160 guides × 16 pts)
    rng = np.random.default_rng(2026)
    n_s, n_p = 160, 16
    cd = bpy.data.hair_curves.new(f"{name_prefix}_HairCurves")
    cd.add_curves([n_p] * n_s)
    pts = np.zeros((n_s, n_p, 3), dtype=np.float32)
    seg = 0.20 / float(n_p - 1)
    for i in range(n_s):
        layer = i % 2
        az = rng.uniform(-math.pi, math.pi)
        el = rng.uniform(0.12, 1.32)
        p = Vector((0.10 * math.cos(el) * math.cos(az), 0.10 * math.cos(el) * math.sin(az), 0.10 * math.sin(el)))
        nrm = p.normalized()
        out_xy = Vector((nrm.x, nrm.y, 0.0))
        out_xy = out_xy.normalized() if out_xy.length > 1e-4 else Vector((1.0, 0.0, 0.0))
        side_xy = Vector((-out_xy.y, out_xy.x, 0.0))
        phase = rng.uniform(0.0, 2.0 * math.pi)
        pts[i, 0] = p
        min_r = 0.104 + 0.004 * layer
        for k in range(1, n_p):
            t = k / float(n_p - 1)
            wave = math.sin(phase + t * 5.0) * 0.12 * t
            d = (nrm * (1.0 - t) * 0.3 + out_xy * (0.45 + 0.08 * layer) + side_xy * wave
                 + Vector((0.0, 0.0, -1.0)) * (0.55 + 0.55 * t)).normalized()
            p = p + d * seg
            if p.length < min_r:
                p = p.normalized() * min_r
            pts[i, k] = p
    cd.attributes["position"].data.foreach_set("vector", pts.ravel())
    t_prof = np.linspace(0.0, 1.0, n_p, dtype=np.float32)
    ra = cd.attributes.get("radius") or cd.attributes.new("radius", "FLOAT", "POINT")
    ra.data.foreach_set("value", np.tile(0.0022 * (1.0 - 0.78 * t_prof), n_s))

    mat = bpy.data.materials.new(f"{name_prefix}_BlondeHairMat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.parametrization = "COLOR"
    bsdf.inputs["Color"].default_value = (0.82, 0.68, 0.42, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.28
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])
    cd.materials.append(mat)

    hair = bpy.data.objects.new(hair_name, cd)
    demo_col.objects.link(hair)

    # 3. Articulated 5-digit rigged Hand sweeping upward behind the +X ear
    h_arm_d = bpy.data.armatures.new(f"{name_prefix}_HandRig")
    h_arm = bpy.data.objects.new(f"{name_prefix}_HandRig", h_arm_d)
    demo_col.objects.link(h_arm)
    vl.update()
    prev_act2 = vl.objects.active
    try:
        vl.objects.active = h_arm
        h_arm.select_set(True)
        def _add_hand_bones():
            bpy.ops.object.mode_set(mode="EDIT")
            eb_p = h_arm_d.edit_bones.new("Hand.R")
            eb_p.head, eb_p.tail = (0.04, 0.0, -0.02), (0.01, 0.0, 0.01)
            for dname, fy in (("Thumb.R", -0.036), ("Index.R", -0.018), ("Middle.R", 0.0), ("Ring.R", 0.018), ("Pinky.R", 0.036)):
                eb_d = h_arm_d.edit_bones.new(dname)
                eb_d.head, eb_d.tail, eb_d.parent = (0.015, fy, 0.0), (-0.045, fy, 0.01), eb_p
            bpy.ops.object.mode_set(mode="OBJECT")
        if scene == bpy.context.scene:
            _add_hand_bones()
        else:
            with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=h_arm, object=h_arm):
                _add_hand_bones()
    finally:
        if prev_act2 is not None and prev_act2.name in vl.objects:
            vl.objects.active = prev_act2

    for f, loc, rot in (
        (1, (0.28, 0.0, -0.14), (0.0, 0.0, 0.0)),
        (6, (0.172, 0.0, -0.13), (0.0, 0.12, 0.0)),
        (18, (0.162, 0.0, 0.02), (0.0, -0.18, 0.0)),
        (24, (0.167, 0.0, 0.025), (0.0, -0.18, 0.0)),
        (30, (0.30, 0.0, 0.03), (0.0, 0.0, 0.0)),
    ):
        h_arm.location, h_arm.rotation_euler = loc, rot
        h_arm.keyframe_insert("location", frame=f)
        h_arm.keyframe_insert("rotation_euler", frame=f)

    class _DemoCtx:
        is_live_card = True

        def __init__(self, sc):
            self.scene = sc
            self.view_layer = sc.view_layers[0] if sc.view_layers else None

    scene.frame_start, scene.frame_end = 1, 60
    rec = apply_hair_dynamics_sim(_DemoCtx(scene), {
        "kind": "hair_dynamics_sim",
        "parameters": {
            "operation": "SETUP",
            "groom_object": hair.name,
            "surface_object": head.name,
            "collider_objects": [h_arm.name],
            "collider_role": "HAND",
            "preset": preset,
            "quality": quality,
            "frame_start": 1,
            "frame_end": 60,
        },
    })
    scene.frame_set(1)
    return {
        "ok": bool(rec.get("ok")),
        "collection": demo_col.name,
        "hair_object": hair.name,
        "head_object": head.name,
        "hand_rig": h_arm.name,
        "setup": rec.get("details"),
    }
