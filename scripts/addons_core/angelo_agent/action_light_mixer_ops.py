# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernels and atomic commit transfer for ``light_mixer_adjust`` and ``light_gobo_ies``."""

import copy
import re

import bpy

from . import light_mixer_engine as eng
from .light_mixer_spec import LIGHT_MIXER_PROP, compute_pushed_light_params
from .refusal_codes import RefusalError

_STAGING_COPY_RE = re.compile(r"^__angelo_copy_[0-9a-f]+_")


def _resolve_live_light_label(context, handle, obj):
    extras = getattr(context, "extras", None) or {}
    renames = extras.get("renames") or getattr(context, "renames", None) or {}
    if handle and handle in renames:
        return renames[handle]
    live_names = extras.get("live_names") or {}
    if handle and handle in live_names:
        return live_names[handle]
    originals = getattr(context, "originals", None)
    if isinstance(originals, dict) and handle in originals:
        return originals[handle].name
    claims = extras.get("name_claims") or {}
    if obj.name in claims:
        return claims[obj.name]
    return _STAGING_COPY_RE.sub("", obj.name)


def prepare_stage_light_mixer(live_scene, stage):
    """Copy read-only Light Mixer JSON, live light & World snapshots onto stage (never mutates live_scene)."""
    if getattr(live_scene, "library", None) is not None or getattr(live_scene, "override_library", None) is not None:
        raise RefusalError("light_mixer_adjust requires a local non-linked scene", code="OWNERSHIP")
    raw = live_scene.get(LIGHT_MIXER_PROP)
    if raw:
        stage.scene[LIGHT_MIXER_PROP] = str(raw)
    snap = {}
    for obj in live_scene.objects:
        if obj.type == "LIGHT" and obj.data is not None:
            col = obj.data.color
            snap[obj.name] = {
                "group": getattr(obj, "lightgroup", "") or "",
                "energy": float(obj.data.energy),
                "color": [float(col[0]), float(col[1]), float(col[2])],
            }
    stage.extras["v250_light_mixer_live_lights"] = snap

    world_snap = None
    world = getattr(live_scene, "world", None)
    if world is not None:
        bg = eng._world_bg_node(world)
        w_energy = float(bg.inputs["Strength"].default_value) if bg is not None else 1.0
        w_col = bg.inputs["Color"].default_value if bg is not None else getattr(world, "color", (0.1, 0.1, 0.1))
        world_snap = {
            "group": getattr(world, "lightgroup", "") or "LG_World",
            "energy": w_energy,
            "color": [float(w_col[0]), float(w_col[1]), float(w_col[2])],
        }
    stage.extras["v250_light_mixer_live_world"] = world_snap


def _hydrate_stage_store(scene, live_lights=None, live_world=None, assign_all_lights=True):
    """Ensure staged store contains channels & baselines for all live lights and live World."""
    if not live_lights and not live_world:
        return
    store = eng.load_mixer_store(scene)
    changed = False
    for lname, info in (live_lights or {}).items():
        cur_lg = info.get("group") or ""
        g = cur_lg if (cur_lg and not assign_all_lights) else (cur_lg or eng.sanitize_group_label(lname))
        if lname not in store["light_baselines"]:
            rec = {"group": g, "energy": info["energy"], "color": list(info["color"])}
            store["light_baselines"][lname] = rec
            if lname not in store["initial_baselines"]:
                store["initial_baselines"][lname] = dict(rec, color=list(rec["color"]))
            changed = True
        if g not in store["channels"]:
            store["channels"][g] = eng.default_channel(g, info["energy"], info["color"])
            store["order"].append(g)
            changed = True
    if live_world is not None:
        wg = "LG_World"
        if "__WORLD__" not in store["light_baselines"]:
            w_rec = {
                "group": wg,
                "energy": live_world["energy"],
                "color": list(live_world["color"]),
            }
            store["light_baselines"]["__WORLD__"] = w_rec
            if "__WORLD__" not in store["initial_baselines"]:
                store["initial_baselines"]["__WORLD__"] = dict(w_rec, color=list(w_rec["color"]))
            changed = True
        if wg not in store["channels"]:
            store["channels"][wg] = eng.default_channel(
                wg, live_world["energy"], live_world["color"], is_world=True,
            )
            store["order"].append(wg)
            changed = True
    if changed:
        eng.save_mixer_store(scene, store)


def _project_staged_light_updates(scene, live_lights, is_reset=False):
    """Project live-scene light updates during staging so PUSH_TO_SCENE / RESET receipts match live reality."""
    if not live_lights:
        return []
    store = eng.load_mixer_store(scene)
    channels = store["channels"]
    initial = store.setdefault("initial_baselines", {})
    if is_reset and initial:
        store["light_baselines"] = {
            k: dict(v, color=list(v.get("color") or (1.0, 1.0, 1.0))) for k, v in initial.items()
        }
    any_solo = False if is_reset else any(bool(ch.get("solo", False)) for ch in channels.values())
    updated = []
    for lname, info in live_lights.items():
        base = store["light_baselines"].get(lname)
        glabel = (base.get("group") if base else None) or info.get("group") or eng.sanitize_group_label(lname)
        ch = channels.get(glabel)
        if ch is None:
            continue
        if base is None:
            base = {"group": glabel, "energy": float(info["energy"]), "color": list(info["color"])}
            store["light_baselines"][lname] = base
        if lname not in initial:
            initial[lname] = dict(base, color=list(base["color"]))
        active = True if is_reset else ((not bool(ch.get("muted", False))) and (not any_solo or bool(ch.get("solo", False))))
        ev = 0.0 if is_reset else ch.get("ev", 0.0)
        tint = (1.0, 1.0, 1.0, 1.0) if is_reset else (ch.get("tint") or (1.0, 1.0, 1.0, 1.0))
        energy, color = compute_pushed_light_params(base["energy"], base["color"], ev, tint, active)
        store["light_baselines"][lname] = {
            "group": glabel, "energy": float(energy), "color": [float(color[0]), float(color[1]), float(color[2])],
        }
        updated.append({"light": lname, "group": glabel, "energy": round(energy, 4), "color": [round(c, 4) for c in color]})
    eng.save_mixer_store(scene, store)
    return updated


def _exec_mixer_op(scene, params, live_lights=None, live_world=None, sync_compositor=False):
    op_mode = params["operation"]
    assign_all = bool(params.get("assign_all_lights", True))
    _hydrate_stage_store(scene, live_lights=live_lights, live_world=live_world, assign_all_lights=assign_all)

    if op_mode == "LIST":
        if not eng.load_mixer_store(scene)["channels"]:
            eng.setup_light_groups(scene, assign_all_lights=assign_all)
            _hydrate_stage_store(scene, live_lights=live_lights, live_world=live_world, assign_all_lights=assign_all)
        return {"operation": op_mode, **eng.list_light_groups(scene, live_lights=live_lights)}

    auto_setup = False
    if not eng.load_mixer_store(scene)["channels"] and op_mode != "SETUP_GROUPS":
        eng.setup_light_groups(scene, assign_all_lights=assign_all)
        _hydrate_stage_store(scene, live_lights=live_lights, live_world=live_world, assign_all_lights=assign_all)
        auto_setup = True

    def _finish(payload):
        if auto_setup:
            payload["auto_setup_groups"] = True
        engine = str(getattr(getattr(scene, "render", None), "engine", "") or "")
        if engine and engine != "CYCLES":
            payload.setdefault("warnings", []).append(
                f"Light Mixer per-group passes require CYCLES; current scene render engine is {engine}"
            )
        return payload

    if op_mode == "SETUP_GROUPS":
        res = eng.setup_light_groups(scene, assign_all_lights=assign_all)
        _hydrate_stage_store(scene, live_lights=live_lights, live_world=live_world, assign_all_lights=assign_all)
        store = eng.load_mixer_store(scene)
        res = {"groups": list(store["order"]), "group_count": len(store["order"])}
        if sync_compositor:
            sync_info = eng.sync_compositor_light_mixer(scene)
            if sync_info.get("fallback_single_image"):
                res.setdefault("warnings", []).append(
                    "Per-group Combined_<group> compositor passes are not yet populated; render in Cycles to activate per-channel mixing"
                )
        return _finish({"operation": op_mode, **res})

    if op_mode == "SET_CHANNEL":
        try:
            ch = eng.set_channel(
                scene, params["group_name"],
                ev=params.get("ev"), tint=params.get("tint"),
                muted=params.get("muted"), solo=params.get("solo"),
            )
        except KeyError as exc:
            raise RefusalError(str(exc.args[0] if exc.args else exc), code="VALIDATION") from exc
        if sync_compositor:
            eng.sync_compositor_light_mixer(scene)
        return _finish({"operation": op_mode, "channel": ch, "groups": list(eng.load_mixer_store(scene)["order"])})

    if op_mode == "SOLO":
        try:
            res = eng.solo_group(scene, params["group_name"])
        except KeyError as exc:
            raise RefusalError(str(exc.args[0] if exc.args else exc), code="VALIDATION") from exc
        if sync_compositor:
            eng.sync_compositor_light_mixer(scene)
        return _finish({"operation": op_mode, **res})

    if op_mode == "MUTE":
        try:
            res = eng.mute_group(scene, params["group_name"], muted=params.get("muted"))
        except KeyError as exc:
            raise RefusalError(str(exc.args[0] if exc.args else exc), code="VALIDATION") from exc
        if sync_compositor:
            eng.sync_compositor_light_mixer(scene)
        return _finish({"operation": op_mode, **res})

    if op_mode == "RESET":
        projected = _project_staged_light_updates(scene, live_lights, is_reset=True) if live_lights else []
        res = eng.reset_mixer(scene)
        if not res.get("updated_lights") and projected:
            res = {"updated_lights": projected, "updated_count": len(projected)}
        if sync_compositor:
            eng.sync_compositor_light_mixer(scene, neutral=True)
        return _finish({"operation": op_mode, **res})

    if op_mode == "PUSH_TO_SCENE":
        projected = _project_staged_light_updates(scene, live_lights, is_reset=False) if live_lights else []
        res = eng.push_mixer_to_scene_lights(scene)
        if not res.get("updated_lights") and projected:
            res = {"updated_lights": projected, "updated_count": len(projected)}
        if sync_compositor:
            eng.sync_compositor_light_mixer(scene, neutral=True)
        return _finish({"operation": op_mode, **res})

    raise RefusalError(f"Unsupported light_mixer_adjust operation: {op_mode}", code="VALIDATION")


def apply_light_mixer_adjust(context, operation):
    """Execute ``light_mixer_adjust`` on the disposable stage scene."""
    target = operation.get("target")
    if target not in getattr(context, "scene_handles", ()):
        raise RefusalError("light_mixer_adjust requires the bound scene handle as target", code="VALIDATION")
    if getattr(context.scene, "library", None) is not None:
        raise RefusalError("light_mixer_adjust requires a local non-linked scene", code="OWNERSHIP")
    params = operation["parameters"]
    live_lights = context.extras.get("v250_light_mixer_live_lights")
    live_world = context.extras.get("v250_light_mixer_live_world")
    summary = _exec_mixer_op(context.scene, params, live_lights=live_lights, live_world=live_world)
    if params.get("operation") != "LIST":
        context.extras.setdefault("v250_light_mixer_commit", []).append(copy.deepcopy(params))
    return {"kind": "light_mixer_adjust", "target": target, **summary}


def commit_staged_light_mixer(stage, live_scene, undo_journal):
    """Atomically replay staged Light Mixer operations onto ``live_scene`` with full undo_journal rollback."""
    ops = stage.extras.get("v250_light_mixer_commit") or ()
    if not ops:
        return
    had_prop = LIGHT_MIXER_PROP in live_scene
    prev_raw = str(live_scene[LIGHT_MIXER_PROP]) if had_prop else None
    prev_lights = {
        obj.name: (float(obj.data.energy), tuple(obj.data.color), getattr(obj, "lightgroup", ""))
        for obj in live_scene.objects if obj.type == "LIGHT" and obj.data is not None
    }
    world = getattr(live_scene, "world", None)
    bg = eng._world_bg_node(world)
    prev_world = None
    if world is not None:
        prev_world = (
            world,
            getattr(world, "lightgroup", ""),
            float(bg.inputs["Strength"].default_value) if bg is not None else None,
            tuple(bg.inputs["Color"].default_value) if bg is not None else None,
            tuple(world.color) if hasattr(world, "color") else None,
        )
    prev_vl_lgs = [
        (vl, [lg.name for lg in getattr(vl, "lightgroups", ())])
        for vl in getattr(live_scene, "view_layers", ())
    ]
    prev_comp_group = getattr(live_scene, "compositing_node_group", None)
    prev_had_managed_comp = eng._has_managed_compositor_mixer(live_scene)
    prev_comp_links = []
    if prev_comp_group is not None and not prev_had_managed_comp:
        prev_comp_links = [
            (lk.from_node.name, lk.from_socket.name, lk.to_node.name, lk.to_socket.name)
            for lk in prev_comp_group.links
        ]
    prev_use_nodes = getattr(live_scene, "use_nodes", None) if hasattr(live_scene, "use_nodes") else None

    def _rollback():
        for lname, (energy, color, lg) in prev_lights.items():
            obj = live_scene.objects.get(lname)
            if obj is not None and obj.type == "LIGHT" and obj.data is not None:
                obj.data.energy = energy
                obj.data.color = color
                if hasattr(obj, "lightgroup"):
                    obj.lightgroup = lg
        if prev_world is not None:
            w, w_lg, w_str, w_bg_col, w_col = prev_world
            if hasattr(w, "lightgroup"):
                w.lightgroup = w_lg
            w_bg = eng._world_bg_node(w)
            if w_bg is not None:
                if w_str is not None:
                    w_bg.inputs["Strength"].default_value = w_str
                if w_bg_col is not None:
                    w_bg.inputs["Color"].default_value = w_bg_col
            if w_col is not None and hasattr(w, "color"):
                w.color = w_col
        for vl, orig_names in prev_vl_lgs:
            lgs = getattr(vl, "lightgroups", None)
            if lgs is None:
                continue
            orig_set = set(orig_names)
            for lg in list(lgs):
                if lg.name not in orig_set:
                    lgs.remove(lg)
            for name in orig_names:
                if name not in lgs:
                    lgs.add(name=name)
        if had_prop:
            live_scene[LIGHT_MIXER_PROP] = prev_raw
        elif LIGHT_MIXER_PROP in live_scene:
            del live_scene[LIGHT_MIXER_PROP]
        if hasattr(live_scene, "compositing_node_group"):
            cur_cg = live_scene.compositing_node_group
            if cur_cg != prev_comp_group:
                live_scene.compositing_node_group = prev_comp_group
                if cur_cg is not None and cur_cg.users == 0:
                    bpy.data.node_groups.remove(cur_cg)
            elif prev_comp_group is not None:
                if had_prop and prev_had_managed_comp:
                    eng.sync_compositor_light_mixer(live_scene)
                elif not prev_had_managed_comp:
                    for nd in list(prev_comp_group.nodes):
                        if nd.get("angelo_lm_node"):
                            prev_comp_group.nodes.remove(nd)
                    existing_links = {
                        (lk.from_node.name, lk.from_socket.name, lk.to_node.name, lk.to_socket.name)
                        for lk in prev_comp_group.links
                    }
                    for f_n, f_s, t_n, t_s in prev_comp_links:
                        if (f_n, f_s, t_n, t_s) in existing_links:
                            continue
                        src_nd = prev_comp_group.nodes.get(f_n)
                        dst_nd = prev_comp_group.nodes.get(t_n)
                        if src_nd is not None and dst_nd is not None and f_s in src_nd.outputs and t_s in dst_nd.inputs:
                            prev_comp_group.links.new(src_nd.outputs[f_s], dst_nd.inputs[t_s])
        if prev_use_nodes is not None and hasattr(live_scene, "use_nodes"):
            try:
                live_scene.use_nodes = prev_use_nodes
            except Exception:
                pass

    undo_journal.append(_rollback)
    for params in ops:
        _exec_mixer_op(live_scene, params, sync_compositor=True)


def apply_light_gobo_ies(context, obj, operation):
    """Install procedural shader-node Gobo / IES projector onto a staged LIGHT copy."""
    if obj.type != "LIGHT" or obj.data is None:
        raise RefusalError("light_gobo_ies requires a LIGHT object target", code="VALIDATION")
    params = operation["parameters"]
    light_label = _resolve_live_light_label(context, operation.get("target"), obj)
    try:
        res = eng.apply_gobo_ies_projector(
            obj,
            pattern=params["pattern"],
            scale=params["scale"],
            contrast=params["contrast"],
            rotation_deg=params["rotation_deg"],
            softness=params["softness"],
            ies_falloff=params["ies_falloff"],
            enable=params["enable"],
            track_id=getattr(context, "track_id", None),
            light_label=light_label,
        )
    except (ValueError, RuntimeError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc
    if obj.data.node_tree is not None:
        context.owned_ids.add(obj.data.node_tree)
    engine = str(getattr(getattr(context.scene, "render", None), "engine", "") or "")
    if engine and engine != "CYCLES" and res.get("enabled"):
        res.setdefault("warnings", []).append(
            f"Light Gobo/IES shader node trees render only in CYCLES; current scene render engine is {engine}"
        )
    return {"kind": "light_gobo_ies", "target": operation["target"], **res}
