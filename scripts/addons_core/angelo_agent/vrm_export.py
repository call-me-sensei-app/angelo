# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive VRM 1.0 / VRM 0.x / VRMA exporter, auto-setup, validation, and MToon material setup."""

from contextlib import contextmanager
import hashlib, math, os, time  # noqa: E401

import bpy

from . import device_budget, device_budget_eval, private_roots
from .engine_export_state import preserve, preserve_gltf_export
from .extra_exports_common import atomic_write_and_verify, resolve_export_path
from .vrm_builder import apply_vrm0_extension, apply_vrm1_extensions, apply_vrma_extension
from .vrm_gather import bridged_toon_materials, find_target_armature, gather_vrm_humanoid, gather_vrm_payload  # noqa: F401
from .vrm_glb import build_glb, normalize_vrm_glb, parse_glb
from .vrm_spec import HUMANOID_BONE_NAMES
from .vrm_validate import validate_vrm_facts
from .vrm_verify import default_forbidden_paths, verify_vrm_file, verify_vrma_file
from .vrm_vrma import sanitize_vrma_glb

_LAST_VALIDATION = {}

_GLTF_SAFE_DEFAULTS = {
    "export_draco_mesh_compression_enable": False,
    "export_hierarchy_flatten_bones": False,
    "export_armature_object_remove": False,
    "export_rest_position_armature": True,
    "export_leaf_bone": False,
    "export_try_sparse_sk": False,
    "export_shared_accessors": False,
    "use_visible": False,
    "use_renderable": False,
    "use_active_collection": False,
    "export_tangents": False,
    "export_gn_mesh": False,
}


def last_validation(armature_name=""):
    return _LAST_VALIDATION.get(armature_name)


def auto_setup_vrm(context, armature=None, *, include_arkit_custom=False):
    """Populate ``armature.data.angelo_vrm`` from geometry, bone names, shape keys, and secondary chains."""
    armature = armature or find_target_armature(context)
    if armature is None:
        raise ValueError("No armature found in the scene.")
    facts, payload, _ = gather_vrm_payload(
        context, armature, auto_map=True, export_springs=True, include_arkit_custom=include_arkit_custom,
    )
    cfg = armature.data.angelo_vrm
    if not cfg.model_name.strip():
        cfg.model_name = armature.name
    for slot in HUMANOID_BONE_NAMES:
        setattr(cfg.humanoid, slot, payload["humanoid"].get(slot, ""))

    cfg.expressions.clear()
    for is_custom, group in ((False, payload["expressions_preset"]), (True, payload["expressions_custom"])):
        for ename, expr in group.items():
            item = cfg.expressions.add()
            item.name, item.is_custom, item.is_binary = ename, is_custom, bool(expr.get("is_binary", False))
            for b in expr.get("binds") or ():
                bi = item.binds.add()
                bi.mesh_name, bi.shape_key, bi.weight = b["mesh"], b["shape_key"], float(b["weight"])

    cfg.first_person_meshes.clear()
    for mname, ann in payload["first_person_meshes"].items():
        item = cfg.first_person_meshes.add()
        item.mesh_name, item.annotation = mname, ann
    cfg.look_at_type = payload["look_at"]["type"]

    cfg.springs.clear()
    for sp in payload["springs"]:
        item = cfg.springs.add()
        item.name, item.root_bone = sp["name"], sp["root_bone"]
        item.stiffness, item.drag_force = sp["stiffness"], sp["drag_force"]
        item.gravity_power, item.gravity_dir = sp["gravity_power"], sp["gravity_dir"]
        item.hit_radius, item.center_bone = sp["hit_radius"], sp["center_bone"]
        item.collider_groups = ", ".join(sp["collider_groups"])

    cfg.colliders.clear()
    for col in payload["colliders"]:
        item = cfg.colliders.add()
        item.group, item.bone, item.shape = col["group"], col["bone"], col["shape"]
        item.offset, item.tail, item.radius = col["offset"], col["tail"], col["radius"]

    report = validate_vrm_facts(facts, cfg.spec_version)
    _LAST_VALIDATION[armature.name] = report
    return report


def validate_vrm(context, armature=None, *, spec_version=None, selection_only=False):
    facts, payload, _ = gather_vrm_payload(context, armature, spec_version=spec_version, selection_only=selection_only, auto_map=False)
    ver = spec_version or (payload["spec_version"] if payload else "1.0")
    report = validate_vrm_facts(facts, ver)
    if facts.get("armature"):
        _LAST_VALIDATION[facts["armature"]] = report
    return report


def build_mtoon_viewport_material(mat):
    """Non-destructively configure an MToon-friendly viewport material synced with ``mat.angelo_vrm_mtoon``."""
    cfg = mat.angelo_vrm_mtoon
    cfg.use_custom = True
    cfg.enabled = True
    if getattr(mat, "node_tree", None) is None:
        mat.use_nodes = True
    tree = mat.node_tree
    out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    out = out or next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if out is None:
        out = tree.nodes.new("ShaderNodeOutputMaterial")
        out.location = (600, 0)
    surf_in = out.inputs["Surface"]
    if surf_in.is_linked and surf_in.links[0].from_node.type == "BSDF_PRINCIPLED":
        bsdf = surf_in.links[0].from_node
        bsdf.inputs["Roughness"].default_value = 1.0
        bsdf.inputs["Metallic"].default_value = 0.0
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.0
        return mat
    # Preserve user nodes intact; create a clean Principled BSDF connected to Output.
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (out.location.x - 320, out.location.y)
    bsdf.inputs["Base Color"].default_value = tuple(float(c) for c in mat.diffuse_color[:4])
    bsdf.inputs["Roughness"].default_value = 1.0
    bsdf.inputs["Metallic"].default_value = 0.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.0
    for lk in list(surf_in.links):
        tree.links.remove(lk)
    tree.links.new(bsdf.outputs["BSDF"], surf_in)
    return mat


def _ensure_gltf_addon():
    if not hasattr(bpy.types, "EXPORT_SCENE_OT_gltf"):
        import addon_utils
        addon_utils.enable("io_scene_gltf2", default_set=False, persistent=False)


def _gltf_kwargs(**overrides):
    """Filter explicit glTF export kwargs against the active operator RNA so sticky user presets never leak."""
    merged = {**_GLTF_SAFE_DEFAULTS, **overrides}
    try:
        props = set(bpy.ops.export_scene.gltf.get_rna_type().properties.keys())
        return {k: v for k, v in merged.items() if k in props}
    except Exception:
        return merged


@contextmanager
def _selectable_objects(objs):
    saved = [(o, bool(o.hide_select)) for o in objs if getattr(o, "hide_select", False)]
    try:
        for o, _ in saved:
            o.hide_select = False
        yield
    finally:
        for o, old in saved:
            try:
                o.hide_select = old
            except Exception:
                pass


@contextmanager
def _posed_export_copies(context, arm_obj, meshes, payload):
    """Temporarily bake current Pose Mode posture into disposable duplicates so the source scene stays untouched."""
    scene, layer = context.scene, context.view_layer
    old_pose_pos = arm_obj.data.pose_position
    created_objs, created_data, rename_map = [], [], {}
    try:
        arm_obj.data.pose_position = "POSE"
        layer.update()

        tmp_arm_data = arm_obj.data.copy()
        created_data.append((bpy.data.armatures, tmp_arm_data))
        tmp_arm = arm_obj.copy()
        tmp_arm.data = tmp_arm_data
        scene.collection.objects.link(tmp_arm)
        created_objs.append(tmp_arm)
        rename_map[tmp_arm.name] = arm_obj.name
        for pb_dst, pb_src in zip(tmp_arm.pose.bones, arm_obj.pose.bones):
            pb_dst.rotation_mode, pb_dst.location = pb_src.rotation_mode, pb_src.location
            pb_dst.rotation_quaternion, pb_dst.rotation_euler, pb_dst.scale = (
                pb_src.rotation_quaternion, pb_src.rotation_euler, pb_src.scale
            )

        tmp_meshes = []
        for m in meshes:
            if not any(md.type == "ARMATURE" and md.object == arm_obj for md in m.modifiers):
                tmp_meshes.append(m)
                continue
            tmp_m, tmp_m_data = m.copy(), m.data.copy()
            created_data.append((bpy.data.meshes, tmp_m_data))
            tmp_m.data = tmp_m_data
            scene.collection.objects.link(tmp_m)
            created_objs.append(tmp_m)
            rename_map[tmp_m.name], rename_map[tmp_m_data.name] = m.name, m.data.name
            if tmp_m.parent == arm_obj:
                tmp_m.parent = tmp_arm
            # Disable non-Armature modifiers and mute shape-key drivers/animation during pose bake.
            saved_mod_vp = []
            for md in tmp_m.modifiers:
                if md.type == "ARMATURE" and md.object == arm_obj:
                    md.object = tmp_arm
                elif md.type != "ARMATURE":
                    saved_mod_vp.append((md, md.show_viewport))
                    md.show_viewport = False
            sk = tmp_m_data.shape_keys
            if sk and getattr(sk, "animation_data", None):
                for drv in getattr(sk.animation_data, "drivers", ()):
                    drv.mute = True
                sk.animation_data.action = None
            if sk and len(sk.key_blocks) > 1:
                saved_mutes = [kb.mute for kb in sk.key_blocks]
                saved_vals = [kb.value for kb in sk.key_blocks]
                for kb in sk.key_blocks[1:]:
                    kb.slider_min, kb.slider_max = min(kb.slider_min, 0.0), max(kb.slider_max, 1.0)
                    kb.mute, kb.value = True, 0.0
                layer.update()
                dg = context.evaluated_depsgraph_get()
                ev_base = tmp_m.evaluated_get(dg).to_mesh()
                base_cos = [v.co.copy() for v in ev_base.vertices]
                tmp_m.evaluated_get(dg).to_mesh_clear()
                key_cos = {}
                for ki, kb in enumerate(sk.key_blocks[1:], 1):
                    kb.mute, kb.value = False, 1.0
                    layer.update()
                    dg = context.evaluated_depsgraph_get()
                    ev_k = tmp_m.evaluated_get(dg).to_mesh()
                    if len(ev_k.vertices) == len(base_cos):
                        key_cos[ki] = [v.co.copy() for v in ev_k.vertices]
                    tmp_m.evaluated_get(dg).to_mesh_clear()
                    kb.mute, kb.value = True, 0.0
                if len(base_cos) == len(tmp_m_data.vertices):
                    for vi, co in enumerate(base_cos):
                        sk.key_blocks[0].data[vi].co = tmp_m_data.vertices[vi].co = co
                    for ki, cos in key_cos.items():
                        for vi, co in enumerate(cos):
                            sk.key_blocks[ki].data[vi].co = co
                for kb, mu, va in zip(sk.key_blocks, saved_mutes, saved_vals):
                    kb.mute, kb.value = mu, va
            else:
                layer.update()
                dg = context.evaluated_depsgraph_get()
                ev = tmp_m.evaluated_get(dg).to_mesh()
                if len(ev.vertices) == len(tmp_m_data.vertices):
                    for vi, v in enumerate(ev.vertices):
                        tmp_m_data.vertices[vi].co = v.co
                tmp_m.evaluated_get(dg).to_mesh_clear()
            for md, vp_on in saved_mod_vp:
                md.show_viewport = vp_on
            tmp_meshes.append(tmp_m)

        for o in layer.objects:
            o.select_set(o == tmp_arm)
        layer.objects.active = tmp_arm
        bpy.ops.object.mode_set(mode="POSE")
        bpy.ops.pose.armature_apply(selected=False)
        bpy.ops.object.mode_set(mode="OBJECT")
        layer.update()

        # Re-sample spring leaf tails from the baked rest pose.
        posed_tails = {}
        wmat = tmp_arm.matrix_world
        for lb in list(payload.get("leaf_bone_tails") or ()):
            if lb in tmp_arm.data.bones:
                bx, by, bz = tuple(wmat @ tmp_arm.data.bones[lb].tail_local)
                posed_tails[lb] = (bx, bz, -by)
        yield tmp_arm, tmp_meshes, rename_map, posed_tails
    finally:
        if layer.objects.active in created_objs and layer.objects.active.mode != "OBJECT":
            try: bpy.ops.object.mode_set(mode="OBJECT")
            except Exception: pass
        for o in created_objs:
            try: bpy.data.objects.remove(o, do_unlink=True)
            except Exception: pass
        for coll, datablock in created_data:
            try: coll.remove(datablock, do_unlink=True)
            except Exception: pass
        arm_obj.data.pose_position = old_pose_pos
        layer.update()


def _restore_doc_names(doc, rename_map):
    if not rename_map:
        return
    for coll_key in ("nodes", "meshes"):
        for item in doc.get(coll_key) or ():
            if item.get("name") in rename_map:
                item["name"] = rename_map[item["name"]]


def _combined_verdict(preflight, readback):
    if not readback.get("verified"):
        return "errors"
    all_f = list((preflight or {}).get("findings") or ()) + list(readback.get("issues") or ())
    if any(f.get("severity") == "error" for f in all_f):
        return "errors"
    if any(f.get("severity") == "warn" for f in all_f):
        return "warnings"
    return "clean"


def export_vrm(window, filepath, *, spec_version="1.0", selection_only=False, normalize_bones=True,
               auto_map=True, export_mtoon=True, export_springs=True, include_arkit_custom=False,
               bake_pose=False, armature=None, readback_hook=None, device_profile=None,
               budget_overrides=None, project_dir=None, config_dir=None):
    """Export the active/selected humanoid avatar as a verified VRM 1.0 or VRM 0.x ``.vrm`` file."""
    filepath = resolve_export_path(filepath)
    _ensure_gltf_addon()
    started = time.perf_counter()

    with preserve(window, object_mode=True, animation=True) as context:
        facts, payload, meshes = gather_vrm_payload(
            context, armature=armature, spec_version=spec_version, selection_only=selection_only,
            auto_map=auto_map, export_mtoon=export_mtoon, export_springs=export_springs,
            include_arkit_custom=include_arkit_custom, normalize_bones=normalize_bones,
        )
        preflight = validate_vrm_facts(facts, spec_version)
        if payload is None or not preflight["valid"]:
            errs = "; ".join(f["message"] for f in preflight["findings"] if f["severity"] == "error")
            raise ValueError(f"VRM validation failed: {errs or 'invalid avatar'}")

        arm_obj = payload["armature"]
        rename_map = {}
        leaf_tails = payload.get("leaf_bone_tails")
        with bridged_toon_materials(meshes, payload["materials"]):
            if bake_pose:
                from contextlib import nullcontext
                from .studios.body_jiggle.export import runtime_export_guard
                guard = runtime_export_guard(context.scene, arm_obj) if export_springs else nullcontext()
                with guard:
                    with _posed_export_copies(context, arm_obj, meshes, payload) as (exp_arm, exp_meshes, rename_map, posed_tails):
                        leaf_tails = posed_tails
                        export_objs = [exp_arm] + [m for m in exp_meshes if m != exp_arm]
                        raw_glb = _run_gltf_stage(context, exp_arm, export_objs)
            else:
                old_pose_pos = arm_obj.data.pose_position
                try:
                    arm_obj.data.pose_position = "REST"
                    context.view_layer.update()
                    export_objs = [arm_obj] + [m for m in meshes if m != arm_obj]
                    raw_glb = _run_gltf_stage(context, arm_obj, export_objs)
                finally:
                    arm_obj.data.pose_position = old_pose_pos
                    context.view_layer.update()

    doc, bin_data = parse_glb(raw_glb)
    _restore_doc_names(doc, rename_map)
    source_reversed = float(payload.get("facing_y", -1.0)) > 0.35
    yaw = math.pi if ((spec_version == "0.0") ^ source_reversed) else 0.0
    doc, bin_data, tail_map = normalize_vrm_glb(
        doc, bin_data, yaw_radians=yaw, normalize_bones=normalize_bones or (spec_version == "0.0"),
        leaf_bone_tails=leaf_tails if (export_springs and spec_version == "1.0") else None,
    )
    if spec_version == "1.0":
        doc, bin_data = apply_vrm1_extensions(doc, bin_data, payload, tail_map=tail_map, yaw_radians=yaw)
    else:
        doc, bin_data = apply_vrm0_extension(doc, bin_data, payload, yaw_radians=yaw)

    final_bytes = build_glb(doc, bin_data)
    verify_start = time.perf_counter()
    forbidden = default_forbidden_paths(bpy.data.filepath)

    def _write_bytes(path):
        with open(path, "wb") as fh:
            fh.write(final_bytes)

    readback, size = atomic_write_and_verify(
        filepath, _write_bytes,
        lambda p: verify_vrm_file(p, expected_version=spec_version, forbidden_paths=forbidden),
        readback_hook=readback_hook, label=f"VRM {spec_version}",
    )
    artifact_sha256 = hashlib.sha256(final_bytes).hexdigest()
    decoded_budget = budget_eval = None
    try:
        decoded_budget = device_budget.measure_bytes(final_bytes)
        pdir = project_dir or (os.path.dirname(bpy.data.filepath) if bpy.data.filepath else None)
        budget_eval = device_budget_eval.evaluate_measured(
            decoded_budget, profile_id=device_profile, budget_overrides=budget_overrides,
            project_dir=pdir, config_dir=config_dir,
        )
    except Exception:  # noqa: BLE001
        pass
    rb_issues = list(readback["issues"]) + device_budget_eval.warning_findings(budget_eval)
    verdict = _combined_verdict(preflight, {**readback, "issues": rb_issues})
    out = {
        "target": "VRM", "format": "VRM" if spec_version == "1.0" else "VRM0", "spec_version": spec_version,
        "verified": readback["verified"], "verdict": verdict, "bytes": size,
        "artifact_sha256": artifact_sha256, "decoded_budget": decoded_budget,
        "exported_objects": len(export_objs), "export_ms": round((verify_start - started) * 1000.0, 1),
        "preflight": preflight,
        "readback": {"importer": f"VRM {spec_version}", "verified": readback["verified"],
                     "findings": rb_issues, "clips": [],
                     "ms": round((time.perf_counter() - verify_start) * 1000.0, 1)},
        "stats": readback["stats"],
    }
    if budget_eval is not None:
        out["device_budget"] = budget_eval
    return out


def _run_gltf_stage(context, arm_obj, export_objs):
    with _selectable_objects(export_objs):
        for o in context.view_layer.objects:
            o.select_set(o in export_objs)
        context.view_layer.objects.active = arm_obj
        with private_roots.TemporaryDirectory("angelo-vrm-stage-") as tmp:
            stage_glb = os.path.join(tmp, "stage.glb")
            res = bpy.ops.export_scene.gltf(**_gltf_kwargs(
                filepath=stage_glb, check_existing=False, export_format="GLB",
                use_active_scene=True, use_selection=True, will_save_settings=False,
                export_yup=True, export_apply=False, export_animations=False,
                export_skins=True, export_all_influences=False, export_def_bones=False,
                export_morph=True, export_morph_normal=True, export_morph_tangent=False,
                export_texcoords=True, export_normals=True, export_materials="EXPORT",
                export_image_format="AUTO", export_extras=False, export_cameras=False, export_lights=False,
            ))
            if "FINISHED" not in res or not os.path.isfile(stage_glb):
                raise RuntimeError("glTF stage export failed during VRM build.")
            with open(stage_glb, "rb") as fh:
                return fh.read()


def export_vrma(window, filepath, *, armature=None, frame_start=None, frame_end=None):
    """Export the active humanoid armature's animation as a verified VRM 1.0 Animation (``.vrma``) file."""
    filepath = resolve_export_path(filepath)
    _ensure_gltf_addon()
    started = time.perf_counter()

    with preserve_gltf_export(window, animated=True) as (export_id, _skipped), preserve(window, object_mode=True) as context:
        arm_obj, humanoid, facing_y = gather_vrm_humanoid(context, armature=armature, auto_map=True)
        if arm_obj is None:
            raise ValueError("No humanoid armature found to export as VRMA.")
        if not humanoid.get("hips"):
            raise ValueError("VRMA export requires a humanoid armature with at least 'hips' mapped.")
        scene = context.scene
        old_s, old_e = scene.frame_start, scene.frame_end
        old_pose_pos = arm_obj.data.pose_position
        if frame_start is not None:
            scene.frame_start = int(frame_start)
        if frame_end is not None:
            scene.frame_end = int(frame_end)
        try:
            arm_obj.data.pose_position = "POSE"
            context.view_layer.update()
            with _selectable_objects([arm_obj]):
                for o in context.view_layer.objects:
                    o.select_set(o == arm_obj)
                context.view_layer.objects.active = arm_obj
                with private_roots.TemporaryDirectory("angelo-vrma-stage-") as tmp:
                    stage_glb = os.path.join(tmp, "stage.glb")
                    res = bpy.ops.export_scene.gltf(**_gltf_kwargs(
                        filepath=stage_glb, check_existing=False, export_format="GLB",
                        use_active_scene=True, use_selection=True, will_save_settings=False,
                        gltf_export_id=export_id, export_yup=True, export_rest_position_armature=False,
                        export_animations=True, export_animation_mode="ACTIVE_ACTIONS",
                        export_force_sampling=True, export_frame_range=True, export_skins=False,
                        export_morph=False, export_materials="NONE", export_cameras=False, export_lights=False,
                    ))
                    if "FINISHED" not in res or not os.path.isfile(stage_glb):
                        raise RuntimeError("glTF stage export failed during VRMA build.")
                    with open(stage_glb, "rb") as fh:
                        raw_glb = fh.read()
        finally:
            arm_obj.data.pose_position = old_pose_pos
            scene.frame_start, scene.frame_end = old_s, old_e

    doc, bin_data = parse_glb(raw_glb)
    yaw = math.pi if float(facing_y) > 0.35 else 0.0
    doc, bin_data = sanitize_vrma_glb(doc, bin_data, humanoid, yaw_radians=yaw)
    doc = apply_vrma_extension(doc, humanoid)
    final_bytes = build_glb(doc, bin_data)
    forbidden = default_forbidden_paths(bpy.data.filepath)

    def _write_bytes(path):
        with open(path, "wb") as fh:
            fh.write(final_bytes)

    readback, size = atomic_write_and_verify(
        filepath, _write_bytes, lambda p: verify_vrma_file(p, forbidden_paths=forbidden), label="VRMA",
    )
    artifact_sha256 = hashlib.sha256(final_bytes).hexdigest()
    try: decoded_budget = device_budget.measure_bytes(final_bytes)
    except Exception: decoded_budget = None  # noqa: BLE001
    return {
        "format": "VRMA", "verified": readback["verified"], "verdict": readback["verdict"],
        "bytes": size, "artifact_sha256": artifact_sha256, "decoded_budget": decoded_budget,
        "export_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "readback": readback, "stats": readback["stats"],
    }
