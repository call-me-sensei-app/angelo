# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Shader Editor node preview thumbnails drawn directly above shader nodes via GPU overlay."""

from collections import OrderedDict
import hashlib
import math

import bpy
import numpy as np

_NODE_PREVIEW_HANDLE = None
_NODE_PREVIEW_ENABLED = False
_PREVIEW_TEX_CACHE = OrderedDict()
_MAX_PREVIEW_TEX = 96


def clear_preview_cache(*_args):
    _PREVIEW_TEX_CACHE.clear()
    _NODE_FP_CACHE.clear()


_persistent = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "persistent", None)
if callable(_persistent):
    _on_load_post_clear = _persistent(clear_preview_cache)
else:
    _on_load_post_clear = clear_preview_cache


def _node_fingerprint(node):
    parts = [node.bl_idname, node.name]
    for inp in getattr(node, "inputs", ()):
        if inp.is_linked:
            parts.append(f"{inp.name}:LINKED")
        elif hasattr(inp, "default_value"):
            dv = inp.default_value
            if hasattr(dv, "__len__") and not isinstance(dv, str):
                parts.append(f"{inp.name}:{tuple(round(float(x), 3) for x in dv)}")
            else:
                try:
                    parts.append(f"{inp.name}:{round(float(dv), 3)}")
                except Exception:
                    parts.append(f"{inp.name}:{dv}")
    if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
        parts.append(f"IMG:{node.image.name}:{node.image.size[0]}x{node.image.size[1]}")
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:16]


def render_node_preview_pixels(node, size=64):
    """Evaluate a deterministic RGBA float32 (size x size x 4) thumbnail preview for a ShaderNode."""
    s = max(16, min(128, int(size)))
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, s, dtype=np.float32), np.linspace(0.0, 1.0, s, dtype=np.float32), indexing="ij")
    out = np.ones((s, s, 4), dtype=np.float32)
    ntype = getattr(node, "type", "")

    if ntype == "TEX_IMAGE" and getattr(node, "image", None) is not None and node.image.size[0] > 0:
        img = node.image
        iw, ih = int(img.size[0]), int(img.size[1])
        # v3.1.0: Never allocate 256MB-1GB float32 pixel copies on the main thread for 4K/8K textures!
        # Use Blender's lightweight preview icon when available for >1MP images.
        if iw * ih > 1024 * 1024:
            prev = getattr(img, "preview", None)
            if prev is not None and getattr(prev, "image_size", (0, 0))[0] > 0:
                pw, ph = int(prev.image_size[0]), int(prev.image_size[1])
                raw_p = getattr(prev, "image_pixels_float", None)
                if raw_p is not None and len(raw_p) == pw * ph * 4:
                    arr = np.asarray(raw_p, dtype=np.float32).reshape((ph, pw, 4))
                    iy = np.clip((yy * (ph - 1)).astype(np.int32), 0, ph - 1)
                    ix = np.clip((xx * (pw - 1)).astype(np.int32), 0, pw - 1)
                    return arr[iy, ix]
            # Fast visual placeholder if preview icon isn't generated yet (avoids main-thread hitch).
            out[..., 0] = 0.25 + 0.5 * xx
            out[..., 1] = 0.25 + 0.5 * yy
            out[..., 2] = 0.35
            return out
        pix = np.empty(iw * ih * 4, dtype=np.float32)
        img.pixels.foreach_get(pix)
        arr = pix.reshape((ih, iw, 4))
        iy = np.clip((yy * (ih - 1)).astype(np.int32), 0, ih - 1)
        ix = np.clip((xx * (iw - 1)).astype(np.int32), 0, iw - 1)
        return arr[iy, ix]

    if ntype == "BSDF_PRINCIPLED":
        bc_sock = node.inputs.get("Base Color")
        bc = np.array(bc_sock.default_value[:3], dtype=np.float32) if bc_sock is not None else np.array([0.8, 0.8, 0.8], dtype=np.float32)
        rgh = float(node.inputs["Roughness"].default_value) if "Roughness" in node.inputs else 0.35
        met = float(node.inputs["Metallic"].default_value) if "Metallic" in node.inputs else 0.0
        nx = xx * 2.0 - 1.0
        ny = yy * 2.0 - 1.0
        r2 = nx * nx + ny * ny
        inside = r2 <= 0.86
        nz = np.sqrt(np.clip(0.86 - r2, 0.0, 1.0))
        lvec = np.array([0.45, 0.55, 0.70], dtype=np.float32)
        lvec /= np.linalg.norm(lvec)
        ndotl = np.clip(nx * lvec[0] + ny * lvec[1] + nz * lvec[2], 0.0, 1.0)
        hvec = lvec + np.array([0.0, 0.0, 1.0], dtype=np.float32)
        hvec /= np.linalg.norm(hvec)
        ndoth = np.clip(nx * hvec[0] + ny * hvec[1] + nz * hvec[2], 0.0, 1.0)
        shin = 2.0 / max(0.002, rgh ** 4)
        spec = np.power(ndoth, min(128.0, shin)) * (0.25 + 0.75 * met)
        diff = bc[None, None, :] * (0.18 + 0.82 * ndotl[..., None]) * (1.0 - 0.65 * met)
        spec_col = (bc * met + (1.0 - met))[None, None, :] * spec[..., None]
        bg = np.array([0.12, 0.13, 0.15], dtype=np.float32)[None, None, :]
        out[..., :3] = np.where(inside[..., None], np.clip(diff + spec_col, 0.0, 1.0), bg)
        return out

    if ntype == "TEX_NOISE":
        sc = float(node.inputs["Scale"].default_value) if "Scale" in node.inputs else 5.0
        v = (0.5 + 0.25 * np.sin(xx * sc * 3.1 + np.cos(yy * sc * 2.7))
             + 0.15 * np.cos(xx * sc * 6.7 - yy * sc * 5.9)
             + 0.10 * np.sin((xx + yy) * sc * 12.3))
        out[..., :3] = np.clip(v, 0.0, 1.0)[..., None]
        return out

    if ntype == "TEX_VORONOI":
        sc = max(1.0, float(node.inputs["Scale"].default_value) if "Scale" in node.inputs else 5.0)
        gx, gy = xx * sc, yy * sc
        fx, fy = np.floor(gx), np.floor(gy)
        min_d = np.full((s, s), 4.0, dtype=np.float32)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                cx = fx + dx + (np.sin((fx + dx) * 127.1 + (fy + dy) * 311.7) * 43758.5453) % 1.0
                cy = fy + dy + (np.sin((fx + dx) * 269.5 + (fy + dy) * 183.3) * 43758.5453) % 1.0
                min_d = np.minimum(min_d, np.sqrt((gx - cx) ** 2 + (gy - cy) ** 2))
        out[..., :3] = np.clip(min_d, 0.0, 1.0)[..., None]
        return out

    if ntype == "TEX_CHECKER":
        sc = max(1.0, float(node.inputs["Scale"].default_value) if "Scale" in node.inputs else 5.0)
        c1 = np.array(node.inputs["Color1"].default_value[:3], dtype=np.float32)
        c2 = np.array(node.inputs["Color2"].default_value[:3], dtype=np.float32)
        pat = ((np.floor(xx * sc) + np.floor(yy * sc)) % 2.0) > 0.5
        out[..., :3] = np.where(pat[..., None], c1[None, None, :], c2[None, None, :])
        return out

    if ntype == "TEX_BRICK":
        sc = max(1.0, float(node.inputs["Scale"].default_value) if "Scale" in node.inputs else 5.0)
        row = np.floor(yy * sc * 2.0)
        u = (xx * sc + 0.5 * (row % 2.0)) % 1.0
        v = (yy * sc * 2.0) % 1.0
        mortar = (u < 0.06) | (v < 0.10)
        c1 = np.array(node.inputs["Color1"].default_value[:3], dtype=np.float32)
        cm = np.array(node.inputs["Mortar"].default_value[:3], dtype=np.float32)
        out[..., :3] = np.where(mortar[..., None], cm[None, None, :], c1[None, None, :])
        return out

    if ntype == "TEX_WAVE":
        sc = max(1.0, float(node.inputs["Scale"].default_value) if "Scale" in node.inputs else 5.0)
        out[..., :3] = (0.5 + 0.5 * np.sin((xx + 0.25 * np.sin(yy * sc * 4.0)) * sc * 6.283))[..., None]
        return out

    if ntype == "VALTORGB" and hasattr(node, "color_ramp"):
        ramp = node.color_ramp
        cols = np.array([ramp.evaluate(float(t))[:3] for t in np.linspace(0.0, 1.0, s)], dtype=np.float32)
        out[..., :3] = cols[None, :, :]
        return out

    # Fallback gradient preview for Mix / Math / Group nodes
    out[..., 0] = xx
    out[..., 1] = yy
    out[..., 2] = 0.5 * (1.0 - xx + yy)
    return out


_PREVIEW_TYPES = frozenset({
    "BSDF_PRINCIPLED", "TEX_IMAGE", "TEX_NOISE", "TEX_VORONOI",
    "TEX_CHECKER", "TEX_BRICK", "TEX_WAVE", "VALTORGB",
})


_CACHED_IMG_SHADER = None
_NODE_FP_CACHE = {}   # (tree_ptr, node_ptr) -> (timestamp, fp)
_FP_RECHECK_S = 0.25
_MAX_RENDERS_PER_DRAW = 4
_REDRAW_QUEUED = False


def _redraw_node_editors():
    global _REDRAW_QUEUED
    _REDRAW_QUEUED = False
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return None
    for win in wm.windows:
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in scr.areas:
            if area.type == "NODE_EDITOR":
                area.tag_redraw()
    return None


def _draw_shader_node_previews():
    global _CACHED_IMG_SHADER, _REDRAW_QUEUED
    if not _NODE_PREVIEW_ENABLED or bpy.app.background:
        return
    try:
        import time
        import gpu
        from gpu_extras.batch import batch_for_shader
    except Exception:
        return
    space = getattr(bpy.context, "space_data", None)
    region = getattr(bpy.context, "region", None)
    if space is None or region is None or getattr(space, "tree_type", "") != "ShaderNodeTree":
        return
    nt = getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)
    if nt is None:
        return
    v2d = region.view2d
    if _CACHED_IMG_SHADER is None:
        _CACHED_IMG_SHADER = gpu.shader.from_builtin("IMAGE")
    img_shader = _CACHED_IMG_SHADER
    now = time.monotonic()
    tree_ptr = nt.as_pointer()
    renders_this_frame = 0
    needs_more = False
    gpu.state.blend_set("ALPHA")
    for node in nt.nodes:
        if node.type not in _PREVIEW_TYPES or node.hide:
            continue
        x0, y0 = v2d.view_to_region(node.location.x, node.location.y + 8.0, clip=False)
        x1, y1 = v2d.view_to_region(node.location.x + 68.0, node.location.y + 76.0, clip=False)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w < 18 or h < 18 or x1 < 0 or y1 < 0 or x0 > region.width or y0 > region.height:
            continue
        nkey = (tree_ptr, node.as_pointer())
        cached_fp = _NODE_FP_CACHE.get(nkey)
        if cached_fp is not None and (now - cached_fp[0]) < _FP_RECHECK_S:
            fp = cached_fp[1]
        else:
            fp = _node_fingerprint(node)
            if len(_NODE_FP_CACHE) > 2048:
                _NODE_FP_CACHE.clear()
            _NODE_FP_CACHE[nkey] = (now, fp)
        tex = _PREVIEW_TEX_CACHE.get(fp)
        if tex is not None:
            _PREVIEW_TEX_CACHE.move_to_end(fp)
        elif renders_this_frame < _MAX_RENDERS_PER_DRAW:
            rgba = render_node_preview_pixels(node, size=64)
            buf = gpu.types.Buffer("FLOAT", 64 * 64 * 4, rgba.ravel())
            tex = gpu.types.GPUTexture((64, 64), format="RGBA16F", data=buf)
            while len(_PREVIEW_TEX_CACHE) >= _MAX_PREVIEW_TEX:
                _PREVIEW_TEX_CACHE.popitem(last=False)
            _PREVIEW_TEX_CACHE[fp] = tex
            renders_this_frame += 1
        else:
            needs_more = True
            continue
        pos = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        uv = ((0, 0), (1, 0), (1, 1), (0, 1))
        batch = batch_for_shader(img_shader, "TRI_FAN", {"pos": pos, "texCoord": uv})
        img_shader.bind()
        img_shader.uniform_sampler("image", tex)
        batch.draw(img_shader)
    gpu.state.blend_set("NONE")
    if needs_more and not _REDRAW_QUEUED:
        _REDRAW_QUEUED = True
        bpy.app.timers.register(_redraw_node_editors, first_interval=0.016)


def set_shader_node_previews(enabled=True):
    """Enable or disable live Shader Editor node preview thumbnails."""
    global _NODE_PREVIEW_HANDLE, _NODE_PREVIEW_ENABLED
    _NODE_PREVIEW_ENABLED = bool(enabled)
    if not bpy.app.background:
        if _NODE_PREVIEW_ENABLED and _NODE_PREVIEW_HANDLE is None:
            try:
                _NODE_PREVIEW_HANDLE = bpy.types.SpaceNodeEditor.draw_handler_add(
                    _draw_shader_node_previews, (), "WINDOW", "POST_PIXEL",
                )
            except Exception:
                pass
        elif not _NODE_PREVIEW_ENABLED and _NODE_PREVIEW_HANDLE is not None:
            try:
                bpy.types.SpaceNodeEditor.draw_handler_remove(_NODE_PREVIEW_HANDLE, "WINDOW")
            except Exception:
                pass
            _NODE_PREVIEW_HANDLE = None
            clear_preview_cache()
        handlers = getattr(getattr(bpy, "app", None), "handlers", None)
        lp = getattr(handlers, "load_post", None)
        if lp is not None:
            if _NODE_PREVIEW_ENABLED and _on_load_post_clear not in lp:
                try:
                    lp.append(_on_load_post_clear)
                except Exception:
                    pass
            elif not _NODE_PREVIEW_ENABLED and _on_load_post_clear in lp:
                try:
                    lp.remove(_on_load_post_clear)
                except Exception:
                    pass
    return {"enabled": _NODE_PREVIEW_ENABLED, "cached_thumbnails": len(_PREVIEW_TEX_CACHE)}
