# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe Blender 5.3 ``Scene.compositor_effects`` ownership & coexistence helpers (NO_NUMPY_OK).

Blender 5.3 executes every enabled entry in ``scene.compositor_effects`` sequentially and sets
``compositor_effects.active`` to the newly added effect inside ``compositor_effects.new()``.
Because deprecated ``scene.compositing_node_group`` aliases the *active* effect, naive studios
that add an effect without restoring ``active`` or read ``compositing_node_group`` directly will
silently splice nodes into another studio's (or the artist's) compositor group.

This module isolates each Angelo studio inside its own tagged ``CompositorNodeTree`` effect,
restores ``compositor_effects.active`` after appends, and never mutates unowned groups.
"""

from __future__ import annotations

import json

ANGELO_GEN_TAG = "angelo_gen"


def _read_gen_payload(node_group) -> dict:
    if node_group is None or not hasattr(node_group, "get"):
        return {}
    raw = node_group.get(ANGELO_GEN_TAG)
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except ValueError:
            return {"studio": raw.strip()}
    return {}


def read_gen_studio(node_group) -> str:
    """Return the owning studio tag stored in ``node_group['angelo_gen']`` or empty string."""
    return str(_read_gen_payload(node_group).get("studio") or "")


def is_group_terminal_tagged(node_group) -> bool:
    """Return True when ``node_group`` is tagged as a terminal post-pass (e.g. paper canvas)."""
    return bool(_read_gen_payload(node_group).get("terminal", False))


def tag_compositor_group(
    node_group,
    studio: str,
    *,
    role: str = "effect",
    input_hash: str = "",
    terminal: bool = False,
) -> None:
    """Stamp deterministic ``angelo_gen`` ownership metadata onto a ``CompositorNodeTree``."""
    if node_group is None:
        return
    payload = {
        "studio": str(studio),
        "role": str(role),
        "input_hash": str(input_hash or ""),
        "terminal": bool(terminal),
        "version": 1,
    }
    node_group[ANGELO_GEN_TAG] = json.dumps(payload, sort_keys=True, separators=(",", ":"))


def remove_effect_drivers(scene, effect_name: str) -> list:
    """Remove scene drivers targeting ``compositor_effects[effect_name]`` and return saved specs."""
    saved = []
    if scene is None or not effect_name:
        return saved
    ad = getattr(scene, "animation_data", None)
    drivers = getattr(ad, "drivers", None) if ad is not None else None
    if drivers is None:
        return saved
    needle_dq = f'compositor_effects["{effect_name}"]'
    needle_sq = f"compositor_effects['{effect_name}']"
    to_remove = [
        fc for fc in list(drivers)
        if needle_dq in getattr(fc, "data_path", "") or needle_sq in getattr(fc, "data_path", "")
    ]
    for fc in to_remove:
        drv = getattr(fc, "driver", None)
        vars_spec = []
        if drv is not None:
            for v in getattr(drv, "variables", ()):
                t0 = v.targets[0] if getattr(v, "targets", None) else None
                vars_spec.append({
                    "name": v.name,
                    "type": v.type,
                    "id_type": getattr(t0, "id_type", "SCENE") if t0 else "SCENE",
                    "id": getattr(t0, "id", None) if t0 else None,
                    "data_path": getattr(t0, "data_path", "") if t0 else "",
                })
            saved.append({
                "data_path": fc.data_path,
                "array_index": getattr(fc, "array_index", -1),
                "type": drv.type,
                "expression": drv.expression,
                "variables": vars_spec,
            })
        try:
            drivers.remove(fc)
        except Exception:
            pass
    return saved


def _restore_effect_drivers(scene, saved: list) -> None:
    if scene is None or not saved:
        return
    for spec in saved:
        try:
            idx = int(spec.get("array_index", -1))
            fc = scene.driver_add(spec["data_path"], idx) if idx >= 0 else scene.driver_add(spec["data_path"])
            drv = fc.driver
            drv.type = spec.get("type", "SCRIPTED")
            for vs in spec.get("variables") or ():
                var = drv.variables.new()
                var.name = vs["name"]
                var.type = vs.get("type", "SINGLE_PROP")
                if var.targets:
                    var.targets[0].id_type = vs.get("id_type", "SCENE")
                    if vs.get("id") is not None:
                        var.targets[0].id = vs["id"]
                    var.targets[0].data_path = vs.get("data_path", "")
            drv.expression = spec.get("expression", "")
        except Exception:
            pass


def sync_effect_input_defaults(effect) -> None:
    """Sync ``effect.properties.inputs.<id>.value`` from ``effect.node_group`` socket defaults.

    Blender 5.3 preserves stale input values on an existing ``CompositorEffect`` when its
    ``node_group`` is swapped, so updating socket defaults requires writing ``.value`` explicitly.
    """
    ng = getattr(effect, "node_group", None)
    props = getattr(effect, "properties", None)
    inputs_box = getattr(props, "inputs", None) if props is not None else None
    iface = getattr(ng, "interface", None) if ng is not None else None
    if inputs_box is None or iface is None:
        return
    for item in getattr(iface, "items_tree", ()):
        if getattr(item, "in_out", None) != "INPUT":
            continue
        if not hasattr(item, "default_value"):
            continue
        holder = getattr(inputs_box, getattr(item, "identifier", ""), None)
        if holder is None or not hasattr(holder, "value"):
            continue
        try:
            holder.value = item.default_value
        except Exception:
            pass


def _copy_effect_input_values(effect) -> dict:
    vals = {}
    ng = getattr(effect, "node_group", None)
    props = getattr(effect, "properties", None)
    inputs_box = getattr(props, "inputs", None) if props is not None else None
    iface = getattr(ng, "interface", None) if ng is not None else None
    if inputs_box is None or iface is None:
        return vals
    for item in getattr(iface, "items_tree", ()):
        if getattr(item, "in_out", None) != "INPUT":
            continue
        sid = getattr(item, "identifier", "")
        holder = getattr(inputs_box, sid, None)
        if holder is not None and hasattr(holder, "value"):
            try:
                v = holder.value
                vals[sid] = tuple(v) if hasattr(v, "__len__") and not isinstance(v, (str, bytes)) else v
            except Exception:
                pass
    return vals


def keep_terminal_effects_last(scene) -> bool:
    """Ensure any effect tagged ``terminal=True`` runs last in ``scene.compositor_effects``."""
    effects = getattr(scene, "compositor_effects", None)
    if effects is None:
        return False
    items = list(effects)
    if len(items) < 2:
        return False
    terminal_items = [e for e in items if is_group_terminal_tagged(getattr(e, "node_group", None))]
    if not terminal_items:
        return False
    # Check if every terminal effect is already at the tail
    tail_slice = items[-len(terminal_items):]
    if tail_slice == terminal_items:
        return False
    prev_active = getattr(effects, "active", None)
    prev_active_name = getattr(prev_active, "name", "") if prev_active is not None else ""
    moved = False
    for eff in terminal_items:
        eff_name = getattr(eff, "name", "")
        ng = getattr(eff, "node_group", None)
        en_r = getattr(eff, "enable_for_render", True)
        en_p = getattr(eff, "enable_for_preview", True)
        saved_vals = _copy_effect_input_values(eff)
        saved_drvs = remove_effect_drivers(scene, eff_name)
        was_active = (prev_active == eff)
        effects.remove(eff)
        new_eff = effects.new(eff_name)
        new_eff.node_group = ng
        if hasattr(new_eff, "enable_for_render"):
            new_eff.enable_for_render = bool(en_r)
        if hasattr(new_eff, "enable_for_preview"):
            new_eff.enable_for_preview = bool(en_p)
        props = getattr(new_eff, "properties", None)
        ibox = getattr(props, "inputs", None) if props is not None else None
        if ibox is not None:
            for sid, val in saved_vals.items():
                h = getattr(ibox, sid, None)
                if h is not None and hasattr(h, "value"):
                    try:
                        h.value = val
                    except Exception:
                        pass
        _restore_effect_drivers(scene, saved_drvs)
        if was_active:
            prev_active = new_eff
        moved = True
    if prev_active is not None:
        try:
            effects.active = prev_active
        except Exception:
            if prev_active_name:
                match = next((e for e in effects if getattr(e, "name", "") == prev_active_name), None)
                if match is not None:
                    try:
                        effects.active = match
                    except Exception:
                        pass
    return moved


def find_owned_effect(scene, studio: str, *, fallback_name: str = ""):
    """Find an existing ``Scene.compositor_effects`` item owned by ``studio`` (or ``None``)."""
    effects = getattr(scene, "compositor_effects", None)
    if effects is None:
        return None
    target = str(studio)
    for eff in effects:
        ng = getattr(eff, "node_group", None)
        if ng is not None and read_gen_studio(ng) == target:
            return eff
    if fallback_name:
        for eff in effects:
            if getattr(eff, "name", "") == fallback_name:
                ng = getattr(eff, "node_group", None)
                owner = read_gen_studio(ng)
                if owner in ("", target):
                    return eff
    return None


def is_effect_terminal(scene, effect) -> bool:
    """Return True if ``effect`` is the last enabled entry in ``scene.compositor_effects``."""
    effects = getattr(scene, "compositor_effects", None)
    if effects is None or effect is None:
        return True
    enabled = [e for e in effects if getattr(e, "enable_for_render", True)]
    if not enabled:
        return True
    return enabled[-1] == effect


def ensure_owned_effect(
    scene,
    studio: str,
    effect_name: str,
    node_group,
    *,
    role: str = "effect",
    input_hash: str = "",
    enable_render: bool = True,
    enable_preview: bool = True,
    terminal: bool = False,
    sync_inputs: bool = True,
):
    """Create or update a studio-owned ``Scene.compositor_effects`` entry without hijacking ``active``.

    Returns ``(effect, created, previous_active_name)``.
    """
    if hasattr(scene, "render") and hasattr(scene.render, "use_compositing"):
        scene.render.use_compositing = True
    tag_compositor_group(node_group, studio, role=role, input_hash=input_hash, terminal=terminal)

    effects = getattr(scene, "compositor_effects", None)
    if effects is None:
        # Blender 5.2 fallback (single compositing_node_group).
        if hasattr(scene, "compositing_node_group"):
            scene.compositing_node_group = node_group
        return None, True, ""

    prev_active = getattr(effects, "active", None)
    prev_name = getattr(prev_active, "name", "") if prev_active is not None else ""

    existing = find_owned_effect(scene, studio, fallback_name=effect_name)
    created = existing is None
    need_recreate = (
        existing is not None
        and terminal
        and not is_effect_terminal(scene, existing)
    )
    if existing is not None:
        remove_effect_drivers(scene, getattr(existing, "name", effect_name))
    if need_recreate:
        was_active = (prev_active == existing)
        effects.remove(existing)
        eff = effects.new(effect_name)
        if was_active:
            prev_active = eff
        created = True
    elif existing is None:
        eff = effects.new(effect_name)
    else:
        eff = existing

    eff.node_group = node_group
    if hasattr(eff, "enable_for_render"):
        eff.enable_for_render = bool(enable_render)
    if hasattr(eff, "enable_for_preview"):
        eff.enable_for_preview = bool(enable_preview)
    if sync_inputs:
        sync_effect_input_defaults(eff)

    # Restore previous active effect so scene.compositing_node_group is never silently hijacked.
    if created and prev_active is not None:
        try:
            effects.active = prev_active
        except Exception:
            pass
    if not terminal:
        keep_terminal_effects_last(scene)
    return eff, created, prev_name


def remove_owned_effect(scene, studio: str, *, fallback_name: str = "", remove_orphan_group: bool = True) -> bool:
    """Remove a studio-owned ``Scene.compositor_effects`` entry safely, restoring ``active`` when possible."""
    effects = getattr(scene, "compositor_effects", None)
    if effects is None:
        return False

    eff = find_owned_effect(scene, studio, fallback_name=fallback_name)
    if eff is None:
        return False

    prev_active = getattr(effects, "active", None)
    restore_active = prev_active if (prev_active is not None and prev_active != eff) else None
    ng = getattr(eff, "node_group", None)
    remove_effect_drivers(scene, getattr(eff, "name", fallback_name))
    effects.remove(eff)

    if restore_active is not None:
        try:
            effects.active = restore_active
        except Exception:
            pass

    if remove_orphan_group and ng is not None:
        try:
            import bpy
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        except Exception:
            pass
    return True


def ensure_group_image_io(node_group, *, with_input: bool = True, with_output: bool = True):
    """Ensure ``node_group.interface`` has canonical Image INPUT/OUTPUT color sockets."""
    iface = getattr(node_group, "interface", None)
    if iface is None:
        return
    items = list(getattr(iface, "items_tree", ()))
    if with_input and not any(getattr(it, "in_out", None) == "INPUT" and getattr(it, "socket_type", "") == "NodeSocketColor" for it in items):
        iface.new_socket(name="Image", in_out="INPUT", socket_type="NodeSocketColor")
    if with_output and not any(getattr(it, "in_out", None) == "OUTPUT" and getattr(it, "socket_type", "") == "NodeSocketColor" for it in items):
        iface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")


__all__ = (
    "ANGELO_GEN_TAG",
    "ensure_group_image_io",
    "ensure_owned_effect",
    "find_owned_effect",
    "is_effect_terminal",
    "is_group_terminal_tagged",
    "keep_terminal_effects_last",
    "read_gen_studio",
    "remove_effect_drivers",
    "remove_owned_effect",
    "sync_effect_input_defaults",
    "tag_compositor_group",
)
