# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Foliage paint brush regressions without Blender (``scatter_paint``, ``scatter_paint_ui``): review r3 classes.

Covers:
* MUST-1: Alt+B clipping in orthographic views (centre ray entering the clipping region well beyond the near plane
  keeps the exact cursor-circle radius for Erase, Smooth and Paint, never inflated by the advanced origin) and
  Blender's effective clipping condition (Wireframe and Solid clip; Material Preview and Rendered stay unclipped).
* MUST-2: switching scenes or view layers while retaining the area/region ends the brush and refuses to start a
  stroke; excluding the target from the active view layer also prevents writing to the old system; staying on the
  same scene and view layer (including after Undo) keeps painting.
* SHOULD-7: a vertex group colliding with a painted attribute (including ``id`` and ``angelo_scale``) is refused
  through the localized refusal path in ``check()``.
* SHOULD-8: asset weights that underflow or overflow float32 (``1e-50``, ``1e300``) are normalized in float64
  before narrowing so Paint draws assets in the same proportions as procedural scatter.
* NIT-9: module summaries match ``doc/angelo/scatter.rst``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from blender_stand_in import StandIn  # noqa: E402


def ortho_matrix(half_w, half_h, near_z, far_z):
    """Top-down orthographic projection mapping world (x, y, z) to NDC: x in [-half_w, half_w] -> [-1, 1],
    y in [-half_h, half_h] -> [-1, 1], z from near_z (NDC -1) down to far_z (NDC +1)."""
    mat = np.zeros((4, 4), dtype=np.float64)
    mat[0, 0] = 1.0 / half_w
    mat[1, 1] = 1.0 / half_h
    mat[2, 2] = 2.0 / (far_z - near_z)
    mat[2, 3] = -(far_z + near_z) / (far_z - near_z)
    mat[3, 3] = 1.0
    return mat


class _DictStore(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def fake_system(name="Meadow", uid=101, layers=None, radii=(0.5,), attributes=None, vertex_groups=None):
    """Minimal scatter system object passing ``scatter_paint.check`` unless broken by the test."""
    layers = layers or [{"name": "Ferns", "assets": [{"object": "Fern", "weight": 1.0}], "density": 2.0}]
    socket = SimpleNamespace(item_type="SOCKET", in_out="INPUT", name="Geometry", socket_type="NodeSocketGeometry")
    group = {"angelo_scatter_version": 4, "angelo_scatter_radii": list(radii)}
    group_obj = SimpleNamespace(
        __contains__=lambda self, k: k in group,
        __getitem__=lambda self, k: group[k],
        get=group.get,
        interface=SimpleNamespace(items_tree=[socket]),
    )
    # Use a real dict subclass so ``key in group`` and ``group[key]`` work cleanly.
    class Group(dict):
        def __init__(self, data):
            super().__init__(data)
            self.interface = SimpleNamespace(items_tree=[socket])

    group_obj = Group(group)
    mod = SimpleNamespace(type="NODES", node_group=group_obj)
    mesh = SimpleNamespace(
        library=None,
        is_editmode=False,
        edges=[],
        polygons=[],
        vertices=[],
        users=1,
        attributes=_DictStore(attributes or {}),
    )
    props = {"angelo_scatter_layers": json.dumps(layers)}

    class Obj(dict):
        pass

    obj = Obj(props)
    obj.name = name
    obj.session_uid = uid
    obj.library = None
    obj.override_library = None
    obj.mode = "OBJECT"
    obj.data = mesh
    obj.modifiers = _DictStore({"Angelo Scatter": mod})
    obj.vertex_groups = _DictStore(vertex_groups or {})
    obj.matrix_world = np.eye(4, dtype=np.float64)
    obj.update_tag = lambda: None
    return obj


class FakeCore:
    """In-memory stand-in for ``_bpy._angelo_scatter_paint`` recording every call."""

    def __init__(self, hit_z=0.0):
        self.hit_z = hit_z
        self.begun = []
        self.ended = []
        self.casts = []
        self.paints = []
        self.erases = []
        self.smooths = []

    def begin(self, mesh, radii):
        self.begun.append((mesh, list(radii)))

    def end(self, mesh):
        self.ended.append(mesh)

    def cast(self, depsgraph, origins, directions, excluded, view=None, depths=None):
        origins = np.asarray(origins, dtype=np.float64).reshape(-1, 3)
        directions = np.asarray(directions, dtype=np.float64).reshape(-1, 3)
        depths_arr = None if depths is None else np.asarray(depths, dtype=np.float64)
        self.casts.append((depsgraph, origins.copy(), directions.copy(), depths_arr))
        n = len(origins)
        positions = np.zeros((n, 3), dtype=np.float64)
        normals = np.zeros((n, 3), dtype=np.float64)
        found = [False] * n
        for i in range(n):
            d = depths_arr[i] if depths_arr is not None else 1e9
            if d <= 0.0 or abs(directions[i, 2]) < 1e-12:
                continue
            t = (self.hit_z - origins[i, 2]) / directions[i, 2]
            if 0.0 < t <= d:
                positions[i] = origins[i] + directions[i] * t
                normals[i] = (0.0, 0.0, 1.0)
                found[i] = True
        return positions.ravel().tolist(), normals.ravel().tolist(), found

    def paint(self, mesh, samples, layer, strength, weights, **settings):
        self.paints.append({"mesh": mesh, "samples": samples, "layer": layer, "strength": strength,
                            "weights": list(weights), "settings": dict(settings)})
        return len(samples) // 7

    def erase(self, mesh, center, radius, hardness, strength, layer, seed, clip_planes=None, screen_circle=None):
        self.erases.append({"mesh": mesh, "center": center, "radius": radius, "hardness": hardness,
                            "strength": strength, "layer": layer, "seed": seed,
                            "clip_planes": clip_planes, "screen_circle": screen_circle})
        return 1

    def smooth(self, mesh, center, radius, hardness, strength, relax, layer, seed, clip_planes=None,
               screen_circle=None):
        self.smooths.append({"mesh": mesh, "center": center, "radius": radius, "hardness": hardness,
                             "strength": strength, "relax": relax, "layer": layer, "seed": seed,
                             "clip_planes": clip_planes, "screen_circle": screen_circle})
        return 1


def _region_and_view(shading="SOLID", use_clip=False, clip_planes=None, near_z=100.0, far_z=-100.0):
    region = SimpleNamespace(type="WINDOW", x=0, y=0, width=1000, height=1000, as_pointer=lambda: 777, session_uid=777)
    area = SimpleNamespace(type="VIEW_3D", x=0, y=0, width=1000, height=1000, regions=[region],
                           tag_redraw=lambda: None)
    space = SimpleNamespace(shading=SimpleNamespace(type=shading))
    planes = clip_planes if clip_planes is not None else [
        (0.0, 0.0, -1.0, 20.0),   # Inside where z < 20 (ray from z=100 advances 80 m to z=20!).
        (0.0, 0.0, 1.0, 20.0),    # Inside where z > -20.
        (1.0, 0.0, 0.0, 5.0),     # Inside where x > -5.
        (-1.0, 0.0, 0.0, 5.0),    # Inside where x < 5.
        (0.0, 0.0, 0.0, 1.0),
        (0.0, 0.0, 0.0, 1.0),
    ]
    view = SimpleNamespace(
        perspective_matrix=ortho_matrix(50.0, 50.0, near_z, far_z),   # 10 px per metre.
        use_clip_planes=use_clip,
        clip_planes=planes,
    )
    return area, region, space, view


class FoliagePaintR3Tests(unittest.TestCase):
    def setUp(self):
        self._stand_in = StandIn(("scatter_paint", "scatter_paint_ui", "scatter_spec", "scatter_nodes",
                                  "scatter_system", "scatter_realize", "scatter_wind", "scatter_ui",
                                  "scatter_card_system"))
        self.mods = self._stand_in.__enter__()
        self.addCleanup(self._stand_in.__exit__, None, None, None)
        self.sp = self.mods["scatter_paint"]
        self.ui = self.mods["scatter_paint_ui"]
        self.spec = self.mods["scatter_spec"]
        self.bpy = sys.modules["bpy"]
        self.core = FakeCore(hit_z=0.0)
        self.sp._core = lambda: self.core
        self.mods["scatter_realize"].record = lambda system: None
        self.mods["scatter_wind"].modifier = lambda obj: None
        self.mods["scatter_wind"].system_of = lambda obj: obj if obj.modifiers.get("Angelo Scatter") else None
        self.bpy.types.SpaceView3D.draw_handler_add = lambda *args: "handle"
        self.bpy.types.SpaceView3D.draw_handler_remove = lambda *args: None
        self.bpy.ops.ed.undo_push = lambda **kw: None
        self.ui.painting[0] = 0

    def _brush_settings(self, mode="ERASE", radius=20, strength=1.0, hardness=1.0):
        return SimpleNamespace(mode=mode, radius=radius, strength=strength, hardness=hardness, relax=1.5,
                               every_layer=False, slope_min=0.0, slope_max=180.0, use_height=False,
                               height_min=-1e4, height_max=1e4)

    def _context(self, scene, view_layer, area, region, space, view, settings, depsgraph=None):
        wm = SimpleNamespace(angelo_scatter_brush=settings, modal_handler_add=lambda op: None, keyconfigs=None)
        ws = SimpleNamespace(status_text_set=lambda text: None)
        dg = depsgraph or SimpleNamespace(view_layer=view_layer)
        return SimpleNamespace(
            scene=scene, view_layer=view_layer, area=area, region=region, space_data=space,
            region_data=view, window_manager=wm, workspace=ws, mode="OBJECT",
            active_object=view_layer.objects[0] if view_layer.objects else None,
            evaluated_depsgraph_get=lambda: dg,
        )

    def _new_op(self, system, context):
        op = self.ui.ANGELO_OT_scatter_paint()
        op.system = system.name
        op.layer = ""
        op.reports = []
        op.report = lambda kind, msg: op.reports.append((kind, msg))
        self.bpy.data.objects = [system]
        self.bpy.data.objects = _ListObjects([system])
        self.bpy.types.SpaceView3D.draw_handler_add = lambda *args: "handle"
        self.bpy.types.SpaceView3D.draw_handler_remove = lambda *args: None
        self.bpy.ops.ed.undo_push = lambda **kw: None
        res = op.invoke(context, SimpleNamespace())
        self.assertEqual(res, {"RUNNING_MODAL"})
        return op

    # -- MUST-1: Alt+B clipping radius & effective clipping shading ----------------------------------------
    def test_must1_ortho_clipped_erase_and_smooth_keep_cursor_radius(self):
        """With Alt+B clipping advancing the centre ray 80 m past the near plane in an orthographic view,
        Erase and Smooth must receive the 2 m cursor radius (20 px at 10 px/m), never ~80 m."""
        system = fake_system()
        area, region, space, view = _region_and_view(shading="SOLID", use_clip=True)
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        for mode, bucket in (("ERASE", self.core.erases), ("SMOOTH", self.core.smooths)):
            bucket.clear()
            settings = self._brush_settings(mode=mode, radius=20)   # 20 px / (10 px/m) = 2.0 m.
            ctx = self._context(scene, vl, area, region, space, view, settings)
            op = self._new_op(system, ctx)
            op.pointer = (500.0, 500.0)   # World (0, 0, 0) inside clipping box.
            self.assertTrue(op._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False)))
            op._end(ctx)
            self.assertEqual(len(bucket), 1)
            self.assertAlmostEqual(bucket[0]["radius"], 2.0, places=5,
                                   msg="%s radius inflated by clipped origin advance: got %s" % (mode, bucket[0]["radius"]))

    def test_must1_ortho_clipped_paint_does_not_inflate_sample_count(self):
        """Paint's sample count in a clipped orthographic view uses the true 2 m radius, not the ~80 m advance."""
        system = fake_system(layers=[{"name": "Ferns", "assets": [{"object": "Fern", "weight": 1.0}], "density": 2.0}])
        area, region, space, view = _region_and_view(shading="SOLID", use_clip=True)
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        settings = self._brush_settings(mode="PAINT", radius=20)   # Area = pi * 2^2 = 12.57 m^2 -> ~25 samples.
        ctx = self._context(scene, vl, area, region, space, view, settings)
        op = self._new_op(system, ctx)
        op.pointer = (500.0, 500.0)
        self.assertTrue(op._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False)))
        op._end(ctx)
        self.assertEqual(len(self.core.paints), 1)
        offered = len(self.core.paints[0]["samples"]) // 7
        self.assertLessEqual(offered, 30, "clipped Paint inflated samples to %d (expected ~25)" % offered)
        self.assertGreaterEqual(offered, 20)

    def test_must1_material_preview_and_rendered_ignore_clip_planes(self):
        """Blender only clips in WIREFRAME and SOLID (RV3D_CLIPPING_ENABLED); MATERIAL and RENDERED draw
        unclipped geometry, so painting outside the Alt+B box must hit there and stay clipped in SOLID/WIREFRAME."""
        system = fake_system()
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        # Pointer at x = 700 px -> world x = +20 m, OUTSIDE the [-5, +5] Alt+B box.
        for shading, should_hit in (("SOLID", False), ("WIREFRAME", False), ("MATERIAL", True), ("RENDERED", True)):
            self.core.erases.clear()
            area, region, space, view = _region_and_view(shading=shading, use_clip=True)
            settings = self._brush_settings(mode="ERASE", radius=20)
            ctx = self._context(scene, vl, area, region, space, view, settings)
            op = self._new_op(system, ctx)
            op.pointer = (700.0, 500.0)
            self.assertTrue(op._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False)))
            op._end(ctx)
            self.assertEqual(bool(self.core.erases), should_hit,
                             "shading=%s expected hit=%s, got erases=%s" % (shading, should_hit, self.core.erases))

    # -- MUST-2: Scene switch, view layer switch, and target membership ------------------------------------
    def test_must2_scene_switch_ends_brush_and_writes_nothing_to_old_system(self):
        """Switching to another scene in the same workspace (same area & region) ends the brush and never
        paints the new scene's terrain into the old scene's system."""
        old_system = fake_system(name="OldMeadow", uid=101)
        area, region, space, view = _region_and_view(shading="SOLID", use_clip=False)
        vl_a = SimpleNamespace(name="ViewLayer", objects=[old_system])
        scene_a = SimpleNamespace(session_uid=10, view_layers=[vl_a])
        settings = self._brush_settings(mode="PAINT", radius=20)
        ctx_a = self._context(scene_a, vl_a, area, region, space, view, settings)
        op = self._new_op(old_system, ctx_a)
        self.assertEqual(self.ui.painting[0], 1)

        # Switch to Scene B retaining the exact same area & region pointers (screen_edit.cc:1505).
        vl_b = SimpleNamespace(name="ViewLayer", objects=[])
        scene_b = SimpleNamespace(session_uid=20, view_layers=[vl_b])
        ctx_b = self._context(scene_b, vl_b, area, region, space, view, settings)
        press = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=500, mouse_y=500,
                                mouse_region_x=500, mouse_region_y=500, ctrl=False, shift=False, alt=False, oskey=False)
        result = op.modal(ctx_b, press)
        self.assertIn("CANCELLED", result)
        self.assertEqual(self.ui.painting[0], 0)
        self.assertEqual(self.core.paints, [])
        # Direct _start_stroke after scene switch must also refuse.
        self.assertFalse(op._start_stroke(ctx_b, press))
        self.assertEqual(self.core.paints, [])

    def test_must2_view_layer_switch_and_excluded_target_write_nothing(self):
        """Switching view layers ends the brush; excluding the target from the active view layer blocks
        starting a stroke even within the same scene and view layer."""
        system = fake_system(name="Meadow", uid=101)
        area, region, space, view = _region_and_view(shading="SOLID", use_clip=False)
        vl1 = SimpleNamespace(name="Layer1", objects=[system])
        vl2 = SimpleNamespace(name="Layer2", objects=[])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl1, vl2])
        settings = self._brush_settings(mode="PAINT", radius=20)
        ctx1 = self._context(scene, vl1, area, region, space, view, settings)
        op = self._new_op(system, ctx1)

        # Switch to Layer2 (same scene, same area & region, different view layer).
        ctx2 = self._context(scene, vl2, area, region, space, view, settings)
        press = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=500, mouse_y=500,
                                mouse_region_x=500, mouse_region_y=500, ctrl=False, shift=False, alt=False, oskey=False)
        result = op.modal(ctx2, press)
        self.assertIn("CANCELLED", result)
        self.assertEqual(self.ui.painting[0], 0)
        self.assertEqual(self.core.paints, [])

        # Re-open in Layer1, then exclude the system from Layer1's objects (e.g. collection unchecked):
        # _start_stroke must refuse and never write.
        op2 = self._new_op(system, ctx1)
        vl1.objects.clear()
        op2.pointer = (500.0, 500.0)
        self.assertFalse(op2._start_stroke(ctx1, press))
        self.assertEqual(self.core.paints, [])
        op2._end(ctx1)

    def test_must2_invoke_refuses_target_outside_active_view_layer(self):
        """Invoking Paint by name on a system in another scene or excluded view layer is refused."""
        system = fake_system(name="OtherSceneSystem", uid=202)
        area, region, space, view = _region_and_view()
        vl = SimpleNamespace(name="ViewLayer", objects=[])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        ctx = self._context(scene, vl, area, region, space, view, self._brush_settings())
        self.bpy.data.objects = _ListObjects([system])
        op = self.ui.ANGELO_OT_scatter_paint()
        op.system, op.layer = system.name, ""
        op.reports = []
        op.report = lambda kind, msg: op.reports.append((kind, msg))
        self.assertEqual(op.invoke(ctx, SimpleNamespace()), {"CANCELLED"})
        self.assertEqual(self.ui.painting[0], 0)
        self.assertTrue(op.reports and op.reports[0][0] == {"ERROR"})

    def test_must2_undo_in_same_scene_and_view_layer_keeps_brush_alive(self):
        """Between strokes, Ctrl+Z keeps the same scene session_uid and view_layer name (even if Blender
        re-allocates the ViewLayer/Object structs), so painting continues."""
        system = fake_system(name="Meadow", uid=101)
        area, region, space, view = _region_and_view()
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        settings = self._brush_settings(mode="PAINT", radius=20)
        ctx = self._context(scene, vl, area, region, space, view, settings)
        op = self._new_op(system, ctx)

        # Simulate memfile Undo recreating Scene, ViewLayer, and Object with the same uid / name.
        system_after = fake_system(name="Meadow", uid=101)
        vl_after = SimpleNamespace(name="ViewLayer", objects=[system_after])
        scene_after = SimpleNamespace(session_uid=10, view_layers=[vl_after])
        self.bpy.data.objects = _ListObjects([system_after])
        ctx_after = self._context(scene_after, vl_after, area, region, space, view, settings)
        press = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=500, mouse_y=500,
                                mouse_region_x=500, mouse_region_y=500, ctrl=False, shift=False, alt=False, oskey=False)
        self.assertEqual(op.modal(ctx_after, press), {"RUNNING_MODAL"})
        self.assertEqual(len(self.core.paints), 1)
        op._end(ctx_after)

    def test_must1_perspective_clipped_radius_matches_unclipped(self):
        """In a perspective view too, advancing the centre ray via Alt+B clipping leaves the brush radius at
        the hit plane identical to the unclipped view."""
        fov = math.radians(60.0)
        f = 1.0 / math.tan(fov / 2.0)
        near, far = 0.5, 200.0
        # Camera at (0, 0, 10) looking down -Z (world z -> eye_z = z - 10).
        proj = np.array([
            [f, 0.0, 0.0, 0.0],
            [0.0, f, 0.0, 0.0],
            [0.0, 0.0, -(far + near) / (far - near), -2.0 * far * near / (far - near)],
            [0.0, 0.0, -1.0, 0.0],
        ], dtype=np.float64)
        view_mat = np.eye(4, dtype=np.float64)
        view_mat[2, 3] = -10.0
        pmat = proj @ view_mat
        region = SimpleNamespace(type="WINDOW", x=0, y=0, width=1000, height=1000, as_pointer=lambda: 777, session_uid=777)
        area = SimpleNamespace(type="VIEW_3D", x=0, y=0, width=1000, height=1000, regions=[region],
                               tag_redraw=lambda: None)
        space = SimpleNamespace(shading=SimpleNamespace(type="SOLID"))
        planes = [(0.0, 0.0, -1.0, 3.0), (0.0, 0.0, 1.0, 3.0), (1.0, 0.0, 0.0, 5.0), (-1.0, 0.0, 0.0, 5.0),
                  (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0, 1.0)]
        system = fake_system()
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        radii = []
        for use_clip in (False, True):
            self.core.erases.clear()
            view = SimpleNamespace(perspective_matrix=pmat, use_clip_planes=use_clip, clip_planes=planes)
            ctx = self._context(scene, vl, area, region, space, view, self._brush_settings(mode="ERASE", radius=50))
            op = self._new_op(system, ctx)
            op.pointer = (620.0, 480.0)   # Off-centre perspective cursor.
            self.assertTrue(op._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False)))
            op._end(ctx)
            radii.append(self.core.erases[0]["radius"])
        self.assertAlmostEqual(radii[0], radii[1], places=6)

    def test_must1_all_zero_clip_planes_treated_as_unclipped(self):
        """If ``use_clip_planes`` is toggled without initialized planes, rays stay unclipped."""
        _area, _region, space, view = _region_and_view(shading="SOLID", use_clip=True,
                                                       clip_planes=[(0.0, 0.0, 0.0, 0.0)] * 6)
        self.assertFalse(self.ui.clipping_enabled(view, space))
        origins = np.array([[0.0, 0.0, 10.0]])
        unit = np.array([[0.0, 0.0, -1.0]])
        moved, left = self.ui.clipped(view, origins, unit, np.array([20.0]), space)
        self.assertTrue(np.allclose(moved, origins))
        self.assertEqual(list(left), [20.0])

    def test_must2_execute_refuses_target_outside_active_view_layer(self):
        """Programmatic EXEC_DEFAULT also refuses a named system outside the active view layer."""
        system = fake_system(name="OtherSceneSystem", uid=202)
        area, region, space, view = _region_and_view()
        vl = SimpleNamespace(name="ViewLayer", objects=[])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        ctx = self._context(scene, vl, area, region, space, view, self._brush_settings())
        self.bpy.data.objects = _ListObjects([system])
        op = self.ui.ANGELO_OT_scatter_paint()
        op.system, op.layer, op.mode, op.path, op.direction = system.name, "", "PAINT", "[[0, 0, 5]]", ""
        op.radius, op.strength, op.hardness, op.relax, op.every_layer = 1.0, 1.0, 0.5, 1.5, False
        op.slope_min, op.slope_max, op.use_height, op.height_min, op.height_max, op.seed = 0.0, 180.0, False, -1e4, 1e4, 0
        op.reports = []
        op.report = lambda kind, msg: op.reports.append((kind, msg))
        self.assertEqual(op.execute(ctx), {"CANCELLED"})
        self.assertEqual(self.core.paints, [])

    def test_must2_start_timer_aborts_if_scene_or_view_layer_changed(self):
        """The card's deferred Paint timer does not start the brush if the window switched scene or view layer."""
        timers = []
        invoked = []
        self.bpy.app.timers.register = lambda fn, **kw: timers.append(fn)
        self.bpy.ops.angelo.scatter_paint = lambda *args, **kw: invoked.append((args, kw))
        region = SimpleNamespace(type="WINDOW", as_pointer=lambda: 12, session_uid=12)
        area = SimpleNamespace(type="VIEW_3D", regions=[region], as_pointer=lambda: 34, session_uid=34)
        vl_a, vl_b = SimpleNamespace(name="A"), SimpleNamespace(name="B")
        scene_a, scene_b = SimpleNamespace(session_uid=1), SimpleNamespace(session_uid=2)
        window = SimpleNamespace(as_pointer=lambda: 56, session_uid=56, scene=scene_a, view_layer=vl_a,
                                 screen=SimpleNamespace(areas=[area]))
        self.bpy.context.window_manager = SimpleNamespace(windows=[window])
        # Switch scene before timer ticks -> must NOT invoke.
        self.ui.start(window, area, "Meadow")
        window.scene = scene_b
        timers.pop()()
        self.assertEqual(invoked, [])
        # Switch view layer before timer ticks -> must NOT invoke.
        window.scene = scene_a
        self.ui.start(window, area, "Meadow")
        window.view_layer = vl_b
        timers.pop()()
        self.assertEqual(invoked, [])

    # -- SHOULD-7: Vertex group named id (or any painted attribute) refused in preflight -------------------
    def test_should7_vertex_group_colliding_with_painted_attribute_is_refused(self):
        """Vertex groups are exposed as point floats by the native attribute accessor, so a vertex group
        named ``id`` (or any other painted attribute) must fail ``check()`` with the localized refusal."""
        for name in ("id", "angelo_layer", "angelo_asset", "angelo_rotation", "angelo_scale"):
            system = fake_system(vertex_groups={name: SimpleNamespace(name=name)})
            with self.subTest(vertex_group=name):
                with self.assertRaises(self.spec.ScatterError) as caught:
                    self.sp.check(system)
                self.assertEqual(caught.exception.code, "UNSUPPORTED")
                self.assertIn(name, str(caught.exception))
                self.assertIsNotNone(caught.exception.display)

    # -- SHOULD-8: Asset weights normalized before float32 narrowing ---------------------------------------
    def test_should8_tiny_and_huge_asset_weights_survive_float32_narrowing(self):
        """Equal 1e-50 weights (accepted by scatter_spec and normalized by scatter_nodes) must not underflow
        to 0.0f before reaching the C++ writer; huge weights like 1e300 must not overflow to inf."""
        for raw, expected in (
            ([{"object": "A", "weight": 1e-50}, {"object": "B", "weight": 1e-50}], [0.5, 0.5]),
            ([{"object": "A", "weight": 1e-50}, {"object": "B", "weight": 3e-50}], [0.25, 0.75]),
            ([{"object": "A", "weight": 1e300}, {"object": "B", "weight": 1e300}], [0.5, 0.5]),
            ([{"object": "A", "weight": 1.0}, {"object": "B", "weight": 3.0}], [0.25, 0.75]),
        ):
            system = fake_system(layers=[{"name": "L", "assets": raw, "density": 2.0}])
            with self.sp.Stroke(system, 0, seed=1) as stroke:
                f32 = np.asarray(stroke.weights, dtype=np.float32)
                self.assertTrue(np.isfinite(f32).all() and (f32 > 0.0).all(), (raw, f32.tolist()))
                self.assertTrue(np.allclose(f32, expected, atol=1e-6), (raw, f32.tolist(), expected))

    # -- NIT-9: Module docstrings align with doc/angelo/scatter.rst ----------------------------------------
    def test_nit9_module_docstrings_align_with_scatter_rst(self):
        sp_doc = self.sp.__doc__ or ""
        ui_doc = self.ui.__doc__ or ""
        self.assertNotIn("costs\nthe same at any total", sp_doc)
        self.assertNotIn("costs the same at any total", " ".join(sp_doc.split()))
        self.assertIn("27 cells", sp_doc)
        self.assertIn("AGENT_KINDS", sp_doc)
        self.assertIn("AGENT_KINDS", ui_doc)

    # -- Held-out regressions: fresh landing dab after leaving view + explicit bl_description -------------
    def test_reentry_from_outside_paints_a_full_disc_not_a_strip(self):
        """A held stroke that leaves the viewport and lands back elsewhere must offer a full brush disc
        (matching the first dab), not a tiny continuing strip."""
        system = fake_system(layers=[{"name": "Ferns", "assets": [{"object": "Fern", "weight": 1.0}], "density": 2.0}])
        area, region, space, view = _region_and_view(shading="SOLID", use_clip=False)
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        settings = self._brush_settings(mode="PAINT", radius=20)   # 2 m radius -> pi * 4 * 2 ≈ 25 samples per full disc.
        ctx = self._context(scene, vl, area, region, space, view, settings)
        op = self._new_op(system, ctx)
        press = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=500, mouse_y=500,
                                mouse_region_x=500, mouse_region_y=500, ctrl=False, shift=False, alt=False, oskey=False)
        leave = SimpleNamespace(type="MOUSEMOVE", value="NOTHING", mouse_x=-50, mouse_y=500,
                                mouse_region_x=-50, mouse_region_y=500, ctrl=False, shift=False, alt=False, oskey=False)
        reenter = SimpleNamespace(type="MOUSEMOVE", value="NOTHING", mouse_x=600, mouse_y=500,
                                  mouse_region_x=600, mouse_region_y=500, ctrl=False, shift=False, alt=False, oskey=False)
        op.modal(ctx, press)
        op.modal(ctx, leave)
        self.assertIsNone(op.last)
        op.modal(ctx, reenter)
        op._end(ctx)
        self.assertEqual(len(self.core.paints), 2)
        first_offered = len(self.core.paints[0]["samples"]) // 7
        reentry_offered = len(self.core.paints[1]["samples"]) // 7
        self.assertGreaterEqual(first_offered, 20)
        self.assertGreaterEqual(reentry_offered, 20,
                                "re-entry dab only offered %d samples (expected full disc >= 20)" % reentry_offered)

    def test_operator_declares_explicit_bl_description(self):
        """ANGELO_OT_scatter_paint declares an explicit bl_description rather than relying on its docstring."""
        desc = self.ui.ANGELO_OT_scatter_paint.__dict__.get("bl_description")
        self.assertIsInstance(desc, str)
        self.assertTrue(desc.strip())

    # -- E9 r2 MUST 1 & MUST 2: perspective depth radius, screen circle, and Alt+B removal clip planes -----
    def test_e9r2_must1_perspective_off_axis_radius_is_066m_and_passes_screen_circle(self):
        """960 px wide, 50 mm perspective viewport (sensor 72 mm -> tan=0.72), Clip Start 1 m, ground 1.1 m away,
        cursor x=80, 400 px brush: world radius at hit viewport depth is 0.66 m (never ~0.77 m), so a point 0.72 m
        away projecting ~436 px lies outside both the 0.66 m radius and the passed 400 px screen_circle."""
        w, h = 960, 540
        fx = 1.0 / 0.72
        fy = fx * (w / h)
        near_z, far_z = 1.0, 1000.0
        proj = np.array([
            [fx, 0.0, 0.0, 0.0],
            [0.0, fy, 0.0, 0.0],
            [0.0, 0.0, -(far_z + near_z) / (far_z - near_z), -2.0 * far_z * near_z / (far_z - near_z)],
            [0.0, 0.0, -1.0, 0.0],
        ], dtype=np.float64)
        vmat = np.eye(4, dtype=np.float64)
        vmat[2, 3] = -1.1
        pmat = proj @ vmat
        region = SimpleNamespace(type="WINDOW", x=0, y=0, width=w, height=h, as_pointer=lambda: 777, session_uid=777)
        area = SimpleNamespace(type="VIEW_3D", x=0, y=0, width=w, height=h, regions=[region], tag_redraw=lambda: None)
        space = SimpleNamespace(shading=SimpleNamespace(type="SOLID"))
        view = SimpleNamespace(perspective_matrix=pmat, use_clip_planes=False, clip_planes=[(0, 0, 0, 0)] * 6)
        system = fake_system()
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        ctx = self._context(scene, vl, area, region, space, view, self._brush_settings(mode="ERASE", radius=400))
        op = self._new_op(system, ctx)
        op.pointer = (80.0, 270.0)
        self.assertTrue(op._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False)))
        op._end(ctx)
        self.assertEqual(len(self.core.erases), 1)
        call = self.core.erases[0]
        self.assertAlmostEqual(call["radius"], 0.66, places=5)
        self.assertLess(call["radius"], 0.72)
        self.assertIsNotNone(call["screen_circle"])
        self.assertEqual(len(call["screen_circle"]), 21)
        self.assertEqual(call["screen_circle"][16:], [960.0, 540.0, 80.0, 270.0, 400.0])

    def test_e9r2_must2_hand_remove_passes_transformed_clip_planes_only_when_effective(self):
        """Hand Erase and Smooth pass system-space Alt+B clip planes in SOLID/WIREFRAME and omit them in
        MATERIAL/RENDERED or when clipping is off; world-to-local plane transform matches M_world^T * plane."""
        system = fake_system()
        system.matrix_world = np.array([
            [2.0, 0.0, 0.0, 3.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ], dtype=np.float64)
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        planes = [(1.0, 0.0, 0.0, 0.0), (-1.0, 0.0, 0.0, 10.0),
                  (0.0, 0.0, -1.0, 20.0), (0.0, 0.0, 1.0, 20.0), (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0, 1.0)]
        for shading, expect_planes in (("SOLID", True), ("WIREFRAME", True), ("MATERIAL", False), ("RENDERED", False)):
            for mode, bucket in (("ERASE", self.core.erases), ("SMOOTH", self.core.smooths)):
                bucket.clear()
                area, region, space, view = _region_and_view(shading=shading, use_clip=True, clip_planes=planes)
                ctx = self._context(scene, vl, area, region, space, view, self._brush_settings(mode=mode, radius=20))
                op = self._new_op(system, ctx)
                op.pointer = (510.0, 500.0)   # World x = +1.0, inside x > 0.
                self.assertTrue(op._start_stroke(ctx, SimpleNamespace(ctrl=False, shift=False)))
                op._end(ctx)
                self.assertEqual(len(bucket), 1)
                got = bucket[0]["clip_planes"]
                if not expect_planes:
                    self.assertIsNone(got, (shading, mode))
                else:
                    self.assertIsNotNone(got, (shading, mode))
                    self.assertEqual(len(got), 16)
                    # First plane world (1,0,0,0) -> local (2,0,0,3) so 2*x_l + 3 == x_w > 0.
                    self.assertTrue(np.allclose(got[:4], [2.0, 0.0, 0.0, 3.0]), got[:4])

    def test_hud_draw_uses_uncapped_ui_scale_and_font_zero(self):
        """Scatter Paint's HUD honors native ui_scale above 4x (e.g. 6.0 = 2x HiDPI * Resolution Scale 3.0)
        for both measurement and drawing, draws a themed pill backdrop, clamps inside the region, and passes
        font=0 to chat_view."""
        from unittest import mock

        class FakeBlf:
            def __init__(self):
                self.sizes, self.measures, self.positions, self.drawn, self.colors = {}, [], [], [], []

            def size(self, font, size):
                self.sizes[font] = size

            def dimensions(self, font, value):
                size = self.sizes[font]
                self.measures.append((font, value, size))
                return (len(value) * size * 0.5, size)

            def position(self, font, x, y, z):
                self.positions.append((font, x, y, z))

            def color(self, font, *rgba):
                self.colors.append((font, rgba))

            def draw(self, font, value):
                self.drawn.append((font, value, self.sizes[font]))

        from angelo_agent import chat_view, ui_tokens
        system = fake_system()
        area, region, space, view = _region_and_view()
        region.width, region.height = 4000, 4000   # Wide enough so 6x HUD stays unclamped around (2000, 1000).
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        settings = self._brush_settings(mode="PAINT", radius=20, strength=0.75)
        ctx = self._context(scene, vl, area, region, space, view, settings)
        ctx.preferences = SimpleNamespace(system=SimpleNamespace(ui_scale=1.0))
        self.bpy.context = ctx
        op = self._new_op(system, ctx)
        op.pointer = (2000.0, 1000.0)
        results = {}
        try:
            with mock.patch.object(chat_view, "_font", 7), mock.patch.object(chat_view, "_scale", 1.0):
                for ui_scale in (1.0, 6.0, 0.0):
                    blf, shapes = FakeBlf(), []
                    ctx.preferences.system.ui_scale = ui_scale
                    with mock.patch.object(chat_view, "blf", blf), \
                            mock.patch.object(chat_view, "shape", lambda *a: shapes.append(a)):
                        op._draw()
                    self.assertEqual(len(blf.measures), 1, ui_scale)
                    self.assertEqual(len(blf.drawn), 1, ui_scale)
                    self.assertEqual(len(blf.positions), 1, ui_scale)
                    self.assertEqual(len(shapes), 1, ui_scale)
                    results[ui_scale] = (blf.measures[0], blf.drawn[0], blf.positions[0], shapes[0], blf.colors[0])
        finally:
            op._end(ctx)

        for ui_scale, expected_scale in ((6.0, 6.0), (1.0, 1.0), (0.0, 1.0)):
            (m_font, m_text, m_size), (d_font, d_text, d_size), (p_font, px, py, _pz), shape, (_cf, col) = results[ui_scale]
            expected_size = ui_tokens.TYPE_SMALL * expected_scale
            expected_width = len(m_text) * expected_size * 0.5
            pad_x, pad_y = 8.0 * expected_scale, 4.0 * expected_scale
            with self.subTest(ui_scale=ui_scale, check="size"):
                self.assertAlmostEqual(m_size, expected_size, places=6)
                self.assertAlmostEqual(d_size, expected_size, places=6)
            with self.subTest(ui_scale=ui_scale, check="position"):
                self.assertEqual(d_text, m_text)
                self.assertAlmostEqual(px, 2000.0 - expected_width / 2.0, places=6)
                self.assertAlmostEqual(py, 1000.0 + 20.0 + 8.0 * expected_scale + pad_y + expected_size * 0.15, places=6)
            with self.subTest(ui_scale=ui_scale, check="backdrop"):
                bx, by, bw, bh, fill, rad = shape
                self.assertAlmostEqual(bx, px - pad_x, places=6)
                self.assertAlmostEqual(bw, expected_width + 2.0 * pad_x, places=6)
                self.assertGreater(rad, 0.0)
                self.assertEqual(len(fill), 4)
                self.assertEqual(len(col), 4)
            with self.subTest(ui_scale=ui_scale, check="font"):
                self.assertEqual((m_font, d_font, p_font), (0, 0, 0))
        self.assertAlmostEqual(results[6.0][1][2] / results[1.0][1][2], 6.0, places=6)
        self.assertAlmostEqual((results[6.0][2][2] - 1020.0) / (results[1.0][2][2] - 1020.0), 6.0, places=6)

    def test_hud_draw_clamps_to_region_edges_and_alt_lmb_emulate_passes_through(self):
        """Near viewport borders the HUD pill clamps inside the region (flipping below brush near top);
        Alt+LMB passes through when 3-button mouse emulation is enabled."""
        from unittest import mock
        from angelo_agent import chat_view

        class FakeBlf:
            def __init__(self):
                self.sizes = {}
            def size(self, font, size): self.sizes[font] = size
            def dimensions(self, font, value): return (len(value) * self.sizes[font] * 0.5, self.sizes[font])
            def position(self, *a): pass
            def color(self, *a): pass
            def draw(self, *a): pass

        system = fake_system()
        area, region, space, view = _region_and_view()
        region.width, region.height = 400, 300
        vl = SimpleNamespace(name="ViewLayer", objects=[system])
        scene = SimpleNamespace(session_uid=10, view_layers=[vl])
        settings = self._brush_settings(mode="PAINT", radius=20, strength=0.5)
        ctx = self._context(scene, vl, area, region, space, view, settings)
        ctx.preferences = SimpleNamespace(
            system=SimpleNamespace(ui_scale=1.0),
            inputs=SimpleNamespace(use_mouse_emulate_3_button=True),
        )
        self.bpy.context = ctx
        op = self._new_op(system, ctx)
        try:
            with mock.patch.object(chat_view, "blf", FakeBlf()), mock.patch.object(chat_view, "_scale", 1.0):
                for pointer in ((5.0, 150.0), (395.0, 150.0), (200.0, 295.0), (200.0, 5.0)):
                    shapes = []
                    op.pointer = pointer
                    with mock.patch.object(chat_view, "shape", lambda *a: shapes.append(a)):
                        op._draw()
                    bx, by, bw, bh, _fill, _rad = shapes[0]
                    self.assertGreaterEqual(bx, 8.0 - 1e-6, pointer)
                    self.assertLessEqual(bx + bw, region.width - 8.0 + 1e-6, pointer)
                    self.assertGreaterEqual(by, 8.0 - 1e-6, pointer)
                    self.assertLessEqual(by + bh, region.height - 8.0 + 1e-6, pointer)
            alt_lmb = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=200, mouse_y=150,
                                      mouse_region_x=200, mouse_region_y=150, ctrl=False, shift=False, alt=True, oskey=False)
            self.assertEqual(op.modal(ctx, alt_lmb), {"PASS_THROUGH"})
            ctx.preferences.inputs.use_mouse_emulate_3_button = False
            self.assertEqual(op.modal(ctx, alt_lmb), {"RUNNING_MODAL"})
        finally:
            op._end(ctx)


class _ListObjects(list):
    def get(self, name, default=None):
        return next((obj for obj in self if obj.name == name), default)


if __name__ == "__main__":
    unittest.main()
