# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background integration suite for Light Mixer & Gobos/IES (Lane L5)."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-light-mixer-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "light-mixer.json"

from angelo_agent import (  # noqa: E402
    light_mixer_card as lm_card,
    light_mixer_engine as eng,
    light_mixer_spec as spec,
    light_mixer_ui as lm_ui,
    scene_queries,
    scene_settings,
    ui,
)
from angelo_agent.action_light_mixer_ops import (  # noqa: E402
    commit_staged_light_mixer,
    prepare_stage_light_mixer,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _build_lighting_fixture():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"

    world = bpy.data.worlds.new("MixerWorld")
    world.use_nodes = True
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg is None:
        bg = world.node_tree.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 1.0
    bg.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
    scene.world = world

    key_data = bpy.data.lights.new("KeyLight", "SPOT")
    key_data.energy = 400.0
    key_data.color = (1.0, 0.9, 0.8)
    key = bpy.data.objects.new("KeyLight", key_data)
    key.location = (2.0, -2.0, 3.0)
    scene.collection.objects.link(key)

    fill_data = bpy.data.lights.new("FillLight", "AREA")
    fill_data.energy = 120.0
    fill_data.color = (0.8, 0.9, 1.0)
    fill = bpy.data.objects.new("FillLight", fill_data)
    fill.location = (-2.0, -1.5, 2.0)
    scene.collection.objects.link(fill)

    bpy.context.view_layer.objects.active = key
    key.select_set(True)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Light Mixer Fixture Base")
    return scene, key, fill


def main():
    checks = {}
    details = {}
    try:
        scene, key, fill = _build_lighting_fixture()
        window = bpy.context.window

        # 1. Setup Light Groups
        setup_res = eng.setup_light_groups(scene)
        checks["groups_created"] = (
            "LG_KeyLight" in setup_res["groups"]
            and "LG_FillLight" in setup_res["groups"]
            and "LG_World" in setup_res["groups"]
            and key.lightgroup == "LG_KeyLight"
            and fill.lightgroup == "LG_FillLight"
        )

        # 2. Live multi-pass linear EV + tint + solo/mute composite fidelity
        eng.set_channel(scene, "LG_KeyLight", ev=1.0, tint=[1.0, 0.5, 0.5, 1.0])
        eng.set_channel(scene, "LG_FillLight", ev=-1.0, tint=[0.5, 1.0, 1.0, 1.0])
        p_key = np.array([[0.4, 0.6, 0.8], [1.0, 0.5, 0.2]], dtype=np.float32)
        p_fill = np.array([[0.2, 0.2, 0.2], [0.4, 0.6, 0.8]], dtype=np.float32)
        comp = eng.composite_light_groups_linear(scene, {"LG_KeyLight": p_key, "LG_FillLight": p_fill})
        ref = spec.combine_light_group_passes(
            {"LG_KeyLight": p_key.tolist(), "LG_FillLight": p_fill.tolist()},
            eng.load_mixer_store(scene)["channels"],
        )
        max_diff = float(np.max(np.abs(comp - np.array(ref, dtype=np.float32))))
        checks["linear_multipass_exact"] = max_diff < 1e-5
        details["multipass_max_diff"] = max_diff

        # 3. Push to Scene Lights + Solo + Reset fidelity
        eng.push_mixer_to_scene_lights(scene)
        checks["push_energy_color_exact"] = (
            abs(key.data.energy - 800.0) < 1e-2
            and abs(key.data.color[1] - 0.45) < 1e-3
            and abs(fill.data.energy - 60.0) < 1e-2
            and abs(fill.data.color[0] - 0.4) < 1e-3
        )

        eng.solo_group(scene, "LG_KeyLight")
        eng.push_mixer_to_scene_lights(scene)
        checks["solo_silences_non_solo_lights"] = abs(fill.data.energy) < 1e-4 and key.data.energy > 700.0

        eng.reset_mixer(scene)
        checks["reset_restores_baselines"] = (
            abs(key.data.energy - 400.0) < 1e-2
            and abs(fill.data.energy - 120.0) < 1e-2
            and abs(key.data.color[1] - 0.9) < 1e-3
        )

        # 3b. Live Post-Render Compositor Light Mixer via LightMixerCard (WITHOUT mutating scene lights until Push!)
        class _Host:
            def close(self, _r): pass
            def redraw(self): pass
            def window(self): return bpy.context.window

        src = lm_ui._LightMixerSource()
        card = lm_card.LightMixerCard(src)
        src.card = card
        card.act("setup_groups", None, _Host())
        card.act("ev_up", "LG_KeyLight", _Host())
        card.act("ev_up", "LG_KeyLight", _Host())  # +1.0 EV -> gain 2.0
        card.act("cycle_tint", "LG_KeyLight", _Host())  # WARM tint
        comp_ng = scene.compositing_node_group
        gain_node = comp_ng.nodes.get("Angelo_LM_Gain_LG_KeyLight") if comp_ng else None
        rl_node = comp_ng.nodes.get("Angelo_LM_RLayers") if comp_ng else None
        checks["live_compositor_updates_without_mutating_lights"] = (
            comp_ng is not None
            and rl_node is not None
            and "Combined_LG_KeyLight" in rl_node.outputs
            and gain_node is not None
            and abs(gain_node.outputs[0].default_value[0] - 2.0) < 1e-3
            and abs(key.data.energy - 400.0) < 1e-2  # Scene light NOT mutated yet!
            and abs(key.data.color[2] - 0.8) < 1e-3
        )
        card.act("push_scene", None, _Host())
        gain_after_push = scene.compositing_node_group.nodes.get("Angelo_LM_Gain_LG_KeyLight")
        checks["push_bakes_lights_and_resets_compositor_gains"] = (
            abs(key.data.energy - 800.0) < 1e-1
            and key.data.color[0] > key.data.color[2]
            and gain_after_push is not None
            and abs(gain_after_push.outputs[0].default_value[0] - 1.0) < 1e-4
            and abs(gain_after_push.outputs[0].default_value[1] - 1.0) < 1e-4
            and abs(gain_after_push.outputs[0].default_value[2] - 1.0) < 1e-4
        )
        eng.reset_mixer(scene)

        # 3c. Post-push +0.5 EV has ZERO double-apply (100W -> +1 EV -> Push 200W -> +0.5 EV -> 282.84W) & reset restores 100W!
        old_key_e = key.data.energy
        old_key_col = tuple(key.data.color)
        if spec.LIGHT_MIXER_PROP in scene:
            del scene[spec.LIGHT_MIXER_PROP]
        key.data.energy = 100.0
        key.data.color = (1.0, 1.0, 1.0)
        eng.setup_light_groups(scene)
        eng.sync_compositor_light_mixer(scene)
        eng.set_channel(scene, "LG_KeyLight", ev=1.0)
        eng.push_mixer_to_scene_lights(scene)
        after_first_push_e = key.data.energy
        ch_after_push = eng.load_mixer_store(scene)["channels"]["LG_KeyLight"]
        eng.set_channel(scene, "LG_KeyLight", ev=0.5)
        eng.sync_compositor_light_mixer(scene)
        gain_half = scene.compositing_node_group.nodes["Angelo_LM_Gain_LG_KeyLight"].outputs[0].default_value[0]
        effective_after_half = after_first_push_e * gain_half
        eng.push_mixer_to_scene_lights(scene)
        pushed_after_half = key.data.energy
        eng.reset_light_mixer(scene)
        restored_initial = key.data.energy
        checks["post_push_no_double_apply_and_reset_restores_initial"] = (
            abs(after_first_push_e - 200.0) < 1e-2
            and abs(ch_after_push["ev"]) < 1e-6
            and abs(gain_half - (2.0 ** 0.5)) < 1e-3
            and abs(effective_after_half - 282.8427) < 0.05
            and abs(pushed_after_half - 282.8427) < 0.05
            and abs(restored_initial - 100.0) < 1e-2
        )
        # Restore fixture 400W baseline for subsequent checks
        if spec.LIGHT_MIXER_PROP in scene:
            del scene[spec.LIGHT_MIXER_PROP]
        key.data.energy = old_key_e
        key.data.color = old_key_col
        eng.setup_light_groups(scene)
        eng.sync_compositor_light_mixer(scene)

        # 3d. EEVEE / missing light-group passes links Render Layers.Image ONLY ONCE (never Nx brightness!)
        prev_eng = scene.render.engine
        for cand_eevee in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
            try:
                scene.render.engine = cand_eevee
                break
            except TypeError:
                continue
        eng.sync_compositor_light_mixer(scene)
        eevee_cg = scene.compositing_node_group
        eevee_rl = eevee_cg.nodes.get("Angelo_LM_RLayers") if eevee_cg else None
        img_sock = eevee_rl.outputs.get("Image") if eevee_rl else None
        img_links = [lk for lk in eevee_cg.links if lk.from_socket == img_sock] if (eevee_cg and img_sock) else []
        order_eevee = eng.load_mixer_store(scene)["order"]
        extra_unlinked_black = True
        for extra_g in order_eevee[1:]:
            mnode = eevee_cg.nodes.get(f"Angelo_LM_Mul_{extra_g}")
            if mnode is None or mnode.inputs[6].is_linked:
                extra_unlinked_black = False
            else:
                dv = tuple(mnode.inputs[6].default_value)
                if max(abs(dv[0]), abs(dv[1]), abs(dv[2])) > 1e-5:
                    extra_unlinked_black = False
        checks["eevee_fallback_links_image_once_only"] = (
            len(order_eevee) >= 2 and len(img_links) == 1 and extra_unlinked_black
        )
        scene.render.engine = prev_eng
        eng.sync_compositor_light_mixer(scene)

        # 4. All 8 procedural Gobo / IES projection patterns + ZERO disconnected nodes + real ShaderNodeTexIES!
        all_gobo_ok = True
        disconnected_report = {}
        node_counts = {}
        ies_patterns_ok = True
        for pat in spec.GOBO_PATTERNS:
            if pat == "NONE":
                continue
            r = eng.apply_gobo_ies_projector(key, pattern=pat, scale=2.5, contrast=0.8, ies_falloff=2.5)
            node_counts[pat] = r["node_count"]
            tree = key.data.node_tree
            has_emit = any(n.type == "EMISSION" for n in tree.nodes)
            has_out = any(n.type == "OUTPUT_LIGHT" for n in tree.nodes)
            dead_nodes = [
                n.name for n in tree.nodes
                if n.type != "OUTPUT_LIGHT" and not any(o.is_linked for o in n.outputs)
            ]
            if dead_nodes:
                disconnected_report[pat] = dead_nodes
                all_gobo_ok = False
            if not (has_emit and has_out and r["node_count"] >= 4 and key.data.get(spec.GOBO_PROP) == pat):
                all_gobo_ok = False
            if pat in ("WALL_WASH_IES", "SPOT_FRESNEL"):
                ies_nodes = [n for n in tree.nodes if n.bl_idname == "ShaderNodeTexIES"]
                if not ies_nodes:
                    ies_patterns_ok = False
                else:
                    ies_n = ies_nodes[0]
                    txt = ies_n.ies
                    if not (
                        ies_n.mode == "INTERNAL"
                        and ies_n.inputs["Vector"].is_linked
                        and txt is not None
                        and "IESNA:LM-63-2002" in txt.as_string()
                    ):
                        ies_patterns_ok = False
        checks["all_8_gobo_ies_patterns_valid_and_connected"] = all_gobo_ok
        checks["real_ies_shader_node_wired"] = ies_patterns_ok
        details["gobo_node_counts"] = node_counts
        details["gobo_disconnected"] = disconnected_report

        cleared = eng.apply_gobo_ies_projector(key, pattern="NONE", enable=False)
        checks["gobo_clear_restores_plain_emission"] = (
            cleared["enabled"] is False and cleared["node_count"] == 2 and key.data.get(spec.GOBO_PROP) == "NONE"
        )

        # 5. Interactive operators
        op_g = bpy.ops.angelo.light_gobo_apply(pattern="WALL_WASH_IES", ies_falloff=3.2)
        checks["op_gobo_apply"] = "FINISHED" in op_g and key.data.get(spec.GOBO_PROP) == "WALL_WASH_IES"
        eng.apply_gobo_ies_projector(key, pattern="NONE", enable=False)

        # 6. Staged light_mixer_adjust PREVIEW (zero live mutation) + APPLY (wires compositor!) + Undo
        prev_cg = scene.compositing_node_group
        if prev_cg is not None:
            scene.compositing_node_group = None
            if prev_cg.users == 0:
                bpy.data.node_groups.remove(prev_cg)
        scn_handle = scene_settings.scene_handle(scene)
        scn_rev = scene_settings.settings_revision(scene)
        mixer_prog = {
            "write_set": [{"handle": scn_handle, "revision": scn_rev}],
            "operations": [
                {
                    "kind": "light_mixer_adjust", "target": scn_handle,
                    "parameters": {"operation": "SET_CHANNEL", "group_name": "LG_KeyLight", "ev": 2.0},
                },
                {
                    "kind": "light_mixer_adjust", "target": scn_handle,
                    "parameters": {"operation": "PUSH_TO_SCENE"},
                },
            ],
        }
        prev_res = _run_program(window, dict(mixer_prog, mode="PREVIEW"))
        checks["staged_mixer_preview_ok"] = prev_res.get("status") == "preview"
        checks["staged_mixer_preview_zero_mutation"] = (
            abs(key.data.energy - 400.0) < 1e-2 and scene.compositing_node_group is None
        )

        bpy.ops.ed.undo_push(message="Before Staged Mixer Apply")
        app_res = _run_program(window, dict(mixer_prog, mode="APPLY"))
        checks["staged_mixer_apply_ok"] = (
            app_res.get("status") == "committed" and abs(key.data.energy - 1600.0) < 1e-1
        )
        checks["staged_mixer_apply_wires_compositor"] = (
            scene.compositing_node_group is not None
            and any(bool(n.get("angelo_lm_node")) for n in scene.compositing_node_group.nodes)
        )
        bpy.ops.ed.undo()
        key_after = bpy.context.scene.objects["KeyLight"]
        checks["staged_mixer_undo_restores"] = abs(key_after.data.energy - 400.0) < 1e-2

        # 6b. Staged direct SET_CHANNEL on LG_World & LG_KeyLight without prior mixer prop (B20!)
        scene = bpy.context.scene
        scn_handle = scene_settings.scene_handle(scene)
        saved_prop = scene.get(spec.LIGHT_MIXER_PROP)
        if spec.LIGHT_MIXER_PROP in scene:
            del scene[spec.LIGHT_MIXER_PROP]
        scn_rev2 = scene_settings.settings_revision(scene)
        direct_world_prog = {
            "mode": "PREVIEW",
            "write_set": [{"handle": scn_handle, "revision": scn_rev2}],
            "operations": [
                {
                    "kind": "light_mixer_adjust", "target": scn_handle,
                    "parameters": {"operation": "SET_CHANNEL", "group_name": "LG_World", "ev": -1.0},
                },
                {
                    "kind": "light_mixer_adjust", "target": scn_handle,
                    "parameters": {"operation": "SET_CHANNEL", "group_name": "LG_KeyLight", "ev": 0.5},
                },
            ],
        }
        dw_res = _run_program(window, direct_world_prog)
        checks["staged_direct_set_channel_world_and_light"] = (
            dw_res.get("status") == "preview"
            and "LG_World" in dw_res["operation_results"][0]["groups"]
            and abs(dw_res["operation_results"][0]["channel"]["ev"] - (-1.0)) < 1e-4
        )
        if saved_prop is not None:
            scene[spec.LIGHT_MIXER_PROP] = saved_prop

        # 6c. Full commit_staged_light_mixer _rollback() restores world lightgroup, BG strength/color, and view_layer.lightgroups
        bg_w = next(n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND")
        scene.world.lightgroup = ""
        bg_w.inputs["Strength"].default_value = 1.0
        bg_w.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
        vl0 = scene.view_layers[0]
        for lg in list(vl0.lightgroups):
            vl0.lightgroups.remove(lg)
        if spec.LIGHT_MIXER_PROP in scene:
            del scene[spec.LIGHT_MIXER_PROP]

        class _FakeStage:
            extras = {
                "v250_light_mixer_commit": [
                    {"operation": "SETUP_GROUPS", "assign_all_lights": True},
                    {"operation": "SET_CHANNEL", "group_name": "LG_World", "ev": 2.0, "tint": [1.0, 0.5, 0.5, 1.0]},
                    {"operation": "PUSH_TO_SCENE"},
                ],
            }

        journal = []
        commit_staged_light_mixer(_FakeStage(), scene, journal)
        changed_ok = (
            scene.world.lightgroup == "LG_World"
            and abs(bg_w.inputs["Strength"].default_value - 4.0) < 1e-2
            and "LG_World" in vl0.lightgroups
        )
        for fn in reversed(journal):
            fn()
        checks["commit_rollback_restores_world_and_view_layer_lightgroups"] = (
            changed_ok
            and scene.world.lightgroup == ""
            and abs(bg_w.inputs["Strength"].default_value - 1.0) < 1e-4
            and abs(bg_w.inputs["Color"].default_value[1] - 0.5) < 1e-4
            and len(vl0.lightgroups) == 0
        )

        # 6c. Rollback on a pre-existing user compositing_node_group removes injected Angelo_LM_* nodes and restores links
        user_cg = bpy.data.node_groups.new("UserCustomComp", "CompositorNodeTree")
        user_cg.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        u_rl = user_cg.nodes.new("CompositorNodeRLayers")
        u_rl.name = "UserRLayers"
        u_out = user_cg.nodes.new("NodeGroupOutput")
        u_out.name = "UserOut"
        user_cg.links.new(u_rl.outputs["Image"], u_out.inputs[0])
        scene.compositing_node_group = user_cg

        class _FakeUserCompStage:
            extras = {
                "v250_light_mixer_commit": [
                    {"operation": "SET_CHANNEL", "group_name": "LG_KeyLight", "ev": 1.0},
                ],
            }

        journal_user = []
        commit_staged_light_mixer(_FakeUserCompStage(), scene, journal_user)
        had_injected = any(n.get("angelo_lm_node") for n in user_cg.nodes)
        for fn in reversed(journal_user):
            fn()
        restored_links = [(lk.from_node.name, lk.from_socket.name) for lk in u_out.inputs[0].links]
        checks["staged_mixer_rollback_cleans_preexisting_user_compositor"] = (
            had_injected
            and scene.compositing_node_group == user_cg
            and not any(n.get("angelo_lm_node") for n in user_cg.nodes)
            and restored_links == [("UserRLayers", "Image")]
        )
        scene.compositing_node_group = None
        bpy.data.node_groups.remove(user_cg)

        # 7. Staged light_gobo_ies PREVIEW + APPLY + Undo (incl. WALL_WASH_IES zero text leak!)
        key_after = bpy.context.scene.objects["KeyLight"]
        key_handle = scene_queries.object_handle(key_after)
        key_rev = scene_queries.object_revision(window, key_after)
        for txt in list(bpy.data.texts):
            if txt.name.startswith("Angelo_IES_"):
                bpy.data.texts.remove(txt)
        ies_prev_prog = {
            "mode": "PREVIEW",
            "write_set": [{"handle": key_handle, "revision": key_rev}],
            "operations": [
                {
                    "kind": "light_gobo_ies", "target": key_handle,
                    "parameters": {"pattern": "WALL_WASH_IES", "ies_falloff": 2.5},
                },
            ],
        }
        ip_res = _run_program(window, ies_prev_prog)
        leaked_ies = [t.name for t in bpy.data.texts if t.name.startswith("Angelo_IES_")]
        checks["staged_ies_preview_zero_text_leak"] = (
            ip_res.get("status") == "preview" and len(leaked_ies) == 0
        )
        bpy.ops.ed.undo_push(message="Before Staged IES Apply")
        ies_app_res = _run_program(window, dict(ies_prev_prog, mode="APPLY"))
        key_ies = bpy.context.scene.objects["KeyLight"]
        ies_nodes_app = [n for n in key_ies.data.node_tree.nodes if n.bl_idname == "ShaderNodeTexIES"]
        ies_txt_app = ies_nodes_app[0].ies if ies_nodes_app else None
        checks["staged_ies_apply_clean_text_name"] = (
            ies_app_res.get("status") == "committed"
            and ies_txt_app is not None
            and ies_txt_app.name == "Angelo_IES_KeyLight_WALL_WASH_IES"
            and "__angelo_copy_" not in ies_txt_app.name
            and not any("__angelo_copy_" in t.name for t in bpy.data.texts)
            and "IESNA:LM-63-2002" in ies_txt_app.as_string()
        )
        bpy.ops.ed.undo()
        key_after = bpy.context.scene.objects["KeyLight"]
        key_handle = scene_queries.object_handle(key_after)
        key_rev = scene_queries.object_revision(window, key_after)
        gobo_prog = {
            "write_set": [{"handle": key_handle, "revision": key_rev}],
            "operations": [
                {
                    "kind": "light_gobo_ies", "target": key_handle,
                    "parameters": {"pattern": "CAUSTIC_RIPPLE", "scale": 3.0, "contrast": 0.85},
                },
            ],
        }
        gp_prev = _run_program(window, dict(gobo_prog, mode="PREVIEW"))
        checks["staged_gobo_preview_ok"] = (
            gp_prev.get("status") == "preview"
            and gp_prev["operation_results"][0]["pattern"] == "CAUSTIC_RIPPLE"
            and key_after.data.get(spec.GOBO_PROP) == "NONE"
        )
        bpy.ops.ed.undo_push(message="Before Staged Gobo Apply")
        gp_app = _run_program(window, dict(gobo_prog, mode="APPLY"))
        checks["staged_gobo_apply_ok"] = (
            gp_app.get("status") == "committed" and key_after.data.get(spec.GOBO_PROP) == "CAUSTIC_RIPPLE"
        )
        bpy.ops.ed.undo()
        key_undo = bpy.context.scene.objects["KeyLight"]
        checks["staged_gobo_undo_restores"] = key_undo.data.get(spec.GOBO_PROP) == "NONE"

        # 8. Linked scene refusal
        class _LinkedFakeScene:
            library = object()
            override_library = None

        linked_refused = False
        try:
            prepare_stage_light_mixer(_LinkedFakeScene(), None)
        except RefusalError as exc:
            linked_refused = exc.code == "OWNERSHIP"
        checks["linked_scene_refused"] = linked_refused

        success = all(checks.values())
    except Exception:
        details["traceback"] = traceback.format_exc()
        success = False

    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2))
    print("LIGHT MIXER CHECKS:", json.dumps(checks, indent=2))
    if not success:
        print("LIGHT MIXER DETAILS:", json.dumps(details, indent=2))
        sys.exit(1)
    print("ANGELO_LIGHT_MIXER_TEST_OK")


if __name__ == "__main__":
    main()
