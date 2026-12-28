# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit & benchmark tests for MARS-14 (INVERSE-APVM) and MARS-12 (SPECULATIVE-3D)."""

import http.server
import json
import math
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

from angelo_agent import (
    apvm_lite,
    headless_fast_path,
    mars_inverse_apvm,
    mars_speculative_draft,
    tool_specs,
)


def _rot_xyz(pt, rot):
    x, y, z = pt
    rx, ry, rz = rot
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    y1, z1 = cx * y - sx * z, sx * y + cx * z
    x2, z2 = cy * x + sy * z1, -sy * x + cy * z1
    return (cz * x2 - sz * y1, sz * x2 + cz * y1, z2)


def _xform(verts, at=(0.0, 0.0, 0.0), rot=(0.0, 0.0, 0.0)):
    tx, ty, tz = at
    out = []
    for v in verts:
        rx, ry, rz = _rot_xyz(v, rot)
        out.append((rx + tx, ry + ty, rz + tz))
    return out


def _make_box_mesh(sx, sy, sz, *, at=(0.0, 0.0, 0.0), rot=(0.0, 0.0, 0.0)):
    """Flat-shaded 24-vertex box (4 unshared verts per face, 12 tris) to exercise welding too."""
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    quads = [
        ((-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz)),
        ((-hx, -hy, hz), (-hx, hy, hz), (hx, hy, hz), (hx, -hy, hz)),
        ((-hx, -hy, -hz), (-hx, -hy, hz), (hx, -hy, hz), (hx, -hy, -hz)),
        ((-hx, hy, -hz), (hx, hy, -hz), (hx, hy, hz), (-hx, hy, hz)),
        ((-hx, -hy, -hz), (-hx, hy, -hz), (-hx, hy, hz), (-hx, -hy, hz)),
        ((hx, -hy, -hz), (hx, -hy, hz), (hx, hy, hz), (hx, hy, -hz)),
    ]
    verts, faces = [], []
    for q in quads:
        b = len(verts)
        verts.extend(q)
        faces.extend(((b, b + 1, b + 2), (b, b + 2, b + 3)))
    return _xform(verts, at=at, rot=rot), faces


def _make_sphere_mesh(r, *, at=(0.0, 0.0, 0.0), segs=32, rings=16):
    verts, faces = [(0.0, 0.0, r)], []
    for ri in range(1, rings):
        phi = math.pi * ri / rings
        sp, cp = math.sin(phi), math.cos(phi)
        for si in range(segs):
            th = math.tau * si / segs
            verts.append((r * sp * math.cos(th), r * sp * math.sin(th), r * cp))
    bot = len(verts)
    verts.append((0.0, 0.0, -r))
    for si in range(segs):
        sn = (si + 1) % segs
        faces.append((0, 1 + si, 1 + sn))
    for ri in range(rings - 2):
        r0, r1 = 1 + ri * segs, 1 + (ri + 1) * segs
        for si in range(segs):
            sn = (si + 1) % segs
            faces.extend(((r0 + si, r1 + si, r1 + sn), (r0 + si, r1 + sn, r0 + sn)))
    last = 1 + (rings - 2) * segs
    for si in range(segs):
        sn = (si + 1) % segs
        faces.append((last + si, bot, last + sn))
    return _xform(verts, at=at), faces


def _make_cyl_mesh(r, h, *, at=(0.0, 0.0, 0.0), rot=(0.0, 0.0, 0.0), segs=32, cap_ends=True):
    hh, verts, faces = h * 0.5, [], []
    for si in range(segs):
        th = math.tau * si / segs
        verts.append((r * math.cos(th), r * math.sin(th), -hh))
    for si in range(segs):
        th = math.tau * si / segs
        verts.append((r * math.cos(th), r * math.sin(th), hh))
    for si in range(segs):
        sn = (si + 1) % segs
        faces.extend(((si, sn, segs + sn), (si, segs + sn, segs + si)))
    if cap_ends:
        bc, tc = len(verts), len(verts) + 1
        verts.extend(((0.0, 0.0, -hh), (0.0, 0.0, hh)))
        for si in range(segs):
            sn = (si + 1) % segs
            faces.extend(((bc, sn, si), (tc, segs + si, segs + sn)))
    return _xform(verts, at=at, rot=rot), faces


def _make_cone_mesh(r1, r2, h, *, at=(0.0, 0.0, 0.0), rot=(0.0, 0.0, 0.0), segs=32, cap_ends=True):
    hh, verts, faces = h * 0.5, [], []
    for si in range(segs):
        th = math.tau * si / segs
        verts.append((r1 * math.cos(th), r1 * math.sin(th), -hh))
    if r2 > 1e-6:
        for si in range(segs):
            th = math.tau * si / segs
            verts.append((r2 * math.cos(th), r2 * math.sin(th), hh))
        for si in range(segs):
            sn = (si + 1) % segs
            faces.extend(((si, sn, segs + sn), (si, segs + sn, segs + si)))
        if cap_ends:
            bc, tc = len(verts), len(verts) + 1
            verts.extend(((0.0, 0.0, -hh), (0.0, 0.0, hh)))
            for si in range(segs):
                sn = (si + 1) % segs
                faces.extend(((bc, sn, si), (tc, segs + si, segs + sn)))
    else:
        apex = len(verts)
        verts.append((0.0, 0.0, hh))
        for si in range(segs):
            sn = (si + 1) % segs
            faces.append((si, sn, apex))
        if cap_ends:
            bc = len(verts)
            verts.append((0.0, 0.0, -hh))
            for si in range(segs):
                sn = (si + 1) % segs
                faces.append((bc, sn, si))
    return _xform(verts, at=at, rot=rot), faces


def _make_torus_mesh(major, minor, *, at=(0.0, 0.0, 0.0), rot=(0.0, 0.0, 0.0), major_segs=40, minor_segs=16):
    verts, faces = [], []
    for i in range(major_segs):
        u = math.tau * i / major_segs
        cu, su = math.cos(u), math.sin(u)
        for j in range(minor_segs):
            v = math.tau * j / minor_segs
            rr = major + minor * math.cos(v)
            verts.append((rr * cu, rr * su, minor * math.sin(v)))
    for i in range(major_segs):
        inxt = (i + 1) % major_segs
        for j in range(minor_segs):
            jnxt = (j + 1) % minor_segs
            a, b = i * minor_segs + j, inxt * minor_segs + j
            c, d = inxt * minor_segs + jnxt, i * minor_segs + jnxt
            faces.extend(((a, b, c), (a, c, d)))
    return _xform(verts, at=at, rot=rot), faces


def _pack_glb(items):
    """Build a valid glTF 2.0 binary ``.glb`` from item dicts (name, verts, faces, material?, node_xform?)."""
    bin_buf = bytearray()
    buffer_views, accessors, meshes, nodes, materials, mat_map = [], [], [], [], [], {}

    def _pad4(buf, pad_byte=b"\x00"):
        while len(buf) % 4:
            buf.extend(pad_byte)

    for idx, item in enumerate(items):
        verts, faces = item["verts"], item["faces"]
        _pad4(bin_buf)
        v_off = len(bin_buf)
        for x, y, z in verts:
            bin_buf.extend(struct.pack("<fff", float(x), float(y), float(z)))
        v_len = len(bin_buf) - v_off
        v_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": v_off, "byteLength": v_len, "target": 34962})
        v_acc = len(accessors)
        accessors.append({
            "bufferView": v_bv, "componentType": 5126, "count": len(verts), "type": "VEC3",
            "min": [min(v[a] for v in verts) for a in range(3)],
            "max": [max(v[a] for v in verts) for a in range(3)],
        })

        flat_idx = [i for f in faces for i in f]
        use_u32 = max(flat_idx, default=0) > 65535
        _pad4(bin_buf)
        i_off = len(bin_buf)
        ifmt = "<I" if use_u32 else "<H"
        for vi in flat_idx:
            bin_buf.extend(struct.pack(ifmt, int(vi)))
        i_len = len(bin_buf) - i_off
        i_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": i_off, "byteLength": i_len, "target": 34963})
        i_acc = len(accessors)
        accessors.append({"bufferView": i_bv, "componentType": 5125 if use_u32 else 5123,
                          "count": len(flat_idx), "type": "SCALAR"})

        prim = {"attributes": {"POSITION": v_acc}, "indices": i_acc, "mode": 4}
        mat = item.get("material")
        if isinstance(mat, dict):
            mk = json.dumps(mat, sort_keys=True)
            if mk not in mat_map:
                mat_map[mk] = len(materials)
                materials.append({
                    "name": mat.get("name", f"Mat_{len(materials)}"),
                    "pbrMetallicRoughness": {
                        "baseColorFactor": list(mat.get("color", (0.8, 0.8, 0.8, 1.0))),
                        "metallicFactor": float(mat.get("metal", 0.0)),
                        "roughnessFactor": float(mat.get("rough", 0.5)),
                    },
                })
            prim["material"] = mat_map[mk]

        meshes.append({"name": item["name"], "primitives": [prim]})
        nd = {"name": item["name"], "mesh": idx}
        if isinstance(item.get("node_xform"), dict):
            nd.update(item["node_xform"])
        nodes.append(nd)

    _pad4(bin_buf)
    gltf = {
        "asset": {"version": "2.0", "generator": "angelo-mars-test"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_buf)}],
    }
    if materials:
        gltf["materials"] = materials
    json_bytes = bytearray(json.dumps(gltf, separators=(",", ":")).encode("utf-8"))
    _pad4(json_bytes, b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    c0 = struct.pack("<II", len(json_bytes), 0x4E4F534A) + bytes(json_bytes)
    c1 = struct.pack("<II", len(bin_buf), 0x004E4942) + bytes(bin_buf)
    return header + c0 + c1


def _validate_apvm(script):
    prog = apvm_lite.compile_script_to_program(script)
    clean, _ = headless_fast_path.extract_host_post_actions(prog)
    if "programs" in clean:
        for chunk in clean["programs"]:
            tool_specs.validate_call("angelo_scene_program", {"mode": clean.get("mode", "APPLY"), "operations": chunk["operations"]})
    else:
        tool_specs.validate_call("angelo_scene_program", clean)
    return prog


class TestMars14InverseApvm(unittest.TestCase):
    """End-to-end geometric reverse-compilation tests for MARS-14 INVERSE-APVM."""

    def test_glb_all_primitives_and_pillar_row_accuracy_compile_validate_compression(self):
        stone = {"name": "WeatheredStone", "color": [0.62, 0.58, 0.52, 1.0], "rough": 0.78, "metal": 0.0}
        brass = {"name": "PolishedBrass", "color": [0.88, 0.72, 0.34, 1.0], "rough": 0.22, "metal": 0.92}
        clay = {"name": "Terracotta", "color": [0.76, 0.38, 0.24, 1.0], "rough": 0.65, "metal": 0.0}

        items = [
            {"name": "CrateBox", "material": clay, **dict(zip(("verts", "faces"),
             _make_box_mesh(2.4, 1.2, 0.8, at=(-4.0, 2.0, 0.4), rot=(0.0, 0.0, math.radians(35.0)))))},
            {"name": "HeroSphere", "material": brass, **dict(zip(("verts", "faces"),
             _make_sphere_mesh(0.75, at=(0.0, 3.0, 0.75), segs=32, rings=16)))},
            {"name": "TiltedDrum", "material": brass, **dict(zip(("verts", "faces"),
             _make_cyl_mesh(0.45, 2.2, at=(4.0, 2.0, 1.1), rot=(0.3, -0.2, 0.0), segs=32)))},
            {"name": "SpireCone", "material": clay, **dict(zip(("verts", "faces"),
             _make_cone_mesh(0.65, 0.0, 1.9, at=(-3.0, -3.0, 0.95), segs=32)))},
            {"name": "PortalRing", "material": brass, **dict(zip(("verts", "faces"),
             _make_torus_mesh(1.1, 0.28, at=(3.0, -3.0, 1.0), rot=(0.4, 0.0, 0.0), major_segs=40, minor_segs=16)))},
        ]
        # Repeated row of 6 identical stone pillars along X.
        for i in range(6):
            v, f = _make_cyl_mesh(0.30, 3.0, at=(-5.0 + i * 2.0, -6.0, 1.5), segs=32)
            items.append({"name": f"Pillar_{i}", "verts": v, "faces": f, "material": stone})

        glb_bytes = _pack_glb(items)
        with tempfile.TemporaryDirectory() as td:
            glb_path = Path(td) / "scene.glb"
            glb_path.write_bytes(glb_bytes)
            res = mars_inverse_apvm.decompile_glb_to_apvm(glb_path)

        by_name = {p["name"]: p for p in res["parts"]}
        self.assertEqual(res["part_count"], 11)

        # 1) Box dimension accuracy (< 2% error; sorted dims since OBB axes can permute order)
        box_fit = by_name["CrateBox"]
        self.assertEqual(box_fit["primitive"], "box")
        for got, exp in zip(sorted(box_fit["params"]["size"]), sorted((2.4, 1.2, 0.8))):
            self.assertLess(abs(got - exp) / exp, 0.02)
        for got, exp in zip(box_fit["at"], (-4.0, 2.0, 0.4)):
            self.assertLess(abs(got - exp), 0.02)

        # 2) Sphere accuracy (< 2% error)
        sph_fit = by_name["HeroSphere"]
        self.assertEqual(sph_fit["primitive"], "sphere")
        self.assertLess(abs(sph_fit["params"]["r"] - 0.75) / 0.75, 0.02)
        for got, exp in zip(sph_fit["at"], (0.0, 3.0, 0.75)):
            self.assertLess(abs(got - exp), 0.02)

        # 3) Tilted Cylinder accuracy (< 2% error)
        cyl_fit = by_name["TiltedDrum"]
        self.assertEqual(cyl_fit["primitive"], "cyl")
        self.assertLess(abs(cyl_fit["params"]["r"] - 0.45) / 0.45, 0.02)
        self.assertLess(abs(cyl_fit["params"]["h"] - 2.2) / 2.2, 0.02)
        for got, exp in zip(cyl_fit["at"], (4.0, 2.0, 1.1)):
            self.assertLess(abs(got - exp), 0.02)

        # 4) Cone accuracy (< 2% error)
        cone_fit = by_name["SpireCone"]
        self.assertEqual(cone_fit["primitive"], "cone")
        self.assertLess(abs(cone_fit["params"]["r1"] - 0.65) / 0.65, 0.02)
        self.assertLess(cone_fit["params"]["r2"], 0.02)
        self.assertLess(abs(cone_fit["params"]["h"] - 1.9) / 1.9, 0.02)

        # 5) Torus accuracy (< 2% error)
        tor_fit = by_name["PortalRing"]
        self.assertEqual(tor_fit["primitive"], "torus")
        self.assertLess(abs(tor_fit["params"]["major"] - 1.1) / 1.1, 0.02)
        self.assertLess(abs(tor_fit["params"]["minor"] - 0.28) / 0.28, 0.02)

        # 6) Repeated pillar row deduplicated into for-loop + .duplicate()!
        self.assertEqual(res["fit_types"]["cyl"], 7)  # 1 TiltedDrum + 6 Pillars
        self.assertEqual(res["repeated_groups"], 1)
        self.assertEqual(res["instanced_parts"], 5)
        script = res["script"]
        self.assertIn("for i in range(1, 6):", script)
        self.assertIn(".duplicate(", script)
        self.assertIn('mat("WeatheredStone"', script)
        self.assertIn('mat("PolishedBrass"', script)

        # 7) Round-trip guarantee: compiles via apvm_lite AND passes tool_specs.validate_call!
        prog = _validate_apvm(script)
        self.assertGreaterEqual(len(prog["operations"]), 11)

        # 8) Compression ratio >= 10x smaller than input GLB bytes!
        self.assertGreaterEqual(res["compression_ratio_x"], 10.0)
        self.assertLessEqual(res["script_bytes"] * 10, res["input_bytes"])

    def test_connected_component_split_and_flat_cube_welding(self):
        v1, f1 = _make_box_mesh(1.5, 1.5, 1.5, at=(-3.0, 0.0, 0.75), rot=(0.25, 0.4, -0.3))
        v2, f2 = _make_sphere_mesh(0.6, at=(3.0, 0.0, 0.6), segs=24, rings=12)
        off = len(v1)
        combined = {
            "name": "CombinedAsset",
            "verts": v1 + v2,
            "faces": f1 + [(a + off, b + off, c + off) for a, b, c in f2],
        }
        res = mars_inverse_apvm.decompile_meshes_to_apvm([combined])
        self.assertEqual(res["part_count"], 2)
        self.assertEqual(res["fit_types"], {"box": 1, "sphere": 1})
        box_p = next(p for p in res["parts"] if p["primitive"] == "box")
        for dim in box_p["params"]["size"]:
            self.assertLess(abs(dim - 1.5) / 1.5, 0.02)
        _validate_apvm(res["script"])

    def test_frustum_cone_and_inverted_cone_and_mesh_fallback(self):
        v_fr, f_fr = _make_cone_mesh(0.8, 0.3, 2.0, at=(0.0, 0.0, 1.0), segs=32)
        v_inv, f_inv = _make_cone_mesh(0.5, 0.0, 1.4, at=(3.0, 0.0, 0.7), rot=(math.pi, 0.0, 0.0), segs=32)
        # Non-primitive twisted lumpy mesh -> must fall back to compact mesh().
        v_raw, f_raw = _make_sphere_mesh(1.0, at=(-3.0, 0.0, 1.0), segs=12, rings=8)
        v_blob = [(x * (1.0 + 0.35 * math.sin(3.0 * y + 2.0 * z)),
                   y * (1.0 + 0.3 * math.cos(4.0 * x)),
                   z * (1.0 + 0.25 * math.sin(3.0 * x * y))) for x, y, z in v_raw]
        res = mars_inverse_apvm.decompile_meshes_to_apvm([
            {"name": "Frustum", "verts": v_fr, "faces": f_fr},
            {"name": "InvertedCone", "verts": v_inv, "faces": f_inv},
            {"name": "OrganicRock", "verts": v_blob, "faces": f_raw},
        ])
        by_name = {p["name"]: p for p in res["parts"]}
        self.assertEqual(by_name["Frustum"]["primitive"], "cone")
        self.assertLess(abs(by_name["Frustum"]["params"]["r1"] - 0.8) / 0.8, 0.02)
        self.assertLess(abs(by_name["Frustum"]["params"]["r2"] - 0.3) / 0.3, 0.02)
        self.assertEqual(by_name["InvertedCone"]["primitive"], "cone")
        self.assertLess(abs(by_name["InvertedCone"]["params"]["r1"] - 0.5) / 0.5, 0.02)
        self.assertEqual(by_name["OrganicRock"]["primitive"], "mesh")
        _validate_apvm(res["script"])

    def test_glb_node_trs_transforms_and_flag_ablation_and_trace(self):
        # Unit cube at origin moved & scaled by GLB node TRS!
        v, f = _make_box_mesh(1.0, 1.0, 1.0)
        glb = _pack_glb([{"name": "NodeBox", "verts": v, "faces": f,
                          "node_xform": {"translation": [2.0, -1.0, 0.5], "scale": [3.0, 2.0, 1.0]}}])
        with tempfile.TemporaryDirectory() as td:
            glb_path = Path(td) / "xform.glb"
            trace_log = Path(td) / "trace.jsonl"
            glb_path.write_bytes(glb)
            with self.assertRaises(mars_inverse_apvm.InverseApvmDisabledError):
                mars_inverse_apvm.decompile_glb_to_apvm(glb_path, environ={"ANGELO_MARS_INVERSE_APVM": "0"})
            res = mars_inverse_apvm.decompile_glb_to_apvm(glb_path, environ={"ANGELO_TRACE_LOG": str(trace_log)})
            self.assertEqual(res["parts"][0]["primitive"], "box")
            self.assertEqual([round(d, 2) for d in sorted(res["parts"][0]["params"]["size"])], [1.0, 2.0, 3.0])
            events = [json.loads(ln) for ln in trace_log.read_text("utf-8").splitlines() if ln.strip()]
            self.assertTrue(any(ev["stage"] == "mars_inverse_apvm" for ev in events))


class TestMars12SpeculativeDraft(unittest.TestCase):
    """Tests for MARS-12 SPECULATIVE-3D backend probe, parallel expansion, oracle repair, and escalation."""

    def test_detect_draft_backends_fast_non_blocking_when_offline(self):
        t0 = time.perf_counter()
        info = mars_speculative_draft.detect_draft_backends(
            environ={"ANGELO_LOCAL_DRAFT_URL": "http://127.0.0.1:19"},
            timeout_ms=90, probe_defaults=False,
        )
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(dt_ms, 150.0)
        self.assertTrue(info["enabled"])
        self.assertFalse(info["ready"])
        self.assertIsNone(info["active_backend"])
        self.assertIn(info["platform"], ("darwin", "linux", "windows"))
        self.assertGreaterEqual(len(info["recommended_engines"]), 3)

    def test_detect_and_expand_against_live_openai_compatible_http_server(self):
        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args): pass
            def do_GET(self):
                body = json.dumps({"data": [{"id": "qwen-coder-3d-fast"}]}).encode("utf-8")
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                code = '```python\nbox("Bench", size=(1.6, 0.5, 0.5), at=(0, 0, 0.25))\n```'
                body = json.dumps({"choices": [{"message": {"content": code}}]}).encode("utf-8")
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            env = {"ANGELO_LOCAL_DRAFT_URL": f"http://127.0.0.1:{port}"}
            probe = mars_speculative_draft.detect_draft_backends(environ=env, probe_defaults=False)
            self.assertTrue(probe["ready"])
            self.assertEqual(probe["active_backend"]["models"], ["qwen-coder-3d-fast"])
            orch = mars_speculative_draft.SpeculativeDraftOrchestrator(environ=env)
            out = orch.expand_blueprint([
                {"zone": "plaza_bench", "spec": "stone bench", "bounds": {"min": [-2, -2, 0], "max": [2, 2, 2]}}
            ])
            self.assertEqual(out["accepted_count"], 1)
            self.assertEqual(out["escalated_zones"], [])
            _validate_apvm(out["merged_script"])
        finally:
            srv.shutdown(); srv.server_close()

    def test_parallel_4_zones_accept_auto_repair_and_clean_escalation(self):
        blueprint = [
            {"zone": "arch", "spec": "stone archway", "bounds": {"min": [-3, -1, 0], "max": [3, 1, 4]}},
            {"zone": "colonnade", "spec": "4 pillars", "bounds": {"min": [-5, 1, 0], "max": [5, 3, 4]}},
            {"zone": "fountain", "spec": "tiered basin", "bounds": {"min": [-2, -4, 0], "max": [2, -1, 3]}},
            {"zone": "cursed_spire", "spec": "broken zone", "bounds": {"min": [3, -4, 0], "max": [6, -1, 5]}},
        ]
        seen_feedback = {}

        def mock_backend(zone, feedback=None, attempt=0):
            time.sleep(0.05)  # Simulate fast local draft inference latency (~50ms)
            z = zone["zone"]
            if z == "arch":
                return (
                    'stone = mat("ArchStone", color=(0.6, 0.58, 0.54), rough=0.8)\n'
                    'box("LeftPier", size=(0.8, 0.8, 3.0), at=(-2.0, 0.0, 1.5), mat=stone)\n'
                    'box("RightPier", size=(0.8, 0.8, 3.0), at=(2.0, 0.0, 1.5), mat=stone)\n'
                    'box("Lintel", size=(4.8, 0.8, 0.6), at=(0.0, 0.0, 3.3), mat=stone)\n'
                )
            if z == "colonnade":
                return (
                    'p0 = cyl("Col_0", r=0.25, h=3.2, at=(-3.0, 2.0, 1.6))\n'
                    'for i in range(1, 4):\n'
                    '    p0.duplicate(at=(-3.0 + i * 2.0, 2.0, 1.6), name=f"Col_{i}")\n'
                )
            if z == "fountain":
                if attempt == 0:
                    # Floating way outside bounds -> oracle must reject with bounds & grounding feedback!
                    return 'cyl("Basin", r=1.0, h=0.8, at=(0.0, -2.5, 8.0))\n'
                seen_feedback[z] = feedback
                return 'cyl("Basin", r=1.0, h=0.8, at=(0.0, -2.5, 0.4))\n'
            # Irredeemable zone: security escape on attempt 0, syntax error on attempt 1
            return "import os\nbox('Bad')" if attempt == 0 else "box('Broken', size=("

        with tempfile.TemporaryDirectory() as td:
            trace_log = Path(td) / "spec_trace.jsonl"
            orch = mars_speculative_draft.SpeculativeDraftOrchestrator(mock_backend, max_workers=4, max_retries=1)
            res = orch.expand_blueprint(blueprint, environ={"ANGELO_TRACE_LOG": str(trace_log)})
            events = [json.loads(ln) for ln in trace_log.read_text("utf-8").splitlines() if ln.strip()]

        self.assertTrue(res["enabled"])
        self.assertEqual(res["total_zones"], 4)
        self.assertEqual(res["first_pass_accepted_count"], 2)
        self.assertEqual(res["repaired_count"], 1)
        self.assertEqual(res["accepted_count"], 3)
        self.assertEqual(res["escalated_count"], 1)
        self.assertEqual(res["accepted_pct"], 75.0)
        self.assertEqual(res["accepted_zones"], ["arch", "colonnade", "fountain"])
        self.assertEqual(res["escalated_zones"], ["cursed_spire"])
        self.assertGreater(res["tokens_saved_est"], 50)
        # Parallel 4-worker execution must beat sequential sum!
        self.assertGreater(res["parallel_speedup_x"], 1.4)
        # Verify repair received exact oracle feedback!
        self.assertIn("Bounds violation", seen_feedback["fountain"])
        self.assertIn("Grounding violation", seen_feedback["fountain"])
        # Verify merged script of accepted zones compiles & validates cleanly!
        _validate_apvm(res["merged_script"])
        # Verify telemetry recorded!
        self.assertTrue(any(ev["stage"] == "mars_speculative_draft" for ev in events))

    def test_oracle_rejects_degenerate_and_respects_disabled_flag(self):
        bad_scale = mars_speculative_draft.verify_draft_script('box("Flat", size=1.0, scale=(1, 0, 1), at=(0, 0, 0.5))')
        self.assertFalse(bad_scale["ok"])
        self.assertTrue(any("warning" in e.lower() for e in bad_scale["errors"]))

        calls = []
        orch = mars_speculative_draft.SpeculativeDraftOrchestrator(lambda z: calls.append(z) or 'box("X")')
        out = orch.expand_blueprint(
            [{"zone": "a", "spec": "cube"}, {"zone": "b", "spec": "sphere"}],
            environ={"ANGELO_MARS_SPECULATIVE_3D": "0"},
        )
        self.assertEqual(calls, [])
        self.assertFalse(out["enabled"])
        self.assertTrue(out["bypassed"])
        self.assertEqual(out["accepted_pct"], 0.0)
        self.assertEqual(out["escalated_zones"], ["a", "b"])
        self.assertEqual(out["tokens_saved_est"], 0)
        self.assertTrue(all(r["escalate_to_frontier"] for r in out["results"]))


class TestMarsModulesHygiene(unittest.TestCase):
    """Enforce Angelo v4.0.0 strict file caps, SPDX headers, no bpy, and cross-platform parity."""

    def test_line_limits_spdx_no_star_imports_and_no_bpy(self):
        root = Path(mars_inverse_apvm.__file__).resolve().parent
        for fname, max_lines in (("mars_inverse_apvm.py", 490), ("mars_speculative_draft.py", 460)):
            src = (root / fname).read_text("utf-8")
            lines = src.splitlines()
            self.assertLessEqual(len(lines), max_lines, f"{fname} has {len(lines)} lines > {max_lines}")
            self.assertIn("SPDX-FileCopyrightText:", lines[0])
            self.assertIn("SPDX-License-Identifier:", lines[1])
            self.assertNotIn("import *", src)
            self.assertNotIn("import bpy", src)


if __name__ == "__main__":
    unittest.main()
