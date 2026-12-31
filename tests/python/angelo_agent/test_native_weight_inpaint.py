# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.1.0 Robust Skin Weight Transfer via Harmonic Weight Inpainting (no Blender required)."""

import suite_isolation  # noqa: F401

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    action_signature_card_data,
    agent_catalog_ux,
    agent_discovery_guides,
    card_keep_clear,
    card_kit as kit,
    cloth_refit_card,
    feature_guide,
    skin_voxel_card,
    skin_voxel_transfer_tab as transfer_tab,
    system_readiness,
    ui_text,
    weight_inpaint_core as core,
    weight_inpaint_finish as finish,
    weight_inpaint_numpy as np_sol,
    weight_inpaint_solver as solver,
    weight_inpaint_spec as spec,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

OBJ_TGT = "obj:" + "1" * 32 + ":0"
OBJ_SRC = "obj:" + "2" * 32 + ":0"
OBJ_ARM = "obj:" + "3" * 32 + ":0"


def _make_grid_mesh(nx=9, ny=5, lx=1.0, ly=0.5, z=0.0, flip=False):
    """Build a triangulated regular grid mesh in the XY plane."""
    xs = np.linspace(0.0, lx, nx)
    ys = np.linspace(0.0, ly, ny)
    verts = np.array([[x, y, z] for y in ys for x in xs], dtype=np.float64)
    tris = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            v00 = j * nx + i
            v10 = v00 + 1
            v01 = v00 + nx
            v11 = v01 + 1
            if flip:
                tris.append((v00, v11, v10))
                tris.append((v00, v01, v11))
            else:
                tris.append((v00, v10, v11))
                tris.append((v00, v11, v01))
    tris = np.asarray(tris, dtype=np.int32)
    edges = np.unique(np.sort(np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1), axis=0)
    return verts, tris, edges


class WeightInpaintSpecAndDiscoveryTests(unittest.TestCase):
    def test_no_numpy_ok_imports(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import weight_inpaint_spec, skin_voxel_transfer_tab, skin_voxel_card, cloth_refit_card; "
            "o = weight_inpaint_spec.normalize_transfer_options(inpaint_mode='POINT', anatomy_guard='AUTO'); "
            "assert o.inpaint_mode == 'POINT' and o.max_influences == 4"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_schema_validation_for_transfer_and_refit(self):
        op = validate_operation({
            "kind": "skin_weight_layer", "target": OBJ_TGT,
            "parameters": {
                "operation": "TRANSFER", "source_object": OBJ_SRC, "armature": OBJ_ARM,
                "inpaint_mode": "POINT", "anatomy_guard": "AUTO",
                "transfer_mask": "MaskT", "inpaint_mask": "MaskI", "inpaint_threshold": 0.45,
                "max_distance": 0.08, "max_normal_angle": 55.0, "smooth_strength": 0.3,
                "max_influences": 4, "preserve_rigid_islands": True, "bind_armature": "AUTO",
            },
        })
        self.assertEqual(op["parameters"]["operation"], "TRANSFER")
        with self.assertRaises(ValueError):
            validate_operation({"kind": "skin_weight_layer", "target": OBJ_TGT, "parameters": {"operation": "TRANSFER"}})
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "skin_weight_layer", "target": OBJ_TGT,
                "parameters": {"operation": "TRANSFER", "source_object": OBJ_TGT},
            })
        op_refit = validate_operation({
            "kind": "cloth_refit_avatar", "target": OBJ_TGT,
            "parameters": {
                "body_object": OBJ_SRC, "weight_transfer_mode": "ROBUST_INPAINT",
                "inpaint_mode": "SURFACE", "anatomy_guard": "OFF", "inpaint_threshold": 0.6,
            },
        })
        self.assertEqual(op_refit["parameters"]["weight_transfer_mode"], "ROBUST_INPAINT")
        op_multi = validate_operation({
            "kind": "cloth_refit_multilayer", "target": OBJ_TGT,
            "parameters": {"body_object": OBJ_SRC, "garments": [OBJ_ARM], "weight_transfer_mode": "ROBUST_INPAINT"},
        })
        self.assertEqual(op_multi["parameters"]["weight_transfer_mode"], "ROBUST_INPAINT")

    def test_discovery_and_system_readiness(self):
        comp = system_readiness.components_readiness()
        rw = comp["optional_backends"]["robust_weight_inpaint"]
        self.assertIn(rw["backend"], ("NATIVE_EIGEN_LDLT", "NUMPY"))
        cap = system_readiness.compact_capabilities_summary()
        self.assertIn("robust_weight_inpaint_ready", cap)
        self.assertIn("robust_weight_inpaint_backend", cap)

        for q in ("robust weight transfer", "weight inpaint", "inpaint mask", "transfer mask", "double wall weights"):
            act = agent_catalog_ux.search_action_catalog(query=q, scope="ACTION")
            kinds = [m["kind"] for m in act["matches"]]
            self.assertIn("skin_weight_layer", kinds, f"ACTION search missed {q!r}: {kinds}")
            feat = agent_catalog_ux.search_action_catalog(query=q, scope="FEATURE")
            fids = [m["id"] for m in feat["matches"]]
            self.assertIn("robust_weight_transfer", fids, f"FEATURE search missed {q!r}: {fids}")
        self.assertIn("robust_weight_transfer", {g.id for g in feature_guide.GUIDES})
        self.assertIn("ROBUST_INPAINT", agent_discovery_guides.render_guide("beyond-blender"))
        self.assertIn("ROBUST_INPAINT", agent_discovery_guides.render_guide("anime-and-vroid"))


class NativeEigenAndNumPySolverTests(unittest.TestCase):
    def test_cotangent_graph_cpp_vs_numpy_parity_and_obtuse_clamp(self):
        v, t, _e = _make_grid_mesh(6, 4)
        # Add an obtuse/degenerate triangle to verify post-sum positive clamping
        v2 = np.vstack([v, [[0.5, 0.25, 0.0], [0.5, 0.25, 0.0]]])
        t2 = np.vstack([t, [[0, 1, len(v)], [0, 1, len(v) + 1]]])
        e_np, w_np, m_np = np_sol.build_cotangent_graph_numpy(v2, t2)
        self.assertTrue(np.all(w_np > 0.0))
        self.assertTrue(np.all(np.isfinite(w_np)))
        self.assertTrue(np.all(m_np >= 0.0))
        if solver.weight_inpaint_native_available():
            e_cc, w_cc, m_cc = solver.build_cotangent_graph(v2, t2)
            self.assertTrue(np.array_equal(e_cc, e_np))
            self.assertLess(float(np.max(np.abs(w_cc - w_np))), 1e-12)
            self.assertLess(float(np.max(np.abs(m_cc - m_np))), 1e-12)

    def test_exact_analytic_linear_solution_and_eigen_numpy_parity(self):
        n = 11
        edges = np.column_stack([np.arange(n - 1, dtype=np.int32), np.arange(1, n, dtype=np.int32)])
        ew = np.ones(len(edges), dtype=np.float64)
        ck = np.full(n, solver.CONSTRAINT_UNKNOWN, dtype=np.uint8)
        ck[0] = solver.CONSTRAINT_HARD
        ck[-1] = solver.CONSTRAINT_HARD
        cs = np.zeros(n, dtype=np.float64)
        anc = np.zeros((n, 2), dtype=np.float64)
        anc[0] = [1.0, 0.0]
        anc[-1] = [0.0, 1.0]
        so, sb, sw = solver.dense_anchors_to_csr(anc, ck == solver.CONSTRAINT_HARD)

        expected = np.column_stack([1.0 - np.linspace(0.0, 1.0, n), np.linspace(0.0, 1.0, n)])
        out_np, st_np = solver.solve_harmonic_inpaint(n, edges, ew, ck, cs, so, sb, sw, 2, backend="NUMPY")
        self.assertEqual(st_np["backend"], "NUMPY")
        self.assertLess(float(np.max(np.abs(out_np - expected))), 1e-6)
        if solver.weight_inpaint_native_available():
            out_cc, st_cc = solver.solve_harmonic_inpaint(n, edges, ew, ck, cs, so, sb, sw, 2, backend="NATIVE")
            self.assertEqual(st_cc["backend"], "NATIVE_EIGEN_LDLT")
            self.assertLess(float(np.max(np.abs(out_cc - expected))), 1e-12)
            self.assertLess(float(np.max(np.abs(out_cc - out_np))), 1e-6)

    def test_unanchored_component_raises_explicit_error(self):
        edges = np.array([[0, 1], [2, 3]], dtype=np.int32)
        ew = np.ones(2, dtype=np.float64)
        ck = np.array([solver.CONSTRAINT_HARD, solver.CONSTRAINT_UNKNOWN,
                       solver.CONSTRAINT_UNKNOWN, solver.CONSTRAINT_UNKNOWN], dtype=np.uint8)
        cs = np.zeros(4, dtype=np.float64)
        anc = np.array([[1.0, 0.0], [0, 0], [0, 0], [0, 0]], dtype=np.float64)
        so, sb, sw = solver.dense_anchors_to_csr(anc, ck == solver.CONSTRAINT_HARD)
        with self.assertRaises((RuntimeError, ValueError)):
            solver.solve_harmonic_inpaint(4, edges, ew, ck, cs, so, sb, sw, 2, backend="NUMPY")
        if solver.weight_inpaint_native_available():
            with self.assertRaisesRegex(RuntimeError, "UNANCHORED_COMPONENT"):
                solver.solve_harmonic_inpaint(4, edges, ew, ck, cs, so, sb, sw, 2, backend="NATIVE")

    def test_boundary_soft_anchor_smoothing_reduces_step_and_preserves_bounds(self):
        v, t, e = _make_grid_mesh(9, 5)
        sw = np.zeros((len(v), 2), dtype=np.float64)
        sw[:, 0] = (v[:, 0] < 0.5).astype(np.float64)
        sw[:, 1] = 1.0 - sw[:, 0]
        # Force a hole across x in [0.35, 0.65] via inpaint_mask
        imask = ((v[:, 0] >= 0.35) & (v[:, 0] <= 0.65)).astype(np.float64)
        w0, m0 = core.transfer_weights_inpaint_arrays(
            v + [0, 0, 0.01], t, e, v, t, sw,
            inpaint_mask=imask,
            options=spec.normalize_transfer_options(inpaint_mode="SURFACE", anatomy_guard="OFF", smooth_strength=0.0),
        )
        w1, m1 = core.transfer_weights_inpaint_arrays(
            v + [0, 0, 0.01], t, e, v, t, sw,
            inpaint_mask=imask,
            options=spec.normalize_transfer_options(inpaint_mode="SURFACE", anatomy_guard="OFF", smooth_strength=0.8),
        )
        self.assertGreater(m1["soft_anchors"], 0)
        self.assertGreaterEqual(float(w1.min()), 0.0)
        self.assertLess(float(np.max(np.abs(w1.sum(axis=1) - 1.0))), 1e-6)
        grad0 = float(np.max(np.abs(w0[e[:, 0], 0] - w0[e[:, 1], 0])))
        grad1 = float(np.max(np.abs(w1[e[:, 0], 0] - w1[e[:, 1], 0])))
        self.assertLess(grad1, grad0)


class DoubleWallMaskAndAnatomyTests(unittest.TestCase):
    def test_double_wall_hard_ties_and_detached_trim_bridge(self):
        src_v, src_t, _ = _make_grid_mesh(7, 5, lx=1.0, ly=0.6, z=0.0)
        src_w = np.column_stack([1.0 - src_v[:, 0], src_v[:, 0]])
        n_s = len(src_v)
        # Outer shell at z=0.025 (normals +Z), inner lining at z=0.010 (flipped normals -Z),
        # plus detached fur trim strip at z=0.038 (slightly above outer shell)
        outer_v = src_v + np.array([0.0, 0.0, 0.025])
        inner_v = src_v + np.array([0.0, 0.0, 0.010])
        inner_t = src_t[:, [0, 2, 1]] + n_s
        trim_v, trim_t, _ = _make_grid_mesh(4, 2, lx=0.5, ly=0.15, z=0.042)
        trim_v[:, 0] += 0.25
        trim_v[:, 1] += 0.20
        trim_t = trim_t + 2 * n_s
        tgt_v = np.vstack([outer_v, inner_v, trim_v])
        tgt_t = np.vstack([src_t, inner_t, trim_t])
        tgt_e = np.unique(np.sort(np.vstack([tgt_t[:, [0, 1]], tgt_t[:, [1, 2]], tgt_t[:, [2, 0]]]), axis=1), axis=0)

        w, meta = core.transfer_weights_inpaint_arrays(
            tgt_v, tgt_t, tgt_e, src_v, src_t, src_w,
            options=spec.normalize_transfer_options(
                inpaint_mode="POINT", anatomy_guard="OFF", smooth_strength=0.0,
                max_distance=0.035, preserve_rigid_islands=False,
            ),
        )
        self.assertEqual(meta["inner_lining_verts"], n_s)
        self.assertEqual(meta["shell_hard_ties"], n_s)
        self.assertLess(float(np.max(np.abs(w[:n_s] - w[n_s:2 * n_s]))), 1e-12)
        # Detached flexible trim strip (beyond max_distance=0.035) bridged smoothly via POINT cross-shell edges
        trim_w = w[2 * n_s:]
        self.assertGreaterEqual(float(trim_w.min()), 0.0)
        self.assertLess(float(np.max(np.abs(trim_w.sum(axis=1) - 1.0))), 1e-6)
        self.assertLess(float(np.max(np.abs(trim_w[:, 1] - trim_v[:, 0]))), 0.12)
        # With preserve_rigid_islands=True, a small compact detached button (<= 6% diag) is unified as a rigid island
        btn_v, btn_t, _ = _make_grid_mesh(2, 2, lx=0.03, ly=0.03, z=0.035)
        btn_v[:, 0] += 0.48
        btn_v[:, 1] += 0.28
        btn_t = btn_t + len(tgt_v)
        tv_b = np.vstack([tgt_v, btn_v])
        tt_b = np.vstack([tgt_t, btn_t])
        te_b = np.unique(np.sort(np.vstack([tt_b[:, [0, 1]], tt_b[:, [1, 2]], tt_b[:, [2, 0]]]), axis=1), axis=0)
        w_rig, meta_rig = core.transfer_weights_inpaint_arrays(
            tv_b, tt_b, te_b, src_v, src_t, src_w,
            options=spec.normalize_transfer_options(
                inpaint_mode="POINT", anatomy_guard="OFF", smooth_strength=0.0,
                max_distance=0.035, preserve_rigid_islands=True,
            ),
        )
        self.assertGreaterEqual(meta_rig["rigid_islands_unified"], 1)
        self.assertLess(float(np.max(np.abs(w_rig[len(tgt_v):, 1] - w_rig[len(tgt_v), 1]))), 1e-6)

    def test_globally_inverted_single_sided_mesh_still_transfers(self):
        src_v, src_t, _ = _make_grid_mesh(6, 4, z=0.0, flip=False)
        src_w = np.column_stack([1.0 - src_v[:, 0], src_v[:, 0]])
        tgt_v, tgt_t, tgt_e = _make_grid_mesh(6, 4, z=0.015, flip=True)
        w, meta = core.transfer_weights_inpaint_arrays(
            tgt_v, tgt_t, tgt_e, src_v, src_t, src_w,
            options=spec.normalize_transfer_options(inpaint_mode="POINT", anatomy_guard="OFF", smooth_strength=0.0),
        )
        self.assertEqual(meta["flipped_components"], 1)
        self.assertEqual(meta["inner_lining_verts"], 0)
        self.assertEqual(meta["direct_samples"], len(tgt_v))
        self.assertLess(float(np.max(np.abs(w - src_w))), 1e-6)

    def test_transfer_mask_inpaint_mask_and_protected_budget(self):
        src_v, src_t, _ = _make_grid_mesh(7, 5, z=0.0)
        src_w = np.column_stack([1.0 - src_v[:, 0], src_v[:, 0]])
        tgt_v, tgt_t, tgt_e = _make_grid_mesh(7, 5, z=0.01)
        n = len(tgt_v)
        old_w = np.column_stack([np.full(n, 0.25), np.full(n, 0.75)])
        tmask = np.where(tgt_v[:, 0] < 0.35, 0.0, np.where(tgt_v[:, 0] > 0.65, 1.0, 0.5))
        imask = np.where((tgt_v[:, 0] >= 0.4) & (tgt_v[:, 0] <= 0.6), 1.0, 0.0)
        prot_sum = np.full(n, 0.2, dtype=np.float64)
        prot_cnt = np.ones(n, dtype=np.int32)

        w, meta = core.transfer_weights_inpaint_arrays(
            tgt_v, tgt_t, tgt_e, src_v, src_t, src_w,
            old_editable_weights=old_w, protected_weight_sum=prot_sum, protected_slot_count=prot_cnt,
            transfer_mask=tmask, inpaint_mask=imask,
            options=spec.normalize_transfer_options(inpaint_mode="SURFACE", anatomy_guard="OFF", smooth_strength=0.0, max_influences=4),
        )
        zero_m = tmask <= 1e-6
        full_m = tmask >= 1.0 - 1e-6
        self.assertGreater(meta["untouched_mask_verts"], 0)
        self.assertGreater(meta["inpaint_mask_forced"], 0)
        # Zero-mask vertices stay bit-for-bit equal to old_w
        self.assertTrue(np.array_equal(w[zero_m], old_w[zero_m]))
        # Full-mask vertices scale to residual budget (1.0 - 0.2 = 0.8)
        self.assertLess(float(np.max(np.abs(w[full_m].sum(axis=1) - 0.8))), 1e-6)

        # All vertices masked by Inpaint Mask must refuse explicitly!
        with self.assertRaisesRegex(ValueError, "Inpaint mask"):
            core.transfer_weights_inpaint_arrays(
                tgt_v, tgt_t, tgt_e, src_v, src_t, src_w,
                inpaint_mask=np.ones(n, dtype=np.float64),
                options=spec.normalize_transfer_options(anatomy_guard="OFF"),
            )
        # Impossible influence cap (protected_slot_count >= max_influences on active vertex) must refuse!
        with self.assertRaisesRegex(ValueError, "protected"):
            core.transfer_weights_inpaint_arrays(
                tgt_v, tgt_t, tgt_e, src_v, src_t, src_w,
                protected_weight_sum=np.full(n, 0.5), protected_slot_count=np.full(n, 4, dtype=np.int32),
                options=spec.normalize_transfer_options(anatomy_guard="OFF", max_influences=4),
            )

    def test_anatomy_guard_blocks_cross_limb_bleed_and_refuses_non_humanoid_when_on(self):
        # Two closely placed sheets: part 0 (torso) at x=0 and part 1 (arm_L) at x=0.02
        src_v, src_t, _ = _make_grid_mesh(5, 3, lx=0.4, ly=0.2, z=0.0)
        n_s = len(src_v)
        src_v2 = np.vstack([src_v, src_v + [0.0, 0.0, 0.015]])
        src_t2 = np.vstack([src_t, src_t + n_s])
        src_w2 = np.zeros((2 * n_s, 2), dtype=np.float64)
        src_w2[:n_s, 0] = 1.0  # torso bone
        src_w2[n_s:, 1] = 1.0  # arm bone
        src_parts = np.array([0] * n_s + [1] * n_s, dtype=np.int8)
        # Target garment on torso (part 0) at z=0.012 (closer to arm sheet z=0.015 than torso sheet z=0.0!)
        tgt_v = src_v + [0.0, 0.0, 0.012]
        tgt_e = np.unique(np.sort(np.vstack([src_t[:, [0, 1]], src_t[:, [1, 2]], src_t[:, [2, 0]]]), axis=1), axis=0)
        tgt_parts = np.zeros(n_s, dtype=np.int8)
        chains = {"torso": [0], "arm_l": [1]}

        w, meta = core.transfer_weights_inpaint_arrays(
            tgt_v, src_t, tgt_e, src_v2, src_t2, src_w2,
            tgt_parts=tgt_parts, src_parts=src_parts, chains=chains, is_sleeveless=True,
            options=spec.normalize_transfer_options(inpaint_mode="POINT", anatomy_guard="AUTO", smooth_strength=0.0),
        )
        self.assertTrue(meta["anatomy_guard_active"])
        # Sleeveless torso garment must receive ZERO arm weight despite arm sheet being closer!
        self.assertLess(float(np.max(w[:, 1])), 1e-6)
        self.assertGreater(float(np.min(w[:, 0])), 0.99)

        with self.assertRaisesRegex(ValueError, "anatomy_guard='ON'"):
            core.transfer_weights_inpaint_arrays(
                tgt_v, src_t, tgt_e, src_v, src_t, np.ones((n_s, 1)),
                options=spec.normalize_transfer_options(anatomy_guard="ON"),
            )


class CardUITransferTabTests(unittest.TestCase):
    def test_skin_voxel_transfer_tab_and_cloth_refit_card_layouts(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        calls = []

        class _SkinSrc:
            def __init__(self, target_count=1):
                self.swapped = False
                self.target_count = target_count
            def swap_transfer(self):
                self.swapped = not self.swapped
            def snapshot(self):
                return skin_voxel_card.Snapshot(
                    mesh_name="OpenVest", armature_name="HeroRig", layer_count=1,
                    keep_clear=card_keep_clear.NOTHING,
                    wt_source_name="Skin_001", wt_target_name="OpenVest",
                    wt_target_count=self.target_count, wt_target_vgroups=("TransferMask", "InpaintMask"),
                    wt_native_eigen=True, wt_source_weighted=True,
                )
            def apply(self, action, voxel_res, _host=None, params=None):
                calls.append((action, dict(params or {})))
                return (True, "success", "Transferred", "800 direct · 200 inpainted")

        src = _SkinSrc(target_count=1)
        card = skin_voxel_card.SkinVoxelCard(src)
        card.select_target_tab("weight_transfer")
        self.assertEqual(card.active_tab, "weight_transfer")
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[2], 535)
                self.assertIn("wt_transfer", plan.hit_actions())
                self.assertIn("wt_swap", plan.hit_actions())
        # Multi-target batch disables Swap to prevent accidental batch swap
        src.target_count = 2
        plan_multi = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("wt_transfer", plan_multi.hit_actions())
        src.target_count = 1
        card.act("wt_preset:LOOSE_PROPS", None, host)
        self.assertEqual(card.wt_anatomy_guard, "OFF")
        self.assertFalse(card.wt_use_auto_dist)
        card.act("toggle_wt_opts", None, host)
        card.act("wt_inpaint_mode", "SURFACE", host)
        card.act("wt_transfer_mask", "TransferMask", host)
        card.act("toggle_wt_inv_tmask", None, host)
        card.act("wt_inpaint_mask", "InpaintMask", host)
        card.act("wt_swap", None, host)
        self.assertTrue(src.swapped)
        card.act("wt_transfer", None, host)
        self.assertEqual(calls[-1][0], "wt_transfer")
        self.assertEqual(calls[-1][1]["wt_inpaint_mode"], "SURFACE")
        self.assertEqual(calls[-1][1]["wt_transfer_mask"], "TransferMask")
        self.assertTrue(calls[-1][1]["wt_invert_tmask"])
        self.assertEqual(calls[-1][1]["wt_inpaint_mask"], "InpaintMask")

        # ClothRefitCard default is ROBUST_INPAINT & exposes Transfer Weights button without overflowing 1280x680
        c_calls = []
        c_src = SimpleNamespace(
            snapshot=lambda: cloth_refit_card.Snapshot(
                body_name="Skin_001", garment_name="OpenVest", armature_name="HeroRig",
                garment_verts=2400, selected_count=2,
            ),
            apply=lambda action, opts, _h: c_calls.append((action, dict(opts))) or (True, "success", "OK", ""),
            swap=lambda: None,
        )
        c_card = cloth_refit_card.ClothRefitCard(c_src)
        self.assertEqual(c_card.weight_transfer_mode, "ROBUST_INPAINT")
        plan_c = c_card.layout(VIEW, 1280, 680, 1.0, kit.UiState())
        self.assertLessEqual(plan_c.card[3], 625.0)
        self.assertFalse(bool(plan_c.scroll))
        self.assertIn("transfer_weights_only", plan_c.hit_actions())
        c_card.act("transfer_weights_only", None, host)
        self.assertEqual(c_calls[-1][0], "transfer_weights_only")
        self.assertEqual(c_calls[-1][1]["inpaint_mode"], "POINT")


class AuditHardeningRegressionTests(unittest.TestCase):
    """Adversarial regressions locking down Astra 6.3 XHigh audit findings."""

    def test_equilibrated_pcg_multiscale_components_and_negative_anchor_rejection(self):
        # P0 #2: two disconnected 4-vertex paths with conductances 1.0 vs 1e-10
        edges = np.array([[0, 1], [1, 2], [2, 3], [4, 5], [5, 6], [6, 7]], dtype=np.int32)
        ew = np.array([1.0, 1.0, 1.0, 1e-10, 1e-10, 1e-10], dtype=np.float64)
        ck = np.array([1, 0, 0, 1, 1, 0, 0, 1], dtype=np.uint8)
        cs = np.zeros(8, dtype=np.float64)
        anc = np.zeros((8, 2), dtype=np.float64)
        anc[0] = [1.0, 0.0]
        anc[3] = [0.0, 1.0]
        anc[4] = [1.0, 0.0]
        anc[7] = [0.0, 1.0]
        so, sb, sw = solver.dense_anchors_to_csr(anc, ck == 1)
        out_np, _ = solver.solve_harmonic_inpaint(8, edges, ew, ck, cs, so, sb, sw, 2, backend="NUMPY")
        self.assertAlmostEqual(float(out_np[5, 0]), 2.0 / 3.0, places=5)
        self.assertAlmostEqual(float(out_np[6, 0]), 1.0 / 3.0, places=5)
        if solver.weight_inpaint_native_available():
            out_pcg, st_pcg = solver.solve_harmonic_inpaint(8, edges, ew, ck, cs, so, sb, sw, 2, backend="PCG")
            self.assertEqual(st_pcg["backend"], "NATIVE_PCG")
            self.assertAlmostEqual(float(out_pcg[5, 0]), 2.0 / 3.0, places=5)
            self.assertAlmostEqual(float(out_pcg[6, 0]), 1.0 / 3.0, places=5)
            # P1 #25: strictly negative anchor sample must be rejected on all-hard path
            ck_all = np.ones(2, dtype=np.uint8)
            with self.assertRaises(RuntimeError):
                solver.solve_harmonic_inpaint(
                    2, np.array([[0, 1]], dtype=np.int32), np.array([1.0]),
                    ck_all, np.zeros(2), np.array([0, 2, 3], dtype=np.int32),
                    np.array([0, 1, 0], dtype=np.int32), np.array([-1e-12, 3e-12, 1.0]),
                    2, backend="NATIVE",
                )

    def test_post_sum_cotangent_clamping_parity(self):
        # P0 #4: shared edge (0,1) with +acute and -obtuse incident triangles must sum BEFORE clamping
        v = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.5, 10.0, 0.0],   # skinny acute opposite angle -> positive half-cotangent
            [0.5, -0.05, 0.0],  # flat obtuse opposite angle -> smaller negative half-cotangent
        ], dtype=np.float64)
        t = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int32)
        e_np, w_np, _ = np_sol.build_cotangent_graph_numpy(v, t)
        idx01 = [i for i, (a, b) in enumerate(e_np.tolist()) if (a, b) == (0, 1)][0]
        # True sum = 0.5*(10/0.5 - 0.05/0.5)? Exact cot at v2: (0.5, -10).(-0.5, -10)/(10) = 99.75/10 = 9.975 -> half=4.9875
        # Exact cot at v3: (0.5, 0.05).(-0.5, 0.05)/(0.05) = -0.2475/0.05 = -4.95 -> half=-2.475; sum = +2.5125!
        self.assertAlmostEqual(float(w_np[idx01]), 2.5125, places=6)
        if solver.weight_inpaint_native_available():
            e_cc, w_cc, _ = solver.build_cotangent_graph(v, t)
            self.assertTrue(np.array_equal(e_cc, e_np))
            self.assertLess(float(np.max(np.abs(w_cc - w_np))), 1e-12)

    def test_exact_voronoi_closest_point_and_micro_triangle_barycentrics(self):
        # P0 #5: query (2.0, 0.5, 0.0) to triangle (0,0)-(1,0)-(0,1) -> exact closest point is vertex (1,0,0)!
        tri_v = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        tri_t = np.array([[0, 1, 2]], dtype=np.int32)
        _hi, hp, _hn = finish.closest_point_on_triangles_numpy(np.array([[2.0, 0.5, 0.0]]), tri_v, tri_t)
        self.assertLess(float(np.linalg.norm(hp[0] - np.array([1.0, 0.0, 0.0]))), 1e-12)
        # P0 #6: micro triangle with side 5e-5 m must NOT collapse to (1/3, 1/3, 1/3)
        s = 5e-5
        a = np.array([[0.0, 0.0, 0.0]])
        b = np.array([[s, 0.0, 0.0]])
        c = np.array([[0.0, s, 0.0]])
        p = np.array([[0.9 * s, 0.05 * s, 0.0]])
        bary = finish.compute_barycentric_batch(p, a, b, c)[0]
        self.assertAlmostEqual(float(bary[0]), 0.05, places=5)
        self.assertAlmostEqual(float(bary[1]), 0.90, places=5)
        self.assertAlmostEqual(float(bary[2]), 0.05, places=5)

    def test_locked_source_column_and_cap_and_hard_tie_mask_blending(self):
        # P0 #7: locked source bone A (col 0) = 0.6, solved=(0.9, 0.1), cap=2 -> editable MUST put 0.4 on col 1!
        fw, _ = finish.finalize_masks_and_limits(
            np.array([[0.9, 0.1]], dtype=np.float64),
            protected_weight_sum=np.array([0.6]),
            protected_slot_count=np.array([1], dtype=np.int32),
            editable_col_mask=np.array([False, True]),
            max_influences=2,
        )
        self.assertAlmostEqual(float(fw[0, 0]), 0.0, places=9)
        self.assertAlmostEqual(float(fw[0, 1]), 0.4, places=9)
        # P1 #18a: 5 protected slots with residual=0 still violates max_influences=4
        with self.assertRaisesRegex(ValueError, "exceeding max_influences=4"):
            finish.finalize_masks_and_limits(
                np.array([[1.0, 0.0]]),
                protected_weight_sum=np.array([1.0]),
                protected_slot_count=np.array([5], dtype=np.int32),
                max_influences=4,
            )
        # P1 #18b: small residual 0.0002 split across 4 bones -> pruned below 1e-4 -> strongest rescued to 0.0002!
        fw2, _ = finish.finalize_masks_and_limits(
            np.array([[0.25, 0.25, 0.26, 0.24]]),
            protected_weight_sum=np.array([0.9998]),
            protected_slot_count=np.array([1], dtype=np.int32),
            max_influences=4,
            min_weight=1e-4,
        )
        self.assertAlmostEqual(float(fw2[0].sum()), 0.0002, places=7)
        self.assertAlmostEqual(float(fw2[0, 2]), 0.0002, places=7)
        # P1 #17: hard tie with transfer_mask=0.5 and DIFFERENT old_w must NOT overwrite inner blend!
        fw3, _ = finish.finalize_masks_and_limits(
            np.array([[1.0, 0.0], [1.0, 0.0]]),
            old_editable_w=np.array([[1.0, 0.0], [0.0, 1.0]]),
            transfer_mask=np.array([0.5, 0.5]),
            hard_ties=[(1, 0)],
        )
        self.assertAlmostEqual(float(fw3[1, 0]), 0.5, places=6)
        self.assertAlmostEqual(float(fw3[1, 1]), 0.5, places=6)

    def test_isolated_edge_solver_and_options_and_surface_inpaint_mask_and_inverted_double_wall(self):
        # P1 #11: solve_weights_on_isolated_edges mixed confidence
        w_iso, ok_iso = solver.solve_weights_on_isolated_edges(
            np.array([[1.0, 0.0], [0.0, 0.0], [0.0, 1.0]]),
            np.array([True, False, True]),
            np.array([[0, 1], [1, 2]], dtype=np.int32),
            None,
            None,
        )
        self.assertTrue(bool(np.all(ok_iso)))
        self.assertAlmostEqual(float(w_iso[1, 0]), 0.5, places=6)

        # P1 #24 & #26: dict options respected, NaN rejected, empty src_tris rejected
        o_dict = spec.coerce_transfer_options({"inpaint_mode": "SURFACE", "max_influences": 2})
        self.assertEqual(o_dict.inpaint_mode, "SURFACE")
        self.assertEqual(o_dict.max_influences, 2)
        with self.assertRaises(ValueError):
            spec.normalize_transfer_options(max_distance=float("nan"))
        v, t, e = _make_grid_mesh(4, 3)
        with self.assertRaisesRegex(ValueError, "no triangles"):
            core.transfer_weights_inpaint_arrays(v, t, e, v, np.zeros((0, 3), dtype=np.int32), np.ones((len(v), 1)))

        # P1 #12: disconnected component fully covered by inpaint_mask in SURFACE mode must raise
        src_w = np.column_stack([1.0 - v[:, 0], v[:, 0]])
        v2 = np.vstack([v + [0, 0, 0.01], v + [0, 0, 0.015]])
        t2 = np.vstack([t, t + len(v)])
        e2 = np.vstack([e, e + len(v)])
        imask = np.array([0.0] * len(v) + [1.0] * len(v), dtype=np.float64)
        with self.assertRaisesRegex(ValueError, "no legal confident anchor"):
            core.transfer_weights_inpaint_arrays(
                v2, t2, e2, v, t, src_w, inpaint_mask=imask,
                options={"inpaint_mode": "SURFACE", "anatomy_guard": "OFF"},
            )

        # P1 #16: globally inverted double wall (both outer & inner windings flipped) still detected & hard-tied!
        sv, st, _ = _make_grid_mesh(6, 4, lx=1.0, ly=0.6, z=0.0)
        sw = np.column_stack([1.0 - sv[:, 0], sv[:, 0]])
        ns = len(sv)
        outer_v = sv + [0.0, 0.0, 0.025]
        inner_v = sv + [0.0, 0.0, 0.010]
        # Flip BOTH windings (outer faces -Z inward, inner faces +Z outward)!
        outer_t_inv = st[:, [0, 2, 1]]
        inner_t_inv = st + ns
        tv_inv = np.vstack([outer_v, inner_v])
        tt_inv = np.vstack([outer_t_inv, inner_t_inv])
        te_inv = np.unique(np.sort(np.vstack([tt_inv[:, [0, 1]], tt_inv[:, [1, 2]], tt_inv[:, [2, 0]]]), axis=1), axis=0)
        w_inv, m_inv = core.transfer_weights_inpaint_arrays(
            tv_inv, tt_inv, te_inv, sv, st, sw,
            options={"inpaint_mode": "POINT", "anatomy_guard": "OFF", "smooth_strength": 0.0},
        )
        self.assertGreaterEqual(m_inv["flipped_components"], 2)
        self.assertEqual(m_inv["inner_lining_verts"], ns)
        self.assertEqual(m_inv["shell_hard_ties"], ns)
        self.assertLess(float(np.max(np.abs(w_inv[:ns] - w_inv[ns:]))), 1e-12)


class DualAuditHardeningRegressionTests(unittest.TestCase):
    """Adversarial regressions locking down Neon XHigh + Astra 6.3 XHigh dual CLI audit findings."""

    def test_ui_choice_enums_match_canonical_spec_enums(self):
        # Neon P0-3 / Astra P0-05: UI enum tokens must ALWAYS belong to weight_inpaint_spec enums!
        self.assertTrue({k for k, _ in transfer_tab.WT_INPAINT_CHOICES}.issubset(spec.INPAINT_MODES))
        self.assertTrue({k for k, _ in transfer_tab.WT_ANATOMY_CHOICES}.issubset(spec.ANATOMY_GUARD_MODES))
        self.assertTrue({k for k, _ in transfer_tab.WT_BIND_CHOICES}.issubset(spec.BIND_ARMATURE_MODES))
        for k, _ in transfer_tab.WT_BIND_CHOICES:
            o = spec.normalize_transfer_options(bind_armature=k)
            self.assertEqual(o.bind_armature, k)

    def test_numpy_tiny_conductance_and_unconverged_pcg_failure(self):
        # Neon P0-7 / Astra P0-04: equilibrated NumPy solver handles 1e-16 edge weights and refuses unconverged PCG!
        edges = np.array([[0, 1]], dtype=np.int32)
        ew = np.array([1e-16], dtype=np.float64)
        ck = np.array([solver.CONSTRAINT_HARD, solver.CONSTRAINT_UNKNOWN], dtype=np.uint8)
        cs = np.zeros(2, dtype=np.float64)
        so, sb, sw = solver.dense_anchors_to_csr(np.array([[1.0], [0.0]]), ck == solver.CONSTRAINT_HARD)
        out, st = solver.solve_harmonic_inpaint(2, edges, ew, ck, cs, so, sb, sw, 1, backend="NUMPY")
        self.assertAlmostEqual(float(out[1, 0]), 1.0, places=9)
        self.assertEqual(st["backend"], "NUMPY")
        self.assertLessEqual(float(st["maximum_residual"]), 1e-4)

        # Unconverged 1-iter NumPy PCG on a long path MUST raise RuntimeError
        n = 16
        p_edges = np.column_stack([np.arange(n - 1, dtype=np.int32), np.arange(1, n, dtype=np.int32)])
        p_ck = np.zeros(n, dtype=np.uint8)
        p_ck[0] = solver.CONSTRAINT_HARD
        p_ck[-1] = solver.CONSTRAINT_HARD
        p_anc = np.zeros((n, 2), dtype=np.float64)
        p_anc[0] = [1.0, 0.0]
        p_anc[-1] = [0.0, 1.0]
        pso, psb, psw = solver.dense_anchors_to_csr(p_anc, p_ck == solver.CONSTRAINT_HARD)
        with self.assertRaisesRegex(RuntimeError, "validation failed|partition error"):
            np_sol.solve_harmonic_numpy(
                n, p_edges, np.ones(n - 1), p_ck, np.zeros(n), pso, psb, psw, 2,
                max_iters=1, rel_tol=1e-12,
            )

    def test_cotangent_even_right_triangle_and_collinear_degenerate_parity(self):
        # Astra P1-01 & P1-02: even-length positive median parity and collinear degenerate triangle skipping
        v_rt = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        t_rt = np.array([[0, 1, 2]], dtype=np.int32)
        e_np, w_np, m_np = np_sol.build_cotangent_graph_numpy(v_rt, t_rt)
        self.assertEqual(len(e_np), 3)
        self.assertTrue(np.all(w_np > 0.0))
        if solver.weight_inpaint_native_available():
            e_cc, w_cc, m_cc = solver.build_cotangent_graph(v_rt, t_rt)
            self.assertTrue(np.array_equal(e_cc, e_np))
            self.assertLess(float(np.max(np.abs(w_cc - w_np))), 1e-12)
            self.assertLess(float(np.max(np.abs(m_cc - m_np))), 1e-12)

        v_col = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0]], dtype=np.float64)
        e_cnp, w_cnp, _ = np_sol.build_cotangent_graph_numpy(v_col, t_rt)
        self.assertEqual(len(e_cnp), 0)
        self.assertEqual(len(w_cnp), 0)
        if solver.weight_inpaint_native_available():
            e_ccc, w_ccc, _ = solver.build_cotangent_graph(v_col, t_rt)
            self.assertEqual(len(e_ccc), 0)
            self.assertEqual(len(w_ccc), 0)

    def test_double_wall_inpaint_mask_on_inner_lining_demotes_to_soft_bridge(self):
        # Neon P0-8 / Astra P0-14: painting Inpaint Mask across entire inner lining must demote hard ties to soft bridges
        src_v, src_t, _ = _make_grid_mesh(6, 4, lx=1.0, ly=0.6, z=0.0)
        src_w = np.column_stack([1.0 - src_v[:, 0], src_v[:, 0]])
        ns = len(src_v)
        outer_v = src_v + [0.0, 0.0, 0.025]
        inner_v = src_v + [0.0, 0.0, 0.010]
        inner_t = src_t[:, [0, 2, 1]] + ns
        tgt_v = np.vstack([outer_v, inner_v])
        tgt_t = np.vstack([src_t, inner_t])
        tgt_e = np.unique(np.sort(np.vstack([tgt_t[:, [0, 1]], tgt_t[:, [1, 2]], tgt_t[:, [2, 0]]]), axis=1), axis=0)
        imask = np.array([0.0] * ns + [1.0] * ns, dtype=np.float64)
        w, meta = core.transfer_weights_inpaint_arrays(
            tgt_v, tgt_t, tgt_e, src_v, src_t, src_w, inpaint_mask=imask,
            options={"inpaint_mode": "POINT", "anatomy_guard": "OFF", "smooth_strength": 0.0},
        )
        self.assertEqual(meta["shell_hard_ties"], 0)
        self.assertGreaterEqual(meta["shell_lining_bridges"], ns)
        self.assertLess(float(np.max(np.abs(w.sum(axis=1) - 1.0))), 1e-6)
        self.assertLess(float(np.max(np.abs(w[:ns] - w[ns:]))), 0.15)

    def test_tiny_residual_rescue_and_cloth_refit_mask_contract(self):
        # Astra P0-13: residual below min_weight still rescues strongest editable bone so protected + editable == 1.0
        fw, _ = finish.finalize_masks_and_limits(
            np.array([[0.3, 0.7]]),
            protected_weight_sum=np.array([0.99995]),
            protected_slot_count=np.array([1], dtype=np.int32),
            max_influences=4, min_weight=1e-4,
        )
        self.assertAlmostEqual(float(fw[0, 1]), 0.00005, places=8)
        self.assertAlmostEqual(float(fw[0].sum()), 0.00005, places=8)

        # Negative/zero max_distance rejected
        with self.assertRaises(ValueError):
            spec.normalize_transfer_options(max_distance=0.0)
        with self.assertRaises(ValueError):
            spec.normalize_transfer_options(max_distance=-0.05)

        # Astra P0-08: cloth_refit_avatar with mask auto-upgrades omitted mode & refuses explicit GEODESIC
        op_auto = validate_operation({
            "kind": "cloth_refit_avatar", "target": OBJ_TGT,
            "parameters": {"body_object": OBJ_SRC, "transfer_mask": "PatchMask"},
        })
        self.assertEqual(op_auto["parameters"]["weight_transfer_mode"], "ROBUST_INPAINT")
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "cloth_refit_avatar", "target": OBJ_TGT,
                "parameters": {
                    "body_object": OBJ_SRC, "weight_transfer_mode": "GEODESIC", "transfer_mask": "PatchMask",
                },
            })

    def test_cjk_discovery_verb_chooser_and_readiness_fallback_available(self):
        for q in ("ウェイト転送", "权重传递", "웨이트 전송"):
            act = agent_catalog_ux.search_action_catalog(query=q, scope="ACTION")
            self.assertIn("skin_weight_layer", [m["kind"] for m in act["matches"]], q)
            feat = agent_catalog_ux.search_action_catalog(query=q, scope="FEATURE")
            self.assertIn("robust_weight_transfer", [m["id"] for m in feat["matches"]], q)
        self.assertIn("skin_weight_layer", "\n".join(action_signature_card_data.TASK_VERB_CHOOSER))
        with mock.patch.object(solver, "weight_inpaint_native_available", return_value=False):
            comp = system_readiness.components_readiness()
            rw = comp["optional_backends"]["robust_weight_inpaint"]
            self.assertTrue(rw["available"])
            self.assertFalse(rw["native_accelerated"])
            self.assertTrue(rw["degraded"])
            self.assertEqual(rw["backend"], "NUMPY")


if __name__ == "__main__":
    unittest.main()
