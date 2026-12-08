# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's paint brush beside stock Blender's nearest tool, at 100,000 existing elements (a measurement, not a test).

Stock Blender has no instance-painting brush; its nearest is Curves sculpt's Density brush (Add mode), which plants
hair curves on a surface keeping a minimum distance, the same job as Paint with a layer's spacing. Both sides get the
same inputs: one terrain (rough ground, 120 m), 100,000 existing elements at the same random places on its south half
(painted points; hair curves), the same strokes along the empty north half, the same radius (2 m) and spacing (0.3 m),
dabs every 0.3 radii, full strength, rays straight down (a top orthographic view for stock; Paint's program path casts
down).

Review r3 SHOULD 3 & SHOULD 4:
* ``sculpt_curves.brush_stroke`` registers only invoke/modal/cancel (no exec), so stock runs through Blender's real
  modal input path (``Window.event_simulate`` in a windowed run with ``--enable-event-simulate``) with a fresh
  viewport context and updated region matrices before projection.
* Both sides warm up once on a spare band (stock also calibrates its pixel diameter there), and every measured trial
  starts from an exact 100,000-element baseline copy.
* Each trial records a single honest end-to-end time (stroke execution through depsgraph evaluation), starting/ending
  counts, additions, measured reach, and each brush's distinct settings (stock's falloff preset and add-attempt budget
  vs Angelo's hard falloff and area-based sampling). ``success`` requires every trial on both sides to complete with
  actual additions from the 100,000 baseline.

Run windowed on a quiet benchmark machine:
``Angelo --factory-startup --enable-event-simulate --python tests/python/angelo_agent/bench_scatter_paint_vs_stock.py``;
writes bench-scatter-paint-vs-stock.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
os.environ.setdefault("ANGELO_DISABLE_DEFAULT_CHAT", "1")
os.environ.setdefault("ANGELO_DISABLE_INTRO", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).
import qa_hit  # noqa: E402

import json
import math
import statistics
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np
from bpy_extras import view3d_utils
from mathutils import Quaternion, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bench-scatter-paint"))
OUT.mkdir(parents=True, exist_ok=True)
EXISTING = 100_000
RADIUS, SPACING, DAB = 2.0, 0.3, 0.3   # Metres; asset size for spacing; radii between dabs.
ANGELO_DENSITY = 40.0
TRIALS = 6
STOCK_TIMEOUT_S = 120.0
DENSITY_BRUSHES = ("Density Curves", "Density")
REPORT = {
    "setup": {
        "existing": EXISTING, "radius_m": RADIUS, "spacing_m": SPACING, "dab_radii": DAB, "trials": TRIALS,
        "angelo_hardness": 1.0, "angelo_strength": 1.0, "angelo_density": ANGELO_DENSITY,
        "angelo_sampling": "area-based", "timing": "end_to_end_stroke_plus_depsgraph_update",
        "comparison_unit": "end_to_end_ms_per_stroke",
    },
    "angelo": [], "stock": [],
    "notes": [
        "Stock Curves Sculpt uses SPACE stroke spacing after pixel-radius calibration, so simulated input event "
        "count is not stock's internal dab count; summary compares end-to-end time per stroke alongside starting "
        "count, additions, and measured reach."
    ],
    "success": False,
}
WATCH = {"start": None, "end": None, "done": False}
STATE = {"phase": "init", "queue": [], "current": None, "dispatched_at": 0.0}


def height(x, y):
    return 2.0 * math.sin(0.11 * x) * math.cos(0.09 * y) + 0.6 * math.sin(0.5 * x + 0.4) * math.sin(0.4 * y)


def terrain():
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=240, y_subdivisions=240, size=120.0)
    ground = bpy.context.active_object
    ground.name = "Ground"
    for vertex in ground.data.vertices:
        vertex.co.z = height(vertex.co.x, vertex.co.y)
    rng = np.random.default_rng(7)
    xy = np.c_[rng.uniform(-58.0, 58.0, EXISTING), rng.uniform(-58.0, -2.0, EXISTING)]
    roots = np.c_[xy, [height(x, y) for x, y in xy]]
    return ground, roots


def strokes():
    """The warm-up's path, then each trial's (world, about 18 m, in bands 7.5 m apart on the empty north half)."""
    return [[(-20.0, y, 0.0), (-10.0, y + 1.5, 0.0), (-2.0, y - 1.5, 0.0)]
            for y in (5.0 + 7.5 * i for i in range(TRIALS + 1))]


def dabs(path):
    """Dab centres in plan along ``path``, DAB radii apart (as scatter_paint.dab_centres)."""
    from angelo_agent import scatter_paint
    return [tuple(c) for c in scatter_paint.dab_centres(np.asarray(path, dtype=np.float64), RADIUS)]


def view_parts():
    """Fresh 3D viewport handles configured top-down ortho, with region matrices updated before projection."""
    window = bpy.context.window_manager.windows[0]
    area = max((a for a in window.screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == "WINDOW")
    space = area.spaces.active
    rv3d = space.region_3d
    rv3d.view_perspective = "ORTHO"
    rv3d.view_rotation = Quaternion((1.0, 0.0, 0.0, 0.0))   # Top: looking straight down.
    rv3d.view_location = (-10.0, 27.5, 0.0)   # Centred on the north-half stroke bands (y in [5, 50]).
    rv3d.view_distance = 90.0
    space.clip_end = 1000.0
    with bpy.context.temp_override(window=window, area=area, region=region):
        rv3d.update()
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
    return window, area, region, space, rv3d


def reach(points, path):
    """The farthest plan distance of ``points`` from the polyline ``path`` (0 for none)."""
    if not len(points):
        return 0.0
    plan, line = np.asarray(points)[:, :2], np.asarray(path, dtype=np.float64)[:, :2]
    nearest = np.full(len(plan), np.inf)
    for a, b in zip(line[:-1], line[1:]):
        ab = b - a
        t = np.clip(((plan - a) @ ab) / float(ab @ ab), 0.0, 1.0)
        nearest = np.minimum(nearest, np.linalg.norm(plan - (a + np.outer(t, ab)), axis=1))
    return float(nearest.max())


# -- Modal stopwatch for stock Curves Sculpt strokes -----------------------------------------------------------------
class BENCH_OT_stock_watch(bpy.types.Operator):
    """Brackets one simulated stock Curves Sculpt stroke between F18 (start) and F19 (post-stroke update + stop)."""
    bl_idname = "bench.stock_watch"
    bl_label = "Bench Stock Watch"

    def invoke(self, context, _event):
        WATCH.update(start=None, end=None, done=False)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "F18" and event.value == "PRESS":
            WATCH["start"] = time.perf_counter()
            return {"RUNNING_MODAL"}
        if event.type == "F19" and event.value == "PRESS":
            context.view_layer.update()
            WATCH["end"] = time.perf_counter()
            WATCH["done"] = True
            return {"FINISHED"}
        return {"PASS_THROUGH"}


# -- Angelo ----------------------------------------------------------------------------------------------------------
def angelo_system(ground, roots):
    from angelo_agent import scatter_nodes, scatter_spec, scatter_system
    bpy.ops.mesh.primitive_ico_sphere_add(radius=SPACING / 2.0, location=(0.0, 0.0, -80.0))
    seed = bpy.context.active_object
    seed.name = "Seedling"
    layers = scatter_spec.check_layers([{"name": "Seedlings", "assets": [{"object": "Seedling"}],
                                         "density": ANGELO_DENSITY, "seed": 3}])
    made, radii = scatter_system.create(bpy.context, ground, layers, [[seed]])
    scatter_system.set_inputs(made, {"Density Scale": 0.0})
    mesh = made.data
    mesh.vertices.add(len(roots))
    mesh.vertices.foreach_set("co", roots.astype(np.float32).ravel())
    for name, kind, values in ((scatter_nodes.LAYER_ATTRIBUTE, "INT", np.zeros(len(roots), np.int32)),
                               ("angelo_asset", "INT", np.zeros(len(roots), np.int32)),
                               ("angelo_scale", "FLOAT", np.ones(len(roots), np.float32)),
                               ("id", "INT", np.arange(len(roots), dtype=np.int32))):
        attribute = mesh.attributes.get(name) or mesh.attributes.new(name, kind, "POINT")
        attribute.data.foreach_set("value", values)
    rotation = mesh.attributes.get("angelo_rotation") or mesh.attributes.new("angelo_rotation", "QUATERNION", "POINT")
    rotation.data.foreach_set("value", np.tile((1.0, 0.0, 0.0, 0.0), len(roots)).astype(np.float32))
    mesh.update()
    base_mesh = mesh.copy()
    base_mesh.use_fake_user = True
    REPORT["setup"]["angelo_radii"] = [float(r) for r in radii]
    REPORT["setup"]["spacing_m"] = 2.0 * float(radii[0])   # Two points of the layer meet at the sum of radii.
    return made, base_mesh


def reset_angelo(made, base_mesh):
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    old = made.data
    made.data = base_mesh.copy()
    if old is not base_mesh and old.users == 0:
        bpy.data.meshes.remove(old)
    bpy.context.view_layer.update()


def angelo_stroke(made, base_mesh, path, seed):
    reset_angelo(made, base_mesh)
    before = len(made.data.vertices)
    world = [(x, y, 60.0) for x, y, _z in path]
    start = time.perf_counter()
    result = bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", system=made.name, path=json.dumps(world), radius=RADIUS,
                                          strength=1.0, hardness=1.0, seed=seed)
    bpy.context.view_layer.update()
    total_ms = (time.perf_counter() - start) * 1e3
    after = len(made.data.vertices)
    added = after - before
    co = np.zeros(after * 3)
    made.data.vertices.foreach_get("co", co)
    receipt = json.loads(made["angelo_scatter_paint"]) if result == {"FINISHED"} else {}
    dab_count = int(receipt.get("dabs") or len(dabs(path)))
    ok = result == {"FINISHED"} and before == EXISTING and added > 0
    return {"ok": ok, "before": before, "after": after, "added": added, "dabs": dab_count,
            "total_ms": total_ms, "reach_m": reach(co.reshape(-1, 3)[before:], path)}


# -- Stock -----------------------------------------------------------------------------------------------------------
def stock_hair(ground, roots):
    bpy.ops.object.select_all(action="DESELECT")
    ground.select_set(True)
    bpy.context.view_layer.objects.active = ground
    bpy.ops.object.curves_empty_hair_add()
    hair = bpy.context.active_object
    curves = hair.data
    curves.add_curves([2] * len(roots))
    tips = roots + (0.0, 0.0, 0.3)
    points = np.empty((len(roots) * 2, 3), np.float32)
    points[0::2], points[1::2] = roots, tips
    curves.position_data.foreach_set("vector", points.ravel())
    base_curves = curves.copy()
    base_curves.use_fake_user = True
    bpy.ops.object.mode_set(mode="SCULPT_CURVES")
    for name in DENSITY_BRUSHES:
        try:
            bpy.ops.brush.asset_activate(asset_library_type="ESSENTIALS", relative_asset_identifier=(
                "brushes/essentials_brushes-curve_sculpt.blend/Brush/%s" % name))
        except RuntimeError:
            continue
        REPORT["setup"]["stock_brush"] = name
        break
    brush = bpy.context.tool_settings.curves_sculpt.brush
    if brush is None or brush.curves_sculpt_brush_type != "DENSITY":
        raise RuntimeError("no Density brush among the essentials: %r" % (brush and brush.name))
    settings = brush.curves_sculpt_settings
    settings.density_mode = "ADD"
    settings.minimum_distance = REPORT["setup"]["spacing_m"]
    brush.strength = 1.0
    brush.stroke_method = "SPACE"
    brush.spacing = max(1, int(round(DAB * 50.0)))   # % of diameter (0.3 radii = 15% of diameter).
    REPORT["setup"].update({
        "stock_density_mode": settings.density_mode,
        "stock_minimum_distance_m": float(settings.minimum_distance),
        "stock_add_attempts": int(settings.density_add_attempts),
        "stock_falloff_preset": getattr(brush, "curve_distance_falloff_preset", "UNKNOWN"),
        "stock_stroke_method": brush.stroke_method,
        "stock_spacing_pct": int(brush.spacing),
        "stock_strength": float(brush.strength),
    })
    return hair, base_curves, brush


def reset_stock(hair, base_curves, brush, size):
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    hair.select_set(True)
    bpy.context.view_layer.objects.active = hair
    old = hair.data
    hair.data = base_curves.copy()
    if old is not base_curves and old.users == 0:
        bpy.data.hair_curves.remove(old)
    bpy.ops.object.mode_set(mode="SCULPT_CURVES")
    unified = bpy.context.tool_settings.curves_sculpt.unified_paint_settings
    brush.size = unified.size = max(int(round(size)), 1)   # Diameter in pixels.
    bpy.context.view_layer.update()


def dispatch_stock_stroke(hair, base_curves, brush, path, size):
    reset_stock(hair, base_curves, brush, size)
    before = len(hair.data.curves)
    window, area, region, _space, rv3d = view_parts()
    pts = []
    for x, y, _z in dabs(path):
        px = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector((x, y, height(x, y))))
        if px is None or not (40.0 <= px.x <= region.width - 40.0 and 60.0 <= px.y <= region.height - 80.0):
            raise RuntimeError("dab (%s, %s) projected outside the unobstructed 3D view: %r" % (x, y, px))
        wx, wy = qa_hit.xy(qa_hit.RAW, region, px.x, px.y)
        pts.append((int(round(wx)), int(round(wy))))
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.bench.stock_watch("INVOKE_DEFAULT")
    sx, sy = pts[0]
    ex, ey = pts[-1]
    window.event_simulate(type="MOUSEMOVE", value="NOTHING", x=sx - 2, y=sy)
    window.event_simulate(type="MOUSEMOVE", value="NOTHING", x=sx, y=sy)
    window.event_simulate(type="F18", value="PRESS", x=sx, y=sy)
    window.event_simulate(type="LEFTMOUSE", value="PRESS", x=sx, y=sy)
    for x, y in pts[1:]:
        window.event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
    window.event_simulate(type="LEFTMOUSE", value="RELEASE", x=ex, y=ey)
    window.event_simulate(type="F19", value="PRESS", x=ex, y=ey)
    return before, len(pts)


def collect_stock_row(hair, before, input_events, path):
    after = len(hair.data.curves)
    added = after - before
    total_ms = ((WATCH["end"] - WATCH["start"]) * 1e3) if (WATCH["start"] is not None and WATCH["end"] is not None) else 0.0
    offsets = np.zeros(after + 1, np.int32)
    hair.data.curve_offset_data.foreach_get("value", offsets)
    positions = np.zeros(len(hair.data.points) * 3)
    hair.data.position_data.foreach_get("vector", positions)
    roots = positions.reshape(-1, 3)[offsets[before:-1]] if added > 0 else np.zeros((0, 3))
    ok = bool(WATCH["done"] and WATCH["start"] is not None and WATCH["end"] is not None
              and before == EXISTING and added > 0)
    return {"ok": ok, "before": before, "after": after, "added": added, "input_events": input_events,
            "total_ms": total_ms, "reach_m": reach(roots, path)}


def summary(rows):
    def stats(key):
        values = sorted(row[key] for row in rows)
        q = statistics.quantiles(values, n=4) if len(values) > 1 else [values[0]] * 3
        return {"median": round(statistics.median(values), 2), "p75": round(q[2], 2), "min": round(values[0], 2),
                "max": round(values[-1], 2)}
    return {"total_ms": stats("total_ms"), "before": stats("before"), "added": stats("added"),
            "reach_m": stats("reach_m"),
            "all_ok": bool(rows) and all(r["ok"] and r["added"] > 0 and r["before"] == EXISTING for r in rows)}


def finish(error=None):
    if error is not None:
        REPORT["error"] = error
        REPORT["success"] = False
    else:
        REPORT["summary"] = {side: summary(REPORT[side]) for side in ("angelo", "stock")}
        REPORT["success"] = bool(REPORT["summary"]["angelo"]["all_ok"] and REPORT["summary"]["stock"]["all_ok"])
    (OUT / "bench-scatter-paint-vs-stock.json").write_text(json.dumps(REPORT, indent=1, default=float),
                                                         encoding="utf-8")
    print("ANGELO_BENCH_SCATTER_PAINT", json.dumps(REPORT.get("summary") or {"error": REPORT.get("error")},
                                                   default=float), flush=True)
    if bpy.app.background:
        sys.exit(0 if REPORT["success"] else 1)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        phase = STATE["phase"]
        if phase == "init":
            win = bpy.context.window_manager.windows[0]
            # Dismiss any factory-startup splash popup so simulated clicks reach the 3D view.
            win.event_simulate(type="ESC", value="PRESS", x=10, y=10)
            win.event_simulate(type="ESC", value="RELEASE", x=10, y=10)
            if not hasattr(bpy.types, "ANGELO_OT_scatter_paint"):
                from angelo_agent import scatter_paint_ui, scatter_ui
                scatter_ui.register()
                scatter_paint_ui.register()
            if not hasattr(bpy.types, "BENCH_OT_stock_watch"):
                bpy.utils.register_class(BENCH_OT_stock_watch)
            ground, roots = terrain()
            made, base_mesh = angelo_system(ground, roots)
            hair, base_curves, brush = stock_hair(ground, roots)
            _win, _area, region, _space, rv3d = view_parts()
            a = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector((0.0, 20.0, 0.0)))
            b = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector((10.0, 20.0, 0.0)))
            per_metre = (b - a).length / 10.0
            paths = strokes()
            STATE.update(made=made, base_mesh=base_mesh, hair=hair, base_curves=base_curves, brush=brush,
                         size=2.0 * RADIUS * per_metre, per_metre=per_metre, paths=paths)
            queue = [("warm_angelo", -1, False, paths[0]), ("warm_stock", -1, False, paths[0])]
            for trial, path in enumerate(paths[1:]):
                order = ("angelo", "stock") if trial % 2 == 0 else ("stock", "angelo")
                for idx, side in enumerate(order):
                    queue.append((side, trial, idx == 0, path))
            STATE["queue"] = queue
            STATE["phase"] = "next"
            return 0.2
        if phase == "next":
            if not STATE["queue"]:
                finish()
                return None
            step = STATE["queue"].pop(0)
            STATE["current"] = step
            kind, trial, first, path = step
            if kind in ("warm_angelo", "angelo"):
                row = angelo_stroke(STATE["made"], STATE["base_mesh"], path, seed=trial + 2)
                if kind == "warm_angelo":
                    REPORT["setup"]["angelo_warm_up_added"] = row["added"]
                    REPORT["setup"]["angelo_warm_up_reach_m"] = round(row["reach_m"], 3)
                    if not row["ok"]:
                        raise RuntimeError("Angelo warm-up stroke failed: %r" % (row,))
                else:
                    row["trial"], row["first"] = trial, first
                    REPORT["angelo"].append(row)
                return 0.05
            before, dab_count = dispatch_stock_stroke(STATE["hair"], STATE["base_curves"], STATE["brush"],
                                                      path, STATE["size"])
            STATE.update(stock_before=before, stock_dabs=dab_count, dispatched_at=time.monotonic(),
                         phase="wait_stock")
            return 0.05
        if phase == "wait_stock":
            if not WATCH["done"]:
                if time.monotonic() - STATE["dispatched_at"] > STOCK_TIMEOUT_S:
                    raise TimeoutError("stock Curves Sculpt modal stroke timed out")
                return 0.05
            kind, trial, first, path = STATE["current"]
            row = collect_stock_row(STATE["hair"], STATE["stock_before"], STATE["stock_dabs"], path)
            if kind == "warm_stock":
                if not row["ok"] or row["reach_m"] <= 0.0:
                    raise RuntimeError("stock calibration stroke failed: %r" % (row,))
                STATE["size"] *= RADIUS / row["reach_m"]
                REPORT["setup"].update({
                    "pixels_per_metre": round(STATE["per_metre"], 3),
                    "stock_size_px": round(STATE["size"], 2),
                    "stock_warm_up_added": row["added"],
                    "stock_warm_up_reach_m": round(row["reach_m"], 3),
                })
            else:
                row["trial"], row["first"] = trial, first
                REPORT["stock"].append(row)
            STATE["phase"] = "next"
            return 0.05
    except Exception:
        finish(traceback.format_exc())
        return None
    return 0.05


def main():
    if bpy.app.background or not getattr(bpy.app, "use_event_simulate", False):
        finish("stock sculpt_curves.brush_stroke requires a windowed run with --enable-event-simulate")
        return
    # Load factory settings BEFORE registering the nonpersistent timer (factory reload clears nonpersistent timers).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.app.timers.register(tick, first_interval=0.5)


main()
