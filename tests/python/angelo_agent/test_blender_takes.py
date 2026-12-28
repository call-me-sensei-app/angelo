# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background integration suite for Takes & Render Overrides v1 (Lane L4)."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-takes-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "takes.json"

from angelo_agent import (  # noqa: E402
    owned_paths,
    private_roots,
    scene_queries,
    scene_settings,
    takes_engine as eng,
    takes_spec,
    takes_ui,
    ui,
)
from angelo_agent.action_takes_ops import commit_staged_takes, prepare_stage_takes  # noqa: E402
from unittest import mock  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _build_fixture_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 64
    scene.frame_start = 1
    scene.frame_end = 120
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = 0.25
    except TypeError:
        pass

    world = bpy.data.worlds.new("TakesWorld")
    world.use_nodes = True
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg is None:
        bg = world.node_tree.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 1.0
    bg.inputs["Color"].default_value = (0.10, 0.20, 0.30, 1.0)
    scene.world = world

    col_props = bpy.data.collections.new("Props")
    col_bg = bpy.data.collections.new("Background")
    scene.collection.children.link(col_props)
    scene.collection.children.link(col_bg)

    cam_main = bpy.data.objects.new("Cam_Main", bpy.data.cameras.new("Cam_Main"))
    cam_main.location = (0.0, -5.0, 2.0)
    scene.collection.objects.link(cam_main)
    scene.camera = cam_main

    cam_close = bpy.data.objects.new("Cam_CloseUp", bpy.data.cameras.new("Cam_CloseUp"))
    cam_close.location = (0.0, -2.0, 1.2)
    scene.collection.objects.link(cam_close)

    mat_hero = bpy.data.materials.new("HeroMat")
    mat_prop = bpy.data.materials.new("PropMat")

    hero_mesh = bpy.data.meshes.new("HeroMesh")
    hero_mesh.from_pydata(
        [(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)],
        [], [(0, 1, 2, 3)],
    )
    hero_mesh.materials.append(mat_hero)
    hero = bpy.data.objects.new("Hero", hero_mesh)
    col_props.objects.link(hero)

    bg_mesh = bpy.data.meshes.new("BgMesh")
    bg_mesh.from_pydata(
        [(-2, 2, 0), (2, 2, 0), (2, 2, 3), (-2, 2, 3)],
        [], [(0, 1, 2, 3)],
    )
    bg_mesh.materials.append(mat_prop)
    bg_obj = bpy.data.objects.new("Backdrop", bg_mesh)
    col_bg.objects.link(bg_obj)

    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Takes Fixture Base")
    return scene, cam_main, cam_close, col_props, col_bg, hero, bg_obj


def main():
    checks = {}
    details = {}
    try:
        scene, cam_main, cam_close, col_props, col_bg, hero, bg_obj = _build_fixture_scene()
        window = bpy.context.window

        # 1. Create two distinct takes with overlapping override domains + exposure + rule overrides
        eng.create_or_update_take(
            scene, "CloseUp_Clay",
            overrides={
                "camera": cam_close.name,
                "world_strength": 2.5,
                "color_preset": "AGX_PUNCHY",
                "exposure": 1.75,
                "hidden_collections": ["Background"],
                "override_material": takes_spec.CLAY_MATERIAL_TOKEN,
                "override_objects": [hero.name],
                "frame_start": 10,
                "frame_end": 40,
                "render_engine": "BLENDER_EEVEE",
                "samples": 32,
            },
            marked=True,
            activate=False,
        )
        eng.create_or_update_take(
            scene, "Night_Hero",
            overrides={
                "camera": cam_main.name,
                "world_strength": 0.15,
                "world_color": [0.02, 0.04, 0.12, 1.0],
                "exposure": -1.25,
                "hidden_collections": ["Props"],
                "frame_start": 50,
                "frame_end": 90,
                "render_engine": "CYCLES",
                "samples": 128,
            },
            marked=False,
            activate=False,
        )
        eng.create_or_update_take(
            scene, "Rule_Shot",
            overrides={
                "override_rules": [
                    {"pattern": "Back*", "object_type": "MESH", "collection": None, "action": "HIDE", "material_name": None},
                    {"pattern": "Hero*", "object_type": "MESH", "collection": "Props", "action": "MATERIAL",
                     "material_name": takes_spec.CLAY_MATERIAL_TOKEN},
                ],
            },
            marked=False,
            activate=False,
        )

        # 2. Activate Take A (CloseUp_Clay)
        eng.apply_take(scene, "CloseUp_Clay")
        bg_node = next(n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND")
        checks["take_a_camera"] = scene.camera == cam_close
        checks["take_a_world_strength"] = abs(bg_node.inputs["Strength"].default_value - 2.5) < 1e-4
        checks["take_a_exposure"] = abs(scene.view_settings.exposure - 1.75) < 1e-4
        checks["take_a_collections"] = (
            col_bg.hide_viewport and col_bg.hide_render
            and not col_props.hide_viewport and not col_props.hide_render
        )
        checks["take_a_clay_override"] = (
            hero.material_slots[0].material is not None
            and hero.material_slots[0].material.name == takes_spec.CLAY_MATERIAL_TITLE
            and bg_obj.material_slots[0].material.name == "PropMat"
        )
        checks["take_a_frames_samples"] = (
            scene.frame_start == 10 and scene.frame_end == 40
            and scene.render.engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT")
            and eng._read_samples(scene) == 32
        )

        # 3. Switch Take A -> Take B (zero cross-take bleed!)
        eng.apply_take(scene, "Night_Hero")
        checks["take_b_no_bleed_collections"] = (
            not col_bg.hide_viewport and not col_bg.hide_render
            and col_props.hide_viewport and col_props.hide_render
        )
        checks["take_b_no_bleed_material"] = (
            hero.material_slots[0].material is not None
            and hero.material_slots[0].material.name == "HeroMat"
        )
        checks["take_b_camera_world_frames"] = (
            scene.camera == cam_main
            and abs(bg_node.inputs["Strength"].default_value - 0.15) < 1e-4
            and scene.frame_start == 50 and scene.frame_end == 90
            and scene.render.engine == "CYCLES"
            and scene.cycles.samples == 128
        )

        # 3b. Rule-based override take (fnmatch HIDE + MATERIAL) + clean Base restore
        eng.apply_take(scene, "Rule_Shot")
        checks["rule_take_hide_and_material"] = (
            bg_obj.hide_viewport and bg_obj.hide_render
            and not hero.hide_viewport
            and hero.material_slots[0].material.name == takes_spec.CLAY_MATERIAL_TITLE
            and bg_obj.material_slots[0].material.name == "PropMat"
        )

        # 4. Restore Base cleanly (including exposure & object visibility!)
        eng.restore_base_state(scene)
        checks["base_restored"] = (
            scene.camera == cam_main
            and abs(bg_node.inputs["Strength"].default_value - 1.0) < 1e-4
            and abs(scene.view_settings.exposure - 0.25) < 1e-4
            and not col_bg.hide_viewport and not col_props.hide_viewport
            and not bg_obj.hide_viewport and not bg_obj.hide_render
            and hero.material_slots[0].material.name == "HeroMat"
            and bg_obj.material_slots[0].material.name == "PropMat"
            and scene.frame_start == 1 and scene.frame_end == 120
            and scene.render.engine == "CYCLES" and scene.cycles.samples == 64
            and eng.load_store(scene)["active_take"] is None
        )

        # 4b. Capture exposure diff via capture_current_as_take and restore
        scene.view_settings.exposure = 2.25
        cap_exp = eng.capture_current_as_take(scene, "Captured_Bright")
        checks["capture_records_exposure"] = abs(cap_exp["take"]["exposure"] - 2.25) < 1e-4
        eng.restore_base_state(scene)
        checks["restore_after_capture_exposure"] = abs(scene.view_settings.exposure - 0.25) < 1e-4

        # 5. Batch render marked dry-run plan + confined output_dir under scratch_root + PermissionError handling
        batch_res = eng.batch_render_marked(scene, dry_run=True)
        scratch_takes = (private_roots.scratch_root() / "angelo-takes").resolve()
        checks["batch_plan_marked_only"] = (
            len(batch_res["plan"]) == 2 and batch_res["plan"][0]["take"] == "CloseUp_Clay"
        )
        checks["batch_default_root_under_scratch"] = (
            Path(batch_res["output_dir"]).resolve() == scratch_takes
            and owned_paths.may_write(batch_res["output_dir"])
        )
        op_res = bpy.ops.angelo.take_batch_render(dry_run=True)
        checks["batch_op_dry_run"] = "FINISHED" in op_res

        confined_sub = str(eng.default_batch_output_root() / "qa_sub")
        op_ok_dir = bpy.ops.angelo.take_batch_render(output_dir=confined_sub, dry_run=True)

        def _refused_batch_dir(bad_dir):
            try:
                r = bpy.ops.angelo.take_batch_render(output_dir=bad_dir, dry_run=True)
                return "CANCELLED" in r
            except RuntimeError:
                return True

        checks["batch_output_dir_confined"] = (
            "FINISHED" in op_ok_dir
            and _refused_batch_dir("/etc")
            and _refused_batch_dir("../escape")
        )

        # 5b. PermissionError in batch_render returns CANCELLED cleanly in operator and (False, msg) in _TakesSource
        def _deny_write(_path):
            raise PermissionError("READ_ONLY: simulated post-script write refusal")

        reported = []
        fake_op = type("_FakeOp", (), {
            "output_dir": "",
            "animation": False,
            "dry_run": False,
            "report": lambda self, lvl, msg: reported.append((set(lvl), msg)),
        })()
        op_cancelled_via_bpy = False
        with mock.patch.object(owned_paths, "require_writable", side_effect=_deny_write):
            exec_ret = takes_ui.ANGELO_OT_take_batch_render.execute(fake_op, bpy.context)
            try:
                r_perm = bpy.ops.angelo.take_batch_render(dry_run=False)
                op_cancelled_via_bpy = "CANCELLED" in r_perm
            except RuntimeError as exc:
                op_cancelled_via_bpy = ("READ_ONLY" in str(exc)) and ("Traceback" not in str(exc))
            src_ok, src_msg = takes_ui._TakesSource().batch_render()
        checks["batch_permission_error_cancelled_cleanly"] = (
            exec_ret == {"CANCELLED"}
            and bool(reported) and reported[0][0] == {"ERROR"} and "READ_ONLY" in reported[0][1]
            and op_cancelled_via_bpy
            and src_ok is False
            and "READ_ONLY" in src_msg
        )

        # 6. Interactive operator take_manage + restore
        op_cap = bpy.ops.angelo.take_manage(
            action="CREATE", take_name="Op_Clay",
            override_material="CLAY_OVERRIDE", activate=True,
        )
        checks["op_take_manage_apply"] = (
            "FINISHED" in op_cap and eng.load_store(scene)["active_take"] == "Op_Clay"
            and hero.material_slots[0].material.name == takes_spec.CLAY_MATERIAL_TITLE
        )
        bpy.ops.angelo.take_manage(action="RESTORE_BASE")
        checks["op_take_manage_restore"] = hero.material_slots[0].material.name == "HeroMat"

        # 7. Staged angelo_scene_program PREVIEW (zero live mutation) + APPLY + Undo
        scn_handle = scene_settings.scene_handle(scene)
        scn_rev = scene_settings.settings_revision(scene)
        cam_handle = scene_queries.object_handle(cam_close)
        hero_handle = scene_queries.object_handle(hero)
        cam_rev = scene_queries.object_revision(window, cam_close)
        hero_rev = scene_queries.object_revision(window, hero)

        base_prog = {
            "write_set": [{"handle": scn_handle, "revision": scn_rev}],
            "read_set": [
                {"handle": cam_handle, "revision": cam_rev},
                {"handle": hero_handle, "revision": hero_rev},
            ],
            "operations": [
                {
                    "kind": "scene_take_manage",
                    "target": scn_handle,
                    "parameters": {
                        "operation": "CREATE",
                        "take_name": "Staged_Hero_Clay",
                        "camera": cam_handle,
                        "override_material": "CLAY_OVERRIDE",
                        "targets": [hero_handle],
                        "frame_start": 5,
                        "frame_end": 25,
                        "activate": True,
                    },
                },
            ],
        }

        # Remove any existing Angelo_Take_Clay so PREVIEW leak check (B19) is strict!
        existing_clay = bpy.data.materials.get(takes_spec.CLAY_MATERIAL_TITLE)
        if existing_clay is not None:
            bpy.data.materials.remove(existing_clay)

        prev_store_json = str(scene.get(takes_spec.TAKES_PROP, ""))
        preview_res = _run_program(window, dict(base_prog, mode="PREVIEW"))
        checks["staged_preview_ok"] = (
            preview_res.get("status") == "preview"
            and preview_res["operation_results"][0]["active_take"] == "Staged_Hero_Clay"
            and "Staged_Hero_Clay" in preview_res["operation_results"][0]["takes"]
        )
        checks["staged_preview_zero_live_mutation"] = (
            str(scene.get(takes_spec.TAKES_PROP, "")) == prev_store_json
            and scene.camera == cam_main
            and hero.material_slots[0].material.name == "HeroMat"
        )
        checks["staged_preview_zero_clay_material_leak"] = (
            bpy.data.materials.get(takes_spec.CLAY_MATERIAL_TITLE) is None
        )

        bpy.ops.ed.undo_push(message="Before Staged Take Apply")
        apply_res = _run_program(window, dict(base_prog, mode="APPLY"))
        checks["staged_apply_ok"] = (
            apply_res.get("status") == "committed"
            and eng.load_store(scene)["active_take"] == "Staged_Hero_Clay"
            and scene.camera == cam_close
            and hero.material_slots[0].material.name == takes_spec.CLAY_MATERIAL_TITLE
            and scene.frame_start == 5 and scene.frame_end == 25
        )

        bpy.ops.ed.undo()
        scene_after_undo = bpy.context.scene
        hero_after_undo = scene_after_undo.objects["Hero"]
        checks["staged_apply_undo_restores"] = (
            eng.load_store(scene_after_undo)["active_take"] != "Staged_Hero_Clay"
            and scene_after_undo.camera.name == "Cam_Main"
            and hero_after_undo.material_slots[0].material.name == "HeroMat"
        )

        # 7b. Late commit rollback cleans up staged Angelo_Take_Clay even when a staged copy still references it
        scene_rb = bpy.context.scene
        hero_rb = scene_rb.objects["Hero"]
        old_clay = bpy.data.materials.get(takes_spec.CLAY_MATERIAL_TITLE)
        if old_clay is not None:
            bpy.data.materials.remove(old_clay)
        staged_clay = eng._ensure_clay_material()
        staged_mesh = hero_rb.data.copy()
        staged_mesh.materials.clear()
        staged_mesh.materials.append(staged_clay)
        staged_copy = bpy.data.objects.new("__angelo_copy_deadbeef_Hero", staged_mesh)
        rb_ctx = type("_Ctx", (), {
            "created_ids": [staged_clay],
            "aliases": {},
            "untrack_id": lambda self, b: self.created_ids.remove(b) if b in self.created_ids else None,
            "track_id": lambda self, b: self.created_ids.append(b) if b not in self.created_ids else None,
        })()
        rb_stage = type("_Stage", (), {
            "extras": {
                "v250_takes_commit": [{
                    "params": {
                        "operation": "CREATE",
                        "take_name": "Rollback_Clay",
                        "override_material": takes_spec.CLAY_MATERIAL_TOKEN,
                        "activate": True,
                    },
                    "cam_handle": None,
                    "target_handles": ["h_hero"],
                }],
            },
            "originals": {"h_hero": hero_rb},
            "objects": {"h_hero": staged_copy},
            "scene": None,
            "context": rb_ctx,
        })()
        rb_journal = []
        commit_staged_takes(rb_stage, scene_rb, rb_journal)
        clay_was_applied = hero_rb.material_slots[0].material == staged_clay
        for fn in reversed(rb_journal):
            fn()
        bpy.data.objects.remove(staged_copy)
        bpy.data.meshes.remove(staged_mesh)
        checks["late_commit_rollback_removes_clay_without_orphan"] = (
            clay_was_applied
            and hero_rb.material_slots[0].material.name == "HeroMat"
            and bpy.data.materials.get(takes_spec.CLAY_MATERIAL_TITLE) is None
        )

        # 8. Linked scene refusal check
        class _LinkedFakeScene:
            library = object()
            override_library = None

        linked_refused = False
        try:
            prepare_stage_takes(_LinkedFakeScene(), None)
        except RefusalError as exc:
            linked_refused = exc.code == "OWNERSHIP"
        checks["linked_scene_refused"] = linked_refused

        # 9. Real Blender Cycles CPU batch render -> offline Take Review HTML + JSON receipt + real pixel diff
        scene_rv = bpy.context.scene
        scene_rv.render.resolution_x = 64
        scene_rv.render.resolution_y = 48
        scene_rv.render.resolution_percentage = 100
        scene_rv.render.image_settings.file_format = "PNG"
        scene_rv.render.use_file_extension = True
        scene_rv.cycles.device = "CPU"
        scene_rv.cycles.use_denoising = False
        # Point cameras at Hero so Cycles renders two visually distinct views (CloseUp Clay vs Main Red).
        from mathutils import Vector
        for cobj in (scene_rv.objects["Cam_Main"], scene_rv.objects["Cam_CloseUp"]):
            direction = Vector((0.0, 0.0, 0.0)) - cobj.location
            cobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        hero_rv = scene_rv.objects["Hero"]
        hero_mat = hero_rv.material_slots[0].material
        if hero_mat is not None:
            hero_mat.use_nodes = True
            bsdf = next((n for n in hero_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                bsdf = hero_mat.node_tree.nodes.new("ShaderNodeBsdfPrincipled")
                out_node = next((n for n in hero_mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
                if out_node is None:
                    out_node = hero_mat.node_tree.nodes.new("ShaderNodeOutputMaterial")
                hero_mat.node_tree.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])
            bsdf.inputs["Base Color"].default_value = (0.85, 0.12, 0.10, 1.0)
        eng.create_or_update_take(
            scene_rv, "Review_Main",
            overrides={
                "camera": "Cam_Main",
                "render_engine": "CYCLES",
                "samples": 4,
                "world_strength": 1.2,
                "world_color": [0.18, 0.25, 0.40, 1.0],
            },
            marked=True, activate=False,
        )
        eng.create_or_update_take(
            scene_rv, "Review_ClayClose",
            overrides={
                "camera": "Cam_CloseUp",
                "render_engine": "CYCLES",
                "samples": 4,
                "world_strength": 2.0,
                "world_color": [0.85, 0.85, 0.85, 1.0],
                "override_material": takes_spec.CLAY_MATERIAL_TOKEN,
            },
            marked=True, activate=False,
        )
        # Unmark earlier fixture takes so only our two fast Cycles review takes render.
        for tname in list(eng.load_store(scene_rv)["order"]):
            if tname not in ("Review_Main", "Review_ClayClose"):
                eng.set_take_marked(scene_rv, tname, False)

        review_sub = str(eng.default_batch_output_root() / "qa_review_live")
        real_batch = eng.batch_render_marked(scene_rv, output_dir=review_sub, animation=False, dry_run=False, write_review=True)
        rev_html = Path(real_batch["review_html"]) if real_batch.get("review_html") else None
        rev_json = Path(real_batch["review_json"]) if real_batch.get("review_json") else None
        rev_manifest = json.loads(rev_json.read_text(encoding="utf-8")) if (rev_json and rev_json.is_file()) else {}
        rev_html_text = rev_html.read_text(encoding="utf-8") if (rev_html and rev_html.is_file()) else ""
        pair_diff = (rev_manifest.get("pairwise_diffs") or {}).get("0:1") or {}
        checks["batch_review_files_written"] = bool(
            rev_html and rev_html.is_file() and rev_json and rev_json.is_file()
            and len(real_batch["rendered"]) == 2
        )
        checks["batch_review_real_png_diff"] = bool(
            rev_manifest.get("schema") == "angelo_takes_review_v1"
            and len(rev_manifest.get("takes") or ()) == 2
            and all(t.get("exists") and t.get("width") == 64 and t.get("height") == 48 for t in rev_manifest["takes"])
            and pair_diff.get("changed_pixels", 0) > 0
            and not pair_diff.get("identical", True)
            and "Content-Security-Policy" in rev_html_text
            and "Split Wipe" in rev_html_text
        )
        checks["batch_review_last_review_in_store_and_source"] = bool(
            (eng.load_store(scene_rv).get("last_review") or {}).get("html") == str(rev_html)
            and takes_ui._TakesSource._valid_review_html(eng.load_store(scene_rv)) == str(rev_html)
        )
        # Verify LIST program receipt surfaces last_review metadata for agents.
        scn_handle_rv = scene_settings.scene_handle(scene_rv)
        scn_rev_rv = scene_settings.settings_revision(scene_rv)
        list_res = _run_program(window, {
            "mode": "PREVIEW",
            "write_set": [{"handle": scn_handle_rv, "revision": scn_rev_rv}],
            "operations": [{"kind": "scene_take_manage", "target": scn_handle_rv, "parameters": {"operation": "LIST"}}],
        })
        checks["list_receipt_surfaces_last_review"] = bool(
            list_res.get("status") == "preview"
            and (list_res["operation_results"][0].get("last_review") or {}).get("html") == str(rev_html)
        )

        details["takes_count"] = len(eng.load_store(scene_after_undo)["order"])
        details["batch_plan"] = batch_res["plan"]
        details["preview_status"] = preview_res.get("status")
        details["apply_status"] = apply_res.get("status")
        success = all(checks.values())
    except Exception:
        details["traceback"] = traceback.format_exc()
        success = False

    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2))
    print("TAKES CHECKS:", json.dumps(checks, indent=2))
    if not success:
        print("TAKES DETAILS:", json.dumps(details, indent=2))
        sys.exit(1)
    print("ANGELO_TAKES_TEST_OK")


if __name__ == "__main__":
    main()
