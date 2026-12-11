# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Regression & visual-quality invariant tests for Track A (Anime Character & Stylized Hair Polish).

Pins all 12 P0 and high-impact P1 visual quality fixes across:
- Garment anatomy & fit, armhole tailoring, boot toe-box clearance, and strengthened QC
- IEC sRGB-to-linear shader color pipeline, energy-conserving AgX/Standard shading, and Face SDF
- Unmirrored eye catchlights, flush brows/lashes, neck-free FaceSkin VG, 2mm outlines & head-only normals
- Crown-whorl hair coverage, high forehead hairline, 3D dome strand normals, gathered ponytails & ahoge
- Continuous interlocking woven 2/3/4-strand braids, distinct wall profiles, and shadow-masked highlights
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import ast
from collections import deque
import math
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDONS = ROOT / 'scripts' / 'addons_core'
AGENT_DIR = ADDONS / 'angelo_agent'
sys.path.insert(0, str(ADDONS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import (  # noqa: E402
    anime_char_spec,
    hair_sculpt_braid_math,
    hair_sculpt_math,
    hair_sculpt_spec,
)


def _count_mesh_islands(n_verts, faces):
    adj = [set() for _ in range(n_verts)]
    for f in faces:
        nf = len(f)
        for i in range(nf):
            a, b = f[i], f[(i + 1) % nf]
            adj[a].add(b)
            adj[b].add(a)
    seen = [False] * n_verts
    islands = 0
    for i in range(n_verts):
        if seen[i] or not adj[i]:
            continue
        islands += 1
        q = deque([i])
        seen[i] = True
        while q:
            cur = q.popleft()
            for nb in adj[cur]:
                if not seen[nb]:
                    seen[nb] = True
                    q.append(nb)
    return islands


def _parse_module(name):
    src = (AGENT_DIR / name).read_text(encoding='utf-8')
    return src, ast.parse(src, filename=name)


class TestAnimeColorAndSpecPolish(unittest.TestCase):
    """P0-02, P0-03, P1-02: Defaults, IEC sRGB-to-linear conversion & Face SDF landmarks."""

    def test_spec_defaults_subdiv1_and_crisp_sdf_softness(self):
        base_props = anime_char_spec.ANIME_CHARACTER_BASE_SCHEMA['properties']
        self.assertEqual(base_props['subdiv_levels']['default'], 1)
        sdf_props = anime_char_spec.ANIME_FACE_SDF_SHADER_SCHEMA['properties']
        self.assertLessEqual(sdf_props['shadow_softness']['default'], 0.02)

    def test_srgb_to_linear_iec_exact(self):
        # Load pure math helper without requiring bpy runtime.
        src, tree = _parse_module('anime_char_shaders.py')
        ns = {}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in (
                'srgb_to_linear_channel', 'srgb_to_linear_rgba', 'default_anime_shadow_srgb',
            ):
                code = compile(ast.Module(body=[node], type_ignores=[]), 'anime_char_shaders.py', 'exec')
                exec(code, ns)
        fn = ns['srgb_to_linear_channel']
        self.assertAlmostEqual(fn(0.0), 0.0, places=6)
        self.assertAlmostEqual(fn(1.0), 1.0, places=6)
        self.assertAlmostEqual(fn(0.5), 0.21404114, places=5)
        rgba = ns['srgb_to_linear_rgba']([1.0, 0.85, 0.78, 1.0])
        self.assertLess(rgba[1], 0.72)
        self.assertAlmostEqual(rgba[3], 1.0, places=6)
        # Anime peach shadow shifts warmly toward rose/lavender (R > B > G, rich chroma, never muddy gray).
        sh = ns['default_anime_shadow_srgb']([0.99, 0.86, 0.79, 1.0])
        self.assertGreater(sh[0], sh[1])
        self.assertGreater(sh[0], sh[2])
        self.assertGreater(sh[0] - sh[1], 0.10)

    def test_face_sdf_crisp_nose_and_clean_chin(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest(required_skip('numpy not installed in host interpreter'))
        src, tree = _parse_module('anime_char_sdf.py')
        ns = {'math': math, 'np': np}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in (
                '_gaussian_blur_2d', '_smin', '_smoothstep_np', 'generate_face_sdf_pixels',
            ):
                code = compile(ast.Module(body=[node], type_ignores=[]), 'anime_char_sdf.py', 'exec')
                exec(code, ns)
        res = 128
        raw = ns['generate_face_sdf_pixels'](res)
        grid = raw.reshape((res, res, 4))[:, :, 0]
        # Left cheek lit > 0.70, right cheek shadow < 0.30
        self.assertGreater(float(grid[res // 2, res // 4]), 0.70)
        self.assertLess(float(grid[res // 2, (3 * res) // 4]), 0.30)
        # Nose shadow region (just right of center around v=0.61) engages sharply (< 0.24)
        nose_patch = grid[int(res * 0.58):int(res * 0.67), int(res * 0.50):int(res * 0.57)]
        self.assertLess(float(nose_patch.min()), 0.24)
        # No harsh dark round mole on front chin (around v=0.52..0.56, u=0.47..0.53)
        chin_patch = grid[int(res * 0.50):int(res * 0.55), int(res * 0.48):int(res * 0.53)]
        self.assertGreater(float(chin_patch.min()), 0.26)


class TestAnimeAnatomyOutlinesAndHairPolish(unittest.TestCase):
    """P0-01, P0-04..P0-09: Smoothstep, unmirrored eyes, head-only normals, 2mm outlines, crown hair."""

    def test_smoothstep_supports_ascending_and_descending_edges(self):
        src, tree = _parse_module('anime_char_common.py')
        ns = {}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in ('_clamp', '_smoothstep'):
                code = compile(ast.Module(body=[node], type_ignores=[]), 'anime_char_common.py', 'exec')
                exec(code, ns)
        ss = ns['_smoothstep']
        self.assertAlmostEqual(ss(0.0, 1.0, 0.0), 0.0)
        self.assertAlmostEqual(ss(0.0, 1.0, 1.0), 1.0)
        # Descending edges (used by scalp hairline and occiput/glute back_w!) MUST NOT invert!
        self.assertAlmostEqual(ss(0.55, -0.55, 1.0), 0.0)
        self.assertAlmostEqual(ss(0.55, -0.55, -1.0), 1.0)
        self.assertAlmostEqual(ss(0.55, -0.55, 0.0), 0.5)

    def test_body_exports_true_arm_radius_and_shoulder_origin(self):
        src, _ = _parse_module('anime_char_body.py')
        self.assertNotIn("head_h * 0.14", src)
        self.assertIn("'arm_radius': round(arm_r_base, 6)", src)
        self.assertIn("'shoulder_origin_l'", src)
        self.assertIn("'shoulder_origin_r'", src)

    def test_eyes_unmirrored_catchlights_and_flush_projection(self):
        src, _ = _parse_module('anime_char_eyes.py')
        self.assertNotIn("uu = 0.5 + 0.5 * (u / max(iris_rx, 1e-5)) * side", src)
        self.assertIn("def _project_face_with_normal(", src)

    def test_head_excludes_neck_from_face_vg(self):
        src, _ = _parse_module('anime_char_head.py')
        self.assertIn("neck_excl = set(neck_ring) | set(sub_ring)", src)
        self.assertIn("v not in neck_excl", src)

    def test_card_outline_2mm_default_and_head_only_face_normals(self):
        src, _ = _parse_module('anime_card_ops.py')
        self.assertIn("default=0.0020", src)
        self.assertIn("use_even_offset = False", src)
        self.assertIn("thickness_clamp = 0.5", src)
        self.assertIn("resolve_head_ellipsoid(", src)
        helper_src, _ = _parse_module('anime_char_card_helpers.py')
        self.assertIn("def resolve_head_ellipsoid(", helper_src)

    def test_hair_3d_crown_normals_and_whorl_coverage(self):
        hair_src, _ = _parse_module('anime_char_hair.py')
        self.assertIn("max(0.0, pos.z - ref_center.z)", hair_src)
        self.assertIn("build_crown_whorl_cover", hair_src)
        parts_src, _ = _parse_module('anime_char_hair_parts.py')
        self.assertIn("def build_crown_whorl_cover(", parts_src)
        self.assertIn("def _add_gathered_scalp_sweep(", parts_src)

    def test_hair_shader_no_shader_to_rgb_and_shadow_masked_highlights(self):
        src, _ = _parse_module('anime_char_hair_shader.py')
        self.assertNotIn('ShaderNodeShaderToRGB', src)
        self.assertIn('_anisotropic_comb_noise', src)
        # Highlights use light-responsive Toon BSDF (never unshadowed Emission glow!)
        self.assertIn("glossy = tree.nodes.new('ShaderNodeBsdfToon')", src)
        self.assertIsInstance(hair_sculpt_spec.HIGHLIGHT_PRESETS, types.MappingProxyType)
        self.assertIsInstance(hair_sculpt_spec.HAIR_COLOR_PALETTE, types.MappingProxyType)


class TestStylizedHairToolkitGeometryPolish(unittest.TestCase):
    """P0-10, P0-11, P1-03, P1-06: Interlocking braids, distinct profiles, head-only Pose Lock."""

    def test_continuous_interlocking_woven_braids_2_3_4_strands(self):
        spine = [(0.0, 0.0, 1.5 - 0.05 * i) for i in range(11)]
        for strands, prof in ((2, 'FLAT_RIBBON'), (3, 'OVAL'), (4, 'DIAMOND')):
            data = hair_sculpt_math.build_braid_link_data(
                spine, link_count=10, strands=strands, width=0.06, thickness=0.032, profile=prof,
            )
            self.assertEqual(data['strands'], strands)
            # True continuous interwoven strands: exactly `strands` connected mesh islands (zero pasta beans!)
            islands = _count_mesh_islands(len(data['verts']), data['faces'])
            self.assertEqual(islands, strands, f'{strands}-strand braid had {islands} disconnected islands')
            # All quads & continuous V-UVs spanning [0..1]
            self.assertTrue(all(len(f) == 4 for f in data['faces']))
            vs = [uv[1] for fuv in data['face_uvs'] for uv in fuv]
            self.assertAlmostEqual(min(vs), 0.0, places=4)
            self.assertAlmostEqual(max(vs), 1.0, places=4)
            # Strict directed half-edge manifoldness (every undirected edge shared by exactly 2 faces)
            directed = {}
            for f in data['faces']:
                for i in range(4):
                    e = (f[i], f[(i + 1) % 4])
                    directed[e] = directed.get(e, 0) + 1
            self.assertTrue(all(c == 1 for c in directed.values()))
            self.assertTrue(all((b, a) in directed for (a, b) in directed))

    def test_wall_profiles_unmistakably_distinct_and_tip_tapered(self):
        # 2-curve vertical lock strip along -Z
        n_v, n_u = 10, 2
        grid = []
        for iv in range(n_v):
            z = 1.6 - 0.04 * iv
            grid.append((-0.03, -0.12, z))
            grid.append((0.03, -0.12, z))

        mid_thickness = {}
        back_center_y = {}
        for prof in ('DIAMOND', 'CRESCENT', 'OVAL', 'FLAT_RIBBON'):
            out = hair_sculpt_math.extrude_wall_data(
                grid, n_u, n_v, thickness=0.024, profile=prof, tip_taper=0.10, ref_center=(0.0, 0.0, 1.5),
            )
            nu_out = out['n_u']
            n_grid = nu_out * n_v
            mid_v = n_v // 2
            mid_u = nu_out // 2
            front_c = out['verts'][mid_v * nu_out + mid_u]
            back_c = out['verts'][n_grid + mid_v * nu_out + mid_u]
            mid_thickness[prof] = hair_sculpt_math.v_dist(front_c, back_c)
            back_center_y[prof] = back_c[1]
            # Tip width smoothly tapered vs mid-width on narrow 2-curve lock
            tip_w = hair_sculpt_math.v_dist(out['verts'][(n_v - 1) * nu_out], out['verts'][(n_v - 1) * nu_out + nu_out - 1])
            mid_w = hair_sculpt_math.v_dist(out['verts'][mid_v * nu_out], out['verts'][mid_v * nu_out + nu_out - 1])
            self.assertLess(tip_w, mid_w * 0.65, f'{prof} narrow lock failed tip width taper')

        # DIAMOND tallest central ridge > OVAL > FLAT_RIBBON
        self.assertGreater(mid_thickness['DIAMOND'], mid_thickness['OVAL'] * 1.15)
        self.assertGreater(mid_thickness['OVAL'], mid_thickness['FLAT_RIBBON'] * 1.6)
        # CRESCENT scoops concave on back (back center pushed outward toward -Y compared to OVAL back)
        self.assertLess(back_center_y['CRESCENT'], back_center_y['OVAL'])

    def test_pose_lock_filters_fullbody_to_head_bones(self):
        src, _ = _parse_module('hair_pose_lock.py')
        self.assertIn('def _filter_head_projection_tris(', src)
        self.assertIn('bone_filter=None', src)
        self.assertIn('restrict_to_head=True', src)


if __name__ == '__main__':
    unittest.main()
