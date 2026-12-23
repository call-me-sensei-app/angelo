# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Use isolated window events to paint across a curved, tapered strand among coincident UVs."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import traceback

import addon_utils
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector
import numpy as np

from angelo_agent import hair_sculpt_draw, hair_texture_ops as paint, live_windows, product_env
import qa_boot

OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(exist_ok=True, parents=True)
REPORT = OUT / "hair-texture-gui.json"
state = {"phase": "start", "success": False, "checks": []}
product_env.clear("DISABLE_DEFAULT_CHAT")
bpy.context.preferences.use_preferences_save = False


def check(message, value):
    assert value, message
    state["checks"].append(message)


def view():
    win = live_windows.windows(bpy.context.window_manager)[0]
    area = live_windows.largest_area(win)
    return win, area, next(r for r in area.regions if r.type == "WINDOW")


def point(i, u, v):
    a = i - 2
    x = a * (0.36 + 0.28 * math.sin(v * 2.6)) + (0.28 + 0.05 * a) * math.sin(6 * v - 0.4)
    width = (0.78 - abs(a) * 0.12) * (0.03 + 0.97 * (1 - v ** 3) ** 0.7)
    return (x + (u - 0.5) * width, 1.9 - 0.08 * abs(a) - v * (3.7 - abs(a) * 0.37), -abs(a) * 0.12)


def build():
    for ob in list(bpy.context.scene.objects):
        ob.hide_set(True)
    mesh = bpy.data.meshes.new("Tapered locks")
    verts, faces, uvs = [], [], []
    for i in range(5):
        for k in range(41):
            p = len(verts)
            verts.extend(point(i, u, k / 40) for u in (0, 1))
            if k:
                faces.append((p - 2, p, p + 1, p - 1))
                uvs.extend([(0, (k - 1) / 40), (0, k / 40), (1, k / 40), (1, (k - 1) / 40)])
    mesh.from_pydata(verts, [], faces)
    uv = mesh.uv_layers.new()
    for lp, pair in zip(uv.uv, uvs):
        lp.vector = pair
    obj = bpy.data.objects.new("Tapered locks", mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    space = bpy.context.space_data
    space.overlay.show_overlays = False
    space.region_3d.view_perspective = "ORTHO"
    space.region_3d.view_rotation = (1, 0, 0, 0)
    space.region_3d.view_location = (0.65, 0, 0)
    space.region_3d.view_distance = 5.2
    space.region_3d.update()
    bpy.ops.angelo.hair_texture_show()
    bpy.ops.angelo.hair_texture_layer("EXEC_DEFAULT", action="ADD", layer_type="GRADIENT",
                                    layer="Violet", color=(0.035, 0.012, 0.12, 1),
                                    end_color=(0.40, 0.11, 0.74, 1), variation=0.45, seed=29)
    bpy.ops.angelo.hair_texture_layer("EXEC_DEFAULT", action="ADD", layer_type="MARKS", layer="Tips")


def send(kind, value, u, v):
    win, area, region = view()
    co = location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector(point(2, u, v)))
    win.event_simulate(type=kind, value=value, x=round(co.x + region.x), y=round(co.y + region.y))


def drag(points, cancel=False):
    win, area, region = view()
    with bpy.context.temp_override(window=win, area=area, region=region):
        assert "RUNNING_MODAL" in bpy.ops.angelo.hair_texture_draw("INVOKE_DEFAULT")
    send("MOUSEMOVE", "NOTHING", *points[0])
    send("LEFTMOUSE", "PRESS", *points[0])
    yield 0.12
    for uv in points[1:]:
        send("MOUSEMOVE", "NOTHING", *uv)
        yield 0.045
    if cancel:
        send("ESC", "PRESS", *points[-1])
        send("ESC", "RELEASE", *points[-1])
    send("LEFTMOUSE", "RELEASE", *points[-1])
    yield 0.3
    send("ESC", "PRESS", *points[-1])
    send("ESC", "RELEASE", *points[-1])
    yield 0.3


def texture():
    mat = bpy.data.objects["Tapered locks"].active_material
    image = next(node.image for node in mat.node_tree.nodes if node.get(paint.TEXTURE))
    result = np.empty((image.size[1], image.size[0], 4), dtype=np.float32)
    image.pixels.foreach_get(result.ravel())
    return result


def run():
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    while not qa_boot.started():
        yield 0.1
    win, area, region = view()
    state["phase"] = "sidebar"
    with bpy.context.temp_override(window=win, area=area, region=region):
        build()
    yield 1.2
    ui = next(r for r in area.regions if r.type == "UI")
    check("Hair tab opened", area.spaces.active.show_region_ui and ui.active_panel_category == "Hair")
    before = texture()
    state["phase"] = "fill"
    brush = bpy.context.window_manager.angelo_hair_brush
    brush.color = (1, 0.28, 0.09, 1)
    brush.mode = "TIP"
    points = [(0.07, 0.46), (0.28, 0.58), (0.54, 0.37), (0.74, 0.60), (0.95, 0.47)]
    yield from drag(points, cancel=True)
    check("cancel preserved all pixels", np.array_equal(before, texture()))
    yield from drag(points)
    after = texture()
    check("paint confined to central lock", np.array_equal(after[:, :512], before[:, :512])
          and np.array_equal(after[:, 768:], before[:, 768:]) and np.array_equal(after[512:], before[512:]))
    check("fill reached both edges", (after[452, 514:766, 0] > 0.98).all())
    state["phase"] = "clip"
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.angelo.hair_texture_layer("EXEC_DEFAULT", action="ADD", layer_type="MARKS", layer="Light")
        bpy.ops.angelo.hair_texture_layer("EXEC_DEFAULT", action="ANCHOR", anchor="Tips")
    brush.mode, brush.radius, brush.color = "LINE", 0.10, (1.0, 0.88, 0.42, 1)
    yield from drag([(0.55, v) for v in (0.30, 0.40, 0.51, 0.62, 0.74, 0.83)])
    result = texture()
    check("brush clipped by anchor", np.array_equal(result[:170], after[:170])
          and result[322, 650, 1] > 0.8)
    check("released draw handlers", not hair_sculpt_draw._ACTIVE_DRAW_HANDLES)
    yield 1.0
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / "hair-texture.png"))
        bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "hair-texture-demo.blend"), copy=True)
    state.update(phase="complete", success=True)


steps = run()


def tick():
    try:
        return next(steps)
    except StopIteration:
        print("ANGELO_HAIR_TEXTURE_GUI_OK")
    except Exception:
        state["error"] = traceback.format_exc()
        traceback.print_exc()
    REPORT.write_text(json.dumps(state, indent=2))
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=0.25)
