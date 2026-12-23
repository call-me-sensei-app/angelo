# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Mesh-to-Hair Groom (Tripo green-mannequin GLB -> Hair Curves, Hair Cards & Undo)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bmesh
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-mesh-to-hair-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "mesh-to-hair.json"

from angelo_agent import card_scene, scene_queries, scene_settings, ui, v27_char_ui  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _build_tripo_green_mannequin_hair_obj(scene, name="TripoHairBust", use_image_texture=False):
    """Build a fused green mannequin bust + long layered chestnut hair mesh (vertex-color or packed UV texture)."""
    bm = bmesh.new()
    # Cranium + neck + shoulders bust (chroma-key lime green).
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=14, radius=0.095)
    for v in bm.verts:
        v.co.y *= 1.08
        v.co.z = v.co.z * 1.15 + 0.22

    # Shoulders/torso below head.
    ret_s = bmesh.ops.create_uvsphere(bm, u_segments=22, v_segments=12, radius=0.12)
    for v in ret_s["verts"]:
        v.co.x *= 1.75
        v.co.y *= 0.85
        v.co.z = v.co.z * 0.95 - 0.02
    bust_faces = list(bm.faces)

    # Layered long hair shell wrapping crown, sides, and back over the shoulders.
    n_u, n_v = 26, 16
    grid = []
    for iu in range(n_u):
        ang = -0.32 * math.pi + (1.64 * math.pi) * (iu / float(n_u - 1))
        is_bang = math.sin(ang) < -0.25
        drop = 0.13 if is_bang else (0.33 + 0.05 * math.cos(2.0 * ang))
        row = []
        for iv in range(n_v):
            t = iv / float(n_v - 1)
            r = 0.018 + 0.105 * math.sin(min(1.0, t * 1.45) * 0.5 * math.pi)
            if t > 0.55:
                r += 0.048 * ((t - 0.55) / 0.45)
            wave = 0.012 * math.sin(t * 3.0 * math.pi + ang * 2.0) * t
            z = 0.345 - drop * (t ** 1.12)
            row.append(bm.verts.new(((r + wave) * math.cos(ang), (r + wave) * math.sin(ang), z)))
        grid.append(row)
    for iu in range(n_u - 1):
        for iv in range(n_v - 1):
            bm.faces.new((grid[iu][iv], grid[iu + 1][iv], grid[iu + 1][iv + 1], grid[iu][iv + 1]))

    uv_layer = bm.loops.layers.uv.new("UVMap")
    col_layer = bm.loops.layers.float_color.new("Col")
    bust_set = set(bust_faces)
    for f in bm.faces:
        if f in bust_set:
            for l in f.loops:
                l[uv_layer].uv = (0.25, 0.5)
                l[col_layer] = (0.22, 0.92, 0.22, 1.0)
        else:
            for l in f.loops:
                l[uv_layer].uv = (0.75, 0.5)
                l[col_layer] = (0.26, 0.14, 0.08, 1.0)

    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()

    if use_image_texture:
        # Packed 64x32 texture: left half = chroma-key lime green, right half = warm chestnut hair.
        img = bpy.data.images.new(f"{name}_Albedo", width=64, height=32, alpha=True)
        px = np.ones((32, 64, 4), dtype=np.float32)
        px[:, :32, :3] = (0.22, 0.92, 0.22)
        px[:, 32:, :3] = (0.26, 0.14, 0.08)
        img.pixels.foreach_set(px.ravel())
        img.pack()

        mat = bpy.data.materials.new(f"{name}_Mat")
        if mat.node_tree is None:
            mat.use_nodes = True
        nt = mat.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        me.materials.append(mat)

    obj = bpy.data.objects.new(name, me)
    scene.collection.objects.link(obj)
    return obj


def _build_separate_head_and_short_hair(scene):
    """Build an explicit target head mesh and separate sculpted short-hair cap."""
    bm_h = bmesh.new()
    bmesh.ops.create_uvsphere(bm_h, u_segments=20, v_segments=12, radius=0.10)
    for v in bm_h.verts:
        v.co.x += 0.85
        v.co.z = v.co.z * 1.15 + 0.22
    me_h = bpy.data.meshes.new("TargetHead_Mesh")
    bm_h.to_mesh(me_h)
    bm_h.free()
    head = bpy.data.objects.new("TargetHead", me_h)
    scene.collection.objects.link(head)

    bm_c = bmesh.new()
    bmesh.ops.create_uvsphere(bm_c, u_segments=20, v_segments=12, radius=0.118)
    drop = [f for f in bm_c.faces if f.calc_center_median().z < -0.02]
    bmesh.ops.delete(bm_c, geom=drop, context="FACES")
    for v in bm_c.verts:
        v.co.x += 0.85
        v.co.z = v.co.z * 1.18 + 0.235
    me_c = bpy.data.meshes.new("ShortHairCap_Mesh")
    bm_c.to_mesh(me_c)
    bm_c.free()
    cap = bpy.data.objects.new("ShortHairCap", me_c)
    scene.collection.objects.link(cap)
    return head, cap


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    window = bpy.context.window_manager.windows[0]
    tripo_obj = _build_tripo_green_mannequin_hair_obj(scene, "TripoHairBust")
    head_obj, cap_obj = _build_separate_head_and_short_hair(scene)
    bpy.ops.ed.undo_push(message="mesh_to_hair_init")

    scene_queries.invalidate()
    handles = {o.name: (scene_queries.object_handle(o), scene_queries.object_revision(window, o))
               for o in (tripo_obj, head_obj, cap_obj)}
    wset = [{"handle": h, "revision": r} for h, r in handles.values()]

    ops = [
        {"kind": "mesh_to_hair_groom", "target": handles["TripoHairBust"][0], "parameters": {
            "output_mode": "CURVES", "chroma_key_mode": "AUTO",
            "strand_count": 128, "segments_per_strand": 12, "macro_lock_count": 18,
            "child_multiplier": 6, "clump_strength": 0.55, "curl_amplitude": 0.008,
            "collision_margin": 0.004, "sample_albedo": True, "despill_strength": 0.9,
            "hair_shader": "PRINCIPLED_HAIR_HUANG", "simulate_dynamics": True, "sim_frames": 4,
            "keep_isolated_mesh": True, "hide_source_mesh": True,
            "groom_name": "TripoCleanHair", "seed": 19,
        }},
        {"kind": "mesh_to_hair_groom", "target": handles["ShortHairCap"][0], "parameters": {
            "scalp_object": handles["TargetHead"][0], "collision_object": handles["TargetHead"][0],
            "output_mode": "HAIR_CARDS", "chroma_key_mode": "OFF",
            "strand_count": 72, "segments_per_strand": 8, "macro_lock_count": 12,
            "card_width": 0.016, "hair_shader": "ANISOTROPIC_CARD",
            "groom_name": "ShortHairCards", "seed": 7,
        }},
    ]

    # 1. Strict PREVIEW isolation
    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert "TripoCleanHair" not in bpy.data.objects, "PREVIEW created live Hair Curves!"
    assert "ShortHairCards" not in bpy.data.objects, "PREVIEW created live Hair Cards!"
    assert not tripo_obj.hide_viewport, "PREVIEW hid live source mesh!"

    # 2. APPLY with 1-step Undo boundary
    bpy.ops.ed.undo_push(message="before_mesh_to_hair")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    live_curves = bpy.data.objects.get("TripoCleanHair")
    live_iso = bpy.data.objects.get("TripoCleanHair_IsolatedHair")
    live_mann = bpy.data.objects.get("TripoCleanHair_KeyedMannequin")
    live_cards = bpy.data.objects.get("ShortHairCards")
    live_src = bpy.data.objects.get("TripoHairBust")

    assert live_curves is not None and live_curves.type == "CURVES", f"Expected native CURVES object: {live_curves}"
    assert len(live_curves.data.curves) == 128, f"Expected 128 guide curves, got {len(live_curves.data.curves)}"
    assert "macro_lock_id" in live_curves.data.attributes
    assert "growth_zone_id" in live_curves.data.attributes
    assert "strand_color" in live_curves.data.attributes
    assert len(live_curves.data.materials) == 1
    assert any(n.type == "BSDF_HAIR_PRINCIPLED" for n in live_curves.data.materials[0].node_tree.nodes)
    assert "Angelo_MeshHair_Children" in live_curves.modifiers
    assert live_iso is not None and live_mann is not None, "Expected isolated hair & keyed mannequin meshes"
    assert live_src.hide_viewport is True, "Expected hide_source_mesh to hide source in viewport"

    # Evaluate GPU Geometry Nodes child-strand multiplier via Blender 5.3 depsgraph!
    deps = bpy.context.evaluated_depsgraph_get()
    eval_curves = live_curves.evaluated_get(deps)
    eval_curve_count = len(eval_curves.data.curves)
    assert eval_curve_count == 128 * 6, f"Expected 768 evaluated child curves, got {eval_curve_count}"
    # Verify evaluated child curves stay tightly bounded to the bust (catches GeoNodes CaptureAttribute socket drift).
    ev_pts = np.empty(len(eval_curves.data.points) * 3, dtype=np.float32)
    eval_curves.data.attributes["position"].data.foreach_get("vector", ev_pts)
    ev_xyz = ev_pts.reshape(-1, 3)
    assert float(np.abs(ev_xyz).max()) < 0.65, f"Evaluated child curves exploded out of bounds: {ev_xyz.min(axis=0)}..{ev_xyz.max(axis=0)}"

    # Verify despilled strand colors are warm brown (not green-screen!).
    col_buf = np.empty(128 * 4, dtype=np.float32)
    live_curves.data.attributes["strand_color"].data.foreach_get("color", col_buf)
    cols = col_buf.reshape(128, 4)
    assert float(cols[:, 0].mean()) > float(cols[:, 1].mean()), f"Hair color still green-shifted: {cols[:, :3].mean(axis=0)}"

    # Verify HAIR_CARDS output
    assert live_cards is not None and live_cards.type == "MESH"
    assert len(live_cards.data.polygons) == 72 * 7
    assert "UVMap" in live_cards.data.uv_layers
    assert "strand_color" in live_cards.data.color_attributes
    assert len(live_cards.data.materials) == 1

    res_curves = app["operation_results"][0]["mesh_to_hair"]
    res_cards = app["operation_results"][1]["mesh_to_hair"]
    assert res_curves["chroma_keyed"] is True
    assert res_curves["scalp_source"] == "chroma_key_mannequin"
    assert res_cards["scalp_source"] == "explicit_scalp"

    # 3. Verify 1-step Undo removes ALL created objects, curves, meshes, materials & restores hide_viewport
    bpy.ops.ed.undo()
    assert "TripoCleanHair" not in bpy.data.objects, "Undo left Hair Curves behind"
    assert "TripoCleanHair_IsolatedHair" not in bpy.data.objects, "Undo left isolated mesh behind"
    assert "TripoCleanHair_KeyedMannequin" not in bpy.data.objects, "Undo left mannequin mesh behind"
    assert "ShortHairCards" not in bpy.data.objects, "Undo left Hair Cards behind"
    assert bpy.data.objects["TripoHairBust"].hide_viewport is False, "Undo did not restore hide_viewport"

    # 4. Verify live V27CharCard mesh_to_hair action works directly on a packed-UV-texture Tripo GLB!
    scene = bpy.context.scene
    tex_bust = _build_tripo_green_mannequin_hair_obj(scene, "TripoTexturedBust", use_image_texture=True)
    vl = scene.view_layers[0]
    for o in scene.objects:
        o.select_set(False)
    tex_bust.select_set(True)
    vl.objects.active = tex_bust
    scope = card_scene.resolve(bpy.context)
    ok, _kind, msg, _body = v27_char_ui._V27CharSource(scope).apply(
        "mesh_to_hair", "QUADRUPED", params={"strand_count": 32, "child_mult": 4, "hair_cards_mode": False},
    )
    assert ok, f"V27CharCard mesh_to_hair failed on UV-textured Tripo bust: {msg}"
    tex_hair = bpy.data.objects.get("TripoTexturedBust_Hair")
    assert tex_hair is not None and tex_hair.type == "CURVES"
    assert tex_hair.get("angelo_scalp_source") == "chroma_key_mannequin"

    return {
        "evaluated_curves": eval_curve_count,
        "curves_result": res_curves,
        "cards_result": res_cards,
        "undo_clean": True,
        "card_textured_glb_ok": True,
    }


def main():
    try:
        res = run()
        REPORT.write_text(json.dumps({"success": True, **res}, indent=2), encoding="utf-8")
        print("ANGELO_MESH_TO_HAIR_TEST_OK", json.dumps(res))
    except Exception as exc:
        REPORT.write_text(json.dumps({"success": False, "error": str(exc), "tb": traceback.format_exc()}, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
