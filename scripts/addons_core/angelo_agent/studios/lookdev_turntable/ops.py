# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``lookdev_turntable_ops`` (linear additive halation, Macbeth kit & seamless turntable)."""

from __future__ import annotations

import json
import math
import time

from .._shared.compositor_stack import (
    ensure_group_image_io,
    ensure_owned_effect,
    find_owned_effect,
    keep_terminal_effects_last,
    read_gen_studio,
    remove_owned_effect,
)
from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .spec import LOOKDEV_TURNTABLE_SCHEMA

_ALLOWED_KEYS = frozenset(LOOKDEV_TURNTABLE_SCHEMA["properties"].keys())
_COMP_GROUP_NAME = "Angelo_FilmLook_Group"
_LOOKDEV_STUDIO_TAG = "lookdev_turntable"
_LOOKDEV_EFFECT_NAME = "Angelo_Lookdev_Comp"
_STATE_PROP = "angelo_lookdev_state_v1"


def _load_state(scene):
    raw = scene.get(_STATE_PROP) if scene is not None else None
    if isinstance(raw, str) and raw.strip():
        try:
            d = json.loads(raw)
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def _get_compositor_tree(scene, *, create=False):
    import bpy

    if create and hasattr(scene, "render") and hasattr(scene.render, "use_compositing"):
        scene.render.use_compositing = True
    if hasattr(scene, "use_nodes") and create:
        try:
            scene.use_nodes = True
        except Exception:
            pass

    # Prefer our own dedicated compositor effect when Blender 5.3 compositor_effects is present.
    if getattr(scene, "compositor_effects", None) is not None:
        owned_eff = find_owned_effect(scene, _LOOKDEV_STUDIO_TAG, fallback_name=_LOOKDEV_EFFECT_NAME)
        if owned_eff is not None and owned_eff.node_group is not None:
            if create:
                ensure_group_image_io(owned_eff.node_group, with_input=True, with_output=True)
            return owned_eff.node_group
        # Always scan all effects for an already-spliced film group BEFORE inspecting active (P1-16)
        for eff in scene.compositor_effects:
            ng = getattr(eff, "node_group", None)
            if ng is not None and any(n.name == _COMP_GROUP_NAME for n in ng.nodes):
                if create:
                    ensure_group_image_io(ng, with_input=False, with_output=True)
                return ng
        if not create:
            return None
        # Check if an existing unowned artist compositor group is active
        active_nt = getattr(scene, "compositing_node_group", None)
        if active_nt is not None:
            owner = read_gen_studio(active_nt)
            if owner in ("", _LOOKDEV_STUDIO_TAG):
                ensure_group_image_io(active_nt, with_input=False, with_output=True)
                return active_nt
        # Create our own isolated compositor effect without hijacking compositor_effects.active
        nt = bpy.data.node_groups.new(_LOOKDEV_EFFECT_NAME, "CompositorNodeTree")
        ensure_group_image_io(nt, with_input=True, with_output=True)
        gi = nt.nodes.new("NodeGroupInput")
        gi.location = (-500, 0)
        go = nt.nodes.new("NodeGroupOutput")
        go.location = (520, 0)
        nt.links.new(gi.outputs["Image"], go.inputs["Image"])
        ensure_owned_effect(scene, _LOOKDEV_STUDIO_TAG, _LOOKDEV_EFFECT_NAME, nt, role="film_look")
        return nt

    nt = getattr(scene, "compositing_node_group", None)
    if nt is None and create:
        nt = bpy.data.node_groups.new(_LOOKDEV_EFFECT_NAME, "CompositorNodeTree")
        if hasattr(scene, "compositing_node_group"):
            scene.compositing_node_group = nt
        elif getattr(scene, "node_tree", None) is not None:
            nt = scene.node_tree
    if nt is not None and create:
        ensure_group_image_io(nt, with_input=False, with_output=True)
    return nt


def _install_film_look_group(
    scene,
    state,
    *,
    preset="KODAK_2383",
    halation=0.25,
    halation_thresh=1.2,
    bloom=0.15,
    anamorphic_streak=0.0,
    dispersion=0.004,
    vignette=0.12,
    grain=0.06,
):
    """Splice a single removable scene-linear filmic look group before output WITHOUT clobbering existing artist chains."""
    import bpy
    from .solver import FILM_PRESET_PARAMS

    spec = FILM_PRESET_PARAMS.get(str(preset).upper(), FILM_PRESET_PARAMS["KODAK_2383"])
    nt = _get_compositor_tree(scene, create=True)
    is_owned_effect = read_gen_studio(nt) == _LOOKDEV_STUDIO_TAG
    rl = next((n for n in nt.nodes if n.type == ("GROUP_INPUT" if is_owned_effect else "R_LAYERS")), None)
    if rl is None:
        rl = nt.nodes.new("NodeGroupInput" if is_owned_effect else "CompositorNodeRLayers")
        rl.location = (-500, 0)
    out_n = next((n for n in nt.nodes if n.type in {"GROUP_OUTPUT", "COMPOSITE"}), None)
    if out_n is None:
        out_n = nt.nodes.new("NodeGroupOutput") if hasattr(nt, "interface") else nt.nodes.new("CompositorNodeComposite")
        out_n.location = (520, 0)

    # Build the new sub-tree BEFORE touching existing compositor links (atomic swap!)
    sub = bpy.data.node_groups.new(f"{_COMP_GROUP_NAME}_{scene.name}", "CompositorNodeTree")
    sub.interface.new_socket(name="Image", in_out="INPUT", socket_type="NodeSocketColor")
    sub.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")

    gi = sub.nodes.new("NodeGroupInput")
    gi.location = (-760, 0)
    go = sub.nodes.new("NodeGroupOutput")
    go.location = (820, 0)

    # 1. Color balance (Blender 5.3 unified node inputs: Type='Lift/Gamma/Gain', RGBA Lift/Gamma/Gain)
    cb = sub.nodes.new("CompositorNodeColorBalance")
    cb.location = (-520, 40)
    if "Type" in cb.inputs:
        cb.inputs["Type"].default_value = "Lift/Gamma/Gain"
    elif hasattr(cb, "correction_method"):
        cb.correction_method = "LIFT_GAMMA_GAIN"
    for sock_name, rgb_key in (("Lift", "lift"), ("Gamma", "gamma"), ("Gain", "gain")):
        rgb = tuple(float(c) for c in spec[rgb_key][:3])
        rgba_sock = next((s for s in cb.inputs if s.name == sock_name and s.type == "RGBA"), None)
        if rgba_sock is not None:
            rgba_sock.default_value = (rgb[0], rgb[1], rgb[2], 1.0)
        elif hasattr(cb, rgb_key):
            setattr(cb, rgb_key, rgb)
    img_in = next((s for s in cb.inputs if s.name == "Image"), cb.inputs[0])
    sub.links.new(gi.outputs["Image"], img_in)
    cur = cb.outputs[0]

    # 2. Saturation from preset (makes BLEACH_BYPASS genuinely desaturate!)
    sat_val = float(spec.get("sat", 1.0))
    if abs(sat_val - 1.0) > 1e-4:
        hsv = sub.nodes.new("CompositorNodeHueSat")
        hsv.location = (-320, 40)
        if "Saturation" in hsv.inputs:
            hsv.inputs["Saturation"].default_value = sat_val
        sub.links.new(cur, hsv.inputs[0])
        cur = hsv.outputs[0]

    # 3. Scene-linear additive halation + bloom via Glare Fog Glow using spec['halation_tint']
    if float(halation) > 1e-4 or float(bloom) > 1e-4:
        glare = sub.nodes.new("CompositorNodeGlare")
        glare.location = (-120, 40)
        ht = spec.get("halation_tint") or (1.0, 0.2, 0.05)
        if "Type" in glare.inputs:
            glare.inputs["Type"].default_value = "Fog Glow"
            if "Quality" in glare.inputs:
                glare.inputs["Quality"].default_value = "Medium"
            if "Threshold" in glare.inputs:
                glare.inputs["Threshold"].default_value = float(halation_thresh)
            if "Strength" in glare.inputs:
                glare.inputs["Strength"].default_value = float(max(0.0, min(1.0, halation + bloom)))
            if "Tint" in glare.inputs and float(halation) > 1e-4:
                h_w = float(halation) / max(float(halation) + float(bloom), 1e-6)
                glare.inputs["Tint"].default_value = (
                    1.0 - h_w + h_w * float(ht[0]),
                    1.0 - h_w + h_w * float(ht[1]),
                    1.0 - h_w + h_w * float(ht[2]),
                    1.0,
                )
        else:
            glare.glare_type = "FOG_GLOW"
            glare.quality = "MEDIUM"
            glare.threshold = float(halation_thresh)
            glare.mix = float(max(-1.0, min(1.0, -1.0 + (halation + bloom))))
        sub.links.new(cur, glare.inputs[0])
        cur = glare.outputs[0]

    # 4. Horizontal anamorphic streak glare
    if float(anamorphic_streak) > 1e-4:
        st_n = sub.nodes.new("CompositorNodeGlare")
        st_n.location = (60, 40)
        if "Type" in st_n.inputs:
            st_n.inputs["Type"].default_value = "Streaks"
            if "Streaks" in st_n.inputs:
                st_n.inputs["Streaks"].default_value = 2
            if "Streaks Angle" in st_n.inputs:
                st_n.inputs["Streaks Angle"].default_value = 0.0
            if "Threshold" in st_n.inputs:
                st_n.inputs["Threshold"].default_value = float(halation_thresh)
            if "Strength" in st_n.inputs:
                st_n.inputs["Strength"].default_value = float(max(0.0, min(1.0, anamorphic_streak)))
        sub.links.new(cur, st_n.inputs[0])
        cur = st_n.outputs[0]

    # 5. Subtle chromatic dispersion
    if float(dispersion) > 1e-5:
        ld = sub.nodes.new("CompositorNodeLensdist")
        ld.location = (220, 40)
        if "Dispersion" in ld.inputs:
            ld.inputs["Dispersion"].default_value = float(dispersion)
        sub.links.new(cur, ld.inputs[0])
        cur = ld.outputs[0]

    # 6. Optical lens vignette via EllipseMask -> Blur -> ShaderNodeMix(RGBA, MULTIPLY)
    if float(vignette) > 1e-4:
        try:
            em = sub.nodes.new("CompositorNodeEllipseMask")
            em.location = (180, -240)
            if "Size" in em.inputs:
                em.inputs["Size"].default_value = (0.85, 0.85)
            bl = sub.nodes.new("CompositorNodeBlur")
            bl.location = (340, -240)
            if "Size" in bl.inputs:
                bl.inputs["Size"].default_value = (240.0, 240.0)
            mx = sub.nodes.new("ShaderNodeMix")
            mx.data_type = "RGBA"
            mx.blend_type = "MULTIPLY"
            mx.location = (440, 40)
            mx.inputs[0].default_value = float(max(0.0, min(1.0, vignette)))
            sub.links.new(em.outputs[0], bl.inputs[0])
            sub.links.new(cur, mx.inputs[6])
            sub.links.new(bl.outputs[0], mx.inputs[7])
            cur = mx.outputs[2]
        except Exception:
            pass

    # 7. Fine film grain via ShaderNodeTexNoise -> ShaderNodeMix(RGBA, OVERLAY)
    if float(grain) > 1e-4:
        try:
            gn = sub.nodes.new("ShaderNodeTexNoise")
            gn.location = (440, -240)
            if "Scale" in gn.inputs:
                gn.inputs["Scale"].default_value = 420.0
            gm = sub.nodes.new("ShaderNodeMix")
            gm.data_type = "RGBA"
            gm.blend_type = "OVERLAY"
            gm.location = (620, 40)
            gm.inputs[0].default_value = float(max(0.0, min(0.5, grain)))
            sub.links.new(cur, gm.inputs[6])
            sub.links.new(gn.outputs["Color"], gm.inputs[7])
            cur = gm.outputs[2]
        except Exception:
            pass

    sub.links.new(cur, go.inputs["Image"])

    # Splice non-destructively into existing upstream of out_n (never wipe artist grade / matchmove comp!)
    old_n = next((n for n in nt.nodes if n.name == _COMP_GROUP_NAME), None)
    upstream_sock = None
    if old_n is not None:
        if old_n.inputs[0].links:
            upstream_sock = old_n.inputs[0].links[0].from_socket
        old_ng = old_n.node_tree
        old_n.node_tree = sub
        old_n.label = f"Angelo Film Look ({preset})"
        if old_ng is not None and old_ng.users == 0:
            bpy.data.node_groups.remove(old_ng)
        grp = old_n
    else:
        if out_n.inputs[0].links:
            upstream_sock = out_n.inputs[0].links[0].from_socket
        else:
            upstream_sock = rl.outputs[0]
        state["comp_upstream"] = {
            "node": upstream_sock.node.name,
            "socket": getattr(upstream_sock, "identifier", upstream_sock.name),
        }
        grp = nt.nodes.new("CompositorNodeGroup")
        grp.name = _COMP_GROUP_NAME
        grp.label = f"Angelo Film Look ({preset})"
        grp.node_tree = sub
        grp.location = (
            0.5 * (upstream_sock.node.location.x + out_n.location.x),
            0.5 * (upstream_sock.node.location.y + out_n.location.y),
        )
        nt.links.new(upstream_sock, grp.inputs[0])
        nt.links.new(grp.outputs[0], out_n.inputs[0])

    # Keep any terminal post-pass effects (such as Painterly Paper) last in the compositor stack (P1-15)
    keep_terminal_effects_last(scene)

    return {
        "compositor_tree": nt.name,
        "group_name": grp.name,
        "saturation": sat_val,
        "vignette": float(vignette),
        "anamorphic_streak": float(anamorphic_streak),
        "grain_strength": float(grain),
        "spliced_upstream": (state.get("comp_upstream") or {}).get("node"),
    }


def _remove_film_look_group(scene, state):
    import bpy

    nt = _get_compositor_tree(scene, create=False)
    if nt is None:
        return False
    grp = next((n for n in nt.nodes if n.name == _COMP_GROUP_NAME), None)
    if grp is None:
        return False
    # Reconnect exact upstream -> downstream before removing group
    src_sock = None
    in_links = list(grp.inputs[0].links)
    if in_links:
        src_sock = in_links[0].from_socket
    elif isinstance(state.get("comp_upstream"), dict):
        up_node = nt.nodes.get(state["comp_upstream"].get("node", ""))
        if up_node is not None:
            sid = state["comp_upstream"].get("socket", "")
            src_sock = next((s for s in up_node.outputs if getattr(s, "identifier", s.name) == sid or s.name == sid), up_node.outputs[0] if up_node.outputs else None)
    out_links = list(grp.outputs[0].links)
    if src_sock is not None and out_links:
        for ol in out_links:
            nt.links.new(src_sock, ol.to_socket)
    sub = grp.node_tree
    nt.nodes.remove(grp)
    if sub is not None and sub.users == 0:
        bpy.data.node_groups.remove(sub)
    state.pop("comp_upstream", None)
    if read_gen_studio(nt) == _LOOKDEV_STUDIO_TAG:
        remove_owned_effect(scene, _LOOKDEV_STUDIO_TAG, fallback_name=_LOOKDEV_EFFECT_NAME)
    return True


def _build_lookdev_kit(scene, *, include_macbeth=True, include_spheres=True, offset_xyz=(0.0, -1.5, 0.0)):
    """Build calibrated linear Rec.709 24-patch Macbeth ColorChecker + invisible-to-GI smooth chrome & 18% grey balls."""
    import bmesh
    import bpy
    from .solver import MACBETH_24_LINEAR_REC709

    col = bpy.data.collections.get("Angelo_Lookdev_Kit") or bpy.data.collections.new("Angelo_Lookdev_Kit")
    if col.name not in scene.collection.children:
        scene.collection.children.link(col)
    created = []
    ox, oy, oz = float(offset_xyz[0]), float(offset_xyz[1]), float(offset_xyz[2])

    def _hide_from_gi(obj):
        for flag in ("visible_shadow", "visible_diffuse", "visible_glossy", "visible_transmission"):
            if hasattr(obj, flag):
                setattr(obj, flag, False)

    if include_spheres:
        for nm, loc, base_rgb, metal, rough, spec_ior in (
            ("Angelo_Lookdev_Grey18", (ox - 0.35, oy, oz + 0.25), (0.18, 0.18, 0.18, 1.0), 0.0, 1.0, 0.0),
            ("Angelo_Lookdev_Chrome", (ox + 0.35, oy, oz + 0.25), (0.95, 0.95, 0.95, 1.0), 1.0, 0.01, 0.5),
        ):
            obj = bpy.data.objects.get(nm)
            if obj is None:
                bm = bmesh.new()
                bmesh.ops.create_uvsphere(bm, u_segments=64, v_segments=32, radius=0.12)
                mesh = bpy.data.meshes.new(nm)
                bm.to_mesh(mesh)
                bm.free()
                if len(mesh.polygons):
                    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
                mesh.update()
                obj = bpy.data.objects.new(nm, mesh)
                col.objects.link(obj)
            obj.location = loc
            mat = bpy.data.materials.get(f"{nm}_Mat") or bpy.data.materials.new(f"{nm}_Mat")
            if getattr(mat, "node_tree", None) is None:
                mat.use_nodes = True
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf:
                bsdf.inputs["Base Color"].default_value = base_rgb
                bsdf.inputs["Metallic"].default_value = metal
                bsdf.inputs["Roughness"].default_value = rough
                if "Specular IOR Level" in bsdf.inputs:
                    bsdf.inputs["Specular IOR Level"].default_value = spec_ior
            obj.data.materials.clear()
            obj.data.materials.append(mat)
            _hide_from_gi(obj)
            created.append(obj.name)

    if include_macbeth:
        nm = "Angelo_Macbeth_24"
        obj = bpy.data.objects.get(nm)
        bm = bmesh.new()
        pw, ph, gap = 0.055, 0.055, 0.008
        for idx, (_pname, _rgb) in enumerate(MACBETH_24_LINEAR_REC709):
            row, col_i = divmod(idx, 6)
            x0 = (col_i - 3.0) * (pw + gap)
            z0 = (3 - row) * (ph + gap) + 0.05
            v0 = bm.verts.new((x0, 0.0, z0))
            v1 = bm.verts.new((x0 + pw, 0.0, z0))
            v2 = bm.verts.new((x0 + pw, 0.0, z0 + ph))
            v3 = bm.verts.new((x0, 0.0, z0 + ph))
            f = bm.faces.new((v0, v1, v2, v3))
            f.material_index = idx
        mesh = bpy.data.meshes.new(nm) if obj is None else obj.data
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        mesh.materials.clear()
        for idx, (pname, rgb) in enumerate(MACBETH_24_LINEAR_REC709):
            mname = f"Angelo_Macbeth_{idx + 1:02d}_{pname.replace(' ', '_')}"
            mat = bpy.data.materials.get(mname) or bpy.data.materials.new(mname)
            if getattr(mat, "node_tree", None) is None:
                mat.use_nodes = True
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf:
                bsdf.inputs["Base Color"].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
                bsdf.inputs["Roughness"].default_value = 1.0
                if "Specular IOR Level" in bsdf.inputs:
                    bsdf.inputs["Specular IOR Level"].default_value = 0.0
            mesh.materials.append(mat)
        if obj is None:
            obj = bpy.data.objects.new(nm, mesh)
            col.objects.link(obj)
        obj.location = (ox, oy, oz)
        _hide_from_gi(obj)
        created.append(obj.name)

    return created


def _clear_and_set_linear_keys(target_id, data_path, index, k0, k1):
    """Clear stale keys on ``(data_path, index)``, insert 2 seamless keys, and force LINEAR via Blender 5.3 slotted API."""
    ad = getattr(target_id, "animation_data", None)
    if ad and ad.action:
        try:
            from bpy_extras import anim_utils

            bag = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
            if bag is not None:
                for fc in list(getattr(bag, "fcurves", ())):
                    if fc.data_path == data_path and fc.array_index == index:
                        bag.fcurves.remove(fc)
        except Exception:
            for fc in list(getattr(ad.action, "fcurves", ())):
                if fc.data_path == data_path and fc.array_index == index:
                    ad.action.fcurves.remove(fc)

    f0, v0 = k0
    f1, v1 = k1
    # Insert keys at both frames
    def _set_val(v):
        attr = getattr(target_id, data_path)
        attr[index] = v

    _set_val(v0)
    target_id.keyframe_insert(data_path=data_path, index=index, frame=f0)
    _set_val(v1)
    target_id.keyframe_insert(data_path=data_path, index=index, frame=f1)

    linear_ok = False
    ad = getattr(target_id, "animation_data", None)
    if ad and ad.action:
        try:
            from bpy_extras import anim_utils

            bag = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
            for fc in getattr(bag, "fcurves", ()):
                if fc.data_path == data_path and fc.array_index == index:
                    for kp in fc.keyframe_points:
                        kp.interpolation = "LINEAR"
                    linear_ok = all(kp.interpolation == "LINEAR" for kp in fc.keyframe_points)
        except Exception:
            for fc in getattr(ad.action, "fcurves", ()):
                if fc.data_path == data_path and fc.array_index == index:
                    for kp in fc.keyframe_points:
                        kp.interpolation = "LINEAR"
                    linear_ok = all(kp.interpolation == "LINEAR" for kp in fc.keyframe_points)
    return linear_ok


def apply_lookdev_turntable_ops(context, operation):
    """Execute ``lookdev_turntable_ops`` live."""
    import bpy
    import numpy as np
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "lookdev_turntable_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    if scene is None:
        return make_error_receipt("lookdev_turntable_ops", "VALIDATION", "No active scene")

    dry_run = bool(p.get("dry_run", False))
    vt = str(getattr(scene.view_settings, "view_transform", "AgX"))
    look = str(getattr(scene.view_settings, "look", "None"))
    state = _load_state(scene)

    if op in {"INSPECT", "DIAGNOSE"}:
        preset = str(state.get("preset") or p.get("preset", "KODAK_2383"))
        dbl = solver.check_double_tonemap(preset, vt) if state.get("film_look_active") else False
        warnings = []
        if dbl:
            warnings.append({
                "code": "LT_DOUBLE_TONEMAP",
                "severity": "warn",
                "msg": f"Display-referred preset '{preset}' is active under '{vt}'; consider NEUTRAL_ACES or Standard view.",
            })
        return make_measured_receipt(
            "lookdev_turntable_ops", op,
            measured={
                "view_transform": vt,
                "look": look,
                "film_look_active": bool(state.get("film_look_active", False)),
                "preset": state.get("preset"),
                "double_tonemap": dbl,
                "turntable": state.get("turntable"),
                "lookdev_kit": [nm for nm in ("Angelo_Macbeth_24", "Angelo_Lookdev_Grey18", "Angelo_Lookdev_Chrome") if nm in bpy.data.objects],
            },
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "FILM_LOOK":
        act = str(p.get("film_action", "APPLY")).upper()
        preset = str(p.get("preset", "KODAK_2383")).upper()
        dbl = solver.check_double_tonemap(preset, vt)
        warnings = []
        if act != "REMOVE" and dbl:
            warnings.append({
                "code": "LT_DOUBLE_TONEMAP",
                "severity": "warn",
                "msg": f"Preset '{preset}' is display-referred while view_transform is '{vt}'.",
            })
        if act == "REMOVE":
            removed = _remove_film_look_group(scene, state) if not dry_run else bool(state.get("film_look_active"))
            if not dry_run:
                state["film_look_active"] = False
                scene[_STATE_PROP] = json.dumps(state, sort_keys=True)
            return make_measured_receipt(
                "lookdev_turntable_ops", op,
                measured={"dry_run": dry_run, "removed": removed, "view_transform": vt},
                changed=[scene.name] if (not dry_run and removed) else [],
                scene_changed=not dry_run and removed,
                undo_steps=0 if dry_run else 1,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        meta = {}
        if not dry_run:
            meta = _install_film_look_group(
                scene,
                state,
                preset=preset,
                halation=float(p.get("halation_strength", 0.25)),
                halation_thresh=float(p.get("halation_threshold", 1.2)),
                bloom=float(p.get("bloom_strength", 0.15)),
                anamorphic_streak=float(p.get("anamorphic_streak", 0.0)),
                dispersion=float(p.get("dispersion", 0.004)),
                vignette=float(p.get("vignette", 0.12)),
                grain=float(p.get("grain_strength", 0.06)),
            )
            state["film_look_active"] = True
            state["preset"] = preset
            scene[_STATE_PROP] = json.dumps(state, sort_keys=True)
        return make_measured_receipt(
            "lookdev_turntable_ops", op,
            measured={"dry_run": dry_run, "preset": preset, "view_transform": vt, "double_tonemap": dbl, **meta},
            warnings=warnings,
            changed=[scene.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ADD_LOOKDEV_KIT":
        # Place kit clear of active hero bounding box (or -1.5m Y default) so it never clips inside the hero
        offset_xyz = (0.0, -1.5, 0.0)
        tgt_o = bpy.data.objects.get(str(p["target_object"])) if p.get("target_object") else getattr(context, "active_object", None)
        if tgt_o is not None and tgt_o.type == "MESH":
            from mathutils import Vector

            wbb = [tgt_o.matrix_world @ Vector(c) for c in tgt_o.bound_box]
            min_y = min(v.y for v in wbb)
            cx = 0.5 * (min(v.x for v in wbb) + max(v.x for v in wbb))
            min_z = min(v.z for v in wbb)
            offset_xyz = (cx, min_y - 0.65, min_z)
        created = _build_lookdev_kit(
            scene,
            include_macbeth=bool(p.get("include_macbeth", True)),
            include_spheres=bool(p.get("include_spheres", True)),
            offset_xyz=offset_xyz,
        ) if not dry_run else ["Angelo_Macbeth_24", "Angelo_Lookdev_Grey18", "Angelo_Lookdev_Chrome"]
        return make_measured_receipt(
            "lookdev_turntable_ops", op,
            measured={"dry_run": dry_run, "kit_objects": created, "macbeth_space": "LINEAR_REC709_D65", "gi_invisible": True},
            changed=created if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BUILD_TURNTABLE":
        sched = solver.turntable_schedule(int(p.get("frame_start", 1)), int(p.get("frame_count", 72)))
        spin_hdri = bool(p.get("spin_hdri", True))
        changed = []
        linear_ok = True
        hdri_animated = False
        if not dry_run:
            pivot = bpy.data.objects.get("Angelo_Turntable_Pivot")
            if pivot is None:
                pivot = bpy.data.objects.new("Angelo_Turntable_Pivot", None)
                pivot.empty_display_type = "CIRCLE"
                scene.collection.objects.link(pivot)

            targets = [bpy.data.objects[n] for n in (p.get("target_objects") or ()) if n in bpy.data.objects]
            if not targets and p.get("target_object") and p["target_object"] in bpy.data.objects:
                targets = [bpy.data.objects[p["target_object"]]]
            # Walk up parent chains to root objects so child meshes still spin cleanly with their rig/parent
            roots = []
            seen_r = set()
            for tgt in targets:
                cur = tgt
                while cur.parent is not None and cur.parent is not pivot:
                    cur = cur.parent
                if cur is not pivot and cur.name not in seen_r:
                    roots.append(cur)
                    seen_r.add(cur.name)

            if roots:
                cx = sum(o.matrix_world.translation.x for o in roots) / len(roots)
                cy = sum(o.matrix_world.translation.y for o in roots) / len(roots)
                cz = sum(o.matrix_world.translation.z for o in roots) / len(roots)
                pivot.location = (cx, cy, cz)

            pivot.rotation_mode = "XYZ"
            linear_ok = _clear_and_set_linear_keys(
                pivot, "rotation_euler", 2,
                (sched["frame_start"], 0.0),
                (sched["key_end_frame"], 2.0 * math.pi),
            )
            for rt in roots:
                if rt.parent is None:
                    mw = rt.matrix_world.copy()
                    rt.parent = pivot
                    rt.matrix_world = mw

            # Spin World HDRI Mapping node Z rotation over the exact same seamless schedule when spin_hdri=True
            if spin_hdri and getattr(scene, "world", None) is not None and getattr(scene.world, "node_tree", None) is not None:
                wnt = scene.world.node_tree
                mapping = next((n for n in wnt.nodes if n.type == "MAPPING"), None)
                if mapping is not None and "Rotation" in mapping.inputs:
                    rot_in = mapping.inputs["Rotation"]
                    rot_in.default_value[2] = 0.0
                    rot_in.keyframe_insert(data_path="default_value", index=2, frame=sched["frame_start"])
                    rot_in.default_value[2] = 2.0 * math.pi
                    rot_in.keyframe_insert(data_path="default_value", index=2, frame=sched["key_end_frame"])
                    hdri_animated = True

            scene.frame_start = sched["frame_start"]
            scene.frame_end = sched["render_end_frame"]
            state["turntable"] = sched
            scene[_STATE_PROP] = json.dumps(state, sort_keys=True)
            stamp_angelo_gen_tag(pivot, studio="lookdev_turntable", gen_id="Angelo_Turntable_Pivot", input_hash=stable_input_hash(sched))
            changed.append(pivot.name)

        return make_measured_receipt(
            "lookdev_turntable_ops", op,
            measured={
                "dry_run": dry_run,
                **sched,
                "loop_seamless": bool(sched["loop_seamless"] and linear_ok),
                "linear_verified": linear_ok,
                "spin_hdri": spin_hdri,
                "hdri_animated": hdri_animated,
            },
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BUILD_PASS_WIPE":
        passes = list(p.get("passes") or ["WIREFRAME", "CLAY", "ALBEDO", "FINAL"])
        f0 = int(p.get("frame_start", 1))
        total = max(len(passes) * 4, int(p.get("frame_count", 72)))
        step = total // len(passes)
        segments = []
        for idx, pname in enumerate(passes):
            s0 = f0 + idx * step
            s1 = (f0 + (idx + 1) * step - 1) if idx < len(passes) - 1 else (f0 + total - 1)
            segments.append({"pass": pname, "frame_start": s0, "frame_end": s1})
        if not dry_run:
            state["pass_wipe"] = segments
            scene[_STATE_PROP] = json.dumps(state, sort_keys=True)
        return make_measured_receipt(
            "lookdev_turntable_ops", op,
            measured={"dry_run": dry_run, "segments": segments, "schedule_saved": not dry_run},
            changed=[scene.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PROBE":
        # Deterministic scene BSDF albedo & exposure audit (explicitly excludes Angelo Macbeth / Lookdev kit swatches)
        lumas = []
        for mat in bpy.data.materials:
            if mat.name.startswith(("Angelo_Macbeth_", "Angelo_Lookdev_")):
                continue
            nt_m = getattr(mat, "node_tree", None)
            if nt_m is None:
                continue
            bsdf = next((n for n in nt_m.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue
            bc = bsdf.inputs["Base Color"].default_value
            lum = 0.2126 * float(bc[0]) + 0.7152 * float(bc[1]) + 0.0722 * float(bc[2])
            lumas.append(lum)
        exp_mult = 2.0 ** float(getattr(scene.view_settings, "exposure", 0.0))
        if lumas:
            arr = np.asarray(lumas, dtype=np.float64) * exp_mult
            probe = {
                "probe_kind": "BSDF_ALBEDO_EXPOSURE_AUDIT",
                "materials_sampled": len(lumas),
                "p50": round(float(np.percentile(arr, 50)), 4),
                "p99": round(float(np.percentile(arr, 99)), 4),
                "clipped_pct": round(float((arr > 1.0).mean()) * 100.0, 2),
            }
        else:
            probe = {
                "probe_kind": "BSDF_ALBEDO_EXPOSURE_AUDIT",
                "materials_sampled": 0,
                "p50": 0.0,
                "p99": 0.0,
                "clipped_pct": 0.0,
            }
        return make_measured_receipt(
            "lookdev_turntable_ops", op,
            measured={"view_transform": vt, "look": look, "probe": probe},
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("lookdev_turntable_ops", "UNSUPPORTED_OP", f"Unknown lookdev_turntable_ops op: {op}", field="operation")


__all__ = ("apply_lookdev_turntable_ops",)
