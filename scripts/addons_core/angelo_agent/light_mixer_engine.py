# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive Post-Render Light Mixer (live Compositor Light Groups) & Gobo/IES engine for Blender 5.3."""

import json

try:
    import bpy
except ImportError:
    bpy = None

try:
    import numpy as np
except ImportError:
    np = None

from .light_gobo_engine import apply_gobo_ies_projector, build_ies_lm63_text  # noqa: F401
from .light_mixer_spec import (
    GOBO_PATTERNS,  # noqa: F401
    GOBO_PROP,  # noqa: F401
    LIGHT_MIXER_PROP,
    compute_pushed_light_params,
    default_channel,
    default_mixer_store,
    effective_channel_gains,
    parse_mixer_store,
    sanitize_group_label,
    serialize_mixer_store,
    tint_rgb_to_temp_k,
)

COMPOSITOR_MIXER_GROUP = "Angelo_LightMixer_Comp"


def load_mixer_store(scene):
    raw = scene.get(LIGHT_MIXER_PROP)
    return parse_mixer_store(raw) if raw else default_mixer_store()


def save_mixer_store(scene, store):
    norm = parse_mixer_store(store)
    scene[LIGHT_MIXER_PROP] = serialize_mixer_store(norm)
    return norm


def _ensure_view_layer_lightgroup(view_layer, group_label):
    lgs = getattr(view_layer, "lightgroups", None)
    if lgs is None:
        return
    if group_label not in lgs:
        lgs.add(name=group_label)


def _world_bg_node(world):
    if world is None or not getattr(world, "use_nodes", False) or world.node_tree is None:
        return None
    for node in world.node_tree.nodes:
        if node.type == "BACKGROUND":
            return node
    return None


def _ensure_compositor_group(scene, track_id=None):
    """Return the scene's Blender 5.3 CompositorNodeTree, creating one with an Image output if absent."""
    if hasattr(scene, "use_nodes"):
        try:
            scene.use_nodes = True
        except Exception:
            pass
    group = getattr(scene, "compositing_node_group", None)
    if group is None:
        group = bpy.data.node_groups.new(COMPOSITOR_MIXER_GROUP, "CompositorNodeTree")
        if callable(track_id):
            track_id(group)
        group.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        scene.compositing_node_group = group
    else:
        has_out = any(it.item_type == "SOCKET" and it.in_out == "OUTPUT" for it in getattr(group.interface, "items_tree", ()))
        if not has_out:
            group.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    return group


def _has_managed_compositor_mixer(scene):
    group = getattr(scene, "compositing_node_group", None)
    if group is None:
        return False
    return any(bool(n.get("angelo_lm_node")) for n in group.nodes)


def _collect_splice_targets(group, scene=None, view_layer=None):
    """Find downstream non-managed compositor sockets ONLY for the matching scene/view_layer Render Layers node."""
    targets, seen, orig_links = [], set(), []
    prev_outs = [n for n in group.nodes if n.get("angelo_lm_output")]
    if prev_outs:
        for out_n in prev_outs:
            for lk in list(group.links):
                if lk.from_node == out_n and (not lk.to_node.get("angelo_lm_node") or lk.to_node.bl_idname == "NodeGroupOutput"):
                    key = (lk.to_node.name, lk.to_socket.name)
                    if key not in seen:
                        seen.add(key)
                        targets.append((lk.to_node, lk.to_socket))
        return targets
    vl_name = getattr(view_layer, "name", "") if view_layer is not None else ""
    for node in group.nodes:
        if node.bl_idname != "CompositorNodeRLayers" or node.get("angelo_lm_node"):
            continue
        node_scene = getattr(node, "scene", None)
        if scene is not None and node_scene is not None and node_scene != scene:
            continue
        node_layer = getattr(node, "layer", "") or ""
        if vl_name and node_layer and node_layer != vl_name:
            continue
        img_sock = node.outputs.get("Image") or (node.outputs[0] if node.outputs else None)
        if img_sock is None:
            continue
        for lk in list(img_sock.links):
            if not lk.to_node.get("angelo_lm_node"):
                key = (lk.to_node.name, lk.to_socket.name)
                if key not in seen:
                    seen.add(key)
                    targets.append((lk.to_node, lk.to_socket))
                    orig_links.append([node.name, img_sock.name, lk.to_node.name, lk.to_socket.name])
                group.links.remove(lk)
    if orig_links and "angelo_lm_orig_links" not in group:
        group["angelo_lm_orig_links"] = json.dumps(orig_links)
    return targets


def sync_compositor_light_mixer(scene, view_layer=None, neutral=False, track_id=None):
    """Build or update live Blender 5.3 Compositor Light Group mixer nodes without clobbering user graphs."""
    if bpy is None or scene is None:
        return {"node_group": None, "channels_wired": [], "gains": {}, "neutral": bool(neutral)}
    vl = view_layer or (scene.view_layers[0] if scene.view_layers else None)
    store = load_mixer_store(scene)
    order = list(store["order"])
    if vl is not None:
        for gname in order:
            _ensure_view_layer_lightgroup(vl, gname)

    group = _ensure_compositor_group(scene, track_id=track_id)
    splice_targets = _collect_splice_targets(group, scene=scene, view_layer=vl)
    for node in list(group.nodes):
        if node.get("angelo_lm_node") and node.bl_idname != "NodeGroupOutput":
            group.nodes.remove(node)

    def _tag(node, grp=None):
        node["angelo_lm_node"] = True
        if grp is not None:
            node["angelo_lm_group"] = grp
        return node

    rl = _tag(group.nodes.new("CompositorNodeRLayers"))
    rl.name = "Angelo_LM_RLayers"
    rl.location = (-560, 0)
    rl.scene = scene
    if vl is not None:
        rl.layer = vl.name

    gains = {g: (1.0, 1.0, 1.0) for g in order} if neutral else effective_channel_gains(store["channels"])

    has_any_combined = any(rl.outputs.get(f"Combined_{g}") is not None for g in order)
    fallback_image = rl.outputs.get("Image") or (rl.outputs[0] if rl.outputs else None)

    scaled_sockets = []
    combined_count = 0
    for idx, gname in enumerate(order):
        pass_sock = rl.outputs.get(f"Combined_{gname}")
        if pass_sock is not None:
            combined_count += 1
        elif not has_any_combined and idx == 0:
            pass_sock = fallback_image
        gr, gg, gb = gains.get(gname, (1.0, 1.0, 1.0))
        y_pos = -idx * 220

        rgb = _tag(group.nodes.new("CompositorNodeRGB"), grp=gname)
        rgb.name = f"Angelo_LM_Gain_{gname}"
        rgb.location = (-260, y_pos - 70)
        rgb.outputs[0].default_value = (float(gr), float(gg), float(gb), 1.0)

        mul = _tag(group.nodes.new("ShaderNodeMix"), grp=gname)
        mul.name = f"Angelo_LM_Mul_{gname}"
        mul.data_type = "RGBA"
        mul.blend_type = "MULTIPLY"
        mul.clamp_result = False
        mul.location = (-20, y_pos)
        mul.inputs[0].default_value = 1.0
        mul.inputs[6].default_value = (0.0, 0.0, 0.0, 1.0)
        if pass_sock is not None:
            group.links.new(pass_sock, mul.inputs[6])
        group.links.new(rgb.outputs[0], mul.inputs[7])
        scaled_sockets.append(mul.outputs[2])

    final_sock = None
    if scaled_sockets:
        final_sock = scaled_sockets[0]
        for idx, sock in enumerate(scaled_sockets[1:], start=1):
            add = _tag(group.nodes.new("ShaderNodeMix"))
            add.name = f"Angelo_LM_Add_{idx}"
            add.data_type = "RGBA"
            add.blend_type = "ADD"
            add.clamp_result = False
            add.location = (220 + (idx - 1) * 180, -idx * 80)
            add.inputs[0].default_value = 1.0
            group.links.new(final_sock, add.inputs[6])
            group.links.new(sock, add.inputs[7])
            final_sock = add.outputs[2]
    else:
        final_sock = rl.outputs.get("Image") or (rl.outputs[0] if rl.outputs else None)

    out_x = 320 + max(0, len(scaled_sockets) - 1) * 180
    out_node = next((n for n in group.nodes if n.bl_idname == "NodeGroupOutput"), None)
    if out_node is None:
        out_node = _tag(group.nodes.new("NodeGroupOutput"))
        out_node.name = "Angelo_LM_Composite"
        out_node.location = (out_x, 80)
    viewer = _tag(group.nodes.new("CompositorNodeViewer"))
    viewer.name = "Angelo_LM_Viewer"
    viewer.location = (out_x, -120)

    if final_sock is not None:
        final_sock.node["angelo_lm_output"] = True
        if splice_targets:
            for _dst_node, dst_sock in splice_targets:
                group.links.new(final_sock, dst_sock)
        elif len(out_node.inputs) > 0 and not out_node.inputs[0].is_linked:
            group.links.new(final_sock, out_node.inputs[0])
        if "Image" in viewer.inputs:
            group.links.new(final_sock, viewer.inputs["Image"])

    return {
        "node_group": group.name,
        "channels_wired": order,
        "gains": {k: [round(v, 5) for v in rgb_v] for k, rgb_v in gains.items()},
        "neutral": bool(neutral),
        "combined_passes_wired": combined_count,
        "combined_passes_available": bool(has_any_combined),
        "fallback_single_image": bool(not has_any_combined and order),
        "spliced_targets": [n.name for n, _s in splice_targets],
    }


MAX_SAFE_LIGHT_GROUPS = 16


def _bucket_label_for_light(obj, scene):
    root_col = getattr(scene, "collection", None)
    for col in getattr(obj, "users_collection", ()) or ():
        if col is not None and col is not root_col and getattr(col, "name", ""):
            return sanitize_group_label(f"Col_{col.name}")
    return sanitize_group_label(f"Type_{str(getattr(getattr(obj, 'data', None), 'type', 'LIGHT') or 'LIGHT').title()}")


def _record_baseline(store, key, glabel, energy, col):
    rec = {"group": glabel, "energy": float(energy), "color": [float(col[0]), float(col[1]), float(col[2])]}
    if key not in store["light_baselines"]:
        store["light_baselines"][key] = rec
    else:
        store["light_baselines"][key]["group"] = glabel
    if key not in store["initial_baselines"]:
        b = store["light_baselines"][key]
        store["initial_baselines"][key] = dict(b, color=list(b["color"]))
    else:
        store["initial_baselines"][key]["group"] = glabel


def setup_light_groups(scene, view_layer=None, assign_all_lights=True, max_groups=MAX_SAFE_LIGHT_GROUPS):
    """Assign each light (and World) to a Cycles Light Group with OOM-safe bucketing on massive scenes."""
    vl = view_layer or (scene.view_layers[0] if scene.view_layers else None)
    store = load_mixer_store(scene)
    assigned = []
    light_objs = [o for o in scene.objects if o.type == "LIGHT" and o.data is not None]
    cap = max(1, int(max_groups)) if max_groups is not None else MAX_SAFE_LIGHT_GROUPS
    # Reserve 1 slot for LG_World so total lightgroups never exceed cap!
    has_world = scene.world is not None
    light_cap = max(1, cap - 1) if (has_world and cap > 1) else cap
    should_bucket = len(light_objs) > light_cap
    bucketed = False
    hero_names = set()
    overflow_label = "LG_Fill_Other"
    if should_bucket:
        # Rank SUN lights first as heroes, then highest-energy lamps (never drops low-wattage SUN!).
        ranked = sorted(
            light_objs,
            key=lambda o: (
                0 if str(getattr(o.data, "type", "")).upper() == "SUN" else 1,
                -float(getattr(o.data, "energy", 0.0) or 0.0),
                o.name,
            ),
        )
        # Keep hero slots bounded so overflow_label always has its own dedicated slot (never merges into hero/World)
        max_heroes = max(1, min(light_cap - 1, max(1, light_cap // 2), 6)) if light_cap > 1 else 0
        hero_names = {o.name for o in ranked[:max_heroes]}

    for obj in light_objs:
        cur_lg = getattr(obj, "lightgroup", "") or ""
        if cur_lg and not assign_all_lights:
            glabel = cur_lg
        elif should_bucket and obj.name not in hero_names:
            glabel = _bucket_label_for_light(obj, scene)
            bucketed = True
        else:
            glabel = cur_lg or sanitize_group_label(obj.name)

        non_world_count = sum(1 for g in store["order"] if g != "LG_World")
        reserve_for_overflow = 1 if (should_bucket and overflow_label not in store["channels"] and light_cap > 1) else 0
        if glabel not in store["channels"] and non_world_count >= max(1, light_cap - reserve_for_overflow):
            type_lbl = sanitize_group_label(f"Type_{str(getattr(obj.data, 'type', 'Other')).title()}")
            if type_lbl in store["channels"]:
                glabel = type_lbl
            elif light_cap > 1:
                glabel = overflow_label
            elif store["order"]:
                glabel = next((g for g in reversed(store["order"]) if g != "LG_World"), overflow_label)
            else:
                glabel = overflow_label
            bucketed = True
        if vl is not None:
            _ensure_view_layer_lightgroup(vl, glabel)
        if hasattr(obj, "lightgroup"):
            obj.lightgroup = glabel
        col = obj.data.color
        _record_baseline(store, obj.name, glabel, obj.data.energy, col)
        if glabel not in store["channels"]:
            store["channels"][glabel] = default_channel(glabel, float(obj.data.energy), (col[0], col[1], col[2]))
            store["order"].append(glabel)
        assigned.append({"light": obj.name, "group": glabel})

    if scene.world is not None:
        wg = "LG_World"
        if vl is not None:
            _ensure_view_layer_lightgroup(vl, wg)
        if hasattr(scene.world, "lightgroup"):
            scene.world.lightgroup = wg
        bg = _world_bg_node(scene.world)
        w_energy = float(bg.inputs["Strength"].default_value) if bg is not None else 1.0
        w_col = bg.inputs["Color"].default_value if bg is not None else getattr(scene.world, "color", (0.1, 0.1, 0.1))
        _record_baseline(store, "__WORLD__", wg, w_energy, w_col)
        if wg not in store["channels"]:
            store["channels"][wg] = default_channel(wg, w_energy, (w_col[0], w_col[1], w_col[2]), is_world=True)
            store["order"].append(wg)

    save_mixer_store(scene, store)
    r = getattr(scene, "render", None)
    rx = int(getattr(r, "resolution_x", 1920) or 1920)
    ry = int(getattr(r, "resolution_y", 1080) or 1080)
    pct = max(1, int(getattr(r, "resolution_percentage", 100) or 100)) / 100.0
    est_pass_mb = round(len(store["order"]) * (rx * pct) * (ry * pct) * 16.0 / (1024.0 * 1024.0), 2)
    return {
        "groups": list(store["order"]), "assigned": assigned, "group_count": len(store["order"]),
        "light_count": len(light_objs), "bucketed": bucketed, "max_groups": cap, "estimated_pass_mb": est_pass_mb,
    }


def _resolve_channel_key(store, group_name):
    if group_name in store["channels"]:
        return group_name
    alt = sanitize_group_label(group_name)
    if alt in store["channels"]:
        return alt
    avail = list(store.get("order") or store["channels"].keys())
    if avail:
        raise KeyError(f"Unknown Light Mixer group: {group_name!r}. Available: {', '.join(avail)}")
    raise KeyError(f"Unknown Light Mixer group: {group_name!r}. Run SYNC_GROUPS first to discover LG_* groups.")


def list_light_groups(scene, live_lights=None):
    """Return structured per-group summaries for Light Mixer LIST operations."""
    store = load_mixer_store(scene)
    counts = {}
    if live_lights:
        for lname, info in live_lights.items():
            g = (store["light_baselines"].get(lname) or {}).get("group") or info.get("group") or sanitize_group_label(lname)
            counts[g] = counts.get(g, 0) + 1
    else:
        for obj in getattr(scene, "objects", ()):
            if obj.type == "LIGHT" and obj.data is not None:
                g = (store["light_baselines"].get(obj.name) or {}).get("group") or getattr(obj, "lightgroup", "") or sanitize_group_label(obj.name)
                counts[g] = counts.get(g, 0) + 1
    entries = []
    for g in store["order"]:
        ch = store["channels"][g]
        l_count = counts.get(g, 1 if ch.get("is_world") else 0)
        entries.append({
            "name": g, "light_count": int(l_count), "gain_ev": round(float(ch.get("ev", 0.0)), 4),
            "temp_k": int(tint_rgb_to_temp_k(ch.get("tint"))),
            "mute": bool(ch.get("muted", False)), "solo": bool(ch.get("solo", False)),
        })
    return {"groups": list(store["order"]), "group_count": len(entries), "channels": entries}


def set_channel(scene, group_name, ev=None, tint=None, muted=None, solo=None):
    """Update exposure EV, RGBA tint, mute, or solo on a Light Mixer channel."""
    store = load_mixer_store(scene)
    key = _resolve_channel_key(store, group_name)
    ch = store["channels"][key]
    if ev is not None:
        ch["ev"] = max(-10.0, min(10.0, float(ev)))
    if tint is not None and len(tint) >= 3:
        ch["tint"] = [
            max(0.0, min(1.0, float(tint[0]))),
            max(0.0, min(1.0, float(tint[1]))),
            max(0.0, min(1.0, float(tint[2]))),
            float(tint[3]) if len(tint) > 3 else 1.0,
        ]
    if muted is not None:
        ch["muted"] = bool(muted)
    if solo is not None:
        ch["solo"] = bool(solo)
    save_mixer_store(scene, store)
    return dict(ch)


def solo_group(scene, group_name):
    """Toggle exclusive solo on ``group_name``."""
    store = load_mixer_store(scene)
    key = _resolve_channel_key(store, group_name)
    was_solo = bool(store["channels"][key].get("solo", False))
    for k, ch in store["channels"].items():
        ch["solo"] = (not was_solo) if k == key else False
    save_mixer_store(scene, store)
    return {"group": key, "solo": not was_solo}


def mute_group(scene, group_name, muted=None):
    """Set or toggle mute on ``group_name``."""
    store = load_mixer_store(scene)
    key = _resolve_channel_key(store, group_name)
    new_muted = (not bool(store["channels"][key].get("muted", False))) if muted is None else bool(muted)
    store["channels"][key]["muted"] = new_muted
    save_mixer_store(scene, store)
    return {"group": key, "muted": new_muted}


def push_mixer_to_scene_lights(scene):
    """Bake per-group Light Mixer EV, tint, mute, and solo into live scene lights and re-zero channels."""
    store = load_mixer_store(scene)
    channels = store["channels"]
    initial = store.setdefault("initial_baselines", {})
    any_solo = any(bool(ch.get("solo", False)) for ch in channels.values())
    updated = []

    for obj in scene.objects:
        if obj.type != "LIGHT" or obj.data is None:
            continue
        base = store["light_baselines"].get(obj.name)
        glabel = (base.get("group") if base else None) or getattr(obj, "lightgroup", "") or sanitize_group_label(obj.name)
        ch = channels.get(glabel)
        if ch is None:
            continue
        if base is None:
            col = obj.data.color
            base = {"group": glabel, "energy": float(obj.data.energy), "color": [float(col[0]), float(col[1]), float(col[2])]}
            store["light_baselines"][obj.name] = base
        if obj.name not in initial:
            initial[obj.name] = dict(base, color=list(base["color"]))
        active = (not bool(ch.get("muted", False))) and (not any_solo or bool(ch.get("solo", False)))
        energy, color = compute_pushed_light_params(
            base["energy"], base["color"], ch.get("ev", 0.0), ch.get("tint") or (1.0, 1.0, 1.0, 1.0), active,
        )
        obj.data.energy = float(energy)
        obj.data.color = tuple(color)
        store["light_baselines"][obj.name] = {"group": glabel, "energy": float(energy), "color": [float(color[0]), float(color[1]), float(color[2])]}
        updated.append({"light": obj.name, "group": glabel, "energy": round(energy, 4), "color": [round(c, 4) for c in color]})

    if scene.world is not None and "LG_World" in channels:
        ch = channels["LG_World"]
        base = store["light_baselines"].get("__WORLD__")
        bg = _world_bg_node(scene.world)
        if base is not None and bg is not None:
            if "__WORLD__" not in initial:
                initial["__WORLD__"] = dict(base, color=list(base["color"]))
            active = (not bool(ch.get("muted", False))) and (not any_solo or bool(ch.get("solo", False)))
            strength, color = compute_pushed_light_params(
                base["energy"], base["color"], ch.get("ev", 0.0), ch.get("tint") or (1.0, 1.0, 1.0, 1.0), active,
            )
            bg.inputs["Strength"].default_value = float(strength)
            bg.inputs["Color"].default_value = (color[0], color[1], color[2], 1.0)
            store["light_baselines"]["__WORLD__"] = {"group": "LG_World", "energy": float(strength), "color": [float(color[0]), float(color[1]), float(color[2])]}

    for ch in channels.values():
        ch["ev"], ch["tint"], ch["muted"], ch["solo"] = 0.0, [1.0, 1.0, 1.0, 1.0], False, False

    save_mixer_store(scene, store)
    if _has_managed_compositor_mixer(scene):
        sync_compositor_light_mixer(scene, neutral=True)
    return {"updated_lights": updated, "updated_count": len(updated)}


def reset_mixer(scene):
    """Reset all Light Mixer channels to 0 EV / white tint / unmuted and restore true initial scene lights."""
    store = load_mixer_store(scene)
    initial = store.get("initial_baselines") or {}
    if initial:
        store["light_baselines"] = {k: dict(v, color=list(v.get("color") or (1.0, 1.0, 1.0))) for k, v in initial.items()}
    for ch in store["channels"].values():
        ch["ev"], ch["tint"], ch["muted"], ch["solo"] = 0.0, [1.0, 1.0, 1.0, 1.0], False, False
    save_mixer_store(scene, store)
    return push_mixer_to_scene_lights(scene)


reset_light_mixer = reset_mixer


def composite_light_groups_linear(scene, pass_arrays):
    """Vectorized linear multi-pass Light Group composite (NumPy) matching pure-Python math."""
    store = load_mixer_store(scene)
    gains = effective_channel_gains(store["channels"])
    if not pass_arrays or np is None:
        return None
    first = next(iter(pass_arrays.values()))
    accum = np.zeros_like(np.asarray(first, dtype=np.float32))
    for gname, arr in pass_arrays.items():
        gr, gg, gb = gains.get(gname, (1.0, 1.0, 1.0))
        if gr == 0.0 and gg == 0.0 and gb == 0.0:
            continue
        gain_vec = np.array([gr, gg, gb], dtype=np.float32)
        accum += np.asarray(arr, dtype=np.float32) * gain_vec
    return accum
