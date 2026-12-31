# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Passive cross-platform POST_VIEW limb extension tension HUD (Metal, Vulkan, OpenGL).

Draws camera-facing triangle-strip arcs at knees and elbows colored by raw reach risk
(muted green < onset, amber in soft zone, red >= max reach) plus a crisp cyan tick
showing effective live Soft-IK compressed reach when live Soft-IK is active.

Zero RNA writes, zero scene mutations, zero ``frame_set`` calls during draw.
Never caches live ``PoseBone`` pointers across frames or file loads.
"""

import logging
import math

from . import ik_soft

_LOG = logging.getLogger(__name__)

_STATE = {
    "active": False,
    "armature_name": "",
    "soft_ratio": ik_soft.DEFAULT_SOFT_RATIO,
    "max_ratio": ik_soft.DEFAULT_MAX_RATIO,
    "limb_scope": "ALL",
    "draw_handle": None,
    "pixel_handle": None,
    "load_hook_registered": False,
    "depsgraph_hook_registered": False,
    "struct_cache_key": None,
    "struct_cache": None,
    "snapshot": (),
    "draw_error_logged": False,
}

# Pure-Python math helpers (unit-testable without bpy/gpu).
COLOR_SAFE = (0.28, 0.78, 0.45, 0.78)
COLOR_SOFT = (0.96, 0.72, 0.16, 0.90)
COLOR_HYPER = (0.96, 0.24, 0.22, 0.96)
COLOR_LIVE_TICK = (0.20, 0.88, 0.98, 0.96)


def classify_extension_color(raw_ratio, soft_ratio=ik_soft.DEFAULT_SOFT_RATIO, max_ratio=ik_soft.DEFAULT_MAX_RATIO):
    """Return ``(state_tag, rgba)`` from raw requested reach ratio."""
    r = float(raw_ratio)
    s = float(soft_ratio)
    m = float(max_ratio)
    if r >= m - 1e-4:
        return "HYPER", COLOR_HYPER
    if r > s + 1e-4:
        return "SOFT", COLOR_SOFT
    return "SAFE", COLOR_SAFE


def build_arc_strip_triangles(center, right_axis, up_axis, *, radius, thickness, fill_frac, segments=20):
    """Build camera-facing 3D triangle vertices for an arc gauge (works identically on Metal/Vulkan/OpenGL)."""
    frac = max(0.05, min(1.0, float(fill_frac)))
    n = max(3, int(round(segments * frac)))
    r_in = max(1e-4, float(radius) - 0.5 * float(thickness))
    r_out = float(radius) + 0.5 * float(thickness)
    start_ang = -math.pi * 0.75
    sweep = math.pi * 1.5 * frac

    ring_in = []
    ring_out = []
    cx, cy, cz = center
    rx, ry, rz = right_axis
    ux, uy, uz = up_axis
    for i in range(n + 1):
        ang = start_ang + sweep * (i / float(n))
        ca, sa = math.cos(ang), math.sin(ang)
        dx = rx * ca + ux * sa
        dy = ry * ca + uy * sa
        dz = rz * ca + uz * sa
        ring_in.append((cx + dx * r_in, cy + dy * r_in, cz + dz * r_in))
        ring_out.append((cx + dx * r_out, cy + dy * r_out, cz + dz * r_out))

    tris = []
    for i in range(n):
        a, b = ring_in[i], ring_out[i]
        c, d = ring_out[i + 1], ring_in[i + 1]
        tris.extend((a, b, c, a, c, d))
    return tris


def build_tick_triangles(center, right_axis, up_axis, *, radius, thickness, fill_frac):
    """Build a small radial tick quad on the arc at ``fill_frac`` (indicates effective live Soft-IK reach)."""
    frac = max(0.0, min(1.0, float(fill_frac)))
    ang = -math.pi * 0.75 + math.pi * 1.5 * frac
    ca, sa = math.cos(ang), math.sin(ang)
    cx, cy, cz = center
    rx, ry, rz = right_axis
    ux, uy, uz = up_axis
    dx, dy, dz = rx * ca + ux * sa, ry * ca + uy * sa, rz * ca + uz * sa
    tx, ty, tz = -rx * sa + ux * ca, -ry * sa + uy * ca, -rz * sa + uz * ca
    r0 = max(1e-4, float(radius) - 1.3 * float(thickness))
    r1 = float(radius) + 1.3 * float(thickness)
    hw = 0.55 * float(thickness)
    p0 = (cx + dx * r0 - tx * hw, cy + dy * r0 - ty * hw, cz + dz * r0 - tz * hw)
    p1 = (cx + dx * r1 - tx * hw, cy + dy * r1 - ty * hw, cz + dz * r1 - tz * hw)
    p2 = (cx + dx * r1 + tx * hw, cy + dy * r1 + ty * hw, cz + dz * r1 + tz * hw)
    p3 = (cx + dx * r0 + tx * hw, cy + dy * r0 + ty * hw, cz + dz * r0 + tz * hw)
    return [p0, p1, p2, p0, p2, p3]


def is_active():
    return bool(_STATE["active"])


def is_hud_enabled():
    """Alias matching Animator Pack card snapshot API."""
    return is_active()


def hud_status():
    """Structured HUD status separating requested state from active draw handler availability."""
    return {
        "requested": bool(_STATE["active"]),
        "handler_installed": bool(_STATE["draw_handle"] is not None),
        "armature_name": str(_STATE["armature_name"] or ""),
        "limb_scope": str(_STATE.get("limb_scope", "ALL")),
        "soft_ratio": float(_STATE["soft_ratio"]),
        "max_ratio": float(_STATE["max_ratio"]),
    }


def _tag_view3d_redraw():
    try:
        import bpy
        try:
            from . import live_windows
            wins = live_windows.live_windows(bpy.context)
        except Exception:
            wm = getattr(bpy.context, "window_manager", None)
            wins = list(getattr(wm, "windows", ())) if wm is not None else []
        for win in wins:
            scr = getattr(win, "screen", None)
            if scr is None:
                continue
            for area in scr.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except Exception:
        pass


def _resolve_structural_meta(arm_eval):
    """Cache structural limb/role mappings keyed on armature name, bone count, and driver count."""
    from . import ik_controls_setup as ics
    from .game_rig import role_map

    db = arm_eval.data.bones
    ad = getattr(arm_eval, "animation_data", None)
    drv_cnt = len(getattr(ad, "drivers", ())) if ad is not None else 0
    key = (arm_eval.name, len(db), drv_cnt)
    if _STATE["struct_cache_key"] == key and _STATE["struct_cache"] is not None:
        return _STATE["struct_cache"]

    try:
        roles, _, _ = role_map(arm_eval)
    except Exception:
        roles = {}
    end_to_kind = {}
    for side in ("Left", "Right"):
        if roles.get(side + "Foot"):
            end_to_kind[roles[side + "Foot"]] = "LEG"
        if roles.get(side + "Hand"):
            end_to_kind[roles[side + "Hand"]] = "ARM"
    for st in ics.limb_states(arm_eval):
        if st.get("end") and st.get("kind"):
            end_to_kind.setdefault(st["end"], str(st["kind"]).upper())
    meta = {
        "roles": roles,
        "end_to_kind": end_to_kind,
        "ik_limbs": list(ics.limbs(arm_eval)),
    }
    _STATE["struct_cache_key"] = key
    _STATE["struct_cache"] = meta
    return meta


def _scope_allows(limb_kind, limb_scope):
    sc = str(limb_scope or "ALL").upper()
    if sc == "LEGS":
        return limb_kind == "LEG"
    if sc == "ARMS":
        return limb_kind == "ARM"
    return True


def _collect_limb_gauges(arm_eval, soft_ratio, max_ratio, limb_scope="ALL"):
    """Collect ``(joint_world, raw_ratio, eff_ratio, live_active, rs, rm)`` from evaluated armature pose."""
    from . import ik_controls_setup as ics

    gauges = []
    if arm_eval is None or arm_eval.type != "ARMATURE" or arm_eval.data is None:
        return gauges
    mw = arm_eval.matrix_world
    pb = arm_eval.pose.bones
    seen_lowers = set()

    meta = _resolve_structural_meta(arm_eval)
    roles = meta["roles"]
    end_to_kind = meta["end_to_kind"]

    # 1. Angelo IK limbs (have exact raw vs effective Soft-IK data when IK influence > 0).
    for limb in meta["ik_limbs"]:
        l_kind = end_to_kind.get(limb["end"], "")
        if not l_kind:
            low_e = str(limb["end"]).lower()
            l_kind = "ARM" if any(t in low_e for t in ("hand", "wrist", "arm")) else "LEG"
        if not _scope_allows(l_kind, limb_scope):
            continue
        u_n, l_n, e_n = limb["upper"], limb["lower"], limb["end"]
        if not all(n in pb for n in (u_n, l_n, e_n)):
            continue
        seen_lowers.add(l_n)
        u_pos = mw @ pb[u_n].head
        l_pos = mw @ pb[l_n].head
        e_pos = mw @ pb[e_n].head
        l1 = max((l_pos - u_pos).length, 1e-6)
        l2 = max((e_pos - l_pos).length, 1e-6)
        total = max(l1 + l2, 1e-6)
        sw_cons = ics.switches(arm_eval, limb)
        ik_infl = max((float(c.influence) for c in sw_cons if not c.mute), default=0.0) if sw_cons else 0.0
        is_ik = ik_infl > 0.001
        soft_info = ik_soft.resolve_soft_ik(arm_eval, limb) if is_ik else None
        if soft_info is not None and soft_info["strength"] > 1e-4:
            r_h = mw @ pb[soft_info["root"]].head
            g_h = mw @ pb[soft_info["gauge"]].head
            e_h = mw @ pb[soft_info["effector"]].head
            t_h = mw @ pb[soft_info["target"]].head
            l_ref = max((g_h - r_h).length, 1e-6)
            raw_r = (e_h - r_h).length / l_ref
            eff_r = (t_h - r_h).length / l_ref
            gauges.append((tuple(l_pos), raw_r, eff_r, True, soft_info["soft_ratio"], soft_info["max_ratio"]))
        else:
            eff_n = limb.get("effector")
            tgt_pos = (mw @ pb[eff_n].head) if (is_ik and eff_n in pb) else e_pos
            raw_r = (tgt_pos - u_pos).length / total
            eff_r = (e_pos - u_pos).length / total
            rs_use = soft_info["soft_ratio"] if soft_info is not None else soft_ratio
            rm_use = soft_info["max_ratio"] if soft_info is not None else max_ratio
            gauges.append((tuple(l_pos), raw_r, eff_r, False, rs_use, rm_use))

    # 2. Remaining humanoid legs/arms (FK or external IK).
    for side in ("Left", "Right"):
        for kind_tag, u_role, l_role, e_role in (
            ("LEG", "UpperLeg", "LowerLeg", "Foot"),
            ("ARM", "UpperArm", "LowerArm", "Hand"),
        ):
            if not _scope_allows(kind_tag, limb_scope):
                continue
            u_n, l_n, e_n = roles.get(side + u_role), roles.get(side + l_role), roles.get(side + e_role)
            if not (u_n and l_n and e_n) or l_n in seen_lowers:
                continue
            if not all(n in pb for n in (u_n, l_n, e_n)):
                continue
            seen_lowers.add(l_n)
            u_pos = mw @ pb[u_n].head
            l_pos = mw @ pb[l_n].head
            e_pos = mw @ pb[e_n].head
            total = max((l_pos - u_pos).length + (e_pos - l_pos).length, 1e-6)
            raw_r = (e_pos - u_pos).length / total
            gauges.append((tuple(l_pos), raw_r, raw_r, False, soft_ratio, max_ratio))
    return gauges


def _refresh_snapshot(scene=None, depsgraph=None):
    """Collect immutable numeric gauge tuples outside GPU drawing (called on enable & depsgraph_update_post)."""
    if not _STATE["active"]:
        _STATE["snapshot"] = ()
        return
    try:
        import bpy
        arm_name = _STATE["armature_name"]
        if arm_name:
            arm = bpy.data.objects.get(arm_name)
        else:
            active = getattr(bpy.context, "active_object", None)
            arm = active if (active is not None and active.type == "ARMATURE") else None
        if arm is None or arm.type != "ARMATURE":
            _STATE["snapshot"] = ()
            return
        arm_eval = arm.evaluated_get(depsgraph) if depsgraph is not None else arm
        _STATE["snapshot"] = tuple(_collect_limb_gauges(
            arm_eval, _STATE["soft_ratio"], _STATE["max_ratio"], limb_scope=_STATE.get("limb_scope", "ALL"),
        ))
    except Exception as exc:
        if not _STATE["draw_error_logged"]:
            _STATE["draw_error_logged"] = True
            _LOG.warning("Limb Extension HUD snapshot refresh failed: %s", exc)


def _on_depsgraph_post(scene, depsgraph):
    _refresh_snapshot(scene, depsgraph)


def _draw_callback():
    if not _STATE["active"]:
        return
    try:
        import bpy
        import gpu
        from gpu_extras.batch import batch_for_shader

        ctx = bpy.context
        space = getattr(ctx, "space_data", None)
        if space is None or getattr(space, "type", "") != "VIEW_3D":
            return
        if hasattr(space, "overlay") and not space.overlay.show_overlays:
            return
        rv3d = getattr(ctx, "region_data", None)
        if rv3d is None:
            return

        arm_name = _STATE["armature_name"]
        arm = bpy.data.objects.get(arm_name) if arm_name else getattr(ctx, "active_object", None)
        if arm is None or arm.type != "ARMATURE":
            return
        try:
            if not arm.visible_get(view_layer=ctx.view_layer, viewport=space):
                return
        except Exception:
            if arm.hide_viewport or arm.hide_get():
                return

        gauges = _STATE["snapshot"]
        if not gauges:
            # First-frame fallback before depsgraph_update_post fires — reads live pose without triggering depsgraph eval.
            gauges = tuple(_collect_limb_gauges(
                arm, _STATE["soft_ratio"], _STATE["max_ratio"], limb_scope=_STATE.get("limb_scope", "ALL"),
            ))
            _STATE["snapshot"] = gauges
        if not gauges:
            return

        view_inv = rv3d.view_matrix.inverted_safe()
        cam_right = tuple(view_inv.to_3x3().col[0].normalized())
        cam_up = tuple(view_inv.to_3x3().col[1].normalized())
        cam_pos = view_inv.translation
        is_persp = bool(getattr(rv3d, "is_perspective", True))
        ortho_dist = float(getattr(rv3d, "view_distance", 3.0))
        ui_scale = float(getattr(getattr(ctx.preferences, "system", None), "ui_scale", 1.0) or 1.0)

        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        prev_blend = gpu.state.blend_get() if hasattr(gpu.state, "blend_get") else "NONE"
        prev_depth = gpu.state.depth_test_get() if hasattr(gpu.state, "depth_test_get") else "LESS_EQUAL"
        try:
            gpu.state.blend_set("ALPHA")
            gpu.state.depth_test_set("NONE")
            for joint_pos, raw_r, eff_r, live_on, rs, rm in gauges:
                if is_persp:
                    dx = joint_pos[0] - cam_pos.x
                    dy = joint_pos[1] - cam_pos.y
                    dz = joint_pos[2] - cam_pos.z
                    dist = max(0.25, math.sqrt(dx * dx + dy * dy + dz * dz))
                else:
                    dist = max(0.25, ortho_dist)
                radius = max(0.02, min(0.24, dist * 0.022 * max(0.75, min(2.0, ui_scale))))
                thick = radius * 0.24
                _tag, col = classify_extension_color(raw_r, rs, rm)
                fill = max(0.08, min(1.0, (raw_r - 0.75) / 0.27))
                tris = build_arc_strip_triangles(joint_pos, cam_right, cam_up, radius=radius, thickness=thick, fill_frac=fill)
                if tris:
                    batch = batch_for_shader(shader, "TRIS", {"pos": tris})
                    shader.bind()
                    shader.uniform_float("color", col)
                    batch.draw(shader)
                if live_on:
                    eff_fill = max(0.08, min(1.0, (eff_r - 0.75) / 0.27))
                    tick_tris = build_tick_triangles(joint_pos, cam_right, cam_up, radius=radius, thickness=thick, fill_frac=eff_fill)
                    batch_t = batch_for_shader(shader, "TRIS", {"pos": tick_tris})
                    shader.bind()
                    shader.uniform_float("color", COLOR_LIVE_TICK)
                    batch_t.draw(shader)
        finally:
            gpu.state.depth_test_set(prev_depth)
            gpu.state.blend_set(prev_blend)
    except Exception as exc:
        if not _STATE["draw_error_logged"]:
            _STATE["draw_error_logged"] = True
            _LOG.warning("Limb Extension HUD draw error: %s", exc)


def _draw_pixel_callback():
    """Draw subtle numeric % reach labels beside each knee/elbow arc (colorblind-accessible)."""
    if not _STATE["active"]:
        return
    gauges = _STATE["snapshot"]
    if not gauges:
        return
    try:
        import blf
        import bpy
        import gpu
        from bpy_extras import view3d_utils
        from mathutils import Vector
        from . import ui_tokens as tk, viewport_hud

        ctx = bpy.context
        space = getattr(ctx, "space_data", None)
        if space is None or getattr(space, "type", "") != "VIEW_3D":
            return
        if hasattr(space, "overlay") and not space.overlay.show_overlays:
            return
        region, rv3d = getattr(ctx, "region", None), getattr(ctx, "region_data", None)
        if region is None or rv3d is None:
            return
        ui_scale = float(getattr(getattr(ctx.preferences, "system", None), "ui_scale", 1.0) or 1.0)
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        pad_x, pad_y = 5.0 * ui_scale, 3.0 * ui_scale
        prev_blend = gpu.state.blend_get() if hasattr(gpu.state, "blend_get") else "NONE"
        with tk.themed():
            bg = tk.OVERLAY_FILL
            blf.size(0, max(9.0, 10.5 * ui_scale))
            try:
                for joint_pos, raw_r, eff_r, live_on, rs, rm in gauges:
                    p2d = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(joint_pos))
                    if p2d is None:
                        continue
                    tag, col = classify_extension_color(raw_r, rs, rm)
                    if live_on and raw_r > rs + 1e-3:
                        txt = f"{raw_r * 100.0:.0f}%->{eff_r * 100.0:.0f}%"
                    elif tag == "HYPER":
                        txt = f"!{raw_r * 100.0:.0f}%"
                    else:
                        txt = f"{raw_r * 100.0:.0f}%"
                    lx, ly = p2d.x + 12.0 * ui_scale, p2d.y + 8.0 * ui_scale
                    tw, th = blf.dimensions(0, txt)
                    gpu.state.blend_set("ALPHA")
                    viewport_hud._draw_rounded_box(
                        sh, lx - pad_x, ly - pad_y, tw + 2.0 * pad_x, th + 2.0 * pad_y, 4.0 * ui_scale, bg,
                    )
                    blf.color(0, col[0], col[1], col[2], 0.96)
                    blf.position(0, lx, ly, 0.0)
                    blf.draw(0, txt)
            finally:
                gpu.state.blend_set(prev_blend)
    except Exception:
        pass


def _on_load_pre(_dummy=None):
    disable_hud()


def enable_hud(
    armature_name="",
    *,
    soft_ratio=ik_soft.DEFAULT_SOFT_RATIO,
    max_ratio=ik_soft.DEFAULT_MAX_RATIO,
    limb_scope="ALL",
):
    """Install passive POST_VIEW + POST_PIXEL limb extension tension HUD."""
    import bpy

    sc = str(limb_scope or "ALL").upper()
    if sc not in ("LEGS", "ARMS", "ALL"):
        sc = "ALL"
    _STATE["armature_name"] = str(armature_name or "")
    _STATE["soft_ratio"] = float(soft_ratio)
    _STATE["max_ratio"] = float(max_ratio)
    _STATE["limb_scope"] = sc
    _STATE["struct_cache_key"] = None
    _STATE["struct_cache"] = None
    _STATE["draw_error_logged"] = False
    if _STATE["draw_handle"] is None and not bpy.app.background:
        _STATE["draw_handle"] = bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_VIEW")
    if _STATE["pixel_handle"] is None and not bpy.app.background:
        _STATE["pixel_handle"] = bpy.types.SpaceView3D.draw_handler_add(_draw_pixel_callback, (), "WINDOW", "POST_PIXEL")
    if not _STATE["load_hook_registered"]:
        if _on_load_pre not in bpy.app.handlers.load_pre:
            bpy.app.handlers.load_pre.append(_on_load_pre)
        _STATE["load_hook_registered"] = True
    if not _STATE["depsgraph_hook_registered"]:
        if _on_depsgraph_post not in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_post)
        _STATE["depsgraph_hook_registered"] = True
    _STATE["active"] = True
    try:
        deps = bpy.context.evaluated_depsgraph_get() if not bpy.app.background else None
    except Exception:
        deps = None
    _refresh_snapshot(getattr(bpy.context, "scene", None), deps)
    _tag_view3d_redraw()
    return True


def disable_hud():
    """Remove passive POST_VIEW + POST_PIXEL limb extension tension HUD cleanly."""
    try:
        import bpy
        for hkey in ("draw_handle", "pixel_handle"):
            if _STATE[hkey] is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(_STATE[hkey], "WINDOW")
                except Exception:
                    pass
                _STATE[hkey] = None
        if _STATE["load_hook_registered"]:
            try:
                if _on_load_pre in bpy.app.handlers.load_pre:
                    bpy.app.handlers.load_pre.remove(_on_load_pre)
            except Exception:
                pass
            _STATE["load_hook_registered"] = False
        if _STATE["depsgraph_hook_registered"]:
            try:
                if _on_depsgraph_post in bpy.app.handlers.depsgraph_update_post:
                    bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_post)
            except Exception:
                pass
            _STATE["depsgraph_hook_registered"] = False
    except Exception:
        _STATE["draw_handle"] = None
        _STATE["pixel_handle"] = None
        _STATE["load_hook_registered"] = False
        _STATE["depsgraph_hook_registered"] = False
    _STATE["active"] = False
    _STATE["armature_name"] = ""
    _STATE["snapshot"] = ()
    _STATE["struct_cache_key"] = None
    _STATE["struct_cache"] = None
    _tag_view3d_redraw()
    return False


def toggle_hud(
    armature_name="",
    *,
    soft_ratio=ik_soft.DEFAULT_SOFT_RATIO,
    max_ratio=ik_soft.DEFAULT_MAX_RATIO,
    limb_scope="ALL",
):
    if _STATE["active"]:
        return disable_hud()
    return enable_hud(armature_name=armature_name, soft_ratio=soft_ratio, max_ratio=max_ratio, limb_scope=limb_scope)
