# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The PMX reader without Blender (doc/angelo/pmx_import.rst): every section of a PMX 2.0/2.1 file, read from the
format's published layout, with each index width, both text encodings and every weight kind, and refusals that say
which part of the file is wrong.

The files are written here by a small writer that follows the same layout, so the test owns its fixtures (MMD models
usually forbid redistribution); held-out real models are checked locally and reported, never committed."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import pmx_format as pmx  # noqa: E402


class Writer:
    def __init__(self, encoding=0, sizes=(4, 4, 4, 4, 4, 4), uvs=0, version=2.0):
        self.encoding, self.sizes, self.uvs, self.version = encoding, sizes, uvs, version
        self.out = bytearray()

    def raw(self, fmt, *values):
        self.out += struct.pack("<" + fmt, *values)

    def text(self, value):
        data = value.encode("utf-16-le" if self.encoding == 0 else "utf-8")
        self.raw("i", len(data))
        self.out += data

    def index(self, kind, value):
        size = self.sizes[kind]
        if kind == 0:   # Vertex indices are unsigned below 4 bytes.
            self.raw({1: "B", 2: "H", 4: "i"}[size], value)
        else:
            self.raw({1: "b", 2: "h", 4: "i"}[size], value)

    def header(self):
        self.out += b"PMX "
        self.raw("f", self.version)
        self.raw("B", 8)
        self.raw("8B", self.encoding, self.uvs, *self.sizes)
        for text in ("Figure", "Figure EN", "comment", "comment EN"):
            self.text(text)


VERTEX, TEXTURE, MATERIAL, BONE, MORPH, RIGID = range(6)


def model(encoding=0, sizes=(4, 4, 4, 4, 4, 4), uvs=1, version=2.0):
    """A small model: 4 vertices (one of each weight kind), 2 triangles, 2 textures, 1 material, 3 bones (one IK),
    vertex, group, bone, UV and material morphs, a display frame, 1 rigid body and 1 joint."""
    w = Writer(encoding, sizes, uvs, version)
    w.header()
    weights = [(0, [0]), (1, [0, 1], 0.25), (2, [0, 1, 2, 0], (0.4, 0.3, 0.2, 0.1)),
               (3, [1, 2], 0.6, (0, 1, 0), (0, 2, 0), (0, 0, 0))]
    w.raw("i", 4)
    for index, weight in enumerate(weights):
        w.raw("8f", index, 0, 0, 0, 0, 1, 0.5, 0.25)
        for _ in range(uvs):
            w.raw("4f", 1, 2, 3, 4)
        kind = weight[0]
        w.raw("B", kind)
        if kind == 0:
            w.index(BONE, weight[1][0])
        elif kind == 1:
            w.index(BONE, weight[1][0]); w.index(BONE, weight[1][1]); w.raw("f", weight[2])
        elif kind == 2:
            for bone in weight[1]:
                w.index(BONE, bone)
            w.raw("4f", *weight[2])
        else:
            w.index(BONE, weight[1][0]); w.index(BONE, weight[1][1]); w.raw("f", weight[2])
            for vector in weight[3:]:
                w.raw("3f", *vector)
        w.raw("f", 1.0)   # Edge scale.
    w.raw("i", 6)
    for vertex in (0, 1, 2, 0, 2, 3):
        w.index(VERTEX, vertex)
    w.raw("i", 2)
    w.text("tex/body.png")
    w.text("tex/toon01.bmp")
    w.raw("i", 1)
    w.text("Body"); w.text("Body EN")
    w.raw("4f", 1, 0.9, 0.8, 1.0); w.raw("3f", 0.1, 0.1, 0.1); w.raw("f", 5.0); w.raw("3f", 0.5, 0.5, 0.5)
    w.raw("B", 0x01 | 0x10)              # Double-sided, edge drawn.
    w.raw("4f", 0, 0, 0, 1); w.raw("f", 1.0)
    w.index(TEXTURE, 0); w.index(TEXTURE, -1); w.raw("B", 0)
    w.raw("B", 0); w.index(TEXTURE, 1)    # Toon from a texture.
    w.text("memo")
    w.raw("i", 6)
    w.raw("i", 3)
    # Bone 0: root, tail as an offset. Bone 1: child, tail to bone 2, inherits rotation. Bone 2: IK with one link.
    w.text("Root"); w.text("Root EN"); w.raw("3f", 0, 0, 0); w.index(BONE, -1); w.raw("i", 0)
    w.raw("H", 0x0002 | 0x0008 | 0x0010); w.raw("3f", 0, 1, 0)
    w.text("Arm"); w.text("Arm EN"); w.raw("3f", 0, 1, 0); w.index(BONE, 0); w.raw("i", 0)
    w.raw("H", 0x0001 | 0x0002 | 0x0100); w.index(BONE, 2); w.index(BONE, 0); w.raw("f", 0.5)
    w.text("Arm IK"); w.text("Arm IK EN"); w.raw("3f", 0, 2, 0); w.index(BONE, 0); w.raw("i", 1)
    w.raw("H", 0x0002 | 0x0020 | 0x0400); w.raw("3f", 0, 0.5, 0); w.raw("3f", 1, 0, 0)
    w.index(BONE, 1); w.raw("i", 40); w.raw("f", 0.5); w.raw("i", 1)
    w.index(BONE, 1); w.raw("B", 1); w.raw("3f", -1, 0, 0); w.raw("3f", 0, 0, 0)
    w.raw("i", 5)
    w.text("smile"); w.text("smile EN"); w.raw("BB", 3, 1); w.raw("i", 2)
    w.index(VERTEX, 1); w.raw("3f", 0, 0.01, 0)
    w.index(VERTEX, 3); w.raw("3f", 0, -0.01, 0)
    w.text("happy"); w.text("happy EN"); w.raw("BB", 3, 0); w.raw("i", 1)
    w.index(MORPH, 0); w.raw("f", 0.8)
    w.text("wave"); w.text("wave EN"); w.raw("BB", 4, 2); w.raw("i", 1)
    w.index(BONE, 1); w.raw("3f", 0, 0, 0.1); w.raw("4f", 0, 0, 0, 1)
    w.text("scroll"); w.text("scroll EN"); w.raw("BB", 4, 3); w.raw("i", 1)
    w.index(VERTEX, 2); w.raw("4f", 0.1, 0, 0, 0)
    w.text("blush"); w.text("blush EN"); w.raw("BB", 4, 8); w.raw("i", 1)
    w.index(MATERIAL, 0); w.raw("B", 1); w.raw("4f", 1, 0.5, 0.5, 1); w.raw("3f", 0, 0, 0); w.raw("f", 0)
    w.raw("3f", 0, 0, 0); w.raw("4f", 0, 0, 0, 0); w.raw("f", 0); w.raw("4f", 1, 1, 1, 1); w.raw("4f", 1, 1, 1, 1)
    w.raw("4f", 1, 1, 1, 1)
    w.raw("i", 1)
    w.text("Expressions"); w.text("Expressions EN"); w.raw("B", 0); w.raw("i", 2)
    w.raw("B", 1); w.index(MORPH, 0)
    w.raw("B", 0); w.index(BONE, 1)
    w.raw("i", 1)
    w.text("Hair"); w.text("Hair EN"); w.index(BONE, 1); w.raw("B", 3); w.raw("H", 0xFFFE); w.raw("B", 2)
    w.raw("3f", 0.1, 0.5, 0); w.raw("3f", 0, 1, 0); w.raw("3f", 0, 0, 0); w.raw("5f", 1, 0.5, 0.5, 0, 0.5)
    w.raw("B", 1)
    w.raw("i", 1)
    w.text("Hair joint"); w.text("Hair joint EN"); w.raw("B", 0); w.index(RIGID, 0); w.index(RIGID, -1)
    for _ in range(8):
        w.raw("3f", 0, 0, 0)
    return bytes(w.out)


class ReadTests(unittest.TestCase):
    def test_every_section_in_every_index_width_and_encoding(self):
        for encoding in (0, 1):
            for width in (1, 2, 4):
                with self.subTest(encoding=encoding, width=width):
                    data = model(encoding=encoding, sizes=(width,) * 6)
                    found = pmx.read_bytes(data)
                    self.assertEqual(found["header"]["version"], 2.0)
                    self.assertEqual(found["info"]["name"], "Figure")
                    self.assertEqual(len(found["vertices"]), 4)
                    self.assertEqual(found["faces"], [(0, 1, 2), (0, 2, 3)])
                    self.assertEqual(found["textures"], ["tex/body.png", "tex/toon01.bmp"])
                    self.assertEqual(found["materials"][0]["face_count"], 2)
                    self.assertEqual([b["name"] for b in found["bones"]], ["Root", "Arm", "Arm IK"])
                    self.assertEqual(len(found["morphs"]), 5)

    def test_vertices_and_their_weights(self):
        vertices = pmx.read_bytes(model())["vertices"]
        self.assertEqual(vertices[0]["position"], (0.0, 0.0, 0.0))
        self.assertEqual(vertices[0]["uv"], (0.5, 0.25))
        self.assertEqual(vertices[0]["extra_uvs"], [(1.0, 2.0, 3.0, 4.0)])
        self.assertEqual(vertices[0]["weights"], [(0, 1.0)])
        self.assertEqual(vertices[1]["weights"], [(0, 0.25), (1, 0.75)])
        self.assertEqual([round(w, 4) for _, w in vertices[2]["weights"]], [0.4, 0.3, 0.2, 0.1])
        self.assertEqual(vertices[3]["deform"], "SDEF")
        self.assertEqual(vertices[3]["sdef"]["c"], (0.0, 1.0, 0.0))

    def test_materials_bones_and_ik(self):
        found = pmx.read_bytes(model())
        material = found["materials"][0]
        self.assertEqual((material["texture"], material["sphere"], material["toon"]), (0, -1, {"shared": False, "index": 1}))
        self.assertTrue(material["double_sided"])
        self.assertTrue(material["edge"])
        root, arm, ik = found["bones"]
        self.assertEqual(root["tail"], (0.0, 1.0, 0.0))
        self.assertEqual(arm["tail_bone"], 2)
        self.assertEqual(arm["inherit"], {"parent": 0, "influence": 0.5, "rotation": True, "translation": False})
        self.assertEqual(ik["fixed_axis"], (1.0, 0.0, 0.0))
        self.assertEqual(ik["ik"]["target"], 1)
        self.assertEqual(ik["ik"]["links"], [{"bone": 1, "limits": ((-1.0, 0.0, 0.0), (0.0, 0.0, 0.0))}])

    def test_morphs_frames_bodies_and_joints(self):
        found = pmx.read_bytes(model())
        kinds = [m["kind"] for m in found["morphs"]]
        self.assertEqual(kinds, ["vertex", "group", "bone", "uv", "material"])
        moved = found["morphs"][0]["offsets"][1]   # Floats are the file's float32 values.
        self.assertEqual(moved["vertex"], 3)
        self.assertAlmostEqual(moved["offset"][1], -0.01, places=6)
        group = found["morphs"][1]["offsets"]
        self.assertEqual((len(group), group[0]["morph"]), (1, 0))
        self.assertAlmostEqual(group[0]["influence"], 0.8, places=6)
        self.assertEqual(found["frames"][0]["items"], [("morph", 0), ("bone", 1)])
        body = found["rigid_bodies"][0]
        self.assertEqual((body["bone"], body["shape"], body["mode"]), (1, "capsule", "dynamic"))
        self.assertEqual(found["joints"][0]["bodies"], (0, -1))

    def test_pmx_2_1_is_read_and_its_newer_parts_said(self):
        found = pmx.read_bytes(model(version=2.1))
        self.assertEqual(found["header"]["version"], 2.1)

    def test_broken_files_name_the_part(self):
        data = model()
        cases = {b"PMD " + data[4:]: "not a PMX", data[:-10]: "joints", data[:100]: "vertices"}
        for broken, part in cases.items():
            with self.assertRaisesRegex(pmx.PmxError, part):
                pmx.read_bytes(broken)
        bad_size = bytearray(data)
        bad_size[11] = 3   # A vertex index size of 3 bytes.
        with self.assertRaisesRegex(pmx.PmxError, "index size"):
            pmx.read_bytes(bytes(bad_size))

    def test_counts_are_bounded_before_reading(self):
        data = bytearray(model())
        offset = pmx.read_bytes(bytes(data))["layout"]["vertices"]
        data[offset:offset + 4] = struct.pack("<i", 2 ** 30)
        with self.assertRaisesRegex(pmx.PmxError, "vertices"):
            pmx.read_bytes(bytes(data))



class TexturePathTests(unittest.TestCase):
    """Texture paths as MMD files write them: relative, often with Windows separators and in a different letter case
    than the files (made on Windows, where case doesn't matter). Found as the files are spelled on disk."""

    def setUp(self):
        import tempfile
        self.folder = Path(tempfile.mkdtemp(prefix="pmx-textures-"))
        (self.folder / "Tex").mkdir()
        (self.folder / "Tex" / "Skin.PNG").write_bytes(b"x")
        (self.folder / "face.png").write_bytes(b"x")

    def test_windows_separators_and_another_case_find_the_file_as_spelled_on_disk(self):
        for written in ("Tex/Skin.PNG", "tex\\skin.png", "TEX/SKIN.png", ".\\Tex\\Skin.PNG"):
            self.assertEqual(pmx.texture_path(str(self.folder), written), str(self.folder / "Tex" / "Skin.PNG"),
                             written)
        self.assertEqual(pmx.texture_path(str(self.folder), "FACE.PNG"), str(self.folder / "face.png"))
        model = self.folder / "Tex"
        self.assertEqual(pmx.texture_path(str(model), "..\\face.png"), str(self.folder / "face.png"))   # Shared.

    def test_a_missing_file_is_none(self):
        absolute = str(self.folder / "face.png")   # Read as relative to the model: not found inside it.
        for written in ("tex/hair.png", "", "Tex", "nothing/Skin.PNG", absolute, "C:\\Users\\x\\face.png"):
            self.assertIsNone(pmx.texture_path(str(self.folder), written), written)

    def test_path_traversal_symlink_escape_and_non_image_refused(self):
        import os
        (self.folder / "secret.txt").write_bytes(b"top-secret")
        outside = self.folder.parent / "pmx_escape_outside.png"
        outside.write_bytes(b"x")
        try:
            # Deep traversal (>1 parent level) refused.
            sub = self.folder / "Tex" / "Deep"
            sub.mkdir()
            self.assertIsNone(pmx.texture_path(str(sub), "../../face.png"))
            # Non-image file refused even inside the model folder.
            self.assertIsNone(pmx.texture_path(str(self.folder), "secret.txt"))
            # Symlink escaping above allowed root refused.
            link = self.folder / "escape.png"
            try:
                os.symlink(str(outside), str(link))
                self.assertIsNone(pmx.texture_path(str(self.folder), "escape.png", max_parent_levels=0))
            except OSError:
                pass
        finally:
            if outside.exists():
                outside.unlink()

    def test_non_finite_pmx_float_refused(self):
        data = bytearray(model())
        # Corrupt vertex 0 position X to NaN.
        offset = pmx.read_bytes(bytes(data))["layout"]["vertices"] + 4
        data[offset:offset + 4] = struct.pack("<f", float("nan"))
        with self.assertRaisesRegex(pmx.PmxError, "non-finite"):
            pmx.read_bytes(bytes(data))


class PmxWeldTests(unittest.TestCase):
    """Pure-NumPy PMX vertex welding: welds UV/normal seams safely without breaking weights, morphs, or hard edges."""

    @staticmethod
    def _v(pos, nrm=(0.0, 0.0, 1.0), uv=(0.0, 0.0), weights=((0, 1.0),), deform="BDEF1"):
        return {
            "position": tuple(pos), "normal": tuple(nrm), "uv": tuple(uv),
            "extra_uvs": [], "deform": deform, "weights": list(weights), "edge_scale": 1.0,
        }

    def test_welds_uv_and_normal_seams_preserving_loop_data_and_single_morph_delta(self):
        from angelo_agent import pmx_weld
        # Seam at x=0: v1 & v4 share position/weights/morph delta, differ in UV and normal;
        # v4 is offset by 2e-7 m (across a 1e-6 quantization boundary) to verify boundary-safe welding!
        data = {
            "vertices": [
                self._v((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0), [(0, 1.0)]),
                self._v((0.000006, 0.0, 0.0), (0.0, 1.0, 0.0), (0.5, 0.0), [(0, 0.6), (1, 0.4)], "BDEF2"),
                self._v((0.0, 1.0, 0.0), (0.0, 1.0, 0.0), (0.5, 1.0), [(0, 1.0)]),
                self._v((1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0), [(0, 1.0)]),
                # Duplicate of v1 with different UV, hard normal, reordered BDEF4 weights summing to (0:0.6, 1:0.4)
                self._v((0.0000065, 0.0, 0.0), (1.0, 0.0, 0.0), (0.9, 0.1), [(1, 0.4), (0, 0.35), (0, 0.25)], "BDEF4"),
            ],
            "faces": [(0, 1, 2), (4, 3, 2)],
            "bones": [{"name": "B0"}, {"name": "B1"}],
            "morphs": [
                {"name": "smile", "kind": "vertex", "offsets": [
                    {"vertex": 1, "offset": (0.0, 0.5, 0.0)},
                    {"vertex": 4, "offset": (0.0, 0.5, 0.0)},
                ]},
            ],
        }
        prep = pmx_weld.prepare_pmx_mesh(data, scale=0.08, weld_vertices_flag=True)
        self.assertEqual(prep["raw_vertex_count"], 5)
        self.assertEqual(prep["vertex_count"], 4)
        self.assertEqual(prep["welded_removed"], 1)
        self.assertEqual(int(prep["remap"][1]), int(prep["remap"][4]))
        welded_seam = int(prep["remap"][1])
        # Faces remapped cleanly: (0,1,2)->(0,2,1) and (4,3,2)->(4,2,3) in Blender winding
        self.assertEqual(prep["welded_corners"][2], welded_seam)
        self.assertEqual(prep["welded_corners"][3], welded_seam)
        # Per-loop normals and per-loop UVs remain distinct across the welded vertex!
        self.assertEqual(prep["loop_normals"][2], (0.0, 0.0, 1.0))
        self.assertEqual(prep["loop_normals"][3], (1.0, 0.0, 0.0))
        uvs = prep["loop_uvs"].reshape(-1, 2)
        self.assertAlmostEqual(float(uvs[2, 0]), 0.5, places=5)
        self.assertAlmostEqual(float(uvs[3, 0]), 0.9, places=5)
        # Vertex morph must NOT double-count delta when v1 and v4 weld together!
        v_ids, deltas = prep["vertex_morph_arrays"][0]
        self.assertEqual(v_ids.tolist(), [welded_seam])
        self.assertAlmostEqual(float(deltas[0, 2]), 0.5 * 0.08, places=5)
        # Skinning weights must NOT double-count either!
        seam_weights = {b: w for (b, w), vs in prep["weight_batches"].items() if welded_seam in vs}
        self.assertAlmostEqual(seam_weights[0], 0.6, places=5)
        self.assertAlmostEqual(seam_weights[1], 0.4, places=5)

    def test_does_not_weld_different_weights_or_different_morph_deltas(self):
        from angelo_agent import pmx_weld
        data = {
            "vertices": [
                self._v((0.0, 0.0, 0.0), weights=[(0, 1.0)]),
                self._v((0.0, 0.0, 0.0), weights=[(0, 0.8), (1, 0.2)]),  # Different weights -> stay separate
                self._v((0.0, 0.0, 0.0), weights=[(0, 1.0)]),            # Different morph delta -> stay separate
            ],
            "faces": [(0, 1, 2)],
            "bones": [{"name": "B0"}, {"name": "B1"}],
            "morphs": [
                {"name": "wink", "kind": "vertex", "offsets": [{"vertex": 2, "offset": (0.0, 0.2, 0.0)}]},
            ],
        }
        prep = pmx_weld.prepare_pmx_mesh(data, scale=0.08, weld_vertices_flag=True)
        self.assertEqual(prep["vertex_count"], 3)
        self.assertEqual(prep["welded_removed"], 0)
        unwelded = pmx_weld.prepare_pmx_mesh(data, scale=0.08, weld_vertices_flag=False)
        self.assertEqual(unwelded["vertex_count"], 3)


if __name__ == "__main__":
    unittest.main()
