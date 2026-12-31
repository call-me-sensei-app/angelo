# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform 3D Viewport wireframe overlay for VRM SpringBone colliders, joint radii, and LookAt eye offset.

Wireframe geometry generation is pure Python (``NO_NUMPY_OK``, no Blender/GPU required).
World-space collider positions come directly from :mod:`vrm_coords` (100% identical to physics bake,
live VTuber preview, and export) and draw via Blender's portable ``POLYLINE_UNIFORM_COLOR`` / ``UNIFORM_COLOR``
GPU shader across Metal, Vulkan, and OpenGL, with cached batches, optional X-ray mode, and ``load_post`` sync.
"""

from __future__ import annotations

import math

from . import vrm_coords

_DRAW_HANDLE = None
_GIZMO_CACHE = {}  # arm_ptr -> (sig, [(color_rgba, flat_line_pts), ...])

_GROUP_COLORS = {
    "head": (0.20, 0.85, 0.95, 0.85),
    "torso": (0.25, 0.90, 0.45, 0.85),
    "body": (0.25, 0.90, 0.45, 0.85),
    "arms": (0.98, 0.65, 0.20, 0.85),
    "legs": (0.45, 0.65, 1.00, 0.85),
}
_SPRING_JOINT_COLOR = (1.00, 0.82, 0.25, 0.72)
_EYE_OFFSET_COLOR = (0.15, 0.95, 0.95, 0.95)


def vrm_vec_to_blender(vec, *, facing_plus_y=False):
    """Convert a canonical VRM 1.0 Y-up vector ``(x, y, z)`` into Blender Z-up."""
    return vrm_coords.vrm1_vec_to_blender(vec, facing_plus_y=facing_plus_y)


def color_for_group(group_name):
    """Return a deterministic RGBA tuple for a VRM collider group name."""
    key = str(group_name or "").split(",")[0].strip().lower()
    if key in _GROUP_COLORS:
        return _GROUP_COLORS[key]
    palette = (
        (0.95, 0.45, 0.65, 0.85),
        (0.65, 0.50, 0.98, 0.85),
        (0.35, 0.92, 0.78, 0.85),
        (0.98, 0.80, 0.35, 0.85),
    )
    return palette[sum(ord(ch) for ch in key) % len(palette)]


def _norm3(v):
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n < 1e-12:
        return (0.0, 0.0, 1.0), 0.0
    return (v[0] / n, v[1] / n, v[2] / n), n


def _cross3(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _ortho_basis(axis):
    u, _ = _norm3(axis)
    ref = (1.0, 0.0, 0.0) if abs(u[0]) < 0.85 else (0.0, 1.0, 0.0)
    t1, _ = _norm3(_cross3(u, ref))
    t2, _ = _norm3(_cross3(u, t1))
    return t1, t2, u


def _circle_segments(center, u_axis, v_axis, radius, segments=20):
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    r = max(1e-5, float(radius))
    n = max(6, int(segments))
    pts = []
    for i in range(n):
        a = (2.0 * math.pi * i) / n
        ca, sa = math.cos(a) * r, math.sin(a) * r
        pts.append((
            cx + u_axis[0] * ca + v_axis[0] * sa,
            cy + u_axis[1] * ca + v_axis[1] * sa,
            cz + u_axis[2] * ca + v_axis[2] * sa,
        ))
    out = []
    for i in range(n):
        out.append(pts[i])
        out.append(pts[(i + 1) % n])
    return out


def _arc_segments(center, u_axis, v_axis, radius, start_angle, end_angle, steps=8):
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    r = max(1e-5, float(radius))
    m = max(2, int(steps))
    pts = []
    for i in range(m + 1):
        a = start_angle + (end_angle - start_angle) * (i / m)
        ca, sa = math.cos(a) * r, math.sin(a) * r
        pts.append((
            cx + u_axis[0] * ca + v_axis[0] * sa,
            cy + u_axis[1] * ca + v_axis[1] * sa,
            cz + u_axis[2] * ca + v_axis[2] * sa,
        ))
    out = []
    for i in range(m):
        out.append(pts[i])
        out.append(pts[i + 1])
    return out


def sphere_wireframe_segments(center, radius, segments=20):
    """Return flat list of 3D line-segment endpoints forming 3 orthogonal wireframe rings."""
    r = max(1e-5, float(radius))
    out = []
    out.extend(_circle_segments(center, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), r, segments))
    out.extend(_circle_segments(center, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), r, segments))
    out.extend(_circle_segments(center, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), r, segments))
    return out


def capsule_wireframe_segments(head, tail, radius, segments=16):
    """Return flat list of 3D line-segment endpoints forming a wireframe capsule (or sphere if zero length)."""
    hx, hy, hz = float(head[0]), float(head[1]), float(head[2])
    tx, ty, tz = float(tail[0]), float(tail[1]), float(tail[2])
    axis_vec = (tx - hx, ty - hy, tz - hz)
    _, length = _norm3(axis_vec)
    r = max(1e-5, float(radius))
    if length < 1e-6:
        return sphere_wireframe_segments(head, r, segments=segments)

    t1, t2, u = _ortho_basis(axis_vec)
    out = []
    out.extend(_circle_segments(head, t1, t2, r, segments))
    out.extend(_circle_segments(tail, t1, t2, r, segments))
    for side in (t1, (-t1[0], -t1[1], -t1[2]), t2, (-t2[0], -t2[1], -t2[2])):
        out.append((hx + side[0] * r, hy + side[1] * r, hz + side[2] * r))
        out.append((tx + side[0] * r, ty + side[1] * r, tz + side[2] * r))
    neg_u = (-u[0], -u[1], -u[2])
    half_steps = max(4, int(segments) // 2)
    out.extend(_arc_segments(head, t1, neg_u, r, 0.0, math.pi, half_steps))
    out.extend(_arc_segments(head, t2, neg_u, r, 0.0, math.pi, half_steps))
    out.extend(_arc_segments(tail, t1, u, r, 0.0, math.pi, half_steps))
    out.extend(_arc_segments(tail, t2, u, r, 0.0, math.pi, half_steps))
    return out


def crosshair_segments(center, size=0.04):
    """Return 3 orthogonal axis segments centered at ``center`` for First-Person Eye Offset visualization."""
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    s = max(1e-4, float(size))
    return [
        (cx - s, cy, cz), (cx + s, cy, cz),
        (cx, cy - s, cz), (cx, cy + s, cz),
        (cx, cy, cz - s), (cx, cy, cz + s),
    ]


def invalidate_gizmo_cache(arm_data=None):
    """Invalidate cached wireframe batches (all armatures when ``arm_data`` is None)."""
    if arm_data is None:
        _GIZMO_CACHE.clear()
        return
    try:
        ptr = arm_data.as_pointer()
    except Exception:
        _GIZMO_CACHE.clear()
        return
    for key in [k for k in _GIZMO_CACHE if k[1] == ptr]:
        _GIZMO_CACHE.pop(key, None)


def _armature_gizmo_signature(arm, cfg):
    """Fast pose + config fingerprint so static viewport redraws reuse cached wireframe points."""
    mw = tuple(round(float(v), 5) for row in arm.matrix_world for v in row)
    col_sig = tuple(
        (c.group, c.bone, c.shape, round(c.radius, 5),
         tuple(round(v, 5) for v in c.offset), tuple(round(v, 5) for v in c.tail))
        for c in cfg.colliders
    )
    sp_sig = tuple(
        (sp.root_bone, round(sp.hit_radius, 5),
         tuple((j.bone, round(j.hit_radius, 5)) for j in getattr(sp, "joints", ())))
        for sp in cfg.springs
    )
    pose_bones = set()
    for c in cfg.colliders:
        if c.bone:
            pose_bones.add(c.bone)
    if cfg.humanoid.head:
        pose_bones.add(cfg.humanoid.head)
    for sp in cfg.springs:
        if sp.root_bone:
            pose_bones.add(sp.root_bone)
        for j in getattr(sp, "joints", ()):
            if j.bone:
                pose_bones.add(j.bone)
    pose_sig = []
    if arm.pose is not None:
        for bn in sorted(pose_bones):
            pb = arm.pose.bones.get(bn)
            if pb is not None:
                pose_sig.append((bn, tuple(round(float(v), 4) for row in pb.matrix for v in row)))
    fp_sig = (cfg.humanoid.head, tuple(round(float(v), 5) for v in cfg.first_person_offset))
    return (mw, col_sig, sp_sig, tuple(pose_sig), fp_sig)


def collect_armature_gizmo_batches(arm):
    """Collect ``[(color_rgba, flat_line_pts), ...]`` for an armature with ``angelo_vrm.show_gizmos`` enabled."""
    cfg = getattr(getattr(arm, "data", None), "angelo_vrm", None)
    if cfg is None or not getattr(cfg, "show_gizmos", False):
        return []

    cache_key = None
    sig = None
    try:
        cache_key = (arm.as_pointer(), arm.data.as_pointer())
        sig = _armature_gizmo_signature(arm, cfg)
        cached = _GIZMO_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            return cached[1]
    except Exception:
        cache_key = None

    basis_local = vrm_coords.infer_armature_local_basis(arm)
    by_group = {}
    for col in cfg.colliders:
        rad = float(getattr(col, "radius", 0.05))
        if rad <= 1e-5:
            continue
        p0, p1, rad_w = vrm_coords.collider_world_geometry(
            arm, col.bone, col.shape, col.offset, col.tail, rad, basis_local=basis_local, posed=True,
        )
        if col.shape == "capsule":
            pts = capsule_wireframe_segments(p0, p1, rad_w, segments=16)
        else:
            pts = sphere_wireframe_segments(p0, rad_w, segments=18)
        by_group.setdefault(str(col.group or "Default"), []).extend(pts)

    batches = [(color_for_group(grp), pts) for grp, pts in by_group.items() if pts]

    # SpringBone joint hit-radius rings along spring chains (world meter radius via vrm_coords).
    spring_pts = []
    mw = arm.matrix_world
    seen_bones = set()
    for sp in cfg.springs:
        joint_entries = []
        if len(getattr(sp, "joints", ())) > 0:
            joint_entries = [(j.bone, float(j.hit_radius)) for j in sp.joints if j.bone]
        elif sp.root_bone and sp.root_bone in arm.data.bones:
            queue = [arm.data.bones[sp.root_bone]]
            hset = {getattr(cfg.humanoid, k, "") for k in cfg.humanoid.bl_rna.properties.keys() if k != "rna_type"}
            while queue:
                b = queue.pop(0)
                if b.name in seen_bones or b.name in hset:
                    continue
                seen_bones.add(b.name)
                joint_entries.append((b.name, float(sp.hit_radius)))
                queue.extend([c for c in b.children if c.name not in hset])
        for bname, hrad in joint_entries:
            if hrad <= 1e-5 or arm.pose is None or bname not in arm.pose.bones:
                continue
            pb = arm.pose.bones[bname]
            spring_pts.extend(sphere_wireframe_segments(tuple(mw @ pb.tail), hrad, segments=12))
    if spring_pts:
        batches.append((_SPRING_JOINT_COLOR, spring_pts))

    # First-Person Eye Offset crosshair relative to head bone (canonical vrm_coords).
    head_bn = getattr(cfg.humanoid, "head", "")
    if head_bn and head_bn in arm.data.bones:
        eye_pos = vrm_coords.vrm1_point_world(arm, head_bn, cfg.first_person_offset, basis_local=basis_local, posed=True)
        batches.append((_EYE_OFFSET_COLOR, crosshair_segments(eye_pos, size=0.045)))

    if cache_key is not None and sig is not None:
        if len(_GIZMO_CACHE) > 32:
            _GIZMO_CACHE.clear()
        _GIZMO_CACHE[cache_key] = (sig, batches)
    return batches


def _draw_vrm_gizmos_3d():
    import bpy
    import gpu
    from gpu_extras.batch import batch_for_shader

    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return
    view_layer = getattr(bpy.context, "view_layer", None)

    depth_batches = []
    xray_batches = []
    for obj in scene.objects:
        if obj.type != "ARMATURE" or obj.data is None:
            continue
        cfg = getattr(obj.data, "angelo_vrm", None)
        if cfg is None or not getattr(cfg, "show_gizmos", False):
            continue
        try:
            if view_layer is not None and not obj.visible_get(view_layer=view_layer):
                continue
        except Exception:
            pass
        items = collect_armature_gizmo_batches(obj)
        if getattr(cfg, "show_gizmos_xray", True):
            xray_batches.extend(items)
        else:
            depth_batches.extend(items)

    if not depth_batches and not xray_batches:
        return

    prev_blend = gpu.state.blend_get()
    prev_depth = gpu.state.depth_test_get()
    prev_width = gpu.state.line_width_get()
    try:
        use_polyline = False
        try:
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            use_polyline = True
        except Exception:
            shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        shader.bind()
        if use_polyline:
            region = getattr(bpy.context, "region", None)
            vp_size = (float(region.width), float(region.height)) if region is not None else (1280.0, 720.0)
            shader.uniform_float("viewportSize", vp_size)
            shader.uniform_float("lineWidth", 1.75)
        else:
            gpu.state.line_width_set(1.5)

        for depth_mode, batch_list in (("LESS_EQUAL", depth_batches), ("NONE", xray_batches)):
            if not batch_list:
                continue
            gpu.state.depth_test_set(depth_mode)
            for color, pts in batch_list:
                if not pts:
                    continue
                shader.uniform_float("color", color)
                batch = batch_for_shader(shader, "LINES", {"pos": pts})
                batch.draw(shader)
    finally:
        gpu.state.line_width_set(prev_width)
        gpu.state.depth_test_set(prev_depth)
        gpu.state.blend_set(prev_blend)


def _any_gizmos_enabled():
    try:
        import bpy
    except ImportError:
        return False
    for arm_data in bpy.data.armatures:
        cfg = getattr(arm_data, "angelo_vrm", None)
        if cfg is not None and getattr(cfg, "show_gizmos", False):
            return True
    return False


def _tag_view3d_redraw():
    try:
        import bpy
    except ImportError:
        return
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in scr.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _on_load_pre(_dummy=None):
    invalidate_gizmo_cache()
    unregister_draw_handler()


def _on_load_post(_dummy=None):
    """Automatically re-sync the 3D overlay when opening a saved .blend with ``show_gizmos=True``."""
    invalidate_gizmo_cache()
    sync_overlay()


try:
    import bpy as _bpy_mod
    _persistent = getattr(getattr(getattr(_bpy_mod, "app", None), "handlers", None), "persistent", None)
    if callable(_persistent):
        _on_load_pre = _persistent(_on_load_pre)
        _on_load_post = _persistent(_on_load_post)
except Exception:
    pass


def ensure_lifecycle_handlers():
    """Register persistent load_pre / load_post handlers once (idempotent)."""
    try:
        import bpy
    except ImportError:
        return
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is None:
        return
    if _on_load_pre not in handlers.load_pre:
        handlers.load_pre.append(_on_load_pre)
    if _on_load_post not in handlers.load_post:
        handlers.load_post.append(_on_load_post)


def unregister_draw_handler():
    """Remove only the active VIEW_3D draw handler (keeping persistent load_post alive for next file)."""
    global _DRAW_HANDLE
    if _DRAW_HANDLE is not None:
        try:
            import bpy
            bpy.types.SpaceView3D.draw_handler_remove(_DRAW_HANDLE, "WINDOW")
        except Exception:
            pass
        _DRAW_HANDLE = None
    _tag_view3d_redraw()


def sync_overlay(context=None):
    """Install or remove the 3D Viewport VRM gizmo draw handler to match ``Armature.angelo_vrm.show_gizmos``."""
    global _DRAW_HANDLE
    del context
    try:
        import bpy
    except ImportError:
        return False
    ensure_lifecycle_handlers()
    if getattr(bpy.app, "background", False):
        return False
    want = _any_gizmos_enabled()
    if want and _DRAW_HANDLE is None:
        _DRAW_HANDLE = bpy.types.SpaceView3D.draw_handler_add(_draw_vrm_gizmos_3d, (), "WINDOW", "POST_VIEW")
        _tag_view3d_redraw()
        return True
    if not want and _DRAW_HANDLE is not None:
        unregister_draw_handler()
        return False
    if want:
        _tag_view3d_redraw()
    return want


def unregister_overlay():
    """Remove draw handler, clear cache, and detach lifecycle handlers on add-on unload."""
    invalidate_gizmo_cache()
    unregister_draw_handler()
    try:
        import bpy
        handlers = getattr(getattr(bpy, "app", None), "handlers", None)
        if handlers is not None:
            for hlist, fn in ((handlers.load_pre, _on_load_pre), (handlers.load_post, _on_load_post)):
                if fn in hlist:
                    hlist.remove(fn)
    except Exception:
        pass
