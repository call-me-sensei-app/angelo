# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (NO_NUMPY_OK) for v4.1.0 Hand-Keying Animator Pack upgrades:
- Track 1: Live Soft-IK algebraic parity & inverse, IK/FK auto-segmentation, jitter damping, pelvis protection.
- Track 2: Persistent Pose-Mode Pivot Bank codec, exact rigid rotation invariance, SPARSE_FIT refinement.
- Track 3: Ref Deck composition guides, Rec.709 luma, TEXT note sanitization, scrub/plumb modal input & hotkeys.
- Discovery, schema, read-only allowlists, and Animator Pack card height caps in LTR & RTL.
"""

import suite_isolation  # noqa: F401

import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_v250_registry,
    animator_leg_antipop_detect as detect,
    animator_leg_antipop_math as leg_math,
    animator_limb_hud as limb_hud,
    animator_pack_card as ap_card,
    animator_pack_schema as ap_schema,
    animator_pivot_bank as pbank,
    card_kit as kit,
    headless_mcp_contract as hmc,
    ik_soft,
    ui_text,
    v330_tools_registry,
)
from angelo_agent.studios.motion_ref_deck import (  # noqa: E402
    annotate_math as am,
    deck_doc as dd,
    layout_math as lm,
    overlay_input as ov_in,
    spec as mref_spec,
)


class NoNumpyPureImportV410Tests(unittest.TestCase):
    def test_v410_pure_modules_import_without_bpy_or_numpy(self):
        mods = (
            "angelo_agent.ik_soft",
            "angelo_agent.animator_leg_antipop_detect",
            "angelo_agent.animator_leg_antipop_math",
            "angelo_agent.animator_pivot_bank",
            "angelo_agent.animator_limb_hud",
            "angelo_agent.animator_pack_schema",
            "angelo_agent.studios.motion_ref_deck.annotate_math",
            "angelo_agent.studios.motion_ref_deck.deck_doc",
            "angelo_agent.studios.motion_ref_deck.layout_math",
            "angelo_agent.studios.motion_ref_deck.overlay_input",
        )
        imports = "\n".join(f"import {m}" for m in mods)
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            f"{imports}\n"
            "print('V410_NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("V410_NO_NUMPY_OK", proc.stdout)


class LiveSoftIKMathTests(unittest.TestCase):
    @staticmethod
    def _eval_expr(w, l, s, m, d):
        return float(eval(ik_soft.SOFT_IK_EXPRESSION, {"__builtins__": {}}, {
            "min": min, "exp": math.exp, "w": float(w), "l": float(l), "s": float(s), "m": float(m), "d": float(d),
        }))

    def test_simple_expression_parity_and_uniform_scale_invariance(self):
        s, m = 0.955, 0.994
        for w in (0.0, 0.35, 0.75, 1.0):
            for r in (0.50, 0.955, 0.97, 1.00, 1.12, 1.40):
                k_py = ik_soft.soft_ik_influence(r, 1.0, w, s, m)
                k_expr_1 = self._eval_expr(w, 1.0, s, m, r)
                k_expr_2 = self._eval_expr(w, 2.5, s, m, r * 2.5)
                self.assertAlmostEqual(k_py, k_expr_1, delta=1e-9)
                self.assertAlmostEqual(k_expr_1, k_expr_2, delta=1e-9)
                eff = ik_soft.soft_ik_effective_ratio(r, strength=w, soft_ratio=s, max_ratio=m)
                self.assertAlmostEqual(eff, k_py * r, delta=1e-9)
                if w == 0.0 or r <= s:
                    self.assertAlmostEqual(k_py, 1.0, delta=1e-9)
                if w == 1.0 and r > s:
                    self.assertLess(eff, m)

    def test_invert_soft_ik_ratio_roundtrip_and_asymptote(self):
        s, m = 0.955, 0.994
        # Below onset passthrough.
        r_out, st = ik_soft.invert_soft_ik_ratio(0.90, strength=1.0, soft_ratio=s, max_ratio=m)
        self.assertEqual(st, "BELOW_ONSET")
        self.assertAlmostEqual(r_out, 0.90, delta=1e-9)
        # Closed-form (w=1) and bisection (w<1) exact roundtrip.
        for w in (0.35, 0.70, 1.0):
            for raw_r in (0.96, 0.99, 1.08, 1.25):
                y = ik_soft.soft_ik_effective_ratio(raw_r, strength=w, soft_ratio=s, max_ratio=m)
                inv_r, inv_st = ik_soft.invert_soft_ik_ratio(y, strength=w, soft_ratio=s, max_ratio=m)
                self.assertEqual(inv_st, "EXACT")
                self.assertAlmostEqual(inv_r, raw_r, delta=1e-5)
        # Near-asymptote tolerance: valid reachable point just below m must invert EXACT, not false-clamp!
        r_near, st_near = ik_soft.invert_soft_ik_ratio(0.99399995, strength=1.0, soft_ratio=s, max_ratio=m)
        self.assertEqual(st_near, "EXACT")
        self.assertAlmostEqual(r_near, 1.484115, delta=1e-2)
        # Asymptote unreachable at w=1.0 when y >= m.
        _r_cl, st_cl = ik_soft.invert_soft_ik_ratio(0.999, strength=1.0, soft_ratio=s, max_ratio=m)
        self.assertEqual(st_cl, "CLAMPED_ASYMPTOTE")


class AntiPopV2MathTests(unittest.TestCase):
    def test_switch_classification_and_segmentation(self):
        self.assertEqual(detect.classify_ik_fk_frame([1.0, 0.9995]), "IK")
        self.assertEqual(detect.classify_ik_fk_frame([0.0, 0.0005]), "FK")
        self.assertEqual(detect.classify_ik_fk_frame([1.0, 0.98]), "BLEND")
        self.assertEqual(detect.classify_ik_fk_frame([0.45]), "BLEND")
        modes = ["IK", "IK", "IK", "BLEND", "BLEND", "FK", "FK", "FK"]
        frames = list(range(1, 9))
        spans = detect.segment_ik_fk_states(modes, frames)
        self.assertEqual(
            [(s["mode"], s["frame_start"], s["frame_end"]) for s in spans],
            [("IK", 1, 3), ("BLEND", 4, 5), ("FK", 6, 8)],
        )

    def test_jitter_damp_damps_oscillation_preserves_impulse_and_respects_protected(self):
        n = 15
        u = [0.45] * n
        l = [0.45] * n
        # 1-frame oscillating chatter in frames 4..10.
        osc = [0.94] * n
        for i in range(4, 11):
            osc[i] = 0.988 if (i % 2 == 0) else 0.962
        damped = detect.compute_jitter_damped_ratios(osc, u, l, jitter_damp=0.8)
        # Sawtooth peak must be damped downward without ever over-extending valleys upward.
        raw_amp = max(osc[4:11]) - min(osc[4:11])
        damp_amp = max(damped[4:11]) - min(damped[4:11])
        self.assertLess(damp_amp, raw_amp)
        self.assertLess(max(damped[4:11]), max(osc[4:11]) - 0.002)

        # Single crisp intentional impulse (no repeated sign reversals) stays untouched!
        imp = [0.92] * n
        imp[7] = 0.985
        damped_imp = detect.compute_jitter_damped_ratios(imp, u, l, jitter_damp=0.8)
        self.assertAlmostEqual(damped_imp[7], imp[7], delta=1e-9)

        # Protected switch boundary at index 6 must not be crossed or altered.
        prot = [False] * n
        prot[6] = True
        damped_prot = detect.compute_jitter_damped_ratios(osc, u, l, jitter_damp=0.8, protected_mask=prot)
        self.assertAlmostEqual(damped_prot[6], osc[6], delta=1e-9)
        self.assertAlmostEqual(damped_prot[5], osc[5], delta=1e-9)
        self.assertAlmostEqual(damped_prot[7], osc[7], delta=1e-9)

    def test_pelvis_protection_and_per_frame_live_soft_ik_parity(self):
        n = 11
        hips = [(0.0, 0.0, 0.96)] * n
        ankles = [(0.0, 0.0, 0.0)] * n  # raw_r = 0.96 / 0.90 = 1.0667
        u = [0.45] * n
        l = [0.45] * n
        w = [1.0] * n
        prot = [False] * n
        prot[5] = True

        deltas = leg_math.solve_pelvis_antipop_offsets(
            [(hips, ankles, u, l, w)], fps=30.0, soft_ratio=0.955, max_ratio=0.994,
            protected_mask=prot,
        )
        # Protected frame 5 must remain strictly zero despite neighboring pops.
        self.assertEqual(deltas[5], (0.0, 0.0, 0.0))
        self.assertLess(deltas[2][2], -0.02)

        # Per-frame live Soft-IK: active on frames 0..4 (matching requested params), off on frames 6..10.
        live_seq = [
            (1.0, 0.955, 0.994) if i < 5 else (0.0, 0.955, 0.994)
            for i in range(n)
        ]
        deltas_live = leg_math.solve_pelvis_antipop_offsets(
            [(hips, ankles, u, l, w)], fps=30.0, soft_ratio=0.955, max_ratio=0.994,
            protected_mask=prot, live_soft_by_leg=[live_seq],
        )
        # Frames 0..4 have active matching live Soft-IK -> zero pelvis drop needed (no double-compression!).
        for i in range(5):
            self.assertAlmostEqual(deltas_live[i][2], 0.0, delta=1e-5)
        # Frames 6..10 have strength=0 -> pelvis drops normally.
        self.assertLess(deltas_live[8][2], -0.02)

        # Per-frame effector soft-IK with animated live params: no shift when live strength==1 matches, shifts when 0.
        eff_out = leg_math.solve_effector_soft_ik(
            hips, ankles, u, l, weights=w, soft_ratio=0.955, max_ratio=0.994,
            live_soft_params=live_seq,
        )
        self.assertAlmostEqual(eff_out[2][2], ankles[2][2], delta=1e-6)
        self.assertGreater(eff_out[8][2], ankles[8][2] + 0.02)

        # Pelvis solver honors jitter_damp on oscillating near-straight reach (below soft_ratio onset!).
        n_osc = 13
        hips_osc = [(0.0, 0.0, 0.90 * (0.968 if (3 <= i <= 9 and i % 2 == 0) else 0.920)) for i in range(n_osc)]
        ank_osc = [(0.0, 0.0, 0.0)] * n_osc
        u_osc, l_osc, w_osc = [0.45] * n_osc, [0.45] * n_osc, [1.0] * n_osc
        d_no_jit = leg_math.solve_pelvis_antipop_offsets(
            [(hips_osc, ank_osc, u_osc, l_osc, w_osc)], fps=30.0, soft_ratio=0.97, max_ratio=0.994, jitter_damp=0.0,
        )
        d_jit = leg_math.solve_pelvis_antipop_offsets(
            [(hips_osc, ank_osc, u_osc, l_osc, w_osc)], fps=30.0, soft_ratio=0.97, max_ratio=0.994, jitter_damp=0.7,
        )
        self.assertEqual(d_no_jit[6], (0.0, 0.0, 0.0))
        self.assertLess(d_jit[6][2], -1e-4)

    def test_limb_hud_api_alias_status_and_color_ramp(self):
        self.assertEqual(limb_hud.is_hud_enabled(), limb_hud.is_active())
        st = limb_hud.hud_status()
        for key in ("requested", "handler_installed", "armature_name", "limb_scope", "soft_ratio", "max_ratio"):
            self.assertIn(key, st)
        st_ok, c_ok = limb_hud.classify_extension_color(0.85, 0.955, 0.994)
        st_warn, c_warn = limb_hud.classify_extension_color(0.97, 0.955, 0.994)
        st_pop, c_pop = limb_hud.classify_extension_color(1.02, 0.955, 0.994)
        self.assertEqual((st_ok, st_warn, st_pop), ("SAFE", "SOFT", "HYPER"))
        self.assertGreater(c_ok[1], c_ok[0])
        self.assertGreater(c_warn[0], 0.8)
        self.assertGreater(c_pop[0], c_pop[1])


class PivotBankAndSparseFitMathTests(unittest.TestCase):
    def test_bank_codec_roundtrip_and_limits(self):
        raw = {
            "version": 1,
            "targets": {
                "bone:Foot_IK.L": {
                    "active_pivot": "missing_name",
                    "pivots": [
                        {"name": "heel", "kind": "heel", "provenance": "MESH_SOLE", "at_local": [0.0, 0.1, -0.05]},
                        {"name": "HEEL", "kind": "heel", "at_local": [1.0, 2.0, 3.0]},  # duplicate ci
                        {"name": "toe", "kind": "toe", "at_local": [0.0, -0.15, -0.05]},
                    ],
                }
            },
        }
        doc = pbank.load_pivot_bank_doc(pbank.dump_pivot_bank_doc(raw))
        entry = doc["targets"]["bone:Foot_IK.L"]
        self.assertEqual(len(entry["pivots"]), 2)
        self.assertEqual(entry["active_pivot"], "heel")
        self.assertEqual(entry["pivots"][0]["provenance"], "MESH_SOLE")
        # Unique pivot naming must never collide after mid-sequence deletion!
        self.assertEqual(pbank.next_unique_pivot_name(["pivot_1", "pivot_3"], prefix="pivot_"), "pivot_2")
        self.assertEqual(pbank.next_unique_pivot_name(["pivot_1", "pivot_2"], prefix="pivot_"), "pivot_3")

    def test_rigid_rotate_around_local_pivot_anchor_invariance(self):
        # Arbitrary rotated & translated pose.
        angle = math.radians(37.0)
        q0 = (math.cos(angle * 0.5), 0.0, 0.0, math.sin(angle * 0.5))
        w0 = ((1.25, -0.40, 0.35), q0)
        world_contact = (1.32, -0.58, 0.0)
        at_local = pbank.world_to_local_pivot(w0, world_contact)
        roundtrip = pbank.local_to_world_pivot(w0, at_local)
        for a, b in zip(world_contact, roundtrip):
            self.assertAlmostEqual(a, b, delta=1e-5)

        w_new = pbank.rotate_rigid_around_local_pivot(w0, at_local, (12.0, -8.0, 25.0), (32.0, -15.0, 18.0))
        after_contact = pbank.local_to_world_pivot(w_new, at_local)
        drift = math.sqrt(sum((a - b) ** 2 for a, b in zip(world_contact, after_contact)))
        self.assertLess(drift, 1e-6)

    def test_sparse_fit_seeds_and_midpoint_refinement(self):
        frames = list(range(1, 21))
        seeds = pbank.select_sparse_seed_frames(frames, knot_frames=[5.0, 14.0])
        self.assertEqual(seeds, [1, 5, 14, 20])
        # Whole-frame error on frame 9 + half-frame error on 16.5 -> should insert 9 and 16 or 17.
        err_w = {f: (0.05, 0.02) for f in frames}
        err_w[9] = (2.4, 0.1)
        err_h = {f: (0.05, 0.02) for f in frames[:-1]}
        err_h[16] = (0.1, 1.4)
        added = pbank.choose_midpoint_refinements(frames, seeds, err_w, err_h, max_pos_mm=0.5, max_rot_deg=0.5)
        self.assertIn(9, added)
        self.assertTrue(16 in added or 17 in added, f"added={added}")
        # Converged -> empty.
        ok_w = {f: (0.1, 0.1) for f in frames}
        ok_h = {f: (0.1, 0.1) for f in frames[:-1]}
        self.assertEqual(pbank.choose_midpoint_refinements(frames, seeds, ok_w, ok_h, max_pos_mm=0.5, max_rot_deg=0.5), [])


class RefDeckPolishUnitTests(unittest.TestCase):
    def test_deck_doc_preserves_guides_grayscale_and_sanitized_text(self):
        doc = dd.default_deck_doc()
        board = dd.get_board(doc)
        rec = dd.add_clip(doc, board, {
            "filepath": "/tmp/sample.mp4",
            "label": "Run",
            "frame_count": 40,
            "grayscale": True,
            "guide_mode": "PLUMB_LINE",
            "plumb_x": 0.35,
            "annotations": [{
                "id": "note1",
                "tool": "TEXT",
                "frame": 12,
                "points": [[0.4, 0.6]],
                "text": "Hit\x00\n\t 1  " + ("X" * 80),
            }],
        })
        reloaded = dd.load_deck_doc(dd.dump_deck_doc(doc))
        clip = dd.get_board(reloaded)["clips"][0]
        self.assertTrue(clip["grayscale"])
        self.assertEqual(clip["guide_mode"], "PLUMB_LINE")
        self.assertAlmostEqual(clip["plumb_x"], 0.35, delta=1e-4)
        self.assertEqual(clip["annotations"][0]["tool"], "TEXT")
        self.assertEqual(len(clip["annotations"][0]["text"]), dd.MAX_TEXT_ANNOT_CHARS)
        self.assertNotIn("\n", clip["annotations"][0]["text"])
        self.assertNotIn("\x00", clip["annotations"][0]["text"])
        self.assertEqual(rec["guide_mode"], "PLUMB_LINE")
        # Strict board lookup prevents deleting/mutating fallback active board on stale board_id.
        self.assertIsNone(dd.get_board(reloaded, "missing_board_id", strict=True))
        self.assertIsNotNone(dd.get_board(reloaded, "missing_board_id", strict=False))
        self.assertEqual(dd.MAX_HOLD_FRAMES, 500)
        self.assertEqual(dd.MAX_TEXT_ANNOT_CHARS, 48)

    def test_guide_segments_and_scrub_hit_test_ltr_and_rtl(self):
        pic = (100.0, 50.0, 200.0, 100.0)
        self.assertEqual(len(am.build_guide_segments("THIRDS", pic)), 4)
        self.assertEqual(len(am.build_guide_segments("CENTER_CROSS", pic)), 2)
        self.assertEqual(len(am.build_guide_segments("DYNAMIC_SYMMETRY", pic)), 6)
        pl_norm = am.build_guide_segments("PLUMB_LINE", pic, plumb_x=0.25, flip_h=False)
        pl_flip = am.build_guide_segments("PLUMB_LINE", pic, plumb_x=0.25, flip_h=True)
        self.assertAlmostEqual(pl_norm[0][0][0], 150.0, delta=1e-4)
        self.assertAlmostEqual(pl_flip[0][0][0], 250.0, delta=1e-4)

        deck_rect = lm.deck_pixel_rect([0.5, 0.1, 0.4, 0.5], 1000, 800, scale=1.0)
        cells = lm.compute_grid_cells(deck_rect, "1X1", scale=1.0)
        sx, sy, sw, sh = lm.scrub_bar_rect(deck_rect, scale=1.0)
        z_l, d_l = lm.hit_test_deck(sx + sw * 0.25, sy + sh * 0.5, deck_rect, cells, scale=1.0, rtl=False)
        z_r, d_r = lm.hit_test_deck(sx + sw * 0.25, sy + sh * 0.5, deck_rect, cells, scale=1.0, rtl=True)
        self.assertEqual(z_l, "SCRUB")
        self.assertAlmostEqual(d_l, 0.25, delta=1e-3)
        self.assertEqual(z_r, "SCRUB")
        self.assertAlmostEqual(d_r, 0.75, delta=1e-3)

    def test_overlay_input_scrub_plumb_cancel_and_hover_hotkeys(self):
        class FakeScene(dict):
            frame_current = 5

        scene = FakeScene()
        doc = dd.default_deck_doc()
        board = dd.get_board(doc)
        board["grid_mode"] = "1X1"
        dd.add_clip(doc, board, {
            "id": "c1", "filepath": "/tmp/a.mp4", "frame_count": 100,
            "in_frame": 10, "out_frame": 50, "width": 160, "height": 90,
            "guide_mode": "PLUMB_LINE", "plumb_x": 0.5,
        })
        scene[dd.SCENE_PROP] = dd.dump_deck_doc(doc)
        ctx = SimpleNamespace(scene=scene)
        state = SimpleNamespace(
            playing=True, step_delta=0, selected_cell=0, draw_enabled=False, draw_tool="FREEHAND",
            drag_mode="", drag_start_xy=(0.0, 0.0), drag_orig_rect=list(doc["overlay_rect"]),
            drag_preview_rect=None, pan_cell_idx=0, pan_orig_xy=[0.0, 0.0], pan_preview_xy=None,
            plumb_preview_x=None, scrub_target_frames={}, scrub_scene_frames={}, scrub_orig_entry=None,
            draw_cell_idx=0, draw_frame=0, live_stroke_pts=[], last_clip_frames={"c1": 20}, hover_footer_idx=-1,
            last_clip_dims={"c1": (160, 90)}, play_origin_frames={}, play_origin_times={},
            text_edit_active=False, text_edit_cell_idx=0, text_edit_frame=0, text_edit_uv=None,
            text_edit_buf="", text_edit_annot_id="",
        )
        deck_rect = lm.deck_pixel_rect(doc["overlay_rect"], 1000, 800, scale=1.0)
        cells = lm.compute_grid_cells(deck_rect, "1X1", scale=1.0)
        sx, sy, sw, sh = lm.scrub_bar_rect(deck_rect, scale=1.0)

        # 1. SCRUB press + drag clamps to A-B [10, 50] & ESC restores original frame + playing cleanly.
        ev_p = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_region_x=sx + sw * 0.8, mouse_region_y=sy + sh * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        self.assertEqual(ov_in.handle_modal_event(state, ctx, ev_p, 1000, 800, 1.0), "RUNNING_MODAL")
        self.assertEqual(state.drag_mode, "SCRUB")
        self.assertEqual(state.scrub_target_frames["c1"], 50)
        self.assertEqual(state.last_clip_frames["c1"], 50)
        ev_esc = SimpleNamespace(type="ESC", value="PRESS", mouse_region_x=sx, mouse_region_y=sy, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        ov_in.handle_modal_event(state, ctx, ev_esc, 1000, 800, 1.0)
        self.assertEqual(state.drag_mode, "")
        self.assertNotIn("c1", state.scrub_target_frames)
        self.assertEqual(state.last_clip_frames["c1"], 20)
        self.assertTrue(state.playing)

        # 2. Direct (non-Alt) PLUMB drag within hit strip previews transiently WITHOUT mutating JSON, commits ONCE on release.
        cx, cy, cw, ch = cells[0]
        raw_before = scene[dd.SCENE_PROP]
        ev_direct = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_region_x=cx + cw * 0.5, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        ov_in.handle_modal_event(state, ctx, ev_direct, 1000, 800, 1.0)
        self.assertEqual(state.drag_mode, "PLUMB")
        ev_mv = SimpleNamespace(type="MOUSEMOVE", value="NOTHING", mouse_region_x=cx + cw * 0.25, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        ov_in.handle_modal_event(state, ctx, ev_mv, 1000, 800, 1.0)
        self.assertEqual(scene[dd.SCENE_PROP], raw_before, "PLUMB MOUSEMOVE must NOT write scene JSON")
        self.assertIsNotNone(state.plumb_preview_x)
        self.assertLess(state.plumb_preview_x, 0.45)
        ev_rel = SimpleNamespace(type="LEFTMOUSE", value="RELEASE", mouse_region_x=cx + cw * 0.25, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        ov_in.handle_modal_event(state, ctx, ev_rel, 1000, 800, 1.0)
        doc_after = dd.load_deck_doc(scene[dd.SCENE_PROP])
        self.assertLess(dd.get_board(doc_after)["clips"][0]["plumb_x"], 0.45)

        # 3. Hover hotkey V ignores Ctrl+V & key repeats, toggles inside deck, passes through outside deck.
        ev_ctrl_v = SimpleNamespace(type="V", value="PRESS", mouse_region_x=cx + cw * 0.5, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=True, oskey=False, is_repeat=False)
        self.assertEqual(ov_in.handle_modal_event(state, ctx, ev_ctrl_v, 1000, 800, 1.0), "PASS_THROUGH")
        ev_rep_v = SimpleNamespace(type="V", value="PRESS", mouse_region_x=cx + cw * 0.5, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=True)
        self.assertEqual(ov_in.handle_modal_event(state, ctx, ev_rep_v, 1000, 800, 1.0), "PASS_THROUGH")
        ev_v_out = SimpleNamespace(type="V", value="PRESS", mouse_region_x=5.0, mouse_region_y=5.0, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        self.assertEqual(ov_in.handle_modal_event(state, ctx, ev_v_out, 1000, 800, 1.0), "PASS_THROUGH")
        ev_v_in = SimpleNamespace(type="V", value="PRESS", mouse_region_x=cx + cw * 0.5, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        self.assertEqual(ov_in.handle_modal_event(state, ctx, ev_v_in, 1000, 800, 1.0), "RUNNING_MODAL")
        self.assertTrue(dd.get_board(dd.load_deck_doc(scene[dd.SCENE_PROP]))["clips"][0]["grayscale"])

        # 4. Inline TEXT beat-note typing: click starts editor, unicode chars accumulate, RET commits!
        state.draw_enabled = True
        state.draw_tool = "TEXT"
        ev_txt = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_region_x=cx + cw * 0.6, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        self.assertEqual(ov_in.handle_modal_event(state, ctx, ev_txt, 1000, 800, 1.0), "RUNNING_MODAL")
        self.assertTrue(state.text_edit_active)
        for ch_k in "APEX":
            ev_ch = SimpleNamespace(type="A", value="PRESS", unicode=ch_k, mouse_region_x=cx + cw * 0.6, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
            ov_in.handle_modal_event(state, ctx, ev_ch, 1000, 800, 1.0)
        ev_ret = SimpleNamespace(type="RET", value="PRESS", unicode="", mouse_region_x=cx + cw * 0.6, mouse_region_y=cy + ch * 0.5, alt=False, shift=False, ctrl=False, oskey=False, is_repeat=False)
        ov_in.handle_modal_event(state, ctx, ev_ret, 1000, 800, 1.0)
        self.assertFalse(state.text_edit_active)
        annots_now = dd.get_board(dd.load_deck_doc(scene[dd.SCENE_PROP]))["clips"][0]["annotations"]
        self.assertTrue(any(a.get("tool") == "TEXT" and a.get("text") == "APEX" for a in annots_now), annots_now)


class V410SchemaDiscoveryAndCardParityTests(unittest.TestCase):
    def test_schemas_and_readonly_allowlists(self):
        # Track 1
        antipop_schema = ap_schema.ANIM_LEG_ANTIPOP_SCHEMA["properties"]
        self.assertIn("LIVE_SOFT_IK_SET", antipop_schema["operation"]["enum"])
        self.assertIn("LIVE_SOFT_IK_REMOVE", antipop_schema["operation"]["enum"])
        self.assertIn("LIVE_SOFT_IK_INSPECT", antipop_schema["operation"]["enum"])
        self.assertEqual(set(antipop_schema["limb_scope"]["enum"]), {"LEGS", "ARMS", "ALL"})
        self.assertIn("jitter_damp", antipop_schema)
        self.assertTrue(action_v250_registry.v250_read_only_target({"kind": "anim_leg_antipop", "parameters": {"operation": "LIVE_SOFT_IK_INSPECT"}}))
        self.assertFalse(action_v250_registry.v250_read_only_target({"kind": "anim_leg_antipop", "parameters": {"operation": "LIVE_SOFT_IK_SET"}}))

        # Track 2
        mt_schema = ap_schema.ANIM_MOTION_TOOLS_SCHEMA["properties"]
        for op in ("PIVOT_BANK_SET", "PIVOT_BANK_PRESETS", "PIVOT_BANK_ROTATE", "PIVOT_BANK_REMOVE"):
            self.assertIn(op, mt_schema["operation"]["enum"])
        self.assertIn("SPARSE_FIT", mt_schema["key_mode"]["enum"])
        self.assertIn("max_slip_mm", mt_schema)
        self.assertIn("bank_name", mt_schema["pivots"]["items"]["properties"])
        for f_name in ("pivot_space", "axes_local_deg", "keyframe", "clear_all"):
            self.assertIn(f_name, mt_schema)
        # Canonical validator catches silent wildcard wipe, zero rotate, XOR at/bank_name, duplicate frames!
        with self.assertRaises(ValueError):
            ap_schema.canonical_anim_motion_tools({"parameters": {"operation": "PIVOT_BANK_REMOVE"}}, None)
        with self.assertRaises(ValueError):
            ap_schema.canonical_anim_motion_tools({"parameters": {"operation": "PIVOT_BANK_ROTATE", "delta_rotation_deg": [0.0, 0.0, 0.0]}}, None)
        with self.assertRaises(ValueError):
            ap_schema.canonical_anim_motion_tools({"parameters": {
                "operation": "MULTI_PIVOT_APPLY",
                "pivots": [{"at": [0, 0, 0], "bank_name": "heel", "keys": [{"frame": 1, "rotation_deg": [0, 0, 0]}, {"frame": 5, "rotation_deg": [10, 0, 0]}]}],
            }}, None)
        with self.assertRaises(ValueError):
            ap_schema.canonical_anim_motion_tools({"parameters": {
                "operation": "MULTI_PIVOT_APPLY",
                "pivots": [{"bank_name": "heel", "keys": [{"frame": 5, "rotation_deg": [0, 0, 0]}, {"frame": 5, "rotation_deg": [10, 0, 0]}]}],
            }}, None)

        # Track 3
        ref_schema = mref_spec.MOTION_REF_DECK_SCHEMA["properties"]
        self.assertIn("grayscale", ref_schema)
        self.assertIn("guide_mode", ref_schema)
        self.assertIn("plumb_x", ref_schema)
        self.assertIn("TEXT", ref_schema["tool"]["enum"])
        self.assertIn("UPDATE", ref_schema["annot_action"]["enum"])
        self.assertIn("text", ref_schema)

        # Tier-2 headless MCP compact signatures stay <= 600 B and NEVER collapse to params={}!
        import json
        for kind in ("anim_motion_tools", "anim_leg_antipop", "motion_ref_deck_ops"):
            entry = hmc.compact_kind_signature_entry(kind)
            raw = json.dumps(entry, separators=(",", ":"))
            self.assertLessEqual(len(raw), 600, f"{kind} compact entry exceeded 600B: {len(raw)}B")
            self.assertGreaterEqual(len(entry.get("params") or {}), 4, f"{kind} collapsed params: {entry}")
        self.assertIn("PIVOT_BANK_SET", hmc.compact_kind_signature_entry("anim_motion_tools")["params"]["operation"])

        # Card re-exports ANTIPOP_LIMB_SCOPE_CHOICES cleanly for animator_pack_ops registration!
        self.assertTrue(hasattr(ap_card, "ANTIPOP_LIMB_SCOPE_CHOICES"))

    def test_feature_and_action_discovery_synonyms(self):
        for q, exp_act, exp_feat in (
            ("soft ik", "anim_leg_antipop", "animator_pack"),
            ("knee pop", "anim_leg_antipop", "animator_pack"),
            ("elbow pop", "anim_leg_antipop", "animator_pack"),
            ("extension hud", "anim_leg_antipop", "animator_pack"),
            ("heel toe", "anim_motion_tools", "animator_pack"),
            ("foot roll pivot", "anim_motion_tools", "animator_pack"),
            ("temp pivot", "anim_motion_tools", "animator_pack"),
            ("sparse bake", "anim_motion_tools", "animator_pack"),
            ("plumb line", "motion_ref_deck_ops", "motion_ref_deck"),
            ("grayscale", "motion_ref_deck_ops", "motion_ref_deck"),
            ("beat notes", "motion_ref_deck_ops", "motion_ref_deck"),
            ("movespirit", "motion_ref_deck_ops", "motion_ref_deck"),
            ("mynarig", "anim_motion_tools", "animator_pack"),
        ):
            feat_hits = [m["id"] for m in v330_tools_registry.execute_catalog_search({"query": q, "scope": "FEATURE", "limit": 6})["matches"]]
            self.assertIn(exp_feat, feat_hits, f"FEATURE search {q!r} missed {exp_feat!r}: {feat_hits}")
            act_hits = [
                m.get("kind") or m.get("id") or m.get("name")
                for m in v330_tools_registry.execute_catalog_search({"query": q, "scope": "ACTION", "limit": 6})["matches"]
            ]
            self.assertIn(exp_act, act_hits, f"ACTION search {q!r} missed {exp_act!r}: {act_hits}")

    def test_animator_pack_card_height_caps_ltr_and_rtl(self):
        class _StubView:
            _font = _mono = 0
            def measure(self, text, size, _font=0):
                return len(str(text)) * 0.58 * float(size)
            def wrap(self, text, width, size, _font=0):
                per = max(1, int(float(width) / max(0.58 * float(size), 1.0)))
                words, lines, cur = str(text or "").split(), [], ""
                for w in words:
                    cand = f"{cur} {w}".strip()
                    if len(cand) <= per or not cur:
                        cur = cand
                    else:
                        lines.append((cur, None))
                        cur = w
                if cur:
                    lines.append((cur, None))
                return lines or [(str(text or ""), None)]

        class _Host:
            def close(self, _r): pass
            def redraw(self): pass

        base_kw = dict(
            armature_name="HeroRig", active_bone="Foot_IK.L", mesh_name="HeroMesh", active_object_name="HeroRig",
            live_soft_ik_on=True, live_soft_ik_state="ON", live_soft_ik_installed=True, limb_hud_on=True,
            bank_pivots=("heel", "ball", "toe", "inner_edge", "outer_edge", "ankle_pivot", "palm_heel"),
            active_bank_pivot="heel",
            has_temp_pivot=True, pivot_session_count=0,
            ref_deck_clip_count=2, ref_deck_open=True, ref_deck_board_name="Main", ref_deck_active_board_id="main",
            ref_deck_boards=(("main", "Main", 2), ("b2", "Run", 1), ("b3", "Jump", 1), ("b4", "Fight", 1), ("b5", "Walk", 1)),
            ref_deck_selected_clip=("c1", "Walk", 0.5, True, "TIMELINE", 2, True, "PLUMB_LINE"),
            ref_deck_flip_h=False,
        )
        host = _Host()
        view = _StubView()
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                snap = ap_card.Snapshot(**base_kw)
                src = SimpleNamespace(snapshot=lambda: snap, apply=lambda act, val, opts, h: (True, ap_card.SUCCESS_KIND, act, ""))
                # Anti-Pop default, More Options, and More Options + Diag banner <= 760 px (unclamped region_h=1400)!
                c_ap = ap_card.AnimatorPackCard(src)
                c_ap.act("toggle_antipop", None, host)
                self.assertLessEqual(c_ap.layout(view, 1280, 1400, 1.0, kit.UiState()).card[3], 760.0)
                c_ap.act("toggle_antipop_more", None, host)
                self.assertLessEqual(c_ap.layout(view, 1280, 1400, 1.0, kit.UiState()).card[3], 760.0)
                c_ap.set_antipop_diag("HeroRig", 19, [19, 24], ap_card.SUCCESS_KIND, "Peak 98.8% on f24, worst snap f19")
                self.assertLessEqual(c_ap.layout(view, 1280, 1400, 1.0, kit.UiState()).card[3], 760.0)

                # Pro Tools with 0 and >0 roll session & 7 bank pivots (paged!) <= 860 px!
                c_pt = ap_card.AnimatorPackCard(src)
                c_pt.act("toggle_pro_tools", None, host)
                self.assertLessEqual(c_pt.layout(view, 1280, 1400, 1.0, kit.UiState()).card[3], 860.0)
                c_pt.act("bank_pivot_page_next", None, host)
                self.assertEqual(c_pt.bank_pivot_page, 1)
                snap_sess = ap_card.Snapshot(**{**base_kw, "pivot_session_count": 3})
                src_sess = SimpleNamespace(snapshot=lambda: snap_sess, apply=lambda act, val, opts, h: (True, ap_card.SUCCESS_KIND, act, ""))
                c_pt_s = ap_card.AnimatorPackCard(src_sess)
                c_pt_s.act("toggle_pro_tools", None, host)
                self.assertLessEqual(c_pt_s.layout(view, 1280, 1400, 1.0, kit.UiState()).card[3], 860.0)

                # Ref Deck with 5 boards (paged!) & 2 clips <= 820 px!
                c_rd = ap_card.AnimatorPackCard(src)
                c_rd.select_target_tab("ref_deck")
                self.assertLessEqual(c_rd.layout(view, 1280, 1400, 1.0, kit.UiState()).card[3], 820.0)
                c_rd.act("ref_deck_board_page_next", None, host)
                self.assertEqual(c_rd.ref_deck_board_page, 1)

                # Target tab & Coach reveal routing for all v4.1.0 surfaces.
                c_rt = ap_card.AnimatorPackCard(src)
                c_rt.select_target_tab("ANTIPOP")
                self.assertTrue(c_rt.antipop_open and not c_rt.pro_tools_open)
                c_rt.select_target_tab("PIVOT_BANK")
                self.assertTrue(c_rt.pro_tools_open and not c_rt.antipop_open)
                c_rt.reveal_control("ref_deck_grayscale")
                self.assertTrue(c_rt.trail_open and c_rt.trail_tab == "REF_DECK")


if __name__ == "__main__":
    unittest.main()
