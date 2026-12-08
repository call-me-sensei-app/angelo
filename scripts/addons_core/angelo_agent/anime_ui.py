# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Anime & Stylized card launcher, live scene bridge, and registration.

Opens the non-modal ``AnimeCard`` corner card from the chat bar's + menu (Render group)
and F3 search via ``angelo.anime_card``. Each button runs its Undoable operator inside the
card's own scene and view layer (``card_scene``, ``card_identity``).
"""

import contextlib

import bpy

from . import anime_card as card_mod, anime_card_ops as ops, card_identity, card_keep_clear as keep, live_windows
from .display_text import operator_reason
from .ui_text import iface_, n_, plural_

TITLE = n_("Anime & Stylized")
WHY = n_("Cel shaders, inverted-hull outlines, smooth face normals, line art, hair strands and 3-point anime lighting")
GLYPH = "anime_style"
FAILED = n_("That action could not run")
APPLIED_CEL = n_("Applied {style} ({bands}) to {objects}")
APPLIED_OUTLINE = n_("Applied inverted-hull outline to {objects}")
APPLIED_NORMALS_MOD = n_("Added live ellipsoidal normals to {objects}")
APPLIED_NORMALS_BAKE = n_("Baked ellipsoidal normals onto {objects}")
ADDED_LINEART = n_("Added GPv3 Line Art ({name})")
ADDED_HAIR = n_("Added stylized hair strand ({name})")
ADDED_LIGHTING = n_("Set up 3-point anime lighting")


def _local_meshes(view_layer):
    if view_layer is None:
        return []
    active = getattr(view_layer.objects, "active", None)
    selected = [obj for obj in view_layer.objects if obj.type == "MESH" and obj.library is None
                and obj.select_get(view_layer=view_layer)]
    if active is not None and active.type == "MESH" and active.library is None and active not in selected:
        selected.insert(0, active)
    return [obj for obj in selected if obj == active] + [obj for obj in selected if obj != active]


def _style_label(style):
    return next((iface_(lbl) for key, lbl in card_mod.STYLES if key == style), style)


class Live:
    """Reads live scene state and runs Undoable anime operators inside the card's bound scene."""

    def __init__(self, initial_meshes, scope=None):
        self._held = card_identity.Held(initial_meshes)
        self.card = None
        self.scope = scope   # The launch's one scene and view layer (card_scene.Scope), from launch through Apply.

    def _scene_and_layer(self, host=None):
        from . import card_scene
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def _resolve_meshes(self, layer):
        live_selected = _local_meshes(layer)
        if live_selected:
            self._held = card_identity.Held(live_selected)
            return live_selected
        resolved = [obj for obj in self._held.resolve().values() if obj is not None and obj.type == "MESH"]
        if layer is not None:
            resolved = [obj for obj in resolved if layer.objects.get(obj.name) == obj]
        return resolved

    def snapshot(self):
        _window, scene, layer = self._scene_and_layer()
        meshes = self._resolve_meshes(layer)
        engine = getattr(getattr(scene, "render", None), "engine", "BLENDER_EEVEE") if scene else "BLENDER_EEVEE"
        screen = keep.view_screen(meshes) if meshes else keep.NOTHING
        return card_mod.Snapshot(names=tuple(obj.name for obj in meshes), engine=engine, keep_clear=screen)

    def apply(self, action, options, host):
        from . import card_scene
        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, iface_(card_scene.SCENE_GONE)
        meshes = self._resolve_meshes(layer)
        outer = {"window": window} if window is not None else {}
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        if area is not None:
            outer["area"] = area
        inner = {"scene": scene, "view_layer": layer}
        if meshes:
            inner.update(active_object=meshes[0], object=meshes[0], selected_objects=meshes)
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as error:
            stack.close()
            return False, operator_reason(error)
        with stack:
            try:
                if meshes:
                    for obj in layer.objects:
                        obj.select_set(obj in meshes, view_layer=layer)
                    layer.objects.active = meshes[0]
                result = _invoke_op(action, options)
            except (ReferenceError, RuntimeError) as error:
                return False, operator_reason(error)
        if not (result & {"FINISHED"}):
            return False, iface_(FAILED)
        return True, _feedback(action, options, ops.last_result())


def _invoke_op(action, options):
    if action == "apply_cel":
        return bpy.ops.angelo.anime_cel_shader("EXEC_DEFAULT", True, style=options["style"], bands=options["bands"])
    if action == "apply_outline":
        return bpy.ops.angelo.anime_outline("EXEC_DEFAULT", True, thickness=options["thickness"])
    if action == "apply_normals":
        return bpy.ops.angelo.anime_face_normals("EXEC_DEFAULT", True, apply_bake=options["apply_bake"])
    if action == "add_lineart":
        return bpy.ops.angelo.anime_lineart("EXEC_DEFAULT", True)
    if action == "add_hair":
        return bpy.ops.angelo.anime_hair_strand("EXEC_DEFAULT", True)
    return bpy.ops.angelo.anime_lighting("EXEC_DEFAULT", True)


def _feedback(action, options, receipt):
    count = int(receipt.get("count", 0))
    objs = plural_(count, "{count} mesh", "{count} meshes")
    if action == "apply_cel":
        bands_text = plural_(options["bands"], "{count} band", "{count} bands")
        return iface_(APPLIED_CEL, style=_style_label(options["style"]), bands=bands_text, objects=objs)
    if action == "apply_outline":
        return iface_(APPLIED_OUTLINE, objects=objs)
    if action == "apply_normals":
        tpl = APPLIED_NORMALS_BAKE if options["apply_bake"] else APPLIED_NORMALS_MOD
        return iface_(tpl, objects=objs)
    if action == "add_lineart":
        return iface_(ADDED_LINEART, name=receipt.get("object", "AnimeLineArt"))
    if action == "add_hair":
        return iface_(ADDED_HAIR, name=receipt.get("object", "AnimeHairStrand"))
    return iface_(ADDED_LIGHTING)


class ANGELO_OT_anime_card(bpy.types.Operator):
    bl_idname = "angelo.anime_card"
    bl_label = "Anime & Stylized"
    bl_description = "Cel shaders, inverted-hull outlines, smooth face normals, line art, hair strands and 3-point anime lighting"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:   # Its meshes from one scene's view layer, the scene its card then writes.
            scope = card_scene.resolve(context)
            source = Live(scope.take(_local_meshes(scope.view_layer())), scope)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        card = card_mod.AnimeCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (*ops.CLASSES, ANGELO_OT_anime_card)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "anime_toolkit", TITLE, WHY, glyph=GLYPH, order=29,
        operator="angelo.anime_card", owner="anime_ui", opens="card"))


def unregister():
    from . import card_host, chat_destinations
    chat_destinations.unregister("anime_toolkit")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
