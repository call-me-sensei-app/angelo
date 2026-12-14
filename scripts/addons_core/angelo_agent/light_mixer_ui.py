# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Mixer & Gobos/IES Blender operators, card source, and chat + menu registration.

Reachable from ``+ -> Render -> Light Mixer & Gobos`` and F3 search via ``angelo.light_mixer_card``.
"""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    light_mixer_card as card_mod,
    light_mixer_engine as eng,
)
from .light_mixer_spec import GOBO_PATTERNS, GOBO_PROP, TINT_PRESET_RGB
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Light Mixer & Gobos")
WHY = n_("Adjust per-light exposure, color tint, solo/mute, push to scene lights, and apply procedural Gobo/IES profiles")
GLYPH = "light_mixer"

_MSG_EV = n_("Updated {group} to {ev:+.2f} EV.")
_MSG_TINT = n_("Updated {group} color tint to {tint}.")
_MSG_SOLO = n_("Toggled Solo on {group}.")
_MSG_MUTE = n_("Toggled Mute on {group}.")
_MSG_RESET = n_("Reset Light Mixer channels and restored baseline lights.")
_MSG_GOBO_OK = n_("Applied {pattern} Gobo/IES projector to {light}.")
_MSG_GOBO_CLEARED = n_("Cleared Gobo/IES projector on {light}.")
_MSG_NEED_LIGHT = n_("Select a Light object in the 3D view.")
_MSG_LINKED = n_("Cannot modify Light Mixer on a linked scene.")
_MSG_LINKED_LIGHT = n_("Cannot modify Gobo/IES on a linked light.")

_TINT_CYCLE = (
    ("NEUTRAL", TINT_PRESET_RGB["NEUTRAL"]),
    ("WARM", TINT_PRESET_RGB["WARM"]),
    ("COOL", TINT_PRESET_RGB["COOL"]),
)


def _rgb_close(a, b, tol=0.05):
    return all(abs(float(a[i]) - float(b[i])) <= tol for i in range(3))


def _classify_tint(rgb):
    if not rgb or len(rgb) < 3:
        return "NEUTRAL"
    for preset in ("NEUTRAL", "WARM", "COOL"):
        if _rgb_close(rgb, TINT_PRESET_RGB[preset]):
            return preset
    r, g, b = float(rgb[0]), float(rgb[1]), float(rgb[2])
    if max(abs(r - 1.0), abs(g - 1.0), abs(b - 1.0)) <= 0.04:
        return "NEUTRAL"
    if r - b > 0.08 and g >= b:
        return "WARM"
    if b - r > 0.08 and g >= r:
        return "COOL"
    return "CUSTOM"


def _next_tint(cur_rgb):
    cur = _classify_tint(cur_rgb)
    order = [k for k, _ in _TINT_CYCLE]
    if cur not in order:
        return _TINT_CYCLE[0]
    nxt = (order.index(cur) + 1) % len(_TINT_CYCLE)
    return _TINT_CYCLE[nxt]


def _is_linked_id(datablock):
    return (
        datablock is not None
        and (getattr(datablock, "library", None) is not None or getattr(datablock, "override_library", None) is not None)
    )


def _active_light(scene, view_layer=None):
    """Return ONLY the active or selected LIGHT in ``scene`` (never silently pick an unrelated light)."""
    if view_layer is not None:
        obj = getattr(view_layer.objects, "active", None)
        if obj is not None and obj.type == "LIGHT" and obj.name in scene.objects:
            return obj
        for cand in view_layer.objects.selected:
            if cand.type == "LIGHT" and cand.name in scene.objects:
                return cand
    return None


class _LightMixerSource:
    """Undo-safe adapter binding ``LightMixerCard`` to live scene lights via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _scene_and_layer(self, host=None):
        _window, scene, layer = card_scene.scene_and_layer(self.card, self.scope, host)
        return scene, layer

    def snapshot(self):
        scene, layer = self._scene_and_layer()
        if scene is None:
            return card_mod.Snapshot()
        store = eng.load_mixer_store(scene)
        channels = tuple(
            card_mod.MixerChannelItem(
                group=g,
                ev=float(store["channels"][g].get("ev", 0.0)),
                muted=bool(store["channels"][g].get("muted", False)),
                solo=bool(store["channels"][g].get("solo", False)),
                tint_preset=_classify_tint(store["channels"][g].get("tint")),
                tint_rgba=tuple(float(v) for v in (store["channels"][g].get("tint") or TINT_PRESET_RGB["NEUTRAL"])[:4]),
            )
            for g in store["order"]
        )
        light = _active_light(scene, layer)
        active_gobo = str(light.data.get(GOBO_PROP, "NONE")) if (light and light.data) else "NONE"
        tracked = [light] if light is not None else []
        return card_mod.Snapshot(
            channels=channels,
            active_light=light.name if light else "",
            active_gobo=active_gobo,
            render_engine=str(scene.render.engine),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
        )

    def apply(self, action, value, options, host=None):
        scene, layer = self._scene_and_layer(host)
        if scene is None:
            return False, "error", iface_(card_scene.SCENE_GONE), ""
        if _is_linked_id(scene):
            return False, "error", iface_(_MSG_LINKED), ""
        if action == "setup_groups":
            res = eng.setup_light_groups(scene, layer)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message="Setup Light Groups")  # i18n: Blender undo step label
            return True, "success", plural_(
                res["group_count"],
                "Configured {count} Light Mixer group.",
                "Configured {count} Light Mixer groups.",
            ), ""
        if action in ("ev_down", "ev_up", "ev_step"):
            store = eng.load_mixer_store(scene)
            if action == "ev_step":
                grp, _sep, step_s = str(value or "").rpartition("|")
                try:
                    delta = float(step_s)
                except ValueError:
                    return False, "error", str(value), ""
            else:
                grp, delta = value, (-0.5 if action == "ev_down" else 0.5)
            if grp not in store["channels"]:
                return False, "error", str(grp), ""
            ch = eng.set_channel(scene, grp, ev=float(store["channels"][grp].get("ev", 0.0)) + delta)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer EV {grp}")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_EV).format(group=grp, ev=ch["ev"]), ""
        if action in ("cycle_tint", "set_tint"):
            store = eng.load_mixer_store(scene)
            if action == "set_tint":
                grp, _sep, preset = str(value or "").rpartition("|")
                preset = preset.upper()
                if grp not in store["channels"] or preset not in TINT_PRESET_RGB:
                    return False, "error", str(value), ""
                rgba = TINT_PRESET_RGB[preset]
            else:
                grp = value
                if grp not in store["channels"]:
                    return False, "error", str(grp), ""
                preset, rgba = _next_tint(store["channels"][grp].get("tint"))
            eng.set_channel(scene, grp, tint=rgba)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer Tint {grp}")  # i18n: Blender undo step label
            tint_txt = iface_(card_mod.TINT_LABELS.get(preset, card_mod.TINT_NEUTRAL))
            return True, "success", iface_(_MSG_TINT).format(group=grp, tint=tint_txt), ""
        if action == "toggle_solo":
            eng.solo_group(scene, value)
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer Solo {value}")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_SOLO).format(group=value), ""
        if action == "toggle_mute":
            store = eng.load_mixer_store(scene)
            if value not in store["channels"]:
                return False, "error", str(value), ""
            eng.set_channel(scene, value, muted=not bool(store["channels"][value].get("muted", False)))
            eng.sync_compositor_light_mixer(scene, layer)
            bpy.ops.ed.undo_push(message=f"Light Mixer Mute {value}")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_MUTE).format(group=value), ""
        if action == "push_scene":
            res = eng.push_mixer_to_scene_lights(scene)
            eng.sync_compositor_light_mixer(scene, layer, neutral=True)
            bpy.ops.ed.undo_push(message="Push Light Mixer to Scene")  # i18n: Blender undo step label
            return True, "success", plural_(
                res["updated_count"],
                "Pushed mixer values to {count} scene light.",
                "Pushed mixer values to {count} scene lights.",
            ), ""
        if action == "reset_mixer":
            eng.reset_mixer(scene)
            eng.sync_compositor_light_mixer(scene, layer, neutral=True)
            bpy.ops.ed.undo_push(message="Reset Light Mixer")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_RESET), ""
        if action in ("apply_gobo", "clear_gobo"):
            light = _active_light(scene, layer)
            if light is None:
                return False, "error", iface_(_MSG_NEED_LIGHT), ""
            if _is_linked_id(light) or _is_linked_id(light.data):
                return False, "error", iface_(_MSG_LINKED_LIGHT), ""
            opts = options or {}
            pat = "NONE" if action == "clear_gobo" else opts.get("gobo_pattern", "WINDOW_BLINDS")
            eng.apply_gobo_ies_projector(
                light,
                pattern=pat,
                scale=float(opts.get("gobo_scale", 2.0)),
                contrast=float(opts.get("gobo_contrast", 0.75)),
                rotation_deg=float(opts.get("gobo_rotation", 0.0)),
                softness=float(opts.get("gobo_softness", 0.25)),
                enable=(pat != "NONE"),
            )
            bpy.ops.ed.undo_push(message=f"Gobo {pat}")  # i18n: Blender undo step label
            msg = (
                iface_(_MSG_GOBO_CLEARED).format(light=light.name)
                if pat == "NONE"
                else iface_(_MSG_GOBO_OK).format(pattern=card_mod.gobo_pattern_label(pat), light=light.name)
            )
            return True, "success", msg, ""
        return False, "error", str(action), ""


class ANGELO_OT_light_mixer_setup(bpy.types.Operator):
    """Assign scene lights to Cycles Light Groups for interactive mixing"""

    bl_idname = "angelo.light_mixer_setup"
    bl_label = "Setup Light Mixer Groups"
    bl_description = "Assign scene lights and World to Cycles Light Groups and wire the live Compositor mixer"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if _is_linked_id(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        res = eng.setup_light_groups(context.scene, context.view_layer)
        sync_res = eng.sync_compositor_light_mixer(context.scene, context.view_layer)
        if sync_res.get("fallback_single_image"):
            self.report({"WARNING"}, rpt_("Light Mixer groups created ({count}); render in Cycles to populate per-group passes",
                                          count=res["group_count"]))
        else:
            self.report({"INFO"}, plural_(
                res["group_count"],
                "Configured {count} Light Mixer group.",
                "Configured {count} Light Mixer groups.",
            ))
        return {"FINISHED"}


class ANGELO_OT_light_mixer_push(bpy.types.Operator):
    """Bake Light Mixer exposure, color tint, solo and mute values back into scene lights"""

    bl_idname = "angelo.light_mixer_push"
    bl_label = "Push Light Mixer to Scene Lights"
    bl_description = "Bake Light Mixer exposure, tint, solo, and mute values back into scene lights and reset compositor gains"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if _is_linked_id(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        res = eng.push_mixer_to_scene_lights(context.scene)
        eng.sync_compositor_light_mixer(context.scene, context.view_layer, neutral=True)
        self.report({"INFO"}, plural_(
            res["updated_count"],
            "Pushed mixer values to {count} scene light.",
            "Pushed mixer values to {count} scene lights.",
        ))
        return {"FINISHED"}


class ANGELO_OT_light_gobo_apply(bpy.types.Operator):
    """Apply a procedural Gobo or IES photometric projection profile to the active light"""

    bl_idname = "angelo.light_gobo_apply"
    bl_label = "Apply Light Gobo / IES"
    bl_description = "Install or clear a procedural Gobo or IESNA LM-63 photometric projector on the active light"
    bl_options = {"REGISTER", "UNDO"}

    pattern: bpy.props.EnumProperty(
        name="Pattern",
        items=[(p, card_mod.gobo_pattern_label(p), "") for p in GOBO_PATTERNS],
        default="WINDOW_BLINDS",
    )
    scale: bpy.props.FloatProperty(name="Scale", default=2.0, min=0.1, max=20.0)
    contrast: bpy.props.FloatProperty(name="Contrast", default=0.75, min=0.0, max=1.0)
    rotation_deg: bpy.props.FloatProperty(name="Rotation", default=0.0, min=-360.0, max=360.0)
    softness: bpy.props.FloatProperty(name="Softness", default=0.2, min=0.0, max=1.0)
    ies_falloff: bpy.props.FloatProperty(name="IES Falloff", default=2.2, min=0.5, max=8.0)

    def execute(self, context):
        if _is_linked_id(context.scene):
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        light = context.active_object if (context.active_object and context.active_object.type == "LIGHT") else None
        if light is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_LIGHT))
            return {"CANCELLED"}
        if _is_linked_id(light) or _is_linked_id(light.data):
            self.report({"ERROR"}, rpt_(_MSG_LINKED_LIGHT))
            return {"CANCELLED"}
        eng.apply_gobo_ies_projector(
            light,
            pattern=self.pattern,
            scale=self.scale,
            contrast=self.contrast,
            rotation_deg=self.rotation_deg,
            softness=self.softness,
            ies_falloff=self.ies_falloff,
            enable=(self.pattern != "NONE"),
        )
        msg = (
            rpt_(_MSG_GOBO_CLEARED).format(light=light.name)
            if self.pattern == "NONE"
            else rpt_(_MSG_GOBO_OK).format(pattern=card_mod.gobo_pattern_label(self.pattern), light=light.name)
        )
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class ANGELO_OT_light_mixer_card(bpy.types.Operator):
    """Open the Angelo Light Mixer & Gobos corner card"""

    bl_idname = "angelo.light_mixer_card"
    bl_label = "Light Mixer & Gobos"
    bl_description = "Open the Interactive Light Mixer and Gobo/IES Projector corner card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _LightMixerSource(scope)
        card = card_mod.LightMixerCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_light_mixer_setup,
    ANGELO_OT_light_mixer_push,
    ANGELO_OT_light_gobo_apply,
    ANGELO_OT_light_mixer_card,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "light_mixer", TITLE, WHY, glyph=GLYPH, order=61,
        operator="angelo.light_mixer_card", owner="light_mixer_ui", opens="card",
        keywords=("light mixer", "light groups", "relight", "exposure", "gobo", "ies", "projector", "blinds"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("light_mixer")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
