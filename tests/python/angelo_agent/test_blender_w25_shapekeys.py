# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 embedded tests for Angelo v2.3.0 W2.5 Shape Key Toolkit.

Exercises multi-mesh character shape key sync (native drivers + depsgraph evaluation + Undo rollback),
safe cleanup (empty/duplicate/broken drivers + Basis/animated/driven protection), batch ops (set/keyframe/
sync_targets/solo/mute/unmute/zero/sort_by_category), read-only shape_key_audit via angelo_scene_verify,
interactive Blender operators (sync/cleanup/batch/preset save & load), and legacy shape_key_add/value parity.

Run in a disposable instance: ``Angelo --background --factory-startup --disable-autoexec --python-exit-code 1
--python test_blender_w25_shapekeys.py``. No provider, account, or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-w25-shapekeys-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_agent  # noqa: E402
from angelo_agent import (  # noqa: E402
    native_programs as native,
    scene_queries as queries,
    scene_validation as validator,
    shape_key_analyze as ska,
    shape_key_sync as sk,
)
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_fixture_job, commit_operator, no_stages  # noqa: E402

report = {"checks": {}, "details": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path,
          "version": bpy.app.version_string}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if detail is not None:
        report["details"][name] = detail
    assert condition, f"FAILED {name}: {detail}"


def handle(obj):
    return queries.object_handle(obj)


def binding(obj):
    return {"handle": handle(obj), "revision": queries.object_revision(window, obj)}


def settle(job):
    for _ in range(400):
        res = job.poll()
        if res.get("final") or res.get("ready_to_commit"):
            return res
    raise AssertionError("cooperative native program did not settle")


def run_program(operations, *, writes=(), reads=(), expected_checks=()):
    args = validate_call("angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [binding(o) for o in reads],
        "write_set": [binding(o) for o in writes],
        "operations": operations,
        "expected_checks": list(expected_checks),
    })
    job = native.begin(window, "angelo_scene_program", args)
    staged = settle(job)
    assert staged.get("ready_to_commit"), f"Program failed to stage: {staged}"
    bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
    assert job.result and job.result.get("committed") is not False, f"Commit failed: {job.result}"
    return job.result


def run_verify(objs, checks_list):
    args = validate_call("angelo_scene_verify", {
        "read_set": [binding(o) for o in objs],
        "checks": checks_list,
    })
    return validator.execute(window, "angelo_scene_verify", args)


def make_box_mesh(name, offset=(0.0, 0.0, 0.0)):
    ox, oy, oz = offset
    verts = [
        (ox - 1, oy - 1, oz - 1), (ox + 1, oy - 1, oz - 1), (ox + 1, oy + 1, oz - 1), (ox - 1, oy + 1, oz - 1),
        (ox - 1, oy - 1, oz + 1), (ox + 1, oy - 1, oz + 1), (ox + 1, oy + 1, oz + 1), (ox - 1, oy + 1, oz + 1),
    ]
    faces = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 3, 7, 4)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    obj = bpy.data.objects.new(name, me)
    window.scene.collection.objects.link(obj)
    return obj


def add_key(obj, name, delta=None, vert_indices=(4, 5, 6, 7)):
    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    blk = obj.shape_key_add(name=name, from_mix=False)
    blk.value = 0.0
    if delta is not None:
        dx, dy, dz = delta
        for idx in vert_indices:
            co = blk.data[idx].co
            blk.data[idx].co = (co.x + dx, co.y + dy, co.z + dz)
    return blk


def add_custom_native_driver(key, key_name, driver_obj, data_path="location[2]"):
    path = sk.key_block_data_path(key_name)
    fc = key.driver_add(path)
    drv = fc.driver
    drv.type = "AVERAGE"
    var = drv.variables.new()
    var.name = "custom_rig_var"
    var.type = "SINGLE_PROP"
    var.targets[0].id_type = "OBJECT"
    var.targets[0].id = driver_obj
    var.targets[0].data_path = data_path
    return fc


def eval_top_z(obj):
    window.view_layer.update()
    depsgraph = window.view_layer.depsgraph
    ev = obj.evaluated_get(depsgraph)
    me = ev.to_mesh()
    try:
        return float(me.vertices[4].co.z)
    finally:
        ev.to_mesh_clear()


def build_character_scene():
    for o in list(window.scene.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    body = make_box_mesh("Body", (0, 0, 0))
    shirt = make_box_mesh("Shirt", (3, 0, 0))
    hair = make_box_mesh("Hair", (-3, 0, 0))
    # Shared-mesh duplicate of Shirt to verify datablock deduplication
    shirt_copy = bpy.data.objects.new("Shirt_Copy", shirt.data)
    shirt_copy.location.x = 6.0
    window.scene.collection.objects.link(shirt_copy)

    # Body keys (mixed categories, empty, exact dup, protected animated/driven empties, broken drivers)
    add_key(body, "jcm_elbow_90", (0.0, 0.0, 0.15))
    add_key(body, "breast_up", (0.0, 0.0, 0.40))
    add_key(body, "waist_slim", (0.0, -0.20, 0.0))
    add_key(body, "あ", (0.0, 0.0, -0.25))
    add_key(body, "まばたき", (0.0, 0.0, -0.10))
    add_key(body, "vrc.v_aa", (0.0, 0.0, -0.30))
    add_key(body, "eyeBlinkLeft_dup", (0.0, 0.0, -0.50))  # Appears BEFORE canonical ARKit key
    add_key(body, "eyeBlinkLeft", (0.0, 0.0, -0.50))      # Exact same delta -> canonical keep!
    add_key(body, "jawOpen", (0.0, 0.0, -0.35))
    add_key(body, "Mouth_Smile_L", (0.20, 0.0, 0.10))
    add_key(body, "empty_noop", None)
    kf_empty = add_key(body, "empty_keyframed", None)
    kf_empty.keyframe_insert("value", frame=1)
    add_key(body, "empty_driven", None)
    add_custom_native_driver(body.data.shape_keys, "empty_driven", body, "location[2]")

    # Add 2 broken drivers on Body: (1) stale key block path (e.g. after rename/delete), (2) target.id = None
    ghost_fc = body.data.shape_keys.driver_add(sk.key_block_data_path("waist_slim"))
    ghost_fc.driver.type = "AVERAGE"
    ghost_fc.data_path = sk.key_block_data_path("deleted_ghost")
    orphan_fc = body.data.shape_keys.driver_add(sk.key_block_data_path("jcm_elbow_90"))
    orphan_fc.driver.type = "AVERAGE"
    orphan_var = orphan_fc.driver.variables.new()
    orphan_var.name = "missing_ref"
    orphan_var.type = "SINGLE_PROP"
    orphan_var.targets[0].id_type = "KEY"
    orphan_var.targets[0].id = None

    # Shirt keys (includes case-only match and a protected custom driver)
    add_key(shirt, "breast_up", (0.0, 0.0, 0.40))
    add_key(shirt, "waist_slim", (0.0, -0.20, 0.0))
    add_key(shirt, "mouth_smile_l", (0.20, 0.0, 0.10))
    add_key(shirt, "eyeBlinkLeft", (0.0, 0.0, -0.50))
    add_key(shirt, "custom_protected", (0.0, 0.0, 0.25))
    add_custom_native_driver(shirt.data.shape_keys, "custom_protected", shirt, "location[2]")
    # Also add a key on Body with same name to verify custom_protected driver is NOT overwritten!
    add_key(body, "custom_protected", (0.0, 0.0, 0.25))

    # Hair keys
    add_key(hair, "eyeBlinkLeft", (0.0, 0.0, -0.50))
    add_key(hair, "あ", (0.0, 0.0, -0.25))
    add_key(hair, "まばたき", (0.0, 0.0, -0.10))
    add_key(hair, "vrc.v_aa", (0.0, 0.0, -0.30))
    add_key(hair, "breast_up", (0.0, 0.0, 0.40))

    window.view_layer.update()
    return body, shirt, hair, shirt_copy


def main():
    bpy.utils.register_class(commit_operator(report))
    # Ensure deferred operators (including shape_key_ops) are registered!
    if not hasattr(bpy.types, "ANGELO_OT_shape_key_sync"):
        angelo_agent.register()
    angelo_agent.ensure_deferred_registered(catch_errors=False)
    check("deferred_operators_registered", all(
        hasattr(bpy.types, cls_name) for cls_name in (
            "ANGELO_OT_shape_key_sync", "ANGELO_OT_shape_key_cleanup", "ANGELO_OT_shape_key_batch",
            "ANGELO_OT_shape_key_preset_save", "ANGELO_OT_shape_key_preset_load")))

    body, shirt, hair, shirt_copy = build_character_scene()
    bpy.ops.ed.undo_push(message="Initial Character Setup")

    # 1. Read-only shape_key_audit via angelo_scene_verify
    ver = run_verify([body, shirt, hair], [{
        "kind": "shape_key_audit", "target": handle(body),
        "compare_targets": [handle(shirt), handle(hair)],
    }])
    check("audit_verify_passed", ver["passed"], ver)
    obs = ver["checks"][0]["observed"]
    check("audit_categories", obs["category_counts"]["ARKIT"] == 3 and obs["category_counts"]["VRCHAT"] == 1
          and obs["category_counts"]["MMD"] == 2 and obs["category_counts"]["BODY"] == 2
          and obs["category_counts"]["CORRECTIVE"] == 1, obs["category_counts"])
    check("audit_empty_detected", obs["empty_count"] == 3 and "empty_noop" in obs["empty_keys"], obs["empty_keys"])
    check("audit_duplicate_detected", obs["duplicate_count"] == 1
          and obs["duplicate_groups"][0]["keep"] == "eyeBlinkLeft"
          and obs["duplicate_groups"][0]["duplicates"] == ["eyeBlinkLeft_dup"], obs["duplicate_groups"])
    check("audit_broken_drivers_detected", obs["broken_driver_count"] == 2, obs["broken_drivers"])
    shirt_cmp = next(r for r in obs["compare"] if r["target"] == "Shirt")
    check("audit_case_only_match", shirt_cmp["case_only_matches"] == [{"source": "Mouth_Smile_L", "target": "mouth_smile_l"}],
          shirt_cmp)

    # 2a. Category-filtered shape_key_sync (BODY only) via angelo_scene_program + Undo rollback!
    # Note: body is in read_set ONLY; shirt is in write_set!
    # Wait: temporarily clean broken drivers on body? No, body is read-only — wait: staging checks native drivers on
    # bound objects! Our broken drivers on body have type AVERAGE and empty/None targets (native!). Let's verify!
    res_body_sync = run_program(
        [{"kind": "shape_key_sync", "target": handle(body),
          "parameters": {"action": "LINK", "targets": [handle(shirt)], "categories": ["BODY"]}}],
        reads=[body], writes=[shirt],
    )
    check("sync_body_category_committed", res_body_sync["verified"]["exact_preconditions"])
    shirt_drvs = {fc.data_path: fc for fc in shirt.data.shape_keys.animation_data.drivers}
    check("sync_body_only_linked_body_keys",
          sk.key_block_data_path("breast_up") in shirt_drvs
          and sk.key_block_data_path("waist_slim") in shirt_drvs
          and sk.key_block_data_path("eyeBlinkLeft") not in shirt_drvs, list(shirt_drvs))
    check("sync_driver_points_to_live_body_object",
          shirt_drvs[sk.key_block_data_path("breast_up")].driver.variables[0].targets[0].id_type == "OBJECT"
          and shirt_drvs[sk.key_block_data_path("breast_up")].driver.variables[0].targets[0].id == body
          and shirt_drvs[sk.key_block_data_path("breast_up")].driver.variables[0].targets[0].data_path
          == sk.object_key_block_data_path("breast_up"))
    # Verify depsgraph updates Shirt evaluated vertices when Body slider moves!
    z_base = eval_top_z(shirt)
    body.data.shape_keys.key_blocks["breast_up"].value = 0.75
    z_moved = eval_top_z(shirt)
    check("sync_depsgraph_deforms_target_mesh", abs((z_moved - z_base) - 0.30) < 1e-4, (z_base, z_moved))
    body.data.shape_keys.key_blocks["breast_up"].value = 0.0
    window.view_layer.update()

    # Undo rollback check!
    bpy.ops.ed.undo()
    body = bpy.data.objects["Body"]
    shirt = bpy.data.objects["Shirt"]
    hair = bpy.data.objects["Hair"]
    shirt_copy = bpy.data.objects["Shirt_Copy"]
    after_undo_drvs = {fc.data_path for fc in shirt.data.shape_keys.animation_data.drivers}
    check("sync_undo_rolls_back_drivers", sk.key_block_data_path("breast_up") not in after_undo_drvs
          and sk.key_block_data_path("custom_protected") in after_undo_drvs, sorted(after_undo_drvs))

    # 2b. Full CASE_INSENSITIVE sync to Shirt + Hair with shape_key_audit(require_synced=True)!
    run_program(
        [{"kind": "shape_key_sync", "target": handle(body),
          "parameters": {"action": "LINK", "targets": [handle(shirt), handle(hair)], "match_mode": "CASE_INSENSITIVE"}}],
        reads=[body], writes=[shirt, hair],
        expected_checks=[{"kind": "shape_key_audit", "target": handle(body), "compare_targets": [handle(hair)],
                          "require_synced": True}],
    )
    shirt_drvs = {fc.data_path: fc for fc in shirt.data.shape_keys.animation_data.drivers}
    check("sync_case_insensitive_linked", sk.key_block_data_path("mouth_smile_l") in shirt_drvs)
    check("sync_protects_custom_driver",
          not sk.is_angelo_sync_driver(shirt_drvs[sk.key_block_data_path("custom_protected")])
          and shirt_drvs[sk.key_block_data_path("custom_protected")].driver.variables[0].name == "custom_rig_var")

    hair_base_z = eval_top_z(hair)
    body.data.shape_keys.key_blocks["eyeBlinkLeft"].value = 0.8
    hair_blink_z = eval_top_z(hair)
    check("sync_hair_depsgraph_deforms", abs((hair_blink_z - hair_base_z) - (-0.40)) < 1e-4, (hair_base_z, hair_blink_z))

    # 2c. UNLINK keeping evaluated values + preserving custom driver
    run_program(
        [{"kind": "shape_key_sync", "target": handle(body),
          "parameters": {"action": "UNLINK", "targets": [handle(hair), handle(shirt)], "keep_values": True}}],
        reads=[body], writes=[hair, shirt],
    )
    hair_drvs = list(hair.data.shape_keys.animation_data.drivers) if hair.data.shape_keys.animation_data else []
    check("unlink_removed_angelo_drivers", len(hair_drvs) == 0, len(hair_drvs))
    check("unlink_kept_evaluated_value", abs(hair.data.shape_keys.key_blocks["eyeBlinkLeft"].value - 0.8) < 1e-4,
          hair.data.shape_keys.key_blocks["eyeBlinkLeft"].value)
    shirt_drvs_after = {fc.data_path: fc for fc in shirt.data.shape_keys.animation_data.drivers}
    check("unlink_preserved_custom_driver",
          list(shirt_drvs_after.keys()) == [sk.key_block_data_path("custom_protected")], list(shirt_drvs_after))

    # 2d. COPY_VALUES via angelo_scene_program
    body.data.shape_keys.key_blocks["あ"].value = 0.65
    body.data.shape_keys.key_blocks["あ"].mute = True
    run_program(
        [{"kind": "shape_key_sync", "target": handle(body),
          "parameters": {"action": "COPY_VALUES", "targets": [handle(hair)], "categories": ["MMD"]}}],
        reads=[body], writes=[hair],
    )
    check("copy_values_mirrored_value_and_mute",
          abs(hair.data.shape_keys.key_blocks["あ"].value - 0.65) < 1e-4
          and hair.data.shape_keys.key_blocks["あ"].mute is True
          and len(hair.data.shape_keys.animation_data.drivers) == 0)

    # 2e. Shared mesh datablock deduplication (Shirt + fresh Shirt_Shared sharing Shirt.data)
    shirt_shared = bpy.data.objects.new("Shirt_Shared", shirt.data)
    window.scene.collection.objects.link(shirt_shared)
    dedup = sk.sync_shape_keys(body, [shirt, shirt_shared], action="LINK", categories=["BODY"])
    check("shared_datablock_deduplicated", dedup["skipped_shared_targets"] == ["Shirt_Shared"] and dedup["linked"] == 2, dedup)
    sk.unlink_shape_keys(body, [shirt], keep_values=False)
    bpy.data.objects.remove(shirt_shared, do_unlink=True)

    # 3. shape_key_cleanup via angelo_scene_program
    run_program(
        [{"kind": "shape_key_cleanup", "target": handle(body),
          "parameters": {"remove_empty": True, "remove_duplicates": True, "remove_broken_drivers": True}}],
        writes=[body],
        expected_checks=[{"kind": "shape_key_audit", "target": handle(body),
                          "max_duplicates": 0, "max_broken_drivers": 0}],
    )
    body_names = [b.name for b in body.data.shape_keys.key_blocks]
    check("cleanup_kept_basis_first", body_names[0] == "Basis", body_names)
    check("cleanup_removed_empty_and_dup", "empty_noop" not in body_names and "eyeBlinkLeft_dup" not in body_names
          and "eyeBlinkLeft" in body_names, body_names)
    check("cleanup_protected_animated_and_driven",
          "empty_keyframed" in body_names and "empty_driven" in body_names, body_names)
    check("cleanup_removed_broken_drivers", len(sk.find_broken_drivers(body.data.shape_keys)) == 0)

    # 4. shape_key_batch via angelo_scene_program (SET_VALUES+frame+sync_targets, SOLO, MUTE, UNMUTE, ZERO, SORT)
    run_program(
        [{"kind": "shape_key_batch", "target": handle(body),
          "parameters": {"mode": "SET_VALUES", "values": {"eyeBlinkLeft": 0.45, "jawOpen": 0.6},
                         "frame": 12, "sync_targets": [handle(hair)]}}],
        writes=[body, hair],
    )
    check("batch_set_values_and_mirror",
          abs(body.data.shape_keys.key_blocks["eyeBlinkLeft"].value - 0.45) < 1e-4
          and abs(body.data.shape_keys.key_blocks["jawOpen"].value - 0.6) < 1e-4
          and abs(hair.data.shape_keys.key_blocks["eyeBlinkLeft"].value - 0.45) < 1e-4)
    _, keyframed_now = sk.animated_key_names(body.data.shape_keys)
    check("batch_keyframed_at_frame", "eyeBlinkLeft" in keyframed_now and "jawOpen" in keyframed_now, sorted(keyframed_now))

    run_program(
        [{"kind": "shape_key_batch", "target": handle(body),
          "parameters": {"mode": "SOLO", "categories": ["MMD"]}}],
        writes=[body],
    )
    check("batch_solo_mmd",
          body.data.shape_keys.key_blocks["Basis"].mute is False
          and body.data.shape_keys.key_blocks["あ"].mute is False
          and body.data.shape_keys.key_blocks["eyeBlinkLeft"].mute is True)

    run_program(
        [
            {"kind": "shape_key_batch", "target": handle(body), "parameters": {"mode": "UNMUTE"}},
            {"kind": "shape_key_batch", "target": handle(body), "parameters": {"mode": "MUTE", "categories": ["ARKIT"]}},
        ],
        writes=[body],
    )
    check("batch_mute_unmute",
          body.data.shape_keys.key_blocks["eyeBlinkLeft"].mute is True
          and body.data.shape_keys.key_blocks["breast_up"].mute is False)

    run_program(
        [{"kind": "shape_key_batch", "target": handle(body), "parameters": {"mode": "ZERO", "categories": ["BODY"]}}],
        writes=[body],
    )
    check("batch_zero_body", abs(body.data.shape_keys.key_blocks["breast_up"].value) < 1e-6)

    # Sort by category while preserving Basis at 0 and preserving live driver on empty_driven!
    blink_co_before = np.array([tuple(v.co) for v in body.data.shape_keys.key_blocks["eyeBlinkLeft"].data])
    run_program(
        [{"kind": "shape_key_batch", "target": handle(body), "parameters": {"mode": "SORT_BY_CATEGORY"}}],
        writes=[body],
    )
    sorted_names = [b.name for b in body.data.shape_keys.key_blocks]
    sorted_ranks = [ska.CATEGORY_ORDER[ska.classify_shape_key(n)] for n in sorted_names[1:]]
    blink_co_after = np.array([tuple(v.co) for v in body.data.shape_keys.key_blocks["eyeBlinkLeft"].data])
    check("batch_sort_by_category", sorted_names[0] == "Basis" and sorted_ranks == sorted(sorted_ranks)
          and np.allclose(blink_co_before, blink_co_after)
          and sk.key_block_data_path("empty_driven") in {fc.data_path for fc in body.data.shape_keys.animation_data.drivers},
          sorted_names)

    # 5. Interactive Blender operators (sync, cleanup, batch, preset save & load round-trip)
    for o in window.scene.objects:
        o.select_set(False)
    body.select_set(True)
    hair.select_set(True)
    window.view_layer.objects.active = body
    with bpy.context.temp_override(scene=window.scene, view_layer=window.view_layer,
                                   active_object=body, object=body, selected_objects=[body, hair]):
        check("op_sync_link", bpy.ops.angelo.shape_key_sync(action="LINK") == {"FINISHED"})
        check("op_sync_unlink", bpy.ops.angelo.shape_key_sync(action="UNLINK", keep_values=True) == {"FINISHED"})
        add_key(hair, "op_temp_empty", None)
        window.view_layer.objects.active = hair
    with bpy.context.temp_override(scene=window.scene, view_layer=window.view_layer,
                                   active_object=hair, object=hair, selected_objects=[hair]):
        check("op_cleanup", bpy.ops.angelo.shape_key_cleanup(remove_empty=True) == {"FINISHED"}
              and "op_temp_empty" not in hair.data.shape_keys.key_blocks)
        hair.data.shape_keys.key_blocks["eyeBlinkLeft"].value = 0.72
        hair.data.shape_keys.key_blocks["あ"].value = 0.33
        hair.data.shape_keys.key_blocks["あ"].mute = True
        preset_path = str(OUT / "test_preset.json")
        check("op_preset_save", bpy.ops.angelo.shape_key_preset_save(filepath=preset_path, preset_name="Test") == {"FINISHED"})
        check("op_batch_zero", bpy.ops.angelo.shape_key_batch(mode="ZERO") == {"FINISHED"}
              and abs(hair.data.shape_keys.key_blocks["eyeBlinkLeft"].value) < 1e-6)
        hair.data.shape_keys.key_blocks["あ"].mute = False
        check("op_preset_load", bpy.ops.angelo.shape_key_preset_load(filepath=preset_path, apply_mutes=True) == {"FINISHED"})
        check("op_preset_roundtrip",
              abs(hair.data.shape_keys.key_blocks["eyeBlinkLeft"].value - 0.72) < 1e-4
              and abs(hair.data.shape_keys.key_blocks["あ"].value - 0.33) < 1e-4
              and hair.data.shape_keys.key_blocks["あ"].mute is True)

    # 6. Legacy shape_key_add / shape_key_value parity + same-program add+sync (both source & target swapped!)
    run_program(
        [
            {"kind": "shape_key_add", "target": handle(hair), "parameters": {"name": "LegacySmile", "value": 0.25}},
            {"kind": "shape_key_value", "target": handle(hair), "parameters": {"name": "LegacySmile", "value": 0.5}},
            {"kind": "shape_key_add", "target": handle(body), "parameters": {"name": "SameProgKey", "value": 0.4}},
            {"kind": "shape_key_add", "target": handle(hair), "parameters": {"name": "SameProgKey", "value": 0.0}},
            {"kind": "shape_key_sync", "target": handle(body),
             "parameters": {"action": "LINK", "targets": [handle(hair)], "names": ["SameProgKey"]}},
        ],
        writes=[body, hair],
    )
    body_key_after = body.data.shape_keys
    hair_key_after = hair.data.shape_keys
    same_prog_drv = hair_key_after.animation_data.drivers.find(sk.key_block_data_path("SameProgKey"))
    check("same_program_add_and_sync_swapped_source",
          body_key_after.user == body.data
          and same_prog_drv is not None
          and same_prog_drv.driver.variables[0].targets[0].id_type == "OBJECT"
          and same_prog_drv.driver.variables[0].targets[0].id == body
          and abs(hair_key_after.key_blocks["SameProgKey"].value - 0.4) < 1e-4,
          {"user": getattr(body_key_after.user, "name", None),
           "driver_target": getattr(same_prog_drv.driver.variables[0].targets[0].id, "name", None)
           if same_prog_drv else None,
           "hair_val": hair_key_after.key_blocks["SameProgKey"].value})
    check("legacy_shape_key_add_value_preserved",
          "LegacySmile" in hair.data.shape_keys.key_blocks
          and abs(hair.data.shape_keys.key_blocks["LegacySmile"].value - 0.5) < 1e-5)

    # Verify face_rig_controls-style driver (cap + v0) is never touched by default sync or unlink
    fc_face = hair_key_after.driver_add(sk.key_block_data_path("LegacySmile"))
    fc_face.driver.type = "AVERAGE"
    v_cap = fc_face.driver.variables.new()
    v_cap.name, v_cap.type = "cap", "SINGLE_PROP"
    v_cap.targets[0].id_type, v_cap.targets[0].id, v_cap.targets[0].data_path = "OBJECT", hair, "location[0]"
    add_key(body, "LegacySmile", (0.0, 0.0, 0.2))
    res_face_prot = sk.sync_shape_keys(body, [hair], action="LINK", names=["LegacySmile"])
    check("face_rig_driver_protected_on_sync",
          res_face_prot["linked"] == 0 and any("LegacySmile" in s for s in res_face_prot["skipped_existing_drivers"]),
          res_face_prot)
    res_face_unlink = sk.unlink_shape_keys(body, [hair], names=["LegacySmile"])
    check("face_rig_driver_protected_on_unlink",
          res_face_unlink["unlinked"] == 0
          and hair_key_after.animation_data.drivers.find(sk.key_block_data_path("LegacySmile")) is not None,
          res_face_unlink)

    run_audit_regression_suite()
    run_active_shape_key_commit_suite()
    run_confined_preset_load_checks()
    check("no_stray_stages", no_stages())
    report["success"] = True


def run_program_expect_refusal(operations, *, writes=(), reads=(), expected_code="VALIDATION"):
    args = validate_call("angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [binding(o) for o in reads],
        "write_set": [binding(o) for o in writes],
        "operations": operations,
        "expected_checks": [],
    })
    job = native.begin(window, "angelo_scene_program", args)
    res = settle(job)
    assert res.get("final") and not res.get("success") and res.get("error_code") == expected_code, (
        f"Expected {expected_code} refusal, got: {res}")
    return res


def run_audit_regression_suite():
    # --- A. Cleanup safety: L/R vertex-group masks, non-Basis relative_key, transitive rel_refs, locks, nonzero, external drivers, NLA meta, absolute ---
    clean_obj = make_box_mesh("CleanSafety", (12, 0, 0))
    vg_l = clean_obj.vertex_groups.new(name="Eye.L")
    vg_r = clean_obj.vertex_groups.new(name="Eye.R")
    vg_l.add([4, 5], 1.0, "REPLACE")
    vg_r.add([6, 7], 1.0, "REPLACE")
    b_l = add_key(clean_obj, "Blink_L", (0.0, 0.0, -0.3))
    b_l.vertex_group = "Eye.L"
    b_r = add_key(clean_obj, "Blink_R", (0.0, 0.0, -0.3))
    b_r.vertex_group = "Eye.R"
    smile_k = add_key(clean_obj, "SmileBase", (0.0, 0.0, 0.25))
    inv_k = add_key(clean_obj, "InvSmile", None)  # Coords == Basis, but relative_key == SmileBase -> non-empty!
    inv_k.relative_key = smile_k
    p_emp = add_key(clean_obj, "ParentEmpty", None)
    m_emp = add_key(clean_obj, "MidEmpty", None)
    m_emp.relative_key = p_emp
    c_anim = add_key(clean_obj, "ChildAnim", None)
    c_anim.relative_key = m_emp
    c_anim.keyframe_insert("value", frame=5)
    locked_emp = add_key(clean_obj, "LockedEmpty", None)
    locked_emp.lock_shape = True
    nz_orig = add_key(clean_obj, "DupKeep", (0.1, 0.0, 0.0))
    nz_dup = add_key(clean_obj, "DupNonZero", (0.1, 0.0, 0.0))
    nz_dup.value = 0.4
    # Outbound external driver on another mesh reading an empty key on CleanSafety
    ext_ctrl = add_key(clean_obj, "ExtCtrlEmpty", None)
    ext_consumer = make_box_mesh("ExtConsumer", (15, 0, 0))
    add_key(ext_consumer, "FollowExt", (0.0, 0.0, 0.2))
    ext_fc = ext_consumer.data.shape_keys.driver_add(sk.key_block_data_path("FollowExt"))
    ext_fc.driver.type = "AVERAGE"
    ext_v = ext_fc.driver.variables.new()
    ext_v.name, ext_v.type = "ext_read", "SINGLE_PROP"
    ext_v.targets[0].id_type, ext_v.targets[0].id = "OBJECT", clean_obj
    ext_v.targets[0].data_path = sk.object_key_block_data_path("ExtCtrlEmpty")
    # Valid indexed driver, single-quoted driver, fallback driver, and broken object-property driver
    add_key(clean_obj, "IdxDriven", None)
    idx_pos = clean_obj.data.shape_keys.key_blocks.find("IdxDriven")
    fc_idx = clean_obj.data.shape_keys.driver_add(f"key_blocks[{idx_pos}].value")
    fc_idx.driver.type = "AVERAGE"
    v_idx = fc_idx.driver.variables.new()
    v_idx.name, v_idx.type = "idx_v", "SINGLE_PROP"
    v_idx.targets[0].id_type, v_idx.targets[0].id, v_idx.targets[0].data_path = "OBJECT", clean_obj, "location[0]"
    add_key(clean_obj, "SingleQuoteDriven", (0.0, 0.2, 0.0))
    fc_sq = clean_obj.data.shape_keys.driver_add(sk.key_block_data_path("SingleQuoteDriven"))
    fc_sq.data_path = "key_blocks['SingleQuoteDriven'].value"
    fc_sq.driver.type = "AVERAGE"
    v_sq = fc_sq.driver.variables.new()
    v_sq.name, v_sq.type = "sq_v", "SINGLE_PROP"
    v_sq.targets[0].id_type, v_sq.targets[0].id, v_sq.targets[0].data_path = "OBJECT", clean_obj, "location[1]"
    add_key(clean_obj, "FallbackDriven", (0.0, 0.3, 0.0))
    fc_fb = clean_obj.data.shape_keys.driver_add(sk.key_block_data_path("FallbackDriven"))
    fc_fb.driver.type = "AVERAGE"
    v_fb = fc_fb.driver.variables.new()
    v_fb.name, v_fb.type = "fb_v", "SINGLE_PROP"
    v_fb.targets[0].id_type, v_fb.targets[0].id, v_fb.targets[0].data_path = "OBJECT", clean_obj, "missing_fb_prop"
    v_fb.targets[0].use_fallback_value = True
    v_fb.targets[0].fallback_value = 0.25
    add_key(clean_obj, "BrokenObjProp", (0.0, 0.4, 0.0))
    fc_bad_prop = clean_obj.data.shape_keys.driver_add(sk.key_block_data_path("BrokenObjProp"))
    fc_bad_prop.driver.type = "AVERAGE"
    v_bp = fc_bad_prop.driver.variables.new()
    v_bp.name, v_bp.type = "bp_v", "SINGLE_PROP"
    v_bp.targets[0].id_type, v_bp.targets[0].id, v_bp.targets[0].data_path = "OBJECT", clean_obj, "nonexistent_prop"
    # NLA meta-strip animation protection
    nla_obj = make_box_mesh("NlaMetaMesh", (18, 0, 0))
    nla_emp = add_key(nla_obj, "MetaEmpty", None)
    nla_emp.keyframe_insert("value", frame=1)
    nla_key = nla_obj.data.shape_keys
    nla_act = nla_key.animation_data.action
    nla_slot = nla_key.animation_data.action_slot
    nla_key.animation_data.action = None
    trk = nla_key.animation_data.nla_tracks.new()
    st = trk.strips.new("Inner", 1, nla_act)
    if hasattr(st, "action_slot"):
        st.action_slot = nla_slot
    # Scoped broken driver check before cleanup
    broken_found = sk.find_broken_drivers(clean_obj.data.shape_keys)
    check("broken_driver_catches_missing_obj_prop_and_preserves_indexed_sq_fallback",
          len(broken_found) == 1 and broken_found[0][1] == "missing_target_property"
          and "BrokenObjProp" in broken_found[0][0].data_path, [(f.data_path, r) for f, r in broken_found])
    res_clean = sk.cleanup_shape_keys(clean_obj, remove_empty=True, remove_duplicates=True, remove_broken_drivers=True)
    rem_names = [b.name for b in clean_obj.data.shape_keys.key_blocks]
    check("cleanup_preserves_lr_rel_transitive_lock_nonzero_external",
          all(n in rem_names for n in (
              "Blink_L", "Blink_R", "InvSmile", "ParentEmpty", "MidEmpty", "ChildAnim",
              "LockedEmpty", "DupKeep", "DupNonZero", "ExtCtrlEmpty", "IdxDriven",
              "SingleQuoteDriven", "FallbackDriven"))
          and res_clean["removed_broken_drivers"] == 1
          and any(p["name"] == "ExtCtrlEmpty" and p["reason"] == "external_driver_source" for p in res_clean["protected"])
          and any(p["name"] == "ParentEmpty" and p["reason"] == "relative_key_target" for p in res_clean["protected"])
          and any(p["name"] == "LockedEmpty" and p["reason"] == "locked" for p in res_clean["protected"])
          and any(p["name"] == "DupNonZero" and p["reason"] == "nonzero_value" for p in res_clean["protected"]),
          {"rem": rem_names, "res": res_clean})
    nla_res = sk.cleanup_shape_keys(nla_obj, remove_empty=True)
    check("cleanup_protects_nla_keyframed_key", "MetaEmpty" in nla_obj.data.shape_keys.key_blocks, nla_res)

    # Zero-change cleanup preserves live Mesh/Key pointers (remove staging-non-native single-quote/fallback drivers first)!
    for fc in list(clean_obj.data.shape_keys.animation_data.drivers):
        if "SingleQuoteDriven" in fc.data_path or "FallbackDriven" in fc.data_path:
            clean_obj.data.shape_keys.animation_data.drivers.remove(fc)
    window.view_layer.update()
    prev_mesh_ptr = clean_obj.data.as_pointer()
    prev_key_ptr = clean_obj.data.shape_keys.as_pointer()
    run_program(
        [{"kind": "shape_key_cleanup", "target": handle(clean_obj),
          "parameters": {"remove_empty": True, "remove_duplicates": True, "remove_broken_drivers": True}}],
        writes=[clean_obj],
    )
    check("zero_change_cleanup_preserves_live_mesh_key",
          clean_obj.data.as_pointer() == prev_mesh_ptr and clean_obj.data.shape_keys.as_pointer() == prev_key_ptr)

    # Absolute shape keys refusal
    abs_obj = make_box_mesh("AbsKeys", (21, 0, 0))
    add_key(abs_obj, "Frame1", (0.0, 0.0, 0.5))
    abs_obj.data.shape_keys.use_relative = False
    for label, fn in (
        ("cleanup", lambda: sk.cleanup_shape_keys(abs_obj, remove_empty=True)),
        ("batch", lambda: sk.batch_shape_keys(abs_obj, "ZERO")),
        ("sync", lambda: sk.sync_shape_keys(abs_obj, [clean_obj], action="LINK")),
        ("preset", lambda: sk.apply_preset_dict(abs_obj, {"schema": ska.PRESET_SCHEMA, "name": "a", "values": {"Frame1": 0.5}})),
    ):
        raised = False
        try:
            fn()
        except ValueError:
            raised = True
        check(f"absolute_keys_refused_{label}", raised)

    # --- B. Blender 5.3 multi-select SORT_BY_CATEGORY + active key preservation + indexed refusal ---
    sort_obj = make_box_mesh("MultiSelSort", (24, 0, 0))
    add_key(sort_obj, "zzz_other", (0.0, 0.0, 0.1))
    add_key(sort_obj, "jcm_knee", (0.0, 0.0, 0.1))
    add_key(sort_obj, "breast_up", (0.0, 0.0, 0.1))
    add_key(sort_obj, "あ", (0.0, 0.0, 0.1))
    add_key(sort_obj, "vrc.v_aa", (0.0, 0.0, 0.1))
    add_key(sort_obj, "jawOpen", (0.0, 0.0, 0.1))
    s_key = sort_obj.data.shape_keys
    # Select multiple keys BEFORE sorting (the exact Blender 5.3 multi-select hazard!)
    for kb in s_key.key_blocks:
        kb.select = kb.name in ("zzz_other", "breast_up", "jawOpen")
    sort_obj.active_shape_key_index = s_key.key_blocks.find("breast_up")
    window.view_layer.update()
    run_program(
        [{"kind": "shape_key_batch", "target": handle(sort_obj), "parameters": {"mode": "SORT_BY_CATEGORY"}}],
        writes=[sort_obj],
    )
    s_key_after = sort_obj.data.shape_keys
    s_names = [b.name for b in s_key_after.key_blocks]
    expected_sort = ["Basis", "jawOpen", "vrc.v_aa", "あ", "breast_up", "jcm_knee", "zzz_other"]
    sel_after = {kb.name for kb in s_key_after.key_blocks if kb.select}
    check("multiselect_sort_exact_order_and_active_preserved",
          s_names == expected_sort
          and sort_obj.active_shape_key.name == "breast_up"
          and sel_after == {"zzz_other", "breast_up", "jawOpen"},
          {"names": s_names, "active": sort_obj.active_shape_key.name, "sel": sorted(sel_after)})
    # Indexed driver refuses SORT_BY_CATEGORY
    fc_sort_idx = s_key_after.driver_add("key_blocks[1].value")
    fc_sort_idx.driver.type = "AVERAGE"
    idx_sort_refused = False
    try:
        sk.batch_shape_keys(sort_obj, "SORT_BY_CATEGORY")
    except ValueError:
        idx_sort_refused = True
    check("sort_refuses_indexed_driver_paths", idx_sort_refused)

    # --- C. Two-commit sync persistence + 2-mesh & 3-mesh cycle rejection + scoped UNLINK + Face Controls + range copy ---
    src_a = make_box_mesh("PersistBody", (27, 0, 0))
    tgt_b = make_box_mesh("PersistShirt", (30, 0, 0))
    tgt_c = make_box_mesh("PersistHair", (33, 0, 0))
    for ob in (src_a, tgt_b, tgt_c):
        add_key(ob, "breast_up", (0.0, 0.0, 0.40))
        add_key(ob, "eyeBlinkLeft", (0.0, 0.0, -0.50))
    window.view_layer.update()
    # Commit 1: LINK PersistBody -> PersistShirt
    run_program(
        [{"kind": "shape_key_sync", "target": handle(src_a),
          "parameters": {"action": "LINK", "targets": [handle(tgt_b)], "names": ["breast_up"]}}],
        reads=[src_a], writes=[tgt_b],
    )
    key_a_before = src_a.data.shape_keys.as_pointer()
    # Commit 2: Modify PersistBody ALONE (swaps PersistBody's Mesh & Key while PersistShirt is NOT in Commit 2!)
    run_program(
        [{"kind": "shape_key_batch", "target": handle(src_a),
          "parameters": {"mode": "SET_VALUES", "values": {"breast_up": 0.75}}}],
        writes=[src_a],
    )
    key_a_after = src_a.data.shape_keys.as_pointer()
    z_after_commit2 = eval_top_z(tgt_b)
    src_a.data.shape_keys.key_blocks["breast_up"].value = 0.25
    z_after_manual = eval_top_z(tgt_b)
    check("two_commit_sync_survives_source_mesh_swap",
          key_a_after != key_a_before
          and abs(z_after_commit2 - (1.0 + 0.30)) < 1e-4
          and abs(z_after_manual - (1.0 + 0.10)) < 1e-4,
          {"key_swapped": key_a_after != key_a_before, "z2": z_after_commit2, "zm": z_after_manual})

    # 2-mesh cycle rejection (PersistShirt -> PersistBody refused both directly & staged!)
    run_program_expect_refusal(
        [{"kind": "shape_key_sync", "target": handle(tgt_b),
          "parameters": {"action": "LINK", "targets": [handle(src_a)], "names": ["breast_up"]}}],
        reads=[tgt_b], writes=[src_a], expected_code="VALIDATION",
    )
    # 3-mesh transitive cycle rejection: PersistBody -> PersistShirt -> PersistHair, then PersistHair -> PersistBody!
    sk.sync_shape_keys(tgt_b, [tgt_c], action="LINK", names=["breast_up"])
    cycle3_refused = False
    try:
        sk.sync_shape_keys(tgt_c, [src_a], action="LINK", names=["breast_up"])
    except ValueError:
        cycle3_refused = True
    check("two_and_three_mesh_driver_cycles_rejected", cycle3_refused)

    # Scoped UNLINK preserves another source's links!
    sk.unlink_shape_keys(tgt_b, [tgt_c], keep_values=False)
    sk.sync_shape_keys(tgt_c, [tgt_b], action="LINK", names=["eyeBlinkLeft"])
    sk.unlink_shape_keys(src_a, [tgt_b], keep_values=False)
    b_drvs = sk.value_driver_map(tgt_b.data.shape_keys)
    check("scoped_unlink_preserves_other_source_links",
          "breast_up" not in b_drvs and "eyeBlinkLeft" in b_drvs, list(b_drvs))
    # Orphaned source (keys deleted) can still be unlinked!
    for blk in list(tgt_c.data.shape_keys.key_blocks)[::-1]:
        tgt_c.shape_key_remove(blk)
    orphan_unlink = sk.unlink_shape_keys(tgt_c, [tgt_b], keep_values=False)
    check("unlink_succeeds_when_source_has_no_keys",
          orphan_unlink["unlinked"] == 1 and "eyeBlinkLeft" not in sk.value_driver_map(tgt_b.data.shape_keys), orphan_unlink)

    # Face Controls board driver protection even under overwrite_drivers=True & all_drivers=True!
    board_arm_data = bpy.data.armatures.new("MockFaceBoard")
    board_arm = bpy.data.objects.new("MockFaceBoard", board_arm_data)
    board_arm["angelo_face_board"] = True
    board_arm["eyeBlinkLeft"] = 0.0
    window.scene.collection.objects.link(board_arm)
    tgt_b.data.shape_keys["angelo_face_controls"] = board_arm
    fc_board = tgt_b.data.shape_keys.driver_add(sk.key_block_data_path("eyeBlinkLeft"))
    fc_board.driver.type = "AVERAGE"
    v_cap = fc_board.driver.variables.new()
    v_cap.name, v_cap.type = "cap", "SINGLE_PROP"
    v_cap.targets[0].id_type, v_cap.targets[0].id, v_cap.targets[0].data_path = "OBJECT", board_arm, '["eyeBlinkLeft"]'
    res_ovr = sk.sync_shape_keys(src_a, [tgt_b], action="LINK", names=["eyeBlinkLeft"], overwrite_drivers=True)
    res_all = sk.unlink_shape_keys(src_a, [tgt_b], names=["eyeBlinkLeft"], all_drivers=True)
    check("face_controls_protected_even_on_overwrite_and_all_drivers",
          res_ovr["linked"] == 0 and res_all["unlinked"] == 0
          and "eyeBlinkLeft" in sk.value_driver_map(tgt_b.data.shape_keys), (res_ovr, res_all))
    # Clean up mock board driver for next tests
    tgt_b.data.shape_keys.animation_data.drivers.remove(sk.value_driver_map(tgt_b.data.shape_keys)["eyeBlinkLeft"])
    del tgt_b.data.shape_keys["angelo_face_controls"]

    # Slider range copy [1.5, 2.0] onto [0.0, 1.0] without clamping + COPY_VALUES overwrite_drivers removes driver!
    src_blk = src_a.data.shape_keys.key_blocks["breast_up"]
    src_blk.slider_max = 2.0
    src_blk.slider_min = 1.5
    src_blk.value = 1.75
    sk.sync_shape_keys(src_a, [tgt_b], action="LINK", names=["breast_up"], match_ranges=True)
    tgt_blk = tgt_b.data.shape_keys.key_blocks["breast_up"]
    check("slider_range_copy_high_interval_unclamped",
          abs(tgt_blk.slider_min - 1.5) < 1e-5 and abs(tgt_blk.slider_max - 2.0) < 1e-5,
          (tgt_blk.slider_min, tgt_blk.slider_max))
    sk.copy_values(src_a, [tgt_b], names=["breast_up"], overwrite_drivers=True)
    check("copy_values_overwrite_drivers_removes_driver",
          "breast_up" not in sk.value_driver_map(tgt_b.data.shape_keys)
          and abs(tgt_blk.value - 1.75) < 1e-4)

    # Case-insensitive exact-first matching
    ci_src = make_box_mesh("CISrc", (36, 0, 0))
    ci_tgt = make_box_mesh("CITgt", (39, 0, 0))
    add_key(ci_src, "smile", (0.0, 0.0, 0.1)).value = 0.2
    add_key(ci_src, "Smile", (0.0, 0.0, 0.1)).value = 0.9
    add_key(ci_tgt, "Smile", (0.0, 0.0, 0.1)).value = 0.0
    sk.sync_shape_keys(ci_src, [ci_tgt], action="LINK", match_mode="CASE_INSENSITIVE")
    ci_fc = sk.value_driver_map(ci_tgt.data.shape_keys)["Smile"]
    check("ci_sync_reserves_exact_match_first",
          ci_fc.driver.variables[0].targets[0].data_path == sk.object_key_block_data_path("Smile"),
          ci_fc.driver.variables[0].targets[0].data_path)

    # --- D. require_synced strictness, kept_values preservation, SOLO/ZERO/SET_VALUES filters, preset security ---
    nomatch_tgt = make_box_mesh("NoMatchTgt", (42, 0, 0))
    add_key(nomatch_tgt, "CompletelyDifferent", (0.0, 0.0, 0.1))
    window.view_layer.update()
    ver_nomatch = run_verify([src_a, nomatch_tgt], [{
        "kind": "shape_key_audit", "target": handle(src_a),
        "compare_targets": [handle(nomatch_tgt)], "require_synced": True,
    }])
    check("require_synced_fails_on_zero_matches", not ver_nomatch["passed"], ver_nomatch)

    # Zero-change sync preserves target's live Mesh & Key pointers!
    nm_mesh_ptr, nm_key_ptr = nomatch_tgt.data.as_pointer(), nomatch_tgt.data.shape_keys.as_pointer()
    run_program(
        [{"kind": "shape_key_sync", "target": handle(src_a),
          "parameters": {"action": "LINK", "targets": [handle(nomatch_tgt)]}}],
        reads=[src_a], writes=[nomatch_tgt],
    )
    check("zero_change_sync_preserves_live_mesh_key",
          nomatch_tgt.data.as_pointer() == nm_mesh_ptr and nomatch_tgt.data.shape_keys.as_pointer() == nm_key_ptr)

    # Wrong-source-key driver fails require_synced=True!
    ws_src = make_box_mesh("WrongSrcA", (43, 0, 0))
    ws_tgt = make_box_mesh("WrongSrcB", (44, 0, 0))
    add_key(ws_src, "Smile", (0.0, 0.0, 0.2))
    add_key(ws_src, "Frown", (0.0, 0.0, -0.2))
    add_key(ws_tgt, "Smile", (0.0, 0.0, 0.2))
    sk.sync_shape_keys(ws_src, [ws_tgt], action="LINK", mapping={"Smile": "Frown"})
    window.view_layer.update()
    ver_wrong = run_verify([ws_src, ws_tgt], [{
        "kind": "shape_key_audit", "target": handle(ws_src),
        "compare_targets": [handle(ws_tgt)], "require_synced": True,
    }])
    check("require_synced_fails_on_wrong_source_key", not ver_wrong["passed"], ver_wrong)

    # Muted sync driver must FAIL require_synced
    ci_fc.mute = True
    window.view_layer.update()
    ver_muted = run_verify([ci_src, ci_tgt], [{
        "kind": "shape_key_audit", "target": handle(ci_src),
        "compare_targets": [handle(ci_tgt)], "require_synced": True,
    }])
    check("require_synced_fails_on_muted_driver", not ver_muted["passed"], ver_muted)
    ci_fc.mute = False

    # Keyed batch preserves unrelated unkeyed animated shape key & object location!
    kv_obj = make_box_mesh("KeptBatch", (45, 0, 0))
    kv_obj.location.z = 1.0
    kv_obj.keyframe_insert("location", frame=1)
    kv_a = add_key(kv_obj, "eyeBlinkLeft", (0.0, 0.0, 0.1))
    kv_b = add_key(kv_obj, "jawOpen", (0.0, 0.0, 0.1))
    kv_a.value = 0.0
    kv_b.value = 0.1
    kv_b.keyframe_insert("value", frame=1)
    # Artist makes unkeyed edits on jawOpen and location.z!
    kv_b.value = 0.77
    kv_obj.location.z = 5.5
    window.view_layer.update()
    run_program(
        [{"kind": "shape_key_batch", "target": handle(kv_obj),
          "parameters": {"mode": "SET_VALUES", "values": {"eyeBlinkLeft": 0.4}, "frame": 10}}],
        writes=[kv_obj],
    )
    check("keyed_batch_preserves_unrelated_unkeyed_edits",
          abs(kv_obj.data.shape_keys.key_blocks["jawOpen"].value - 0.77) < 1e-4
          and abs(kv_obj.location.z - 5.5) < 1e-4
          and abs(kv_obj.data.shape_keys.key_blocks["eyeBlinkLeft"].value - 0.4) < 1e-4,
          (kv_obj.data.shape_keys.key_blocks["jawOpen"].value, kv_obj.location.z))

    # SOLO empty refusal, ZERO clamped mirror, SET_VALUES category filter
    solo_refused = False
    try:
        sk.batch_shape_keys(kv_obj, "SOLO", categories=["BODY"])
    except ValueError:
        solo_refused = True
    check("solo_empty_selection_refused", solo_refused)
    kv_m = make_box_mesh("ZeroMirror", (48, 0, 0))
    add_key(kv_m, "jawOpen", (0.0, 0.0, 0.1))
    kv_obj.data.shape_keys.key_blocks["jawOpen"].slider_min = 0.2
    sk.batch_shape_keys(kv_obj, "ZERO", names=["jawOpen"], sync_targets=[kv_m])
    check("zero_mirrors_rna_clamped_value", abs(kv_m.data.shape_keys.key_blocks["jawOpen"].value - 0.2) < 1e-5)
    kv_obj.data.shape_keys.key_blocks["jawOpen"].slider_min = 0.0
    add_key(kv_obj, "breast_up", (0.0, 0.0, 0.1)).value = 0.0
    sk.batch_shape_keys(kv_obj, "SET_VALUES", values={"jawOpen": 0.5, "breast_up": 0.6}, categories=["BODY"])
    check("set_values_honors_category_filter",
          abs(kv_obj.data.shape_keys.key_blocks["breast_up"].value - 0.6) < 1e-5
          and abs(kv_obj.data.shape_keys.key_blocks["jawOpen"].value - 0.2) < 1e-5)

    # Preset security: // relative path, non-.json rejection, symlink rejection, driven mute preservation, check_existing
    check("preset_save_operator_has_check_existing",
          "check_existing" in bpy.ops.angelo.shape_key_preset_save.get_rna_type().properties)
    # Driven key mute preservation on preset apply
    ci_tgt.data.shape_keys.key_blocks["Smile"].mute = False
    sk.apply_preset_dict(ci_tgt, {"schema": ska.PRESET_SCHEMA, "name": "m",
                                  "values": {"Smile": 0.5}, "mutes": {"Smile": True}}, apply_mutes=True)
    check("preset_apply_does_not_mute_driven_key", ci_tgt.data.shape_keys.key_blocks["Smile"].mute is False)
    # Non-.json rejected, symlink rejected on save & load, // relative path works after saving blend
    bad_ext = False
    try:
        sk.save_preset_file(kv_obj, str(OUT / "bad.txt"))
    except ValueError:
        bad_ext = True
    check("preset_save_rejects_non_json", bad_ext)
    real_json = OUT / "real_target.json"
    real_json.write_text(ska.serialize_preset("Orig", {"jawOpen": 0.1}), encoding="utf-8")
    sym_json = OUT / "sym_preset.json"
    if sym_json.exists() or sym_json.is_symlink():
        sym_json.unlink()
    try:
        sym_json.symlink_to(real_json)
    except OSError as error:
        report.setdefault("skipped", {})["preset_symlink_blocked_save_and_load"] = str(error)
    else:
        sym_save_blocked = sym_load_blocked = False
        try:
            sk.save_preset_file(kv_obj, str(sym_json))
        except ValueError:
            sym_save_blocked = True
        try:
            sk.load_preset_file(kv_obj, str(sym_json))
        except ValueError:
            sym_load_blocked = True
        check("preset_symlink_blocked_save_and_load", sym_save_blocked and sym_load_blocked)
    blend_path = OUT / "preset_rel_test.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    rel_res = sk.save_preset_file(kv_obj, "//rel_preset.json", name="RelTest")
    check("preset_blend_relative_path_resolved",
          Path(rel_res["filepath"]).resolve() == (OUT / "rel_preset.json").resolve()
          and (OUT / "rel_preset.json").is_file(), rel_res)
    load_rel = sk.load_preset_file(kv_obj, "//rel_preset.json")
    check("preset_blend_relative_load_ok", load_rel["name"] == "RelTest")
    big_preset = OUT / "oversized_preset.json"
    big_preset.write_bytes(b" " * (ska.MAX_PRESET_BYTES + 16))
    big_blocked = False
    try:
        sk.load_preset_file(kv_obj, str(big_preset))
    except ValueError:
        big_blocked = True
    check("preset_oversized_file_rejected", big_blocked)
    big_preset.unlink(missing_ok=True)

    # Live operator rollback: sync with valid first target + invalid shared-source second target cancels cleanly!
    rb_src = make_box_mesh("RbSrc", (51, 0, 0))
    rb_t1 = make_box_mesh("RbT1", (54, 0, 0))
    add_key(rb_src, "breast_up", (0.0, 0.0, 0.3))
    add_key(rb_t1, "breast_up", (0.0, 0.0, 0.3))
    rb_bad = bpy.data.objects.new("RbSharesSrc", rb_src.data)
    window.scene.collection.objects.link(rb_bad)
    op_cancelled = False
    with bpy.context.temp_override(scene=window.scene, view_layer=window.view_layer,
                                   active_object=rb_src, object=rb_src, selected_objects=[rb_src, rb_t1, rb_bad]):
        try:
            op_ret = bpy.ops.angelo.shape_key_sync(action="LINK")
            op_cancelled = (op_ret == {"CANCELLED"})
        except RuntimeError:
            op_cancelled = True
    check("live_operator_sync_cancels_without_partial_writes",
          op_cancelled and len(sk.value_driver_map(rb_t1.data.shape_keys)) == 0)


def run_active_shape_key_commit_suite():
    """Active shape key commit fidelity, rollback and Undo across all shape-key-producing kernels (Q3-3)."""
    from unittest.mock import patch
    from angelo_agent import live_checks

    global window

    def active_pair(obj):
        return (obj.active_shape_key_index, obj.active_shape_key.name if obj.active_shape_key is not None else None)

    def refresh():
        global window
        queries.invalidate()
        window = bpy.context.window_manager.windows[0]
        return window

    def stage_and_commit(operations, *, writes=(), reads=(), target_names=()):
        win = bpy.context.window_manager.windows[0]
        args = validate_call("angelo_scene_program", {
            "mode": "APPLY",
            "read_set": [{"handle": handle(o), "revision": queries.object_revision(win, o)} for o in reads],
            "write_set": [{"handle": handle(o), "revision": queries.object_revision(win, o)} for o in writes],
            "operations": operations,
            "expected_checks": [],
        })
        job = native.begin(win, "angelo_scene_program", args)
        staged = settle(job)
        assert staged.get("ready_to_commit"), f"Program failed to stage: {staged}"
        staged_active = {}
        with native.job_context(job.id) as stage:
            for name in target_names:
                sobj = next(obj for h, obj in stage.objects.items() if stage.originals[h].name == name)
                staged_active[name] = active_pair(sobj)
        bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
        assert job.result and job.result.get("success"), f"Commit failed: {job.result}"
        refresh()
        return staged_active, job.result

    # 1. Repro case (b9b258762b29 'shape_keys'): shape_key_add + shape_key_value on mesh with NO initial keys
    repro = make_box_mesh("ActiveKeyRepro", (60, 0, 0))
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_repro_baseline")
    staged_repro, _ = stage_and_commit(
        [{"kind": "shape_key_add", "target": handle(repro), "parameters": {"name": "Commit smile", "value": 0.2}},
         {"kind": "shape_key_value", "target": handle(repro), "parameters": {"name": "Commit smile", "value": 0.5}}],
        writes=[repro], target_names=("ActiveKeyRepro",),
    )
    live_repro = window.scene.objects["ActiveKeyRepro"]
    check("shape_key_add_commits_basis_active_not_none",
          staged_repro["ActiveKeyRepro"] == (0, "Basis")
          and active_pair(live_repro) == (0, "Basis")
          and abs(live_repro.data.shape_keys.key_blocks["Commit smile"].value - 0.5) < 1e-6,
          {"staged": staged_repro["ActiveKeyRepro"], "live": active_pair(live_repro)})
    bpy.ops.ed.undo()
    refresh()
    repro_undone = window.scene.objects["ActiveKeyRepro"]
    check("shape_key_add_undo_removes_keys_and_active",
          repro_undone.data.shape_keys is None and repro_undone.active_shape_key is None,
          {"keys": repro_undone.data.shape_keys, "active": active_pair(repro_undone)})
    bpy.ops.ed.redo()
    refresh()
    repro_redone = window.scene.objects["ActiveKeyRepro"]
    check("shape_key_add_redo_restores_basis_active",
          active_pair(repro_redone) == (0, "Basis")
          and abs(repro_redone.data.shape_keys.key_blocks["Commit smile"].value - 0.5) < 1e-6,
          {"redone": active_pair(repro_redone)})

    # 2. Held-out: Blink on fresh mesh + commit rollback sees Basis active live and restores exact ob->shapenr == 0
    blink_obj = make_box_mesh("ActiveKeyBlink", (63, 0, 0))
    window.view_layer.update()
    refresh()
    rb_args = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [],
        "write_set": [{"handle": handle(blink_obj), "revision": queries.object_revision(window, blink_obj)}],
        "operations": [{"kind": "shape_key_add", "target": handle(blink_obj), "parameters": {"name": "Blink", "value": 0.4}}],
        "expected_checks": [],
    })
    rb_job = native.begin(window, "angelo_scene_program", rb_args)
    assert settle(rb_job).get("ready_to_commit")
    blink_fault_seen = []

    def blink_fault(*_args, **_kwargs):
        blink_fault_seen.append(active_pair(window.scene.objects["ActiveKeyBlink"]))
        raise RuntimeError("injected live check fault")

    with patch.object(live_checks, "verify_live", side_effect=blink_fault):
        rb_res = native.commit_job(rb_job.id, window)
    check("shape_key_add_commit_rollback_restores_shapenr_zero",
          blink_fault_seen == [(0, "Basis")]
          and not rb_res.get("success") and rb_res.get("rollback_verified") is True
          and not rb_res.get("partial_changes_possible")
          and blink_obj.data.shape_keys is None and blink_obj.active_shape_key is None,
          {"seen": blink_fault_seen, "res": rb_res})
    bpy.ops.ed.undo_push(message="active_key_blink_baseline")
    stage_and_commit(
        [{"kind": "shape_key_add", "target": handle(blink_obj), "parameters": {"name": "Blink", "value": 0.4}}],
        writes=[blink_obj], target_names=("ActiveKeyBlink",),
    )
    live_blink = window.scene.objects["ActiveKeyBlink"]
    check("shape_key_add_blink_sets_basis_active",
          [b.name for b in live_blink.data.shape_keys.key_blocks] == ["Basis", "Blink"]
          and active_pair(live_blink) == (0, "Basis"),
          {"live": active_pair(live_blink)})
    bpy.ops.ed.undo()
    refresh()
    undone_blink = window.scene.objects["ActiveKeyBlink"]
    check("shape_key_add_blink_undo_clears_keys",
          undone_blink.data.shape_keys is None and undone_blink.active_shape_key is None)

    # 3. Held-out: Basis + Smile + Frown with Smile active -> active key changes/shifts + Undo restores Smile
    tri = make_box_mesh("ActiveKeyTri", (66, 0, 0))
    add_key(tri, "EmptyBefore", None)
    add_key(tri, "Smile", (0.0, 0.0, 0.3))
    add_key(tri, "Frown", (0.0, 0.0, -0.3))
    tri.active_shape_key_index = tri.data.shape_keys.key_blocks.find("Smile")  # index 2
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_tri_cleanup_baseline")
    staged_tri, _ = stage_and_commit(
        [{"kind": "shape_key_cleanup", "target": handle(tri), "parameters": {"remove_empty": True}}],
        writes=[tri], target_names=("ActiveKeyTri",),
    )
    live_tri = window.scene.objects["ActiveKeyTri"]
    check("cleanup_shifts_active_smile_index_and_matches_stage",
          staged_tri["ActiveKeyTri"] == (1, "Smile") and active_pair(live_tri) == (1, "Smile"),
          {"staged": staged_tri["ActiveKeyTri"], "live": active_pair(live_tri)})
    bpy.ops.ed.undo()
    refresh()
    tri = window.scene.objects["ActiveKeyTri"]
    check("cleanup_undo_restores_smile_at_prior_index",
          active_pair(tri) == (2, "Smile") and "EmptyBefore" in tri.data.shape_keys.key_blocks,
          {"undone": active_pair(tri)})

    # 3b. Held-out: operator_run(object.shape_key_add) on mesh with Smile active -> activates new key; Undo -> Smile
    tri = window.scene.objects["ActiveKeyTri"]
    bpy.ops.ed.undo_push(message="active_key_tri_op_add_baseline")
    staged_tri_op, _ = stage_and_commit(
        [{"kind": "operator_run", "target": handle(tri), "parameters": {"operator": "object.shape_key_add"}}],
        writes=[tri], target_names=("ActiveKeyTri",),
    )
    live_tri = window.scene.objects["ActiveKeyTri"]
    check("operator_run_on_existing_keys_changes_active_key_and_matches_stage",
          staged_tri_op["ActiveKeyTri"][0] == 4
          and active_pair(live_tri) == staged_tri_op["ActiveKeyTri"],
          {"staged": staged_tri_op["ActiveKeyTri"], "live": active_pair(live_tri)})
    bpy.ops.ed.undo()
    refresh()
    tri = window.scene.objects["ActiveKeyTri"]
    check("operator_run_on_existing_keys_undo_restores_smile",
          active_pair(tri) == (2, "Smile"),
          {"undone": active_pair(tri)})

    # 3c. Held-out: shape_key_batch(SORT_BY_CATEGORY) reorders keys while keeping Smile active; Undo restores order & index
    sort_u = make_box_mesh("ActiveKeySortUndo", (67.5, 0, 0))
    add_key(sort_u, "Smile", (0.0, 0.0, 0.25))
    add_key(sort_u, "Frown", (0.0, 0.0, -0.25))
    add_key(sort_u, "jawOpen", (0.0, 0.0, 0.15))
    sort_u.active_shape_key_index = sort_u.data.shape_keys.key_blocks.find("Smile")  # index 1
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_sort_undo_baseline")
    staged_su, _ = stage_and_commit(
        [{"kind": "shape_key_batch", "target": handle(sort_u), "parameters": {"mode": "SORT_BY_CATEGORY"}}],
        writes=[sort_u], target_names=("ActiveKeySortUndo",),
    )
    live_su = window.scene.objects["ActiveKeySortUndo"]
    check("sort_reorders_and_keeps_active_smile_matching_stage",
          [b.name for b in live_su.data.shape_keys.key_blocks] == ["Basis", "jawOpen", "Smile", "Frown"]
          and staged_su["ActiveKeySortUndo"] == (2, "Smile")
          and active_pair(live_su) == (2, "Smile"),
          {"staged": staged_su["ActiveKeySortUndo"], "live": active_pair(live_su)})
    bpy.ops.ed.undo()
    refresh()
    undone_su = window.scene.objects["ActiveKeySortUndo"]
    check("sort_undo_restores_smile_at_index_one",
          [b.name for b in undone_su.data.shape_keys.key_blocks] == ["Basis", "Smile", "Frown", "jawOpen"]
          and active_pair(undone_su) == (1, "Smile"),
          {"undone": active_pair(undone_su)})

    # 3d. Held-out: shape_key_cleanup deleting the active key itself -> switches active key; Undo restores it
    del_act = make_box_mesh("ActiveKeyDeleted", (69, 0, 0))
    add_key(del_act, "Smile", (0.0, 0.0, 0.25))
    add_key(del_act, "Frown", (0.0, 0.0, -0.25))
    add_key(del_act, "EmptyActive", None)
    del_act.active_shape_key_index = del_act.data.shape_keys.key_blocks.find("EmptyActive")  # index 3
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_deleted_baseline")
    staged_del, _ = stage_and_commit(
        [{"kind": "shape_key_cleanup", "target": handle(del_act), "parameters": {"remove_empty": True}}],
        writes=[del_act], target_names=("ActiveKeyDeleted",),
    )
    live_del = window.scene.objects["ActiveKeyDeleted"]
    check("cleanup_deleted_active_key_matches_stage_index_and_name",
          staged_del["ActiveKeyDeleted"] == (2, "Frown") and active_pair(live_del) == (2, "Frown"),
          {"staged": staged_del["ActiveKeyDeleted"], "live": active_pair(live_del)})
    bpy.ops.ed.undo()
    refresh()
    undone_del = window.scene.objects["ActiveKeyDeleted"]
    check("cleanup_deleted_active_key_undo_restores_original_active",
          active_pair(undone_del) == (3, "EmptyActive"),
          {"undone": active_pair(undone_del)})

    # 4. Held-out: single operator_run(object.shape_key_add) on fresh mesh (0 == 0 ambiguity!)
    op_single = make_box_mesh("ActiveKeyOpSingle", (72, 0, 0))
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_op_single_baseline")
    staged_op1, _ = stage_and_commit(
        [{"kind": "operator_run", "target": handle(op_single), "parameters": {"operator": "object.shape_key_add"}}],
        writes=[op_single], target_names=("ActiveKeyOpSingle",),
    )
    live_op1 = window.scene.objects["ActiveKeyOpSingle"]
    check("operator_run_single_shape_key_add_sets_basis_active",
          staged_op1["ActiveKeyOpSingle"] == (0, "Basis") and active_pair(live_op1) == (0, "Basis"),
          {"staged": staged_op1["ActiveKeyOpSingle"], "live": active_pair(live_op1)})
    bpy.ops.ed.undo()
    refresh()
    undone_op1 = window.scene.objects["ActiveKeyOpSingle"]
    check("operator_run_single_shape_key_add_undo_clears_keys",
          undone_op1.data.shape_keys is None and undone_op1.active_shape_key is None)

    # 4a. Linked duplicate created before shape keys (shares Basis + nonempty Smile, shapenr == 0 / no active key):
    # - No-op shape_key_cleanup MUST preserve empty selection (active_shape_key is None), keep shared data,
    #   and omit the duplicate from modified objects.
    # - operator_run(object.shape_key_add) rollback isolates the old 0-vs--1 journal bug: fault hook MUST observe
    #   the new nonzero active key live, then rollback MUST verify cleanly and restore empty selection (shapenr == 0).
    # - property_set(active_shape_key_index=1) rollback exercises _transfer_settings' journal on the same fixture.
    ld_orig = make_box_mesh("ActiveKeyLinkedOrig", (73.5, 0, 0))
    ld_dup = bpy.data.objects.new("ActiveKeyLinkedDup", ld_orig.data)
    ld_dup.location = (74.5, 0, 0)
    window.scene.collection.objects.link(ld_dup)
    add_key(ld_orig, "Smile", (0.0, 0.0, 0.35))
    window.view_layer.update()
    check("linked_duplicate_starts_with_shared_keys_and_empty_selection",
          ld_orig.data == ld_dup.data
          and active_pair(ld_orig) == (0, "Basis")
          and active_pair(ld_dup) == (0, None),
          {"orig": active_pair(ld_orig), "dup": active_pair(ld_dup)})

    # 4a-i. No-op shape_key_cleanup on linked duplicate preserves empty selection & reports no modification.
    staged_noop, noop_res = stage_and_commit(
        [{"kind": "shape_key_cleanup", "target": handle(ld_dup),
          "parameters": {"remove_empty": True, "remove_duplicates": True}}],
        writes=[ld_dup], target_names=("ActiveKeyLinkedDup",),
    )
    ld_orig = window.scene.objects["ActiveKeyLinkedOrig"]
    ld_dup = window.scene.objects["ActiveKeyLinkedDup"]
    modified_names = [row.get("name") for row in noop_res.get("changes", {}).get("modified", [])]
    check("linked_duplicate_noop_cleanup_preserves_empty_selection_and_unmodified",
          staged_noop["ActiveKeyLinkedDup"] == (0, None)
          and active_pair(ld_dup) == (0, None)
          and ld_dup.data == ld_orig.data
          and "ActiveKeyLinkedDup" not in modified_names,
          {"staged": staged_noop["ActiveKeyLinkedDup"], "live": active_pair(ld_dup),
           "shared": ld_dup.data == ld_orig.data, "modified": modified_names})

    # 4a-ii. operator_run(object.shape_key_add) rollback on linked duplicate (adds nonzero index 2 -> journals -1).
    refresh()
    ld_orig = window.scene.objects["ActiveKeyLinkedOrig"]
    ld_dup = window.scene.objects["ActiveKeyLinkedDup"]
    op_rb_args = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [],
        "write_set": [{"handle": handle(ld_dup), "revision": queries.object_revision(window, ld_dup)}],
        "operations": [{"kind": "operator_run", "target": handle(ld_dup),
                        "parameters": {"operator": "object.shape_key_add"}}],
        "expected_checks": [],
    })
    op_rb_job = native.begin(window, "angelo_scene_program", op_rb_args)
    assert settle(op_rb_job).get("ready_to_commit")
    op_fault_seen = []

    def op_rb_fault(*_args, **_kwargs):
        op_fault_seen.append(active_pair(window.scene.objects["ActiveKeyLinkedDup"]))
        raise RuntimeError("injected linked-dup operator rollback fault")

    with patch.object(live_checks, "verify_live", side_effect=op_rb_fault):
        op_rb_res = native.commit_job(op_rb_job.id, window)
    check("linked_duplicate_operator_run_rollback_restores_empty_selection",
          len(op_fault_seen) == 1 and op_fault_seen[0][0] == 2 and op_fault_seen[0][1] is not None
          and not op_rb_res.get("success") and op_rb_res.get("rollback_verified") is True
          and not op_rb_res.get("partial_changes_possible")
          and active_pair(ld_dup) == (0, None) and ld_dup.data == ld_orig.data,
          {"seen": op_fault_seen, "live": active_pair(ld_dup), "shared": ld_dup.data == ld_orig.data, "res": op_rb_res})

    # 4a-iii. property_set(active_shape_key_index=1) rollback on the same linked duplicate (exercises _transfer_settings).
    refresh()
    ld_dup = window.scene.objects["ActiveKeyLinkedDup"]
    prop_rb_args = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [],
        "write_set": [{"handle": handle(ld_dup), "revision": queries.object_revision(window, ld_dup)}],
        "operations": [{"kind": "property_set", "target": handle(ld_dup),
                        "parameters": {"values": {"active_shape_key_index": 1}}}],
        "expected_checks": [],
    })
    prop_rb_job = native.begin(window, "angelo_scene_program", prop_rb_args)
    assert settle(prop_rb_job).get("ready_to_commit")
    prop_fault_seen = []

    def prop_rb_fault(*_args, **_kwargs):
        prop_fault_seen.append(active_pair(window.scene.objects["ActiveKeyLinkedDup"]))
        raise RuntimeError("injected linked-dup property_set rollback fault")

    with patch.object(live_checks, "verify_live", side_effect=prop_rb_fault):
        prop_rb_res = commit_fixture_job(prop_rb_job)
    refresh()
    ld_orig = window.scene.objects["ActiveKeyLinkedOrig"]
    ld_dup = window.scene.objects["ActiveKeyLinkedDup"]
    check("linked_duplicate_property_set_rollback_restores_empty_selection",
          prop_fault_seen == [(1, "Smile")]
          and not prop_rb_res.get("success") and prop_rb_res.get("rollback_verified") is True
          and not prop_rb_res.get("partial_changes_possible")
          and active_pair(ld_dup) == (0, None),
          {"seen": prop_fault_seen, "live": active_pair(ld_dup), "res": prop_rb_res})

    # 4a-iv. Mutating shape_key_cleanup on a linked duplicate with empty selection also preserves empty selection.
    add_key(ld_orig, "EmptyDup", None)
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_linked_dup_mutating_cleanup")
    staged_mut_ld, _ = stage_and_commit(
        [{"kind": "shape_key_cleanup", "target": handle(ld_dup), "parameters": {"remove_empty": True}}],
        writes=[ld_dup], target_names=("ActiveKeyLinkedDup",),
    )
    ld_dup = window.scene.objects["ActiveKeyLinkedDup"]
    check("linked_duplicate_mutating_cleanup_preserves_empty_selection",
          staged_mut_ld["ActiveKeyLinkedDup"] == (0, None)
          and active_pair(ld_dup) == (0, None)
          and "EmptyDup" not in ld_dup.data.shape_keys.key_blocks,
          {"staged": staged_mut_ld["ActiveKeyLinkedDup"], "live": active_pair(ld_dup)})
    bpy.ops.ed.undo()
    refresh()
    check("linked_duplicate_mutating_cleanup_undo_preserves_empty_selection",
          active_pair(window.scene.objects["ActiveKeyLinkedDup"]) == (0, None)
          and "EmptyDup" in window.scene.objects["ActiveKeyLinkedDup"].data.shape_keys.key_blocks)

    # 4b. Held-out: mixed operator_run (mesh.subdivide) + shape_key_add in one program (tests non-elif path)
    mixed = make_box_mesh("ActiveKeyMixed", (75, 0, 0))
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_mixed_baseline")
    staged_mix, _ = stage_and_commit(
        [{"kind": "operator_run", "target": handle(mixed), "parameters": {"operator": "mesh.subdivide"}},
         {"kind": "shape_key_add", "target": handle(mixed), "parameters": {"name": "SubdivSmile", "value": 0.5}}],
        writes=[mixed], target_names=("ActiveKeyMixed",),
    )
    live_mix = window.scene.objects["ActiveKeyMixed"]
    check("mixed_operator_run_and_shape_key_add_sets_basis_active",
          len(live_mix.data.vertices) == 26
          and staged_mix["ActiveKeyMixed"] == (0, "Basis")
          and active_pair(live_mix) == (0, "Basis"),
          {"verts": len(live_mix.data.vertices), "staged": staged_mix["ActiveKeyMixed"], "live": active_pair(live_mix)})
    bpy.ops.ed.undo()
    refresh()
    undone_mix = window.scene.objects["ActiveKeyMixed"]
    check("mixed_operator_run_and_shape_key_add_undo_clears_keys",
          len(undone_mix.data.vertices) == 8
          and undone_mix.data.shape_keys is None and undone_mix.active_shape_key is None)

    # 5. Held-out: multi-object commit + shared-mesh isolation preserves active keys on written objects only
    shared_a = make_box_mesh("ActiveKeySharedA", (78, 0, 0))
    shared_b = bpy.data.objects.new("ActiveKeySharedB", shared_a.data)
    shared_b.location = (81, 0, 0)
    window.scene.collection.objects.link(shared_b)
    multi_c = make_box_mesh("ActiveKeyMultiC", (84, 0, 0))
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_multi_shared_baseline")
    staged_multi, _ = stage_and_commit(
        [{"kind": "shape_key_add", "target": handle(shared_a), "parameters": {"name": "SmileA", "value": 0.3}},
         {"kind": "shape_key_add", "target": handle(multi_c), "parameters": {"name": "SmileC", "value": 0.6}}],
        writes=[shared_a, multi_c], target_names=("ActiveKeySharedA", "ActiveKeyMultiC"),
    )
    live_a = window.scene.objects["ActiveKeySharedA"]
    live_b = window.scene.objects["ActiveKeySharedB"]
    live_c = window.scene.objects["ActiveKeyMultiC"]
    check("multi_object_and_shared_mesh_active_shape_keys",
          active_pair(live_a) == (0, "Basis") and active_pair(live_c) == (0, "Basis")
          and live_b.data.shape_keys is None and live_b.active_shape_key is None
          and live_a.data != live_b.data,
          {"a": active_pair(live_a), "b_keys": live_b.data.shape_keys, "c": active_pair(live_c)})
    bpy.ops.ed.undo()
    refresh()
    check("multi_object_and_shared_mesh_undo_restores_sharing",
          window.scene.objects["ActiveKeySharedA"].data == window.scene.objects["ActiveKeySharedB"].data
          and window.scene.objects["ActiveKeySharedA"].data.shape_keys is None
          and window.scene.objects["ActiveKeyMultiC"].data.shape_keys is None)

    # 6. Held-out: shape_key_sync on target with Smile active preserves active key across commit & Undo
    sync_src = make_box_mesh("ActiveKeySyncSrc", (87, 0, 0))
    sync_tgt = make_box_mesh("ActiveKeySyncTgt", (90, 0, 0))
    add_key(sync_src, "Smile", (0.0, 0.0, 0.3)).value = 0.8
    add_key(sync_tgt, "Smile", (0.0, 0.0, 0.3)).value = 0.1
    add_key(sync_tgt, "Frown", (0.0, 0.0, -0.3)).value = 0.0
    sync_tgt.active_shape_key_index = sync_tgt.data.shape_keys.key_blocks.find("Smile")
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="active_key_sync_baseline")
    staged_sync, _ = stage_and_commit(
        [{"kind": "shape_key_sync", "target": handle(sync_src),
          "parameters": {"action": "COPY_VALUES", "targets": [handle(sync_tgt)]}}],
        reads=[sync_src], writes=[sync_tgt], target_names=("ActiveKeySyncTgt",),
    )
    live_sync = window.scene.objects["ActiveKeySyncTgt"]
    check("shape_key_sync_preserves_active_shape_key",
          staged_sync["ActiveKeySyncTgt"] == (1, "Smile")
          and active_pair(live_sync) == (1, "Smile")
          and abs(live_sync.data.shape_keys.key_blocks["Smile"].value - 0.8) < 1e-5,
          {"staged": staged_sync["ActiveKeySyncTgt"], "live": active_pair(live_sync)})
    bpy.ops.ed.undo()
    refresh()
    undone_sync = window.scene.objects["ActiveKeySyncTgt"]
    check("shape_key_sync_undo_restores_value_and_active",
          active_pair(undone_sync) == (1, "Smile")
          and abs(undone_sync.data.shape_keys.key_blocks["Smile"].value - 0.1) < 1e-5)


def run_confined_preset_load_checks():
    """Verify an approved confined script can load & save shape-key presets on Windows & POSIX without ctypes."""
    import gc
    from unittest.mock import patch
    import _bpy
    from angelo_agent import (
        script_confinement, script_confinement_blender, session_journal, shared_replace, ui, win32_replace,
    )
    from confinement_attacks_admit import admit, clear_chat_roots, publish_chat_roots

    if not script_confinement.installed():
        script_confinement_blender.install_app(bpy)
    check("confinement_installed_for_preset_load", script_confinement.installed() and script_confinement.native())

    conf_obj = make_box_mesh("ConfinedPresetMesh", (60, 0, 0))
    add_key(conf_obj, "eyeBlinkLeft", (0.0, 0.0, -0.25))
    add_key(conf_obj, "jawOpen", (0.0, 0.0, -0.35))
    window.view_layer.update()

    allowed_preset = OUT / "confined_allowed_preset.json"
    allowed_preset.write_text(
        ska.serialize_preset("ConfinedHappy", {"eyeBlinkLeft": 0.65, "jawOpen": 0.4}, {"jawOpen": True}),
        encoding="utf-8",
    )
    private_dir = Path(ui.state_directory())
    private_dir.mkdir(parents=True, exist_ok=True)
    private_preset = private_dir / "confined_private_preset.json"
    private_preset.write_text(
        ska.serialize_preset("PrivateSecret", {"eyeBlinkLeft": 0.95, "jawOpen": 0.9}, {"jawOpen": False}),
        encoding="utf-8",
    )
    chat_parent = private_dir / "confined_chats"
    chat_id = "25252525-5b2d-4e6f-8a9b-1c2d3e4f5a6b"
    chat_workspace = chat_parent / chat_id
    chat_workspace.mkdir(parents=True, exist_ok=True)
    script_confinement.open_chat_workspaces(chat_parent)
    publish_chat_roots(chat_id, chat_workspace)

    guard = _bpy._angelo_guard
    check("guard_exposes_open_shared_read", hasattr(guard, "open_shared_read"))
    check("guard_exposes_replace_shared", hasattr(guard, "replace_shared"))

    def _run_confined(source, call_id, extra, *, finish=dict):
        scoped_id = f"{chat_id}/{call_id}"
        ns = {"__name__": "__angelo_script__", "bpy": bpy, "os": os, **extra}
        admit(scoped_id, source)
        return script_confinement.run_confined(source, ns, None, scoped_id, finish=finish)

    out = {}
    script = (
        "with bpy.context.temp_override(scene=WIN.scene, view_layer=WIN.view_layer,\n"
        "                               active_object=OBJ, object=OBJ, selected_objects=[OBJ]):\n"
        "    out['allowed_ret'] = sorted(bpy.ops.angelo.shape_key_preset_load(filepath=ALLOWED, apply_mutes=True))\n"
        "    kb = OBJ.data.shape_keys.key_blocks\n"
        "    out['after_allowed'] = [float(kb['eyeBlinkLeft'].value), float(kb['jawOpen'].value), bool(kb['jawOpen'].mute)]\n"
        "    try:\n"
        "        out['private_ret'] = sorted(bpy.ops.angelo.shape_key_preset_load(filepath=PRIVATE, apply_mutes=True))\n"
        "    except ScriptConfined as err:\n"
        "        out['private_reason'] = err.reason\n"
        "    out['after_private'] = [float(kb['eyeBlinkLeft'].value), float(kb['jawOpen'].value), bool(kb['jawOpen'].mute)]\n"
    )
    _run_confined(script, "w25_confined_preset_load", {
        "WIN": window, "OBJ": conf_obj, "ALLOWED": str(allowed_preset), "PRIVATE": str(private_preset),
        "ScriptConfined": script_confinement.ScriptConfined, "out": out,
    })
    check("confined_script_preset_load_allowed_succeeds",
          out.get("allowed_ret") == ["FINISHED"]
          and abs(out.get("after_allowed", [0, 0, False])[0] - 0.65) < 1e-4
          and abs(out.get("after_allowed", [0, 0, False])[1] - 0.4) < 1e-4
          and out.get("after_allowed", [0, 0, False])[2] is True,
          out)
    check("confined_script_preset_load_private_refused",
          (out.get("private_reason") == script_confinement.PRIVATE or out.get("private_ret") == ["CANCELLED"])
          and out.get("private_ret") != ["FINISHED"]
          and abs(out.get("after_private", [0, 0, False])[0] - 0.65) < 1e-4,
          out)

    native_out = {}
    native_script = (
        "fd = open_shared_read(ALLOWED)\n"
        "with open(fd, 'rb') as h:\n"
        "    native_out['allowed_text'] = h.read().decode('utf-8')\n"
        "try:\n"
        "    bad_fd = open_shared_read(PRIVATE)\n"
        "    os.close(bad_fd)\n"
        "    native_out['private_reason'] = 'ALLOWED'\n"
        "except ScriptConfined as err:\n"
        "    native_out['private_reason'] = err.reason\n"
    )
    _run_confined(native_script, "w25_confined_native_open_shared", {
        "open_shared_read": guard.open_shared_read, "ScriptConfined": script_confinement.ScriptConfined,
        "ALLOWED": str(allowed_preset), "PRIVATE": str(private_preset), "native_out": native_out,
    })
    check("confined_native_open_shared_read_admission",
          native_out.get("allowed_text") == allowed_preset.read_bytes().decode("utf-8")
          and native_out.get("private_reason") == script_confinement.PRIVATE,
          {"allowed_len": len(native_out.get("allowed_text", "")), "private_reason": native_out.get("private_reason")})

    # Verify the Windows shared_replace dispatch path under live confinement (ctypes sealed) on every OS,
    # with both Python fallbacks patched to fail so native C++ dispatch is proved.
    kb = conf_obj.data.shape_keys.key_blocks
    kb["eyeBlinkLeft"].value, kb["jawOpen"].value, kb["jawOpen"].mute = 0.0, 0.0, False
    win_out = {}
    with patch.object(shared_replace, "_WINDOWS", True), \
            patch.object(session_journal, "open_shared",
                         side_effect=AssertionError("fallback open_shared must not run")):
        _run_confined(script, "w25_confined_preset_load_win_route", {
            "WIN": window, "OBJ": conf_obj, "ALLOWED": str(allowed_preset), "PRIVATE": str(private_preset),
            "ScriptConfined": script_confinement.ScriptConfined, "out": win_out,
        })
    check("confined_script_preset_load_windows_native_route",
          win_out.get("allowed_ret") == ["FINISHED"]
          and abs(win_out.get("after_allowed", [0, 0, False])[0] - 0.65) < 1e-4
          and (win_out.get("private_reason") == script_confinement.PRIVATE or win_out.get("private_ret") == ["CANCELLED"])
          and win_out.get("private_ret") != ["FINISHED"],
          win_out)

    # Verify an admitted confined script can save a preset inside its chat workspace (and cannot save to private),
    # both natively and through the Windows native replace_shared dispatch (with win32_replace fallback disabled).
    kb["eyeBlinkLeft"].value, kb["jawOpen"].value, kb["jawOpen"].mute = 0.72, 0.31, True
    saved_preset = chat_workspace / "confined_saved_preset.json"
    saved_win_preset = chat_workspace / "confined_saved_win_preset.json"
    private_save = private_dir / "confined_private_save.json"
    direct_src = chat_workspace / "direct_replace_src.tmp"
    direct_src.write_text('{"src": true}', encoding="utf-8")
    for p in (saved_preset, saved_win_preset, private_save):
        p.unlink(missing_ok=True)

    save_script = (
        "with bpy.context.temp_override(scene=WIN.scene, view_layer=WIN.view_layer,\n"
        "                               active_object=OBJ, object=OBJ, selected_objects=[OBJ]):\n"
        "    out['save_ret'] = sorted(bpy.ops.angelo.shape_key_preset_save(\n"
        "        filepath=SAVE_PATH, preset_name=PRESET_NAME))\n"
        "    try:\n"
        "        out['private_save_ret'] = sorted(bpy.ops.angelo.shape_key_preset_save(\n"
        "            filepath=PRIVATE_SAVE, preset_name='BlockedPrivate'))\n"
        "    except ScriptConfined as err:\n"
        "        out['private_save_reason'] = err.reason\n"
        "try:\n"
        "    replace_shared(DIRECT_SRC, PRIVATE_SAVE)\n"
        "    out['native_replace_private_dst'] = 'ALLOWED'\n"
        "except ScriptConfined as err:\n"
        "    out['native_replace_private_dst'] = err.reason\n"
        "try:\n"
        "    replace_shared(PRIVATE_SRC, SAVE_PATH)\n"
        "    out['native_replace_private_src'] = 'ALLOWED'\n"
        "except ScriptConfined as err:\n"
        "    out['native_replace_private_src'] = err.reason\n"
    )
    save_out = {}
    _run_confined(save_script, "w25_confined_preset_save", {
        "WIN": window, "OBJ": conf_obj, "SAVE_PATH": str(saved_preset), "PRESET_NAME": "ConfinedSaved",
        "PRIVATE_SAVE": str(private_save), "PRIVATE_SRC": str(private_preset), "DIRECT_SRC": str(direct_src),
        "replace_shared": guard.replace_shared, "ScriptConfined": script_confinement.ScriptConfined, "out": save_out,
    })
    parsed_saved = ska.parse_preset(saved_preset.read_bytes()) if saved_preset.is_file() else {}
    check("confined_script_preset_save_workspace_succeeds",
          save_out.get("save_ret") == ["FINISHED"]
          and parsed_saved.get("name") == "ConfinedSaved"
          and abs(parsed_saved.get("values", {}).get("eyeBlinkLeft", 0.0) - 0.72) < 1e-4
          and abs(parsed_saved.get("values", {}).get("jawOpen", 0.0) - 0.31) < 1e-4
          and parsed_saved.get("mutes", {}).get("jawOpen") is True,
          {"out": save_out, "parsed": parsed_saved})
    check("confined_script_preset_save_private_refused",
          (save_out.get("private_save_reason") == script_confinement.PRIVATE
           or save_out.get("private_save_ret") == ["CANCELLED"])
          and save_out.get("private_save_ret") != ["FINISHED"]
          and save_out.get("native_replace_private_dst") == script_confinement.PRIVATE
          and save_out.get("native_replace_private_src") == script_confinement.PRIVATE
          and not private_save.exists()
          and private_preset.is_file()
          and direct_src.is_file(),
          save_out)

    # Confinement's dict-watcher journal intentionally rolls back module-namespace writes made while an agent
    # script is on the stack (including win32_replace.last) when run_confined exits; read the mode inside
    # finish (before journal undo) and verify the post-region rollback to None.
    win_save_out = {}
    with patch.object(shared_replace, "_WINDOWS", True), \
            patch.object(win32_replace, "replace",
                         side_effect=AssertionError("fallback win32_replace must not run")), \
            patch.object(win32_replace, "last", None):
        _, win_save_mode = _run_confined(save_script, "w25_confined_preset_save_win_route", {
            "WIN": window, "OBJ": conf_obj, "SAVE_PATH": str(saved_win_preset), "PRESET_NAME": "ConfinedSavedWin",
            "PRIVATE_SAVE": str(private_save), "PRIVATE_SRC": str(private_preset), "DIRECT_SRC": str(direct_src),
            "replace_shared": guard.replace_shared, "ScriptConfined": script_confinement.ScriptConfined,
            "out": win_save_out,
        }, finish=lambda _ns: win32_replace.last)
        win_save_mode_after = win32_replace.last
    parsed_win_saved = ska.parse_preset(saved_win_preset.read_bytes()) if saved_win_preset.is_file() else {}
    check("confined_script_preset_save_windows_native_route",
          win_save_out.get("save_ret") == ["FINISHED"]
          and win_save_mode in (win32_replace.POSIX, win32_replace.CLASSIC)
          and win_save_mode_after is None
          and parsed_win_saved.get("name") == "ConfinedSavedWin"
          and abs(parsed_win_saved.get("values", {}).get("eyeBlinkLeft", 0.0) - 0.72) < 1e-4
          and win_save_out.get("native_replace_private_dst") == script_confinement.PRIVATE
          and win_save_out.get("native_replace_private_src") == script_confinement.PRIVATE
          and not private_save.exists()
          and private_preset.is_file(),
          {"out": win_save_out, "mode": win_save_mode, "mode_after": win_save_mode_after,
           "parsed": parsed_win_saved})

    # Held-out check: overwriting an existing preset file through the confined Windows native replace_shared
    # route updates the file cleanly (rolling win32_replace.last back on exit), while moving a symlink via
    # guard.replace_shared is refused with GUARD without modifying the existing preset.
    kb["eyeBlinkLeft"].value, kb["jawOpen"].value, kb["jawOpen"].mute = 0.28, 0.83, False
    symlink_src = chat_workspace / "confined_symlink_src.tmp"
    symlink_src.unlink(missing_ok=True)
    symlink_created = False
    try:
        os.symlink(str(direct_src), str(symlink_src))
        symlink_created = True
    except OSError:
        if os.name != "nt":
            raise
    overwrite_script = (
        "with bpy.context.temp_override(scene=WIN.scene, view_layer=WIN.view_layer,\n"
        "                               active_object=OBJ, object=OBJ, selected_objects=[OBJ]):\n"
        "    out['overwrite_ret'] = sorted(bpy.ops.angelo.shape_key_preset_save(\n"
        "        filepath=SAVE_PATH, preset_name='ConfinedOverwrittenWin'))\n"
        "if TEST_SYMLINK:\n"
        "    try:\n"
        "        replace_shared(SYMLINK_SRC, SAVE_PATH)\n"
        "        out['symlink_reason'] = 'ALLOWED'\n"
        "    except ScriptConfined as err:\n"
        "        out['symlink_reason'] = err.reason\n"
    )
    overwrite_out = {}
    with patch.object(shared_replace, "_WINDOWS", True), \
            patch.object(win32_replace, "replace",
                         side_effect=AssertionError("fallback win32_replace must not run")), \
            patch.object(win32_replace, "last", None):
        _, overwrite_mode = _run_confined(overwrite_script, "w25_confined_preset_overwrite_win_route", {
            "WIN": window, "OBJ": conf_obj, "SAVE_PATH": str(saved_win_preset),
            "TEST_SYMLINK": symlink_created, "SYMLINK_SRC": str(symlink_src),
            "replace_shared": guard.replace_shared, "ScriptConfined": script_confinement.ScriptConfined,
            "out": overwrite_out,
        }, finish=lambda _ns: win32_replace.last)
        overwrite_mode_after = win32_replace.last
    parsed_overwritten = ska.parse_preset(saved_win_preset.read_bytes()) if saved_win_preset.is_file() else {}
    check("confined_script_preset_overwrite_windows_native_and_symlink_refusal",
          overwrite_out.get("overwrite_ret") == ["FINISHED"]
          and overwrite_mode in (win32_replace.POSIX, win32_replace.CLASSIC)
          and overwrite_mode_after is None
          and parsed_overwritten.get("name") == "ConfinedOverwrittenWin"
          and abs(parsed_overwritten.get("values", {}).get("eyeBlinkLeft", 0.0) - 0.28) < 1e-4
          and abs(parsed_overwritten.get("values", {}).get("jawOpen", 0.0) - 0.83) < 1e-4
          and parsed_overwritten.get("mutes", {}).get("jawOpen") is False
          and (not symlink_created or overwrite_out.get("symlink_reason") == script_confinement.GUARD),
          {"out": overwrite_out, "mode": overwrite_mode, "mode_after": overwrite_mode_after,
           "symlink_created": symlink_created, "parsed": parsed_overwritten})

    if os.name == "nt":
        # Hold the compiled native delete-sharing descriptor across a live confined replacement on Windows:
        # the replacement must land on disk while the held native descriptor still reads the old bytes.
        old_bytes = saved_preset.read_bytes()
        kb["eyeBlinkLeft"].value, kb["jawOpen"].value, kb["jawOpen"].mute = 0.15, 0.85, False
        held_fd = guard.open_shared_read(str(saved_preset))
        held_out = {}
        held_mode = None
        held_mode_after = None
        try:
            with patch.object(win32_replace, "replace",
                              side_effect=AssertionError("fallback win32_replace must not run")), \
                    patch.object(win32_replace, "last", None):
                _, held_mode = _run_confined(
                    "with bpy.context.temp_override(scene=WIN.scene, view_layer=WIN.view_layer,\n"
                    "                               active_object=OBJ, object=OBJ, selected_objects=[OBJ]):\n"
                    "    out['ret'] = sorted(bpy.ops.angelo.shape_key_preset_save(\n"
                    "        filepath=SAVE_PATH, preset_name='ConfinedUpdatedWhileHeld'))\n",
                    "w25_confined_windows_held_replace",
                    {"WIN": window, "OBJ": conf_obj, "SAVE_PATH": str(saved_preset), "out": held_out},
                    finish=lambda _ns: win32_replace.last,
                )
                held_mode_after = win32_replace.last
            with open(held_fd, "rb", closefd=False) as held_handle:
                held_bytes = held_handle.read()
        finally:
            os.close(held_fd)
        new_parsed = ska.parse_preset(saved_preset.read_bytes())
        check("windows_native_descriptor_held_across_confined_replace",
              held_out.get("ret") == ["FINISHED"]
              and held_mode in (win32_replace.POSIX, win32_replace.CLASSIC)
              and held_mode_after is None
              and held_bytes == old_bytes
              and new_parsed.get("name") == "ConfinedUpdatedWhileHeld"
              and abs(new_parsed.get("values", {}).get("eyeBlinkLeft", 0.0) - 0.15) < 1e-4,
              {"out": held_out, "mode": held_mode, "mode_after": held_mode_after,
               "old_match": held_bytes == old_bytes, "new_name": new_parsed.get("name")})

    clear_chat_roots(chat_id)
    gc.collect()


try:
    main()
except Exception:
    report["success"] = False
    report["error"] = traceback.format_exc()
    print(report["error"], file=sys.stderr, flush=True)

(OUT / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
print("ANGELO_W25_SHAPEKEYS_TEST:", "OK" if report.get("success") else "FAIL", flush=True)
if not report.get("success"):
    sys.exit(1)
