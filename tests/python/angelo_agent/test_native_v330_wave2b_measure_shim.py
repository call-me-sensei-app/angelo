# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Wave 2B-4: angelo_measure v2 and transactional AngeloShim v2."""

import suite_isolation  # noqa: F401

import ast, copy, json, subprocess, sys, time, unittest  # noqa: E401
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
ADDON = ADDON_PARENT / "angelo_agent"
if str(ADDON_PARENT) not in sys.path: sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    measure_tool_ops, measure_tool_spec, measure_tool_v2_ops, scene_assemble_spec, schema_dialects,
    script_angelo_shim, script_angelo_shim_policy, script_angelo_shim_v2, script_document, v330_live_gn_registry,
)
from angelo_agent.program_job_state import WRITER  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

EPOCH = "b" * 32
H1, H2, H3 = f"scn:{EPOCH}:1", f"scn:{EPOCH}:2", f"scn:{EPOCH}:3"
_eye4 = lambda tx=0.0, ty=0.0, tz=0.0: [[1.0, 0.0, 0.0, tx], [0.0, 1.0, 0.0, ty], [0.0, 0.0, 1.0, tz], [0.0, 0.0, 0.0, 1.0]]


class FakeUVLayer:
    def __init__(self, name, loop_uvs): self.name, self.data = name, [SimpleNamespace(uv=uv) for uv in loop_uvs]

class FakeUVLayers(list):
    def __init__(self, layers, active_idx=0): super().__init__(layers); self.active = layers[active_idx] if layers else None

class FakeMesh:
    def __init__(self, verts, polys, *, uv_layers=None, is_editmode=False, users=1):
        self.vertices = [SimpleNamespace(co=list(v)) for v in verts]
        self.polygons, cur = [], 0
        for p in polys:
            li = tuple(range(cur, cur + len(p))); cur += len(p)
            self.polygons.append(SimpleNamespace(vertices=tuple(p), loop_indices=li, loop_start=li[0], loop_total=len(p)))
        edges = sorted({(p[i], p[(i + 1) % len(p)]) if p[i] <= p[(i + 1) % len(p)] else (p[(i + 1) % len(p)], p[i])
                        for p in polys for i in range(len(p))})
        self.edges = [SimpleNamespace(vertices=e) for e in edges]
        self.uv_layers, self.is_editmode, self.updated, self.users, self.materials = FakeUVLayers(uv_layers or []), is_editmode, 0, users, []
        self.library = self.override_library = None
    def update(self): self.updated += 1

def _box_mesh(x0, x1, y0, y1, z0, z1, *, uv_layers=None):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    return FakeMesh(v, [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (0, 4, 7, 3), (1, 2, 6, 5)], uv_layers=uv_layers)

def _l_shape_mesh():
    b1, b2 = _box_mesh(0.0, 3.0, 0.0, 1.0, 0.0, 1.0), _box_mesh(0.0, 1.0, 1.0, 3.0, 0.0, 1.0)
    off = len(b1.vertices)
    return FakeMesh([v.co for v in b1.vertices] + [v.co for v in b2.vertices],
                    [p.vertices for p in b1.polygons] + [tuple(i + off for i in p.vertices) for p in b2.polygons])

class FakeObj:
    def __init__(self, name, uid, mesh=None, *, obj_type="MESH", location=(0.0, 0.0, 0.0), hide_viewport=False, props=None, bound_box=None):
        self.name, self.session_uid, self.type, self.data = name, uid, obj_type, mesh
        self.location, self.rotation_euler, self.scale = list(location), [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
        self.hide_viewport, self.parent, self.modifiers, self.material_slots = hide_viewport, None, [], []
        self._props, self.bound_box = dict(props or {}), (bound_box if bound_box is not None else [(0, 0, 0), (1, 1, 1)])
        self.library = self.override_library = self.animation_data = None
    @property
    def matrix_world(self): return _eye4(*self.location)
    def get(self, key, default=None): return self._props.get(key, default)
    def __contains__(self, key): return key in self._props
    def __getitem__(self, key): return self._props[key]
    def __setitem__(self, key, val): self._props[key] = val
    def __delitem__(self, key): del self._props[key]

class FakeBMesh:
    def __init__(self, verts=(), edges=(), faces=()):
        self.verts, self.edges, self.faces = [SimpleNamespace(co=list(v)) for v in verts], list(edges), [SimpleNamespace(verts=tuple(f)) for f in faces]
        self.is_valid, self.freed, self.normals_updated = True, False, False
    def from_mesh(self, mesh):
        self.verts = [SimpleNamespace(co=list(v.co)) for v in mesh.vertices]
        self.edges = [tuple(e.vertices) for e in mesh.edges]
        self.faces = [SimpleNamespace(verts=tuple(p.vertices)) for p in mesh.polygons]
    def to_mesh(self, mesh):
        mesh.vertices = [SimpleNamespace(co=list(v.co)) for v in self.verts]
        polys = [tuple(f.verts) for f in self.faces]
        mesh.polygons = [SimpleNamespace(vertices=p, loop_indices=tuple(range(len(p)))) for p in polys]
        mesh.edges = [SimpleNamespace(vertices=e) for e in self.edges]
    def normal_update(self): self.normals_updated = True
    def free(self): self.is_valid, self.freed = False, True

class FakeSceneQueries(ModuleType):
    def __init__(self, obj_map):
        super().__init__("angelo_agent.scene_queries")
        self.MAX_OBJECTS, self.SceneQueryError = 20000, type("SceneQueryError", (RuntimeError,), {})
        self._main_thread, self.document_epoch = (lambda: None), (lambda: EPOCH)
        self.object_handle, self.resolve_object = (lambda o: f"scn:{EPOCH}:{o.session_uid}"), (lambda _w, h: obj_map[h])

class FakeGNTree(dict):
    def __init__(self, nodes=()):
        super().__init__(); self.nodes, self.links, self.interface = list(nodes), [], SimpleNamespace(items_tree=[])
        self.library = self.override_library = self.animation_data = None
        self.is_tool, self.node_tool_idname = False, ""


class Wave2BHygieneTests(unittest.TestCase):
    def test_line_limits_spdx_imports_no_numpy_and_schema_size(self):
        limits = {"measure_tool_spec.py": 380, "measure_tool_v2_ops.py": 500, "measure_tool_ops.py": 450,
                  "script_angelo_shim_policy.py": 350, "script_angelo_shim_v2.py": 500, "script_angelo_shim.py": 450}
        pure = {"measure_tool_spec.py", "script_angelo_shim_policy.py"}
        for name, max_lines in limits.items():
            src = (ADDON / name).read_text(encoding="utf-8")
            self.assertLessEqual(len(src.splitlines()), max_lines, f"{name} exceeded {max_lines} lines")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", src[:200], name)
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", src[:200], name)
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.ImportFrom): self.assertFalse(any(a.name == "*" for a in node.names), name)
                if name in pure:
                    if isinstance(node, ast.Import): self.assertFalse({a.name.split(".")[0] for a in node.names} & {"bpy", "bmesh", "mathutils", "numpy"}, name)
                    elif isinstance(node, ast.ImportFrom) and node.module: self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"}, name)
        self.assertLessEqual(len(Path(__file__).read_text(encoding="utf-8").splitlines()), 500)
        tool = measure_tool_spec.MEASURE_TOOLS[0]
        self.assertEqual(schema_dialects.gemini_safe_schema(tool["inputSchema"])["type"], "object")
        self.assertLess(len(json.dumps(tool, separators=(",", ":"))), 5000)
        code = ("import sys; sys.modules.update({'numpy': None, 'bpy': None, 'bmesh': None, 'mathutils': None});"
                f"sys.path.insert(0, {str(ADDON_PARENT)!r}); from angelo_agent import measure_tool_spec, script_angelo_shim_policy;"
                "assert 'ALL_PAIRS_OVERLAP' in measure_tool_spec.MEASURE_KINDS and 'UV_AUDIT' in measure_tool_spec.MEASURE_KINDS; print('NO_NUMPY_OK')")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr); self.assertIn("NO_NUMPY_OK", proc.stdout)


class MeasureV2Tests(unittest.TestCase):
    def _exec(self, window, args, objs):
        import angelo_agent as _pkg
        fake_sq = FakeSceneQueries({f"scn:{EPOCH}:{o.session_uid}": o for o in objs})
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq}), mock.patch.object(_pkg, "scene_queries", fake_sq, create=True):
            return measure_tool_ops.execute(window, args)

    def test_spec_validation_all_pairs_frame_range_and_uv_audit(self):
        ok = measure_tool_spec.validate_measure("angelo_measure", {"measurements": [
            {"id": "ap1", "kind": "ALL_PAIRS_OVERLAP"},
            {"id": "ap2", "kind": "ALL_PAIRS_OVERLAP", "targets": [H1, H2, H3], "max_pairs": 64, "assert_op": "EQ", "assert_value": 0},
            {"id": "uv1", "kind": "UV_AUDIT", "target": H1, "uv_map": "UVMap", "texel_resolution": 2048},
            {"id": "fr1", "kind": "BOUNDS", "target": H1, "frame_range": {"start": -10, "end": 1000, "step": 100}},
        ]})
        self.assertEqual((ok["measurements"][0]["max_pairs"], ok["measurements"][2]["texel_resolution"], ok["measurements"][3]["frame_range"]),
                         (128, 2048, {"start": -10, "end": 1000, "step": 100}))
        for bad in (
            {"measurements": [{"kind": "ALL_PAIRS_OVERLAP", "space": "LOCAL"}]}, {"measurements": [{"kind": "ALL_PAIRS_OVERLAP", "target": H1}]},
            {"measurements": [{"kind": "ALL_PAIRS_OVERLAP", "targets": [H1]}]},
            {"measurements": [{"kind": "ALL_PAIRS_OVERLAP", "targets": [f"scn:{EPOCH}:{i}" for i in range(1, 66)]}]},
            {"measurements": [{"kind": "ALL_PAIRS_OVERLAP", "max_pairs": 0}]}, {"measurements": [{"kind": "ALL_PAIRS_OVERLAP", "max_pairs": 257}]},
            {"measurements": [{"kind": "ALL_PAIRS_OVERLAP", "max_pairs": True}]}, {"measurements": [{"kind": "UV_AUDIT"}]},
            {"measurements": [{"kind": "UV_AUDIT", "target": H1, "target_b": H2}]}, {"measurements": [{"kind": "UV_AUDIT", "target": H1, "texel_resolution": 32}]},
            {"measurements": [{"kind": "UV_AUDIT", "target": H1, "texel_resolution": 16384}]},
            {"measurements": [{"kind": "BOUNDS", "target": H1, "frame_range": {"start": 10, "end": 5}}]},
            {"measurements": [{"kind": "BOUNDS", "target": H1, "frame_range": {"start": 1, "end": 121, "step": 1}}]},
            {"measurements": [{"kind": "BOUNDS", "target": H1, "frame_range": {"start": 1, "end": 10, "step": 0}}]},
            {"measurements": [{"kind": "BOUNDS", "target": H1, "frame_range": {"start": -20000, "end": 1}}]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError): measure_tool_spec.validate_measure("angelo_measure", bad)

    def test_all_pairs_overlap_lazy_snap_truncated_assertion_and_fallback_honesty(self):
        l_obj = FakeObj("LBracket", 1, _l_shape_mesh())
        notch = FakeObj("Notch", 2, _box_mesh(1.5, 2.5, 1.5, 2.5, 0.0, 1.0))
        overlap = FakeObj("Overlap", 3, _box_mesh(0.5, 1.5, 0.5, 1.5, 0.0, 1.0))
        touch = FakeObj("Touch", 4, _box_mesh(3.0, 4.0, 0.0, 1.0, 0.0, 1.0))
        far_bb = [(x, y, z) for x in (50.0, 51.0) for y in (0.0, 1.0) for z in (0.0, 1.0)]
        far = FakeObj("FarBox", 7, _box_mesh(50.0, 51.0, 0.0, 1.0, 0.0, 1.0), bound_box=far_bb)
        hidden = FakeObj("HiddenOverlap", 5, _box_mesh(0.2, 1.2, 0.2, 1.2, 0.0, 1.0), hide_viewport=True)
        empty = FakeObj("Empty", 6, None, obj_type="EMPTY")
        objs = [l_obj, notch, overlap, touch, far, hidden, empty]
        h = lambda o: f"scn:{EPOCH}:{o.session_uid}"  # noqa: E731
        win = SimpleNamespace(scene=SimpleNamespace(objects=objs, frame_current=1), view_layer=SimpleNamespace(depsgraph=None))
        snapped = []
        orig_extract = measure_tool_ops._extract_mesh_snap
        def _spy_extract(o, *a, **kw): snapped.append(o.name); return orig_extract(o, *a, **kw)
        with mock.patch.object(measure_tool_ops, "_extract_mesh_snap", side_effect=_spy_extract):
            r_clean = self._exec(win, {"measurements": [
                {"id": "clean", "kind": "ALL_PAIRS_OVERLAP", "targets": [h(l_obj), h(notch), h(touch), h(far)], "assert_op": "EQ", "assert_value": 0},
            ]}, objs)
        self.assertNotIn("FarBox", snapped)  # lazy snapshot skips non-candidate objects
        c_data = r_clean["results"][0]["data"]
        self.assertTrue(r_clean["ok"] and r_clean["all_assertions_passed"])
        self.assertEqual((c_data["object_count"], c_data["overlap_count"], c_data["contact_count"], c_data["truncated"]), (4, 0, 1, False))

        # Truncated ALL_PAIRS_OVERLAP MUST fail EQ 0 with status="INCOMPLETE"
        r_trunc = self._exec(win, {"measurements": [
            {"id": "all", "kind": "ALL_PAIRS_OVERLAP", "assert_op": "EQ", "assert_value": 0},
            {"id": "cap_eq", "kind": "ALL_PAIRS_OVERLAP", "targets": [h(l_obj), h(notch), h(touch)], "max_pairs": 1, "assert_op": "EQ", "assert_value": 0},
        ]}, objs)
        self.assertEqual((r_trunc["results"][0]["data"]["object_count"], r_trunc["results"][0]["data"]["overlap_count"]), (5, 1))
        cap_r = r_trunc["results"][1]
        self.assertTrue(cap_r["data"]["truncated"] and cap_r["data"]["pairs_truncated"])
        self.assertFalse(cap_r["assertion"]["passed"])
        self.assertEqual(cap_r["assertion"]["status"], "INCOMPLETE")
        self.assertIn("truncated", cap_r["assertion"]["reason"])

        # Fallback clearance honesty (Fable M-13): BVH overlap without mathutils.geometry reports UNCONFIRMED, not CONTACT
        fake_bvh = SimpleNamespace(FromPolygons=lambda _v, _t: SimpleNamespace(overlap=lambda _o: [(0, 0)]))
        fake_mu = ModuleType("mathutils"); fake_mu.Vector = lambda v: v
        fake_mu_bvh = ModuleType("mathutils.bvhtree"); fake_mu_bvh.BVHTree = fake_bvh
        with mock.patch.dict(sys.modules, {
            "angelo_agent.action_spatial_clearance": SimpleNamespace(mesh_clearance_indexed=mock.Mock(side_effect=ImportError("no np"))),
            "mathutils": fake_mu, "mathutils.bvhtree": fake_mu_bvh, "mathutils.geometry": None,
        }):
            fb = self._exec(win, {"measurements": [{"id": "u", "kind": "CLEARANCE", "target": h(l_obj), "target_b": h(touch)}]}, objs)
        self.assertEqual((fb["results"][0]["data"]["status"], fb["results"][0]["data"]["clearance_state"]), ("UNCONFIRMED", "UNCONFIRMED"))

    def test_frame_range_safety_unkeyed_refusal_budget_and_truncation_metadata(self):
        static = FakeObj("Static", 1, _box_mesh(0.0, 1.0, 0.0, 1.0, 0.0, 1.0))
        mover = FakeObj("Mover", 2, _box_mesh(0.0, 1.0, 0.0, 1.0, 0.0, 1.0), location=(5.0, 0.0, 0.0))
        frame_calls = []
        class AnimScene:
            def __init__(self): self.objects, self.frame_current, self.frame_subframe = [static, mover], 7, 0.25
            def frame_set(self, f, subframe=0.0):
                frame_calls.append(int(f)); self.frame_current, self.frame_subframe = int(f), float(subframe)
                xs = {1: 4.0, 2: 3.0, 3: 2.0, 4: 0.5, 5: 0.0, 6: 0.5, 7: 2.5, 8: 4.0}
                mover.location = [xs.get(int(f), 5.0), 0.0, 0.0]
        scene = AnimScene(); h = lambda o: f"scn:{EPOCH}:{o.session_uid}"  # noqa: E731
        win = SimpleNamespace(scene=scene, view_layer=SimpleNamespace(depsgraph=None))
        res = self._exec(win, {"measurements": [
            {"id": "gap_anim", "kind": "GAP_OVERLAP", "target": h(static), "target_b": h(mover), "frame_range": {"start": 1, "end": 8, "step": 1}, "assert_op": "GE", "assert_value": 0.5},
            {"id": "pass_anim", "kind": "GAP_OVERLAP", "target": h(static), "target_b": h(mover), "frame_range": {"start": 1, "end": 3, "step": 1}, "assert_op": "GE", "assert_value": 0.5},
        ]}, [static, mover])
        self.assertEqual((scene.frame_current, scene.frame_subframe), (7, 0.25))
        self.assertEqual((res["results"][0]["data"]["violating_frames"], res["results"][0]["data"]["worst_value"], res["results"][1]["assertion"]["passed"]), ([4, 5, 6], 0.0, True))

        # Playback active & non-OBJECT mode refused with UNSUPPORTED
        win_play = SimpleNamespace(scene=scene, screen=SimpleNamespace(is_animation_playing=True), view_layer=SimpleNamespace(depsgraph=None))
        r_play = self._exec(win_play, {"measurements": [{"id": "p", "kind": "BOUNDS", "target": h(static), "frame_range": {"start": 1, "end": 2}}]}, [static, mover])
        self.assertEqual((r_play["results"][0]["ok"], r_play["results"][0]["error_code"]), (False, "UNSUPPORTED"))
        win_edit = SimpleNamespace(scene=scene, view_layer=SimpleNamespace(depsgraph=None, objects=SimpleNamespace(active=SimpleNamespace(mode="EDIT_MESH"))))
        r_edit = self._exec(win_edit, {"measurements": [{"id": "e", "kind": "BOUNDS", "target": h(static), "frame_range": {"start": 1, "end": 2}}]}, [static, mover])
        self.assertEqual((r_edit["results"][0]["ok"], r_edit["results"][0]["error_code"]), (False, "UNSUPPORTED"))

        # Unkeyed edit on animated F-curve refused with READ_ONLY (UNKEYED_EDITS_CONFLICT) BEFORE stepping frame_set!
        fc = SimpleNamespace(data_path="location", array_index=0, mute=False, is_valid=True, evaluate=lambda f: 2.5)
        mover.animation_data = SimpleNamespace(action=SimpleNamespace(fcurves=[fc]), drivers=[])
        mover.location = [99.0, 0.0, 0.0]  # unkeyed artist edit != 2.5
        frame_calls.clear()
        r_unkey = self._exec(win, {"measurements": [{"id": "u", "kind": "BOUNDS", "target": h(mover), "frame_range": {"start": 1, "end": 3}}]}, [static, mover])
        self.assertEqual((r_unkey["results"][0]["ok"], r_unkey["results"][0]["error_code"], frame_calls), (False, "READ_ONLY", []))
        self.assertIn("unkeyed edits", r_unkey["results"][0]["error"])
        mover.animation_data = None

        # Per-frame truncation metadata + INCOMPLETE assertion + aggregate element budget refusal restoring frame
        with mock.patch.object(measure_tool_ops, "_measure_one", return_value=({"overlap_count": 0, "truncated": True, "incomplete_reasons": ["pairs_truncated"]}, 0.0, "overlap_count")):
            r_fr_tr = self._exec(win, {"measurements": [{"id": "ft", "kind": "ALL_PAIRS_OVERLAP", "frame_range": {"start": 1, "end": 3}, "assert_op": "EQ", "assert_value": 0}]}, [static, mover])
        ft = r_fr_tr["results"][0]
        self.assertTrue(ft["data"]["truncated"] and ft["data"]["samples"][0]["truncated"] and ft["data"]["samples"][0]["incomplete_reasons"] == ["pairs_truncated"])
        self.assertEqual((ft["assertion"]["passed"], ft["assertion"]["status"]), (False, "INCOMPLETE"))
        with mock.patch.object(measure_tool_v2_ops, "MAX_AGGREGATE_ELEMENTS", 10):
            r_lim = self._exec(win, {"measurements": [{"id": "lim", "kind": "BOUNDS", "target": h(static), "frame_range": {"start": 1, "end": 3}}]}, [static, mover])
        self.assertEqual((r_lim["results"][0]["error_code"], scene.frame_current, scene.frame_subframe), ("LIMIT_EXCEEDED", 7, 0.25))

    def test_uv_audit_and_bounded_visit_budget_truncation(self):
        verts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)]
        polys = [(0, 1, 2, 3), (1, 4, 5, 2)]
        clean_uv = FakeUVLayer("UVMap", [(0.0, 0.0), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5), (0.5, 0.0), (1.0, 0.0), (1.0, 0.5), (0.5, 0.5)])
        bad_uv = FakeUVLayer("BadUV", [(0.0, 0.0), (1.5, 0.0), (1.5, 1.0), (0.0, 1.0), (0.0, 0.0), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5)])
        degen_uv = FakeUVLayer("Degen", [(0.2, 0.2)] * 4 + [(0.5, 0.0), (1.0, 0.0), (1.0, 0.5), (0.5, 0.5)])
        o_multi, o_nouv = FakeObj("QuadPair", 1, FakeMesh(verts, polys, uv_layers=[clean_uv, bad_uv, degen_uv])), FakeObj("NoUV", 2, FakeMesh(verts, polys, uv_layers=[]))
        h = lambda o: f"scn:{EPOCH}:{o.session_uid}"  # noqa: E731
        win = SimpleNamespace(scene=SimpleNamespace(objects=[o_multi, o_nouv]), view_layer=SimpleNamespace(depsgraph=None))
        r = self._exec(win, {"measurements": [
            {"id": "clean", "kind": "UV_AUDIT", "target": h(o_multi), "texel_resolution": 1024, "assert_op": "EQ", "assert_value": 0},
            {"id": "bad", "kind": "UV_AUDIT", "target": h(o_multi), "uv_map": "BadUV", "assert_op": "EQ", "assert_value": 0},
            {"id": "degen", "kind": "UV_AUDIT", "target": h(o_multi), "uv_map": "Degen"},
            {"id": "nouv", "kind": "UV_AUDIT", "target": h(o_nouv)},
            {"id": "missing", "kind": "UV_AUDIT", "target": h(o_multi), "uv_map": "DoesNotExist"},
        ]}, [o_multi, o_nouv])
        by = {x["id"]: x for x in r["results"]}
        self.assertTrue(by["clean"]["ok"] and by["clean"]["assertion"]["passed"])
        self.assertAlmostEqual(by["clean"]["data"]["texel_density_px_per_m"]["median"], 512.0, places=2)
        self.assertFalse(by["bad"]["assertion"]["passed"])
        self.assertGreater(by["bad"]["data"]["overlap_pairs"], 0)
        self.assertEqual((by["degen"]["data"]["zero_area_uv_faces"], by["nouv"]["data"]["has_uv"], by["missing"]["error_code"]), (1, False, "VALIDATION"))

        # Clustered disjoint tiny triangles in ONE grid bucket hit MAX_UV_PAIR_VISITS cleanly with bounded work
        clustered = [((i * 1e-5, 0.0), (i * 1e-5 + 4e-6, 0.0), (i * 1e-5, 4e-6)) for i in range(60)]
        with mock.patch.object(measure_tool_v2_ops, "MAX_UV_PAIR_VISITS", 200):
            ov, trunc = measure_tool_v2_ops._count_uv_overlaps(clustered, list(range(len(clustered))))
        self.assertEqual((ov, trunc), (0, True))
        # Deadline expiration also truncates cleanly
        ov_dl, trunc_dl = measure_tool_v2_ops._count_uv_overlaps(clustered, list(range(len(clustered))), deadline=time.monotonic() - 1.0)
        self.assertEqual((ov_dl, trunc_dl), (0, True))
        # Truncated UV_AUDIT MUST fail EQ 0 with status="INCOMPLETE"
        with mock.patch.object(measure_tool_v2_ops, "_count_uv_overlaps", return_value=(0, True)):
            r_tr = self._exec(win, {"measurements": [{"id": "ut", "kind": "UV_AUDIT", "target": h(o_multi), "assert_op": "EQ", "assert_value": 0}]}, [o_multi, o_nouv])
        self.assertEqual((r_tr["results"][0]["assertion"]["passed"], r_tr["results"][0]["assertion"]["status"]), (False, "INCOMPLETE"))


class ShimV2Tests(unittest.TestCase):
    def _make_harness(self):
        created_bms, recalc_calls, removed_log = [], [], []
        class FakeBMeshMod:
            @staticmethod
            def new(): bm = FakeBMesh(); created_bms.append(bm); return bm
            ops = SimpleNamespace(recalc_face_normals=lambda bm, faces=None: recalc_calls.append((bm, len(faces or ()))))
        class FakeCollection:
            def __init__(self, name, scene_objs, *, fail_link=False):
                self.name, self._objs, self._scene_objs, self.children = name, [], scene_objs, []
                self.library = self.override_library = None; self._fail_link = fail_link
                self.objects = SimpleNamespace(link=self._link)
            def _link(self, obj):
                if self._fail_link: raise RuntimeError("link failed")
                self._objs.append(obj)
                if obj not in self._scene_objs: self._scene_objs.append(obj)
        scene = SimpleNamespace(name="Scene", session_uid=10, frame_current=1, objects=[])
        scene.collection = FakeCollection("Scene Collection", scene.objects)
        extra_col = FakeCollection("Props", scene.objects); scene.collection.children.append(extra_col)
        fail_col = FakeCollection("FailCol", scene.objects, fail_link=True); scene.collection.children.append(fail_col)
        internal_col = FakeCollection("__angelo_stage", scene.objects); scene.collection.children.append(internal_col)
        outside_col = FakeCollection("OtherSceneCol", [])
        cube = FakeObj("Cube", 42, _box_mesh(0, 1, 0, 1, 0, 1), location=(1.0, 2.0, 3.0))
        scene.collection.objects.link(cube)
        next_uid = [100]
        def _new_mesh(name): m = FakeMesh([], []); m.name = name; return m
        def _new_obj(name, mesh): next_uid[0] += 1; return FakeObj(name, next_uid[0], mesh)
        def _rm_obj(o, do_unlink=False): removed_log.append(("obj", o.name, do_unlink))
        def _rm_mesh(m): removed_log.append(("mesh", getattr(m, "name", "")))
        fake_bpy = SimpleNamespace(
            _bmesh=FakeBMeshMod, types=SimpleNamespace(Object=FakeObj, Scene=type(scene)),
            context=SimpleNamespace(window_manager=SimpleNamespace(session_uid=1)),
            app=SimpleNamespace(handlers=SimpleNamespace(load_post=[], persistent=lambda f: f)),
            data=SimpleNamespace(
                meshes=SimpleNamespace(new=_new_mesh, remove=_rm_mesh),
                objects=SimpleNamespace(new=_new_obj, remove=_rm_obj),
                collections={"Props": extra_col, "FailCol": fail_col, "__angelo_stage": internal_col, "OtherSceneCol": outside_col},
            ),
        )
        fake_bpy.trigger_load = lambda: [h(None) for h in list(fake_bpy.app.handlers.load_post)]
        rev_counter = [0]
        class Store:
            def object_handle(self, obj): return f"scn:{EPOCH}:{obj.session_uid}"
            def scene_handle(self, scn): return f"scn:{EPOCH}:{scn.session_uid}"
            def scene_revision(self, _scn): return "0" * 64
            def object_revision(self, _w, obj): rev_counter[0] += 1; return f"{obj.session_uid:08x}{rev_counter[0]:056x}"
            def resolve_object(self, _w, handle):
                uid = int(handle.rsplit(":", 1)[1])
                for o in scene.objects:
                    if o.session_uid == uid: return o
                raise RefusalError("missing", code="STALE_REVISION")
        store = Store()
        window = SimpleNamespace(scene=scene, view_layer=SimpleNamespace(depsgraph=None, update=lambda: None))
        class MiniBackend:
            prepared_stage_ready = True
            def bind(self, prog): return {"handles": tuple(e["handle"] for k in ("read_set", "write_set") for e in prog[k]), "writes": tuple(e["handle"] for e in prog["write_set"]), "program": copy.deepcopy(prog)}
            def create_stage(self, binding): return {"binding": binding, "ops": []}
            def apply(self, stage, op): stage["ops"].append(op)
            def validate(self, _s, c): return {"kind": c.get("kind", "check"), "passed": True}
            def validate_stage(self, _s): return True
            def discard(self, _s): pass
            def commit(self, stage):
                rows = []
                for op in stage["ops"]:
                    if op["kind"] == "transform":
                        obj = store.resolve_object(window, op["target"]); obj.location = list(op["parameters"].get("location", obj.location))
                        rows.append({"name": obj.name, "handle": op["target"], "object_revision": store.object_revision(window, obj), "role": "WRITTEN"})
                return {"live_revisions": {"status": "COMMITTED", "objects": rows}, "verified": {"live_checks": []}}
        short_map = {"o1": store.object_handle(cube)}
        shim = script_angelo_shim.AngeloShim(window, scene, store=store, identifiers=short_map.get, backend_factory=lambda _w, _s: MiniBackend(), bpy_module=fake_bpy)
        return fake_bpy, window, scene, cube, store, shim, script_document.Guarded(shim), created_bms, recalc_calls, extra_col, outside_col, internal_col, removed_log

    def test_public_methods_security_forged_document_replaced_and_ref_keys(self):
        fake_bpy, _w, _s, cube, store, shim, angelo, *_ = self._make_harness()
        self.assertEqual(dir(shim), ["bmesh_commit", "edit_mesh", "from_bmesh", "live_revisions", "measure", "object", "query", "raw", "run", "telemetry"])
        forged = script_angelo_shim.AngeloShim.__new__(script_angelo_shim.AngeloShim)
        bm = FakeBMesh([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1), (1, 2), (2, 0)], [(0, 1, 2)])
        for fn in (lambda: forged.bmesh_commit(cube, bm), lambda: forged.edit_mesh(cube), lambda: forged.from_bmesh("X", bm), lambda: forged.raw(reason="x"), lambda: forged.live_revisions()):
            with self.assertRaises(RefusalError): fn()
        # Wave 2B/2C object reference keys expanded in SHIM_REF_KEYS
        expected_keys = {"source_object", "operand", "curve", "offset_object", "start_cap", "end_cap", "texture_object", "target2", "pole", "object1", "object2"}
        self.assertTrue(expected_keys <= script_angelo_shim_policy.SHIM_REF_KEYS)
        state = script_angelo_shim._require_state(shim)
        expanded = script_angelo_shim._resolve_value(state, _s, {k: "o1" for k in expected_keys}, expand_short=False)
        self.assertEqual(set(expanded.values()), {store.object_handle(cube)})
        watch = script_document.Watch(fake_bpy).start()
        try:
            fake_bpy.trigger_load()
            for fn in (lambda: angelo.bmesh_commit(cube, bm), lambda: angelo.edit_mesh(cube), lambda: angelo.from_bmesh("X", bm), lambda: angelo.raw(reason="x"), lambda: angelo.live_revisions()):
                with self.assertRaises(script_document.Replaced): fn()
        finally: watch.stop()

    def test_bmesh_commit_transactional_rollback_linked_shared_and_from_bmesh_confinement(self):
        _bpy, _w, scene, cube, store, _shim, angelo, bms, recalc_calls, extra_col, outside_col, internal_col, removed_log = self._make_harness()
        orig_mesh = cube.data; orig_verts = [list(v.co) for v in orig_mesh.vertices]
        with self.assertRaises(RuntimeError):
            with angelo.edit_mesh("o1") as bm: bm.verts[0].co = [99.0, 99.0, 99.0]; raise RuntimeError("abort")
        self.assertIs(cube.data, orig_mesh); self.assertEqual([list(v.co) for v in cube.data.vertices], orig_verts); self.assertTrue(bms[-1].freed)

        # Shared old_mesh stays untouched for sibling users on clean commit
        orig_mesh.users = 2
        sibling = FakeObj("Sibling", 43, orig_mesh); scene.collection.objects.link(sibling)
        with angelo.edit_mesh(cube, recalculate_normals=True) as bm: bm.verts[0].co = [0.0, 0.0, 2.0]
        self.assertIsNot(cube.data, orig_mesh); self.assertIs(sibling.data, orig_mesh)
        self.assertEqual((cube.data.vertices[0].co, sibling.data.vertices[0].co, len(recalc_calls)), ([0.0, 0.0, 2.0], orig_verts[0], 1))

        # Transactional rollback restores obj.data and removes new_mesh when post-swap revision fails
        pre_fail_mesh = cube.data
        removed_log.clear()
        tri = FakeBMesh([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1), (1, 2), (2, 0)], [(0, 1, 2)])
        with mock.patch.object(store, "object_revision", side_effect=RuntimeError("rev fail")):
            with self.assertRaises(RuntimeError): angelo.bmesh_commit(cube, tri)
        self.assertIs(cube.data, pre_fail_mesh)
        self.assertTrue(any(kind == "mesh" for kind, *_ in removed_log))

        # Linked / override objects and meshes rejected with READ_ONLY
        for attr, target in (("library", cube), ("override_library", cube), ("library", cube.data), ("override_library", cube.data)):
            setattr(target, attr, SimpleNamespace(name="Lib"))
            try:
                with self.assertRaises(RefusalError) as ctx: angelo.bmesh_commit(cube, tri)
                self.assertEqual(ctx.exception.code, "READ_ONLY")
            finally: setattr(target, attr, None)

        # Validation failures: NaN, >100000, over-limit counts
        for bad in (FakeBMesh([(float("nan"), 0.0, 0.0)], [], []), FakeBMesh([(200_000.0, 0.0, 0.0)], [], [])):
            with self.assertRaises(RefusalError): angelo.bmesh_commit(cube, bad)
        over_bm = SimpleNamespace(verts=[None] * (script_angelo_shim_v2.MAX_VERTICES + 1), edges=[], faces=[], to_mesh=lambda _m: None)
        with self.assertRaises(RefusalError) as lim: angelo.bmesh_commit(cube, over_bm)
        self.assertEqual(lim.exception.code, "LIMIT_EXCEEDED")

        # from_bmesh succeeds in scene collection, rejects out-of-scene & __angelo_ collections, cleans obj BEFORE mesh on link failure
        created = angelo.from_bmesh("Tri", tri, collection="Props", location=(1, 2, 3), rotation=(0.1, 0.2, 0.3), scale=(2, 2, 2))
        self.assertTrue(created["ok"] and created["object"] in extra_col._objs)
        for bad_col in ("OtherSceneCol", outside_col, "__angelo_stage", internal_col):
            with self.assertRaises(RefusalError): angelo.from_bmesh("BadCol", tri, collection=bad_col)
        removed_log.clear()
        with self.assertRaises(RuntimeError): angelo.from_bmesh("WillFail", tri, collection="FailCol")
        self.assertEqual([r[0] for r in removed_log], ["obj", "mesh"])
        self.assertTrue(removed_log[0][2])  # do_unlink=True
        self.assertIsNone(WRITER.owner)

    def test_raw_escape_refingerprint_gn_downgrade_human_conflict_preservation_and_finally_revs(self):
        _bpy, _w, _s, cube, store, _shim, angelo, *_ = self._make_harness()
        h_cube = store.object_handle(cube)
        gn_tree = FakeGNTree([SimpleNamespace(bl_idname="NodeGroupInput", inputs=[], outputs=[]), SimpleNamespace(bl_idname="NodeGroupOutput", inputs=[], outputs=[])])
        gn_tree["angelo_generate_kit"] = "STAIRS"
        v330_live_gn_registry.stamp_verified_tree(gn_tree, source_kind="generate_kit", generator="STAIRS")
        cube.modifiers.append(SimpleNamespace(type="NODES", name="StairsGN", node_group=gn_tree))
        init_fp = script_angelo_shim_v2.compute_object_fingerprint(cube)
        cube["_angelo_assembly_root"], cube["_angelo_assembly_key"] = "rig_01", "rig_01/body"
        cube["_angelo_assembly_generated_fp"] = cube["_angelo_generated_fingerprint"] = cube["_angelo_assembly_hash"] = init_fp

        for bad_reason in ("", "   ", "x" * 201, None):
            with self.assertRaises(RefusalError):
                with angelo.raw(reason=bad_reason): pass

        # Exception inside raw block does NOT re-fingerprint, BUT DOES refresh live_revisions in finally (Fable M-6)!
        with self.assertRaises(ValueError):
            with angelo.raw(reason="aborted raw", touches=[cube]):
                cube.location = [9.0, 9.0, 9.0]; raise ValueError("fail")
        self.assertEqual(cube["_angelo_assembly_generated_fp"], init_fp)
        self.assertIn(h_cube, angelo.live_revisions())

        # Reset to clean state -> clean raw edit updates assembly fp AND downgrades GN manifest to node_graph_patch!
        cube.location = [1.0, 2.0, 3.0]
        with angelo.raw(reason="custom raw tweak", touches=["o1"]) as raw_ctx:
            cube.location = [10.0, 0.0, 0.0]; raw_ctx.touch(cube)
        new_fp = script_angelo_shim_v2.compute_object_fingerprint(cube)
        self.assertNotEqual(new_fp, init_fp)
        self.assertEqual((cube["_angelo_assembly_generated_fp"], cube["_angelo_generated_fingerprint"], cube["_angelo_assembly_hash"]), (new_fp, new_fp, new_fp))
        self.assertEqual(raw_ctx.refingerprinted, [h_cube])
        man = v330_live_gn_registry.read_manifest(gn_tree)
        self.assertEqual((man["source"], man["generator"]), ("node_graph_patch", None))

        # Pre-existing human edit PRESERVES conflict state under BOTH angelo.raw AND bmesh_commit!
        cube.location = [42.0, 0.0, 0.0]  # human edit outside angelo.raw -> now dirty!
        with angelo.raw(reason="touch dirty", touches=[cube]) as dirty_ctx:
            cube.location = [43.0, 0.0, 0.0]
        self.assertEqual(cube["_angelo_assembly_generated_fp"], new_fp)
        self.assertEqual(cube["_angelo_generated_fingerprint"], new_fp)
        self.assertEqual(dirty_ctx.refingerprinted, [])
        tri = FakeBMesh([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1), (1, 2), (2, 0)], [(0, 1, 2)])
        angelo.bmesh_commit(cube, tri)
        self.assertEqual(cube["_angelo_generated_fingerprint"], new_fp)
        part = {"key": "body", "full_key": "rig_01/body", "name": "Cube", "spec_hash": "new_spec"}
        plan = scene_assemble_spec.reconcile_assembly_plan("rig_01", [part], [{
            "handle": h_cube, "name": "Cube", "is_root": False, "assembly_root": "rig_01", "assembly_key": "rig_01/body",
            "stored_fingerprint": cube["_angelo_assembly_generated_fp"],
            "current_fingerprint": script_angelo_shim_v2.compute_object_fingerprint(cube), "stored_spec_hash": "old_spec",
        }])
        self.assertFalse(plan["ok"]); self.assertEqual(plan["error_code"], "CONFLICT")

        # live_revisions defensive copy & chains across dry_run + commit
        revs1 = angelo.live_revisions(); revs1[h_cube] = "tampered"
        self.assertNotEqual(angelo.live_revisions()[h_cube], "tampered")
        dry = angelo.run([{"kind": "transform", "target": cube, "parameters": {"location": [2, 3, 4]}}], dry_run=True)
        self.assertEqual((dry["ok"], dry["dry_run"], dry["committed"], dry["would_touch_handles"]), (True, True, False, [h_cube]))
        rev_before = angelo.live_revisions()[h_cube]
        committed = angelo.run([{"kind": "transform", "target": cube, "parameters": {"location": [2, 3, 4]}}])
        self.assertTrue(committed["ok"] and committed["committed"] and angelo.live_revisions()[h_cube] != rev_before)


if __name__ == "__main__":
    unittest.main()
