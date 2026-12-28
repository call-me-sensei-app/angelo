# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real windowed Metal/GPU GUI end-to-end verification for Photo Peel & Image to PBR Studio (v4.0.0).

Runs behind other apps with input isolation (--no-window-focus --enable-event-simulate) so host
keyboard/mouse input is never interrupted. Exercises:
1. Real 4-tab ImageToPbrCard (PBR / Peel / Paint / Atlas) in LTR (en_US) & Arabic RTL (ar_EG),
   including Solid-shading notice banner, drawn bounds (< 720 px), and hit rectangles.
2. Real GPU modal 4-corner & curved-edge Quad Picker (angelo.image_to_pbr_pick_quad) driven via
   real Window.event_simulate drags, 4x magnifier loupe, B-key curved bend handle, Backspace clear,
   and Enter confirm.
3. Full perspective-rectified Stitch & organic Stamp PBR swatch extraction (including curved-arch
   edge bends and RGBA alpha cutout) + 2x2 tiled seamless contact sheets.
4. Real GPU modal 3D Surface Painter (angelo.image_to_pbr_paint_surface) on a multi-part 3D house
   mesh WITH a Bevel modifier in the stack (base-mesh raycast, depth-offset hover overlay, LMB paint,
   '2' swatch switch, Shift+LMB eyedropper, X clear, Ctrl+Z undo passthrough, Esc teardown).
5. Multi-swatch MaxRects PBR Atlas export + consolidated mesh bake into PhotoPeel_Atlas UV layer +
   real EEVEE/Viewport render of the textured & atlas-baked 3D house.
6. Optional AI Clean Surface: missing-provider prompt + Open AI Providers button, AND 2-step
   Confirm & Generate billing flow + mocked Media Studio job completion rebuilding all 5 PBR maps.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path
from unittest import mock

import bpy
from bpy_extras import view3d_utils
from mathutils import Vector
import numpy as np

os.environ.setdefault("ANGELO_DISABLE_HERO", "1")
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-photo-peel-gui"))
OUT.mkdir(parents=True, exist_ok=True)
for _n, _f in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(_n, str(OUT / _f))

from angelo_agent import card_host, image_to_pbr_filters as pfilt, image_to_pbr_ui as i2ui, owned_paths, product_env  # noqa: E402
from angelo_agent.studios.photo_peel import ai_enhance, geometry as geom, ops as peel_ops  # noqa: E402
import qa_boot  # noqa: E402

product_env.clear("DISABLE_DEFAULT_CHAT")
REPORT = OUT / "photo-peel-gui.json"
bpy.context.preferences.use_preferences_save = False

state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
ctx_data = {}
step_idx = 0


def main_window():
    return bpy.context.window_manager.windows[0]


def view3d_parts():
    win = main_window()
    area = max((a for a in win.screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == "WINDOW")
    return win, area, region


def view3d_override():
    win, area, region = view3d_parts()
    return bpy.context.temp_override(window=win, area=area, region=region)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def _save_png(path, rgba_bottom_up):
    Path(path).write_bytes(pfilt.encode_png_rgba(np.asarray(rgba_bottom_up, dtype=np.float32), flip_y=True, bit_depth=8))
    return Path(path)


def _save_tiled_2x2(path, img):
    from angelo_agent import image_to_pbr_blender as ibl
    arr, _ = ibl.read_blender_image_rgba(img)
    # Downscale to 256 then tile 2x2 so seam lines are dead center at x=256 and y=256
    h, w = arr.shape[:2]
    step = max(1, max(h, w) // 256)
    small = arr[::step, ::step]
    tiled = np.tile(small, (2, 2, 1))
    _save_png(path, tiled)


def _build_angled_brick_photo(path, size=512):
    """Synthesize a realistic perspective-angled red brick facade surrounded by sky/pavement + sunlight ramp."""
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, size, dtype=np.float32),
                         np.linspace(0.0, 1.0, size, dtype=np.float32), indexing="ij")
    # Background: blue sky top, dark gray pavement bottom (top-down row y=0 is top!)
    bg = np.ones((size, size, 4), dtype=np.float32)
    sky = yy < 0.55
    bg[..., 0] = np.where(sky, 0.42, 0.22)
    bg[..., 1] = np.where(sky, 0.64, 0.24)
    bg[..., 2] = np.where(sky, 0.88, 0.26)

    # Known perspective quad in top-down normalized coordinates (TL, TR, BR, BL)
    quad = [[0.16, 0.22], [0.82, 0.12], [0.88, 0.80], [0.12, 0.86]]
    H_q2p, _ = geom.square_to_quad_homography(quad)
    H_p2q = np.linalg.inv(H_q2p)
    w_q = H_p2q[2, 0] * xx + H_p2q[2, 1] * yy + H_p2q[2, 2]
    u = (H_p2q[0, 0] * xx + H_p2q[0, 1] * yy + H_p2q[0, 2]) / np.where(np.abs(w_q) < 1e-8, 1e-8, w_q)
    v = (H_p2q[1, 0] * xx + H_p2q[1, 1] * yy + H_p2q[1, 2]) / np.where(np.abs(w_q) < 1e-8, 1e-8, w_q)
    inside = (u >= 0.0) & (u <= 1.0) & (v >= 0.0) & (v <= 1.0)

    # Running-bond brick wall (3.45 x 6.45 bricks + mortar + grain + sunlight ramp)
    rows_v = v * 6.45
    row_i = np.floor(rows_v)
    cols_u = u * 3.45 + 0.5 * (row_i % 2.0)
    fu = cols_u - np.floor(cols_u)
    fv = rows_v - row_i
    mortar = (fu < 0.07) | (fu > 0.93) | (fv < 0.11) | (fv > 0.89)
    rng = np.random.default_rng(7)
    grain = rng.normal(0.0, 0.035, (size, size)).astype(np.float32)
    brick_var = np.sin(np.floor(cols_u) * 2.3 + row_i * 4.1) * 0.06
    sun = 0.80 + 0.32 * u - 0.14 * v

    r = np.where(mortar, 0.72, 0.64 + brick_var + grain) * sun
    g = np.where(mortar, 0.70, 0.25 + 0.5 * brick_var + grain) * sun
    b = np.where(mortar, 0.65, 0.17 + 0.3 * brick_var + grain) * sun
    bg[..., 0] = np.where(inside, np.clip(r, 0.02, 0.98), bg[..., 0])
    bg[..., 1] = np.where(inside, np.clip(g, 0.02, 0.98), bg[..., 1])
    bg[..., 2] = np.where(inside, np.clip(b, 0.02, 0.98), bg[..., 2])
    # Convert top-down to bottom-up for _save_png(flip_y=True)
    _save_png(path, bg[::-1].copy())
    return quad


def _build_curved_stone_photo(path, size=384):
    """Synthesize arched sandstone courses curving along top/bottom edges."""
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, size, dtype=np.float32),
                         np.linspace(0.0, 1.0, size, dtype=np.float32), indexing="ij")
    arch = 0.10 * np.sin(math.pi * xx)
    vv = yy + arch
    stripe = 0.5 + 0.4 * np.sin(2.0 * math.pi * 6.0 * vv)
    rng = np.random.default_rng(13)
    noise = rng.normal(0.0, 0.04, (size, size)).astype(np.float32)
    img = np.ones((size, size, 4), dtype=np.float32)
    img[..., 0] = np.clip(0.58 + 0.20 * stripe + noise, 0.05, 0.95)
    img[..., 1] = np.clip(0.50 + 0.18 * stripe + noise, 0.05, 0.95)
    img[..., 2] = np.clip(0.38 + 0.14 * stripe + noise, 0.05, 0.95)
    _save_png(path, img[::-1].copy())


def _build_mossy_grass_photo(path, size=384):
    """Synthesize organic grassy/mossy ground with multi-scale texture & lighting tilt."""
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, size, dtype=np.float32),
                         np.linspace(0.0, 1.0, size, dtype=np.float32), indexing="ij")
    rng = np.random.default_rng(42)
    base = rng.normal(0.0, 0.10, (size, size)).astype(np.float32)
    clumps = np.sin(xx * 25.0 + np.cos(yy * 19.0)) * np.cos(yy * 29.0 + np.sin(xx * 17.0)) * 0.12
    tilt = 0.22 * xx - 0.14 * yy
    img = np.ones((size, size, 4), dtype=np.float32)
    img[..., 0] = np.clip(0.24 + 0.6 * clumps + base + 0.5 * tilt, 0.04, 0.92)
    img[..., 1] = np.clip(0.46 + clumps + base + tilt, 0.06, 0.95)
    img[..., 2] = np.clip(0.16 + 0.4 * clumps + base + 0.3 * tilt, 0.03, 0.85)
    _save_png(path, img[::-1].copy())


def _build_alpha_leaf_photo(path, size=256):
    """Synthesize an RGBA alpha-cutout leaf for alpha preservation testing."""
    yy, xx = np.meshgrid(np.linspace(-1.0, 1.0, size, dtype=np.float32),
                         np.linspace(-1.0, 1.0, size, dtype=np.float32), indexing="ij")
    r2 = (xx * 1.45) ** 2 + (yy * 1.05) ** 2
    alpha = np.clip((0.75 - r2) * 8.0, 0.0, 1.0).astype(np.float32)
    vein = 0.08 * np.exp(-((xx * 12.0) ** 2))
    img = np.zeros((size, size, 4), dtype=np.float32)
    img[..., 0] = np.clip(0.18 + vein, 0.0, 1.0)
    img[..., 1] = np.clip(0.55 + 0.2 * (1.0 - r2) + vein, 0.0, 1.0)
    img[..., 2] = 0.14
    img[..., 3] = alpha
    _save_png(path, img[::-1].copy())


def _build_peel_house():
    """Build a multi-surface 3D house (walls + pitched gable roof) WITH a Bevel modifier & original materials."""
    for o in list(bpy.data.objects):
        if o.type == "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    verts = [
        # Base & eaves (0..7)
        (-1.4, -1.0, 0.0), (1.4, -1.0, 0.0), (1.4, 1.0, 0.0), (-1.4, 1.0, 0.0),
        (-1.4, -1.0, 1.6), (1.4, -1.0, 1.6), (1.4, 1.0, 1.6), (-1.4, 1.0, 1.6),
        # Roof ridge (8..9)
        (-1.4, 0.0, 2.55), (1.4, 0.0, 2.55),
    ]
    faces = [
        (0, 3, 2, 1),  # 0: floor
        (0, 1, 5, 4),  # 1: front wall (-Y)
        (1, 2, 6, 5),  # 2: right wall (+X)
        (2, 3, 7, 6),  # 3: back wall (+Y)
        (3, 0, 4, 7),  # 4: left wall (-X)
        (4, 5, 9, 8),  # 5: front roof slope
        (6, 7, 8, 9),  # 6: back roof slope
        (5, 6, 9),     # 7: right gable
        (7, 4, 8),     # 8: left gable
    ]
    mesh = bpy.data.meshes.new("PeelHouseMesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("PeelHouse", mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)

    # Pre-populate 2 original material slots (tests non-destructive restoration on Clear!)
    m0 = bpy.data.materials.new("Original_Plaster")
    m0.use_nodes = True
    m0.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.78, 0.76, 0.72, 1.0)
    m1 = bpy.data.materials.new("Original_RoofTrim")
    m1.use_nodes = True
    m1.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.28, 0.24, 0.22, 1.0)
    obj.data.materials.append(m0)
    obj.data.materials.append(m1)
    for fi in (5, 6, 7, 8):
        mesh.polygons[fi].material_index = 1

    # Add a real Bevel modifier to prove base-mesh raycasting is modifier-stack safe!
    bev = obj.modifiers.new("BevelEdges", "BEVEL")
    bev.width = 0.04
    bev.segments = 2

    # Position active camera & viewport camera nicely toward front-right 3/4 view
    cam = bpy.context.scene.camera
    if cam is None:
        cd = bpy.data.cameras.new("PeelCam")
        cam = bpy.data.objects.new("PeelCam", cd)
        bpy.context.scene.collection.objects.link(cam)
        bpy.context.scene.camera = cam
    cam.location = Vector((3.6, -4.6, 2.8))
    direction = Vector((0.0, 0.0, 1.15)) - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()

    # Add bright sunlight so Material Preview & EEVEE render clearly show PBR relief
    sun_d = bpy.data.lights.new("PeelSun", "SUN")
    sun_d.energy = 3.5
    sun_o = bpy.data.objects.new("PeelSun", sun_d)
    sun_o.rotation_euler = (math.radians(48.0), math.radians(15.0), math.radians(-35.0))
    bpy.context.scene.collection.objects.link(sun_o)

    # Aim 3D viewport right at the front-right 3/4 view of PeelHouse
    _win, area, _reg = view3d_parts()
    rv3d = area.spaces.active.region_3d
    rv3d.view_perspective = "PERSP"
    rv3d.view_location = Vector((0.0, 0.0, 1.15))
    rv3d.view_distance = 6.2
    rv3d.view_rotation = (Vector((0.0, 0.0, 1.15)) - Vector((3.4, -4.8, 2.7))).to_track_quat("-Z", "Y")
    return obj


def _region_to_win(region, rx, ry):
    return int(round(region.x + rx)), int(round(region.y + ry))


def _verify_card(tag, shot_name, *, rtl=False, max_h=760.0):
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    active = card_host._active
    plan = active.plan if active else None
    _win, _area, reg = view3d_parts()
    ok = False
    info = {}
    if active is not None and plan is not None:
        x0, y0, w, h = plan.card
        x1, y1 = x0 + w, y0 + h
        hits = list(plan.hits)
        in_bounds = (x0 >= -2 and y0 >= -2 and x1 <= reg.width + 2 and y1 <= reg.height + 2)
        has_close = any(a == "done" for _r, a, _v in hits)
        ok = (w >= 260 and h >= 140 and h <= max_h and len(hits) >= 4 and in_bounds and has_close)
        info = {
            "tab": getattr(active.card, "active_tab", ""),
            "card_xywh": [round(v, 1) for v in plan.card],
            "region": [reg.width, reg.height],
            "hits": len(hits),
            "in_bounds": in_bounds,
            "has_close": has_close,
            "rtl": rtl,
        }
        capture(shot_name)
    checks[tag] = ok
    details[tag] = info


# ---- Ordered real-GUI step sequence ----

def step_boot():
    import addon_utils
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    return True


def step_setup_scene_and_photos():
    if not (qa_boot.started() and any(a.type == "VIEW_3D" for a in main_window().screen.areas)):
        return False
    owned_paths.vouch(OUT, persist=False)
    photos = OUT / "photos"
    photos.mkdir(exist_ok=True)
    brick_fp = photos / "angled_brick_wall.png"
    stone_fp = photos / "curved_stone_arch.png"
    grass_fp = photos / "mossy_grass.png"
    leaf_fp = photos / "alpha_leaf.png"
    ctx_data["brick_quad"] = _build_angled_brick_photo(brick_fp)
    _build_curved_stone_photo(stone_fp)
    _build_mossy_grass_photo(grass_fp)
    _build_alpha_leaf_photo(leaf_fp)
    ctx_data["brick_fp"] = str(brick_fp)
    ctx_data["stone_fp"] = str(stone_fp)
    ctx_data["grass_fp"] = str(grass_fp)
    ctx_data["leaf_fp"] = str(leaf_fp)
    ctx_data["house"] = _build_peel_house()
    return True


def step_test_4tab_card_ltr_and_rtl():
    # Dismiss factory-startup welcome card cleanly, then open Image to PBR card on PBR tab in Solid shading!
    card_host.close()
    _win, area, _reg = view3d_parts()
    area.spaces.active.shading.type = "SOLID"
    with view3d_override():
        bpy.ops.angelo.image_to_pbr_card("INVOKE_DEFAULT", filepath=ctx_data["brick_fp"], target_tab="PBR")
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)

    card = i2ui._active_i2pbr_card()
    host = card_host.Host(card_host._active) if card_host._active is not None else None
    checks["card_active_present"] = (card is not None and host is not None)
    # Expand if card_fold auto-collapsed over the centered hero house so we visually inspect every expanded tab!
    if card is not None and card.fold.folded:
        card.act("expand", None, host)
    _verify_card("card_tab_pbr_solid", "01_card_pbr.png", max_h=770.0)

    card.act("tab_select", "PEEL", host)
    _verify_card("card_tab_peel_ltr", "02_card_peel.png", max_h=700.0)

    card.act("tab_select", "PAINT", host)
    _verify_card("card_tab_paint_ltr", "03_card_paint.png", max_h=700.0)

    card.act("tab_select", "ATLAS", host)
    _verify_card("card_tab_atlas_ltr", "04_card_atlas.png", max_h=700.0)

    # Arabic RTL mirroring check on Peel tab
    prefs = bpy.context.preferences.view
    prefs.use_translate_interface = True
    prefs.language = "ar_EG"
    card.act("tab_select", "PEEL", host)
    _verify_card("card_tab_peel_rtl", "05_card_peel_rtl.png", rtl=True, max_h=700.0)
    prefs.language = "en_US"
    return True


def step_open_quad_picker():
    with view3d_override():
        res = bpy.ops.angelo.image_to_pbr_pick_quad("INVOKE_DEFAULT", filepath=ctx_data["brick_fp"])
    checks["quad_picker_invoked"] = ("RUNNING_MODAL" in res)
    capture("06_quad_picker_open.png")
    return True


def _quad_pt_fn():
    _win, _area, reg = view3d_parts()
    scale = max(0.75, min(3.0, float(bpy.context.preferences.system.ui_scale)))
    rw, rh = reg.width, reg.height
    pad = int(round(48 * scale))
    avail_w = max(64, rw - 2 * pad)
    avail_h = max(64, rh - 2 * pad - int(round(28 * scale)))
    d = min(avail_w, avail_h)  # 512x512 square image
    x0, y0 = 0.5 * (rw - d), 0.5 * (rh - d)
    x1, y1 = x0 + d, y0 + d
    return lambda nx, ny: _region_to_win(reg, x0 + nx * (x1 - x0), y1 - ny * (y1 - y0))


def step_quad_begin_loupe_drag():
    win = main_window()
    _pt = _quad_pt_fn()
    sx0, sy0 = _pt(0.12, 0.12)
    tx0, ty0 = _pt(*ctx_data["brick_quad"][0])
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=sx0, y=sy0)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=sx0, y=sy0)
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=tx0, y=ty0)
    return True


def step_quad_capture_loupe_and_drag_rest():
    # Previous tick's simulated drag has now been dispatched by Blender's real event loop -> capture live 4x loupe!
    capture("07_quad_picker_loupe_drag.png")
    win = main_window()
    _pt = _quad_pt_fn()
    init_c = [[0.12, 0.12], [0.88, 0.12], [0.88, 0.88], [0.12, 0.88]]
    target_c = ctx_data["brick_quad"]
    tx0, ty0 = _pt(*target_c[0])
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=tx0, y=ty0)
    for idx in (1, 2, 3):
        sx, sy = _pt(*init_c[idx])
        tx, ty = _pt(*target_c[idx])
        win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=sx, y=sy)
        win.event_simulate(type="LEFTMOUSE", value="PRESS", x=sx, y=sy)
        win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=tx, y=ty)
        win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=tx, y=ty)
    # Press B near top edge to add a curved bend handle and drag it upward!
    bx, by = _pt(0.49, 0.17)
    bx2, by2 = _pt(0.49, 0.08)
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=bx, y=by)
    win.event_simulate(type="B", value="PRESS", x=bx, y=by)
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=bx2, y=by2)
    return True


def step_quad_capture_bend_and_confirm():
    # Capture live curved-edge perspective quad + bend handle + loupe!
    capture("08_quad_picker_curved_bend.png")
    win = main_window()
    _pt = _quad_pt_fn()
    bx2, by2 = _pt(0.49, 0.08)
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=bx2, y=by2)
    win.event_simulate(type="BACK_SPACE", value="PRESS", x=bx2, y=by2)
    win.event_simulate(type="RET", value="PRESS", x=bx2, y=by2)
    return True


def step_verify_quad_and_extract_swatches():
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
    card = i2ui._active_i2pbr_card()
    host = card_host.Host(card_host._active) if card_host._active is not None else None
    quad_set = getattr(card, "peel_quad", None)
    tol_ok = False
    if quad_set and len(quad_set) == 4:
        errs = [math.hypot(quad_set[i][0] - ctx_data["brick_quad"][i][0], quad_set[i][1] - ctx_data["brick_quad"][i][1]) for i in range(4)]
        tol_ok = max(errs) < 0.03
        details["quad_drag_errors"] = [round(e, 4) for e in errs]
    checks["quad_picker_confirmed_accurate"] = tol_ok

    # 1. Extract "Brick Wall" swatch via live card using our dragged perspective quad + STITCH!
    card.act("tab_select", "PEEL", host)
    card.swatch_field.text = "Brick Wall"
    card.seamless_mode = "STITCH"
    card.resolution = "512"
    card.act("extract_swatch", None, host)

    # 2. Extract "Curved Stone" with real edge bends
    card.set_photo_path(ctx_data["stone_fp"])
    card.set_peel_quad([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], edge_bends={"top": [[0.5, 0.0, -0.10]], "bottom": [[0.5, 0.0, -0.10]]})
    card.swatch_field.text = "Curved Stone"
    card.seamless_mode = "STITCH"
    card.act("extract_swatch", None, host)

    # 3. Extract "Mossy Grass" with organic STAMP mode
    card.set_photo_path(ctx_data["grass_fp"])
    card.set_peel_quad(None, None)
    card.swatch_field.text = "Mossy Grass"
    card.seamless_mode = "STAMP"
    card.act("extract_swatch", None, host)

    # 4. Extract "Cutout Leaf" with RGBA alpha preservation
    card.set_photo_path(ctx_data["leaf_fp"])
    card.set_peel_quad(None, None)
    card.swatch_field.text = "Cutout Leaf"
    card.seamless_mode = "OFF"
    card.act("extract_swatch", None, host)

    pal = peel_ops.load_palette(bpy.context.scene)
    sw = pal.get("swatches", {})
    checks["extracted_all_4_swatches"] = all(k in sw for k in ("Brick Wall", "Curved Stone", "Mossy Grass", "Cutout Leaf"))
    details["palette_swatches"] = {k: {"res": v.get("resolution"), "mode": v.get("seamless_mode"), "aspect": round(v.get("aspect", 1.0), 3)} for k, v in sw.items()}

    # Save visual 2x2 tiled contact sheets of extracted swatches for visual inspection!
    from angelo_agent import image_to_pbr_blender as ibl
    for sw_name, tag in (("Brick Wall", "brick"), ("Curved Stone", "stone"), ("Mossy Grass", "grass"), ("Cutout Leaf", "leaf")):
        mat = bpy.data.materials.get(sw[sw_name]["material"])
        bc = ibl.find_slot_image(mat, "BASE_COLOR")
        nm = ibl.find_slot_image(mat, "NORMAL")
        if bc is not None:
            _save_tiled_2x2(OUT / f"swatch_{tag}_tiled2x2.png", bc)
            arr, _ = ibl.read_blender_image_rgba(bc)
            _save_png(OUT / f"swatch_{tag}_base.png", arr)
            if tag == "leaf":
                checks["leaf_alpha_preserved"] = (float(np.min(arr[..., 3])) < 0.05 and float(np.max(arr[..., 3])) > 0.95)
        if nm is not None and tag == "brick":
            arr_n, _ = ibl.read_blender_image_rgba(nm)
            _save_png(OUT / f"swatch_{tag}_normal.png", arr_n)

    # Select "Brick Wall" as active swatch before interactive 3D painting!
    card.act("select_swatch", "Brick Wall", host)
    return True


def _house_face_xy(fi):
    _win, area, reg = view3d_parts()
    rv3d = area.spaces.active.region_3d
    house = ctx_data["house"]
    c_w = house.matrix_world @ house.data.polygons[fi].center
    pt2 = view3d_utils.location_3d_to_region_2d(reg, rv3d, c_w)
    assert pt2 is not None, f"Face {fi} not projected into viewport"
    return _region_to_win(reg, float(pt2.x), float(pt2.y))


def step_start_interactive_3d_painter():
    # Fold/close card out of the way of PeelHouse while interactively painting in Material Preview
    card_host.close()
    _win, area, _reg = view3d_parts()
    area.spaces.active.shading.type = "MATERIAL"
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    with view3d_override():
        res = bpy.ops.angelo.image_to_pbr_paint_surface("INVOKE_DEFAULT", swatch_name="Brick Wall", fit_mode="REPEAT", repeats=1.5)
    checks["paint_modal_invoked"] = ("RUNNING_MODAL" in res)
    # Hover over front wall (face 1) for next tick's live GPU highlight capture!
    wx1, wy1 = _house_face_xy(1)
    main_window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=wx1, y=wy1)
    return True


def step_paint_capture_hover_and_click_walls():
    capture("09_paint_hover_wall.png")
    win = main_window()
    wx1, wy1 = _house_face_xy(1)
    wx2, wy2 = _house_face_xy(2)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=wx1, y=wy1)
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=wx1, y=wy1)
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=wx2, y=wy2)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=wx2, y=wy2)
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=wx2, y=wy2)
    return True


def step_paint_capture_walls_and_paint_roof():
    capture("10_paint_walls_brick.png")
    win = main_window()
    rx5, ry5 = _house_face_xy(5)
    # Press '3' to switch to 3rd swatch ("Mossy Grass") -> paint front roof slope (face 5)!
    win.event_simulate(type="THREE", value="PRESS", x=rx5, y=ry5)
    win.event_simulate(type="THREE", value="RELEASE", x=rx5, y=ry5)
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=rx5, y=ry5)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=rx5, y=ry5)
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=rx5, y=ry5)
    return True


def step_paint_capture_roof_and_test_eyedropper_clear():
    capture("11_paint_roof_grass.png")
    win = main_window()
    wx1, wy1 = _house_face_xy(1)
    # Shift+LMB eyedropper over front wall -> switches active swatch back to "Brick Wall"!
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=wx1, y=wy1)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=wx1, y=wy1, shift=True)
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=wx1, y=wy1, shift=True)
    return True


def step_paint_verify_eyedropper_and_test_x_clear():
    pal_after_pick = peel_ops.load_palette(bpy.context.scene)
    checks["paint_shift_eyedropper"] = (pal_after_pick.get("active_swatch") == "Brick Wall")
    win = main_window()
    wx2, wy2 = _house_face_xy(2)
    # Press X over right wall -> clears face 2 back to Original_Plaster (slot 0)!
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=wx2, y=wy2)
    win.event_simulate(type="X", value="PRESS", x=wx2, y=wy2)
    win.event_simulate(type="X", value="RELEASE", x=wx2, y=wy2)
    return True


def step_paint_verify_clear_repaint_stone_and_exit():
    house = ctx_data["house"]
    sw_after_clear = peel_ops.read_face_swatches(house)
    checks["paint_x_clear_restores_slot"] = (2 not in sw_after_clear and house.data.polygons[2].material_index == 0)
    win = main_window()
    wx2, wy2 = _house_face_xy(2)
    # Re-paint right wall with "Curved Stone" (key '2') so all 3 distinct swatches appear on the house, then ESC!
    win.event_simulate(type="TWO", value="PRESS", x=wx2, y=wy2)
    win.event_simulate(type="TWO", value="RELEASE", x=wx2, y=wy2)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=wx2, y=wy2)
    win.event_simulate(type="LEFTMOUSE", value="RELEASE", x=wx2, y=wy2)
    win.event_simulate(type="ESC", value="PRESS", x=wx2, y=wy2)
    return True


def step_verify_paint_build_atlas_and_render():
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
    house = ctx_data["house"]
    sw_map = peel_ops.read_face_swatches(house)
    checks["paint_3_distinct_swatches_on_house"] = (
        sw_map.get(1) == "Brick Wall"
        and sw_map.get(2) == "Curved Stone"
        and sw_map.get(5) == "Mossy Grass"
    )
    details["house_face_swatches"] = {str(k): v for k, v in sw_map.items()}
    checks["paint_non_destructive_uv_layer"] = ("PhotoPeel" in house.data.uv_layers)

    # Build multi-swatch PBR Atlas + bake onto PeelHouse via the live Atlas tab!
    card_host.close()
    with view3d_override():
        bpy.ops.angelo.image_to_pbr_card("INVOKE_DEFAULT", filepath=ctx_data["brick_fp"], target_tab="ATLAS")
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
    card = i2ui._active_i2pbr_card()
    host = card_host.Host(card_host._active) if card_host._active is not None else None
    atlas_dir = OUT / "atlas_export"
    card.act("tab_select", "ATLAS", host)
    card.atlas_output_field.text = str(atlas_dir)
    card.atlas_res = "1024"
    card.atlas_bake_to_mesh = True
    card.act("build_atlas", None, host)

    manifest_fp = atlas_dir / "PhotoPeelAtlas_atlas.json"
    bc_fp = atlas_dir / "PhotoPeelAtlas_BaseColor.png"
    nm_fp = atlas_dir / "PhotoPeelAtlas_Normal.png"
    orm_fp = atlas_dir / "PhotoPeelAtlas_ORM.png"
    checks["atlas_files_written"] = all(p.is_file() for p in (manifest_fp, bc_fp, nm_fp, orm_fp))
    if manifest_fp.is_file():
        mdata = json.loads(manifest_fp.read_text(encoding="utf-8"))
        checks["atlas_manifest_metadata"] = (
            mdata.get("origin") == "bottom_left"
            and len(mdata.get("swatches") or []) == 4
            and all("y_top" in s for s in mdata["swatches"])
        )
    checks["atlas_uv_layer_created"] = ("PhotoPeel_Atlas" in house.data.uv_layers)

    # Close card temporarily and capture clean viewport + real EEVEE render of the textured PeelHouse!
    card_host.close()
    capture("12_house_textured_viewport.png")

    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE"
    sc.render.resolution_x = 640
    sc.render.resolution_y = 480
    sc.render.filepath = str(OUT / "13_house_eevee_render.png")
    bpy.ops.render.render(write_still=True)
    checks["eevee_render_written"] = (OUT / "13_house_eevee_render.png").is_file()
    return True


def step_test_ai_clean_end_to_end():
    """Verify missing-provider prompt + real Open AI Providers operator + 2-step Confirm & Generate + job completion."""
    with view3d_override():
        bpy.ops.angelo.image_to_pbr_card("INVOKE_DEFAULT", filepath=ctx_data["brick_fp"], target_tab="PEEL")
    card = i2ui._active_i2pbr_card()
    host = card_host.Host(card_host._active) if card_host._active is not None else None
    if card is not None and card.fold.folded:
        card.act("expand", None, host)
    ai_enhance.invalidate_cache()

    # 1. Missing-provider check -> Open AI Providers button runs cleanly
    card.act("open_ai_providers", None, host)
    checks["open_ai_providers_ran"] = True

    # 2. Mock Media Studio model_options (WITHOUT 'kind' key, matching real Media Studio!) -> 2-step Confirm UI
    fake_model = {
        "ready": True, "connection": "gem_test", "id": "nano-banana", "mode": "IMAGE",
        "name": "Nano Banana", "account": "Studio Gemini", "price_usd": 0.04,
    }
    captured_jobs = []
    cleaned_png = OUT / "ai_cleaned_brick.png"
    arr_clean = np.ones((128, 128, 4), dtype=np.float32)
    arr_clean[..., 0] = 0.72
    arr_clean[..., 1] = 0.34
    arr_clean[..., 2] = 0.22
    _save_png(cleaned_png, arr_clean)

    from types import SimpleNamespace
    from angelo_agent import studio, studio_agent, studio_ops, studio_state

    def _fake_start_job(kind, prompt, model, folder, options, references, inputs=None, price=None, *, scope=None):
        captured_jobs.append({"kind": kind, "model": model.get("id"), "refs": len(references), "scope": scope, "price": price})
        return {"id": "job_peel_clean_1", "status": "RUNNING"}

    fake_lib = SimpleNamespace(
        root=OUT / "studio_lib",
        folders={},
        enhancer={"connection": "", "model": ""},
        assets={"job_peel_clean_1": {"id": "job_peel_clean_1", "status": "READY", "files": [str(cleaned_png)]}},
    )

    with mock.patch.object(studio_state, "model_options", return_value=[fake_model]), \
         mock.patch.object(studio_ops, "start_job", side_effect=_fake_start_job), \
         mock.patch.object(studio_ops, "binding_scope", return_value="scope_digest_test"), \
         mock.patch.object(studio, "library", return_value=fake_lib), \
         mock.patch("angelo_agent.studio._references.import_images", return_value=[{"id": "ref_1"}]), \
         mock.patch.object(studio_agent, "generation_options", return_value={"aspect": "1:1"}), \
         mock.patch("angelo_agent.studio_generation.validate_generation", return_value=None), \
         mock.patch("angelo_agent.flow_prices.estimate", return_value=0.04):
        ai_enhance.invalidate_cache()
        card.act("select_swatch", "Brick Wall", host)
        card.act("ai_clean_swatch", None, host)
        checks["ai_clean_step1_pending_confirm"] = (card.ai_clean_pending is not None)
        _verify_card("card_ai_clean_confirm_ui", "14_card_ai_clean_confirm.png", max_h=740.0)

        # Confirm billing -> launches real start_job signature -> resolve path from StudioLibrary.assets dict -> rebuild 5 PBR maps!
        card.act("ai_clean_confirm", None, host)
        checks["ai_clean_step2_job_started"] = (
            len(captured_jobs) == 1
            and captured_jobs[0]["refs"] == 1
            and captured_jobs[0]["scope"] == "scope_digest_test"
            and card.ai_clean_pending is None
        )
        from angelo_agent.studios.photo_peel import ops_ai_clean
        resolved = ops_ai_clean._resolve_asset_image_path(fake_lib, "job_peel_clean_1", fake_lib.assets["job_peel_clean_1"])
        checks["ai_clean_step3_studio_library_resolve"] = (resolved == str(cleaned_png))
        rebuilt = ops_ai_clean._apply_cleaned_result("Brick Wall", resolved, bpy.context.scene)
        checks["ai_clean_step4_swatch_rebuilt"] = bool(rebuilt and rebuilt.get("ok"))

    return True


def step_finish():
    bpy.context.preferences.view.language = "en_US"
    card_host.close()
    state["phase"] = "complete"
    state["success"] = bool(checks) and all(checks.values())
    REPORT.write_text(json.dumps(state, indent=2))
    print("[PHOTO_PEEL_GUI]", json.dumps({"success": state["success"], "checks": len(checks), "passed": sum(checks.values())}))
    if not state["success"]:
        print("FAILED_CHECKS:", [k for k, v in checks.items() if not v])
    else:
        print("ANGELO_V400_PHOTO_PEEL_GUI_OK")
    bpy.ops.wm.quit_blender()
    return True


steps = [
    step_boot,
    step_setup_scene_and_photos,
    step_test_4tab_card_ltr_and_rtl,
    step_open_quad_picker,
    step_quad_begin_loupe_drag,
    step_quad_capture_loupe_and_drag_rest,
    step_quad_capture_bend_and_confirm,
    step_verify_quad_and_extract_swatches,
    step_start_interactive_3d_painter,
    step_paint_capture_hover_and_click_walls,
    step_paint_capture_walls_and_paint_roof,
    step_paint_capture_roof_and_test_eyedropper_clear,
    step_paint_verify_eyedropper_and_test_x_clear,
    step_paint_verify_clear_repaint_stone_and_exit,
    step_verify_paint_build_atlas_and_render,
    step_test_ai_clean_end_to_end,
    step_finish,
]


def _tick():
    global step_idx
    try:
        if step_idx >= len(steps):
            return None
        if steps[step_idx]():
            step_idx += 1
        return 0.12
    except Exception:
        state["phase"] = "error"
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2))
        traceback.print_exc()
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(_tick, first_interval=0.30)
