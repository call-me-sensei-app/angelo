# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hand Grab / Finger-to-Prop card launcher, live scene bridge, and registration.

Opens the non-modal ``HandGrabCard`` corner card from the chat bar's + menu (Rig group) and F3
search via ``angelo.hand_grab_card``. Applying runs ``bpy.ops.angelo.hand_grab_prop`` inside the
card's own scene and view layer (``card_scene``, ``card_identity``).
"""

import contextlib

import bpy

from . import (card_identity, card_keep_clear as keep, hand_grab_card as card_mod, hand_grab_ops as ops,
               hand_grab_read as read, hand_grab_spec as spec, live_windows)
from .display_text import operator_reason
from .refusal_codes import RefusalError
from .ui_text import iface_, join, n_, plural_

TITLE = n_("Hand Grab")
WHY = n_("Wrap or resolve skinned fingers around prop meshes within the clearance you choose, or pose nothing "
         "and say why; or release a grasp")
GLYPH = "hand_grab"
FAILED = n_("Hand grab could not run")
WRAPPED_STATUS = n_("Wrapped {digits}")
RESOLVED_STATUS = n_("Resolved {digits}")
RELEASED_STATUS = n_("Released {hands}")
MAX_PEN_STATUS = n_("max penetration {depth} mm")


def _detect_selection(view_layer):
    """Find local editable Armature and selected prop meshes in ``view_layer``."""
    if view_layer is None:
        return None, []
    active = getattr(view_layer.objects, "active", None)
    selected = [obj for obj in view_layer.objects if obj.select_get(view_layer=view_layer)]
    if active is not None and active not in selected:
        selected.insert(0, active)
    armature = active if (active is not None and active.type == "ARMATURE" and active.library is None) else None
    if armature is None:
        arms = [obj for obj in selected if obj.type == "ARMATURE" and obj.library is None]
        armature = arms[0] if len(arms) == 1 else None
    skinned = None
    if armature is not None:
        try:
            skinned = read.find_skinned_mesh(view_layer, armature)
        except RefusalError:
            skinned = None
    meshes = [obj for obj in selected if obj.type == "MESH"]
    props = [obj for obj in meshes if obj != skinned]
    if not props and skinned is not None and skinned in meshes:
        props = [skinned]
    return armature, props


def _skin_problem(view_layer, armature):
    """Why the operator would refuse to find the hand's mesh (translated), or "": the snapshot shows it and Apply
    stays off, instead of a press that is certain to fail."""
    if view_layer is None or armature is None:
        return ""
    try:
        read.find_skinned_mesh(view_layer, armature)
    except RefusalError:
        found = any(obj.type == "MESH" and read._armature_modifier(obj, armature) for obj in view_layer.objects)
        return iface_(card_mod.MANY_SKINS if found else card_mod.NO_SKIN, armature=armature.name)
    return ""


def _frame_window(scene):
    if scene is None:
        return 1, 25
    start = int(getattr(scene, "frame_start", 1))
    end = int(getattr(scene, "frame_end", max(start, 25)))
    if end < start:
        end = start
    clamped_end = min(end, start + spec.MAX_BAKE_FRAMES - 1)
    return start, clamped_end


class Live:
    """Live scene reader and operator invoker for ``HandGrabCard``."""

    def __init__(self, armature, props, scope=None):
        self._armature = card_identity.Ref(armature)
        self._props = card_identity.Held(props)
        self.card = None
        self.scope = scope   # The launch's one scene and view layer (card_scene.Scope), from launch through Apply.

    def _scene_and_layer(self, host=None):
        from . import card_scene
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def _resolve(self, layer):
        live_arm, live_props = _detect_selection(layer)
        if live_arm is not None:
            self._armature = card_identity.Ref(live_arm)
        if live_props:
            self._props = card_identity.Held(live_props)
        arm = self._armature.get()
        if arm is not None and (arm.type != "ARMATURE" or (layer is not None and layer.objects.get(arm.name) != arm)):
            arm = None
        props = [obj for obj in self._props.resolve().values() if obj is not None and obj.type == "MESH"]
        if layer is not None:
            props = [obj for obj in props if layer.objects.get(obj.name) == obj]
        return arm, props

    def snapshot(self):
        _window, scene, layer = self._scene_and_layer()
        arm, props = self._resolve(layer)
        f_start, f_end = _frame_window(scene)
        tracked = ([arm] if arm is not None else []) + props
        screen = keep.view_screen(tracked) if tracked else keep.NOTHING
        return card_mod.Snapshot(
            armature=arm.name if arm is not None else "",
            props=tuple(obj.name for obj in props),
            frame_start=f_start, frame_end=f_end, keep_clear=screen,
            problem=_skin_problem(layer, arm),
        )

    def apply(self, options, host):
        from . import card_scene
        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, iface_(card_scene.SCENE_GONE)
        arm, props = self._resolve(layer)
        if arm is None:
            return False, iface_(card_mod.NO_ARMATURE)
        if options["mode"] != "RELEASE" and not props:
            return False, iface_(card_mod.NO_PROP, armature=arm.name)
        f_start, f_end = _frame_window(scene)
        selected = [arm] + (props if options["mode"] != "RELEASE" else [])
        outer = {"window": window} if window is not None else {}
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        if area is not None:
            outer["area"] = area
        inner = {"scene": scene, "view_layer": layer, "active_object": arm, "object": arm, "selected_objects": selected}
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as error:
            stack.close()
            return False, operator_reason(error)
        with stack:
            try:
                for obj in layer.objects:
                    obj.select_set(obj in selected, view_layer=layer)
                layer.objects.active = arm
                result = bpy.ops.angelo.hand_grab_prop(
                    "EXEC_DEFAULT", True,
                    mode=options["mode"],
                    grip_style=options["grip_style"],
                    hand_side=options["side"],
                    clearance_mm=float(options["clearance_mm"]),
                    keyframe=bool(options["multi_frame"]),
                    bake_range=bool(options["multi_frame"]),
                    frame_start=f_start,
                    frame_end=f_end,
                    frame_step=1,
                )
            except (ReferenceError, RuntimeError) as error:
                return False, operator_reason(error)
        if not (result & {"FINISHED"}):
            return False, iface_(FAILED)
        return True, format_status(ops.last_result())


def format_status(receipt):
    mode = receipt.get("mode", "WRAP")
    hands = int(receipt.get("hands", 0))
    digits = int(receipt.get("contacted_digits", 0))
    depth_mm = float(receipt.get("max_penetration_mm", 0.0))
    frames = int(receipt.get("frames_baked", 1))
    parts = []
    if mode == "RELEASE":
        parts.append(iface_(RELEASED_STATUS, hands=plural_(hands, "{count} hand", "{count} hands")))
    else:
        tpl = RESOLVED_STATUS if mode == "RESOLVE" else WRAPPED_STATUS
        parts.append(iface_(tpl, digits=plural_(digits, "{count} digit", "{count} digits")))
        parts.append(iface_(MAX_PEN_STATUS, depth="%.3f" % depth_mm))
    if frames > 1:
        parts.append(plural_(frames, "{count} frame", "{count} frames"))
    return join(parts)


class ANGELO_OT_hand_grab_card(bpy.types.Operator):
    bl_idname = "angelo.hand_grab_card"
    bl_label = "Hand Grab"
    bl_description = ("Wrap or resolve skinned fingers around prop meshes within the clearance you choose, or pose "
                      "nothing and say why; or release a grasp")
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:   # Its rig and props from one scene's view layer, the scene its card then writes.
            scope = card_scene.resolve(context)
            arm, props = _detect_selection(scope.view_layer())
            scope.take([arm, *props])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = Live(arm, props, scope)
        card = card_mod.HandGrabCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_hand_grab_card,)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "hand_grab", TITLE, WHY, glyph=GLYPH, order=54,
        operator="angelo.hand_grab_card", owner="hand_grab_ui", opens="card"))


def unregister():
    from . import card_host, chat_destinations
    chat_destinations.unregister("hand_grab")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
