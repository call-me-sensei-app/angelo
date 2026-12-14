# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Character Conform core solvers and frozen spec (v2.5.0, no Blender required).

Covers all 5 pure-Python/pure-NumPy modules:
1. ``char_conform_spec``: bare import without numpy/bpy, frozen UPPER_CASE tables, MODEL_FACING,
   schema validation, cross-field refusals, references, written_extra, work_counts, branding & <=500 LOC.
2. ``char_conform_landmarks``: HEAD/BODY/FULL_BODY region detection, body+head landmark extraction with
   graceful fallbacks, landmark matching/overrides, Umeyama similarity, A->T limb pose alignment, RBF warp.
3. ``char_conform_mesh3d``: mesh edges, normals, open-loop/cavity protection, X-symmetry, exact UV conform
   on shuffled topology, and full non-rigid 3D conform on head and full-body characters + custom BVH hook.
4. ``char_conform_sil2d``: exact O(W*H) Felzenszwalb-Huttenlocher mask SDF + gradients, and multi-view
   2D turnaround silhouette conforming on head and full-body characters (measuring real IoU and p95 mm).
5. ``char_conform_transfer``: FPS deformation field, 1-ring Jacobian + SVD polar local frames, shape-key
   delta rotation/scaling, bone endpoint refitting with L/R symmetry & min-length, and rigid-socket eyeball
   vs smooth lash/brow attachment transfer.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import ast
import math
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import MappingProxyType

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import action_schema_types as schema_types, char_conform_spec as spec  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_SRC = "doc:object:hero_src"
OBJ_TGT = "doc:object:hero_tgt"
OBJ_EYE_L = "doc:object:eye_l"
OBJ_LASH = "doc:object:eyelash"
OBJ_JACKET = "doc:object:jacket"

STREAM_A_MODULES = (
    "char_conform_spec.py",
    "char_conform_landmarks.py",
    "char_conform_aperture3d.py",
    "char_conform_ear3d.py",
    "char_conform_coverage.py",
    "char_conform_collar.py",
    "char_conform_face3d.py",
    "char_conform_head2d_eyes.py",
    "char_conform_head2d_feat.py",
    "char_conform_head2d_init.py",
    "char_conform_head2d_jaw.py",
    "char_conform_head2d_metrics.py",
    "char_conform_head2d_mouth.py",
    "char_conform_head2d_solve.py",
    "char_conform_head2d_surface.py",
    "char_conform_head_roi.py",
    "char_conform_hand3d.py",
    "char_conform_body3d.py",
    "char_conform_mesh3d.py",
    "char_conform_mesh3d_metrics.py",
    "char_conform_sil2d_sdf.py",
    "char_conform_sil2d_lm.py",
    "char_conform_sil2d.py",
    "char_conform_transfer.py",
    "char_conform_regions.py",
)

FORBIDDEN_BRANDS = ("metahuman", "zbrush", "maya", "houdini", "marvelous", "wrap3d", "r3ds")


def _make_uv_sphere(radius=0.12, rings=18, segs=24, center=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0)):
    """Build a UV sphere mesh with clean non-overlapping seam-split UVs and outward normals."""
    cx, cy, cz = center
    sx, sy, sz = scale
    verts, uvs = [], []
    cols = segs + 1
    for r in range(rings + 1):
        phi = math.pi * r / rings
        z = math.cos(phi)
        sin_p = math.sin(phi)
        for s in range(cols):
            theta = 2.0 * math.pi * (s % segs) / segs
            x = sin_p * math.cos(theta)
            y = sin_p * math.sin(theta)
            verts.append((cx + radius * sx * x, cy + radius * sy * y, cz + radius * sz * z))
            uvs.append((s / float(segs), 1.0 - r / float(rings)))
    tris = []
    for r in range(rings):
        for s in range(segs):
            a, b = r * cols + s, r * cols + s + 1
            c, d = (r + 1) * cols + s, (r + 1) * cols + s + 1
            if r > 0:
                tris.append((a, c, b))
            if r < rings - 1:
                tris.append((b, c, d))
    return np.array(verts, dtype=np.float64), np.array(tris, dtype=np.int32), np.array(uvs, dtype=np.float64)


def _make_open_head(scale=(1.0, 1.0, 1.0), offset=(0.0, 0.0, 0.0), jaw_scale=1.0, nose_bump=0.022):
    """Build a stylized head mesh facing -Y with nose prominence, cheekbones, eye/mouth/neck holes."""
    v, t, uv = _make_uv_sphere(radius=0.11, rings=22, segs=32, scale=(0.88, 1.02, 1.18))
    # Subtle anatomical features: chin taper, nose ridge at front (-Y), cheekbones.
    x, y, z = v[:, 0], v[:, 1], v[:, 2]
    front = y < -0.02
    nose = np.exp(-((x / 0.016) ** 2 + ((z + 0.01) / 0.024) ** 2)) * front
    v[:, 1] -= nose_bump * nose
    cheek = (np.exp(-(((np.abs(x) - 0.052) / 0.022) ** 2 + ((z + 0.015) / 0.025) ** 2))) * front
    v[:, 1] -= 0.008 * cheek
    lower = z < -0.02
    v[lower, 0] *= 0.85 + 0.15 * jaw_scale
    v[lower, 2] *= jaw_scale

    # Cut open neck bottom, left/right eye openings, and mouth opening.
    tc = v[t].mean(axis=1)
    cut_neck = tc[:, 2] < -0.105 * jaw_scale
    cut_eye_l = (tc[:, 1] < -0.06) & ((tc[:, 0] - 0.036) ** 2 + (tc[:, 2] - 0.022) ** 2 < 0.014 ** 2)
    cut_eye_r = (tc[:, 1] < -0.06) & ((tc[:, 0] + 0.036) ** 2 + (tc[:, 2] - 0.022) ** 2 < 0.014 ** 2)
    cut_mouth = (tc[:, 1] < -0.06) & ((tc[:, 0] / 0.026) ** 2 + ((tc[:, 2] + 0.052) / 0.009) ** 2 < 1.0)
    keep_t = ~(cut_neck | cut_eye_l | cut_eye_r | cut_mouth)
    t_kept = t[keep_t]

    # Compact used vertices cleanly.
    used = np.unique(t_kept.ravel())
    remap = np.full(len(v), -1, dtype=np.int32)
    remap[used] = np.arange(len(used), dtype=np.int32)
    v_out = v[used] * np.array(scale, dtype=np.float64)[None, :] + np.array(offset, dtype=np.float64)[None, :]
    return v_out, remap[t_kept], uv[used]


def _make_capsule(p0, p1, r0, r1, rings=8, segs=12):
    """Build a triangulated tapered capsule between ``p0`` and ``p1``."""
    a, b = np.asarray(p0, dtype=np.float64), np.asarray(p1, dtype=np.float64)
    axis = b - a
    length = max(float(np.linalg.norm(axis)), 1e-6)
    uz = axis / length
    ref = np.array([0.0, 1.0, 0.0]) if abs(uz[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    ux = np.cross(ref, uz)
    ux /= max(float(np.linalg.norm(ux)), 1e-9)
    uy = np.cross(uz, ux)

    verts = [a - uz * (r0 * 0.35)]
    for i in range(rings + 1):
        f = i / float(rings)
        rad = r0 * (1.0 - f) + r1 * f
        c = a + axis * f
        for s in range(segs):
            th = 2.0 * math.pi * s / segs
            verts.append(c + rad * (math.cos(th) * ux + math.sin(th) * uy))
    verts.append(b + uz * (r1 * 0.35))

    tris = []
    for s in range(segs):
        sn = (s + 1) % segs
        tris.append((0, 1 + sn, 1 + s))
    for i in range(rings):
        r_a, r_b = 1 + i * segs, 1 + (i + 1) * segs
        for s in range(segs):
            sn = (s + 1) % segs
            tris.append((r_a + s, r_a + sn, r_b + s))
            tris.append((r_a + sn, r_b + sn, r_b + s))
    top_idx = len(verts) - 1
    last_r = 1 + rings * segs
    for s in range(segs):
        sn = (s + 1) % segs
        tris.append((top_idx, last_r + s, last_r + sn))
    return np.array(verts, dtype=np.float64), np.array(tris, dtype=np.int32)


def _merge_parts(parts):
    vs, ts, off = [], [], 0
    for v, t in parts:
        vs.append(v)
        ts.append(t + off)
        off += len(v)
    return np.vstack(vs), np.vstack(ts)


def _make_humanoid(*, height=1.70, width_scale=1.0, depth_scale=1.0, arm_drop_deg=35.0, include_head=True):
    """Build a standing humanoid mesh (facing -Y, floor at z=0) with torso, limbs, feet, and optional head."""
    h = float(height)
    ang = math.radians(arm_drop_deg)
    ca, sa = math.cos(ang), math.sin(ang)
    sh_x, sh_z = 0.115 * h * width_scale, 0.81 * h
    arm_len = 0.36 * h
    parts = [
        # Torso (pelvis -> chest)
        _make_capsule((0.0, 0.0, 0.49 * h), (0.0, 0.0, 0.82 * h), 0.088 * h * width_scale, 0.105 * h * width_scale, rings=10, segs=16),
        # Neck
        _make_capsule((0.0, 0.0, 0.82 * h), (0.0, 0.0, 0.875 * h), 0.036 * h * width_scale, 0.033 * h * width_scale, rings=4, segs=12),
    ]
    if include_head:
        hv, ht, _ = _make_uv_sphere(
            radius=0.064 * h, rings=12, segs=16,
            center=(0.0, 0.0, 0.935 * h), scale=(0.88 * width_scale, 1.0 * depth_scale, 1.05),
        )
        # Small nose ridge at -Y
        front = hv[:, 1] < -0.02 * h
        hv[front, 1] -= 0.012 * h * np.exp(-((hv[front, 0] / (0.012 * h)) ** 2 + ((hv[front, 2] - 0.925 * h) / (0.018 * h)) ** 2))
        parts.append((hv, ht))
    # Arms (L and R)
    for sign in (1.0, -1.0):
        sh = np.array([sign * sh_x, 0.0, sh_z])
        tip = sh + np.array([sign * arm_len * ca, 0.0, -arm_len * sa])
        parts.append(_make_capsule(sh, tip, 0.034 * h, 0.024 * h, rings=10, segs=12))
    # Legs + forward-pointing feet (-Y)
    for sign in (1.0, -1.0):
        hip_x = sign * 0.056 * h * width_scale
        parts.append(_make_capsule((hip_x, 0.0, 0.49 * h), (hip_x * 0.95, 0.0, 0.045 * h), 0.046 * h * width_scale, 0.026 * h, rings=12, segs=12))
        parts.append(_make_capsule((hip_x * 0.95, 0.02 * h, 0.022 * h), (hip_x * 0.95, -0.095 * h * depth_scale, 0.018 * h), 0.022 * h, 0.018 * h, rings=5, segs=10))
    v, t = _merge_parts(parts)
    v[:, 1] *= depth_scale
    v[:, 2] -= v[:, 2].min()
    return v, t


class CharConformSpecTests(unittest.TestCase):
    def test_bare_import_without_numpy_or_bpy(self):
        code = (
            "import sys; sys.path.insert(0, %r); "
            "sys.modules['numpy'] = None; sys.modules['bpy'] = None; "
            "from angelo_agent import char_conform_spec as s; "
            "assert 'character_conform' in s.CHAR_CONFORM_SCHEMAS; "
            "assert s.STIFFNESS_PRESETS['BALANCED'] == 1.0"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_module_size_branding_frozen_tables_and_clean_imports(self):
        for fname in STREAM_A_MODULES:
            path = ADDON / fname
            self.assertTrue(path.is_file(), fname)
            src = path.read_text(encoding="utf-8")
            lines = src.splitlines()
            self.assertLessEqual(len(lines), 500, f"{fname} exceeds 500 lines ({len(lines)})")
            low = src.lower()
            for brand in FORBIDDEN_BRANDS:
                self.assertNotIn(brand, low, f"{fname} contains forbidden brand {brand!r}")
            self.assertNotIn("as_pointer(", src, fname)
            self.assertNotIn("SCRIPTED", src, fname)
            tree = ast.parse(src, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], {"bpy", "scipy"}, fname)
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".")[0]
                    self.assertNotIn(mod, {"bpy", "scipy"}, fname)
                    if fname == "char_conform_spec.py":
                        self.assertFalse((node.module or "").endswith("ui_text"), "spec must be MODEL_FACING")

        # Every UPPER_CASE table in char_conform_spec must be frozen (no dict/list/set).
        for name, val in vars(spec).items():
            if name.lstrip("_").isupper():
                self.assertNotIsInstance(val, (dict, list, set), f"char_conform_spec.{name} must be frozen")
        self.assertIsInstance(spec.STIFFNESS_PRESETS, MappingProxyType)
        self.assertIsInstance(spec.CHAR_CONFORM_SCHEMAS, MappingProxyType)
        self.assertIsInstance(spec.CHAR_CONFORM_MUTATIONS, MappingProxyType)
        self.assertIsInstance(spec.CHAR_CONFORM_NOTES, MappingProxyType)

    def test_schema_validation_rules_references_written_extra_and_work_counts(self):
        schema = spec.CHAR_CONFORM_SCHEMAS["character_conform"]
        rule = spec.char_conform_spec_rules()["character_conform"]

        # Valid MESH_3D CONFORM with attachments & cascade garments
        raw_params = {
            "operation": "CONFORM", "mode": "MESH_3D", "region": "FULL_BODY",
            "target_mesh": OBJ_TGT, "attachments": [OBJ_EYE_L, OBJ_LASH],
            "cascade_garments": [OBJ_JACKET],
            "landmark_pairs": [{"name": "CHIN", "source": [0, -0.1, 1.5], "target": [0, -0.1, 1.6], "weight": 2.0}],
        }
        canon = {"kind": "character_conform", "target": OBJ_SRC,
                 "parameters": schema_types._validate(raw_params, schema, "parameters")}
        rule(canon)
        self.assertEqual(spec.char_conform_references(canon), [OBJ_TGT, OBJ_EYE_L, OBJ_LASH, OBJ_JACKET])
        self.assertEqual(spec.char_conform_written_extra(canon), [OBJ_EYE_L, OBJ_LASH, OBJ_JACKET])
        v, e, f = spec.char_conform_work_counts("character_conform", canon["parameters"], (1000, 2000, 1000))
        self.assertGreater(v, 1000)

        # INSPECT does not write attachments/garments and does not require target_mesh
        insp = {"kind": "character_conform", "target": OBJ_SRC,
                "parameters": schema_types._validate({"operation": "INSPECT", "attachments": [OBJ_EYE_L]}, schema, "parameters")}
        rule(insp)
        self.assertEqual(spec.char_conform_written_extra(insp), [])
        self.assertEqual(spec.char_conform_work_counts("character_conform", insp["parameters"], (100, 200, 100)), (100, 200, 100))

        # Refusals
        bad_param_sets = [
            {"operation": "CONFORM", "mode": "MESH_3D"},  # missing target_mesh
            {"operation": "CONFORM", "mode": "HYBRID"},   # missing target_mesh
            {"operation": "CONFORM", "mode": "MESH_3D", "target_mesh": OBJ_SRC},  # self target
            {"operation": "CONFORM", "mode": "SILHOUETTE_2D", "match_by_uv": True},
            {"operation": "CONFORM", "mode": "SILHOUETTE_2D", "reference_images": {}},
            {"operation": "CONFORM", "mode": "MESH_3D", "target_mesh": OBJ_TGT, "attachments": [OBJ_TGT]},
            {"operation": "CONFORM", "mode": "MESH_3D", "target_mesh": OBJ_TGT,
             "attachments": [OBJ_EYE_L], "cascade_garments": [OBJ_EYE_L]},
        ]
        for bad in bad_param_sets:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                c = {"kind": "character_conform", "target": OBJ_SRC,
                     "parameters": schema_types._validate(bad, schema, "parameters")}
                rule(c)

        # validate_landmark_pairs edge cases
        good_lm = spec.validate_landmark_pairs([{"name": "NOSE", "source": [0, 0, 1], "target": [0, 0, 1.1]}])
        self.assertEqual(good_lm[0]["weight"], 1.0)
        for bad_lm in (
            [{"name": "  ", "source": [0, 0, 0], "target": [0, 0, 0]}],
            [{"name": "A", "source": [float("nan"), 0, 0], "target": [0, 0, 0]}],
            [{"name": "A", "source": [True, 0, 0], "target": [0, 0, 0]}],
            [{"name": "A", "source": [0, 0], "target": [0, 0, 0]}],
            [{"name": "A", "source": [0, 0, 0], "target": [0, 0, 0], "weight": 0.01}],
            [{"name": "A", "source": [0, 0, 0], "target": [0, 0, 0], "weight": 11.0}],
        ):
            with self.subTest(bad_lm=bad_lm), self.assertRaises(ValueError):
                spec.validate_landmark_pairs(bad_lm)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class CharConformLandmarksTests(unittest.TestCase):
    def test_region_detection_and_landmark_extraction(self):
        from angelo_agent import char_conform_landmarks as lm

        hv, ht, _ = _make_open_head()
        fv, ft = _make_humanoid(height=1.70, arm_drop_deg=35.0, include_head=True)
        bv, bt = _make_humanoid(height=1.70, arm_drop_deg=35.0, include_head=False)
        sv, st, _ = _make_uv_sphere(radius=0.15, rings=10, segs=12)

        self.assertEqual(lm.detect_region(hv, ht), "HEAD")
        self.assertEqual(lm.detect_region(fv, ft), "FULL_BODY")
        self.assertEqual(lm.detect_region(bv, bt), "BODY")
        self.assertEqual(lm.detect_region(sv, st), "HEAD")

        h_lm = lm.extract_mesh_landmarks(hv, ht, region="AUTO")
        self.assertEqual(h_lm["region"], "HEAD")
        for key in ("crown", "occiput", "ear_l", "ear_r", "cheek_l", "cheek_r", "neck_base"):
            self.assertIn(key, h_lm["points"])
            self.assertTrue(np.all(np.isfinite(h_lm["points"][key])))

        f_lm = lm.extract_mesh_landmarks(fv, ft, region="AUTO")
        self.assertEqual(f_lm["region"], "FULL_BODY")
        for key in ("CHEST_L", "CHEST_R", "WAIST_L", "WAIST_R", "HIP_OUT_L", "HIP_OUT_R", "CHEST_F", "CHEST_B", "crown"):
            self.assertIn(key, f_lm["points"])
        self.assertGreater(f_lm["found_count"], 5)

        # Simple low-poly sphere fallback never crashes
        s_lm = lm.extract_mesh_landmarks(sv, st, region="FULL_BODY")
        self.assertGreater(len(s_lm["points"]), 0)

    def test_match_umeyama_limb_pose_and_rbf_warp(self):
        from angelo_agent import char_conform_landmarks as lm

        src_lm = {"points": {"A": np.array([0.0, 0.0, 0.0]), "B": np.array([1.0, 0.0, 0.0])},
                  "sources": {"A": "FOUND", "B": "GUESSED"}}
        tgt_lm = {"points": {"A": np.array([0.0, 0.0, 1.0]), "B": np.array([1.0, 0.0, 1.0])},
                  "sources": {"A": "FOUND", "B": "FOUND"}}
        sp, tp, w, names = lm.match_landmarks(
            src_lm, tgt_lm,
            custom_pairs=[{"name": "B", "source": [2, 0, 0], "target": [3, 0, 0], "weight": 2.0}],
        )
        self.assertEqual(names, ["A", "B"])
        self.assertAlmostEqual(float(w[0]), 1.2, places=6)
        self.assertAlmostEqual(float(w[1]), 6.0, places=6)
        self.assertTrue(np.allclose(sp[1], [2, 0, 0]))

        # Exact weighted Umeyama similarity recovery
        rng = np.random.default_rng(7)
        pts = rng.normal(size=(24, 3))
        th = math.radians(37.0)
        r_true = np.array([[math.cos(th), -math.sin(th), 0.0], [math.sin(th), math.cos(th), 0.0], [0.0, 0.0, 1.0]])
        s_true, t_true = 1.35, np.array([0.4, -0.25, 0.8])
        tgt = lm.apply_similarity(pts, s_true, r_true, t_true)
        s_est, r_est, t_est = lm.umeyama_similarity(pts, tgt)
        self.assertAlmostEqual(s_est, s_true, places=10)
        self.assertAlmostEqual(float(np.linalg.det(r_est)), 1.0, places=10)
        self.assertTrue(np.allclose(r_est, r_true, atol=1e-10))
        self.assertTrue(np.allclose(t_est, t_true, atol=1e-10))

        # A-pose (38 deg down) -> T-pose (0 deg horizontal) arm alignment
        av, at = _make_humanoid(height=1.70, arm_drop_deg=38.0)
        tv, tt = _make_humanoid(height=1.70, arm_drop_deg=0.0)
        a_lm = lm.extract_mesh_landmarks(av, at, region="FULL_BODY")
        t_lm = lm.extract_mesh_landmarks(tv, tt, region="FULL_BODY")
        aligned = lm.align_limb_poses(av, a_lm, t_lm)
        # Arm tip vertices (x > 0.35 m) should rise sharply toward T-pose shoulder height (~1.37 m)
        arm_mask = av[:, 0] > 0.38
        self.assertGreater(float(np.mean(aligned[arm_mask, 2])), float(np.mean(av[arm_mask, 2])) + 0.14)

        # 3D RBF warp exactness on nonlinear deformation + coplanar safety
        warp = lm.fit_rbf_warp(pts, tgt + 0.05 * np.sin(pts), reg=0.0)
        pred = lm.eval_rbf_warp(warp, pts)
        self.assertTrue(np.allclose(pred, tgt + 0.05 * np.sin(pts), atol=1e-7))
        coplanar = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        w_cop = lm.fit_rbf_warp(coplanar, coplanar + np.array([0.1, 0.2, 0.0]), reg=1e-4)
        q_z = lm.eval_rbf_warp(w_cop, np.array([[0.5, 0.5, 2.0]]))
        self.assertAlmostEqual(float(q_z[0, 2]), 2.0, places=4)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class CharConformMesh3DTests(unittest.TestCase):
    @staticmethod
    def _sheet():
        v = np.array([[x, y, 0.0] for y in range(5) for x in range(5)]) * 0.01
        t = np.array([tri for i in range(20) if i % 5 < 4
                      for tri in ((i, i + 1, i + 5), (i + 5, i + 1, i + 6))])
        return v, t

    def test_neck_overhang_tapers_only_below_a_closed_unlocked_cut(self):
        from angelo_agent import char_conform_collar as collar, char_conform_mesh3d as mesh

        # Two concentric capped cylinders with different lengths. Orient
        # the cut away from world Z and repeat in a translated frame.
        ring = np.arange(12)
        angles = ring * (2.0 * np.pi / len(ring))
        sides = [(i, j, i + 12) for i, j in zip(ring, np.roll(ring, -1))]
        sides += [(j, j + 12, i + 12) for i, j in zip(ring, np.roll(ring, -1))]
        cap = [(0, i + 1, i) for i in range(1, 11)]
        tris = np.array(sides + [(a + 12, c + 12, b + 12) for a, b, c in cap] + cap)
        for tilt in (0., 0.35):
            normal = np.array([0., math.sin(tilt), math.cos(tilt)])
            center = np.array([0.17, 0.03, -0.02])
            circle = center + 0.05 * (np.cos(angles)[:, None] * [1., 0., 0.] +
                                     np.sin(angles)[:, None] * np.cross(normal, [1., 0., 0.]))
            v = np.vstack([circle - 0.04 * normal, circle + 0.1 * normal])
            target = np.vstack([circle, circle + 0.1 * normal])
            free = np.zeros(len(v), dtype=bool)
            lower = np.arange(len(v)) < 12

            def nearest(points):
                return points - np.minimum((points - center) @ normal, 0.)[:, None] * normal, None

            def fit(source_t=tris, target_t=tris, pins=free, cut=(center, normal), query=nearest):
                return collar.taper_neck_overhang(v, source_t, mesh.build_mesh_edges(source_t), v, target,
                                                target_t, cut, lower, pins, 0.2, query)

            fitted, distances = fit()
            np.testing.assert_array_equal(fitted[~lower], v[~lower])
            np.testing.assert_allclose(distances, np.linalg.norm(fitted - nearest(fitted)[0], axis=1) * 1000.)
            self.assertTrue(np.all((distances[lower] > 0) & (distances[lower] < 40)))
            self.assertTrue(np.all(np.linalg.norm(fitted[lower] - center, axis=1) > 0.025))
            opened = tris[:-len(cap)]
            for options in (dict(source_t=opened), dict(target_t=opened), dict(cut=None),
                            dict(pins=np.arange(len(v)) == 1)):
                same, error = fit(**options)
                np.testing.assert_array_equal(same, v)
                np.testing.assert_allclose(error[lower], 40.)

            # Reject a candidate if a new closest-surface query disagrees
            # with the predicted improvement, even at a single vertex.
            def unreliable(points):
                hit, _ = nearest(points)
                if points is not v:
                    hit[0] += normal
                return hit, None

            np.testing.assert_array_equal(fit(query=unreliable)[0], v)

            # A failed final check must keep the first accepted fit,
            # including its distances. The refined fit stays below the cut.
            inspected = []

            def reject_refinement(points):
                inspected.append(points.copy())
                hit, _ = nearest(points)
                if len(inspected) == 3:
                    hit[0] += normal
                return hit, None

            first, initial_error = fit(query=reject_refinement)
            self.assertEqual(len(inspected), 3)
            np.testing.assert_array_equal(first, inspected[1])
            np.testing.assert_allclose(initial_error, np.linalg.norm(first - nearest(first)[0], axis=1) * 1000.)
            self.assertTrue(np.all(distances[lower] < initial_error[lower]))
            self.assertTrue(np.all((fitted[lower] - center) @ normal < 0.0))

    def test_pinched_faces_can_recover_without_stretching_every_neighbour(self):
        from angelo_agent import char_conform_mesh3d as mesh, char_conform_transfer as xf

        # The pinned outline leaves too little room for every face to
        # reach its preferred area, but the fan can still stay upright.
        rest = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [1., 1., 0.], [0.5, 0.5, 0.]])
        tris = np.array([[0, 1, 4], [1, 3, 4], [3, 2, 4], [2, 0, 4]])
        edges = mesh.build_mesh_edges(tris)
        locks = np.arange(5) != 4
        for width, height in ((2., 0.04), (3., 0.03), (4., 0.03)):
            v = rest.copy()
            v[2:4, 0] = 0.5 + width * np.array([-0.5, 0.5])
            v[:, 1] *= height
            out = xf.repair_foldovers(rest, v, tris, edges, locks, keep_facing=True)
            np.testing.assert_array_equal(v[locks], out[locks])
            self.assertTrue(0 < out[-1, 1] < height)
            self.assertFalse(xf.compute_local_foldover_mask(rest, out, tris, edges)[0].any())

    def test_final_area_repair_respects_rotation_neighbours_and_pins(self):
        from angelo_agent import char_conform_mesh3d as mesh, char_conform_transfer as xf

        v, t = self._sheet()
        edges = mesh.build_mesh_edges(t)
        turned = v * [-1.0, 1.0, -1.0]
        np.testing.assert_array_equal(xf.repair_foldovers(v, turned, t, edges, None), turned)
        flipped = v.copy()
        flipped[12, 0] += 0.012
        self.assertGreater(xf.local_foldover_pct(v, flipped, t, edges), 0.0)
        lock = np.ones(len(v))
        np.testing.assert_array_equal(xf.repair_foldovers(v, flipped, t, edges, lock), flipped)
        lock[12] = 0.0
        fixed = xf.repair_foldovers(v, flipped, t, edges, lock)
        np.testing.assert_array_equal(fixed[lock > 0], v[lock > 0])
        self.assertEqual(xf.local_foldover_pct(v, fixed, t, edges), 0.0)
        self.assertGreater(fixed[12, 0], v[12, 0])  # Preserve the valid portion of the edit.

    def test_uv_reports_collapsed_faces_without_moving_the_correspondence(self):
        from angelo_agent import char_conform_mesh3d as mesh

        v, t = self._sheet()
        uv = v[:, :2] * 10
        picked = uv.copy()
        picked[12] = uv[13]
        lock = np.zeros(len(v))
        lock[0] = 1.0
        out, report = mesh.conform_mesh_3d(
            v, t, v + 0.01, t, region="HEAD", match_by_uv=True, src_uvs=picked, tgt_uvs=uv,
            lock_weights=lock, lock_behavior="PIN_WORLD",
        )
        np.testing.assert_array_equal(out[0], v[0])
        np.testing.assert_allclose(out[12], out[13])
        self.assertGreaterEqual(report["local_foldover_pct"], 200.0 / len(t))

    def test_detail_projection_uses_only_compatible_unprotected_vertices(self):
        from angelo_agent import char_conform_coverage as coverage, char_conform_mesh3d as mesh

        v, t = self._sheet()
        edges = mesh.build_mesh_edges(t)
        target = v.copy()
        target[[6, 11, 12, 13], 2] = 0.0003
        normals = np.tile([0.0, 0.0, 1.0], (len(v), 1))
        normals[6] *= -1
        lock = np.zeros(len(v))
        lock[11] = 1.0
        protected = np.arange(len(v)) == 13
        args = (v, t, edges, lambda _pts: (target, normals), 1.0, np.zeros(len(v), bool),
                np.zeros(len(v)), lock, 0.1)
        smooth = coverage.remove_lowfreq_normal_bias(*args)
        detail = coverage.remove_lowfreq_normal_bias(*args, detail=1.0, protected=protected)
        np.testing.assert_array_equal(detail[[6, 11]], v[[6, 11]])
        np.testing.assert_array_equal(detail[13], smooth[13])
        self.assertLess(abs(target[12, 2] - detail[12, 2]), abs(target[12, 2] - smooth[12, 2]))

    def test_detail_never_crosses_the_local_target_plane(self):
        from angelo_agent import char_conform_coverage as coverage, char_conform_mesh3d as mesh

        v, t = self._sheet()
        edges = mesh.build_mesh_edges(t)
        target = v.copy()
        target[:, 2] = 0.00035
        target[[6, 12, 13], 2] = [0.0, -0.00002, 0.00001]
        normals = np.tile([0.0, 0.0, 1.0], (len(v), 1))
        for scale in (0.2, 3.0):
            for detail in (0.35, 1.0):
                out = coverage.remove_lowfreq_normal_bias(
                    scale * v, t, edges, lambda _: (scale * target, normals), 1.0,
                    np.zeros(len(v), bool), np.zeros(len(v)), np.zeros(len(v)), 0.1 * scale, detail=detail,
                )
                np.testing.assert_array_equal(out[6], scale * v[6])
                self.assertTrue(np.all(out[:, 2] >= scale * np.minimum(0, target[:, 2])))
                self.assertTrue(np.all(out[:, 2] <= scale * np.maximum(0, target[:, 2])))
                self.assertGreater(out[7, 2], 0)

    def test_detail_reassesses_normal_gap_without_chasing_a_distant_edge(self):
        from angelo_agent import char_conform_coverage as coverage, char_conform_mesh3d as mesh

        verts, tris = self._sheet()
        edges = mesh.build_mesh_edges(tris)
        normals = np.tile([0., 0., 1.], (len(verts), 1))

        def displaced(lateral, detail):
            target = verts.copy()
            target[12] += [lateral, 0., 0.003]
            calls = []

            def query(points):
                calls.append(len(points))
                return target, normals

            out = coverage.remove_lowfreq_normal_bias(
                verts, tris, edges, query, 1.0, np.zeros(len(verts), bool),
                np.zeros(len(verts)), np.zeros(len(verts)), 1.0, detail=detail,
            )
            self.assertEqual(calls, [len(verts)])
            np.testing.assert_array_equal(out[:, :2], verts[:, :2])
            return out[12, 2]

        direct = displaced(0., 1.)
        self.assertAlmostEqual(direct, 0.003, delta=1e-6)
        self.assertLess(displaced(0., 0.65), direct)
        self.assertLess(displaced(0.003, 1.), direct)
        # A hit just outside the local radius stays ineligible even if
        # the smoothed displacement would bring it within reach.
        self.assertEqual(displaced(0.0042, 1.), displaced(0.0042, 0.))

    def test_edges_normals_protected_loops_symmetry_and_uv_conform(self):
        from angelo_agent import char_conform_mesh3d as m3d

        hv, ht, huv = _make_open_head()
        edges = m3d.build_mesh_edges(ht)
        self.assertEqual(edges.dtype, np.int32)
        self.assertTrue(np.all(edges[:, 0] < edges[:, 1]))

        normals = m3d.compute_vertex_normals(hv, ht)
        self.assertTrue(np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-6))

        prot = m3d.classify_protected_vertices(hv, ht, region="HEAD")
        self.assertEqual(len(prot), len(hv))
        self.assertGreater(int(np.count_nonzero(prot >= 0.99)), 10)  # open eye/mouth/neck boundaries
        self.assertGreater(int(np.count_nonzero(prot == 0.0)), 10)   # interior cranium unprotected

        # X-symmetry restoration
        asym = hv.copy()
        asym[asym[:, 0] > 0.02, 0] += 0.015
        sym = m3d.enforce_symmetry_x(asym, hv, pivot_x=0.0, strength=1.0)
        self.assertAlmostEqual(float(sym[:, 0].max() + sym[:, 0].min()), 0.0, places=6)

        # Exact UV conform on vertex-order shuffled and reshaped target
        tv, tt, tuv = _make_open_head(scale=(1.15, 0.95, 1.08), offset=(0.05, -0.02, 0.12), jaw_scale=1.18)
        rng = np.random.default_rng(13)
        perm = rng.permutation(len(tv))
        inv_perm = np.argsort(perm)
        tv_shuf, tt_shuf, tuv_shuf = tv[perm], inv_perm[tt], tuv[perm]
        conformed, uv_stats = m3d.conform_by_uv(hv, huv, tv_shuf, tt_shuf, tuv_shuf)
        self.assertEqual(uv_stats["fallback_count"], 0)
        self.assertAlmostEqual(uv_stats["uv_coverage"], 1.0, places=6)
        err_mm = float(np.max(np.linalg.norm(conformed - tv, axis=1)) * 1000.0)
        self.assertLess(err_mm, 0.01, f"UV conform max error too high: {err_mm:.4f} mm")

        # Per-corner (M, 3, 2) UV array + out-of-island UV fallback
        tuv_corner = tuv_shuf[tt_shuf]
        huv_oob = huv.copy()
        huv_oob[0] = (-0.5, -0.5)
        conf_oob, oob_stats = m3d.conform_by_uv(hv, huv_oob, tv_shuf, tt_shuf, tuv_corner)
        self.assertEqual(oob_stats["fallback_count"], 1)
        self.assertTrue(np.all(np.isfinite(conf_oob[0])))

        # End-to-end conform_mesh_3d UV fast path
        out_uv, met_uv = m3d.conform_mesh_3d(
            hv, ht, tv_shuf, tt_shuf, match_by_uv=True, src_uvs=huv, tgt_uvs=tuv_shuf,
        )
        self.assertEqual(met_uv["mode"], "MESH_3D_UV")
        self.assertLess(met_uv["max_surface_mm"], 0.05)
        self.assertGreater(met_uv["min_iou_after"], 0.98)

    def test_conform_mesh_3d_head_and_full_body(self):
        from angelo_agent import char_conform_mesh3d as m3d

        # Head conform: scale, jaw elongation, nose prominence, translation
        shv, sht, _ = _make_open_head()
        thv, tht, _ = _make_open_head(scale=(1.14, 0.92, 1.12), offset=(0.0, -0.01, 0.03), jaw_scale=1.22, nose_bump=0.030)
        t0 = time.perf_counter()
        out_h, met_h = m3d.conform_mesh_3d(shv, sht, thv, tht, region="HEAD", iterations=4, symmetry_x=True, preserve_loops=True)
        head_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(met_h["region"], "HEAD")
        self.assertLess(met_h["mean_surface_mm"], 2.0, met_h)
        self.assertLess(met_h["p95_surface_mm"], 5.0, met_h)
        self.assertGreater(met_h["min_iou_after"], met_h["min_iou_before"] + 0.10, met_h)
        self.assertGreater(met_h["min_iou_after"], 0.90, met_h)
        self.assertLess(met_h["inverted_normal_pct"], 2.0, met_h)
        self.assertEqual(out_h.shape, shv.shape)

        # Full body conform: A-pose (35 deg) -> T-pose (5 deg) + taller + broader torso
        sfv, sft = _make_humanoid(height=1.62, width_scale=0.92, depth_scale=0.95, arm_drop_deg=35.0)
        tfv, tft = _make_humanoid(height=1.78, width_scale=1.12, depth_scale=1.08, arm_drop_deg=5.0)
        t0 = time.perf_counter()
        out_b, met_b = m3d.conform_mesh_3d(sfv, sft, tfv, tft, region="FULL_BODY", iterations=4, symmetry_x=True)
        body_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(met_b["region"], "FULL_BODY")
        self.assertLess(met_b["mean_surface_mm"], 8.0, met_b)
        self.assertGreater(met_b["min_iou_after"], met_b["min_iou_before"] + 0.15, met_b)
        self.assertGreater(met_b["min_iou_after"], 0.80, met_b)
        self.assertLess(met_b["inverted_normal_pct"], 5.0, met_b)

        # Custom nearest_query callback hook is invoked
        called = [0]
        def _fake_query(pts):
            called[0] += 1
            n = np.tile([0.0, -1.0, 0.0], (len(pts), 1))
            return pts.copy(), n
        m3d.conform_mesh_3d(shv[:60], sht[np.all(sht < 60, axis=1)], thv, tht, iterations=1, nearest_query=_fake_query)
        self.assertGreaterEqual(called[0], 2)
        import machine_clock
        machine_clock.assert_within(self, head_ms / 1000.0, 8.0)
        machine_clock.assert_within(self, body_ms / 1000.0, 15.0)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class CharConformSil2DTests(unittest.TestCase):
    def test_neck_segmentation_does_not_invent_a_facial_opening(self):
        from angelo_agent import char_conform_head2d_solve as solve, char_conform_mesh3d as mesh

        v, t, _ = _make_open_head()
        lock = np.zeros(len(v))
        neck = v[:, 2] < -0.075
        boundary = mesh._boundary_vertex_mask(len(v), t)
        protection = solve._facial_protection(v, t, neck, lock)
        # The UV split may be welded. Real upper rim vertices remain
        # protected, while the artificial interface has no hard anchors.
        rim = boundary & ~neck & (v[:, 1] < -0.06)
        self.assertGreater(rim.sum(), 0)
        np.testing.assert_array_equal(protection[rim], 1.)
        np.testing.assert_array_equal(protection[neck], 0.)
        interface = mesh._dilate_mask(neck, mesh.build_mesh_edges(t)) & ~neck & ~boundary
        self.assertGreater(interface.sum(), 0)
        self.assertFalse((protection[interface] >= 0.99).any())

    def test_profile_registration_requires_consistent_eye_and_lip_evidence(self):
        from angelo_agent import char_conform_head2d_eyes as eyes

        for size, shift in ((200, 0.02), (400, -0.025)):
            z, x = np.mgrid[:size, :size] / size
            side = dict(res=size, hh_px=size, hh_m=0.3, ry_men=0, z_men=-0.1,
                        ry_nasion=round(size * 0.58), ry_nose=round(size * 0.32),
                        ry_subnas=round(size * 0.26), ant=np.full(size, 0.8 * size),
                        post=np.zeros(size), valid=np.ones(size, dtype=bool))
            front = dict(eye_conf=20., eye_z_m=0.035, eye_h_m=0.018, mouth_curve=(0.16, 0.01, 0.08))
            skin = 0.7 + 0.06 * x
            iris = (np.abs(z - 0.45 - shift) < 0.024) & (x > 0.69) & (x < 0.74)
            eye = skin - 0.4 * iris
            lip = 0.24 * ((np.abs(z - 0.16 - shift) < 0.003) & (x > 0.74))
            pair = eye - lip
            result = eyes.register_profile(front, side, pair)
            self.assertAlmostEqual(result["eye_z_m"], 0.035 + 0.15 * shift, delta=0.3 / size)
            self.assertAlmostEqual(result["mouth_curve"][0], 0.16 + shift / 2, delta=1 / size)
            self.assertEqual(result["mouth_curve"][1:], (0.01, 0.08))
            conflict = eye - np.roll(lip, -round(2 * shift * size), axis=0)
            for image in (None, skin, eye, skin - lip, conflict, pair[:, :size // 2]):
                self.assertEqual(eyes.register_profile(front, side, image), {})
            self.assertEqual(eyes.register_profile(dict(front, eye_conf=0.), side, pair), {})
            self.assertEqual(eyes.register_profile(front, None, pair), {})

    def test_rim_drift_requires_bilateral_support_and_leaves_depth_free(self):
        from angelo_agent import char_conform_head2d_eyes as eyes

        for scale, res in ((0.2, 160), (1.0, 384)):
            angle = np.arange(16) * (2 * np.pi / 16)
            ring = np.stack((0.16 + 0.06 * np.cos(angle), np.full(16, -0.2),
                             0.45 + 0.025 * np.sin(angle)), axis=1)
            rim = scale * np.vstack([ring, ring * [-1., 1., 1.]])
            v = np.vstack([rim, rim + [0., scale * 0.02, 0.]])
            px = scale / res
            edges = np.arange(len(v)).reshape(2, -1).T
            cavities = np.arange(len(v)) >= len(rim)
            ears = np.zeros(len(v), dtype=bool)
            side = dict(z_crown=scale, z_men=0., z_nose=scale * 0.30, y_cerv=0., w_px=px)
            front = dict(eye_conf=20., eye_width_m=0.12 * scale, eye_spacing_m=0.32 * scale, eye_z_m=0.45 * scale)
            free = np.zeros(len(v))

            def select(image=front, lock=free, pins=(), pocket=cavities):
                return eyes.supported_rims(v, v, edges, pocket, ears, side, image, 0., lock, pins)

            self.assertIsNone(select(None))
            self.assertIsNone(select(dict(front, eye_conf=3., paired_lids=True)))
            self.assertIsNone(select(dict(front, eye_z_m=front["eye_z_m"] + 2 * px)))
            self.assertIsNone(select(pocket=cavities & (v[:, 0] > 0.)))
            self.assertIsNone(select(pins=[(1, v[1], 1.)]))
            self.assertIsNone(select(lock=np.where(np.arange(len(v)) == 2, 0.2, 0.)))
            tracking = select()
            np.testing.assert_array_equal(tracking[0], np.arange(len(rim)))
            H, rhs = np.zeros((len(v), 3, 3)), np.zeros_like(v)
            moved = v + px * np.array([0.5, 5., -2.])
            eyes.add_rim_terms(H, rhs, tracking, moved, v, 2.)
            np.testing.assert_allclose(rhs[~cavities, 2], px)
            np.testing.assert_array_equal(rhs[:, :2], 0.)
            np.testing.assert_array_equal(rhs[cavities], 0.)
            np.testing.assert_array_equal(H[:, :2], 0.)
            np.testing.assert_array_equal(H[cavities], 0.)

    def test_weak_edges_need_matching_lid_detail(self):
        from angelo_agent import char_conform_head2d_eyes as eyes

        for size, level, spacing, width in ((144, 0.42, 0.32, 0.15), (256, 0.52, 0.26, 0.12),
                                             (320, 0.47, 0.36, 0.16)):
            z, x = np.mgrid[:size + 1, :size + 1] / size
            x -= 0.5
            u = (np.abs(x) - 0.5 * spacing) / width
            y = z - level - np.sign(x) / size
            strip = (np.abs(u) < 0.5) & (np.abs(y) <= 0.024)
            lid = strip & ((np.abs(u) < 0.20) | (y > 0.012))
            # A weak shared edge can also arise from brows. Hold the
            # candidate constant while varying the supporting image.
            signal = np.where((np.abs(u) < 0.36) & (np.abs(z - level) < 0.025), 9.0, 0.0)
            light = 0.52 + 0.1 * x + 0.05 * z

            def detect(luma):
                return eyes.measure_eye_band(signal, size / 2, 0, size, 0.34 * size, 1 / size, 0, luma=luma)

            side = dict(z_crown=1.0, z_men=0.0, z_nasion=level + 0.10)
            for weak in (None, light, light - 0.25 * strip, light - 0.25 * (lid & (x < 0)),
                         light - 0.25 * (y > 0)):
                candidate = detect(weak)
                self.assertFalse(eyes.has_eye_anchor(candidate))
                self.assertAlmostEqual(eyes.height_anchor(candidate, side), level + 0.13)
            found = detect(light - 0.25 * lid)
            self.assertTrue(eyes.has_eye_anchor(found))
            self.assertLess(found["eye_conf"], 15.0)
            self.assertAlmostEqual(eyes.height_anchor(found, side), level, delta=1 / size)
            self.assertAlmostEqual(found["eye_width_m"], width, delta=2 / size)
            self.assertAlmostEqual(found["eye_spacing_m"], spacing, delta=2 / size)

    def test_shaded_chin_requires_a_paired_rising_edge_inside_the_neck(self):
        from angelo_agent import char_conform_head2d_jaw as jaw

        for size, power in ((100, 1.0), (160, 1.5), (288, 2.0)):
            row, col = np.mgrid[:size + 1, :size + 1]
            center, chin = size // 2, size // 5
            x, z = (col - center) / size, (row - chin) / size
            boundary = 0.09 * (np.abs(x) / 0.16) ** power
            shade = 0.09 * np.tanh((z - boundary) / 0.012)
            light = 0.4 + 0.12 * z + 0.18 * x
            mask = np.abs(x) <= 0.16
            widths = np.full(size + 1, 0.16 * size)

            def detect(luma, inside=mask):
                return jaw.shaded_chin(luma, inside, center, chin, size, widths, chin + size // 3)

            for blank in (light, light + shade * (x > 0), light + 0.15 * (z > 0)):
                self.assertEqual(detect(blank), ({}, 0.0))
            self.assertEqual(detect(light + shade, mask & (z > boundary)), ({}, 0.0))
            curve, confidence = detect(light + shade)
            self.assertGreater(confidence, 1.8)
            self.assertTrue(np.all(np.diff(list(curve.values())) >= 0))
            self.assertAlmostEqual(curve[chin + round(0.045 * size)] / size,
                                   0.16 * 0.5 ** (1 / power), delta=0.02)

    def test_convex_head_is_not_an_ear(self):
        from angelo_agent import char_conform_head2d_feat as features

        for size in (120, 224):
            z, x = np.mgrid[:size + 1, :size + 1] / size
            width = 0.36 * np.sqrt(np.maximum(0.0, 1.0 - ((z - 0.51) / 0.48) ** 2))
            head = np.abs(x - 0.5) <= width
            result = features.extract_front_head_features(head, None, None, np.zeros(3), 0.5,
                                                          {"ry_men": round(0.04 * size)})
            self.assertIsNone(result["ear_info"])
            np.testing.assert_array_equal(result["hw_sm"], result["hw_cran"])

    def test_separated_strong_brow_does_not_move_a_textured_eye(self):
        from angelo_agent import char_conform_head2d_eyes as eyes

        for height, eye_z, eye_height in ((144, 0.36, 0.12), (256, 0.48, 0.065), (191, 0.42, 0.15)):
            row, col = np.mgrid[:height + 1, :height + 1]
            x = np.abs(col - round(height / 2)) / height
            z = row / height
            patch = (x > 0.095) & (x < 0.235)
            inside = patch & (np.abs(z - eye_z) < 0.5 * eye_height)
            brow = patch & (np.abs(z - eye_z - 0.13) < 0.012)
            signal = np.where(brow, 120.0, np.where(inside, 24.0 + 10.0 * (row % 2), 0.0))
            found = eyes.measure_eye_band(signal, height / 2, 0, height, 0.33 * height, 1 / height, 0)
            self.assertAlmostEqual(found["eye_z_m"], eye_z, delta=0.012)
            self.assertAlmostEqual(found["eye_spacing_m"], 0.33, delta=0.018)

    def test_mouth_uses_both_sides_under_tilt_and_rejects_shadows(self):
        from angelo_agent import char_conform_head2d_mouth as mouth

        side = dict(z_crown=1.0, z_men=0.0, z_nose=0.37)
        for size, radius, center, tilt in ((128, 0.085, 0.175, 0), (256, 0.112, 0.225, -0.08),
                                           (320, 0.126, 0.195, 0.10)):
            z, x = np.mgrid[:size + 1, :size + 1] / size
            x -= 0.5
            light = 0.6 + 0.1 * z + 0.04 * x
            line = center + tilt * x + 0.007 * (x / radius) ** 2
            ridge = (np.abs(x) < radius) & (np.abs(z - line) < max(0.004, 0.6 / size))
            def detect(luma):
                return mouth.measure_mouth(luma, size / 2, 0, size, side)
            for blank in (None, light, light - 0.25 * (z > line), light - 0.25 * (ridge & (x > 0))):
                self.assertEqual(detect(blank), {})
            measured, rise, width = detect(light - 0.25 * ridge)["mouth_curve"]
            self.assertAlmostEqual(measured, center, delta=0.008)
            self.assertAlmostEqual(width, radius, delta=0.01)
            self.assertLess(abs(rise), 0.02)

    def test_lip_deformation_requires_a_mesh_crease_and_preserves_locks(self):
        from angelo_agent import char_conform_head2d_mouth as mouth

        rows, cols = np.mgrid[:61, :71]
        x, z = (cols.ravel() - 35) / 200, rows.ravel() / 200
        v = np.column_stack([x, np.full_like(x, -0.2), z])
        tri = np.array([face for i in range(60 * 71) if i % 71 != 70
                        for face in ((i, i + 1, i + 71), (i + 71, i + 1, i + 72))])
        side = dict(z_crown=1.0, z_men=0.0, z_nose=0.32, y_cerv=0.0)
        front = dict(mouth_curve=(0.16, 0.006, 0.08))
        lock = (x > 0.055).astype(float)
        def fit(source):
            return mouth.fit_mouth(source, source, tri, side, side, front, 0.0, lock)
        np.testing.assert_array_equal(fit(v), v)
        v[:, 1] += 0.015 * np.exp(-((z - 0.18) / 0.008) ** 2) * (np.abs(x) < 0.105)
        out = fit(v)
        np.testing.assert_array_equal(v[lock > 0], out[lock > 0])
        self.assertAlmostEqual(float(out[(x == 0) & (z == 0.18), 2][0]), 0.16, delta=0.004)
        np.testing.assert_array_equal(v[:, 1], out[:, 1])

    def test_receding_forehead_and_collar_overlap(self):
        from angelo_agent import char_conform_head2d_feat as features

        profile = np.interp(np.arange(81), [0, 28, 51, 60, 80], [3, 40, 17, 23, 9])
        self.assertEqual(features._nose_bridge(profile, 28, 35, 80), 51)
        widths = np.array([52, 47, 45, 39, 31, 33, 35, 42, 47, 12, 0], dtype=float)
        neck = features.neck_half_widths(dict(hw_sm=widths, ry_chin=2, r_jaw_top=6))
        np.testing.assert_array_equal(neck[:5], widths[:5])
        np.testing.assert_array_equal(neck[5:], 31.0)
        self.assertEqual(widths[-1], 0.0)
        # A narrow neck can flare into the skull without following the entire cheek.
        slim = np.array([45, 34, 30, 30.2, 30.5, 35, 42, 48, 6], dtype=float)
        neck = features.neck_half_widths(dict(hw_sm=slim, ry_chin=2, r_jaw_top=6))
        np.testing.assert_array_equal(neck[:5], slim[:5])
        self.assertGreater(neck[5], slim[4])
        self.assertLess(neck[5], slim[5])
        np.testing.assert_array_equal(neck[6:], neck[5])

    def test_native_eye_window_uses_front_resolution_and_rejects_one_sided_ink(self):
        from angelo_agent import char_conform_head_roi as roi

        luma = np.full((221, 221), 0.80)
        entry = dict(luma=luma, cov=np.ones_like(luma), M=1000.0 * np.eye(2), b=np.array([110.0, 110.0]),
                     native_px_per_m=1000.0)
        front = dict(hh_m=0.20, hh_px=100, ry_chin=10, x_mid_w=0.0, hw_cran=np.full(122, 35.0))
        side = dict(z_men=-0.10)
        luma[98:107, 64:87] = 0.12
        self.assertEqual(roi.sample_front_features(entry, front, side), {})
        luma[98:107, 134:157] = 0.12
        pair = roi.sample_front_features(entry, front, side)
        self.assertAlmostEqual(pair["eye_spacing_m"], 0.070, delta=0.002)
        self.assertAlmostEqual(pair["eye_z_m"], -0.008, delta=0.002)
        self.assertEqual(roi.sample_front_features(dict(entry, native_px_per_m=400.0), front, side), {})

    def test_throat_above_a_slanted_bust_cut(self):
        from angelo_agent import char_conform_head2d_metrics as metrics

        # A thin lower cut grows wider towards the shoulders. The chin is
        # the forward step above the throat, well above the narrowest row.
        rows, cols = np.mgrid[:200, :200]
        levels = [12, 55, 74, 93, 94, 119, 153, 190]
        back = np.interp(rows, levels, [135, 65, 50, 61, 61, 54, 54, 105])
        front = np.interp(rows, levels, [140, 118, 102, 110, 138, 156, 146, 106])
        mask = (rows >= 12) & (rows <= 190) & (cols >= back) & (cols <= front)
        for stride in (1, 2):
            _, chin, _, _, throat, _ = metrics._detect_side_chin_throat(mask[::stride, ::stride])
            self.assertAlmostEqual(chin * stride, 94, delta=2 * stride)
            self.assertLess(throat, chin)

    def test_head_bends_use_manifold_edges_and_match_finite_differences(self):
        from angelo_agent import char_conform_head2d_surface as surface

        points = np.array([[0., 0., 0.], [1., 0., 0.], [.4, .8, .2], [.6, -1., .15], [.8, .2, .1]])
        triangles = np.array([[0, 1, 2], [1, 0, 3], [0, 1, 4]])
        movable = np.ones(len(points), dtype=bool)
        # Three faces on a single edge, inconsistent winding and fully locked patches.
        self.assertFalse(len(surface._hinges(triangles, movable)))
        self.assertFalse(len(surface._hinges(triangles[[0, 2]], movable)))
        self.assertFalse(len(surface._hinges(triangles[:2], ~movable)))
        hinge = surface._hinges(triangles[:2], movable)
        self.assertEqual(hinge.shape, (1, 4))
        angle, grad = surface._bends(points, hinge, gradients=True)
        lo, hi = surface._bend_limits(points, hinge)
        np.testing.assert_allclose([lo, hi], [[0.0], angle])
        reverse = surface._hinges(triangles[:2, ::-1], movable)
        reverse_lo, reverse_hi = surface._bend_limits(points, reverse)
        np.testing.assert_allclose([reverse_lo, reverse_hi], [-hi, -lo])
        for i, corner in enumerate(hinge[0]):
            for axis in range(3):
                dx = np.zeros_like(points)
                dx[corner, axis] = 1e-6
                difference = surface._bends(points + dx, hinge) - surface._bends(points - dx, hinge)
                self.assertAlmostEqual(grad[0, i, axis], difference[0] / 2e-6, places=6)

    def test_head_surface_reduces_new_dent_and_keeps_source_detail_and_anchors(self):
        from angelo_agent import char_conform_head2d_surface as surface, char_conform_mesh3d as mesh

        rest, tris, _ = _make_open_head()
        edges = mesh.build_mesh_edges(tris)
        verts = rest.copy()
        pick = np.argmin(np.linalg.norm(rest - [0.055, 0.085, 0.04], axis=1))
        verts[pick, 1] -= 0.006
        neighbours = np.unique(edges[(edges == pick).any(axis=1)])
        pin, ear = neighbours[neighbours != pick][:2]
        lock = np.zeros(len(rest))
        lock[pin] = 1.0
        protected = np.arange(len(rest)) == ear
        side = dict(z_crown=0.13, z_men=-0.13, z_nasion=0.0, y_cerv=-0.04, y_nose=-0.13)

        def relax(source, scale):
            scaled_side = {k: scale * v for k, v in side.items()}
            out = surface.relax_surface(verts * scale, source * scale, tris, edges, protected, lock,
                                        scaled_side, np.zeros(3), 0.16 * scale, 192, None)
            return out / scale

        # Identical geometry with an intentional crease stays unchanged.
        np.testing.assert_array_equal(relax(verts, 1.0), verts)
        out = relax(rest, 1.0)
        self.assertLess(np.linalg.norm(out[pick] - rest[pick]), 0.7 * np.linalg.norm(verts[pick] - rest[pick]))
        np.testing.assert_allclose(relax(rest, 7.0), out, atol=1e-8)
        fixed = protected | (lock > 0) | mesh._boundary_vertex_mask(len(rest), tris)
        np.testing.assert_array_equal(out[fixed], verts[fixed])
        freedom = surface._outline_mobility(verts, tris, np.zeros(3), 0.16, 192)
        np.testing.assert_array_equal(out[freedom == 0], verts[freedom == 0])

    def test_head_surface_fairs_lateral_jaw_outside_the_measured_mouth(self):
        from angelo_agent import char_conform_head2d_surface as surface, char_conform_mesh3d as mesh

        rest, tris, _ = _make_open_head()
        edges = mesh.build_mesh_edges(tris)
        verts = rest.copy()
        pick = np.argmin(np.linalg.norm(rest - [0.060, -0.070, -0.066], axis=1))
        verts[pick, 1] += 0.006
        side = dict(z_crown=0.13, z_men=-0.13, z_nasion=0.0, y_cerv=-0.015, y_nose=-0.13)
        lock = np.zeros(len(rest))

        def fit(width, offset):
            front = dict(x_mid_w=offset, mouth_curve=(0.15, 0., width))
            shift = np.array([offset, 0., 0.])
            return surface.relax_surface(verts + shift, rest + shift, tris, edges, lock > 0, lock,
                                         side, shift, 0.16, 192, None, front=front) - shift

        out = fit(0.10, 0.0)
        self.assertLess(np.linalg.norm(out[pick] - rest[pick]), 0.004)
        np.testing.assert_allclose(fit(0.10, 0.37), out, atol=1e-8)
        np.testing.assert_array_equal(fit(0.25, 0.0)[pick], verts[pick])

    def test_neck_spacing_tracks_the_source_and_respects_immobile_rows(self):
        from angelo_agent import char_conform_head2d_surface as surface

        z = np.array([0., 0.04, 0.10, 0.15, 0.18, 0.22])
        rest = np.column_stack((0.2 * z, np.zeros_like(z), z))
        edges = np.column_stack((np.arange(5), np.arange(1, 6)))
        relief = np.array([1., 0., 1., 1., 0., 1.])
        for scale in (0.4, 2.):
            points = scale * rest + [0.3, -0.5, 0.1]
            np.testing.assert_allclose(surface._row_offset(points, rest, edges, relief), 0., atol=1e-12)
            points[2, 2] = points[1, 2] + 0.001 * scale
            offset = surface._row_offset(points, rest, edges, relief)
            self.assertGreater(offset[2], 0.)
            self.assertTrue(np.all(np.diff(points[:, 2] + offset) > 0.))
            np.testing.assert_array_equal(offset[[0, 1, 4, 5]], 0.)
            np.testing.assert_allclose(surface._row_offset(points, rest, edges[::-1, ::-1], relief), offset)

    def test_compressed_nape_relief_preserves_area_and_profile_budget(self):
        from angelo_agent import char_conform_head2d_surface as surface, char_conform_mesh3d as mesh

        rest = np.array([[0.02 * x, 0.35, 0.02 * z] for z in range(13) for x in range(-6, 7)])
        tris = np.array([tri for i in range(12 * 13) if i % 13 < 12
                         for tri in ((i, i + 13, i + 1), (i + 1, i + 13, i + 14))])
        edges = mesh.build_mesh_edges(tris)
        side = dict(z_crown=1., z_men=0., z_nasion=0.5, y_nose=-0.35, y_cerv=0., y_nape=0.35)
        pick = 6 * 13 + 6
        verts = rest.copy()
        # Two rows now have just 5% of their original separation.
        verts[pick, 2] = 0.101
        verts[pick, 1] += 0.0015
        lock = np.zeros(len(rest))
        lock[pick + 3] = 1.
        center = np.array([0., 0., 0.12])
        out = surface.relax_surface(verts, rest, tris, edges, lock > 0, lock, side, center, 0.5, 192, None)
        self.assertLess(out[pick, 1], verts[pick, 1])
        self.assertLessEqual(abs(out[pick, 1] - verts[pick, 1]), 0.5 / 191)
        source = surface._face_areas(rest, tris)
        signed = np.sum(surface._face_areas(out, tris) * source, axis=1)
        self.assertTrue(np.all(signed >= 0.05 * np.sum(source ** 2, axis=1) - 1e-15))
        lock[pick] = 1.
        pinned = surface.relax_surface(verts, rest, tris, edges, lock > 0, lock, side, center, 0.5, 192, None)
        np.testing.assert_array_equal(pinned[lock > 0], verts[lock > 0])

    def test_head_surface_backs_off_only_near_a_collapsing_triangle(self):
        from angelo_agent import char_conform_head2d_surface as surface

        rest = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
        rest = np.concatenate((rest, rest + [2., 0., 0.]))
        tris = np.arange(6).reshape(2, 3)
        verts = rest.copy()
        verts[2, 1] = 0.20
        proposal = verts.copy()
        proposal[2, 1] = -0.10
        proposal[5, 1] = 0.85
        source = surface._face_areas(rest, tris)
        fitted = surface._face_areas(verts, tris)
        out = surface._guard_areas(verts, proposal.copy(), tris, source, fitted, np.sum(source * fitted, axis=1))
        self.assertGreaterEqual(out[2, 1], 0.10)
        self.assertLess(out[2, 1], verts[2, 1])
        np.testing.assert_array_equal(out[3:], proposal[3:])

    def test_head_surface_ripple_pass_respects_edge_spacing_and_camera_axes(self):
        from angelo_agent import char_conform_head2d_surface as surface, char_conform_mesh3d as mesh

        # The same bend spans a much wider area on a coarse patch. Only
        # the vertical component of the raised corner is free to move.
        tris = np.array([[0, 1, 2], [1, 0, 3]])
        edges = mesh.build_mesh_edges(tris)
        patch = np.array([[-1., 0., 0.], [1., 0., 0.], [0., 1., 0.1], [0., -1., 0.]])
        mobility = np.zeros_like(patch)
        mobility[2, 2] = 1.
        hinges = surface._hinges(tris, mobility.any(axis=1))
        flat = np.zeros(len(hinges))

        def correction(spacing):
            delta = surface._fair_ripples(patch * spacing, hinges, flat, flat, edges, mobility)
            np.testing.assert_array_equal(delta[mobility == 0], 0.)
            return -delta[2, 2] / spacing

        fine, coarse = correction(0.02), correction(0.10)
        self.assertGreater(fine, coarse)
        self.assertGreater(coarse, 0.)
        self.assertLessEqual(fine, 0.10)
        # If this is a source feature, even a fully mobile patch is left alone.
        lo, hi = surface._bend_limits(patch, hinges)
        delta = surface._fair_ripples(patch, hinges, lo, hi, edges, np.ones_like(patch))
        np.testing.assert_array_equal(delta, 0.)

    def test_head_pass_keeps_picked_landmark_and_world_lock(self):
        from angelo_agent import char_conform_sil2d as sil, ref_board_overlay as overlay

        v, t, _ = _make_open_head()
        center, half = overlay.compute_shared_ortho_bounds(v, v)
        masks = {view: overlay.rasterize_ortho_silhouette(v, t, view, center, half, resolution=160)[0]
                 for view in ("front", "left")}
        pick = int(np.argmin(np.linalg.norm(v - [0.035, -0.10, 0.042], axis=1)))
        fixed = int(np.argmin(np.linalg.norm(v - [-0.06, -0.10, 0.01], axis=1)))
        opts = dict(region="HEAD", symmetry_x=False, resolution=128, iterations=2,
                    lock_weights=(np.arange(len(v)) == fixed), lock_behavior="PIN_WORLD")
        base, report = sil.conform_to_silhouettes_2d(v, t, masks, **opts)
        self.assertIn("head_roi", report)
        target = base[pick] + [0.002, -0.005, 0.001]
        pair = dict(name="cheek", source=v[pick].tolist(), target=target.tolist(), weight=4)
        out, _ = sil.conform_to_silhouettes_2d(v, t, masks, custom_pairs=[pair], pin_vindices=[pick], **opts)
        np.testing.assert_array_equal(out[fixed], v[fixed])
        self.assertLess(np.linalg.norm(out[pick] - target), 0.5 * np.linalg.norm(base[pick] - target))

    def test_inner_mouth_clearance_keeps_the_exterior_and_open_rays(self):
        from angelo_agent import char_conform_head2d_solve as head, char_conform_mesh3d as mesh

        v = np.array([[-0.05, -0.05, 0.0], [0.05, -0.05, 0.0], [0.0, -0.05, 0.07],
                      [0.0, -0.053, 0.03], [0.04, -0.053, 0.05], [0.01, -0.054, 0.02]])
        t = np.array([[0, 1, 2], [3, 4, 5]])
        cavity, lock = np.arange(len(v)) >= 3, np.zeros(len(v))
        lock[5] = 1.0
        empty = np.zeros(len(v), dtype=bool)
        side = dict(z_crown=0.25, z_men=0.0, y_cerv=0.0, z_nose=0.075)
        out = head._contain_mouth(v, t, mesh.build_mesh_edges(t), cavity, empty, empty, lock, side, 0.0)
        np.testing.assert_array_equal(out[:3], v[:3])
        self.assertGreater(out[3, 1], v[0, 1])
        np.testing.assert_array_equal(out[5], v[5])
        no_shell = head._contain_mouth(v, t[1:], mesh.build_mesh_edges(t), cavity, empty, empty, lock, side, 0.0)
        np.testing.assert_array_equal(no_shell, v)

    def test_exact_mask_sdf_and_gradients(self):
        from angelo_agent import char_conform_sil2d as s2d

        res = 80
        yy, xx = np.mgrid[0:res, 0:res]
        r = 20.0
        cx, cy = 40.0, 40.0
        mask = ((xx - cx) ** 2 + (yy - cy) ** 2) <= r * r
        sdf, gx, gy = s2d.compute_mask_sdf(mask)
        self.assertEqual(sdf.shape, (res, res))
        self.assertTrue(np.all(sdf[mask] < 0.0))
        self.assertTrue(np.all(sdf[~mask] > 0.0))
        # Center of circle has exact distance ~ -r + 0.5
        self.assertAlmostEqual(float(sdf[40, 40]), -(r - 0.5), delta=1.0)
        # Exterior point at (40 + 30, 40) has distance ~ +10 - 0.5 = +9.5 and gradient (+1, 0)
        self.assertAlmostEqual(float(sdf[40, 70]), 9.5, delta=1.0)
        self.assertGreater(float(gx[40, 70]), 0.95)
        self.assertAlmostEqual(float(gy[40, 70]), 0.0, delta=0.1)

    def test_conform_to_silhouettes_2d_head_and_body(self):
        from angelo_agent import char_conform_sil2d as s2d, ref_board_overlay as rbo

        # Head silhouette conform (front + left)
        shv, sht, _ = _make_open_head()
        thv, tht, _ = _make_open_head(scale=(1.22, 1.18, 1.15), offset=(0.0, 0.0, 0.02), jaw_scale=1.15)
        res = 128
        center, half_ext = rbo.compute_shared_ortho_bounds(shv, thv)
        head_masks = {
            vid: rbo.rasterize_ortho_silhouette(thv, tht, vid, center, half_ext, resolution=res)[0]
            for vid in ("front", "left")
        }
        out_h, met_h = s2d.conform_to_silhouettes_2d(
            shv, sht, head_masks, region="HEAD", view_bounds=(center, half_ext), iterations=4, resolution=res,
        )
        self.assertEqual(met_h["views_used"], ["front", "left"])
        self.assertGreater(met_h["min_iou_after"], met_h["min_iou_before"] + 0.15, met_h)
        self.assertGreater(met_h["min_iou_after"], 0.88, met_h)
        self.assertLess(met_h["worst_p95_mm_after"], met_h["worst_p95_mm_before"] * 0.5, met_h)
        # Single-view (front only) and top-view subsets work cleanly
        out_f, met_f = s2d.conform_to_silhouettes_2d(
            shv, sht, {"front": head_masks["front"]}, region="HEAD", view_bounds=(center, half_ext), iterations=2, resolution=96,
        )
        self.assertEqual(met_f["views_used"], ["front"])
        self.assertGreater(met_f["min_iou_after"], met_f["min_iou_before"])
        self.assertEqual(out_f.shape, shv.shape)

        top_mask = rbo.rasterize_ortho_silhouette(thv, tht, "top", center, half_ext, resolution=96)[0]
        out_top, met_top = s2d.conform_to_silhouettes_2d(
            shv, sht, {"top": top_mask}, region="HEAD", view_bounds=(center, half_ext), iterations=2, resolution=96,
        )
        self.assertEqual(met_top["views_used"], ["top"])
        self.assertGreater(met_top["min_iou_after"], met_top["min_iou_before"])
        self.assertEqual(out_top.shape, shv.shape)

        # Full body silhouette conform (front + left + back) preserving leg gap
        sbv, sbt = _make_humanoid(height=1.60, width_scale=0.88, depth_scale=0.90, arm_drop_deg=25.0)
        tbv, tbt = _make_humanoid(height=1.78, width_scale=1.15, depth_scale=1.12, arm_drop_deg=25.0)
        bc, bhe = rbo.compute_shared_ortho_bounds(sbv, tbv)
        body_masks = {
            vid: rbo.rasterize_ortho_silhouette(tbv, tbt, vid, bc, bhe, resolution=res)[0]
            for vid in ("front", "back", "left")
        }
        out_b, met_b = s2d.conform_to_silhouettes_2d(
            sbv, sbt, body_masks, region="FULL_BODY", view_bounds=(bc, bhe), iterations=4, resolution=res,
        )
        self.assertGreater(met_b["min_iou_after"], met_b["min_iou_before"] + 0.15, met_b)
        self.assertGreater(met_b["min_iou_after"], 0.80, met_b)
        self.assertLess(met_b["worst_p95_mm_after"], met_b["worst_p95_mm_before"], met_b)
        # Verify leg gap at shin band stays separated (midline empty!)
        shin = out_b[(out_b[:, 2] > 0.25) & (out_b[:, 2] < 0.55)]
        self.assertEqual(int(np.count_nonzero(np.abs(shin[:, 0]) < 0.02)), 0, "leg separation collapsed")

    def test_hand_similarity_preservation_and_side_arm_bridging(self):
        from angelo_agent import char_conform_body3d as b3d, char_conform_landmarks as lm, char_conform_sil2d_lm as sil_lm

        # 1. Multi-hop hip & thumb touch bridging in extract_side_detached_arm
        mask = np.zeros((200, 200), dtype=bool)
        mask[10:190, 90:122] = True        # core torso & legs
        mask[105:148, 74:82] = True        # detached upper/lower forearm behind torso
        mask[100:105, 72:96] = True        # 5-row wrist-glute touch (merges into core)
        mask[90:100, 70:80] = True         # hanging palm detached behind glute
        mask[88:90, 70:94] = True          # 2-row thumb-glute touch
        mask[84:88, 70:78] = True          # hanging fingertips detached behind glute
        core = sil_lm.extract_side_core(mask)
        sa = sil_lm.extract_side_detached_arm(mask, core)
        self.assertTrue(bool(sa))
        self.assertLessEqual(min(sa), 85, f"expected fingertips bridged down to row 84..85, got {min(sa)}")
        self.assertGreaterEqual(max(sa), 145)

        # 2. Hand similarity lock removes non-rigid finger shear while preserving wrist blend
        rng = np.random.default_rng(11)
        torso = rng.uniform([-0.15, -0.08, 0.70], [0.15, 0.08, 1.30], size=(60, 3))
        wr_l, tip_l = np.array([0.40, 0.0, 0.90]), np.array([0.52, 0.0, 0.78])
        u_h = (tip_l - wr_l) / np.linalg.norm(tip_l - wr_l)
        u_t = np.array([0.0, 1.0, 0.0])
        u_p = np.cross(u_h, u_t)
        grid = np.array(
            [wr_l + a * (tip_l - wr_l) + b * 0.045 * u_t + c * 0.012 * u_p
             for a in np.linspace(0.05, 1.0, 6) for b in np.linspace(-1.0, 1.0, 4) for c in (-1.0, 1.0)],
            dtype=np.float64,
        )
        verts = np.vstack([torso, grid])
        joints = {"WRIST_L": wr_l, "HAND_TIP_L": tip_l}
        hmask, groups = b3d.compute_hand_blend_weights(verts, joints)
        self.assertEqual(len(groups), 1)
        self.assertGreaterEqual(int(np.count_nonzero(hmask)), 30)
        sheared = verts.copy()
        sheared[60:, 1] *= 0.25  # crush fingers flat in Y
        sheared[60:, 0] += 0.02 * (sheared[60:, 2] - wr_l[2])
        restored = b3d.preserve_hands_similarity(sheared, verts, groups, lm.umeyama_similarity, lm.apply_similarity)
        orig_y_span = float(np.ptp(verts[60:, 1]))
        crushed_y_span = float(np.ptp(sheared[60:, 1]))
        rest_y_span = float(np.ptp(restored[60:, 1]))
        self.assertGreater(rest_y_span, 0.72 * orig_y_span, "hand similarity failed to restore crushed finger volume")
        self.assertGreater(rest_y_span, 2.5 * crushed_y_span, "hand similarity did not recover crushed Y span")
        H = np.zeros((len(verts), 3, 3), dtype=np.float64)
        rhs = np.zeros((len(verts), 3), dtype=np.float64)
        b3d.add_hand_similarity_terms(H, rhs, sheared, verts, groups, 2.0, lm.umeyama_similarity, lm.apply_similarity)
        self.assertGreater(float(np.sum(H[60:, 0, 0])), 10.0)
        self.assertGreater(float(np.linalg.norm(rhs[60:])), 0.1)

        # 3. Isotropic 3D hand scaling in align_limb_poses preserves palm/finger aspect ratio
        src_j = {"points": {"SHOULDER_L": np.array([0.15, 0.0, 1.25]), "ELBOW_L": np.array([0.28, 0.0, 1.08]),
                            "WRIST_L": wr_l, "HAND_TIP_L": tip_l}}
        tgt_j = {"points": {"SHOULDER_L": np.array([0.15, 0.0, 1.25]), "ELBOW_L": np.array([0.28, 0.0, 1.08]),
                            "WRIST_L": wr_l, "HAND_TIP_L": wr_l + 1.25 * (tip_l - wr_l)}}
        posed = b3d.align_limb_poses(verts, src_j, tgt_j)
        # Tip-half of hand scales ~1.25x in BOTH length and width (isotropic!)
        tip_pts_s = verts[60:][np.linspace(0.05, 1.0, 6).repeat(8) > 0.5]
        tip_pts_p = posed[60:][np.linspace(0.05, 1.0, 6).repeat(8) > 0.5]
        self.assertAlmostEqual(float(np.ptp(tip_pts_p[:, 1])) / max(float(np.ptp(tip_pts_s[:, 1])), 1e-6), 1.25, delta=0.06)

    def test_ear_preservation_and_similarity_2d(self):
        from angelo_agent import char_conform_ear3d as ear3d, char_conform_landmarks as lm, char_conform_mesh3d as m3d

        # Synthetic medium-res head sphere with protruding sculpted L/R ear domes
        hv, ht, _ = _make_uv_sphere(radius=0.10, rings=26, segs=36, center=(0.0, 0.0, 0.0))
        hv[:, 0] *= 0.85; hv[:, 2] *= 1.15
        hv_ears = hv.copy()
        for side in (1.0, -1.0):
            m = (hv[:, 0] * side > 0.055) & (np.abs(hv[:, 1] - 0.01) < 0.045) & (np.abs(hv[:, 2]) < 0.055)
            d2 = ((hv[m, 1] - 0.01) / 0.045) ** 2 + (hv[m, 2] / 0.055) ** 2
            hv_ears[m, 0] += side * 0.032 * np.clip(1.0 - d2, 0.0, 1.0)
        edges = m3d.build_mesh_edges(ht)
        hlm = {"crown": np.array([0.0, 0.0, 0.115]), "CHIN": np.array([0.0, -0.09, -0.10]),
               "EYE_L": np.array([0.032, -0.088, 0.018]), "EYE_R": np.array([-0.032, -0.088, 0.018]),
               "NOSE_TIP": np.array([0.0, -0.10, -0.01])}
        src_ears = ear3d.detect_ear_envelopes(hv_ears, ht, hlm)
        self.assertTrue(src_ears.get("L") is not None and src_ears.get("R") is not None)

        # Head-only references often include shoulders but lack eye landmarks.
        shoulders, st, _ = _make_uv_sphere(radius=0.10, center=(0.0, 0.0, -0.26), scale=(2.3, 1.15, 0.75))
        bust = np.vstack((hv_ears, shoulders))
        anchors = {k: hlm[k] for k in ("crown", "CHIN", "NOSE_TIP")}
        ears = ear3d.detect_ear_envelopes(bust, np.vstack((ht, st + len(hv_ears))), anchors)
        for key in ("ear_mask_l", "ear_mask_r"):
            self.assertTrue(ears[key][:len(hv_ears)].any())
            self.assertFalse(ears[key][len(hv_ears):].any())

        # Target ear protrusion extractor works for both HEAD (EAR_PEAK_*) and FULL_BODY (HEAD_EAR_PEAK_*)
        t_anc = {"HEAD_2_L": np.array([0.072, -0.02, 1.48]), "HEAD_EAR_PEAK_L": np.array([0.080, 0.0, 1.48]),
                 "HEAD_2_R": np.array([-0.072, -0.02, 1.48]), "HEAD_EAR_PEAK_R": np.array([-0.080, 0.0, 1.48])}
        t_ext = ear3d.extract_target_ear_ext(t_anc)
        self.assertIn("L", t_ext)
        self.assertIn("R", t_ext)
        self.assertAlmostEqual(t_ext["L"][1] - t_ext["L"][0], 0.008, places=6)

        # Shear & stretch L ear flap backward while skull root stays put, then restore via preserve_ears_2d
        warped = hv_ears.copy()
        el_idx = src_ears["L"]["vert_idx"]
        flap_m = ear3d._root_collar_weights(src_ears["L"]["vert_mask"], edges, len(hv_ears))[el_idx] > 0.05
        warped[el_idx[flap_m], 1] += 0.060
        fixed, emask, egroups = ear3d.preserve_ears_2d(
            warped, hv_ears, src_ears, edges,
            target_ear_ext={"L": (0.080, 0.090, 0.0), "R": (-0.080, -0.090, 0.0)},
        )
        self.assertEqual(len(egroups), 2)
        self.assertTrue(np.any(emask))
        # Restored ear flap removes the spurious backward Y stretch and tucks closer in X
        el_flap = egroups[0][0][egroups[0][1] > 0.35]
        self.assertGreater(len(el_flap), 0)
        self.assertLess(float(np.mean(np.abs(fixed[el_flap, 1] - hv_ears[el_flap, 1]))),
                        0.45 * float(np.mean(np.abs(warped[el_flap, 1] - hv_ears[el_flap, 1]))))
        self.assertLess(float(fixed[el_flap, 0].max()), float(hv_ears[el_flap, 0].max()))
        # Per-ear 3D similarity terms produce non-zero restoring force on non-rigidly crushed ear
        crushed = fixed.copy()
        crushed[el_idx, 2] = float(np.mean(fixed[el_idx, 2]))
        H = np.zeros((len(hv_ears), 3, 3), dtype=np.float64)
        rhs = np.zeros((len(hv_ears), 3), dtype=np.float64)
        ear3d.add_ear_similarity_terms(H, rhs, crushed, egroups, 2.0, lm.umeyama_similarity, lm.apply_similarity)
        self.assertGreater(float(np.sum(H[el_idx, 0, 0])), 1.0)
        self.assertGreater(float(np.linalg.norm(rhs[el_idx])), 0.01)

    def test_incremental_damp_throat_overhang_and_foot_grounding_2d(self):
        from angelo_agent import char_conform_mesh3d as m3d, char_conform_sil2d as sil2d, char_conform_sil2d_lm as sil_lm

        # 1. _damp_bad_geom uses incremental v_prev normals (never permanently freezing rotated creases)
        v_prev = np.array([[0.0, 0.0, 0.0], [0.02, 0.0, 0.0], [0.01, -0.02, 0.0], [0.01, 0.02, 0.0]], dtype=np.float64)
        tris = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int64)
        edges = m3d.build_mesh_edges(tris)
        rest_elen = np.linalg.norm(v_prev[edges[:, 0]] - v_prev[edges[:, 1]], axis=1)
        # Smooth rigid translation passes with zero freezing
        v_shift = v_prev + np.array([0.0, -0.025, 0.005])[None, :]
        out_ok = sil2d._damp_bad_geom(v_prev, v_shift, tris, edges, rest_elen)
        self.assertLess(float(np.max(np.linalg.norm(out_ok - v_shift, axis=1))), 1e-12)
        # Single-step normal inversion IS caught and damped back to non-inverted orientation
        v_flip = v_prev.copy()
        v_flip[2, 1] = 0.025  # crosses over edge (0, 1), inverting tri 0
        out_fix = sil2d._damp_bad_geom(v_prev, v_flip, tris, edges, rest_elen)
        n_prev = np.cross(v_prev[tris[:, 1]] - v_prev[tris[:, 0]], v_prev[tris[:, 2]] - v_prev[tris[:, 0]])
        n_fix = np.cross(out_fix[tris[:, 1]] - out_fix[tris[:, 0]], out_fix[tris[:, 2]] - out_fix[tris[:, 0]])
        self.assertTrue(np.all(np.sum(n_prev * n_fix, axis=1) > 0.0))

        # 2. Throat/chin overhang separation: overhanging chin at front-neck row never pollutes NECK_F
        res, center, half_ext = 160, np.array([0.0, 0.0, 0.90]), 1.05
        fb, sd = np.zeros((res, res), dtype=bool), np.zeros((res, res), dtype=bool)
        # Legs + torso + sloping traps + overhanging chin + head
        fb[15:72, 66:76] = True; fb[15:72, 84:94] = True  # two legs
        fb[72:120, 62:98] = True  # torso
        fb[120:127, 68:92] = True  # sloping traps (wider in front)
        fb[127:131, 74:86] = True  # narrowest front neck row (at chin bottom!)
        fb[131:150, 66:94] = True  # head
        sd[15:118, 72:88] = True   # legs + torso in side view
        sd[118:126, 75:84] = True  # recessed cylindrical throat (front col = 83)
        sd[126:150, 74:95] = True  # overhanging chin + head (front col = 94, +11 px forward!)
        feats = sil_lm.extract_body_2d_features(fb, sd, center, half_ext, res, region="FULL_BODY")
        self.assertIn("NECK_F", feats["anchors"])
        self.assertIn("chin_z", feats["spans"])
        self.assertGreater(feats["spans"]["chin_z"], feats["spans"]["neck_z"])
        # NECK_F must lie on the recessed throat (col ~83 -> y > -0.06), NOT the overhanging chin (col 94 -> y ~ -0.20)
        self.assertGreater(float(feats["anchors"]["NECK_F"][1]), -0.10)

        # 3. Tall leg-ratio 2D conform keeps feet flat and grounded with high silhouette IoU
        sv, st = _make_humanoid(height=1.50, arm_drop_deg=35.0, include_head=True)
        tv, tt = _make_humanoid(height=1.80, arm_drop_deg=25.0, include_head=True)
        c_t = 0.5 * (tv.min(axis=0) + tv.max(axis=0))
        he_t = 0.60 * float(np.max(tv.max(axis=0) - tv.min(axis=0)))
        t_masks = {v: sil_lm.rasterize_ortho_mask_fast(tv, tt, v, c_t, he_t, 160) for v in ("front", "back", "left", "right")}
        out_v, rep = sil2d.conform_to_silhouettes_2d(
            sv, st, t_masks, region="FULL_BODY", view_bounds=(c_t, he_t), resolution=160, iterations=3,
        )
        self.assertGreater(rep["min_iou_after"], 0.85)
        self.assertLess(rep["inverted_normal_pct"], 1.5)
        self.assertLess(abs(float(out_v[:, 2].min()) - float(tv[:, 2].min())), 0.035)

        # 4. Narrow A-pose armpit apex + torso-span clamping + monotonic BUST_PEAK_L < ARMPIT_L < UPPER_CHEST_L
        fb2 = fb.copy()
        # Add narrow A-pose hanging arms merged at shoulder (rows 106..120) and separated below (rows 62..106)
        for ry in range(62, 106):
            off = int(round((106 - ry) * 0.25))
            fb2[ry, 98 + 3 + off:98 + 11 + off] = True
            fb2[ry, 62 - 11 - off:62 - 3 - off] = True
        fb2[106:121, 52:108] = True  # merged deltoids/shoulders
        sd2 = sd.copy()
        sd2[106:116, 72:92] = True   # male pec peak ABOVE armpit row 105!
        f2 = sil_lm.extract_body_2d_features(fb2, sd2, center, half_ext, res, region="FULL_BODY")
        self.assertIn("ARMPIT_L", f2["anchors"])
        self.assertIn("ARMPIT_R", f2["anchors"])
        # Symmetric L/R shoulders and armpits (never marching into the neck on narrow A-pose!)
        self.assertAlmostEqual(abs(float(f2["anchors"]["SHOULDER_L"][0])), abs(float(f2["anchors"]["SHOULDER_R"][0])), delta=0.025)
        # BUST_PEAK_L and UPPER_CHEST_L stay clamped to torso ribcage wall (NEVER crossing past ARMPIT_L into bicep!)
        self.assertLessEqual(float(f2["anchors"]["BUST_PEAK_L"][0]), float(f2["anchors"]["ARMPIT_L"][0]) + 0.005)
        self.assertLessEqual(float(f2["anchors"]["UPPER_CHEST_L"][0]), float(f2["anchors"]["ARMPIT_L"][0]) + 0.005)
        # Strict vertical monotonicity prevents Stage 1 RBF armpit/pec foldover
        self.assertLess(float(f2["anchors"]["BUST_PEAK_L"][2]), float(f2["anchors"]["ARMPIT_L"][2]))
        self.assertLess(float(f2["anchors"]["ARMPIT_L"][2]), float(f2["anchors"]["UPPER_CHEST_L"][2]))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class CharConformTransferTests(unittest.TestCase):
    def test_deformation_field_shape_keys_bones_and_attachments(self):
        from angelo_agent import char_conform_mesh3d as m3d, char_conform_transfer as xfer

        # 1. Local frames + shape-key delta transfer under exact 3D rotation + scale
        src_v, src_t, _ = _make_open_head()
        edges = m3d.build_mesh_edges(src_t)
        th = math.radians(28.0)
        rot_true = np.array([[math.cos(th), 0.0, math.sin(th)], [0.0, 1.0, 0.0], [-math.sin(th), 0.0, math.cos(th)]])
        s_true, t_true = 1.25, np.array([0.05, -0.03, 0.08])
        dst_v = (src_v @ rot_true.T) * s_true + t_true[None, :]

        r_est, s_est = xfer.compute_vertex_local_frames(src_v, dst_v, edges)
        self.assertTrue(np.allclose(np.linalg.det(r_est), 1.0, atol=1e-6))
        self.assertTrue(np.allclose(r_est, rot_true[None, :, :], atol=1e-5))
        self.assertTrue(np.allclose(s_est, s_true, atol=1e-5))

        smile_delta = np.zeros_like(src_v)
        mouth_mask = (src_v[:, 1] < -0.05) & (src_v[:, 2] < -0.02)
        smile_delta[mouth_mask] = np.array([0.0, 0.004, 0.012])
        transferred = xfer.transfer_shape_key_deltas(src_v, dst_v, edges, src_v + smile_delta)
        expected = dst_v + (smile_delta @ rot_true.T) * s_true
        self.assertTrue(np.allclose(transferred, expected, atol=1e-5))
        batched = xfer.transfer_shape_key_deltas(src_v, dst_v, edges, np.stack([src_v + smile_delta, src_v - smile_delta]))
        self.assertEqual(batched.shape, (2, len(src_v), 3))
        self.assertTrue(np.allclose(batched[0], expected, atol=1e-5))

        # 2. Deformation field on non-uniform anisotropic stretch (widens X by 1.35x, Z by 1.10x, shifts +0.04m)
        dst_aniso = src_v * np.array([1.35, 1.0, 1.10])[None, :] + np.array([0.0, -0.02, 0.04])[None, :]
        field = xfer.build_deformation_field(src_v, dst_aniso, max_anchors=96)
        self.assertLessEqual(field["anchor_count"], 96)
        pred_v = xfer.eval_deformation_field(field, src_v)
        self.assertLess(float(np.max(np.linalg.norm(pred_v - dst_aniso, axis=1)) * 1000.0), 0.5)

        # 3. Bone endpoint refitting with symmetry_pairs + min_length
        heads = np.array([[0.0, 0.0, -0.05], [0.04, -0.03, 0.02], [-0.04, -0.03, 0.02], [0.0, 0.0, 0.0]])
        tails = np.array([[0.0, 0.0, 0.08], [0.07, -0.03, 0.02], [-0.07, -0.03, 0.02], [0.0, 0.0, 1e-6]])
        # Slight asymmetric noise in field probe via perturbed input
        heads_noisy = heads.copy()
        heads_noisy[1, 2] += 0.004
        nh, nt = xfer.compute_refit_bone_endpoints(
            heads_noisy, tails, field, symmetry_pairs=((1, 2),), pivot_x=0.0, min_length=0.005,
        )
        self.assertAlmostEqual(float(nh[1, 0] + nh[2, 0]), 0.0, places=9)
        self.assertAlmostEqual(float(nh[1, 2]), float(nh[2, 2]), places=9)
        self.assertAlmostEqual(float(nt[1, 0] + nt[2, 0]), 0.0, places=9)
        self.assertGreaterEqual(float(np.linalg.norm(nt[3] - nh[3])), 0.005 - 1e-9)

        # 4. Rigid-socket eyeball (MUST stay an exact sphere with zero shear!) vs smooth lash strip
        from angelo_agent import face_rig_mesh
        eye_v, _, _ = _make_uv_sphere(radius=0.014, rings=10, segs=16, center=(0.036, -0.075, 0.022))
        eye_rigid = xfer.compute_attachment_transform(eye_v, src_v, dst_aniso, field, rigid_socket=True)
        c_out, r_out, roundness = face_rig_mesh.sphere(eye_rigid)
        # Sphericity preserved to machine precision!
        self.assertLess(roundness, 1e-9)
        self.assertGreater(r_out, 0.014)
        # Eye center tracked the widened + lifted socket accurately
        expected_eye_c = np.array([0.036 * 1.35, -0.075 - 0.02, 0.022 * 1.10 + 0.04])
        self.assertLess(float(np.linalg.norm(c_out - expected_eye_c) * 1000.0), 1.0)

        # Non-rigid lash conforms anisotropically to follow the wider eyelid
        lash_v = np.array([[0.022, -0.095, 0.032], [0.036, -0.098, 0.035], [0.050, -0.095, 0.032]])
        lash_soft = xfer.compute_attachment_transform(lash_v, src_v, dst_aniso, field, rigid_socket=False)
        width_before = float(lash_v[-1, 0] - lash_v[0, 0])
        width_after = float(lash_soft[-1, 0] - lash_soft[0, 0])
        self.assertAlmostEqual(width_after / width_before, 1.35, delta=0.03)

    def test_perfection_wave_regions_locks_tight_sculpt_and_spec(self):
        from angelo_agent import char_conform_mesh3d as m3d, char_conform_regions as creg, char_conform_sil2d_sdf as s2sdf

        # 1. Spec: RESTORE, armature pointer, PROJECTION_MODES, LOCK_REGIONS, LOCK_BEHAVIORS
        self.assertIn("RESTORE", spec.CONFORM_OPERATIONS)
        self.assertEqual(spec.PROJECTION_MODES, ("SOFT", "BALANCED", "TIGHT_SCULPT"))
        self.assertIn("HANDS", spec.LOCK_REGIONS)
        arm_handle = "doc:object:hero_rig"
        op = {
            "kind": "character_conform",
            "target": OBJ_SRC,
            "parameters": {
                "operation": "CONFORM",
                "mode": "MESH_3D",
                "target_mesh": OBJ_TGT,
                "armature": arm_handle,
                "projection_mode": "TIGHT_SCULPT",
                "lock_regions": ["HANDS"],
                "lock_behavior": "PRESERVE_SHAPE",
            },
        }
        spec.canonical_character_conform(op)
        self.assertIn(arm_handle, spec.char_conform_references(op))
        self.assertIn(arm_handle, spec.char_conform_written_extra(op))
        restore_op = {"kind": "character_conform", "target": OBJ_SRC,
                      "parameters": {"operation": "RESTORE", "mode": "MESH_3D", "armature": arm_handle}}
        spec.canonical_character_conform(restore_op)
        self.assertIn(arm_handle, spec.char_conform_written_extra(restore_op))

        # 2. Region masks, per-region diagnostics, and multi-island rigid eye/teeth grouping
        sbv, sbt = _make_humanoid(height=1.65)
        lm_body = {"HEAD_TOP": (0.0, 0.0, 1.65), "CHIN": (0.0, -0.05, 1.42), "NECK": (0.0, 0.0, 1.36),
                   "WRIST_L": (0.55, 0.0, 1.05), "WRIST_R": (-0.55, 0.0, 1.05),
                   "ANKLE_L": (0.12, 0.0, 0.08), "ANKLE_R": (-0.12, 0.0, 0.08)}
        lock_hands = creg.compute_lock_region_mask(sbv, {"region": "FULL_BODY", "points": lm_body}, ["HANDS"])
        self.assertEqual(lock_hands.shape, (len(sbv),))
        self.assertGreater(float(lock_hands.max()), 0.8)
        self.assertAlmostEqual(float(lock_hands.min()), 0.0)
        err_mm = np.where(sbv[:, 2] > 1.4, 4.5, 0.4)
        rep = creg.compute_region_errors(sbv, err_mm, lm_body, "FULL_BODY")
        self.assertIn("region_errors", rep)
        self.assertTrue(bool(rep.get("worst_region")))
        self.assertLessEqual(len(rep.get("top_hotspots", [])), 8)

        # Two concentric eye shells on L + one on R -> 2 socket groups (L merged, R separate)
        e_l_in, t_l_in, _ = _make_uv_sphere(radius=0.012, rings=6, segs=8, center=(0.035, -0.08, 1.55))
        e_l_out, t_l_out, _ = _make_uv_sphere(radius=0.013, rings=6, segs=8, center=(0.035, -0.08, 1.55))
        e_r, t_r, _ = _make_uv_sphere(radius=0.012, rings=6, segs=8, center=(-0.035, -0.08, 1.55))
        n1, n2 = len(e_l_in), len(e_l_out)
        eyes_v = np.vstack([e_l_in, e_l_out, e_r])
        eyes_t = np.vstack([t_l_in, t_l_out + n1, t_r + n1 + n2])
        groups = creg.group_rigid_islands(eyes_v, m3d.build_mesh_edges(eyes_t))
        self.assertEqual(len(groups), 2)

        # 3. 3D Tight Sculpt + PIN_WORLD lock mask keeps locked vertices fixed
        shv, sht, _ = _make_open_head(scale=(1.0, 1.0, 1.0))
        thv, tht, _ = _make_open_head(scale=(1.12, 1.08, 1.06), nose_bump=0.030)
        pin_mask = (shv[:, 2] > 0.08).astype(np.float64)
        out_v, met = m3d.conform_mesh_3d(
            shv, sht, thv, tht, region="HEAD", projection_mode="TIGHT_SCULPT",
            lock_weights=pin_mask, lock_behavior="PIN_WORLD",
        )
        self.assertIn("local_foldover_pct", met)
        self.assertLess(float(np.max(np.linalg.norm(out_v[pin_mask > 0.5] - shv[pin_mask > 0.5], axis=1))), 1e-4)

        # 4. Sub-pixel coverage SDF accuracy (0.5 iso-contour at radius 18.4 -> -0.4 px at r=18.0)
        yy, xx = np.mgrid[0:64, 0:64]
        cov = np.clip(18.4 - np.hypot(xx - 32.0, yy - 32.0) + 0.5, 0.0, 1.0).astype(np.float32)
        csdf, _, _ = s2sdf.compute_coverage_sdf(cov)
        self.assertEqual(csdf.shape, (64, 64))
        self.assertLess(abs(float(csdf[32, 50]) - (-0.4)), 0.15)

    def test_socket_retry_uses_eye_level_width_and_requires_two_deep_pockets(self):
        from angelo_agent import char_conform_aperture3d as ap, char_conform_face3d as face

        v, t, _ = _make_uv_sphere(radius=0.11, rings=48, segs=64, scale=(0.88, 1.02, 1.18))
        x, y, z = v.T
        seeds = {"L": np.array([0.017, -0.09, 0.02]), "R": np.array([-0.017, -0.09, 0.02])}
        points = {"EYE_L": seeds["L"], "EYE_R": seeds["R"]}
        for width in (0.01, 0.021):
            for count in (0, 1, 2):
                mesh = v.copy()
                mesh[z < -0.09, 0] *= 5.0
                for sign in (1., -1.)[:count]:
                    radius = ((x - sign * 0.042) / width) ** 2 + ((z - 0.02) / (0.75 * width)) ** 2
                    mesh[:, 1] += 0.033 * np.maximum(1.0 - radius ** 2, 0.) * (y < -0.02)
                fr = face.build_head_frame(mesh, points)
                pair = ap._retry_socket_pair(mesh @ fr["lat"], mesh @ fr["up"], mesh @ fr["fwd"], t,
                                             fr, seeds, max(0.034, 0.12 * fr["head_w"]))
                if count < 2:
                    self.assertIsNone(pair)
                    continue
                detected = ap.detect_eye_apertures(mesh, t, points, existing_loops={})
                for side, sign in (("L", 1), ("R", -1)):
                    self.assertAlmostEqual(pair[side]["center"][0], sign * 0.042, delta=0.005)
                    self.assertIsNotNone(detected[side])

    def test_socket_visibility_uses_frontmost_surface_and_target_axes(self):
        from angelo_agent import char_conform_mesh3d_metrics as metrics

        # Two oppositely wound patches. The smaller patch starts behind
        # the sheet and crosses in front, without any local triangle fold.
        quad = np.array([[-1., 0., -1.], [1., 0., -1.], [1., 0., 1.], [-1., 0., 1.]])
        triangles = np.array([[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6]])
        for angle, scale in ((0.0, 0.015), (1.1, 2.0)):
            c, s = np.cos(angle), np.sin(angle)
            basis = np.array([[c, s, 0.], [-s, c, 0.], [0., 0., 1.]])
            center = np.array([-0.5, 0.3, 0.1])
            frame = dict(lat=basis[0], fwd=-basis[1], up=basis[2])
            aperture = dict(width=scale, height=scale / 2, center=center)
            eyes = dict(head_frame=frame, unmeasured_sides=("L",), L=aperture)
            v = np.vstack([quad, 0.25 * quad])
            for depth, visible in ((0.2, False), (-0.2, True)):
                v[4:, 1] = depth
                world = center + scale * (v @ basis)
                for t in (triangles, triangles[:, ::-1]):
                    count, = metrics.visible_socket_backfaces(world, t, eyes)
                    self.assertEqual(count > 0, visible)

    def test_socket_retry_requires_independent_improvements_and_publishes_one_fit(self):
        from angelo_agent import char_conform_mesh3d_metrics as metrics

        def run(backfaces, *, rim=1.0, distance=0.1, folds=0.0, sides=("L", "R"), other_eye=0):
            calls, output = [], {}

            def solve(keep_depth, arrays):
                calls.append(keep_depth)
                arrays.update(sides=sides if keep_depth else ("L", "R"),
                              backfaces=(0, other_eye) if keep_depth else backfaces,
                              exterior=np.array([True, False]),
                              per_vert_mm=np.array([distance, 3.0]) if keep_depth else np.array([0.5, 1.0]))
                return keep_depth, dict(eye_loop_mean_mm=rim if keep_depth else 2.0, min_iou_after=0.9,
                                        inverted_normal_pct=0.0, local_foldover_pct=folds if keep_depth else 0.0,
                                        landmark_mean_mm=1.0, warnings=[])

            chosen, report = metrics.check_socket_fit(solve, output)
            self.assertEqual(set(output), {"per_vert_mm"})
            self.assertEqual(bool(report["warnings"]), chosen)
            np.testing.assert_array_equal(output["per_vert_mm"], [distance, 3.0] if chosen else [0.5, 1.0])
            return chosen, calls

        self.assertEqual(run(()), (False, [False]))
        self.assertEqual(run((1, 2)), (False, [False]))
        self.assertEqual(run((320, 0)), (True, [False, True]))
        for kwargs in [dict(distance=0.7), dict(rim=3.0), dict(folds=0.1), dict(sides=("R",)), dict(other_eye=2)]:
            self.assertEqual(run((320, 0), **kwargs), (False, [False, True]))

    def test_closed_socket_preserves_positions_in_ellipse_coordinates(self):
        from angelo_agent import char_conform_aperture3d as aperture

        lat, fwd, up = np.eye(3)
        frame = dict(lat=lat, up=up, fwd=-fwd, mid_lat=0.0, head_w=0.2, head_d=0.15, c_lo=0.0)

        def make(rx, ry):
            radius = 1.0 / np.hypot(aperture._COS_TH / rx, aperture._SIN_TH / ry)
            eye = aperture._pack_aperture(
                "L", "geometric_margin", False, np.zeros(0, dtype=int), 0.048, 0.0, 0.10,
                radius, np.full_like(radius, 0.10), frame, depth_max=0.01,
            )
            return dict(L=eye, head_frame=frame)

        angles = np.arange(16) * (np.pi / 8)

        def samples(rx, ry):
            return np.column_stack([0.048 + 0.7 * rx * np.cos(angles), np.full(len(angles), -0.10),
                                    0.7 * ry * np.sin(angles)])

        circle, slit = (0.016, 0.016), (0.018, 0.007)
        for start, end in ((circle, slit), (slit, circle)):
            verts = samples(*start)
            src, dst = make(*start), make(*end)
            lock = np.zeros(len(verts))
            lock[1] = 1.0

            def fit(cavities):
                return aperture.prewarp_eye_apertures(
                    verts, np.empty((0, 3), dtype=int), src, dst, cavities, lock_weights=lock,
                )[0]

            closed = fit(np.ones(len(verts), dtype=bool))
            expected = samples(*end)
            expected[1] = verts[1]
            np.testing.assert_array_equal(closed[1], verts[1])
            np.testing.assert_allclose(closed, expected, atol=0.0002)
            # The recessed wall may flare behind the visible rim. Its
            # position must not make a symmetric pair use different maps.
            shell = np.vstack((verts, 2 * (verts - src["L"]["center"]) + src["L"]["center"]))
            flared, _ = aperture.prewarp_eye_apertures(
                shell, np.empty((0, 3), dtype=int), src, dst, np.arange(len(shell)) >= len(verts),
                lock_weights=np.tile(lock, 2),
            )
            np.testing.assert_allclose(flared[:len(verts)], closed, atol=1e-12)
            # Without a pocket, preserve the existing radial correspondence.
            radial = fit(np.zeros(len(verts), dtype=bool))
            delta = radial - src["L"]["center"]
            original = verts - src["L"]["center"]
            np.testing.assert_allclose(np.cross(delta, original), 0.0, atol=1e-12)

    def test_eye_aperture_ear_envelope_and_bidirectional_coverage(self):
        from angelo_agent import (
            char_conform_aperture3d as ap3d, char_conform_coverage as cov3d,
            char_conform_ear3d as ear3d, char_conform_mesh3d as m3d, char_conform_transfer as xfer,
        )

        def _make_closed_feature_head(eye_rx, eye_rz, ear_r, ear_out):
            v, t, _ = _make_uv_sphere(radius=0.11, rings=48, segs=64, scale=(0.88, 1.02, 1.18))
            x, y, z = v[:, 0], v[:, 1], v[:, 2]
            # Nose prominence at -Y
            front = y < -0.02
            v[:, 1] -= 0.022 * np.exp(-((x / 0.015) ** 2 + ((z + 0.012) / 0.022) ** 2)) * front
            # Recessed closed eye sockets on L (+X) and R (-X)
            for sx in (1.0, -1.0):
                d2 = ((x - sx * 0.046) / eye_rx) ** 2 + ((z - 0.020) / eye_rz) ** 2
                v[:, 1] += np.where(front & (d2 < 1.0), 0.018 * np.clip(1.0 - d2 * d2, 0.0, 1.0), 0.0)
                # Protruding lateral ears
                ed2 = ((y - 0.015) / ear_r) ** 2 + ((z - 0.005) / (1.3 * ear_r)) ** 2
                side_m = (x * sx) > 0.055
                v[:, 0] += sx * np.where(side_m & (ed2 < 1.0), ear_out * (np.maximum(1.0 - ed2, 0.0) ** 1.2), 0.0)
            lm = {"EYE_L": np.array([0.046, -0.090, 0.020]), "EYE_R": np.array([-0.046, -0.090, 0.020]),
                  "NOSE_TIP": np.array([0.0, -0.130, -0.012]), "CHIN": np.array([0.0, -0.075, -0.118]),
                  "HEAD_TOP": np.array([0.0, 0.0, 0.130])}
            return v, t, lm

        sv, st, slm = _make_closed_feature_head(0.015, 0.008, 0.018, 0.014)
        tv, tt, tlm = _make_closed_feature_head(0.024, 0.020, 0.030, 0.030)
        se = m3d.build_mesh_edges(st)

        # 1. Unified aperture detection & non-flipping pre-warp (small slit -> wide stylized socket)
        sap = ap3d.detect_eye_apertures(sv, st, slm)
        tap = ap3d.detect_eye_apertures(tv, tt, tlm)
        self.assertEqual(sap["status"]["L"], "geometric_margin")
        self.assertEqual(tap["status"]["L"], "geometric_margin")
        self.assertGreater(tap["L"]["height"], 1.5 * sap["L"]["height"])
        sv_ap, ap_info = ap3d.prewarp_eye_apertures(sv, st, sap, tap, np.zeros(len(sv), dtype=bool))
        self.assertEqual(sorted(ap_info["applied_sides"]), ["L", "R"])
        err_ap = ap3d.measure_eye_aperture_error(sv_ap, st, tap, tlm)
        self.assertIsNotNone(err_ap)
        self.assertGreater(err_ap["height_ratio"], 0.80)
        self.assertLess(err_ap["height_ratio"], 1.25)
        # Keep measured depth for a closed target even when a fallback is requested.
        retained, _ = ap3d.prewarp_eye_apertures(
            sv, st, sap, tap, np.zeros(len(sv), dtype=bool), keep_socket_depth=True,
        )
        np.testing.assert_array_equal(retained, sv_ap)

        # 2. Ear envelope detection & zero-temple-displacement local pre-warp
        s_ears = ear3d.detect_ear_envelopes(sv, st, slm)
        t_ears = ear3d.detect_ear_envelopes(tv, tt, tlm)
        self.assertIsNotNone(s_ears["L"])
        self.assertIsNotNone(t_ears["L"])
        sv_ear, ear_rm, _, _, _, ratios = ear3d.prewarp_ears(sv, se, s_ears, t_ears)
        self.assertGreater(ratios["L"], 1.25)
        self.assertGreater(float(sv_ear[:, 0].max()), float(sv[:, 0].max()) + 0.005)
        temple_m = (~s_ears["ear_mask_l"]) & (~s_ears["ear_mask_r"])
        self.assertLess(float(np.max(np.linalg.norm(sv_ear[temple_m] - sv[temple_m], axis=1))), 1e-12)

        # 3. Featureless smooth sphere fallback returns None cleanly for eyes and ears
        fv, ft, _ = _make_uv_sphere(radius=0.11, rings=16, segs=24)
        self.assertIsNone(ap3d.detect_eye_apertures(fv, ft, slm)["L"])
        self.assertIsNone(ear3d.detect_ear_envelopes(fv, ft, slm)["L"])

        # 4. Voronoi areas, normalized cotangent weights, cotangent rest frames, & reverse coverage
        aw = cov3d.compute_vertex_areas(sv, st)
        cw = cov3d.compute_cotangent_edge_weights(sv, st, se)
        self.assertTrue(np.all((aw >= 0.35 - 1e-9) & (aw <= 3.0 + 1e-9)))
        self.assertTrue(np.all((cw >= 0.10 - 1e-9) & (cw <= 6.0 + 1e-9)))
        rc = xfer.precompute_rest_frames(sv, se, tris=st, edge_weights=cw)
        self.assertIsNotNone(rc.get("ew"))
        sl = cov3d.compute_part_labels(sv, s_ears, None)
        tl = cov3d.compute_part_labels(tv, t_ears, None)
        samp = cov3d.sample_target_coverage_points(tv, tt, None, tl, max_samples=600)
        dw_r, rhs_r, acc = cov3d.accumulate_reverse_coverage(sv, st, None, sl, samp, t_diag=0.35)
        self.assertGreater(acc, 50)
        self.assertTrue(np.all(np.isfinite(dw_r)) and np.all(np.isfinite(rhs_r)))

        # 5. Full end-to-end 3D conform opens closed eye slits and expands ears cleanly
        out_v, met = m3d.conform_mesh_3d(sv, st, tv, tt, region="HEAD", iterations=3)
        self.assertLess(met["local_foldover_pct"], 0.8)
        self.assertGreater(float(out_v[:, 0].max()), float(sv[:, 0].max()) + 0.006)
        self.assertGreater(met.get("eye_aperture_height_ratio", 0.0), 0.80)

    def test_arbitrary_yaw_scale_3d_conform_and_post_conform_card_handoffs(self):
        from angelo_agent import (
            card_kit as kit, char_conform_card as card_mod,
            char_conform_landmarks as lm_mod, char_conform_mesh3d as m3d,
        )

        # 1. Yaw-invariant 3D conform across +90, -90, 180, +135 deg + non-unit scale & world offset
        sv, st, _ = _make_uv_sphere(radius=0.11, rings=28, segs=36, scale=(0.88, 1.02, 1.18))
        front = sv[:, 1] < -0.02
        sv[:, 1] -= 0.024 * np.exp(-((sv[:, 0] / 0.015) ** 2 + ((sv[:, 2] + 0.012) / 0.022) ** 2)) * front
        for sx in (1.0, -1.0):
            d2 = ((sv[:, 0] - sx * 0.044) / 0.018) ** 2 + ((sv[:, 2] - 0.020) / 0.012) ** 2
            sv[:, 1] += np.where(front & (d2 < 1.0), 0.015 * np.clip(1.0 - d2 * d2, 0.0, 1.0), 0.0)
        tv_base = sv.copy()
        tv_base[:, 0] *= 1.12; tv_base[:, 2] *= 0.94

        for deg, sc in ((90, 1.0), (-90, 1.0), (180, 0.75), (135, 1.35)):
            r_mat = lm_mod.yaw_rotation_z(math.radians(deg))
            tv_rot = (tv_base @ r_mat.T) * sc + np.array([1.2, -0.8, 0.3])
            yaw_est = math.degrees(lm_mod.estimate_character_yaw(tv_rot, st, region="HEAD"))
            ang_err = abs(((yaw_est - deg + 180.0) % 360.0) - 180.0)
            self.assertLess(ang_err, 5.0, f"yaw={deg}: est={yaw_est:.2f}")
            out_v, met = m3d.conform_mesh_3d(sv, st, tv_rot, st, region="HEAD", iterations=2)
            self.assertLess(met["mean_surface_mm"], 2.0, (deg, met))
            self.assertLess(met["target_asymmetry_mm"], 1.0, (deg, met))
            self.assertGreater(met["min_iou_after"], 0.90, (deg, met))
            self.assertLess(met["inverted_normal_pct"], 1.0, (deg, met))
            # Verify world-space centroid landed on rotated target
            self.assertLess(float(np.linalg.norm(out_v.mean(axis=0) - tv_rot.mean(axis=0))), 0.02 * sc)

        # Verify PIN_WORLD lock stays exact in world coordinates even under rotated target
        r135 = lm_mod.yaw_rotation_z(math.radians(135.0))
        tv_135 = (tv_base @ r135.T) * 1.1 + np.array([0.4, -0.3, 0.1])
        lock_w = (sv[:, 2] > 0.09).astype(np.float64)
        out_pin, _ = m3d.conform_mesh_3d(sv, st, tv_135, st, region="HEAD", iterations=2,
                                         lock_weights=lock_w, lock_behavior="PIN_WORLD")
        self.assertLess(float(np.max(np.linalg.norm(out_pin[lock_w > 0.5] - sv[lock_w > 0.5], axis=1))), 1e-6)

        # 2. Post-conform next-step buttons on CharConformCard (hidden pre-conform, shown post-conform, compact)
        class _StubSource:
            def __init__(self, snap):
                self._snap = snap
                self.applied = []
            def snapshot(self):
                return self._snap
            def apply(self, action, options, host):
                self.applied.append(action)
                return True, card_mod.INFO_KIND, "OK", ""

        class _MeasureView:
            _font = _mono = 0
            def measure(self, text, size, *_a, **_kw): return len(str(text)) * float(size) * 0.55
            def elide(self, text, width, size, *_a, **_kw): return str(text)
            def wrap(self, text, width, size, *_a, **_kw): return [(str(text), False)]

        src_pre = _StubSource(card_mod.Snapshot(source_name="Hero", target_name="Scan", region="FULL_BODY", has_backup=False))
        card_pre = card_mod.CharConformCard(src_pre)
        plan_pre = card_pre.layout(_MeasureView(), 1280, 800, 1.0, kit.UiState())
        self.assertNotIn("bake_textures", plan_pre.hit_actions())
        self.assertNotIn("open_face_rig", plan_pre.hit_actions())
        self.assertLessEqual(float(plan_pre.card[3]), 510.0)

        src_post = _StubSource(card_mod.Snapshot(source_name="Hero", target_name="Scan", region="FULL_BODY", has_backup=True, last_iou=0.96, last_p95_mm=4.2))
        card_post = card_mod.CharConformCard(src_post)
        plan_post = card_post.layout(_MeasureView(), 1280, 800, 1.0, kit.UiState())
        self.assertIn("bake_textures", plan_post.hit_actions())
        self.assertIn("open_face_rig", plan_post.hit_actions())
        self.assertLessEqual(float(plan_post.card[3]), 520.0)

        src_body = _StubSource(card_mod.Snapshot(source_name="Hero", target_name="Scan", region="BODY", has_backup=True))
        card_body = card_mod.CharConformCard(src_body)
        plan_body = card_body.layout(_MeasureView(), 1280, 800, 1.0, kit.UiState())
        self.assertIn("bake_textures", plan_body.hit_actions())
        self.assertNotIn("open_face_rig", plan_body.hit_actions())

    def test_cavity_containment_and_nostril_guard(self):
        from angelo_agent import (
            char_conform_coverage as cov3d, char_conform_face3d as face3d, char_conform_mesh3d as m3d,
        )

        # 1. Cavity-bag poke-through guard tucks penetrating cavity vertices safely inside thin target shells
        v, t, _ = _make_uv_sphere(radius=0.10, rings=16, segs=24)
        edges = m3d.build_mesh_edges(t)
        cav = np.zeros(len(v), dtype=bool)
        idx = int(np.argmin(v[:, 1]))   # Front-most pole
        cav[idx] = True
        v_poked = v.copy()
        v_poked[idx, 1] -= 0.004   # Pokes 4mm outside the front surface
        q_fn = m3d._make_mesh_nearest_query(v, t)
        out = cov3d.remove_lowfreq_normal_bias(
            v_poked, t, edges, q_fn, 1.0, cav, np.zeros(len(v)), np.zeros(len(v)), t_diag=0.25, passes=2,
        )
        # Poking cavity vertex must be pushed strictly inside the surface (y > v[idx, 1])
        self.assertGreater(float(out[idx, 1]), float(v[idx, 1]) + 0.0002)

        # 2. Narrow nostril cavities right under NOSE_TIP must never hijack MOUTH_L/MOUTH_R
        hv, ht, _ = _make_uv_sphere(radius=0.10, rings=36, segs=48, scale=(0.85, 1.0, 1.18))
        # Indent two narrow nostril pockets just 5mm below NOSE_TIP and ±5mm apart
        for sx in (1.0, -1.0):
            d2 = ((hv[:, 0] - sx * 0.005) / 0.004) ** 2 + ((hv[:, 2] + 0.017) / 0.003) ** 2
            hv[:, 1] += np.where((hv[:, 1] < -0.05) & (d2 < 1.0), 0.018 * (1.0 - d2), 0.0)
        base_lm = {
            "EYE_L": np.array([0.026, -0.075, 0.024]), "EYE_R": np.array([-0.026, -0.075, 0.024]),
            "NOSE_TIP": np.array([0.0, -0.102, -0.012]), "CHIN": np.array([0.0, -0.072, -0.070]),
            "MOUTH_L": np.array([0.020, -0.084, -0.036]), "MOUTH_R": np.array([-0.020, -0.084, -0.036]),
        }
        d_pts, _ = face3d.extract_dense_face_landmarks(hv, ht, base_lm)
        if "MOUTH_L" in d_pts:
            self.assertGreater(abs(float(d_pts["MOUTH_L"][0])), 0.012)
            self.assertLess(float(d_pts["MOUTH_L"][2]), -0.022)

    def test_hand_frame_roll_5digit_prealign_and_gating(self):
        from angelo_agent import char_conform_body3d as b3d, char_conform_hand3d as h3d, char_conform_mesh3d as m3d

        def _make_hand_mesh(curl_deg=0.0, roll_deg=0.0, finger_scale=1.0):
            parts_v, parts_t, off = [], [], 0
            # Palm box (along -Z from wrist z=0 to knuckles z=-0.10, width along +X [-0.045, +0.045], thickness Y [-0.012, +0.012])
            pv, pt, _ = _make_uv_sphere(radius=1.0, rings=10, segs=14, center=(0.0, 0.0, -0.055), scale=(0.046, 0.014, 0.062))
            parts_v.append(pv); parts_t.append(pt + off); off += len(pv)
            # 4 fingers (INDEX..PINKY) along -Z from z=-0.115 to tip, optionally curled forward (-Y)
            for fx, fl in ((0.032, 0.078), (0.008, 0.088), (-0.016, 0.080), (-0.036, 0.064)):
                fl_s = fl * finger_scale
                fv, ft, _ = _make_uv_sphere(radius=1.0, rings=10, segs=10, center=(fx, 0.0, -0.115 - 0.5 * fl_s), scale=(0.0085, 0.0085, 0.52 * fl_s))
                if abs(curl_deg) > 1e-3:
                    dz = np.clip(-0.115 - fv[:, 2], 0.0, fl_s)
                    rad = math.radians(curl_deg) * (dz / max(fl_s, 1e-6))
                    fv[:, 1] -= np.sin(rad) * dz * 0.45
                parts_v.append(fv); parts_t.append(ft + off); off += len(fv)
            # Thumb protruding on +X side (along diagonal +X, -Z)
            tv_h, tt_h, _ = _make_uv_sphere(radius=1.0, rings=8, segs=10, center=(0.062, -0.004, -0.082), scale=(0.026, 0.011, 0.032))
            parts_v.append(tv_h); parts_t.append(tt_h + off); off += len(tv_h)
            v_all = np.vstack(parts_v); t_all = np.vstack(parts_t)
            if abs(roll_deg) > 1e-3:
                c, s = math.cos(math.radians(roll_deg)), math.sin(math.radians(roll_deg))
                R = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
                v_all = v_all @ R.T
            v_all[:, 0] += 0.45  # Left side (+X)
            return v_all, t_all, np.array([0.45, 0.0, 0.0]), np.array([0.45, 0.0, -0.115 - 0.088 * finger_scale])

        vs, ts, wr_s, tip_s = _make_hand_mesh(curl_deg=28.0, roll_deg=-80.0, finger_scale=0.92)
        vt, tt, wr_t, tip_t = _make_hand_mesh(curl_deg=0.0, roll_deg=0.0, finger_scale=1.08)

        # 1. Thumb-signed forearm roll recovers ~80 deg rotation without 180 deg PCA flip
        roll = h3d.compute_forearm_roll(vs, vt, wr_s, tip_s, wr_t, tip_t, np.array([0.0, 0.0, -1.0]), side=1.0)
        self.assertGreater(abs(math.degrees(roll)), 65.0)
        self.assertLess(abs(math.degrees(roll)), 95.0)

        # 2. 5-digit segmentation isolates all 5 digits cleanly without invading opposite side of palm
        seg_t = h3d.segment_hand_digits(vt, tt, wr_t, tip_t, side=1.0)
        self.assertIsNotNone(seg_t)
        self.assertEqual(sorted(seg_t["digits"].keys()), [1, 2, 3, 4, 5])
        self.assertLess(seg_t["digits"][1]["length"], 0.085)

        # 3. 1-to-1 digit pre-alignment uncurls & scales fingers cleanly, and cross-finger gating blocks neighbor snaps
        vs0, ts0, wr0, tip0 = _make_hand_mesh(curl_deg=25.0, roll_deg=0.0, finger_scale=0.85)
        e0 = m3d.build_mesh_edges(ts0)
        out_v, d_rest, d_ids, d_polys = h3d.prealign_hand_digits(
            vs0, ts0, e0, vt, tt, {"points": {"WRIST_L": wr0, "HAND_TIP_L": tip0}}, {"points": {"WRIST_L": wr_t, "HAND_TIP_L": tip_t}},
        )
        self.assertTrue(np.any(d_rest))
        self.assertEqual(len(d_polys), 5)
        # Cross-finger correspondence gate zeroes a vertex on digit 2 (INDEX) snapped onto digit 3 (MIDDLE)
        idx_v = np.flatnonzero(d_ids == 2)
        q_bad = out_v.copy()
        q_bad[idx_v] = d_polys[3][1]   # Wrongly snapped onto MIDDLE midpoint
        w_f = b3d.filter_digit_and_axillary_corresp(
            out_v, q_bad, np.ones(len(out_v)), {"digit_ids": d_ids, "tgt_digit_polylines": d_polys}, e0,
        )
        self.assertLess(float(np.mean(w_f[idx_v])), 0.15)

    def test_front_jaw_contour_extraction_and_x_only_taper(self):
        from angelo_agent import char_conform_sil2d_sdf as sdf

        # Build a synthetic 240x160 front full-body silhouette with a wide neck occluding a sharp V-chin
        h, w = 240, 160
        fg = np.zeros((h, w), dtype=bool)
        # Torso + legs
        fg[12:182, 56:104] = True
        # Neck (rows 182..204, half-width 14 px -> 28 px wide)
        fg[182:205, 66:94] = True
        # Head (rows 196..232, half-width 22 px)
        yy, xx = np.ogrid[:h, :w]
        fg |= (((xx - 80.0) / 22.0) ** 2 + ((yy - 214.0) / 18.0) ** 2) <= 1.0

        # 1. Flat uniform RGB (no chin-to-neck shading/outline) -> must return None!
        flat_rgb = np.repeat(np.where(fg[:, :, None], 0.80, 0.20), 3, axis=2).astype(np.float32)
        self.assertIsNone(sdf.extract_front_jaw_mask(flat_rgb, fg))

        # 2. Shaded V-chin (bright face=0.82 over darker neck shadow=0.52, plus 1-px dark mouth line at row 201)
        shaded = np.repeat(np.where(fg[:, :, None], 0.52, 0.20), 3, axis=2).astype(np.float32)
        for ry in range(192, 233):
            jaw_hw = min(22.0, 2.0 + 1.45 * (ry - 192))
            face_row = fg[ry] & (np.abs(np.arange(w) - 80.0) <= jaw_hw)
            shaded[ry, face_row, :] = 0.82
        shaded[201, 74:87, :] = 0.45   # Dark mouth line must be bridged cleanly!
        jm = sdf.extract_front_jaw_mask(shaded, fg)
        self.assertIsNotNone(jm)
        self.assertEqual(jm.shape, fg.shape)
        # Chin apex rows must be narrow V-taper while rows below chin apex are zeroed
        self.assertFalse(bool(np.any(jm[:191] >= 0.5)))
        w_apex = int(np.count_nonzero(jm[193] >= 0.5))
        w_cheek = int(np.count_nonzero(jm[205] >= 0.5))
        self.assertLess(w_apex, 14)
        self.assertGreater(w_cheek, 30)

        # 3. apply_front_jaw_taper adds purely horizontal (X-only) forces (zero Z squish!)
        v, t, _ = _make_uv_sphere(radius=0.09, rings=18, segs=24, center=(0.0, 0.0, 0.78))
        H = np.zeros((len(v), 3, 3)); rhs = np.zeros((len(v), 3))
        ctr = np.array([0.0, 0.0, 0.0]); he = 1.0; res = 240; w_px = 2.0 * he / (res - 1)
        px = (v[:, 0] + he) / w_px; py = (v[:, 2] + he) / w_px
        hm = np.ones(len(v), dtype=bool); zf = np.zeros(len(v), dtype=bool)
        sdf.apply_front_jaw_taper(
            jm, px, py, v, v, hm, zf, zf, {"chin_z": 0.69, "neck_y_f": 0.0}, 0.87, -0.09, 0.09,
            w_px, 4.0, np.array([1.0, 0.0, 0.0]), H, rhs, np.zeros(len(v)), None, ctr, he,
        )
        # Strictly zero Y and Z force (pure X taper!)
        self.assertLess(float(np.max(np.abs(rhs[:, 1:]))), 1e-12)

    def test_2d_head_chin_ear_cheek_bridge_and_side_face_anchors(self):
        from angelo_agent import char_conform_sil2d_lm as s2lm

        # 1. detect_head_chin_row catches throat-to-chin overhang occurring right at y_neck without jumping to nose
        h, w = 120, 120
        side = np.zeros((h, w), dtype=bool)
        # Neck rows 18..41 (back=48, throat=66, width=19); chin overhangs right at row 42 (front=78)
        side[18:42, 48:67] = True
        for ry in range(42, 101):
            t = (ry - 42) / 58.0
            back = int(round(46 - 10 * math.sin(math.pi * min(1.0, max(0.0, (t - 0.15) / 0.85)))))
            front = 78
            if 50 <= ry <= 56:
                front = 76   # Mouth recess
            elif 60 <= ry <= 70:
                front = int(round(78 + 7 * math.sin(math.pi * (ry - 60) / 10.0)))   # Nose peak at ry=65
            elif 71 <= ry <= 77:
                front = 76   # Nasion recess
            elif ry > 86:
                front = int(round(78 - 22 * ((ry - 86) / 14.0) ** 2))
                back = int(round(back + 14 * ((ry - 86) / 14.0) ** 2))
            if front > back:
                side[ry, back:front + 1] = True
        chin_ry = s2lm.detect_head_chin_row(None, side, y_neck=42, y_crown=100)
        self.assertGreaterEqual(chin_ry, 40)
        self.assertLessEqual(chin_ry, 46)

        # 2. _add_side_face_anchors extracts HEAD_MOUTH_F, HEAD_NOSE_F, HEAD_NASION_F in strict profile order
        _, _, px_y, px_z = s2lm._px_funcs(np.zeros(3), 0.15, h)
        anc = {}
        s2lm._add_side_face_anchors(side, chin_ry, 100, px_y, px_z, 0.0, anc)
        for k in ("HEAD_MOUTH_F", "HEAD_NOSE_F", "HEAD_NASION_F"):
            self.assertIn(k, anc)
        self.assertLess(float(anc["HEAD_MOUTH_F"][2]), float(anc["HEAD_NOSE_F"][2]))
        self.assertLess(float(anc["HEAD_NOSE_F"][2]), float(anc["HEAD_NASION_F"][2]))
        # Nose tip projects further forward (-Y) than nasion recess
        self.assertLess(float(anc["HEAD_NOSE_F"][1]), float(anc["HEAD_NASION_F"][1]))

        # 3. _sample_head_front_ear_aware separates protruding ears and smoothly bridges slim jaw->temple cheeks
        fb = np.zeros((h, w), dtype=bool)
        jc = np.zeros((h, w), dtype=np.float32)
        yc, yt, mid_x = 30, 100, 60.0
        for ry in range(yc, yt + 1):
            t = (ry - yc) / float(yt - yc)
            # Inverted-egg anime face: narrow V-chin (hw=3->17), wide forehead/cranium (hw=22 at t=0.72)
            face_hw = 3.0 + 19.0 * (1.0 - (1.0 - min(t / 0.72, 1.0)) ** 1.7) if t <= 0.72 else 22.0 * math.sqrt(max(0.0, 1.0 - ((t - 0.72) / 0.28) ** 2))
            ear_bump = 5.5 * math.sin(math.pi * (t - 0.30) / 0.22) if 0.30 <= t <= 0.52 else 0.0
            neck_hw = 10.0 if t < 0.22 else 0.0
            full_hw = max(face_hw + ear_bump, neck_hw)
            x0, x1 = max(0, int(round(mid_x - full_hw))), min(w - 1, int(round(mid_x + full_hw)))
            fb[ry, x0:x1 + 1] = True
            if t <= 0.40:
                jx0, jx1 = max(0, int(round(mid_x - face_hw))), min(w - 1, int(round(mid_x + face_hw)))
                jc[ry, jx0:jx1 + 1] = 1.0
        samps, ear_pk, env = s2lm._sample_head_front_ear_aware(fb, yc, yt, mid_x, return_env=True, jaw_cov=jc)
        self.assertIsNotNone(ear_pk)
        ery, exr, exl = ear_pk
        self.assertGreaterEqual(ery, yc + int(0.28 * (yt - yc)))
        self.assertLessEqual(ery, yc + int(0.55 * (yt - yc)))
        _, cr, cl, spike = env
        self.assertTrue(bool(np.any(spike)))
        # Ear-stripped cheek at mid-ear row (t=0.40) stays strictly narrower than full ear silhouette & forehead max
        r_ear = int(round(0.40 * (yt - yc)))
        cheek_hw = 0.5 * (float(cr[r_ear]) + float(cl[r_ear]))
        ear_hw = 0.5 * float(exl - exr)
        self.assertLess(cheek_hw, ear_hw - 2.5)
        self.assertLess(cheek_hw, 21.5)

    def test_head2d_native_roi_features_metrics_and_ear_clamp(self):
        from angelo_agent import (
            char_conform_ear3d as ear3d,
            char_conform_head2d_feat as hfeat,
            char_conform_head2d_init as hinit,
            char_conform_head2d_metrics as hmet,
            char_conform_head_roi as hroi,
            char_conform_mesh3d as m3d,
            char_conform_sil2d_lm as sil_lm,
            char_conform_sil2d_sdf as sdf_mod,
        )

        # 1. Exact world<->native-pixel affine round-trip (< 0.05 px) for uncalibrated, shifted, and calibrated views
        nh, nw = 512, 384
        nat_cov = np.zeros((nh, nw), dtype=np.float64)
        nat_cov[60:460, 140:244] = 1.0
        sv_box = np.array([[-0.25, -0.15, 0.0], [0.25, 0.15, 1.80]], dtype=np.float64)
        m_norm, c_norm, ctr, he, _ = sdf_mod.normalize_uncalibrated_masks(
            {"front": nat_cov >= 0.5, "back": nat_cov >= 0.5}, 160, sv_box, coverage_masks={"front": nat_cov, "back": nat_cov},
        )
        self.assertIsNotNone(getattr(m_norm, "view_xform", None))
        xf_f = m_norm.view_xform["front"]
        # Verify exact match between _place_cov_iso output pixel and world_to_native_px
        pt_top = np.array([[0.0, 0.0, 1.80]], dtype=np.float64)
        pt_bot = np.array([[0.0, 0.0, 0.00]], dtype=np.float64)
        c_top, r_top = hroi.world_to_native_px(xf_f, "front", pt_top)
        c_bot, r_bot = hroi.world_to_native_px(xf_f, "front", pt_bot)
        self.assertLess(abs(float(r_top[0]) - 459.0), 1.5)
        self.assertLess(abs(float(r_bot[0]) - 60.0), 1.5)
        # Opposite shift updates view_xform cleanly
        b_before = m_norm.view_xform["back"]["b"].copy()
        hroi.shift_xform_opposite(m_norm.view_xform, "back", 3.0, -2.0, he, 160)
        self.assertGreater(float(np.linalg.norm(m_norm.view_xform["back"]["b"] - b_before)), 1.0)
        # Calibrated empty affine round-trip (< 0.05 px): front image empty rotated +90 deg X so ex=+X, ey=+Z
        mw = np.eye(4, dtype=np.float64)
        mw[:3, 0] = [1.0, 0.0, 0.0]
        mw[:3, 1] = [0.0, 0.0, 1.0]
        mw[:3, 2] = [0.0, -1.0, 0.0]
        mw[:3, 3] = [0.10, 0.0, 0.90]
        rx, ux, dx = np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0]), np.array([0.0, -1.0, 0.0])
        cal_xf = hroi.build_calibrated_xforms(
            {"front": (nat_cov, nh, nw, 1.20, 1.60, -0.5, -0.5, mw, rx, ux, dx, None)},
            {}, ctr, he, 160, sv_box[0], sv_box[1],
        )
        # World center of empty [0.10, 0, 0.90] maps to exact image center [(nw-1)/2, (nh-1)/2]
        cc, rr = hroi.world_to_native_px(cal_xf["front"], "front", np.array([[0.10, 0.0, 0.90]]))
        self.assertLess(abs(float(cc[0]) - 0.5 * (nw - 1)), 0.05)
        self.assertLess(abs(float(rr[0]) - 0.5 * (nh - 1)), 0.05)

        # 2. fill_interior_holes closes bright eye-sclera holes without filling exterior under-chin bay
        hole_m = np.zeros((64, 64), dtype=bool)
        hole_m[10:54, 16:48] = True
        hole_m[34:38, 22:27] = False  # enclosed sclera hole
        hole_m[10:22, 36:48] = False  # exterior under-chin concave bay touching border
        filled = hmet.fill_interior_holes(hole_m)
        self.assertTrue(bool(filled[36, 24]))
        self.assertFalse(bool(filled[16, 42]))

        # 3. Split-run CHIN_F pogonion + tilt-invariant cervicomental corner + cut-boundary tip guard
        res = 160
        sd_split = np.zeros((res, res), dtype=bool)
        # Floating submesh starting at y0=12 with a 3-px jagged bottom cut tip at rows 12..18 (must NOT trick neck!)
        sd_split[12:19, 75:78] = True
        # Forward-leaning neck from rows 19..56 with slight lower shoulder/trap flare below row 45
        for ry in range(19, 57):
            flare = max(0.0, (46 - ry) * 0.45)
            ant_c = int(round(86 + 6.0 * (ry - 19) / 37.0 + 0.4 * flare))
            post_c = int(round(62 + 4.0 * (ry - 19) / 37.0 - flare))
            sd_split[ry, post_c:ant_c + 1] = True
        # Split-run undercut row at ry=57..59: throat run [66..92] + GAP + overhanging chin run [97..106]
        sd_split[57:60, 66:93] = True
        sd_split[57:60, 97:107] = True
        # Full head above undercut ry=60..130
        sd_split[60:131, 56:107] = True
        det = hmet._detect_side_chin_throat(sd_split)
        self.assertIsNotNone(det)
        ry_cr, ry_men, ry_pog, x_pog, ry_cerv, x_cerv = det
        self.assertEqual(ry_cr, 130)
        # Must NOT pick the jagged bottom cut tip (ry=12..18) or lower neck (ry=19) as cervical corner!
        self.assertGreaterEqual(ry_cerv, 50)
        self.assertLessEqual(ry_cerv, 58)
        # Pogonion lands on the true chin run (x=106), NOT the throat run (x=92)!
        self.assertGreaterEqual(x_pog, 104.0)
        # Verify sil_lm.extract_body_2d_features CHIN_F uses full-row extent on split-run undercut (NEVER throat run!)
        fb_full = np.zeros((res, res), dtype=bool)
        sd_full = np.zeros((res, res), dtype=bool)
        fb_full[15:72, 66:76] = True; fb_full[15:72, 84:94] = True
        fb_full[72:120, 62:98] = True; fb_full[120:130, 74:86] = True; fb_full[130:152, 66:94] = True
        sd_full[15:118, 72:88] = True
        sd_full[118:128, 75:84] = True    # recessed throat (front col = 83)
        sd_full[128:131, 75:84] = True    # split-run undercut: throat run [75..83] + gap + chin run [88..95]!
        sd_full[128:131, 88:96] = True
        sd_full[131:152, 72:96] = True
        bf = sil_lm.extract_body_2d_features(fb_full, sd_full, np.array([0.0, 0.0, 0.90]), 1.05, res, region="FULL_BODY")
        self.assertIn("CHIN_F", bf["anchors"])
        w_px_s = 2.10 / float(res - 1)
        y_throat = -(83.0 * w_px_s - 1.05)
        y_chin_true = -(95.0 * w_px_s - 1.05)
        self.assertLess(abs(float(bf["anchors"]["CHIN_F"][1]) - y_chin_true), abs(float(bf["anchors"]["CHIN_F"][1]) - y_throat))

        # 4. Ear-notch Hermite bridge + DP interior jaw (accepts inked V-jaw, rejects un-inked clay noise!)
        h_r = 180
        f_m = np.zeros((h_r, h_r), dtype=bool)
        f_lu_ink = np.full((h_r, h_r), 0.72, dtype=np.float64)
        f_lu_clay = np.full((h_r, h_r), 0.72, dtype=np.float64)
        yc, yt, mx = 46, 156, 90.0
        hh_r = yt - yc
        for ry in range(10, yt + 1):
            t = (ry - yc) / float(hh_r)
            if ry < yc:
                hw = 22.0 + 18.0 * ((yc - ry) / 36.0) ** 2
                f_m[ry, int(mx - hw):int(mx + hw) + 1] = True
                f_lu_ink[ry, int(mx - hw):int(mx + hw) + 1] = 0.55
            else:
                jaw_hw = 2.0 + 38.0 * (min(t / 0.65, 1.0) ** 0.75) if t <= 0.65 else 40.0 * math.sqrt(max(0.0, 1.0 - ((t - 0.65) / 0.35) ** 2))
                ear_b = 10.0 * math.sin(math.pi * (t - 0.30) / 0.26) if 0.30 <= t <= 0.56 else 0.0
                neck_hw = 22.0 if t < 0.28 else 0.0
                hw_out = max(jaw_hw + ear_b, neck_hw)
                f_m[ry, int(mx - hw_out):int(mx + hw_out) + 1] = True
                # Dark neck shadow + crisp ink V-jaw border on f_lu_ink
                f_lu_ink[ry, int(mx - hw_out):int(mx + hw_out) + 1] = 0.55
                j0, j1 = int(round(mx - jaw_hw)), int(round(mx + jaw_hw))
                f_lu_ink[ry, j0:j1 + 1] = 0.85
                if t <= 0.35:
                    for off in (-1, 0, 1):
                        f_lu_ink[ry, np.clip(j0 + off, 0, h_r - 1)] = 0.12
                        f_lu_ink[ry, np.clip(j1 + off, 0, h_r - 1)] = 0.12
        # Add crisp symmetric eyes (5 px tall at t=0.49) + separate eyebrows 8 px above (must NOT inflate eye_h_m!)
        r_eye_t = yc + int(round(0.49 * hh_r))
        for sgn in (-1, 1):
            cx_e = int(round(mx + sgn * 16.0))
            f_lu_ink[r_eye_t - 2:r_eye_t + 3, cx_e - 6:cx_e + 7] = 0.10
            f_lu_ink[r_eye_t + 7:r_eye_t + 9, cx_e - 6:cx_e + 7] = 0.15
        # Add mild clay shading (no interior jawline) to f_lu_clay
        f_lu_clay[f_m] = 0.70
        f_lu_clay[yc + 18:yc + 22, int(mx - 6):int(mx + 6)] = 0.62  # weak nose shadow only
        s_dummy = {"ry_men": yc, "ry_crown": yt, "hh_px": hh_r}
        tf_ink = hfeat.extract_front_head_features(f_m, f_m.astype(np.float64), f_lu_ink, np.zeros(3), 0.22, side_feat=s_dummy)
        tf_clay = hfeat.extract_front_head_features(f_m, f_m.astype(np.float64), f_lu_clay, np.zeros(3), 0.22, side_feat=s_dummy)
        self.assertIsNotNone(tf_ink["ear_info"])
        self.assertIsNotNone(tf_ink["eye_h_m"])
        px = 0.44 / (h_r - 1)
        self.assertAlmostEqual(tf_ink["eye_spacing_m"], 32 * px, delta=px)
        self.assertAlmostEqual(tf_ink["eye_width_m"], 13 * px, delta=px)
        self.assertAlmostEqual(tf_ink["eye_z_m"], r_eye_t * px - 0.22, delta=px)
        self.assertIsNone(tf_clay["eye_h_m"])
        self.assertLess(float(tf_ink["eye_h_m"]), 0.024)  # contiguous half-max excludes eyebrow 8px above!
        # Hermite bridge cleanly strips the 10-px ear bump without narrowing forehead (t=0.72)
        r_mid_ear = yc + int(round(0.43 * hh_r))
        r_fore = yc + int(round(0.72 * hh_r))
        self.assertLess(float(tf_ink["hw_cran"][r_mid_ear]), float(tf_ink["hw_sm"][r_mid_ear]) - 5.0)
        self.assertAlmostEqual(float(tf_ink["hw_cran"][r_fore]), float(tf_ink["hw_sm"][r_fore]), delta=0.5)
        # Inked V-jaw accepted with high confidence; un-inked clay noise cleanly rejected!
        self.assertGreater(tf_ink["front_jaw_conf"], 11.0)
        self.assertTrue(bool(tf_ink["jaw_hw_px"]))
        self.assertEqual(tf_clay["front_jaw_conf"], 0.0)
        self.assertFalse(bool(tf_clay["jaw_hw_px"]))

        # 5. Edge-slice _part_row_extents avoids ring-aliasing on sparse-ring sphere & _clamp_rotation_angle <= 8 deg
        sv_s, st_s, _ = _make_uv_sphere(radius=0.10, rings=8, segs=16, center=(0.0, 0.0, 0.0))
        edges_s = m3d.build_mesh_edges(st_s)
        z2r = lambda z: (z + 0.14) * (159.0 / 0.28)
        _xc, _xhw, yf_s, yb_s = hinit._part_row_extents(sv_s, edges_s, np.ones(len(sv_s), dtype=bool), z2r, 160)
        # Mid-sphere depth stays continuous (~0.18..0.20m) across ALL rows between sparse rings!
        mid_depths = (yb_s - yf_s)[60:100]
        self.assertGreater(float(np.min(mid_depths)), 0.15)
        th40 = math.radians(40.0)
        R40 = np.array([[math.cos(th40), -math.sin(th40), 0.0], [math.sin(th40), math.cos(th40), 0.0], [0.0, 0.0, 1.0]])
        Rc = ear3d._clamp_rotation_angle(R40, 8.0)
        ang_c = math.degrees(math.acos(np.clip(0.5 * (float(np.trace(Rc)) - 1.0), -1.0, 1.0)))
        self.assertLessEqual(ang_c, 8.05)
        self.assertAlmostEqual(float(np.linalg.det(Rc)), 1.0, places=6)

        # 6. Native-ROI rasterizer & measure_head_2d_metrics self-consistency
        m_f, _, _ = hmet.rasterize_ortho_zbuf(sv_s, st_s, "front", np.zeros(3), 0.14, 128)
        m_l, _, _ = hmet.rasterize_ortho_zbuf(sv_s, st_s, "left", np.zeros(3), 0.14, 128)
        col_m = sv_s[:, 2] < -0.07
        met = hmet.measure_head_2d_metrics(
            sv_s, st_s, {"front": m_f, "left": m_l}, np.zeros(3), 0.14,
            collar_ref=sv_s, collar_mask=col_m, v_ref_inv=sv_s,
        )
        self.assertGreater(met["front_roi_iou"], 0.99)
        self.assertEqual(met["collar_seam_max_mm"], 0.0)
        self.assertEqual(met["head_inv_tris"], 0)


if __name__ == "__main__":
    unittest.main()
