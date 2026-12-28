# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Universal Fields & Motion Graphics Blender operators, card adapter, and registration."""

import json

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    mograph_fields_card as card_mod,
    mograph_fields_ops as fops,
    mograph_fx_ops as fx,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Fields & Motion Graphics")
WHY = n_("Stackable 3D falloff fields, Cloner & Effectors, Voronoi fracture, 3D Motion Text & Audio FFT Spectrum Engine")
GLYPH = "mograph_fields"
_MSG_NO_MESH = n_("Select a mesh object first.")
_MSG_NO_TARGET = n_("Select a target object (mesh, light, or camera) first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_PICK_AUDIO = n_("Select an audio file (.wav, .mp3, .ogg, .flac).")
_MSG_OK = n_("Updated Fields / Motion Graphics on '{name}'.")
_MSG_ERR = n_("Could not run Motion Graphics action: {reason}")
_ACTIVE_MOGRAPH_CARD = None


class _MoGraphFieldsSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def browse_audio(self, _host=None):
        global _ACTIVE_MOGRAPH_CARD
        _ACTIVE_MOGRAPH_CARD = self.card
        try:
            bpy.ops.angelo.mograph_pick_audio("INVOKE_DEFAULT")
            return (True, "done", rpt_(_MSG_PICK_AUDIO), "")
        except Exception as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        act_any = self.scope.active() if self.scope else getattr(bpy.context, "active_object", None)
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return card_mod.Snapshot("", 0, card_keep_clear.NOTHING, act_any.name if act_any else "")
        raw = obj.data.get(fops.FIELDS_PROP) or obj.get(fops.FIELDS_PROP)
        cnt = len(json.loads(raw)) if isinstance(raw, str) and raw.startswith("[") else 0
        return card_mod.Snapshot(obj.name, cnt, card_keep_clear.view_screen([obj]), act_any.name if act_any else obj.name)

    def apply(self, action, cloner_mode, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        if action in {"audio_analyze", "audio_bind_field", "audio_bake_fcurves", "audio_unbind"}:
            from .studios.audio_spectrum.ops import apply_audio_spectrum_ops
            act_any = self.scope.active() if self.scope else getattr(bpy.context, "active_object", None)
            if action != "audio_analyze" and act_any is None:
                return (False, "warn", rpt_(_MSG_NO_TARGET), "")
            op_map = {
                "audio_analyze": "ANALYZE",
                "audio_bind_field": "BIND_FIELD",
                "audio_bake_fcurves": "BAKE_FCURVES",
                "audio_unbind": "UNBIND",
            }
            req = {
                "operation": op_map[action],
                "audio_path": str(p.get("audio_path") or "").strip() or None,
                "target_object": act_any.name if act_any is not None else None,
                "bands": max(4, min(32, int(p.get("audio_bands", 8)))),
            }
            if action == "audio_bake_fcurves" and act_any is not None:
                req["targets"] = [{
                    "object_name": act_any.name,
                    "mode": str(p.get("audio_mode") or "SCALE_Z"),
                    "band_index": 0,
                }]
            rec = apply_audio_spectrum_ops(ctx, {"kind": "audio_spectrum_ops", "target": None, "parameters": req})
            if not rec.get("ok"):
                return (False, "warn", rpt_(_MSG_ERR, reason=str(rec.get("message") or rec.get("error") or action)), "")
            if rec.get("scene_changed"):
                card_ctx.push_undo(iface_(TITLE))
            m = rec.get("measured") or {}
            if action == "audio_analyze":
                return (True, "info", iface_("Analyzed audio: {bpm} BPM ({onsets} beats).", bpm=m.get("bpm", 0), onsets=m.get("onset_count", 0)), "")
            if action == "audio_bind_field":
                return (True, "success", iface_("Bound {bands}-band audio spectrum to '{name}'.", bands=m.get("band_count", 8), name=act_any.name), "")
            if action == "audio_bake_fcurves":
                return (True, "success", iface_("Baked audio F-Curves onto '{name}'.", name=act_any.name), "")
            return (True, "success", iface_("Removed audio bindings from '{name}'.", name=act_any.name), "")

        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return (False, "warn", rpt_(_MSG_NO_MESH), "")
        cnt = max(2, int(p.get("clone_count", 6)))
        f_rad = max(0.25, float(p.get("field_radius", 3.0)))
        f_type = str(p.get("field_type") or "SPHERICAL")
        eff_type = str(p.get("effector_type") or "PLAIN")
        m_text = str(p.get("motion_text") or "ANGELO").strip() or "ANGELO"
        show_giz = bool(p.get("show_gizmos", True))
        try:
            if action == "eval_fields":
                fops.apply_mograph_field_stack(ctx, obj, {
                    "kind": "mograph_field_stack", "target": None,
                    "parameters": {"operation": "SET_STACK", "fields": [
                        {"name": f"Field_{f_type.title()}", "field_type": f_type, "mix_mode": "NORMAL", "strength": 1.0,
                         "center": list(obj.location), "inner_radius": min(0.2, f_rad * 0.2), "outer_radius": f_rad}
                    ], "attribute_name": "angelo_field_weight", "vertex_group": "AngeloFieldMask",
                        "show_gizmos": show_giz},
                })
            elif action == "build_cloner":
                if cloner_mode in {"GRID", "HONEYCOMB", "PARTITION"}:
                    side = max(2, min(512, int(round(cnt ** 0.5))))
                    cx, cy, cz = side, max(2, min(512, (cnt + side - 1) // side)), 1
                else:
                    cx, cy, cz = min(512, cnt), 1, 1
                fops.apply_mograph_cloner_effector(ctx, obj, {
                    "kind": "mograph_cloner_effector", "target": None,
                    "parameters": {"mode": cloner_mode, "count_x": cx, "count_y": cy, "count_z": cz,
                                   "total_clones": cnt, "seed": int(p.get("seed", 42)),
                                   "push_apart_radius": float(p.get("push_apart_radius", 0.5)),
                                   "formula_freq": float(p.get("formula_freq", 1.5)),
                                   "spacing": [1.5, 1.5, 1.5], "radius": f_rad, "effector": eff_type,
                                   "effector_offset": [0.0, 0.0, 0.8], "effector_rotation_deg": [0.0, 0.0, 35.0],
                                   "effector_scale": [1.4, 1.4, 1.4], "field_center": list(obj.location), "field_radius": f_rad},
                })
            elif action == "fracture":
                fx.apply_voronoi_fracture(ctx, obj, {
                    "kind": "voronoi_fracture", "target": None,
                    "parameters": {"cell_count": max(4, min(64, cnt)), "seed": 7, "distribution": "UNIFORM", "explode_gap": 0.03},
                })
            elif action == "motion_text":
                fx.apply_motion_text_3d(ctx, obj, {
                    "kind": "motion_text_3d", "target": None,
                    "parameters": {"text": m_text, "font_size": 1.0, "extrude_depth": 0.25, "character_spacing": 1.05,
                                   "effector_offset_z": 0.35, "field_center": list(obj.location), "field_radius": f_rad},
                })
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK, name=obj.name), "")


class ANGELO_OT_mograph_pick_audio(bpy.types.Operator):
    """Pick an audio track (.wav, .mp3, .ogg, .flac) for the Audio FFT Spectrum Engine"""

    bl_idname = "angelo.mograph_pick_audio"
    bl_label = "Pick Audio File"
    bl_description = "Choose a .wav, .mp3, .ogg, or .flac audio file for FFT spectrum analysis"
    bl_options = {"INTERNAL"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.wav;*.mp3;*.ogg;*.flac", options={"HIDDEN"})

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, _context):
        if _ACTIVE_MOGRAPH_CARD is not None and self.filepath:
            _ACTIVE_MOGRAPH_CARD.set_picked_audio(self.filepath)
        return {"FINISHED"}


class ANGELO_OT_mograph_fields_card(bpy.types.Operator):
    """Open the Fields & Motion Graphics card"""

    bl_idname = "angelo.mograph_fields_card"
    bl_label = "Fields & Motion Graphics"
    bl_description = "Open the Fields, Motion Graphics and Audio FFT Spectrum card"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            active = card_host.active_card()
            if active is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _MoGraphFieldsSource(scope)
        card = card_mod.MoGraphFieldsCard(src)
        if self.target_tab:
            card.select_target_tab(self.target_tab)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_mograph_pick_audio, ANGELO_OT_mograph_fields_card)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "mograph_fields", TITLE, WHY, glyph=GLYPH, order=68,
        operator="angelo.mograph_fields_card", owner="mograph_fields_ui", opens="card",
    ))


def unregister():
    global _ACTIVE_MOGRAPH_CARD
    _ACTIVE_MOGRAPH_CARD = None
    chat_destinations.unregister("mograph_fields")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
