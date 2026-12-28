# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender bridge for the Painterly tab hosted inside ``AnimeCard``."""

from __future__ import annotations

import contextlib
from pathlib import Path
from types import SimpleNamespace

import bpy

from ...display_text import operator_reason
from ...ui_text import iface_, n_
from .._shared.compositor_stack import find_owned_effect
from .ops import _list_scene_shells, _list_scene_waters, _load_json_prop, apply_painterly_studio_ops
from .spec import (
    PAINTERLY_PAPER_EFFECT_NAME,
    PAINTERLY_SHELL_PROP,
    PAINTERLY_STATE_PROP,
    PAINTERLY_STUDIO_TAG,
    PAINTERLY_TOD_PROP,
)

FAILED = n_("That painterly action could not run")
APPLIED_LOOK = n_("Painted {count} meshes in {style} ({strokes} strokes)")
APPLIED_WATER = n_("Applied painterly water shader & caustics to {name}")
APPLIED_RELIGHT = n_("Relit strokes to Time of Day {tod}")
ANIMATED_TOD = n_("Keyframed noon-to-sunset relighting (frames 1–72)")
TOGGLED_PAPER_ON = n_("Enabled Watercolor Paper & Dry-Brush Silhouette compositor")
TOGGLED_PAPER_OFF = n_("Disabled Painterly Paper compositor")
EXPORTED_GLB = n_("Exported painterly stroke cards to {path}")
REMOVED_LOOK = n_("Removed painterly studio setup and restored scene")

PAINTERLY_ACTIONS = frozenset({
    "painterly_apply",
    "painterly_water",
    "painterly_relight",
    "painterly_animate_tod",
    "painterly_toggle_paper",
    "painterly_export_glb",
    "painterly_remove",
})


def snapshot_fields(scene, layer, meshes) -> dict:
    """Return live Painterly Studio fields for ``anime_card.Snapshot``."""
    shells = _list_scene_shells(scene)
    waters = _list_scene_waters(scene)
    state = _load_json_prop(scene, PAINTERLY_STATE_PROP)
    total_strokes = 0
    for s in shells:
        meta = _load_json_prop(s, PAINTERLY_SHELL_PROP)
        total_strokes += int(meta.get("total_strokes", 0))
    paper_eff = find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME)
    return {
        "painterly_strokes": total_strokes,
        "painterly_style": str(state.get("style") or "GOUACHE"),
        "painterly_paper": paper_eff is not None,
        "painterly_waters": len(waters),
        "painterly_tod": float(scene.get(PAINTERLY_TOD_PROP, 0.0)) if scene is not None else 0.0,
    }


def _unique_glb_path(stem: str) -> str:
    from ...studio_command_palette import resolve_project_output_dir
    from ...v300_path_guard import safe_filename

    base_dir = Path(resolve_project_output_dir(subdir="Painterly"))
    base_dir.mkdir(parents=True, exist_ok=True)
    clean = safe_filename(stem or "Angelo_Painterly")
    cand = base_dir / f"{clean}.glb"
    if not cand.exists():
        return str(cand)
    for idx in range(2, 1000):
        nxt = base_dir / f"{clean}_{idx:03d}.glb"
        if not nxt.exists():
            return str(nxt)
    return str(cand)


def run_painterly_action(window, scene, layer, meshes, action: str, options: dict):
    """Run one Painterly tab button action inside the card's bound scene with single Undo step."""
    ctx = SimpleNamespace(
        scene=scene,
        view_layer=layer,
        active_object=meshes[0] if meshes else getattr(layer.objects, "active", None),
        selected_objects=list(meshes or ()),
        evaluated_depsgraph_get=lambda: bpy.context.evaluated_depsgraph_get(),
    )
    style = str(options.get("painterly_style") or "GOUACHE").upper()
    lmode = str(options.get("painterly_lighting") or "PAINTED").upper()
    flow = str(options.get("painterly_flow") or "AUTO").upper()
    try:
        tod = float(options.get("painterly_tod", 0.0))
    except (TypeError, ValueError):
        tod = 0.0

    params = None
    msg_fn = None

    if action == "painterly_apply":
        params = {
            "operation": "APPLY_LOOK",
            "target_objects": [o.name for o in meshes] if meshes else [],
            "style": style,
            "lighting_mode": lmode,
            "flow_mode": flow,
            "time_of_day": tod,
        }
        msg_fn = lambda r: iface_(
            APPLIED_LOOK,
            count=len((r.get("measured") or {}).get("shells") or ()),
            style=style,
            strokes=f"{int((r.get('measured') or {}).get('total_strokes', 0)):,}",
        )
    elif action == "painterly_water":
        if not meshes:
            return False, iface_(FAILED)
        params = {
            "operation": "PAINT_WATER",
            "water_objects": [meshes[0].name],
            "time_of_day": tod,
        }
        msg_fn = lambda r: iface_(APPLIED_WATER, name=meshes[0].name)
    elif action == "painterly_relight":
        params = {"operation": "RELIGHT", "time_of_day": tod}
        msg_fn = lambda r: iface_(APPLIED_RELIGHT, tod=f"{tod:.2f}")
    elif action == "painterly_animate_tod":
        params = {
            "operation": "RELIGHT",
            "time_of_day": tod,
            "animate": {"frame_start": 1, "frame_end": 72, "tod_start": 0.0, "tod_end": 1.0},
        }
        msg_fn = lambda r: iface_(ANIMATED_TOD)
    elif action == "painterly_toggle_paper":
        has_p = find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME) is not None
        # P1-33: Omit style & time_of_day so toggling paper preserves existing scene style and relighting!
        params = {
            "operation": "SET_PAPER",
            "paper": {"enabled": not has_p},
        }
        msg_fn = lambda r: iface_(TOGGLED_PAPER_OFF if has_p else TOGGLED_PAPER_ON)
    elif action == "painterly_export_glb":
        stem = meshes[0].name if meshes else scene.name
        out_path = _unique_glb_path(f"{stem}_Painterly")
        params = {
            "operation": "BAKE_EXPORT",
            "target_object": meshes[0].name if meshes else None,
            "export": {"mode": "REALIZED_CARDS", "path": out_path, "overwrite": True},
        }
        msg_fn = lambda r: iface_(EXPORTED_GLB, path=Path(out_path).name)
    elif action == "painterly_remove":
        params = {"operation": "REMOVE"}
        msg_fn = lambda r: iface_(REMOVED_LOOK)
    else:
        return False, iface_(FAILED)

    outer = {"window": window} if window is not None else {}
    inner = {"scene": scene, "view_layer": layer}
    stack = contextlib.ExitStack()
    try:
        stack.enter_context(bpy.context.temp_override(**outer))
        stack.enter_context(bpy.context.temp_override(**inner))
    except TypeError:
        stack.close()
        stack = contextlib.nullcontext()

    with stack:
        try:
            res = apply_painterly_studio_ops(ctx, {"kind": "painterly_studio_ops", "parameters": params})
            if not res.get("ok"):
                return False, str(res.get("error") or res.get("message") or iface_(FAILED))
            if res.get("scene_changed"):
                try:
                    bpy.ops.ed.undo_push(message=f"Painterly: {params['operation']}")
                except Exception:
                    pass
            return True, msg_fn(res)
        except Exception as err:
            return False, operator_reason(err)
