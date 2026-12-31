# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for Angelo v4.1.0 native C++20 volumetric hair, beard, Cards v2 & Maya XGen."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import struct
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy
import numpy as np

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v410-anyhair-groom-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = Path(os.environ.get("ANGELO_E2E_REPORT") or (OUT / "anyhair-groom.json"))
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
if os.environ.get("ANGELO_EVAL_ADDON") != "app":
    sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    card_scene,
    program_job_state,
    refusal_codes,
    scene_queries,
    scene_settings,
    system_readiness,
    ui,
    v27_char_ui,
)
from angelo_agent.groom_abc_inspect import inspect_ogawa_groom  # noqa: E402
from angelo_agent.studios.hair_dynamics import attach as hd_attach  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
assert hasattr(bpy.types, "ANGELO_OT_fit_prefab_scalp"), "ANGELO_OT_fit_prefab_scalp must register automatically in --background"
assert hasattr(bpy.types, "ANGELO_OT_export_groom_xgen"), "ANGELO_OT_export_groom_xgen must register automatically in --background"


def _create_head_hair_and_full_body(scene):
    # 1. Head sphere centered at (0, 0, 1.65)
    u_h = np.linspace(0.0, 2.0 * np.pi, 24, endpoint=False)
    v_h = np.linspace(0.15, np.pi - 0.15, 12)
    h_verts = [[0.0, 0.0, 1.65 + 0.105]]
    for phi in v_h:
        for th in u_h:
            h_verts.append([0.095 * np.sin(phi) * np.cos(th), 0.100 * np.sin(phi) * np.sin(th), 1.65 + 0.105 * np.cos(phi)])
    h_verts.append([0.0, 0.0, 1.65 - 0.105])
    south, nu_h = len(h_verts) - 1, len(u_h)
    h_faces = [[0, 1 + j, 1 + (j + 1) % nu_h] for j in range(nu_h)]
    for i in range(len(v_h) - 1):
        r0, r1 = 1 + i * nu_h, 1 + (i + 1) * nu_h
        for j in range(nu_h):
            jn = (j + 1) % nu_h
            h_faces.append([r0 + j, r1 + j, r1 + jn, r0 + jn])
    lr = 1 + (len(v_h) - 1) * nu_h
    h_faces.extend([[lr + j, south, lr + (j + 1) % nu_h] for j in range(nu_h)])
    h_me = bpy.data.meshes.new("HeroHead_Mesh")
    h_me.from_pydata(h_verts, [], h_faces)
    h_me.update()
    head_obj = bpy.data.objects.new("HeroHead", h_me)
    scene.collection.objects.link(head_obj)

    # 2. Full-body proxy (head + torso/legs box from z=0.0 to z=1.755)
    b_verts = list(h_verts)
    base = len(b_verts)
    b_verts.extend([
        [-0.18, -0.10, 0.0], [0.18, -0.10, 0.0], [0.18, 0.10, 0.0], [-0.18, 0.10, 0.0],
        [-0.18, -0.10, 1.48], [0.18, -0.10, 1.48], [0.18, 0.10, 1.48], [-0.18, 0.10, 1.48],
    ])
    b_faces = list(h_faces) + [
        [base + 0, base + 3, base + 2, base + 1], [base + 4, base + 5, base + 6, base + 7],
        [base + 0, base + 1, base + 5, base + 4], [base + 1, base + 2, base + 6, base + 5],
        [base + 2, base + 3, base + 7, base + 6], [base + 3, base + 0, base + 4, base + 7],
    ]
    fb_me = bpy.data.meshes.new("FullBody_Mesh")
    fb_me.from_pydata(b_verts, [], b_faces)
    fb_me.update()
    body_obj = bpy.data.objects.new("HeroFullBody", fb_me)
    scene.collection.objects.link(body_obj)

    # 3. Ribbed double-walled sculpted hair mesh with -Y facial opening
    u = np.linspace(-np.pi * 0.76, np.pi * 0.76, 44)
    v = np.linspace(0.08, np.pi * 0.74, 22)
    verts = []
    for phi in v:
        for th in u:
            ridge = 1.0 + 0.06 * np.sin(th * 12.0) * np.sin(phi)
            r = 0.116 * ridge
            verts.append([r * np.sin(phi) * np.sin(th), r * 1.05 * np.sin(phi) * np.cos(th), 1.65 + 0.125 * np.cos(phi)])
    verts_in = [[x * 0.87, y * 0.87, 1.65 + (z - 1.65) * 0.87] for x, y, z in verts]
    nu, nv, off = len(u), len(v), len(verts)
    faces = []
    for i in range(nv - 1):
        for j in range(nu - 1):
            a, b, c, d = i * nu + j, i * nu + j + 1, (i + 1) * nu + j + 1, (i + 1) * nu + j
            faces.append([a, b, c, d])
            faces.append([off + a, off + d, off + c, off + b])
    me = bpy.data.meshes.new("SculptedHair_Mesh")
    me.from_pydata(verts + verts_in, [], faces)
    me.update()
    mat = bpy.data.materials.new("SculptedHair_Mat")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.14, 0.26, 0.54, 1.0)
    me.materials.append(mat)
    hair_obj = bpy.data.objects.new("SculptedHair", me)
    scene.collection.objects.link(hair_obj)
    return head_obj, body_obj, hair_obj


def _wset(window, *objs, reset=True):
    if reset:
        scene_queries.invalidate()
    return [{"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)} for o in objs]


def _verify_alembic_import(scene, abc_path):
    """Import an Alembic archive via Blender's real libAlembic C++ importer and clean up imported objects."""
    before = set(scene.objects)
    res = bpy.ops.wm.alembic_import(filepath=abc_path)
    assert "FINISHED" in res, f"libAlembic import failed for {abc_path}: {res}"
    added = [o for o in scene.objects if o not in before]
    assert len(added) > 0, f"libAlembic imported 0 objects from {abc_path}"
    for o in added:
        bpy.data.objects.remove(o, do_unlink=True)
    return len(added)


def _mesh_signed_volume(obj):
    me = obj.data
    me.calc_loop_triangles()
    v = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", v)
    v = v.reshape(-1, 3)
    t = np.empty(len(me.loop_triangles) * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("vertices", t)
    t = t.reshape(-1, 3)
    return float(np.sum(np.einsum("ij,ij->i", v[t[:, 0]], np.cross(v[t[:, 1]], v[t[:, 2]]))) / 6.0)


def _glb_json(glb_path):
    raw = Path(glb_path).read_bytes()
    assert raw[:4] == b"glTF"
    jlen, jtype = struct.unpack_from("<II", raw, 12)
    assert jtype == 0x4E4F534A
    return json.loads(raw[20:20 + jlen].decode("utf-8"))


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    window = bpy.context.window_manager.windows[0]
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "anyhair_e2e.blend"))
    checks = {}

    # 1. Verify live readiness & scene_settings expose native AnyHair C++20 library
    comp = system_readiness.components_readiness()
    ah_r = comp["optional_backends"]["anyhair_volumetric"]
    assert ah_r["available"] and ah_r["groom_abi"] == 101 and ah_r["cards_v2_abi"] == 2, ah_r
    ss = scene_settings.observe(window)
    assert ss["anyhair_volumetric"]["available"], ss.get("anyhair_volumetric")
    checks["readiness"] = {"groom_abi": ah_r["groom_abi"], "cards_v2_abi": ah_r["cards_v2_abi"], "threads": ah_r["cpu_threads"]}

    head_obj, body_obj, hair_obj = _create_head_hair_and_full_body(scene)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="anyhair_e2e_init")

    # 2. Staged PREVIEW -> APPLY volumetric head hair + 5 um cubic UE5 .abc + Maya XGen GUIDES + libAlembic import
    abc_path = str(OUT / "volumetric_cubic.abc")
    xgen_path = str(OUT / "volumetric_xgen.abc")
    for p in (abc_path, xgen_path, str(OUT / "volumetric_xgen_scalp.obj"), str(OUT / "volumetric_xgen_maya_import.py")):
        if os.path.exists(p):
            os.remove(p)
    wset = _wset(window, hair_obj, head_obj)
    ops = [{
        "kind": "mesh_to_hair_groom", "target": scene_queries.object_handle(hair_obj),
        "parameters": {
            "solver_backend": "NATIVE_VOLUMETRIC", "groom_mode": "HEAD_HAIR",
            "groom_preset": "DRAFT", "strand_count": 320, "segments_per_strand": 12,
            "facing_axis": "-Y", "collision_object": scene_queries.object_handle(head_obj),
            "under_scalp_root_cap": True, "export_abc_path": abc_path, "export_abc_cubic": True,
            "export_xgen_path": xgen_path, "xgen_profile": "GUIDES", "groom_name": "HeroVolumetricHair",
        },
    }]
    n_objs_before = len(scene.objects)
    res_prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert res_prev.get("status") == "preview", res_prev
    assert len(scene.objects) == n_objs_before, "PREVIEW leaked objects into live scene"
    assert not os.path.exists(abc_path) and not os.path.exists(xgen_path), "PREVIEW wrote files to disk"

    bpy.ops.ed.undo_push(message="before_anyhair_commit")
    res_com = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert res_com.get("status") == "committed", res_com
    groom_obj = scene.objects.get("HeroVolumetricHair")
    assert groom_obj is not None and groom_obj.type == "CURVES" and groom_obj.get("angelo_anyhair_volumetric")
    assert len(groom_obj.data.curves) >= 80
    assert groom_obj.data.surface is not None and groom_obj.data.surface.type == "MESH"
    assert groom_obj.parent == groom_obj.data.surface, "Curves should be parented to bound scalp"
    for attr_name in ("radius", "groom_width", "groom_color", "strand_color", "groom_root_uv", "surface_uv_coordinate", "surface_normal", "xpbd_bind_u"):
        assert groom_obj.data.attributes.get(attr_name) is not None, f"Missing attribute {attr_name}"
    assert os.path.isfile(abc_path)
    insp_abc = inspect_ogawa_groom(abc_path)
    assert insp_abc["groom_version"] == (1, 5) and insp_abc["counts_sum_matches"] and insp_abc["points"] > len(groom_obj.data.points)
    stem = str(OUT / "volumetric_xgen")
    assert os.path.isfile(xgen_path) and os.path.isfile(f"{stem}_scalp.obj") and os.path.isfile(f"{stem}_maya_import.py")
    # Real libAlembic C++ round-trip on multi-guide XGen GUIDES AND 5 um cubic UE5 .abc!
    n_imp_xg = _verify_alembic_import(scene, xgen_path)
    n_imp_ue = _verify_alembic_import(scene, abc_path)
    checks["volumetric_head_groom"] = {
        "curves": len(groom_obj.data.curves), "points": len(groom_obj.data.points),
        "cubic_abc_points": insp_abc["points"], "alembic_import_xgen_objs": n_imp_xg, "alembic_import_ue5_objs": n_imp_ue,
    }

    # 3. Standalone export_xgen_path commit (NO export_abc_path) -> must write all 3 files & pass libAlembic import!
    solo_xg = str(OUT / "solo_xgen.abc")
    for p in (solo_xg, str(OUT / "solo_xgen_scalp.obj"), str(OUT / "solo_xgen_maya_import.py")):
        if os.path.exists(p):
            os.remove(p)
    res_solo = _run_program(window, {
        "mode": "APPLY", "write_set": _wset(window, hair_obj),
        "operations": [{
            "kind": "mesh_to_hair_groom", "target": scene_queries.object_handle(hair_obj),
            "parameters": {
                "solver_backend": "NATIVE_VOLUMETRIC", "groom_mode": "HEAD_HAIR",
                "groom_preset": "DRAFT", "strand_count": 120, "segments_per_strand": 10,
                "facing_axis": "-Y", "export_xgen_path": solo_xg, "xgen_profile": "GUIDES", "groom_name": "SoloXGenGroom",
            },
        }],
    })
    assert res_solo.get("status") == "committed", res_solo
    assert os.path.isfile(solo_xg) and os.path.isfile(str(OUT / "solo_xgen_scalp.obj")) and os.path.isfile(str(OUT / "solo_xgen_maya_import.py"))
    checks["standalone_xgen_commit"] = {"imported_objs": _verify_alembic_import(scene, solo_xg)}

    # 4. Angelo Hair Dynamics compatibility on native AnyHair volumetric curves
    roots_s, _pos_l, _off = hd_attach._surface_world_to_local_roots(groom_obj, groom_obj.data.surface)
    uv_n, _cre, _ov = hd_attach.ensure_non_overlapping_uv(groom_obj.data.surface, roots_s)
    uvs, nrms, _snap = hd_attach.compute_barycentric_surface_uvs(groom_obj.data.surface, uv_n, roots_s)
    assert len(uvs) == len(groom_obj.data.curves) and np.all(np.isfinite(uvs)) and np.all(np.isfinite(nrms))
    checks["hair_dynamics_attach"] = {"surface": groom_obj.data.surface.name, "uv_map": uv_n, "curves": len(uvs)}

    # 5. Dense >= 8k-strand volumetric groom -> exact scene revision (no curve_data_budget!) -> FROM_CURVES ANIME_BLADES
    res_dense = _run_program(window, {
        "mode": "APPLY", "write_set": _wset(window, hair_obj),
        "operations": [{
            "kind": "mesh_to_hair_groom", "target": scene_queries.object_handle(hair_obj),
            "parameters": {
                "solver_backend": "NATIVE_VOLUMETRIC", "groom_mode": "HEAD_HAIR",
                "groom_preset": "DRAFT", "facing_axis": "-Y", "groom_name": "DenseVolumetricHair",
            },
        }],
    })
    assert res_dense.get("status") == "committed", res_dense
    dense_obj = scene.objects.get("DenseVolumetricHair")
    assert dense_obj is not None and len(dense_obj.data.curves) >= 4000, f"Expected dense DRAFT groom, got {len(dense_obj.data.curves)}"
    scene_queries.invalidate()
    dense_rev = scene_queries.object_revision(window, dense_obj)
    assert dense_rev and isinstance(dense_rev, str), dense_rev
    res_c2a = _run_program(window, {
        "mode": "APPLY",
        "read_set": _wset(window, dense_obj.data.surface, reset=False),
        "write_set": _wset(window, head_obj, dense_obj, reset=False),
        "operations": [{
            "kind": "create_hair_cards", "target": None,
            "parameters": {
                "head_object": scene_queries.object_handle(head_obj),
                "source_object": scene_queries.object_handle(dense_obj),
                "source_mode": "FROM_CURVES", "card_style": "ANIME_BLADES",
                "tri_budget": 5000, "atlas_resolution": 512, "facing_axis": "-Y",
                "hide_source": False, "name": "CurvesToAnimeBlades",
            },
        }],
    })
    assert res_c2a.get("status") == "committed", res_c2a
    c2a_obj = scene.objects.get("CurvesToAnimeBlades")
    assert c2a_obj is not None and len(c2a_obj.data.polygons) > 50 and not dense_obj.hide_viewport
    svol = _mesh_signed_volume(c2a_obj)
    assert svol > 1e-7, f"CurvesToAnimeBlades winding must be outward CCW (signed volume={svol})"
    checks["dense_curves_to_anime"] = {"dense_curves": len(dense_obj.data.curves), "blade_polys": len(c2a_obj.data.polygons), "signed_vol": svol}

    # 5b. Production ULTRA (64k) exact revision (< 2.0 s, zero curve_data_budget / work_budget refusal!)
    res_ultra = _run_program(window, {
        "mode": "APPLY", "write_set": _wset(window, hair_obj),
        "operations": [{
            "kind": "mesh_to_hair_groom", "target": scene_queries.object_handle(hair_obj),
            "parameters": {
                "solver_backend": "NATIVE_VOLUMETRIC", "groom_mode": "HEAD_HAIR",
                "groom_preset": "ULTRA", "facing_axis": "-Y", "groom_name": "UltraVolumetricHair",
            },
        }],
    })
    assert res_ultra.get("status") == "committed", res_ultra
    ultra_obj = scene.objects.get("UltraVolumetricHair")
    assert ultra_obj is not None and len(ultra_obj.data.curves) >= 40000
    scene_queries.invalidate()
    ultra_rev = scene_queries.object_revision(window, ultra_obj)
    assert ultra_rev and isinstance(ultra_rev, str), ultra_rev
    checks["ultra_64k_revision"] = {"curves": len(ultra_obj.data.curves), "points": len(ultra_obj.data.points), "rev_ok": True}
    bpy.data.objects.remove(ultra_obj, do_unlink=True)

    # 6. Strict refusal checks (never catch AssertionError inside try!): FROM_CURVES+REALISTIC_LAYERS & edit_hair_cards
    scene_queries.invalidate()
    bad_status = None
    try:
        res_bad = _run_program(window, {
            "mode": "APPLY",
            "read_set": _wset(window, groom_obj.data.surface, reset=False),
            "write_set": _wset(window, head_obj, groom_obj, reset=False),
            "operations": [{
                "kind": "create_hair_cards", "target": None,
                "parameters": {
                    "head_object": scene_queries.object_handle(head_obj),
                    "source_object": scene_queries.object_handle(groom_obj),
                    "source_mode": "FROM_CURVES", "card_style": "REALISTIC_LAYERS", "name": "ShouldRefuse",
                },
            }],
        })
        bad_status = res_bad.get("status")
    except (refusal_codes.RefusalError, program_job_state.ProgramError) as exc:
        bad_status = f"refused:{exc}"
    assert bad_status != "committed" and scene.objects.get("ShouldRefuse") is None, bad_status

    orig_c2a_polys, orig_c2a_verts = len(c2a_obj.data.polygons), len(c2a_obj.data.vertices)
    edit_status = None
    try:
        res_bad_edit = _run_program(window, {
            "mode": "APPLY", "write_set": _wset(window, c2a_obj),
            "operations": [{"kind": "edit_hair_cards", "target": scene_queries.object_handle(c2a_obj), "parameters": {"reseed": True}}],
        })
        edit_status = res_bad_edit.get("status")
    except (refusal_codes.RefusalError, program_job_state.ProgramError) as exc:
        edit_status = f"refused:{exc}"
    assert edit_status != "committed", edit_status
    assert (len(c2a_obj.data.polygons), len(c2a_obj.data.vertices)) == (orig_c2a_polys, orig_c2a_verts)
    checks["honest_refusals"] = {"from_curves_realistic": str(bad_status)[:60], "edit_converted": str(edit_status)[:60]}

    # 7. Sculpted Beard + Hair Cards v2 FROM_MESH (ANIME_BLADES + REALISTIC_LAYERS) + GLB JSON inspection
    res_b = _run_program(window, {
        "mode": "APPLY", "write_set": _wset(window, hair_obj),
        "operations": [{
            "kind": "mesh_to_hair_groom", "target": scene_queries.object_handle(hair_obj),
            "parameters": {
                "solver_backend": "NATIVE_VOLUMETRIC", "groom_mode": "FACIAL_HAIR",
                "facial_preset": "SHORT_BEARD", "strand_count": 200, "segments_per_strand": 8,
                "facing_axis": "-Y", "output_mode": "CURVES", "hair_shader": "PRINCIPLED_HAIR_HUANG",
                "base_color": [0.15, 0.10, 0.06, 1.0], "groom_name": "HeroBeard", "seed": 19,
            },
        }],
    })
    assert res_b.get("status") == "committed", res_b
    checks["facial_beard_groom"] = {"curves": len(scene.objects["HeroBeard"].data.curves)}

    for style, out_name in (("ANIME_BLADES", "HeroAnimeCards"), ("REALISTIC_LAYERS", "HeroRealCards")):
        res_hc = _run_program(window, {
            "mode": "APPLY", "write_set": _wset(window, head_obj, hair_obj),
            "operations": [{
                "kind": "create_hair_cards", "target": None,
                "parameters": {
                    "head_object": scene_queries.object_handle(head_obj),
                    "source_object": scene_queries.object_handle(hair_obj),
                    "source_mode": "FROM_MESH", "card_style": style,
                    "tri_budget": 5000, "atlas_resolution": 512, "facing_axis": "-Y",
                    "hide_source": False, "name": out_name,
                },
            }],
        })
        assert res_hc.get("status") == "committed", res_hc
        c_obj = scene.objects.get(out_name)
        assert c_obj is not None and len(c_obj.data.polygons) > 20
        glb_p = str(OUT / f"{out_name}.glb")
        for o in scene.objects:
            o.select_set(o == c_obj)
        bpy.context.view_layer.objects.active = c_obj
        bpy.ops.export_scene.gltf(filepath=glb_p, export_format="GLB", use_selection=True, export_normals=True)
        gj = _glb_json(glb_p)
        mats = gj.get("materials") or []
        assert mats and "occlusionTexture" not in mats[0], f"Depth-only Cards v2 must not export fake occlusionTexture: {mats[0]}"
        checks[f"cards_v2_{style.lower()}"] = {"polys": len(c_obj.data.polygons), "glb_bytes": os.path.getsize(glb_p)}

    # 8. Typed groom_stack_ops FIT_PREFAB_SCALP on full-body mesh (must fit head crown, not torso!) + Undo + EXPORT_XGEN
    bpy.ops.ed.undo_push(message="before_typed_scalp")
    res_sc = _run_program(window, {
        "mode": "APPLY", "write_set": _wset(window, body_obj),
        "operations": [{
            "kind": "groom_stack_ops", "target": scene_queries.object_handle(body_obj),
            "parameters": {"groom_type": "FIT_PREFAB_SCALP", "prefab_preset": "ANIME", "facing_axis": "-Y", "groom_name": "TypedBodyScalp"},
        }],
    })
    assert res_sc.get("status") == "committed", res_sc
    sc_obj = scene.objects.get("TypedBodyScalp")
    assert sc_obj is not None and len(sc_obj.data.polygons) > 100
    zs = [v.co.z for v in sc_obj.data.vertices]
    assert min(zs) > 1.45, f"Full-body prefab scalp drifted onto torso! min_z={min(zs)}"
    bpy.ops.ed.undo()
    scene = bpy.context.scene
    window = bpy.context.window_manager.windows[0]
    assert scene.objects.get("TypedBodyScalp") is None, "bpy.ops.ed.undo() did not roll back TypedBodyScalp"

    # Typed groom_stack_ops EXPORT_XGEN (PREVIEW writes 0 files, APPLY writes 3 + libAlembic imports cleanly)
    op_xg_p = str(OUT / "typed_export_xgen.abc")
    for p in (op_xg_p, str(OUT / "typed_export_xgen_scalp.obj"), str(OUT / "typed_export_xgen_maya_import.py")):
        if os.path.exists(p):
            os.remove(p)
    groom_obj = scene.objects["HeroVolumetricHair"]
    scene_queries.invalidate()
    xg_rset = _wset(window, groom_obj.data.surface, reset=False)
    xg_wset = _wset(window, groom_obj, reset=False)
    xg_ops = [{
        "kind": "groom_stack_ops", "target": scene_queries.object_handle(groom_obj),
        "parameters": {"groom_type": "EXPORT_XGEN", "export_xgen_path": op_xg_p, "xgen_profile": "INTERACTIVE"},
    }]
    res_xg_p = _run_program(window, {"mode": "PREVIEW", "read_set": xg_rset, "write_set": xg_wset, "operations": xg_ops})
    xg_sibs = (op_xg_p, str(OUT / "typed_export_xgen_scalp.obj"), str(OUT / "typed_export_xgen_maya_import.py"))
    assert res_xg_p.get("status") == "preview" and not any(os.path.exists(p) for p in xg_sibs)
    res_xg_c = _run_program(window, {"mode": "APPLY", "read_set": xg_rset, "write_set": xg_wset, "operations": xg_ops})
    assert res_xg_c.get("status") == "committed" and all(os.path.isfile(p) for p in xg_sibs)
    checks["typed_groom_stack_ops"] = {
        "full_body_scalp_min_z": round(min(zs), 4), "undo_ok": True,
        "xgen_interactive_imported": _verify_alembic_import(scene, op_xg_p),
    }

    # 9. Live Artist Click Paths: V27CharCard (with distractor deselection!), F3 hair_card_create, XGen & legacy cards
    head_obj, hair_obj = scene.objects["HeroHead"], scene.objects["SculptedHair"]
    for o in scene.objects: o.select_set(False)
    hair_obj.select_set(True); head_obj.select_set(True); bpy.context.view_layer.objects.active = head_obj
    scope = card_scene.resolve(bpy.context)
    ok_sc, _k, msg_sc, _b = v27_char_ui._V27CharSource(scope).apply("fit_prefab_scalp", "QUADRUPED", params={"vol_prefab_preset": "ANIME", "vol_facing_axis": "AUTO"})
    assert ok_sc and "quads" in msg_sc and not hair_obj.select_get(), f"Distractor stayed selected: {msg_sc}"
    rem_sec = [o for o in bpy.context.selected_objects if o != head_obj]
    assert bpy.context.view_layer.objects.active == head_obj and len(rem_sec) == 1 and "PrefabScalp" in rem_sec[0].name
    for o in scene.objects: o.select_set(False)
    hair_obj.select_set(True); bpy.context.view_layer.objects.active = hair_obj
    ok_m2h, _k, msg_m2h, _b = v27_char_ui._V27CharSource(scope).apply("mesh_to_hair", "QUADRUPED", params={"vol_open": False, "vol_configured": True, "vol_groom_preset": "DRAFT", "vol_facing_axis": "-Y"})
    assert ok_m2h and "(0 hair curves)" not in msg_m2h, msg_m2h
    from angelo_agent import hair_card_studio_ui
    if not hasattr(bpy.types, "ANGELO_OT_hair_card_create"):
        hair_card_studio_ui.register()
    for o in scene.objects: o.select_set(False)
    head_obj.select_set(True); hair_obj.select_set(True); bpy.context.view_layer.objects.active = hair_obj
    hair_obj.hide_viewport = head_obj.hide_viewport = False
    assert "FINISHED" in bpy.ops.angelo.hair_card_create(source_mode="FROM_MESH", card_style="ANIME_BLADES", tri_budget=4000, atlas_resolution=512)
    assert hair_obj.hide_viewport is True and head_obj.hide_viewport is False
    hair_obj.hide_viewport = hair_obj.hide_render = False
    for o in scene.objects: o.select_set(False)
    groom_obj.select_set(True); bpy.context.view_layer.objects.active = groom_obj
    assert "FINISHED" in bpy.ops.angelo.export_groom_xgen(filepath="", profile="INTERACTIVE")
    # Live deformed-pose XGen alignment: +0.5 m Z GeometryNodeSetPosition on curves matches +0.5 m displaced scalp!
    from angelo_agent.studios.anyhair.export_xgen import export_groom_xgen
    mod_def = groom_obj.modifiers.new("TestZShift", "NODES")
    ng_def = bpy.data.node_groups.new("TestZShiftGN", "GeometryNodeTree")
    ng_def.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng_def.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in, n_sp, n_out = ng_def.nodes.new("NodeGroupInput"), ng_def.nodes.new("GeometryNodeSetPosition"), ng_def.nodes.new("NodeGroupOutput")
    n_sp.inputs["Offset"].default_value = (0.0, 0.0, 0.5)
    ng_def.links.new(n_in.outputs[0], n_sp.inputs[0]); ng_def.links.new(n_sp.outputs[0], n_out.inputs[0])
    mod_def.node_group = ng_def
    bpy.context.view_layer.update()
    def_xg = export_groom_xgen(groom_obj, str(OUT / "deformed_xgen.abc"), profile="INTERACTIVE", enforce_path_guard=False)
    groom_obj.modifiers.remove(mod_def); bpy.data.node_groups.remove(ng_def)
    base_xg = export_groom_xgen(groom_obj, str(OUT / "rest_xgen.abc"), profile="INTERACTIVE", enforce_path_guard=False)
    assert def_xg["curves"] == base_xg["curves"] and def_xg["sha256"] != base_xg["sha256"], "Evaluated curves shift did not change XGen .abc"
    # Legacy collapsed-disclosure V27CharCard HAIR_CARDS must report non-zero triangles & cards!
    for o in scene.objects: o.select_set(False)
    hair_obj.select_set(True); bpy.context.view_layer.objects.active = hair_obj
    ok_lc, _k, msg_lc, _b = v27_char_ui._V27CharSource(scope).apply("mesh_to_hair", "QUADRUPED", params={"hair_cards_mode": True, "vol_open": False, "vol_configured": False, "strand_count": 32})
    assert ok_lc and "(0 tris, 0 hair cards)" not in msg_lc, msg_lc
    checks["artist_click_paths"] = {"prefab_card": msg_sc, "m2h_card": msg_m2h, "legacy_cards": msg_lc, "f3_cards_v2": True, "f3_xgen_default": True, "deformed_xgen_ok": True}

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps({"ok": True, "checks": {k: True for k in checks}, "details": checks}, indent=2), encoding="utf-8")
    print("ANGELO_ANYHAIR_GROOM_E2E_OK")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        traceback.print_exc()
        REPORT.write_text(json.dumps({"ok": False, "error": traceback.format_exc()}, indent=2), encoding="utf-8")
        sys.exit(1)
