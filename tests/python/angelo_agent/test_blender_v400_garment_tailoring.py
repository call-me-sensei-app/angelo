# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Angelo v4.0.0 garment tailoring, closures, darts, sizing & undersleeve.

Run via:
  Angelo --background --factory-startup --python tests/python/angelo_agent/test_blender_v400_garment_tailoring.py
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v400-tailoring-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    garment_clean_polish as polish,
    garment_interlining as il,
    garment_pattern_graph_ops as pgo,
    garment_pattern_sim as psim,
    garment_studio_pipeline as pipe,
    garment_studio_spec as spec,
    garment_undersleeve as uslv,
    ui,
)
from test_blender_cloth_refit import build_rigged_avatar  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "v400-garment-tailoring.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _run_suite():
    _clear_scene()
    body, arm = build_rigged_avatar("TailorHero", height=1.70, torso_rx=0.145, arm_angle_deg=38.0)
    bpy.context.view_layer.update()

    # 1. Studio TAILORED_BLAZER with S/M/L grading, lapels, collar stand, chest canvas & separate button closures
    blazer_s, rec_s = pipe.create_pattern_garment_obj(body, name="Blazer_S", block="TAILORED_BLAZER", armature_obj=arm, size_preset="S")
    blazer_l, rec_l = pipe.create_pattern_garment_obj(body, name="Blazer_L", block="TAILORED_BLAZER", armature_obj=arm, size_preset="L")
    meta_l = json.loads(str(blazer_l.data[spec.PATTERN_META_PROP]))
    pnames = tuple(meta_l.get("panel_names") or ())
    check("blazer_has_lapels_and_collar", all(p in pnames for p in ("Lapel_Left", "Lapel_Right", "Collar_Panel")), pnames)
    check("blazer_has_separate_buttons", len(meta_l.get("button_pairs") or ()) >= 2 and len(meta_l.get("closure_pairs") or ()) >= 2, meta_l.get("button_pairs"))
    check("blazer_has_interlining_vgroup", il.VGROUP_INTERLINING in blazer_l.vertex_groups and il.VGROUP_LAPEL in blazer_l.vertex_groups)
    check("blazer_size_grading_grows", blazer_l.dimensions.x > blazer_s.dimensions.x and blazer_l.dimensions.z >= blazer_s.dimensions.z,
          {"s": tuple(round(v, 4) for v in blazer_s.dimensions), "l": tuple(round(v, 4) for v in blazer_l.dimensions)})

    # Remove S blazer before draping L blazer so we test clean single-blazer drape + finalize
    bpy.data.objects.remove(blazer_s, do_unlink=True)
    drape_rec = pipe.sew_and_drape_garment(blazer_l, body, armature_obj=arm, sim_steps=48, transfer_weights=True)
    check("drape_exposes_warning_metrics",
          all(k in drape_rec for k in ("unclosed_seams", "spike_count", "unwelded_seam_pairs", "damage_report")),
          {k: drape_rec.get(k) for k in ("unclosed_seams", "spike_count", "unwelded_seam_pairs")})
    # P3: Studio drape MUST propagate interlining gsm_add into layer fabric GSM (> raw WOOL_GABARDINE 280 GSM)!
    blazer_gsm = float((drape_rec.get("layers") or [{}])[0].get("gsm", 0.0))
    check("studio_drape_propagates_interlining_gsm_add", blazer_gsm > 280.0, {"blazer_gsm": blazer_gsm})
    fin_rec = pipe.finalize_garment_quads(blazer_l, body)
    fin_meta = json.loads(str(blazer_l.data[spec.PATTERN_META_PROP]))
    check("finalize_preserves_button_closures_unwelded", len(fin_meta.get("button_pairs") or ()) >= 2, fin_meta.get("button_pairs"))
    check("finalize_exposes_warning_metrics",
          all(k in fin_rec for k in ("unwelded_seam_pairs", "max_unwelded_gap_mm", "spike_count", "damage_report")),
          {k: fin_rec.get(k) for k in ("unwelded_seam_pairs", "max_unwelded_gap_mm", "spike_count")})
    aud = polish.audit_garment_topology(blazer_l)
    check("blazer_finalized_clean_quads", aud["tris_raw"] == 0 and aud["ngons"] == 0 and aud["non_manifold_edges"] == 0, aud)
    # P1-9: Post-weld Studio re-drape on finalized blazer must succeed cleanly with zero out-of-range indices!
    n_blz = len(blazer_l.data.vertices)
    check("blazer_post_weld_meta_in_bounds",
          all(0 <= int(a) < n_blz and 0 <= int(b) < n_blz and int(a) != int(b) for a, b in (fin_meta.get("button_pairs") or ()))
          and all(0 <= int(k.split(",")[0]) < n_blz and 0 <= int(k.split(",")[1]) < n_blz
                  for k in (fin_meta.get("fold_edge_angles") or ())),
          {"n_verts": n_blz, "buttons": len(fin_meta.get("button_pairs") or ()), "folds": len(fin_meta.get("fold_edge_angles") or ())})
    re_drape = pipe.sew_and_drape_garment(blazer_l, body, armature_obj=arm, sim_steps=8, transfer_weights=False)
    check("blazer_post_weld_redrape_clean", re_drape.get("substeps_run", 0) >= 0, re_drape.get("substeps_run"))

    # 2. Honest seam welding: open 80 mm seam MUST leave seams_welded=False & preserve remaining_pairs; button NEVER welded!
    bm = bmesh.new()
    v0, v1 = bm.verts.new((0.0, -0.25, 1.0)), bm.verts.new((0.002, -0.25, 1.0))     # 2 mm button pair (must NOT weld!)
    v2, v3 = bm.verts.new((0.0, -0.25, 1.1)), bm.verts.new((0.003, -0.25, 1.1))     # 3 mm structural seam (MUST weld)
    v4, v5 = bm.verts.new((0.0, -0.25, 1.2)), bm.verts.new((0.080, -0.25, 1.2))     # 80 mm open seam (MUST stay open!)
    v6, v7, v10 = bm.verts.new((-0.05, -0.25, 1.0)), bm.verts.new((-0.05, -0.25, 1.1)), bm.verts.new((-0.05, -0.25, 1.2))
    v8, v9, v11 = bm.verts.new((0.14, -0.25, 1.0)), bm.verts.new((0.14, -0.25, 1.1)), bm.verts.new((0.14, -0.25, 1.2))
    bm.faces.new((v6, v0, v2, v7))
    bm.faces.new((v7, v2, v4, v10))
    bm.faces.new((v1, v8, v9, v3))
    bm.faces.new((v3, v9, v11, v5))
    w_mesh = bpy.data.meshes.new("HonestWeld_Mesh")
    bm.to_mesh(w_mesh)
    bm.free()
    w_obj = bpy.data.objects.new("HonestWeld", w_mesh)
    bpy.context.scene.collection.objects.link(w_obj)
    w_obj.data[spec.PATTERN_META_PROP] = json.dumps({
        "seam_pairs": [[0, 1], [2, 3], [4, 5]],
        "seam_pair_ids": ["btn_placket", "closed_side", "open_shoulder"],
        "sim_stitches": [[0, 1], [2, 3], [4, 5]],
        "stitch_rest": [0.002, 0.0, 0.0],
        "stitch_scale": [1.4, 1.0, 1.0],
        "stitch_seam_ids": ["btn_placket", "closed_side", "open_shoulder"],
        "stitch_kinds": ["BUTTON", "STITCH", "STITCH"],
        "button_pairs": [[0, 1]],
        "fold_edge_angles": {"2,4": 2.4, "3,5": 2.4, "2,3": 1.5},
        "fold_edge_weights": {"2,4": 12.0, "3,5": 14.0, "2,3": 10.0},
        "vert_puckering": {"2": 0.25, "3": 0.60, "5": 0.40},
        "seams_welded": False,
    })
    w_obj.data["angelo_fastener_pairs"] = json.dumps([{"button_vert": 0, "hole_vert": 1}])
    w_obj.vertex_groups.new(name=il.VGROUP_ANCHOR).add([6, 7], 0.4, "REPLACE")
    w_fin = pipe.finalize_garment_quads(w_obj, body, clean_fold_iters=0, recompute_seam_ao=False)
    w_meta = json.loads(str(w_obj.data[spec.PATTERN_META_PROP]))
    n_w = len(w_obj.data.vertices)
    w_fp = json.loads(str(w_obj.data["angelo_fastener_pairs"]))
    check("honest_weld_marks_false_when_open_pairs_remain",
          w_meta["seams_welded"] is False and len(w_meta["seam_pairs"]) == 1 and w_fin["unwelded_seam_pairs"] == 1
          and w_meta.get("seam_pair_ids") == ["open_shoulder"],
          {"meta": w_meta, "fin_unw": w_fin["unwelded_seam_pairs"], "welded": w_fin["seams_welded"]})
    check("honest_weld_never_welds_button_pair",
          w_fin["seams_welded"] == 1 and len(w_meta["button_pairs"]) == 1 and len(w_fp) == 1
          and all(0 <= int(p["button_vert"]) < n_w and 0 <= int(p["hole_vert"]) < n_w for p in w_fp)
          and len(w_meta["sim_stitches"]) == 2 and len(w_meta["stitch_rest"]) == 2
          and len(w_meta["stitch_scale"]) == 2 and len(w_meta["stitch_seam_ids"]) == 2
          and len(w_meta["stitch_kinds"]) == 2 and "_angelo_orig_vid" not in w_obj.data.attributes,
          {"welded_verts": w_fin["seams_welded"], "meta": w_meta, "fp": w_fp})
    # P1-9 + P2-13: Re-draping after partial weld (and even with an injected OOB seam pair) must never IndexError!
    w_redrape = pipe.sew_and_drape_garment(w_obj, body, sim_steps=6, transfer_weights=False)
    check("partial_weld_redrape_clean", w_redrape.get("substeps_run", 0) >= 0, w_redrape.get("substeps_run"))
    w_meta_oob = dict(w_meta)
    w_meta_oob["seam_pairs"] = list(w_meta["seam_pairs"]) + [[999, 1000]]
    w_obj.data[spec.PATTERN_META_PROP] = json.dumps(w_meta_oob)
    w_oob_res = pipe.sew_and_drape_garment(w_obj, body, sim_steps=4, transfer_weights=False)
    check("oob_seam_pair_never_indexerrors", w_oob_res.get("substeps_run", 0) >= 0, w_oob_res.get("substeps_run"))

    # 3. Pattern Graph TAILORED_JACKET with real geometric darts & non-welded front buttons + post-weld re-sim!
    jk_obj, _jk_res = pgo.execute_pattern_graph_op(
        bpy.context.scene, operation="PRESET_TEMPLATE", template="TAILORED_JACKET",
        name="PG_Jacket", body_obj=body, armature_obj=arm, mesh_resolution_mm=26.0,
        simulate=False, view_layer=bpy.context.view_layer,
    )
    jk_meta = json.loads(str(jk_obj.data[spec.PATTERN_META_PROP]))
    jk_obj.data["angelo_fastener_pairs"] = json.dumps(
        [{"button_vert": int(a), "hole_vert": int(b)} for a, b in (jk_meta.get("button_pairs") or ())]
    )
    n_jk_pre = len(jk_obj.data.vertices)
    check("pg_jacket_buttons_excluded_from_seam_pairs",
          len(jk_meta.get("button_pairs") or ()) >= 2
          and all(bp not in (jk_meta.get("seam_pairs") or ()) for bp in (jk_meta.get("button_pairs") or ())),
          {"buttons": len(jk_meta.get("button_pairs") or ()), "seams": len(jk_meta.get("seam_pairs") or ())})
    sim_jk = psim.simulate_pattern_graph_garment(
        jk_obj, body, bpy.context.scene, frames=20, substeps=3, iterations=5,
        weld_seams=True, check_display_surface=False, view_layer=bpy.context.view_layer,
    )
    check("pg_jacket_simulated_with_darts", sim_jk["frames_run"] > 0 and sim_jk["stitch_pair_count"] > 20, sim_jk["frames_run"])
    n_jk_post = len(jk_obj.data.vertices)
    jk_wres = sim_jk.get("weld_result") or {}
    jk_post_meta = json.loads(str(jk_obj.data[spec.PATTERN_META_PROP]))
    jk_post_fp = json.loads(str(jk_obj.data["angelo_fastener_pairs"]))
    n_sim_st = len(jk_post_meta.get("sim_stitches") or ())
    check("pg_jacket_post_weld_meta_exact_and_aligned",
          len(jk_wres.get("old_to_new") or ()) == n_jk_pre
          and all(0 <= int(nv) < n_jk_post for nv in jk_wres["old_to_new"])
          and "_angelo_orig_vid" not in jk_obj.data.attributes
          and len(jk_post_meta.get("button_pairs") or ()) >= 2
          and len(jk_post_fp) >= 2
          and len(jk_post_meta.get("fold_edge_angles") or ()) > 0
          and all(len(jk_post_meta.get(k) or ()) == n_sim_st
                  for k in ("stitch_rest", "stitch_scale", "stitch_seam_ids", "stitch_kinds"))
          and all(0 <= int(a) < n_jk_post and 0 <= int(b) < n_jk_post and int(a) != int(b)
                  for key in ("seam_pairs", "sim_stitches", "button_pairs") for a, b in (jk_post_meta.get(key) or ()))
          and all(0 <= int(k.split(",")[0]) < n_jk_post and 0 <= int(k.split(",")[1]) < n_jk_post
                  and int(k.split(",")[0]) != int(k.split(",")[1])
                  for k in (jk_post_meta.get("fold_edge_angles") or ()))
          and all(0 <= int(fp["button_vert"]) < n_jk_post and 0 <= int(fp["hole_vert"]) < n_jk_post
                  and int(fp["button_vert"]) != int(fp["hole_vert"]) for fp in jk_post_fp),
          {"pre_v": n_jk_pre, "post_v": n_jk_post, "welded_v": jk_wres.get("welded_verts"),
           "sim_stitches": n_sim_st, "buttons": len(jk_post_meta.get("button_pairs") or ()),
           "folds": len(jk_post_meta.get("fold_edge_angles") or ()), "fp": len(jk_post_fp)})
    sim_jk_resim = psim.simulate_pattern_graph_garment(
        jk_obj, body, bpy.context.scene, frames=6, substeps=2, iterations=4,
        weld_seams=True, check_display_surface=False, view_layer=bpy.context.view_layer,
    )
    check("pg_jacket_post_weld_resim_clean",
          sim_jk_resim["frames_run"] > 0 and sim_jk_resim["stitch_pair_count"] == n_sim_st,
          {"frames": sim_jk_resim["frames_run"], "stitches": sim_jk_resim["stitch_pair_count"]})

    # 4. Close-fitting Kimono Undersleeve (juban) + Kimono Jacket auto-inner-garment drape + Arm-Raise Correctives!
    bpy.data.objects.remove(blazer_l, do_unlink=True)
    bpy.data.objects.remove(w_obj, do_unlink=True)
    bpy.data.objects.remove(jk_obj, do_unlink=True)

    us_obj, us_rec = uslv.generate_undersleeve(
        body, side="BOTH", offset_mm=2.5, upper_ratio=0.0, lower_ratio=0.68, mask_skin=True, name="Kimono_Undersleeve",
    )
    check("undersleeve_created_weighted_and_tagged",
          us_obj is not None and us_rec["verts"] > 20 and us_rec["weights_copied"] > 20
          and bool(us_obj.get(uslv.INNER_GARMENT_PROP)) is True and us_rec["masked_body_verts"] > 0,
          us_rec)
    check("undersleeve_mask_modifier_installed_on_body",
          us_rec["mask_modifier"] in body.modifiers and body.modifiers[us_rec["mask_modifier"]].invert_vertex_group)

    kim_obj, kim_rec = pipe.create_pattern_garment_obj(body, name="Studio_Kimono", block="KIMONO_JACKET", armature_obj=arm)
    check("kimono_studio_draft_ok",
          kim_rec["block"] == "KIMONO_JACKET" and "angelo_vent" in kim_obj.vertex_groups and kim_rec["non_manifold_edges"] == 0,
          kim_rec)
    kim_drape = pipe.sew_and_drape_garment(kim_obj, body, armature_obj=arm, sim_steps=32, transfer_weights=True)
    check("kimono_drape_auto_discovers_undersleeve_obstacle",
          us_obj.name in (kim_drape.get("inner_garments_used") or ()),
          kim_drape.get("inner_garments_used"))

    corr_rec = uslv.bake_arm_raise_sleeve_correctives(
        kim_obj, body, arm, pose_ids=("arms_raised", "arm_overhead"), sim_steps=10,
        scene=bpy.context.scene, view_layer=bpy.context.view_layer,
    )
    sk = kim_obj.data.shape_keys
    check("arm_raise_correctives_baked_and_rest_zero",
          len(corr_rec["shape_keys"]) >= 2 and corr_rec["rest_values_zero"] is True
          and sk is not None and all(abs(float(sk.key_blocks[k].value)) < 1e-6 for k in corr_rec["shape_keys"]),
          corr_rec)
    check("new_studio_ops_registered",
          bool(bpy.ops.angelo.garment_generate_undersleeve.get_rna_type())
          and bool(bpy.ops.angelo.garment_bake_arm_correctives.get_rna_type()))


def main():
    try:
        _run_suite()
        state["success"] = True
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        print("ANGELO_V400_GARMENT_TAILORING_TEST_OK")
    except Exception:
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        traceback.print_exc()
        raise SystemExit(1)


if __name__ == "__main__":
    main()
