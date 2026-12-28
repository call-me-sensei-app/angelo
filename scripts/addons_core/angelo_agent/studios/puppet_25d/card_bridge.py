# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender bridge for the 2.5D Puppet & 2D-Look 3D tabs hosted inside ``AnimeCard``."""

import contextlib
from pathlib import Path
from types import SimpleNamespace

import bpy

from ...display_text import operator_reason
from ...ui_text import iface_, n_, plural_
from . import card_section as p25_sec
from .rig_helpers import (
    FLATTEN_PROP,
    PUPPET_META_PROP,
    STRENGTH_PROP,
    VIEW_CHEAT_META_PROP,
    resolve_puppet_root,
    safe_json_prop,
)

FAILED = n_("That action could not run")
DECOMPOSED_PSD = n_("Decomposed {layers} into {path}")
BUILT_PUPPET = n_("Built 2.5D Puppet ({name}, {layers})")
ATTACHED_HEAD = n_("Attached 2.5D head ({name}) onto 3D body")
BAKED_SWAY = n_("Baked turn preview & spring sway ({frames})")
EXPORTED_PSD = n_("Exported layered PSD ({layers}) to {path}")
APPLIED_CHEAT = n_("Applied 2D-Look camera cheats ({style}) to {name}")
TUNED_CHEAT = n_("Updated 2D-Look ({style}, {pct}%) on {name}")
EXPORTED_SCRIPTS = n_("Exported Unity, Godot, Three.js & Unreal 2D-Look scripts to {path}")
REMOVED_RIG = n_("Removed {name}")


def _cheat_style_label(style):
    return next((iface_(lbl) for key, lbl in p25_sec.CHEAT_STYLE_CHOICES if key == style), style)


def find_scene_puppet(scene, layer):
    """Find active/resolved 2.5D puppet armature, or fall back to the newest puppet in the scene."""
    if scene is None:
        return None, None
    act = getattr(layer.objects, "active", None) if layer is not None else None
    cand = resolve_puppet_root(scene, act)
    if cand is not None:
        meta = safe_json_prop(cand, PUPPET_META_PROP)
        if meta is not None:
            return cand, meta
    for obj in reversed(list(scene.objects)):
        meta = safe_json_prop(obj, PUPPET_META_PROP)
        if meta is not None:
            return obj, meta
    return None, None


def find_active_cheat(scene, layer, meshes):
    """Find active or first selected mesh carrying 2D-Look Camera Cheat metadata."""
    if scene is None:
        return None, None
    act = getattr(layer.objects, "active", None) if layer is not None else None
    for cand in [act, *list(meshes or ())]:
        if cand is not None:
            meta = safe_json_prop(cand, VIEW_CHEAT_META_PROP)
            if meta is not None:
                return cand, meta
    return None, None


def find_body_armature(layer):
    if layer is None:
        return None
    act = getattr(layer.objects, "active", None)
    if act is not None and act.type == "ARMATURE" and PUPPET_META_PROP not in act:
        return act
    for obj in layer.objects:
        if obj.type == "ARMATURE" and PUPPET_META_PROP not in obj and obj.select_get(view_layer=layer):
            return obj
    return None


def snapshot_fields(scene, layer, meshes) -> dict:
    """Return live 2.5D Puppet & 2D-Look fields for ``anime_card.Snapshot``."""
    act_obj = getattr(layer.objects, "active", None) if layer is not None else None
    puppet_obj, puppet_meta = find_scene_puppet(scene, layer)
    cheat_obj, cheat_meta = find_active_cheat(scene, layer, meshes)
    body_arm = find_body_armature(layer)
    return {
        "active_name": act_obj.name if act_obj is not None else "",
        "has_armature": body_arm is not None,
        "puppet_name": puppet_obj.name if puppet_obj is not None else "",
        "puppet_layers": len(puppet_meta.get("layer_objects", ())) if puppet_meta else 0,
        "cheat_name": cheat_obj.name if cheat_obj is not None else "",
        "cheat_style": str(cheat_meta.get("style") or "") if cheat_meta else "",
        "cheat_strength": float(cheat_obj.get(STRENGTH_PROP, cheat_meta.get("strength", 1.0))) if cheat_obj and cheat_meta else 1.0,
        "cheat_flatten": float(cheat_obj.get(FLATTEN_PROP, cheat_meta.get("depth_flatten", 0.12))) if cheat_obj and cheat_meta else 0.12,
        "has_camera": bool(scene is not None and scene.camera is not None),
    }


def _unique_export_path(subdir: str, stem: str, suffix: str) -> str:
    """Pick a non-clobbering path inside the project output directory so one-click export never overwrites user art."""
    from ...studio_command_palette import resolve_project_output_dir
    from ...v300_path_guard import safe_filename
    base_dir = Path(resolve_project_output_dir(subdir=subdir))
    base_dir.mkdir(parents=True, exist_ok=True)
    clean = safe_filename(stem or "Angelo_Puppet25D")
    cand = base_dir / f"{clean}{suffix}"
    if not cand.exists():
        return str(cand)
    for idx in range(2, 1000):
        nxt = base_dir / f"{clean}_{idx:03d}{suffix}"
        if not nxt.exists():
            return str(nxt)
    return str(cand)


def run_puppet_action(window, scene, layer, meshes, action, options):
    """Run one 2.5D Puppet or 2D-Look 3D action inside the card's bound scene/view_layer override."""
    from .ops import apply_puppet_25d_ops

    opts = options or {}
    act_obj = getattr(layer.objects, "active", None) if layer is not None else None
    mesh_name = meshes[0].name if meshes else (act_obj.name if act_obj and act_obj.type == "MESH" else None)
    body_arm = find_body_armature(layer)
    puppet_obj, puppet_meta = find_scene_puppet(scene, layer)
    cheat_obj, _cheat_meta = find_active_cheat(scene, layer, meshes)
    src_path = str(opts.get("puppet_source_path") or "").strip()

    if action == "puppet_decompose":
        stem = Path(src_path).stem if src_path else "puppet_decomposed"
        psd_target = Path(_unique_export_path("Exports/Puppet25D_Layers", f"{stem}_layers", ".psd"))
        params = {
            "operation": "DECOMPOSE_IMAGE",
            "image_path": src_path,
            "output_dir": str(psd_target.with_suffix("")),
            "output_path": str(psd_target),
            "overwrite": False,
        }
    elif action == "puppet_build":
        params = {
            "operation": "BUILD_PUPPET",
            "preset": opts.get("puppet_preset", "ANIME_PORTRAIT"),
            "shading_mode": opts.get("puppet_shading", "CEL_LIT"),
            "camera_coupling": opts.get("puppet_coupling", "HEAD_TURN_DRIVER"),
        }
        if src_path:
            params["psd_path" if src_path.lower().endswith(".psd") else "image_path"] = src_path
    elif action == "puppet_attach_body":
        params = {
            "operation": "ATTACH_TO_BODY",
            "shading_mode": opts.get("puppet_shading", "CEL_LIT"),
            "camera_coupling": opts.get("puppet_coupling", "HEAD_TURN_DRIVER"),
        }
        if mesh_name:
            params["body_object"] = mesh_name
        if body_arm is not None:
            params["body_armature"] = body_arm.name
        if puppet_obj is not None and (not src_path) and not (puppet_meta or {}).get("attached_body"):
            params["target_object"] = puppet_obj.name
        elif src_path:
            params["psd_path" if src_path.lower().endswith(".psd") else "image_path"] = src_path
    elif action == "puppet_bake_sway":
        params = {
            "operation": "BAKE_TURN_PREVIEW",
            "preview_mode": "YAW_PITCH_SWEEP",
            "target_object": puppet_obj.name if puppet_obj is not None else None,
        }
    elif action == "puppet_export_psd":
        stem = puppet_obj.name if puppet_obj is not None else (Path(src_path).stem if src_path else "Angelo_Puppet25D")
        params = {
            "operation": "EXPORT_PSD",
            "output_path": _unique_export_path("puppet_25d", stem, ".psd"),
            "overwrite": False,
        }
        if puppet_obj is not None:
            params["target_object"] = puppet_obj.name
        elif src_path:
            params["psd_path" if src_path.lower().endswith(".psd") else "image_path"] = src_path
    elif action == "puppet_remove":
        params = {"operation": "REMOVE", "target_object": puppet_obj.name if puppet_obj is not None else None}
    elif action == "cheat_apply":
        params = {
            "operation": "SETUP_3D_VIEW_CHEAT",
            "target_object": mesh_name,
            "style": opts.get("cheat_style", "ANIME_2D"),
            "strength": float(opts.get("cheat_strength", 1.0)),
            "depth_flatten": float(opts.get("cheat_flatten", 0.12)),
        }
    elif action in ("cheat_tune", "cheat_reset"):
        params = {
            "operation": "SET_PARAMS",
            "target_object": cheat_obj.name if cheat_obj is not None else mesh_name,
            "style": opts.get("cheat_style", "ANIME_2D"),
            "strength": float(opts.get("cheat_strength", 1.0)),
            "depth_flatten": float(opts.get("cheat_flatten", 0.12)),
        }
    elif action == "cheat_bake_orbit":
        params = {
            "operation": "BAKE_TURN_PREVIEW",
            "target_object": cheat_obj.name if cheat_obj is not None else mesh_name,
            "preview_mode": "ORBIT_360",
        }
    elif action == "cheat_export_scripts":
        params = {
            "operation": "EXPORT_ENGINE_SCRIPTS",
            "target_object": cheat_obj.name if cheat_obj is not None else mesh_name,
            "overwrite": True,
        }
    else:
        params = {"operation": "REMOVE", "target_object": cheat_obj.name if cheat_obj is not None else mesh_name}

    outer = {"window": window} if window is not None else {}
    inner = {"scene": scene, "view_layer": layer}
    live_ctx = SimpleNamespace(
        scene=scene, view_layer=layer, active_object=act_obj,
        selected_objects=list(meshes), is_live_card=True,
    )
    stack = contextlib.ExitStack()
    try:
        if outer:
            stack.enter_context(bpy.context.temp_override(**outer))
        stack.enter_context(bpy.context.temp_override(**inner))
    except TypeError as error:
        stack.close()
        return False, operator_reason(error)

    with stack:
        rec = apply_puppet_25d_ops(live_ctx, {"kind": "puppet_25d_ops", "target": None, "parameters": params})
        if not rec.get("ok"):
            return False, str(rec.get("message") or rec.get("error") or iface_(FAILED))
        if rec.get("scene_changed"):
            bpy.ops.ed.undo_push(message=f"Puppet 2.5D {params['operation']}")  # i18n: Blender undo step label

    m = rec.get("measured") or {}
    if action == "puppet_decompose":
        layers_txt = plural_(int(m.get("layer_count", 0)), "{count} layer", "{count} layers")
        out_path = (m.get("psd") or {}).get("path") or m.get("output_dir", "")
        return True, iface_(DECOMPOSED_PSD, layers=layers_txt, path=out_path)
    if action == "puppet_build":
        layers_txt = plural_(int(m.get("layer_count", 0)), "{count} layer", "{count} layers")
        return True, iface_(BUILT_PUPPET, name=m.get("armature", "Angelo_Puppet25D"), layers=layers_txt)
    if action == "puppet_attach_body":
        return True, iface_(ATTACHED_HEAD, name=m.get("puppet_armature", "Angelo_Puppet25D"))
    if action in ("puppet_bake_sway", "cheat_bake_orbit"):
        frames_txt = plural_(int(m.get("frames_baked", 0)), "{count} frame", "{count} frames")
        return True, iface_(BAKED_SWAY, frames=frames_txt)
    if action == "puppet_export_psd":
        layers_txt = plural_(int(m.get("layer_count", 0)), "{count} layer", "{count} layers")
        return True, iface_(EXPORTED_PSD, layers=layers_txt, path=m.get("path", ""))
    if action == "cheat_apply":
        return True, iface_(APPLIED_CHEAT, style=_cheat_style_label(m.get("style", "ANIME_2D")), name=m.get("target_object", ""))
    if action in ("cheat_tune", "cheat_reset"):
        upd = m.get("updated") or {}
        st = _cheat_style_label(upd.get("style", opts.get("cheat_style", "ANIME_2D")))
        pct = int(round(float(upd.get("strength", opts.get("cheat_strength", 1.0))) * 100.0))
        return True, iface_(TUNED_CHEAT, style=st, pct=pct, name=m.get("target", ""))
    if action == "cheat_export_scripts":
        return True, iface_(EXPORTED_SCRIPTS, path=m.get("output_dir", ""))
    return True, iface_(REMOVED_RIG, name=m.get("target", mesh_name or ""))
