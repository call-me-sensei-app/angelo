# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Anime & Stylized card launcher, live scene bridge, OS file picker, and registration.

Opens the non-modal ``AnimeCard`` corner card from the chat bar's + menu (Render group)
and F3 search via ``angelo.anime_card``. Each button runs its Undoable operator inside the
card's own scene and view layer (``card_scene``, ``card_identity``).
"""

import contextlib

import bpy

from . import anime_card as card_mod, anime_card_ops as ops, card_identity, card_keep_clear as keep, live_windows
from .display_text import operator_reason
from .studios.painterly import card_bridge as paint_bridge
from .studios.painterly_foliage import card_bridge as pf_bridge, ui_ops as pf_ui_ops
from .studios.parametric_character import card_section as param_sec
from .studios.puppet_25d import card_bridge as p25_bridge
from .ui_text import iface_, n_, plural_

TITLE = n_("Anime & Stylized")
WHY = n_("Cel shaders, painterly brushstrokes & foliage, outlines, face normals, 2.5D puppets, 2D-look cheats, hair & lighting")
GLYPH = "anime_style"
FAILED = n_("That action could not run")
NEED_OBJECT_OR_POSE = n_("Switch to Object or Pose Mode to open the Stylized Hair Toolkit")
PICK_SOURCE_PROMPT = n_("Choose an illustration (.png / .jpg / .webp) or layered .psd file.")
APPLIED_CEL = n_("Applied {style} ({bands}) to {objects}")
APPLIED_OUTLINE = n_("Applied inverted-hull outline to {objects}")
APPLIED_NORMALS_MOD = n_("Added live ellipsoidal normals to {objects}")
APPLIED_NORMALS_BONE_RADIAL = n_("Added live Bone-Radial GN normals to {objects}")
APPLIED_NORMALS_BAKE = n_("Baked ellipsoidal normals onto {objects}")
APPLIED_FACE_SDF = n_("Applied 3-Elevation Face SDF ({preset}) to {name}")
ADDED_LINEART = n_("Added GPv3 Line Art ({name})")
ADDED_HAIR = n_("Added stylized hair strand ({name})")
APPLIED_HAIR_HIGHLIGHT = n_("Applied anime hair highlight to {objects}")
ADDED_LIGHTING = n_("Set up 3-point anime lighting")

PUPPET_ACTIONS = frozenset({
    "puppet_decompose", "puppet_build", "puppet_attach_body", "puppet_bake_sway",
    "puppet_export_psd", "puppet_remove",
    "cheat_apply", "cheat_tune", "cheat_reset", "cheat_bake_orbit",
    "cheat_export_scripts", "cheat_remove",
    "flatten_apply", "flatten_tune", "flatten_toggle", "flatten_paint_mask", "flatten_export_shaders", "flatten_remove",
    "tb_apply", "tb_tune", "tb_toggle", "tb_export_shaders", "tb_remove",
})
PAINTERLY_ACTIONS = frozenset({
    "pf_create_tree", "pf_dress_proxy", "pf_restyle_mesh",
    "pf_tune", "pf_reroll_seed", "pf_bake_game_ready", "pf_fix_bounces", "pf_remove",
})
_ACTIVE_ANIME_CARD = None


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

    def browse_source(self, _host=None):
        global _ACTIVE_ANIME_CARD
        _ACTIVE_ANIME_CARD = self.card
        try:
            bpy.ops.angelo.anime_pick_puppet_source("INVOKE_DEFAULT")
            return True, iface_(PICK_SOURCE_PROMPT)
        except Exception as error:
            return False, operator_reason(error)

    def snapshot(self):
        from . import hair_sculpt_ops
        from .hair_sculpt_spec import WALL_TAG
        _window, scene, layer = self._scene_and_layer()
        meshes = self._resolve_meshes(layer)
        engine = getattr(getattr(scene, "render", None), "engine", "BLENDER_EEVEE") if scene else "BLENDER_EEVEE"
        screen = keep.view_screen(meshes) if meshes else keep.NOTHING
        char_only = bool(meshes) and all(hair_sculpt_ops.is_character_mesh(o) and not o.get(WALL_TAG) for o in meshes)
        extra = p25_bridge.snapshot_fields(scene, layer, meshes)
        extra.update(pf_bridge.snapshot_fields(scene, layer, meshes))
        extra.update(paint_bridge.snapshot_fields(scene, layer, meshes))
        return card_mod.Snapshot(
            names=tuple(obj.name for obj in meshes),
            engine=engine,
            keep_clear=screen,
            character_only=char_only,
            **extra,
        )

    def apply(self, action, options, host):
        from . import card_scene
        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, iface_(card_scene.SCENE_GONE)
        if action == "open_hair_toolkit":
            active = getattr(layer.objects, "active", None)
            active_mode = getattr(active, "mode", "OBJECT") if active is not None else "OBJECT"
            in_edit = bool(getattr(getattr(active, "data", None), "is_editmode", False)) if active is not None else False
            if in_edit or active_mode not in {"OBJECT", "POSE"}:
                return False, iface_(NEED_OBJECT_OR_POSE)
            return _open_hair_card(window, scene, layer)
        if action in PUPPET_ACTIONS:
            return p25_bridge.run_puppet_action(window, scene, layer, self._resolve_meshes(layer), action, options)
        if action in PAINTERLY_ACTIONS:
            return pf_bridge.run_painterly_action(window, scene, layer, self._resolve_meshes(layer), action, options)
        if action in paint_bridge.PAINTERLY_ACTIONS:
            return paint_bridge.run_painterly_action(window, scene, layer, self._resolve_meshes(layer), action, options)
        meshes = self._resolve_meshes(layer)
        outer = {"window": window} if window is not None else {}
        area = (next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None)
                if (window is not None and not bpy.app.background) else None)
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
                if action in param_sec.ANIME_FACE_CURVE_ACTIONS:
                    return param_sec.dispatch_anime_face_curves(options, meshes)
                result = _invoke_op(action, options)
            except (ReferenceError, RuntimeError) as error:
                return False, operator_reason(error)
        if not (result & {"FINISHED"}):
            return False, iface_(FAILED)
        if action == "apply_hair_highlight":
            from . import hair_sculpt_ops
            return True, _feedback(action, options, hair_sculpt_ops.last_result())
        return True, _feedback(action, options, ops.last_result())


def _open_hair_card(window, scene=None, view_layer=None):
    if window is None or bpy.app.background:
        inner = {}
        if scene is not None:
            inner["scene"] = scene
        if view_layer is not None:
            inner["view_layer"] = view_layer
        try:
            with bpy.context.temp_override(**inner):
                if not bpy.ops.angelo.stylized_hair_card.poll():
                    return False, iface_(NEED_OBJECT_OR_POSE)
                result = bpy.ops.angelo.stylized_hair_card("EXEC_DEFAULT")
        except (ReferenceError, RuntimeError) as error:
            return False, operator_reason(error)
        return (True, "") if (result & {"FINISHED"}) else (False, iface_(FAILED))
    area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None)
    outer_chk = {"window": window, **({"area": area} if area is not None else {})}
    inner_chk = {k: v for k, v in (("scene", scene), ("view_layer", view_layer)) if v is not None}
    try:
        with bpy.context.temp_override(**outer_chk), bpy.context.temp_override(**inner_chk):
            if not bpy.ops.angelo.stylized_hair_card.poll():
                return False, iface_(NEED_OBJECT_OR_POSE)
    except (ReferenceError, RuntimeError, TypeError):
        pass
    window_uid = window.session_uid
    scene_uid = scene.session_uid if scene is not None else 0
    view_layer_name = view_layer.name if view_layer is not None else ""

    def run(target):
        if target is None:
            return None
        bound_scene = (next((s for s in bpy.data.scenes if s.session_uid == scene_uid), None)
                       if scene_uid else target.scene)
        if bound_scene is None:
            return None
        bound_layer = bound_scene.view_layers.get(view_layer_name) if view_layer_name else target.view_layer
        if bound_layer is None:
            return None
        area = next((a for a in live_windows.areas(target) if a.type == "VIEW_3D"), None)
        outer = {"window": target, **({"area": area} if area is not None else {})}
        inner = {"scene": bound_scene, "view_layer": bound_layer}
        try:
            with bpy.context.temp_override(**outer), bpy.context.temp_override(**inner):
                if bpy.ops.angelo.stylized_hair_card.poll():
                    bpy.ops.angelo.stylized_hair_card("INVOKE_DEFAULT")
        except (ReferenceError, RuntimeError):
            pass
        return None
    bpy.app.timers.register(
        live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_uid), run),
        first_interval=0.0)
    return True, ""


def _invoke_op(action, options):
    if action == "apply_cel":
        return bpy.ops.angelo.anime_cel_shader("EXEC_DEFAULT", True, style=options["style"], bands=options["bands"])
    if action == "apply_outline":
        return bpy.ops.angelo.anime_outline("EXEC_DEFAULT", True, thickness=options["thickness"])
    if action == "apply_normals":
        normal_mode = options.get("normal_mode") or ("BAKE" if options.get("apply_bake") else "DATA_TRANSFER")
        return bpy.ops.angelo.anime_face_normals(
            "EXEC_DEFAULT", True, normal_mode=normal_mode, apply_bake=bool(options.get("apply_bake", False)),
        )
    if action == "apply_face_sdf":
        return bpy.ops.angelo.anime_face_sdf(
            "EXEC_DEFAULT", True,
            look_preset=options.get("look_preset", "CEL"),
            multi_elevation=bool(options.get("multi_elevation", True)),
        )
    if action == "add_lineart":
        return bpy.ops.angelo.anime_lineart("EXEC_DEFAULT", True)
    if action == "add_hair":
        return bpy.ops.angelo.anime_hair_strand("EXEC_DEFAULT", True)
    if action == "apply_hair_highlight":
        return bpy.ops.angelo.stylized_hair_highlight(
            "EXEC_DEFAULT", True,
            preset=options.get("hair_preset", "CRISP_COMB"),
            preserve_existing_color=True,
        )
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
        mode = options.get("normal_mode") or ("BAKE" if options.get("apply_bake") else "DATA_TRANSFER")
        if mode == "BAKE":
            tpl = APPLIED_NORMALS_BAKE
        elif mode == "BONE_RADIAL":
            tpl = APPLIED_NORMALS_BONE_RADIAL
        else:
            tpl = APPLIED_NORMALS_MOD
        return iface_(tpl, objects=objs)
    if action == "apply_face_sdf":
        preset_lbl = _style_label("TOUMEIKAN") if options.get("look_preset") == "TOUMEIKAN" else "Cel"
        return iface_(APPLIED_FACE_SDF, preset=preset_lbl, name=receipt.get("target", ""))
    if action == "add_lineart":
        return iface_(ADDED_LINEART, name=receipt.get("object", "AnimeLineArt"))
    if action == "add_hair":
        return iface_(ADDED_HAIR, name=receipt.get("object", "AnimeHairStrand"))
    if action == "apply_hair_highlight":
        return iface_(APPLIED_HAIR_HIGHLIGHT, objects=objs)
    return iface_(ADDED_LIGHTING)


class ANGELO_OT_anime_pick_puppet_source(bpy.types.Operator):
    """Pick an illustration (.png/.jpg/.webp) or layered .psd for the 2.5D Puppet builder."""

    bl_idname = "angelo.anime_pick_puppet_source"
    bl_label = "Pick 2.5D Puppet Source"
    bl_description = "Choose a layered .psd or 2D illustration (.png, .jpg, .webp) for 2.5D Puppet rigging"
    bl_options = {"INTERNAL"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.psd;*.png;*.jpg;*.jpeg;*.webp", options={"HIDDEN"})

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, _context):
        from . import card_host
        if _ACTIVE_ANIME_CARD is not None and self.filepath:
            _ACTIVE_ANIME_CARD.set_picked_source(self.filepath)
            card_host.refresh(card_mod.KIND)
        return {"FINISHED"}


class ANGELO_OT_anime_card(bpy.types.Operator):
    bl_idname = "angelo.anime_card"
    bl_label = "Anime & Stylized"
    bl_description = "Cel shaders, outlines, smooth face normals, 2.5D puppets, 2D-look camera cheats, painterly foliage, line art & lighting"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active(card_mod.KIND):
            active = card_host.active_card()
            if active is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:   # Its meshes from one scene's view layer, the scene its card then writes.
            scope = card_scene.resolve(context)
            source = Live(scope.take(_local_meshes(scope.view_layer())), scope)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        card = card_mod.AnimeCard(source)
        if self.target_tab:
            card.select_target_tab(self.target_tab)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (*ops.CLASSES, *pf_ui_ops.CLASSES, ANGELO_OT_anime_pick_puppet_source, ANGELO_OT_anime_card)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "anime_toolkit", TITLE, WHY, glyph=GLYPH, order=29,
        operator="angelo.anime_card", owner="anime_ui", opens="card"))


def unregister():
    from . import card_host, chat_destinations
    global _ACTIVE_ANIME_CARD
    _ACTIVE_ANIME_CARD = None
    chat_destinations.unregister("anime_toolkit")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
