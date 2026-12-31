# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side adversarial verification suite for v4.1.0 Coupled 6-Group Hair Guide Cage."""

import suite_isolation  # noqa: F401

import json, math, subprocess, sys, types, unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts" / "addons_core" / "angelo_agent"
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))
sys.path.insert(0, str(ROOT / "scripts" / "angelo" / "i18n"))
sys.path.insert(0, str(HERE))

import scan as i18n_scan  # noqa: E402
from angelo_agent import (  # noqa: E402
    action_catalog, action_signature_card as asc, action_v400_registry as v400_reg,
    agent_catalog_examples, agent_discovery_guides as disc_guides, agent_discovery_guides_v400 as disc_v400,
    card_kit, external_direct_format, hair_card, hair_card_studio_spec as hc_spec,
    headless_mcp_contract as hmc, program_spec, refusal_codes, studio_profiles,
)
from angelo_agent.studios.hair_salon import (  # noqa: E402
    card_section as gc_card, compiler, guide_cage_math as gcm, guide_cage_overlap as gco, guide_cage_spec as gcs,
)
from test_native_scatter_card import VIEW  # noqa: E402


class _FakeHairSource:
    def __init__(self): self.calls, self.state = [], hair_card.Snapshot(names=("HeroHead",), mesh_count=1, character_only=True)
    def snapshot(self): return self.state
    def apply(self, action, options, _host): self.calls.append((action, dict(options))); return True, "ok"

class _FakeHost:
    def __init__(self): self.redraws, self.closed = 0, None
    def redraw(self): self.redraws += 1
    def close(self, reason): self.closed = reason


class TestHairGuideCage(unittest.TestCase):
    def test_no_numpy_ok_for_guide_cage_spec_and_card_modules(self):
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ROOT / 'scripts' / 'addons_core')!r}); "
            "from angelo_agent import hair_card, hair_card_sections, studio_profiles, action_signature_card, hair_card_studio_spec, agent_discovery_guides, headless_mcp_contract; "
            "from angelo_agent.studios.hair_salon import guide_cage_spec as gcs, spec, card_section, salon_plan; "
            "assert len(gcs.GUIDE_CAGE_GROUP_ORDER) == 6 and len(gcs.list_guide_cage_presets()) == 6; "
            "cfg, cl = gcs.validate_guide_cage_config({'part_x_mm': 999.0}); "
            "assert cfg['globals']['part_x_mm'] == 45.0 and 'globals.part_x_mm' in cl; "
            "p, _ = gcs.patch_guide_cage_config(cfg, {'group_visibility': {'前髪': False}}); "
            "assert p['groups']['BANGS']['visible'] is False; "
            "assert 'GUIDE_CAGE_INSPECT' in spec.HAIR_SALON_READ_ONLY_OPS"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_all_6_presets_compile_zero_overlap_anchored_roots_and_outward_oval(self):
        hf = compiler.default_head_frame()
        for preset in gcs.GUIDE_CAGE_PRESET_NAMES:
            comp = gcm.compile_guide_cage(preset=preset, head=hf)
            t = comp["telemetry"]
            self.assertEqual((t["total_guides"], t["visible_guides"], t["group_count"], t["overlap_violations_after"], t["surface_intersections"], t["scalp_profile_penetrations"]), (37, 37, 6, 0, 0, 0), preset)
            self.assertTrue(t["min_inter_layer_gap_mm"] > 2.5 and t["min_scalp_clearance_mm"] > 2.5 and t["max_root_kink_deg"] < 55.0 and t["min_frame_outward_dot"] > 0.65, preset)
            max_root_mm = max((float(np.sqrt(np.sum((gco.world_to_local(hf, g.points[:1])[0] / hf.radii) ** 2))) - 1.0) * float(np.mean(hf.radii)) * 1000.0 for g in comp["guides"])
            self.assertLess(max_root_mm, 16.0, f"{preset} detached floating root ({max_root_mm:.1f} mm)")
            self.assertTrue(t["baseline_delta_rms_mm"] == 0.0 if preset == "ANIME_BOB" else t["baseline_delta_rms_mm"] > 5.0, preset)
        c_oval, inward = gcm.compile_guide_cage({"profile": "OVAL"}, preset="ANIME_BOB", head=hf, include_baseline=False), 0
        for g in c_oval["guides"]:
            grid = gco._sweep_ring_points(hf, g); n, k, _ = grid.shape
            for i in range(n - 1):
                ctr = 0.5 * (g.points[i] + g.points[i + 1])
                for j in range(k):
                    p0, p1, p2, p3 = grid[i, j], grid[i, (j + 1) % k], grid[i + 1, (j + 1) % k], grid[i + 1, j]
                    if float(np.dot(np.cross(p1 - p0, p3 - p0), 0.25 * (p0 + p1 + p2 + p3) - ctr)) < 0.0: inward += 1
        self.assertEqual(inward, 0, f"OVAL profile has {inward} inward-facing quads")

    def test_full_3d_swept_ribbon_collision_and_extreme_configs(self):
        hf = compiler.default_head_frame()
        for label, preset, ov in (("ANIME_BOB", "ANIME_BOB", None), ("LONG_STRAIGHT", "LONG_STRAIGHT", None), ("wide_1.5x", "ANIME_BOB", {"globals": {"strand_width_scale": 1.5}})):
            comp = gcm.compile_guide_cage(ov, preset=preset, head=hf, include_baseline=False)
            hits, omap = gco._find_3d_swept_hits(comp["guides"], [gco._sweep_ring_points(hf, g) for g in comp["guides"]])
            self.assertEqual((hits, comp["telemetry"]["surface_intersections"]), (0, 0), f"{label}: {omap}")

        # Extreme stress configs (Astra counterexample, negative spacing, 2x head)
        for h_use, cfg in (
            (hf, {"part_x_mm": 45.0, "front_edge_mm": 22.0, "root_lift_pct": 45.0, "side_back_length_mm": 260.0, "layer_spacing_mm": 24.0, "samples_v": 36, "groups": {"SIDE_L1": {"count": 2}}}),
            (hf, {"layer_spacing_mm": -4.0}),
            (compiler.HeadFrame(center=hf.center, radii=hf.radii * 2.0, hu=hf.hu * 2.0), {"preset": "WOLF_SHAG"}),
        ):
            c = gcm.compile_guide_cage(cfg, head=h_use, include_baseline=False)
            self.assertEqual((c["telemetry"]["overlap_violations_after"], c["telemetry"]["scalp_profile_penetrations"]), (0, 0), cfg)

    def test_coupled_params_styled_visibility_invariance_and_bvh_eval(self):
        hf = compiler.default_head_frame()
        c_left, c_right = gcm.compile_guide_cage({"part_x_mm": -32.0}, head=hf, include_baseline=False), gcm.compile_guide_cage({"part_x_mm": 32.0}, head=hf, include_baseline=False)
        for gid in ("BANGS", "SIDE_L2", "BACK_L2"):
            self.assertLess(np.mean([g.root_xyz[0] for g in c_left["guides"] if g.group_id == gid]), np.mean([g.root_xyz[0] for g in c_right["guides"] if g.group_id == gid]) - 0.015)
        c_neg, c_pos = gcm.compile_guide_cage({"part_x_mm": -0.001}, head=hf, include_baseline=False), gcm.compile_guide_cage({"part_x_mm": 0.001}, head=hf, include_baseline=False)
        self.assertLess(max(float(np.linalg.norm(a.points - b.points, axis=1).max()) * 1000.0 for a, b in zip(c_neg["guides"], c_pos["guides"])), 0.5)
        c_low, c_high = gcm.compile_guide_cage({"front_edge_mm": -16.0}, head=hf, include_baseline=False), gcm.compile_guide_cage({"front_edge_mm": 16.0}, head=hf, include_baseline=False)
        for gid in ("BANGS", "SIDE_L1", "SIDE_L2"):
            self.assertGreater(float(np.linalg.norm(np.array([g.root_xyz for g in c_high["guides"] if g.group_id == gid]) - np.array([g.root_xyz for g in c_low["guides"] if g.group_id == gid]), axis=1).max()) * 1000.0, 3.0)
        c_flat, c_tall = gcm.compile_guide_cage({"root_lift_pct": 55.0}, head=hf, include_baseline=False), gcm.compile_guide_cage({"root_lift_pct": 165.0}, head=hf, include_baseline=False)
        self.assertGreater(max(float(g.points[:, 2].max()) for g in c_tall["guides"] if g.group_id in ("SIDE_L2", "BACK_L2")) - max(float(g.points[:, 2].max()) for g in c_flat["guides"] if g.group_id in ("SIDE_L2", "BACK_L2")), 0.008)
        c_short, c_long = gcm.compile_guide_cage({"side_back_length_mm": -60.0}, head=hf, include_baseline=False), gcm.compile_guide_cage({"side_back_length_mm": 140.0}, head=hf, include_baseline=False)
        for gid in ("SIDE_L1", "SIDE_L2", "BACK_L1", "BACK_L2"):
            self.assertGreater(c_long["telemetry"]["groups"][gid]["avg_length_mm"] - c_short["telemetry"]["groups"][gid]["avg_length_mm"], 120.0)
        self.assertLess(abs(c_long["telemetry"]["groups"]["BANGS"]["avg_length_mm"] - c_short["telemetry"]["groups"]["BANGS"]["avg_length_mm"]), 4.0)
        base, hid = gcm.compile_guide_cage(preset="ANIME_BOB", head=hf, include_baseline=False), gcm.compile_guide_cage({"group_visibility": {"BACK_L1": False}}, preset="ANIME_BOB", head=hf, include_baseline=False)
        tie_rec = {"steps": [{"step_id": "t1", "kind": "tie", "zone": "back", "anchor": "high_pony"}]}
        m_all = {g.lock_id: g.points for g in compiler.compile_salon_recipe(tie_rec, head=hf, precompiled_guides=gcm.guide_cage_to_salon_guides(base))["guides"] if g.visible}
        m_hid = {g.lock_id: g.points for g in compiler.compile_salon_recipe(tie_rec, head=hf, precompiled_guides=gcm.guide_cage_to_salon_guides(hid))["guides"] if g.visible}
        self.assertEqual((len(m_all), len(m_hid)), (37, 30))
        self.assertLess(max(float(np.linalg.norm(m_all[k] - m_hid[k], axis=1).max()) * 1000.0 for k in m_hid), 1e-6)
        rad_bump = float(np.max(hf.radii)) * 1.16
        def _sphere_clear(guides):
            for g in guides:
                for k in range(len(g.points)):
                    rel = g.points[k] - hf.center; d = float(np.linalg.norm(rel))
                    if 1e-6 < d < rad_bump + 0.006: g.points[k] = hf.center + rel * ((rad_bump + 0.0065) / d)
                g.root_xyz = g.points[0].copy()
        bvh_comp = gcm.compile_guide_cage(preset="ANIME_BOB", head=hf, include_baseline=False, scalp_clearance_fn=_sphere_clear, scalp_eval_fn=lambda pts_w: np.linalg.norm(pts_w - hf.center[None, :], axis=1) - rad_bump)
        self.assertEqual((bvh_comp["telemetry"]["scalp_clearance_provenance"], bvh_comp["telemetry"]["overlap_violations_after"], bvh_comp["telemetry"]["scalp_profile_penetrations"]), ("evaluated_bvh", 0, 0))
        self.assertGreater(bvh_comp["telemetry"]["min_scalp_clearance_mm"], 4.0)

    def test_adversarial_inverted_layers_and_overlap_toggle(self):
        hf = compiler.default_head_frame()
        inv_cfg = {"groups": {"SIDE_L1": {"radial_offset_mm": 20.0}, "SIDE_L2": {"radial_offset_mm": -8.0}, "BACK_L1": {"radial_offset_mm": 18.0}, "BACK_L2": {"radial_offset_mm": -8.0}}}
        off, on = gcm.compile_guide_cage({**inv_cfg, "auto_overlap_order": False}, head=hf, include_baseline=False), gcm.compile_guide_cage({**inv_cfg, "auto_overlap_order": True}, head=hf, include_baseline=False)
        self.assertTrue(off["telemetry"]["overlap_violations_after"] > 100 and on["telemetry"]["overlap_violations_after"] == 0 and on["telemetry"]["min_inter_layer_gap_mm"] > 2.5)

    def test_strict_spec_custom_baseline_and_hair_card_recipe(self):
        cfg, clamped = gcs.validate_guide_cage_config({"part_x_mm": -90.0, "groups": {"BANGS": {"sweep_deg": 120.0, "count": 99}}}, clamp_out_of_range=True)
        self.assertEqual((cfg["globals"]["part_x_mm"], cfg["groups"]["BANGS"]["sweep_deg"], cfg["groups"]["BANGS"]["count"]), (-45.0, 45.0, 12))
        self.assertIn("globals.part_x_mm", clamped)
        for bad in ({"part_x_mm": 10 ** 400}, {"part_x_mm": float("nan")}, {"part_x_mm": float("inf")}, {"part_x_mm": float("-inf")}, {"part_x": -20.0}, {"part_x_mm": -10.0, "globals": {"part_x_mm": 10.0}}, {"groups": {"UNKNOWN_PART": {"visible": False}}}):
            with self.assertRaises(ValueError): gcs.validate_guide_cage_config(bad)
        with self.assertRaisesRegex(ValueError, "part_x_mm"): gcs.validate_guide_cage_config({"part_x": -20.0})
        with self.assertRaises(ValueError): gcs.validate_guide_cage_config({"part_x_mm": 80.0}, clamp_out_of_range=False)
        hf = compiler.default_head_frame()
        h_cfg, _ = gcs.validate_guide_cage_config({"preset": "HIME_CUT", "baseline_preset": "HIME_CUT", "part_x_mm": 20.0})
        h_rst, _ = gcs.patch_guide_cage_config(h_cfg, {"reset_to_baseline": True})
        self.assertEqual((h_rst["preset"], h_rst["baseline_preset"], gcm.compile_guide_cage(h_rst, head=hf, include_baseline=True)["telemetry"]["baseline_delta_rms_mm"]), ("HIME_CUT", "HIME_CUT", 0.0))
        p1, _ = gcs.patch_guide_cage_config(cfg, {"group_visibility": {"横髪2": False}, "layer_spacing_mm": 6.0})
        p2, _ = gcs.patch_guide_cage_config(p1, {"reset_to_baseline": True})
        self.assertTrue((not p1["groups"]["SIDE_L2"]["visible"]) and p2["groups"]["SIDE_L2"]["visible"] and p2["globals"]["layer_spacing_mm"] == 0.0)
        comp = compiler.compile_salon_recipe({"base_hair": {"mode": "GUIDE_CAGE"}, "guide_cage": {"preset": "LONG_STRAIGHT", "part_x_mm": -12.0, "layer_spacing_mm": 4.0}, "steps": [{"step_id": "tie_half", "kind": "tie", "zone": "back", "anchor": "half_up", "group": "group:half"}, {"step_id": "bun_half", "kind": "bun", "zone": "group:half", "anchor": "half_up", "turns": 2.4, "extensions": 4}, {"step_id": "pin_gold", "kind": "ornament", "anchor": "half_up", "ornament_kind": "HAIRPIN"}]}, head=hf)
        self.assertTrue(comp["guide_cage_telemetry"]["overlap_violations_after"] == 0 and "cameras" in compiler.emit_stylized_hair_spec(comp, head_object="AnimeHead") and len(hc_spec.validate_recipe(compiler.emit_hair_card_studio_recipe(comp))["layers"]) >= 4)

    def test_typed_numeric_schemas_preview_write_guards_and_real_compaction(self):
        scn = "scn:" + "a" * 32 + ":1"
        head_h = "obj:" + "b" * 32 + ":1"
        cage_h = "obj:" + "c" * 32 + ":1"
        for op in (
            {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "COMPILE", "head_object": head_h, "base_hair": {"samples_v": 18}, "anchors": {"a1": {"az": 180.0, "el": 40.0}}, "steps": [{"step_id": "b1", "kind": "bun", "zone": "top", "anchor": "half_up", "turns": 2.4}]}},
            {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "PATCH_STEP", "target": cage_h, "patch_action": "ADD", "step": {"step_id": "br1", "kind": "braid", "zone": "back", "anchor": "half_up", "looseness": 0.35}}},
            {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "BLOW_DRY", "target": cage_h, "airflow_dir": [-1.0, 0.3, 0.0], "airflow_origin": [0.2, -0.1, 1.6]}},
            {"kind": "stylized_hair_spec", "target": None, "parameters": {"target_root": cage_h, "patch_ops": json.dumps([{"op": "update_lock", "lock_id": "cage_bangs_00", "shift_mm": [0, 0, 5]}])}},
        ):
            vop = action_catalog.validate_operation(op)
            if op["kind"] == "stylized_hair_spec":
                self.assertEqual(action_catalog.written_references(vop, validated=True), (cage_h,))

        for bad_prog in (
            {"operations": [{"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_BUILD", "head_object": head_h, "target": cage_h}}]},
            {"operations": [{"kind": "create_hair_cards", "target": None, "parameters": {"head_object": head_h, "source_object": cage_h, "source_mode": "FROM_CURVES", "hide_source": True}}]},
        ):
            with self.assertRaisesRegex(ValueError, "write set"):
                program_spec.validate_program({"mode": "PREVIEW", "read_set": [{"handle": scn, "revision": "1"}, {"handle": head_h, "revision": "1"}, {"handle": cage_h, "revision": "1"}], "write_set": [{"handle": scn, "revision": "1"}], **bad_prog})
        program_spec.validate_program({"mode": "PREVIEW", "read_set": [{"handle": scn, "revision": "1"}, {"handle": head_h, "revision": "1"}, {"handle": cage_h, "revision": "1"}], "write_set": [{"handle": scn, "revision": "1"}], "operations": [{"kind": "create_hair_cards", "target": None, "parameters": {"head_object": head_h, "source_object": cage_h, "source_mode": "FROM_CURVES", "hide_source": False}}]})

        def queue(context, operation, **params):
            return v400_reg._validate_and_queue_staged(context, {
                "kind": "hair_salon_ops", "target": scn, "parameters": {"operation": operation, **params},
            })

        cage_stub = {gcs.HAIR_GUIDE_CAGE_PROP: "{}"}
        class _Obj(dict):
            def __init__(self, name, otype, props=None): super().__init__(props or {}); self.name, self.type = name, otype
            def __bool__(self): return True
        head_o, existing_c = _Obj("AnimeHead", "MESH"), _Obj("ExistingCage", "EMPTY", cage_stub)
        scene_stub = types.SimpleNamespace(objects={"AnimeHead": head_o, "Camera": _Obj("Camera", "CAMERA"), "UnrelatedEmpty": _Obj("UnrelatedEmpty", "EMPTY"), "ExistingCage": existing_c})
        base_ctx = types.SimpleNamespace(scene=scene_stub, extras={}, aliases={}, objects={head_h: head_o, cage_h: existing_c}, written_objects=set(), scene_written=False)
        for bad_params in ({"operation": "GUIDE_CAGE_BUILD", "head_object": "AnimeHead", "root_name": "AnimeHead"}, {"operation": "GUIDE_CAGE_BUILD", "head_object": "AnimeHead", "root_name": "UnrelatedEmpty"}, {"operation": "GUIDE_CAGE_BUILD", "target": "Camera"}, {"operation": "GUIDE_CAGE_BUILD", "target": "UnrelatedEmpty"}, {"operation": "COMPILE", "target": cage_h, "root_name": "OtherSalonRoot"}):
            with self.assertRaises(refusal_codes.RefusalError, msg=f"PREVIEW must refuse {bad_params}"): v400_reg._validate_and_queue_staged(base_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": bad_params})
        with self.assertRaises(refusal_codes.RefusalError) as miss_cm: queue(base_ctx, "GUIDE_CAGE_BUILD", head_object="MissingHead")
        self.assertEqual(miss_cm.exception.code, "STALE_DEPENDENCY")
        st_head, st_cage = _Obj("__angelo_copy_a137dead_AnimeHead", "MESH"), _Obj("__angelo_copy_a137dead_ExistingCage", "EMPTY", cage_stub)
        stage_sc, live_names = types.SimpleNamespace(objects={st_head.name: st_head, st_cage.name: st_cage}), {head_h: "AnimeHead", cage_h: "ExistingCage"}
        st_ctx = types.SimpleNamespace(scene=stage_sc, live_scene=scene_stub, extras={"live_names": dict(live_names)}, aliases={}, objects={head_h: st_head, cage_h: st_cage}, written_objects=set(), scene_written=False)
        r_hdl = queue(st_ctx, "GUIDE_CAGE_BUILD", head_object=head_h, alias="hair")
        self.assertEqual((r_hdl["estimated"]["will_create"], st_ctx.extras["v400_planned_aliases"].get("hair")), (["AnimeHead_HairGuideCage"], "AnimeHead_HairGuideCage"))
        # Authorized reuse of staged clone ExistingCage succeeds with will_create=[] (both live_scene and stage-only!)
        for lsc in (scene_stub, None):
            ctx_ok = types.SimpleNamespace(scene=stage_sc, live_scene=lsc, extras={"live_names": dict(live_names)}, aliases={}, objects={head_h: st_head, cage_h: st_cage}, written_objects=set(), scene_written=False)
            r_reuse = queue(ctx_ok, "GUIDE_CAGE_BUILD", target=cage_h, root_name="ExistingCage", alias="reused_cage")
            self.assertEqual(r_reuse["estimated"]["will_create"], [])
            v400_reg._validate_and_queue_staged(ctx_ok, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "$reused_cage", "guide_cage": {"part_x_mm": 8.0}}})
            r_comp = queue(ctx_ok, "COMPILE", target=cage_h, root_name="ExistingCage")
            self.assertEqual(r_comp["estimated"]["will_create"], [])
            self.assertRaises(refusal_codes.RefusalError, queue, ctx_ok, "GUIDE_CAGE_PATCH", target="$reused_cage")
            self.assertRaises(refusal_codes.RefusalError, queue, ctx_ok, "GUIDE_CAGE_BUILD", head_object=head_h, root_name="ExistingCage")
        from angelo_agent import program_names as pnames
        mk_ctx = lambda sc=stage_sc, lsc=scene_stub, ex=None, al=None, ob=None, og=None: types.SimpleNamespace(
            scene=sc, live_scene=lsc, extras=(ex if ex is not None else {}), aliases=(al if al is not None else {}),
            objects=(ob if ob is not None else {}), originals=(og if og is not None else {}), written_objects=set(), scene_written=False,
        )
        col_ctx = mk_ctx(ex={"live_names": dict(live_names), pnames.CLAIMS: {"__angelo_name_1": "Mannequin"}}, al={"$form": _Obj("__angelo_name_1", "MESH"), "$cam": _Obj("CamAlias", "CAMERA"), "pup": "Angelo_Puppet25D"}, ob={head_h: st_head})
        self.assertEqual(queue(col_ctx, "GUIDE_CAGE_BUILD", root_name="NewStyle", alias="ExistingCage")["estimated"]["will_create"], ["NewStyle"])
        self.assertEqual(queue(col_ctx, "GUIDE_CAGE_BUILD", head_object="$form")["estimated"]["will_create"], ["Mannequin_HairGuideCage"])
        for bad_al in ({"operation": "GUIDE_CAGE_BUILD", "target": "$cam"}, {"operation": "COMPILE", "target": "$form"}, {"operation": "GUIDE_CAGE_BUILD", "head_object": "$pup"}, {"operation": "GUIDE_CAGE_BUILD", "target": "$pup"}):
            with self.assertRaises(refusal_codes.RefusalError):
                v400_reg._validate_and_queue_staged(col_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": bad_al})
        from angelo_agent.studios.hair_salon.spec import HAIR_SALON_PROP
        for props in ({HAIR_SALON_PROP: "{}"}, cage_stub):
            saved_cards = _Obj("Saved", "EMPTY", props)
            saved_cards.children = []
            saved_ctx = mk_ctx(ob={cage_h: saved_cards}, og={cage_h: saved_cards})
            self.assertRaises(refusal_codes.RefusalError, queue, saved_ctx, "ZONE_DYE", target=cage_h)
        # A fresh cards-only Salon root cannot receive cage actions.
        ch_ctx = mk_ctx(ex={"live_names": dict(live_names)}, ob={cage_h: st_cage}, og={cage_h: existing_c})
        queue(ch_ctx, "COMPILE", root_name="Aux", emit_target="HAIR_CARDS", guide_cage_preset="HIME_CUT", alias="follow")
        self.assertEqual(ch_ctx.extras["v400_planned_alias_kinds"]["follow"], "hair_cards_only")
        v400_reg._validate_and_queue_staged(ch_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "PATCH_STEP", "target": "$follow", "emit_target": "HAIR_CARDS", "patch_action": "ADD", "step": {"step_id": "s1", "kind": "tie", "zone": "top", "anchor": "crown_top"}, "alias": "follow_cards"}})
        for bad_follow in ({"operation": "GUIDE_CAGE_PATCH", "target": "$follow", "guide_cage": {"part_x_mm": 12}}, {"operation": "GUIDE_CAGE_BUILD", "target": "$follow"}, {"operation": "ZONE_DYE", "target": "$follow", "dye_zone": "WHOLE"}, {"operation": "ZONE_DYE", "target": "$follow_cards", "dye_zone": "WHOLE"}):
            with self.assertRaises(refusal_codes.RefusalError):
                v400_reg._validate_and_queue_staged(ch_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": bad_follow})
        queue(ch_ctx, "COMPILE", root_name="StyBase", preset="HALF_UP_BUN", alias="sty_base")
        queue(ch_ctx, "COMPILE", target="$sty_base", emit_target="HAIR_CARDS", alias="sty_cards")
        queue(ch_ctx, "ZONE_DYE", target="$sty_cards", dye_zone="WHOLE")
        queue(ch_ctx, "COMPILE", target="$follow", emit_target="STYLIZED_HAIR", alias="follow_mesh")
        queue(ch_ctx, "COMPILE", target="$follow", emit_target="HAIR_CARDS", alias="follow_cards2")
        queue(ch_ctx, "ZONE_DYE", target="$follow_cards2", dye_zone="WHOLE")
        queue(ch_ctx, "GUIDE_CAGE_BUILD", root_name="GuidesOnlyCage", emit_mode="GUIDES_ONLY", alias="go")
        queue(ch_ctx, "BLOW_DRY", target="$go", emit_mode="BOTH")
        v400_reg._validate_and_queue_staged(ch_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "PATCH_STEP", "target": "$go", "emit_mode": "BOTH", "patch_action": "ADD", "step": {"step_id": "s2", "kind": "tie", "zone": "top", "anchor": "crown_top"}}})
        self.assertRaises(refusal_codes.RefusalError, queue, ch_ctx, "ZONE_DYE", target="$go", dye_zone="WHOLE")
        queue(ch_ctx, "COMPILE", target="$go", guide_cage_preset="HIME_CUT", alias="go_mesh")
        queue(ch_ctx, "ZONE_DYE", target="$go_mesh", dye_zone="WHOLE")
        # A cards-only publish preserves live geometry and steps.
        go_h, go_live = "obj:" + "d" * 32 + ":1", _Obj("LiveGO", "EMPTY", {gcs.HAIR_GUIDE_CAGE_PROP: json.dumps({"emit_mode": "GUIDES_ONLY"})})
        go_ctx = mk_ctx(sc=types.SimpleNamespace(objects={"LiveGO": go_live}), lsc=types.SimpleNamespace(objects={"LiveGO": go_live}), ex={"live_names": {go_h: "LiveGO"}}, ob={go_h: go_live}, og={go_h: go_live})
        self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target=go_h, dye_zone="WHOLE")
        queue(go_ctx, "COMPILE", target=go_h, emit_target="HAIR_CARDS", alias="go_hc")
        self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target="$go_hc", dye_zone="WHOLE")
        queue(go_ctx, "GUIDE_CAGE_PATCH", target=go_h, emit_mode="BOTH")
        queue(go_ctx, "COMPILE", target=go_h, emit_target="HAIR_CARDS")
        queue(go_ctx, "ZONE_DYE", target=go_h, dye_zone="WHOLE")
        v400_reg._validate_and_queue_staged(go_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_PATCH", "target": go_h, "group_visibility": {g: False for g in gcs.GUIDE_CAGE_GROUP_ORDER}}})
        self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target=go_h, dye_zone="WHOLE")
        all_off = dict.fromkeys(gcs.GUIDE_CAGE_GROUP_ORDER, False)
        queue(go_ctx, "GUIDE_CAGE_PATCH", target=go_h, guide_cage_preset="HIME_CUT")
        queue(go_ctx, "ZONE_DYE", target=go_h)
        queue(go_ctx, "GUIDE_CAGE_PATCH", target=go_h, emit_mode="GUIDES_ONLY", group_visibility=all_off)
        for patch in ({"emit_mode": "BOTH"},
                      {"guide_cage": {"group_visibility": {"BANGS": True}}, "group_visibility": {"SIDE_L1": False}},
                      {"guide_cage": {"reset_to_baseline": True}, "reset_to_baseline": False}):
            queue(go_ctx, "GUIDE_CAGE_PATCH", target=go_h, **patch)
            self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target=go_h)
        queue(go_ctx, "GUIDE_CAGE_PATCH", target=go_h, steps=[{"step_id": "bun1", "kind": "bun", "zone": "top", "anchor": "half_up"}])
        queue(go_ctx, "ZONE_DYE", target=go_h)
        queue(go_ctx, "PATCH_STEP", target=go_h, patch_action="UNTIE", step_id="bun1")
        self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target=go_h)
        hidden = {"group_visibility": all_off}
        queue(go_ctx, "COMPILE", root_name="FreshOff", guide_cage=hidden, alias="fresh_off")
        self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target="$fresh_off")
        for target in (go_h, "$fresh_off"):
            with self.assertRaisesRegex(refusal_codes.RefusalError, "Unknown salon step_id"):
                queue(go_ctx, "PATCH_STEP", target=target, patch_action="REMOVE", step_id="no_such_step")
            queue(go_ctx, "PATCH_STEP", target=target, patch_action="ADD", step={"kind": "cut"})
            self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target=target)
            queue(go_ctx, "COMPILE", target=target, preset="HALF_UP_BUN", steps=[], guide_cage=hidden)
            queue(go_ctx, "ZONE_DYE", target=target)
            queue(go_ctx, "PATCH_STEP", target=target, patch_action="UNTIE_ALL")
            self.assertRaises(refusal_codes.RefusalError, queue, go_ctx, "ZONE_DYE", target=target)
        queue(go_ctx, "GUIDE_CAGE_PATCH", target=go_h, guide_cage={"groups": {"BANGS": {"visible": False}}, "group_visibility": {"BANGS": True}})
        queue(go_ctx, "ZONE_DYE", target=go_h)
        queue(go_ctx, "GUIDE_CAGE_BUILD", root_name="TopOv", guide_cage=hidden, group_visibility={"BANGS": False}, alias="top_ov")
        queue(go_ctx, "ZONE_DYE", target="$top_ov")
        v400_reg._validate_and_queue_staged(ch_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_PATCH", "target": cage_h, "alias": "patched", "guide_cage": {"part_x_mm": 5}}})
        self.assertEqual(ch_ctx.extras["v400_planned_aliases"]["patched"], "ExistingCage")
        self.assertEqual(queue(ch_ctx, "COMPILE", target="$patched", root_name="ExistingCage")["estimated"]["will_create"], [])
        cr_ctx = mk_ctx(ex={"v400_planned_aliases": {"crowd_head": "Mannequin"}})
        self.assertEqual(queue(cr_ctx, "GUIDE_CAGE_BUILD", target="$crowd_head")["estimated"]["will_create"], ["Mannequin_HairGuideCage"])
        self.assertRaises(refusal_codes.RefusalError, queue, cr_ctx, "COMPILE", target="$crowd_head")
        ren_ctx = mk_ctx(ex={"renames": {head_h: "NewHead", cage_h: "NewCage"}}, ob={head_h: st_head, cage_h: st_cage}, og={head_h: head_o, cage_h: existing_c})
        self.assertEqual(queue(ren_ctx, "GUIDE_CAGE_BUILD", head_object=head_h)["estimated"]["will_create"], ["NewHead_HairGuideCage"])
        self.assertEqual(queue(ren_ctx, "GUIDE_CAGE_BUILD", target=cage_h, root_name="NewCage", alias="rc")["estimated"]["will_create"], [])
        self.assertEqual(queue(ren_ctx, "COMPILE", target="$rc", root_name="NewCage")["estimated"]["will_create"], [])
        for ren_bad in ("NewCage", "ExistingCage"):
            with self.assertRaises(refusal_codes.RefusalError): v400_reg._validate_and_queue_staged(mk_ctx(ex={"renames": {cage_h: "NewCage"}}, ob={cage_h: st_cage}, og={cage_h: existing_c}), {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_BUILD", "root_name": ren_bad}})
        scene_stub.objects["NewHead_HairGuideCage"] = _Obj("NewHead_HairGuideCage", "EMPTY", cage_stub)
        with self.assertRaises(refusal_codes.RefusalError): v400_reg._validate_and_queue_staged(mk_ctx(ex={"renames": {head_h: "NewHead"}}, ob={head_h: st_head}, og={head_h: head_o}), {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_BUILD", "head_object": head_h}})
        del scene_stub.objects["NewHead_HairGuideCage"]
        scene_stub.objects["Mannequin_HairGuideCage"] = _Obj("Mannequin_HairGuideCage", "EMPTY", cage_stub)
        for bad_mc in (mk_ctx(ex={pnames.CLAIMS: {"__angelo_name_1": "Mannequin"}}, al={"$form": _Obj("__angelo_name_1", "MESH")}), mk_ctx(ex={"v400_planned_aliases": {"form": "Mannequin"}})):
            self.assertRaises(refusal_codes.RefusalError, queue, bad_mc, "GUIDE_CAGE_BUILD", target="$form")
        del scene_stub.objects["Mannequin_HairGuideCage"]
        for bad_op in ("GUIDE_CAGE_BUILD", "COMPILE"):
            with self.assertRaises(refusal_codes.RefusalError): v400_reg._validate_and_queue_staged(col_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": bad_op, "root_name": "ExistingCage"}})
        v400_reg._validate_and_queue_staged(st_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "$hair", "guide_cage": {"part_x_mm": -15.0}}})
        res_4v = v400_reg._validate_and_queue_staged(st_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW", "target": "$hair", "alias": "ro_sheet", "output_path": "sheet.png"}})
        self.assertTrue(res_4v["external_effects"] and "ro_sheet" not in st_ctx.extras["v400_planned_aliases"])
        st_ctx.track_id = "t1"
        with self.assertRaises(refusal_codes.RefusalError): v400_reg.v400_apply_scene_or_create_kernel(st_ctx, {"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_INSPECT"}})
        hf = compiler.default_head_frame()
        for preset, ov in (("LONG_STRAIGHT", {"profile": "OVAL"}), ("HIME_CUT", {"profile": "OVAL"}), ("LONG_STRAIGHT", {"root_lift_pct": 165.0}), ("ANIME_BOB", {"root_lift_pct": 165.0}), ("SHORT_LAYERED", {"strand_width_scale": 1.5}), ("WOLF_SHAG", {"strand_width_scale": 1.5})):
            r = gcm.compile_guide_cage(ov, preset=preset, head=hf, include_baseline=False)
            self.assertTrue((r["telemetry"]["overlap_violations_after"], r["telemetry"]["surface_intersections"]) == (0, 0) and r["telemetry"]["max_root_kink_deg"] < 55.0 and r["telemetry"]["min_frame_outward_dot"] > 0.65 and max((float(np.sqrt(np.sum((gco.world_to_local(hf, g.points[:1])[0] / hf.radii) ** 2))) - 1.0) * float(np.mean(hf.radii)) * 1000.0 for g in r["guides"]) < 16.0, (preset, ov))
        self.assertLess(gcm.compile_guide_cage({"strand_width_scale": 1.8, "volume_pct": 141.0, "layer_spacing_mm": 16.5, "root_lift_pct": 60.0}, preset="SHORT_LAYERED", head=hf, include_baseline=False)["telemetry"]["max_root_kink_deg"], 80.0)
        g0 = r["guides"][0]; g_tw = gcm.CageGuide(**{**g0.__dict__, "twist_rad": np.full(len(g0.points), math.pi * 0.5)})
        self.assertGreater(float(np.max(np.linalg.norm(gco._sweep_ring_points(hf, g_tw) - gco._sweep_ring_points(hf, g0), axis=-1))), 0.005)
        self.assertAlmostEqual(gco.audit_swept_geometry(hf, [g_tw])["min_frame_outward_dot"], 0.0)
        g_tw.twist_rad[:] = math.pi
        self.assertLess(gco.audit_swept_geometry(hf, [g_tw])["min_frame_outward_dot"], -0.65)
        t10 = {"visible_guides": 37, "overlap_violations_after": 0, "surface_intersections": 0, "scalp_profile_penetrations": 0, "min_surface_gap_mm": 1.2, "min_scalp_clearance_mm": 3.4, "max_root_kink_deg": 42.1, "baseline_delta_rms_mm": 0.0, "audited_strand_count": 45, "telemetry_source": "post_salon_guides"}
        self.assertEqual(external_direct_format._compact_live_receipt_row({"kind": "hair_salon_ops", "ok": True, "details": {"root_object": "Cage_Bob", "head_object": "AnimeHead", "preset": "ANIME_BOB", "emit_mode": "BOTH", "revision": 1, "guide_curve_count": 37, "lock_mesh_count": 37, "telemetry": t10}})["details"]["telemetry"], t10)
        # Commit hooks preserve identity and roll back both new and overwritten sheets.
        import tempfile
        from angelo_agent import v400_live_commit_hooks as hooks
        with self.assertRaises(refusal_codes.RefusalError) as ua_cm: hooks.apply_v400_live_hooks({"v400_live_ops": [{"operation": {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_PATCH", "target": "$follow"}}}]}, types.SimpleNamespace(objects={"$follow": existing_c}), {}, {}, lambda *a, **kw: None, [], {}, lambda *a: None, lambda *a: None)
        self.assertEqual(ua_cm.exception.code, "STALE_DEPENDENCY")
        orig_west, dup_west = _Obj("West", "EMPTY", cage_stub), _Obj("__angelo_name_dup", "EMPTY", cage_stub)
        al_map, ex_mem = {"$twin": dup_west}, {"memberships": {"$twin": ["Characters"]}, "v400_live_ops": [{"operation": {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_BUILD", "target": "$twin", "alias": "latest"}}}]}
        orig_disp = v400_reg.dispatch_v400_live; v400_reg.dispatch_v400_live = lambda _c, _o: {"ok": True, "root_object": "West", "_live_root_obj": dup_west}
        try: hooks.apply_v400_live_hooks(ex_mem, types.SimpleNamespace(objects={"West": orig_west}), {}, al_map, lambda *a, **kw: None, [], {}, lambda _o, a, _s, r: a.get(r), lambda *a: None)
        finally: v400_reg.dispatch_v400_live = orig_disp
        self.assertTrue(al_map["latest"] is dup_west and ex_mem["memberships"]["$latest"] == ["Characters"])
        with tempfile.TemporaryDirectory() as td:
            p_old, p_new, restored, undo_j = Path(td) / "sheet_old.png", Path(td) / "sheet_new.png", [], []
            p_old.write_bytes(b"OVERWRITTEN"); p_new.write_bytes(b"NEW_PNG")
            def _restore_old(): p_old.write_bytes(b"OLD_PNG"); restored.append(True)
            def _fake_exec(_ctx, _op): _ctx.disk_journal.extend((_restore_old, str(p_new))); return {"ok": True, "details": {"output_path": str(p_old)}}
            ex = {"v400_live_ops": [{"operation": {"kind": "hair_salon_ops", "target": None, "parameters": {"operation": "GUIDE_CAGE_RENDER_4VIEW"}}}]}
            orig_exec = v400_reg.dispatch_v400_live; v400_reg.dispatch_v400_live = _fake_exec
            try: hooks.apply_v400_live_hooks(ex, types.SimpleNamespace(objects=[]), {}, {}, lambda *a, **kw: None, undo_j, {}, lambda *a: None, lambda *a: None)
            finally: v400_reg.dispatch_v400_live = orig_exec
            for fn in reversed(undo_j): fn()
            self.assertTrue(p_old.read_bytes() == b"OLD_PNG" and not p_new.exists() and restored)

    def test_phase_b_atomic_rollback_and_override_isolation(self):
        import contextlib
        # Simulated Blender harness verifying hair_lock_patch Phase-B rollback across 2nd mesh write, spec write & copy-assign failures!
        from angelo_agent import hair_lock_patch as hlp
        class _FD:
            def __init__(self, nm, pts, users=1, edit=False): self.name, self.pts, self.users, self.is_editmode, self.materials = nm, list(pts), users, edit, []
            def update(self): pass
            def copy(self): cp = _FD(self.name + "_cp", self.pts, users=0); fake_meshes.append(cp); return cp
        class _FO(dict):
            __hash__ = object.__hash__
            def __init__(self, nm, tp, data=None, props=None, fail_key=None, fail_data=False):
                super().__init__(props or {}); self.name, self.type, self._data, self.parent, self.children_recursive, self._fk, self._fd = nm, tp, data, None, [], fail_key, fail_data
            @property
            def data(self): return self._data
            @data.setter
            def data(self, v):
                if self._fd: raise RuntimeError("copy_assign_boom")
                if self._data is not None: self._data.users = max(0, self._data.users - 1)
                self._data = v
                if v is not None: v.users += 1
            def __setitem__(self, k, v):
                if k == self._fk: raise RuntimeError(f"prop_boom:{k}")
                super().__setitem__(k, v)
        class _FBM:
            fail_target = None
            def __init__(self): self._pts = []
            def from_mesh(self, m): self._pts = list(m.pts)
            def to_mesh(self, m):
                if m is _FBM.fail_target: raise RuntimeError("to_mesh_boom")
                m.pts = list(self._pts)
            def free(self): pass
        class _Mat:
            def determinant(self): return 0.0
        fake_meshes, fake_objs, purged_ids = [], [], set()
        def _purge(d):
            if d is None: return
            self.assertNotIn(id(d), purged_ids, f"double-purge freed datablock {getattr(d, 'name', d)}")
            if d in fake_meshes and getattr(d, "users", 0) == 0: fake_meshes.remove(d); purged_ids.add(id(d))
        def _rm_objs(obs, *, strict=False, **_kw):
            for o in obs:
                if getattr(o, "_fail_rm", False):
                    if strict: raise RuntimeError("remove_boom")
                    continue
                if o in fake_objs: fake_objs.remove(o)
                if o.data is not None: o.data.users = max(0, o.data.users - 1); _purge(o.data)
        class _ObjColl(list):
            def new(self, n, m): o = _FO(n, "MESH", m); self.append(o); return o
            def get(self, n): return next((o for o in self if o.name == n), None)
            def link(self, o):
                if o not in self: self.append(o)
            def unlink(self, o):
                if getattr(o, "_fail_rm", False): raise RuntimeError("unlink_boom")
                if o in self: self.remove(o)
            def __contains__(self, item): return any(o.name == item for o in self) if isinstance(item, str) else super().__contains__(item)
        fake_objs = _ObjColl(); sc_col = types.SimpleNamespace(objects=fake_objs)
        fake_bpy = types.SimpleNamespace(data=types.SimpleNamespace(objects=fake_objs, meshes=types.SimpleNamespace(remove=_purge)), types=types.SimpleNamespace(Operator=object), props=types.SimpleNamespace(**{k: (lambda *a, **kw: None) for k in ("EnumProperty", "StringProperty", "BoolProperty", "FloatProperty", "IntProperty")}))
        fake_bmesh, built_cnt = types.SimpleNamespace(new=_FBM), [0]
        fake_gcsn = types.SimpleNamespace(is_in_scene=lambda o, s: o in fake_objs, is_owned_child=lambda o, n: True, owned_children_in_scene=lambda r, s: list(r.children_recursive), assert_no_shared_collection_mutation=lambda *a, **k: None, is_linked_in_other_scene=lambda *a: False, _purge_orphan_data=_purge, remove_objects_and_orphan_data=_rm_objs, CAGE_UID_PROP="angelo_hair_cage_uid", OWNER_UID_PROP="angelo_hair_owner_uid", ensure_root_uid=lambda r: "u1")
        fake_ops = types.SimpleNamespace(_build_strand_quad_mesh=lambda n, g, **_k: (built_cnt.__setitem__(0, built_cnt[0] + 1), m := _FD(n, [tuple(p) for p in g.points], users=0), fake_meshes.append(m))[1])
        spec0 = {"layers": [{"name": "L2", "locks": [{"id": "a", "points_xyz": [[0, 0, 0], [0, 0, 1]]}, {"id": "b", "points_xyz": [[1, 0, 0], [1, 0, 1]]}, {"id": "c", "points_xyz": [[2, 0, 0], [2, 0, 1]]}]}], "bone_chains": [{"chain_id": "HairBone_b", "lock_id": "b", "joints_xyz": []}, {"chain_id": "HairBone_c", "lock_id": "c", "joints_xyz": []}]}
        sc = types.SimpleNamespace(collection=sc_col, objects=fake_objs)
        mod_keys = ("bpy", "bmesh", "mathutils", "angelo_agent.anime_char_common", "angelo_agent.studios.hair_salon.guide_cage_scene", "angelo_agent.studios.hair_salon.ops", "angelo_agent.studios.hair_salon.guide_cage_ops", "angelo_agent.studios.hair_salon.guide_cage_bl_ops")
        saved = {k: sys.modules.get(k) for k in mod_keys}
        fake_gcops = types.SimpleNamespace(_last={}, last_receipt=lambda: dict(fake_gcops._last), apply_guide_cage_op=lambda c, p: fake_gcops._last)
        sys.modules.update({"bpy": fake_bpy, "bmesh": fake_bmesh, "mathutils": types.SimpleNamespace(Vector=tuple, Matrix=object), "angelo_agent.anime_char_common": types.SimpleNamespace(LANDMARK_PROP="angelo_head_landmarks"), "angelo_agent.studios.hair_salon.guide_cage_scene": fake_gcsn, "angelo_agent.studios.hair_salon.ops": fake_ops, "angelo_agent.studios.hair_salon.guide_cage_ops": fake_gcops})
        try:
            def _mk_root(fail_key=None, fail_data=False, edit_b=False, shared_a=False, bad_cage=None, fail_rm_c=False):
                fake_meshes.clear(); fake_objs.clear(); purged_ids.clear(); _FBM.fail_target = None; built_cnt[0] = 0
                ma, mb, mc = _FD("ma", [(0, 0, 0)], users=2 if shared_a else 1), _FD("mb", [(1, 0, 0)], edit=edit_b), _FD("mc", [(2, 0, 0)])
                fake_meshes.extend([ma, mb, mc])
                oa, ob, oc = _FO("R_a", "MESH", ma, {"angelo_hair_lock_id": "a"}, fail_data=fail_data), _FO("R_b", "MESH", mb, {"angelo_hair_lock_id": "b"}), _FO("R_c", "MESH", mc, {"angelo_hair_lock_id": "c"})
                r = _FO("R", "EMPTY", props={"angelo_hair_spec_json": json.dumps(spec0), gcs.HAIR_GUIDE_CAGE_PROP: bad_cage if bad_cage is not None else "{}"}, fail_key=fail_key)
                for _o in (oa, ob, oc): _o.parent, _o.users_collection = r, [sc_col]
                oc._fail_rm = fail_rm_c; r.matrix_world, r.children_recursive = _Mat(), [oa, ob, oc]; fake_objs.extend([r, oa, ob, oc]); return r, oa, ob, oc, ma, mb, mc
            # 1. Batch-wide Edit Mode preflight (0 temp meshes) + malformed cage JSON rejection (incl. add-only!)
            r, oa, ob, oc, ma, mb, mc = _mk_root(edit_b=True)
            for ops_em in ([{"op": "update_lock", "lock_id": "a", "shift_mm": [10, 0, 0]}, {"op": "update_lock", "lock_id": "b", "shift_mm": [10, 0, 0]}], [{"op": "delete_lock", "lock_id": "b"}]):
                with self.assertRaises(RuntimeError): hlp.apply_in_place_lock_patches(sc, r, ops_em)
            self.assertEqual(built_cnt[0], 0)
            for bad_c in ("{bad", "[]"):
                r, *_ = _mk_root(bad_cage=bad_c)
                with self.assertRaises(ValueError): hlp.apply_in_place_lock_patches(sc, r, [{"op": "add_lock", "layer": "L2", "lock": {"id": "d", "points_xyz": [[0, 0, 0], [0, 0, 1]]}}])
            # 2. Copy-assign, 2nd private mesh, spec JSON & 2-object multi-delete detach failures all roll back 100%!
            r, oa, ob, oc, ma, mb, mc = _mk_root(fail_data=True, shared_a=True)
            with self.assertRaises(RuntimeError): hlp.apply_in_place_lock_patches(sc, r, [{"op": "update_lock", "lock_id": "a", "shift_mm": [10, 0, 0]}])
            self.assertEqual([m.name for m in fake_meshes], ["ma", "mb", "mc"])
            r, oa, ob, oc, ma, mb, mc = _mk_root(); _FBM.fail_target = mb
            with self.assertRaises(RuntimeError): hlp.apply_in_place_lock_patches(sc, r, [{"op": "update_lock", "lock_id": "a", "shift_mm": [10, 0, 0]}, {"op": "update_lock", "lock_id": "b", "shift_mm": [10, 0, 0]}])
            self.assertEqual((ma.pts, json.loads(r["angelo_hair_spec_json"])), ([(0, 0, 0)], spec0))
            for kw_f in ({"fail_key": "angelo_hair_spec_json"}, {"fail_rm_c": True}):
                r, oa, ob, oc, ma, mb, mc = _mk_root(**kw_f)
                with self.assertRaises(RuntimeError): hlp.apply_in_place_lock_patches(sc, r, [{"op": "update_lock", "lock_id": "a", "shift_mm": [10, 0, 0]}, {"op": "add_lock", "layer": "L2", "lock": {"id": "d", "points_xyz": [[0, 0, 0], [0, 0, 1]]}}, {"op": "delete_lock", "lock_id": "b"}, {"op": "delete_lock", "lock_id": "c"}])
                self.assertEqual((ma.pts, "angelo_hair_cage_uid" in r, ob in fake_objs, oc in fake_objs, ob.parent is r, json.loads(r["angelo_hair_spec_json"]), [m.name for m in fake_meshes]), ([(0, 0, 0)], False, True, True, True, spec0, ["ma", "mb", "mc"]))
            r, *_ = _mk_root(); hlp.apply_in_place_lock_patches(sc, r, [{"op": "delete_lock", "lock_id": "b"}])
            self.assertEqual([bc["lock_id"] for bc in json.loads(r["angelo_hair_spec_json"])["bone_chains"]], ["c"])
            # Unbound cage with spec head_object="Head" + real mesh "Head" stays unbound; pinned temp_override finishes Apply!
            sys.modules.pop("angelo_agent.studios.hair_salon.guide_cage_bl_ops", None)
            from angelo_agent.studios.hair_salon import guide_cage_bl_ops as gcbl, spec as hss
            fake_objs.clear(); fake_objs.extend([_FO("Head", "MESH", types.SimpleNamespace(vertices=[0] * 16)), _FO("HeadA", "MESH", types.SimpleNamespace(vertices=[0] * 16))])
            self.assertIsNone(gcbl._detect_head_mesh(sc, _FO("SalB_HairGuideCage", "EMPTY", props={gcs.HAIR_GUIDE_CAGE_PROP: json.dumps({"head_object": ""}), "angelo_hair_spec_json": json.dumps({"head_object": "Head"})})))
            for bad_h in ("", "DeletedHeadX"):
                self.assertIsNone(gcbl._detect_head_mesh(sc, _FO("SalB", "EMPTY", props={hss.HAIR_SALON_PROP: "{}", "angelo_hair_spec_json": json.dumps({"head_object": bad_h})})))
            ov_calls, adj_calls, built_c = [], [], _FO("HeadB_HairGuideCage", "EMPTY", props={gcs.HAIR_GUIDE_CAGE_PROP: "{}"})
            fake_bpy.context = types.SimpleNamespace(scene=sc, active_object=_FO("SalB", "EMPTY", props={hss.HAIR_SALON_PROP: "{}"}), temp_override=lambda **kw: (ov_calls.append(kw.get("active_object")), contextlib.nullcontext())[1])
            fake_bpy.ops = types.SimpleNamespace(angelo=types.SimpleNamespace(hair_guide_cage_build=lambda *a, **kw: (fake_objs.append(built_c), fake_gcops._last.update(root_object="HeadB_HairGuideCage"), {"FINISHED"})[-1], hair_guide_cage_adjust=lambda *a, **kw: (adj_calls.append(kw), {"FINISHED"})[-1]))
            self.assertEqual(gcbl.invoke_card_action("guide_cage_apply", {"guide_cage_preset": "ANIME_BOB", "globals": {"part_x_mm": 8.0}}), {"FINISHED"})
            self.assertTrue(ov_calls == [built_c] and adj_calls and adj_calls[0]["target_root"] == "HeadB_HairGuideCage")
        finally:
            import angelo_agent as _aa, angelo_agent.studios.hair_salon as _hs_p
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                    p_mod, attr = (_hs_p, k.rsplit(".", 1)[-1]) if k.startswith("angelo_agent.studios.hair_salon.") else ((_aa, "anime_char_common") if k == "angelo_agent.anime_char_common" else (None, ""))
                    if p_mod is not None and hasattr(p_mod, attr): delattr(p_mod, attr)
                else: sys.modules[k] = v
        # Heterogeneous Salon-updo guides (18-pt + 28-pt) convert cleanly in hair_card_groom_math!
        from angelo_agent import hair_card_groom_math as hcgm, hair_card_scalp_math as hcsm, hair_card_studio_presets as hcp
        hf = compiler.default_head_frame()
        ang = np.linspace(0.0, 2.0 * np.pi, 16, endpoint=False)
        hv = np.array([[hf.center[0] + hf.radii[0] * np.sin(th) * np.cos(ph), hf.center[1] + hf.radii[1] * np.sin(th) * np.sin(ph), hf.center[2] + hf.radii[2] * np.cos(th)] for th in np.linspace(0.15, np.pi - 0.15, 8) for ph in ang], dtype=np.float64)
        ht = np.array([[i * 16 + j, (i + 1) * 16 + j, (i + 1) * 16 + (j + 1) % 16] for i in range(7) for j in range(16)], dtype=np.int32)
        rec_h = hcp.build_preset_recipe("LAYERED_BOB"); rec_h["layers"] = [{"id": "g", "name": "G", "tier": "structural", "shell": 1, "color_hex": "#72C8F0", "intent": "g", "region": {"band": [0.0, None]}, "flow": {"type": "guides"}, "shape": {"length_hu": 0.6, "clump_count": 8}, "cards": {"slot": "MIX", "profile": "ARCH", "width_hu": 0.07, "count": 12, "segments": 9, "arch_height": 0.1}}]
        het_g = [np.column_stack([np.zeros(n), np.full(n, -0.1), np.linspace(1.65, 1.45, n)]) for n in (18, 28, 18, 28)]
        self.assertEqual(len(hcgm.solve_hair_card_layers(hcsm.build_scalp_chart(hv, ht), rec_h, external_guides=het_g)[0]["strands"]), 4)

    def test_discovery_headless_tier2_card_ux_and_i18n_caps(self):
        sig, entry = asc.signature_for_kind("hair_salon_ops"), hmc.compact_kind_signature_entry("hair_salon_ops")
        self.assertTrue(len(sig) <= 600 and len(json.dumps(entry, ensure_ascii=True, separators=(",", ":")).encode("utf-8")) <= 600)
        for tok in ("guide_cage", "emit_mode", "group_visibility", "output_path", "alias"):
            self.assertIn(tok, sig); self.assertIn(tok, entry["params"])
        for surf in (disc_guides.BUILTIN_STUDIO_SUMMARY, disc_guides.HEADLESS_STUDIO_LINE, studio_profiles.STUDIO_PROFILES["anime"]["kinds"], disc_guides.DOMAIN_REPRESENTATIVE_VERBS["Cloth, Garment & Hair"], disc_v400.guide_hair_studio(), disc_v400.guide_anime_and_vroid()):
            self.assertIn("hair_salon_ops", surf)
        scn = "scn:" + "a" * 32 + ":1"
        self.assertTrue(agent_catalog_examples.is_read_only_program({"operations": [{"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": "GUIDE_CAGE_INSPECT"}}]}))
        for mut_op in ("GUIDE_CAGE_BUILD", "GUIDE_CAGE_PATCH", "GUIDE_CAGE_RENDER_4VIEW"):
            self.assertFalse(agent_catalog_examples.is_read_only_program({"operations": [{"kind": "hair_salon_ops", "target": scn, "parameters": {"operation": mut_op}}]}))
        src, host, ui = _FakeHairSource(), _FakeHost(), card_kit.UiState()
        card = hair_card.HairCard(src)
        self.assertNotIn("guide_cage_build", card.layout(VIEW, 1280, 900, 1.0, ui).hit_actions())
        for taught, exp_tab in (("guide_cage_build", "SHAPE"), ("guide_cage_vis_toggle", "GROUPS"), ("gc_toggle_roots", "GROUPS")):
            c2 = hair_card.HairCard(src); c2.reveal_control(taught); self.assertTrue(c2.pipeline_open and c2.guide_cage_open and c2.guide_cage_tab == exp_tab and taught in c2.layout(VIEW, 1280, 900, 1.0, ui).hit_actions())
        card.pipeline_open = card.guide_cage_open = True; card.act("guide_cage_preset", "HIME_CUT", host); self.assertEqual(card.gc_side_back_length_mm, 165.0)
        card.act("guide_cage_mode", "GUIDES_ONLY", host)
        self.assertTrue("emit_mode" not in gc_card.collect_card_options(card, "guide_cage_apply") and "show_roots" not in gc_card.collect_card_options(card, "guide_cage_apply"))
        card.act("guide_cage_reset", None, host); self.assertEqual(card.gc_side_back_length_mm, 0.0)
        card.act("gc_toggle_roots", None, host); self.assertEqual((src.calls[-1][0], src.calls[-1][1].get("value")), ("guide_cage_diag_toggle", "show_roots"))
        for uf in (ADDON / "studios/hair_salon/guide_cage_bl_ops.py", ADDON / "studios/hair_salon/card_section.py", ADDON / "hair_card.py", ADDON / "hair_ui.py", ADDON / "hair_card_studio_ui.py"):
            self.assertEqual(i18n_scan.scan(uf.read_text(encoding="utf-8"), uf)[0], [], uf.name)
        hs = ADDON / "studios/hair_salon"
        aa_files = ("hair_card.py", "hair_card_sections.py", "hair_ui.py", "hair_card_build.py", "hair_card_groom_math.py", "hair_card_studio_ops.py", "hair_card_studio_spec.py", "hair_card_studio_ui.py", "hair_sculpt_spec.py", "hair_sculpt_spec_rules.py", "hair_lock_patch.py", "hair_multiview_program.py")
        hs_files = ("salon_plan.py", "guide_cage_salon.py", "card_section.py", "spec.py", "ops.py", "guide_cage_spec.py", "guide_cage_overlap.py", "guide_cage_math.py", "guide_cage_scene.py", "guide_cage_tx.py", "guide_cage_ops.py", "guide_cage_4view.py", "guide_cage_4view_sw.py", "guide_cage_bl_ops.py")
        for fp in (*(ADDON / f for f in aa_files), *(hs / f for f in hs_files), Path(__file__), HERE / "test_blender_v410_hair_guide_cage.py", HERE / "hair_guide_cage_fixtures.py"):
            self.assertLessEqual(len(fp.read_text(encoding="utf-8").splitlines()), 500, f"{fp.name} exceeds 500-line cap")


if __name__ == "__main__":
    unittest.main()
