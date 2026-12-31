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
from .camera_flatten_math import CAMERA_FLATTEN_META_PROP
from .camera_flatten_ops import (
    _resolve_best_primary_for_fresh_setup,
    activate_mask_weight_paint,
    inspect_camera_flattens,
    resolve_camera_flatten_primary,
)
from .rig_helpers import (
    FLATTEN_PROP,
    PUPPET_META_PROP,
    STRENGTH_PROP,
    VIEW_CHEAT_META_PROP,
    resolve_puppet_root,
    safe_json_prop,
)
from .through_bangs_math import THROUGH_BANGS_META_PROP, is_bangs_hair_name, is_eye_lash_brow_name
from .through_bangs_ops import (
    inspect_through_bangs,
    is_through_bangs_helper,
    resolve_through_bangs_primary,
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
EXPORTED_FLATTEN_ONLY = n_("Exported MIT Camera-Axis Flatten shaders & drivers to {path}")
EXPORTED_SCRIPTS_FLATTEN = n_("Exported 2D-Look scripts + MIT Camera-Axis Flatten shaders to {path}")
APPLIED_FLATTEN = n_("Applied wide-angle lens flattening ({pct}%) to {meshes}")
APPLIED_FLATTEN_WARN = n_("Installed lens flattening on {meshes} — {warning}")
TUNED_FLATTEN = n_("Updated lens flattening ({pct}%) on {name}")
TOGGLED_FLATTEN_ON = n_("Wide-angle lens flattening enabled on {name}")
TOGGLED_FLATTEN_OFF = n_("Wide-angle lens flattening paused on {name} (Before compare)")
PAINTING_MASK_ON = n_("Weight Paint active on {vg} ({name}) — paint white to flatten, black to keep 3D")
PAINTING_MASK_OFF = n_("Finished painting flatten mask on {name}")
APPLIED_TB = n_("Applied Through-Bangs transparency ({pct}%) using {hair}")
TUNED_TB = n_("Updated Through-Bangs transparency ({pct}%) on {name}")
TOGGLED_TB_ON = n_("Through-Bangs transparency enabled on {name}")
TOGGLED_TB_OFF = n_("Through-Bangs transparency paused on {name} (Before compare)")
EXPORTED_TB_SHADERS = n_("Exported MIT Through-Bangs shaders for Unity, UE5, Godot & Three.js to {path}")
REMOVED_RIG = n_("Removed {name}")

_UNDO_LABELS = {
    "DECOMPOSE_IMAGE": "Decompose 2.5D Puppet Image",
    "BUILD_PUPPET": "Build 2.5D Layered Puppet",
    "ATTACH_TO_BODY": "Attach 2.5D Puppet Head",
    "SETUP_3D_VIEW_CHEAT": "Apply 2D-Look Camera Cheats",
    "SETUP_CAMERA_FLATTEN": "Apply Wide-Angle Camera Flatten",
    "TOGGLE_CAMERA_FLATTEN": "Toggle Camera Flatten Compare",
    "SETUP_THROUGH_BANGS": "Apply Through-Bangs Transparency",
    "TOGGLE_THROUGH_BANGS": "Toggle Through-Bangs Compare",
    "SET_PARAMS": "Tune 2D-Look / Camera Flatten / Through-Bangs",
    "BAKE_TURN_PREVIEW": "Bake 360° Turn Preview",
    "REMOVE": "Remove 2D-Look / Camera Flatten / Through-Bangs",
}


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


def _selected_candidates(layer, meshes):
    cands = []
    if layer is not None:
        act = getattr(layer.objects, "active", None)
        if act is not None:
            cands.append(act)
        for obj in layer.objects:
            if obj.select_get(view_layer=layer) and obj not in cands:
                cands.append(obj)
    for m in meshes or ():
        if m not in cands:
            cands.append(m)
    return cands


def find_active_flatten(scene, layer, meshes):
    """Find active/selected character's Camera Flatten setup (works from Mesh, linked Hair, Armature, or Hair Empty!)."""
    if scene is None:
        return None, None
    for cand in _selected_candidates(layer, meshes):
        prim = resolve_camera_flatten_primary(scene, cand)
        if prim is not None:
            meta = safe_json_prop(prim, CAMERA_FLATTEN_META_PROP)
            if meta is not None:
                return prim, meta
    return None, None


def resolve_flatten_target(scene, layer, meshes):
    """Resolve the best primary character MESH for Camera Flatten from any selected Mesh, Armature, or Hair Empty."""
    if scene is None:
        return None
    fl_obj, _ = find_active_flatten(scene, layer, meshes)
    if fl_obj is not None:
        return fl_obj
    for cand in _selected_candidates(layer, meshes):
        best = _resolve_best_primary_for_fresh_setup(scene, cand)
        if best is not None and best.type == "MESH":
            return best
    return meshes[0] if meshes else None


def find_active_through_bangs(scene, layer, meshes):
    """Find active/selected character's Through-Bangs setup (strictly selection-scoped)."""
    if scene is None:
        return None, None
    for cand in _selected_candidates(layer, meshes):
        prim = resolve_through_bangs_primary(scene, cand)
        if prim is not None:
            meta = safe_json_prop(prim, THROUGH_BANGS_META_PROP)
            if meta is not None:
                return prim, meta
    return None, None


def _is_hair_empty(obj):
    if obj is None or obj.type != "EMPTY":
        return False
    if is_bangs_hair_name(obj.name) or obj.get("angelo_hair_spec_json") is not None:
        return True
    return any(ch.type == "MESH" and not is_through_bangs_helper(ch) for ch in getattr(obj, "children", ()))


def _obj_material_names(obj):
    data = getattr(obj, "data", None)
    mats = getattr(data, "materials", ()) if data is not None else ()
    return [m.name for m in mats if m is not None]


def _resolve_tb_viewport_pair(layer, meshes):
    """If the artist selected 2 objects (Hair + Eye/Head), detect the explicit (hair_name, eye_name) binding."""
    selected = []
    if layer is not None:
        act = getattr(layer.objects, "active", None)
        for obj in ([act] if act is not None else []) + [
            o for o in layer.objects if o.select_get(view_layer=layer)
        ]:
            if obj is None or obj in selected or is_through_bangs_helper(obj):
                continue
            if obj.type == "MESH" or _is_hair_empty(obj):
                selected.append(obj)
    for m in meshes or ():
        if m is not None and m not in selected and not is_through_bangs_helper(m):
            selected.append(m)
    if len(selected) != 2:
        return "", ""
    a, b = selected[0], selected[1]

    def _hair_score(o):
        if _is_hair_empty(o):
            return 10
        s = 4 if is_bangs_hair_name(o.name) else 0
        if any(is_bangs_hair_name(mn) for mn in _obj_material_names(o)):
            s += 2
        if is_eye_lash_brow_name(o.name):
            s -= 4
        return s

    def _eye_score(o):
        if o.type != "MESH":
            return -10
        s = 4 if is_eye_lash_brow_name(o.name) else 0
        if any(is_eye_lash_brow_name(mn) for mn in _obj_material_names(o)):
            s += 2
        if is_bangs_hair_name(o.name):
            s -= 4
        return s

    if _hair_score(a) + _eye_score(b) > _hair_score(b) + _eye_score(a):
        return a.name, b.name
    if _hair_score(b) + _eye_score(a) > _hair_score(a) + _eye_score(b):
        return b.name, a.name
    # Generic 2-mesh selection: Blender convention is Shift-select Eye/Head active (a), Hair secondary (b).
    if a.type == "MESH":
        return b.name, a.name
    return a.name, b.name


def snapshot_fields(scene, layer, meshes) -> dict:
    """Return live 2.5D Puppet & 2D-Look fields for ``anime_card.Snapshot``."""
    act_obj = getattr(layer.objects, "active", None) if layer is not None else None
    puppet_obj, puppet_meta = find_scene_puppet(scene, layer)
    cheat_obj, cheat_meta = find_active_cheat(scene, layer, meshes)
    fl_obj, fl_meta = find_active_flatten(scene, layer, meshes)
    fl_live = inspect_camera_flattens(scene, fl_obj)[0] if (fl_obj is not None and scene is not None) else None
    fl_target = fl_obj if fl_obj is not None else resolve_flatten_target(scene, layer, meshes)
    tb_obj, tb_meta = find_active_through_bangs(scene, layer, meshes)
    tb_live_list = inspect_through_bangs(scene, tb_obj) if (tb_obj is not None and scene is not None) else []
    tb_live = tb_live_list[0] if tb_live_list else None
    tb_pair_hair, tb_pair_eye = ("", "") if tb_obj is not None else _resolve_tb_viewport_pair(layer, meshes)
    tb_src = tb_live if tb_live is not None else (tb_meta or {})
    tb_op_raw = tb_live["opacity"] if (tb_live is not None and "opacity" in tb_live) else (tb_meta or {}).get("opacity", 0.48)
    tb_fs_raw = tb_live["fade_start_deg"] if (tb_live is not None and "fade_start_deg" in tb_live) else (tb_meta or {}).get("fade_start_deg", 45.0)
    tb_fe_raw = tb_live["fade_end_deg"] if (tb_live is not None and "fade_end_deg" in tb_live) else (tb_meta or {}).get("fade_end_deg", 78.0)
    body_arm = find_body_armature(layer)
    cam_focal = 0.0
    cam_ortho = False
    cam_pano = False
    if fl_live is not None:
        cam_focal = float(fl_live.get("camera_focal_mm") or 0.0)
        cam_ortho = bool(fl_live.get("camera_is_ortho", False))
        cam_pano = bool(fl_live.get("camera_is_pano", False))
    elif scene is not None and scene.camera is not None and scene.camera.data is not None:
        cam_focal = float(getattr(scene.camera.data, "lens", 0.0) or 0.0)
        ct = str(getattr(scene.camera.data, "type", "PERSP")).upper()
        cam_ortho = ct == "ORTHO"
        cam_pano = ct == "PANO"

    return {
        "active_name": act_obj.name if act_obj is not None else "",
        "has_armature": body_arm is not None,
        "puppet_name": puppet_obj.name if puppet_obj is not None else "",
        "puppet_layers": len(puppet_meta.get("layer_objects", ())) if puppet_meta else 0,
        "cheat_name": cheat_obj.name if cheat_obj is not None else "",
        "cheat_style": str(cheat_meta.get("style") or "") if cheat_meta else "",
        "cheat_strength": float(cheat_obj.get(STRENGTH_PROP, cheat_meta.get("strength", 1.0))) if cheat_obj and cheat_meta else 1.0,
        "cheat_flatten": float(cheat_obj.get(FLATTEN_PROP, cheat_meta.get("depth_flatten", 0.12))) if cheat_obj and cheat_meta else 0.12,
        "flatten_name": fl_obj.name if fl_obj is not None else "",
        "flatten_target": fl_target.name if fl_target is not None else "",
        "flatten_enabled": bool(fl_live.get("enabled", True)) if fl_live else True,
        "flatten_effective": float(fl_live.get("effective_flatten", 0.0)) if fl_live else 0.0,
        "flatten_linked": len(fl_live.get("linked_objects", ())) if fl_live else 0,
        "flatten_mode": str((fl_live or {}).get("flatten_mode") or (fl_meta.get("flatten_mode") if fl_meta else "AUTO_FOV")),
        "flatten_region": str((fl_live or {}).get("region_mode") or (fl_meta.get("region_mode") if fl_meta else "HEAD")),
        "flatten_target_focal": float(fl_live.get("target_focal_mm", 85.0)) if fl_live else 85.0,
        "flatten_amount": float(fl_live.get("flatten_amount", 0.80)) if fl_live else 0.80,
        "flatten_axis": str(fl_live.get("axis_mode", "CAMERA_Z")) if fl_live else "CAMERA_Z",
        "flatten_feather": float(fl_live.get("neck_feather", 0.38)) if fl_live else 0.38,
        "flatten_preserve_normals": bool(fl_live.get("preserve_normals", True)) if fl_live else True,
        "flatten_camera_focal": cam_focal,
        "flatten_camera_ortho": cam_ortho,
        "flatten_camera_pano": cam_pano,
        "flatten_is_painting": bool(fl_live.get("is_weight_painting", False)) if fl_live else False,
        "tb_name": tb_obj.name if tb_obj is not None else "",
        "tb_enabled": bool(tb_live["enabled"]) if (tb_live is not None and "enabled" in tb_live) else bool((tb_meta or {}).get("enabled", True)),
        "tb_parts": str(tb_src.get("parts") or "LASHES_BROWS"),
        "tb_opacity": float(0.48 if tb_op_raw is None else tb_op_raw),
        "tb_fade_start": float(45.0 if tb_fs_raw is None else tb_fs_raw),
        "tb_fade_end": float(78.0 if tb_fe_raw is None else tb_fe_raw),
        "tb_hair": str(tb_src.get("hair_object") or tb_pair_hair or ""),
        "tb_eye": str(tb_src.get("eye_object") or tb_pair_eye or ""),
        "tb_overlay": str(tb_src.get("overlay_object") or ""),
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
    fl_obj, _fl_meta = find_active_flatten(scene, layer, meshes)
    fl_target = fl_obj if fl_obj is not None else resolve_flatten_target(scene, layer, meshes)
    fl_target_name = fl_target.name if fl_target is not None else mesh_name
    tb_obj, _tb_meta = find_active_through_bangs(scene, layer, meshes)
    tb_target_name = tb_obj.name if tb_obj is not None else fl_target_name
    src_path = str(opts.get("puppet_source_path") or "").strip()

    outer = {"window": window} if window is not None else {}
    inner = {"scene": scene, "view_layer": layer}
    live_ctx = SimpleNamespace(
        scene=scene, view_layer=layer, active_object=act_obj,
        selected_objects=list(meshes), is_live_card=True,
    )

    # 1-click Weight Paint shortcut on Angelo_CamFlatten_Mask
    if action == "flatten_paint_mask":
        stack = contextlib.ExitStack()
        try:
            if outer:
                stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as error:
            stack.close()
            return False, operator_reason(error)
        with stack:
            try:
                res = activate_mask_weight_paint(live_ctx, fl_obj or fl_target)
            except Exception as err:
                return False, operator_reason(err)
        if res.get("mode") == "WEIGHT_PAINT":
            return True, iface_(PAINTING_MASK_ON, vg=res.get("vertex_group", ""), name=res.get("target", ""))
        return True, iface_(PAINTING_MASK_OFF, name=res.get("target", ""))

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
            "param_scope": "VIEW_CHEAT",
            "target_object": cheat_obj.name if cheat_obj is not None else mesh_name,
            "style": opts.get("cheat_style", "ANIME_2D"),
            "strength": float(opts.get("cheat_strength", 1.0)),
            "depth_flatten": float(opts.get("cheat_flatten", 0.12)),
        }
    elif action == "cheat_bake_orbit":
        params = {
            "operation": "BAKE_TURN_PREVIEW",
            "target_object": (cheat_obj.name if cheat_obj is not None else fl_target_name),
            "preview_mode": "ORBIT_360",
        }
    elif action in ("cheat_export_scripts", "flatten_export_shaders"):
        owner_nm = fl_target_name if action == "flatten_export_shaders" else (cheat_obj.name if cheat_obj is not None else fl_target_name)
        out_dir = _unique_export_path("Exports/Angelo2DViewCheat", owner_nm or "AnimeCharacter", "")
        params = {
            "operation": "EXPORT_ENGINE_SCRIPTS",
            "target_object": owner_nm,
            "output_dir": out_dir,
            "overwrite": False,
        }
        if action == "flatten_export_shaders":
            params["include_flatten_shaders"] = True
            params["include_through_bangs_shaders"] = False
    elif action == "flatten_apply":
        preset_key = opts.get("flatten_preset", "AUTO_85")
        fl_cfg = p25_sec.parse_cam_flatten_preset(preset_key) if preset_key != "CUSTOM" else {}
        extra_linked = [m.name for m in meshes if m != fl_target] if len(meshes) > 1 else []
        region_v = str(opts.get("flatten_region", "HEAD")).upper()
        params = {
            "operation": "SETUP_CAMERA_FLATTEN",
            "target_object": fl_target_name,
            "linked_objects": extra_linked,
            "auto_link_parts": True,
            "region_mode": region_v if region_v in ("HEAD", "WHOLE") else "HEAD",
            "axis_mode": str(opts.get("flatten_axis", "CAMERA_Z")).upper(),
            "neck_feather": float(opts.get("flatten_feather", 0.38)),
            "preserve_normals": str(opts.get("flatten_normals", "KEEP")).upper() != "RECOMPUTE",
            "enabled": True,
            **fl_cfg,
        }
    elif action == "flatten_tune":
        # Send ONLY the changed control field so preset edits never wipe painted masks or CUSTOM_VGROUP!
        changed_f = opts.get("changed_field")
        params = {
            "operation": "SET_PARAMS",
            "param_scope": "CAMERA_FLATTEN",
            "target_object": fl_target_name,
        }
        if changed_f == "flatten_preset":
            if opts.get("flatten_preset") != "CUSTOM":
                params.update(p25_sec.parse_cam_flatten_preset(opts.get("flatten_preset", "AUTO_85")))
        elif changed_f == "flatten_region":
            params["region_mode"] = str(opts.get("flatten_region", "HEAD")).upper()
        elif changed_f == "flatten_axis":
            params["axis_mode"] = str(opts.get("flatten_axis", "CAMERA_Z")).upper()
        elif changed_f == "flatten_feather":
            params["neck_feather"] = float(opts.get("flatten_feather", 0.38))
        elif changed_f == "flatten_normals":
            params["preserve_normals"] = str(opts.get("flatten_normals", "KEEP")).upper() != "RECOMPUTE"
        else:
            if opts.get("flatten_preset") != "CUSTOM":
                params.update(p25_sec.parse_cam_flatten_preset(opts.get("flatten_preset", "AUTO_85")))
            params["region_mode"] = str(opts.get("flatten_region", "HEAD")).upper()
            params["axis_mode"] = str(opts.get("flatten_axis", "CAMERA_Z")).upper()
            params["neck_feather"] = float(opts.get("flatten_feather", 0.38))
            params["preserve_normals"] = str(opts.get("flatten_normals", "KEEP")).upper() != "RECOMPUTE"
    elif action == "flatten_toggle":
        params = {
            "operation": "TOGGLE_CAMERA_FLATTEN",
            "target_object": fl_target_name,
        }
    elif action == "flatten_remove":
        params = {
            "operation": "REMOVE",
            "target_object": fl_target_name,
            "remove_scope": "CAMERA_FLATTEN",
        }
    elif action == "tb_apply":
        f_start, f_end = p25_sec.parse_tb_fade(opts.get("tb_fade", "STD"))
        pair_hair, pair_eye = _resolve_tb_viewport_pair(layer, meshes) if tb_obj is None else ("", "")
        params = {
            "operation": "SETUP_THROUGH_BANGS",
            "target_object": pair_eye or tb_target_name,
            "through_bangs_parts": str(opts.get("tb_parts", "LASHES_BROWS")).upper(),
            "through_bangs_opacity": float(opts.get("tb_opacity", 0.48)),
            "profile_fade_start_deg": f_start,
            "profile_fade_end_deg": f_end,
            "enabled": True,
        }
        if pair_hair:
            params["hair_object"] = pair_hair
        if pair_eye:
            params["eye_object"] = pair_eye
    elif action == "tb_tune":
        f_start, f_end = p25_sec.parse_tb_fade(opts.get("tb_fade", "STD"))
        changed_f = opts.get("changed_field")
        params = {
            "operation": "SET_PARAMS",
            "param_scope": "THROUGH_BANGS",
            "target_object": tb_target_name,
        }
        if changed_f == "tb_parts":
            params["through_bangs_parts"] = str(opts.get("tb_parts", "LASHES_BROWS")).upper()
        elif changed_f == "tb_opacity":
            params["through_bangs_opacity"] = float(opts.get("tb_opacity", 0.48))
        elif changed_f == "tb_fade":
            params["profile_fade_start_deg"] = f_start
            params["profile_fade_end_deg"] = f_end
        else:
            params["through_bangs_parts"] = str(opts.get("tb_parts", "LASHES_BROWS")).upper()
            params["through_bangs_opacity"] = float(opts.get("tb_opacity", 0.48))
            params["profile_fade_start_deg"] = f_start
            params["profile_fade_end_deg"] = f_end
    elif action == "tb_toggle":
        params = {
            "operation": "TOGGLE_THROUGH_BANGS",
            "target_object": tb_target_name,
        }
    elif action == "tb_export_shaders":
        out_dir = _unique_export_path("Exports/AngeloThroughBangs", tb_target_name or "AnimeCharacter", "")
        params = {
            "operation": "EXPORT_ENGINE_SCRIPTS",
            "target_object": tb_target_name,
            "output_dir": out_dir,
            "overwrite": False,
            "include_flatten_shaders": False,
            "include_through_bangs_shaders": True,
        }
    elif action == "tb_remove":
        params = {
            "operation": "REMOVE",
            "target_object": tb_target_name,
            "remove_scope": "THROUGH_BANGS",
        }
    else:
        params = {
            "operation": "REMOVE",
            "target_object": cheat_obj.name if cheat_obj is not None else mesh_name,
            "remove_scope": "VIEW_CHEAT",
        }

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
            undo_lbl = _UNDO_LABELS.get(params["operation"], f"Anime 2D-Look {params['operation']}")
            bpy.ops.ed.undo_push(message=undo_lbl)  # i18n: Blender undo step label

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
    if action in ("cheat_export_scripts", "flatten_export_shaders"):
        inc_vc = bool(m.get("includes_view_cheat_scripts", False))
        inc_fl = bool(m.get("includes_camera_flatten_shaders", False))
        if inc_vc and inc_fl:
            tpl = EXPORTED_SCRIPTS_FLATTEN
        elif inc_fl:
            tpl = EXPORTED_FLATTEN_ONLY
        else:
            tpl = EXPORTED_SCRIPTS
        return True, iface_(tpl, path=m.get("output_dir", ""))
    if action == "flatten_apply":
        meshes_txt = plural_(int(m.get("mesh_count", 1)), "{count} mesh", "{count} meshes")
        warns = m.get("warnings") or []
        if warns and float(m.get("effective_flatten", 0.0)) <= 1e-4:
            return True, iface_(APPLIED_FLATTEN_WARN, meshes=meshes_txt, warning=warns[0]), "warn"
        pct = int(round(float(m.get("effective_flatten", 0.0)) * 100.0))
        return True, iface_(APPLIED_FLATTEN, pct=pct, meshes=meshes_txt)
    if action == "flatten_tune":
        pct = int(round(float(m.get("effective_flatten", 0.0)) * 100.0))
        return True, iface_(TUNED_FLATTEN, pct=pct, name=m.get("target", ""))
    if action == "flatten_toggle":
        tpl = TOGGLED_FLATTEN_ON if m.get("enabled", True) else TOGGLED_FLATTEN_OFF
        return True, iface_(tpl, name=m.get("target", ""))
    if action == "tb_apply":
        pct = int(round(float(m.get("opacity", opts.get("tb_opacity", 0.48))) * 100.0))
        return True, iface_(APPLIED_TB, pct=pct, hair=m.get("hair_object", ""))
    if action == "tb_tune":
        upd = m.get("updated") or {}
        pct = int(round(float(upd.get("opacity", opts.get("tb_opacity", 0.48))) * 100.0))
        return True, iface_(TUNED_TB, pct=pct, name=m.get("target", ""))
    if action == "tb_toggle":
        tpl = TOGGLED_TB_ON if m.get("enabled", True) else TOGGLED_TB_OFF
        return True, iface_(tpl, name=m.get("target", ""))
    if action == "tb_export_shaders":
        return True, iface_(EXPORTED_TB_SHADERS, path=m.get("output_dir", ""))
    return True, iface_(REMOVED_RIG, name=m.get("target", m.get("removed", fl_target_name or "")))
