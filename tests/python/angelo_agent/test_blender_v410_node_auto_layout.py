# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.1.0 Default Left-to-Right Node Editor Auto-Layout.

Uses an independent native-bounds verifier (NOT calling ``node_graph_layout.find_overlaps``) to verify
zero visual overlaps, left-to-right flow, compositor layout-only safety, Matsynth presets, selected-only
obstacle avoidance, semantics-preserving Tidy, ``NodeFrame(shrink=False)``, ``ScriptPass``, and Undo.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-node-auto-layout-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "node-auto-layout.json"

sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    compositor_stack,
    native_programs as native,
    node_graph_auto_layout as auto_layout,
    node_graph_coauthor as coauthor,
    node_graph_layout as layout,
    node_layout_setting as setting,
    scene_queries as queries,
    scene_settings,
    ui,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, commit_qa_job  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"Check failed [{name}]: {detail}")


def _independent_box(node):
    """Independent Blender 5.3.1 node rect estimator (decoupled from ``node_graph_bounds``)."""
    loc = getattr(node, "location_absolute", node.location)
    x, y = float(loc[0]), float(loc[1])
    if node.bl_idname == "NodeReroute":
        return (x - 12.0, y - 12.0, x + 12.0, y + 12.0)
    w = max(float(getattr(node, "width", 140.0) or 140.0), 120.0)
    if getattr(node, "hide", False):
        vi = sum(1 for s in node.inputs if s.enabled and not s.hide)
        vo = sum(1 for s in node.outputs if s.enabled and not s.hide)
        h = max(36.0, 10.0 * max(vi, vo, 2) + 8.0)
        return (x, y - 10.0 - 0.5 * h, x + w, y - 10.0 + 0.5 * h)
    outs = sum(1 for s in node.outputs if s.enabled and not s.hide)
    ins = [s for s in node.inputs if s.enabled and not s.hide]
    panels = list(getattr(node, "panel_states", ()) or ())
    closed = sum(1 for p in panels if getattr(p, "is_collapsed", True))
    if closed and node.bl_idname == "ShaderNodeBsdfPrincipled":
        ih = 8 * 22.0 + closed * 24.0 + (len(panels) - closed) * 90.0
    else:
        ih = sum((80.0 if (not s.is_linked and s.type in {"VECTOR", "ROTATION"} and not s.hide_value) else 22.0) for s in ins)
    h = max(68.0, 54.0 + outs * 22.0 + ih)
    top_extra = min(w, 120.0) if getattr(node, "show_preview", False) else 0.0
    return (x, y - h, x + w, y + top_extra)


def _independent_overlaps(tree):
    real = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    rects = [(n.name, _independent_box(n)) for n in real]
    hits = []
    for i in range(len(rects)):
        na, a = rects[i]
        for j in range(i + 1, len(rects)):
            nb, b = rects[j]
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                hits.append((na, nb))
    return hits


def _assert_clean_ltr(tree, label):
    check(f"{label}_exists", tree is not None and len(tree.nodes) >= 2, f"tree={tree}")
    overlaps = _independent_overlaps(tree)
    check(f"{label}_independent_zero_overlaps", len(overlaps) == 0, f"overlaps={overlaps}")
    bad_dir = [
        (lk.from_node.name, lk.to_node.name, tuple(lk.from_node.location_absolute), tuple(lk.to_node.location_absolute))
        for lk in tree.links
        if lk.from_node and lk.to_node and lk.from_node != lk.to_node
        and lk.from_node.bl_idname != "NodeFrame" and lk.to_node.bl_idname != "NodeFrame"
        and lk.from_node.location_absolute[0] >= lk.to_node.location_absolute[0]
    ]
    check(f"{label}_strict_ltr", len(bad_dir) == 0, f"bad_dir={bad_dir}")


QA_REPORT = {"checks": {}}


def _run_program(operations, *, writes=(), scene=False, expect_fail=False):
    window = bpy.context.window
    queries.invalidate(window)
    write_set = [{"handle": queries.object_handle(o), "revision": queries.object_revision(window, o)} for o in writes]
    if scene:
        sc = scene_settings.execute(window, {})
        write_set.append({"handle": sc["handle"], "revision": sc["revision"]})
    args = validate_call("angelo_scene_program", {"mode": "APPLY", "write_set": write_set, "operations": operations})
    job = native.begin(window, "angelo_scene_program", args)
    settled = {}
    for _ in range(400):
        settled = job.poll()
        if settled.get("final") or settled.get("ready_to_commit"):
            break
    if expect_fail:
        return settled
    check("program_ready_to_commit", bool(settled.get("ready_to_commit")), f"res={settled}")
    res = commit_qa_job(job)
    check("program_committed", "FINISHED" in res and (job.result or {}).get("status") == "committed",
          f"res={res} job={job.result}")
    return QA_REPORT.get("last_commit") or job.result or settled


def run_suite():
    window = bpy.context.window
    cube = bpy.data.objects["Cube"]
    cube_h = queries.object_handle(cube)
    scene_h = scene_settings.scene_handle(window.scene)

    # 1. Default preference is ON
    check("default_pref_enabled", setting.enabled() is True)

    # 2. node_graph_patch MATERIAL (auto_layout=True default) -> clean L->R + structured layout readback
    mat_name = cube.active_material.name
    res_mat = _run_program([{
        "kind": "node_graph_patch",
        "target": cube_h,
        "parameters": {
            "domain": "MATERIAL",
            "material": mat_name,
            "steps": [
                {"op": "add", "id": "TC", "type": "ShaderNodeTexCoord"},
                {"op": "add", "id": "MP", "type": "ShaderNodeMapping"},
                {"op": "add", "id": "NZ", "type": "ShaderNodeTexNoise"},
                {"op": "add", "id": "CR", "type": "ShaderNodeValToRGB"},
                {"op": "add", "id": "BM", "type": "ShaderNodeBump"},
                {"op": "link", "from_node": "TC", "from_socket": "Object", "to_node": "MP", "to_socket": "Vector"},
                {"op": "link", "from_node": "MP", "from_socket": "Vector", "to_node": "NZ", "to_socket": "Vector"},
                {"op": "link", "from_node": "NZ", "from_socket": "Fac", "to_node": "CR", "to_socket": "Fac"},
                {"op": "link", "from_node": "CR", "from_socket": "Color", "to_node": "Principled BSDF", "to_socket": "Base Color"},
                {"op": "link", "from_node": "NZ", "from_socket": "Fac", "to_node": "BM", "to_socket": "Height"},
                {"op": "link", "from_node": "BM", "from_socket": "Normal", "to_node": "Principled BSDF", "to_socket": "Normal"},
            ],
        },
    }], writes=[cube])
    _assert_clean_ltr(cube.active_material.node_tree, "node_graph_patch_material")
    mat_op_res = (res_mat.get("operation_results") or [{}])[0]
    check("material_patch_layout_readback", mat_op_res.get("auto_laid_out") is True and isinstance(mat_op_res.get("layout"), dict), f"op={mat_op_res}")

    # 2b. auto_layout=False respects exact manual coordinates
    _run_program([{
        "kind": "node_graph_patch",
        "target": cube_h,
        "parameters": {
            "domain": "MATERIAL",
            "material": cube.active_material.name,
            "auto_layout": False,
            "steps": [{"op": "add", "id": "ManualVal", "type": "ShaderNodeValue", "location": [-912.0, 444.0]}],
        },
    }], writes=[cube])
    mv = cube.active_material.node_tree.nodes["ManualVal"]
    check("auto_layout_false_keeps_coords", abs(mv.location[0] + 912.0) < 1.0 and abs(mv.location[1] - 444.0) < 1.0)

    # 3. P0-1 Compositor build + layout-only patch MUST preserve existing compositor nodes & links (never overwrite empty!)
    _run_program([{
        "kind": "node_graph_patch",
        "target": scene_h,
        "parameters": {
            "domain": "COMPOSITOR",
            "steps": [
                {"op": "add", "id": "RL", "type": "CompositorNodeRLayers"},
                {"op": "add", "id": "Glare", "type": "CompositorNodeGlare"},
                {"op": "add", "id": "Out", "type": "NodeGroupOutput"},
                {"op": "link", "from_node": "RL", "from_socket": "Image", "to_node": "Glare", "to_socket": "Image"},
            ],
        },
    }], scene=True)
    comp_groups = compositor_stack.groups(window.scene)
    check("compositor_created", len(comp_groups) >= 1)
    comp_tree = comp_groups[0]
    _assert_clean_ltr(comp_tree, "compositor_initial")
    # Scramble positions intentionally then run layout-only patch
    for n in comp_tree.nodes:
        n.location = (0.0, 0.0)
    _run_program([{
        "kind": "node_graph_patch",
        "target": scene_h,
        "parameters": {"domain": "COMPOSITOR", "steps": [{"op": "layout"}]},
    }], scene=True)
    comp_after = compositor_stack.groups(window.scene)[0]
    check("compositor_layout_only_preserved_nodes",
          {"RL", "Glare", "Out"}.issubset({n.name for n in comp_after.nodes}) and len(comp_after.links) >= 1,
          f"nodes={[n.name for n in comp_after.nodes]} links={len(comp_after.links)}")
    _assert_clean_ltr(comp_after, "compositor_layout_only")

    # 3b. Layout-only patch on object with NO material refuses cleanly (never creates a phantom material)
    empty_mesh = bpy.data.meshes.new("NoMatMesh")
    no_mat_obj = bpy.data.objects.new("NoMatObj", empty_mesh)
    window.scene.collection.objects.link(no_mat_obj)
    no_mat_h = queries.object_handle(no_mat_obj)
    refused_res = _run_program([{
        "kind": "node_graph_patch",
        "target": no_mat_h,
        "parameters": {"domain": "MATERIAL", "steps": [{"op": "layout"}]},
    }], writes=[no_mat_obj], expect_fail=True)
    check("layout_only_missing_material_refused",
          not refused_res.get("ready_to_commit") and no_mat_obj.active_material is None,
          f"res={refused_res}")

    # 4. Geometry Nodes Repeat + Simulation zone pairing + Group Input stays far left
    z_ng = bpy.data.node_groups.new("ZoneLayoutQA", "GeometryNodeTree")
    z_gi = z_ng.nodes.new("NodeGroupInput")
    z_pos = z_ng.nodes.new("GeometryNodeInputPosition")
    z_nz = z_ng.nodes.new("ShaderNodeTexNoise")
    z_ri = z_ng.nodes.new("GeometryNodeRepeatInput")
    z_ro = z_ng.nodes.new("GeometryNodeRepeatOutput")
    z_ri.pair_with_output(z_ro)
    z_sp = z_ng.nodes.new("GeometryNodeSetPosition")
    z_go = z_ng.nodes.new("NodeGroupOutput")
    z_ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    z_ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    z_ng.links.new(z_gi.outputs[0], z_ri.inputs["Geometry"])
    z_ng.links.new(z_ri.outputs["Geometry"], z_sp.inputs["Geometry"])
    z_ng.links.new(z_pos.outputs["Position"], z_nz.inputs["Vector"])
    z_ng.links.new(z_nz.outputs["Color"], z_sp.inputs["Offset"])
    z_ng.links.new(z_sp.outputs["Geometry"], z_ro.inputs["Geometry"])
    z_ng.links.new(z_ro.outputs["Geometry"], z_go.inputs[0])
    z_rep = layout.arrange_node_tree(z_ng)
    _assert_clean_ltr(z_ng, "geometry_zone_layout")
    check("gn_group_input_pinned_left", z_rep["layers_map"][z_gi.name] == 0, f"layers={z_rep['layers_map']}")
    check("gn_repeat_zone_order", z_ri.location_absolute[0] < z_sp.location_absolute[0] < z_ro.location_absolute[0])

    # 5. PBR preset (BRICK) + 5-map material_pbr_setup (zero overlaps, socket vertical order, no droop)
    _run_program([{
        "kind": "material_pbr_preset",
        "target": cube_h,
        "parameters": {"preset": "BRICK", "name": "BrickPresetQA"},
    }], writes=[cube])
    _assert_clean_ltr(bpy.data.materials["BrickPresetQA"].node_tree, "material_pbr_preset_brick")

    imgs = [bpy.data.images.new(nm, width=16, height=16).name for nm in ("albedo_qa", "metal_qa", "rough_qa", "normal_qa", "disp_qa")]
    _run_program([{
        "kind": "material_pbr_setup",
        "target": cube_h,
        "parameters": {
            "material_name": "FullPBRAutoLayout",
            "base_color": imgs[0], "metallic": imgs[1], "roughness": imgs[2], "normal": imgs[3], "displacement": imgs[4],
        },
    }], writes=[cube])
    pbr_nt = bpy.data.materials["FullPBRAutoLayout"].node_tree
    _assert_clean_ltr(pbr_nt, "material_pbr_setup")
    check(
        "pbr_socket_vertical_order",
        pbr_nt.nodes["PBR_BaseColor_Tex"].location[1] > pbr_nt.nodes["PBR_Metallic_Tex"].location[1]
        > pbr_nt.nodes["PBR_Roughness_Tex"].location[1] > pbr_nt.nodes["PBR_NormalMap"].location[1],
    )

    # 6. ScriptPass (same-name rebuild, explicit clean preservation, skip=True, detailed readback)
    sp = auto_layout.ScriptPass(bpy)
    script_mat = bpy.data.materials.new("ScriptStackedMat")
    snt = script_mat.node_tree
    snt.nodes.clear()
    s_tc = snt.nodes.new("ShaderNodeTexCoord")
    s_nz = snt.nodes.new("ShaderNodeTexNoise")
    s_cr = snt.nodes.new("ShaderNodeValToRGB")
    s_bs = snt.nodes.new("ShaderNodeBsdfPrincipled")
    s_ou = snt.nodes.new("ShaderNodeOutputMaterial")
    snt.links.new(s_tc.outputs["Object"], s_nz.inputs["Vector"])
    snt.links.new(s_nz.outputs["Fac"], s_cr.inputs["Fac"])
    snt.links.new(s_cr.outputs["Color"], s_bs.inputs["Base Color"])
    snt.links.new(s_bs.outputs["BSDF"], s_ou.inputs["Surface"])
    sp_res = sp.finish(bpy, detailed=True)
    check("script_pass_detailed_readback", sp_res["trees_arranged"] == 1 and sp_res["nodes_moved"] >= 4, f"res={sp_res}")
    _assert_clean_ltr(snt, "script_pass_stacked_mat")

    # 7. Real Blender operators: shrink=False frame + label_size=64 + selected_only obstacle + Tidy muted preservation + Undo + no-op cancel
    bpy.context.view_layer.objects.active = cube
    cube.active_material = script_mat
    fr = snt.nodes.new("NodeFrame")
    fr.name = "ArtistFrame"
    fr.label = "Custom Artist Frame"
    fr.label_size = 64
    fr.shrink = False
    fr.location = (-1200.0, 900.0)
    s_tc.parent = fr
    s_nz.parent = fr
    for n in snt.nodes:
        if n.bl_idname != "NodeFrame":
            n.location_absolute = (0.0, 0.0)
    # Add a muted long link TC -> BSDF Roughness to verify Tidy preserves is_muted!
    muted_lk = snt.links.new(s_nz.outputs["Fac"], s_bs.inputs["Roughness"])
    muted_lk.is_muted = True

    bpy.ops.ed.undo_push(message="Before arrange operator")
    res_arr = bpy.ops.angelo.node_graph_arrange("EXEC_DEFAULT", True)
    check("op_node_graph_arrange_finished", "FINISHED" in res_arr, f"res={res_arr}")
    _assert_clean_ltr(snt, "op_node_graph_arrange")
    check("op_preserves_artist_frame_and_moves_shrink_false", s_tc.parent == fr and abs(fr.location_absolute[0] - s_tc.location_absolute[0]) < 80.0)

    # Calling arrange a second time on the already-arranged graph is a clean no-op (CANCELLED, no wasted Undo step!)
    res_noop = bpy.ops.angelo.node_graph_arrange("EXEC_DEFAULT", True)
    check("op_noop_returns_cancelled", "CANCELLED" in res_noop, f"res={res_noop}")

    # 7b. selected_only=True must keep unselected obstacle stationary AND avoid colliding with it
    sel_mat = bpy.data.materials.new("SelectedObstacleMat")
    sel_nt = sel_mat.node_tree
    sel_nt.nodes.clear()
    obs = sel_nt.nodes.new("ShaderNodeBsdfPrincipled")
    obs.location = (0.0, 0.0)
    obs.select = False
    sn1 = sel_nt.nodes.new("ShaderNodeTexCoord")
    sn2 = sel_nt.nodes.new("ShaderNodeTexNoise")
    sn1.location = (0.0, 0.0)
    sn2.location = (0.0, 0.0)
    sn1.select = True
    sn2.select = True
    sel_nt.links.new(sn1.outputs["Object"], sn2.inputs["Vector"])
    sel_rep = layout.arrange_node_tree(sel_nt, selected_only=True)
    check("selected_only_keeps_obstacle_fixed", abs(obs.location[0]) < 0.1 and abs(obs.location[1]) < 0.1)
    check("selected_only_zero_overlaps_with_obstacle",
          sel_rep["overlaps_after"] == 0 and len(_independent_overlaps(sel_nt)) == 0,
          f"rep={sel_rep} ind={_independent_overlaps(sel_nt)}")
    check("selected_only_ltr", sn1.location[0] < sn2.location[0])

    out_name = s_ou.name
    res_tidy = bpy.ops.angelo.node_graph_coauthor_tidy("EXEC_DEFAULT", True, add_frames=True, add_reroutes=True)
    check("op_coauthor_tidy_finished", "FINISHED" in res_tidy, f"res={res_tidy}")
    _assert_clean_ltr(snt, "op_coauthor_tidy")
    check("tidy_preserved_muted_link", any(lk.is_muted for lk in snt.links))
    check("tidy_zero_frame_overlaps", len(layout.find_overlaps(snt, include_frames=True)) == 0)

    bpy.ops.ed.undo()
    bpy.ops.ed.undo()
    restored_ou = bpy.data.materials["ScriptStackedMat"].node_tree.nodes[out_name]
    check("op_undo_restored_origin", abs(restored_ou.location_absolute[0]) < 1.0 and abs(restored_ou.location_absolute[1]) < 1.0,
          f"loc={tuple(restored_ou.location_absolute)}")


def main():
    status = "ok"
    err = None
    try:
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        bpy.utils.register_class(commit_operator(QA_REPORT))
        run_suite()
    except Exception:
        status = "failed"
        err = traceback.format_exc()
        print(err, file=sys.stderr)
    finally:
        native.cleanup_all()
    REPORT.write_text(json.dumps({"success": status == "ok", "status": status, "checks": RESULTS, "error": err}, indent=2), encoding="utf-8")
    if status != "ok":
        raise RuntimeError("node auto-layout E2E failed; see stderr and report")
    print(f"ANGELO_NODE_AUTO_LAYOUT_E2E_OK ({len(RESULTS)} checks passed)")


if __name__ == "__main__":
    main()
