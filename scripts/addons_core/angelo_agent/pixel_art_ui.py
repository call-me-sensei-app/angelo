# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art by hand and for the agent (doc/angelo/pixel_art.rst).

``angelo.pixel_art`` sets the active mesh up: by hand it opens the Pixel Art card (``pixel_art_card``, which can start
Texture Paint with the Pixel Pencil); from its properties alone, EXEC_DEFAULT, for the agent's ``pixel_art``
operation. ``angelo.pixel_paint`` is the Pixel Pencil's stroke, in Texture Paint mode and in the Image Editor's paint
mode. ``angelo.pixel_art_check``
measures a set-up object (read-only); ``angelo.pixel_art_export`` saves the texture (scaled by whole texels) and its
palette. Each run leaves its facts as JSON in ``WindowManager.angelo_pixel_art_receipt`` (never saved), which is how
an agent script reads what it did. Reached from the chat bar's + menu (Model > Pixel Art) and F3.
"""

import json
from uuid import uuid4

import bpy

from . import pixel_art, pixel_art_card, pixel_art_cursor, pixel_art_ops, pixel_art_paint as pp
from . import live_target, pixel_art_history, pixel_art_thumbnail, uv_layout_refusals
from .pixel_art_history import start_painting as _start_painting
from .pixel_art_export import ANGELO_OT_pixel_art_export   # The export: pixel_art_export.
from .ui_text import iface_, n_, rpt_

TITLE = n_("Pixel Art")
WHY = n_("Texture a model as pixel art: even pixels, a palette and the Pixel Pencil")
SUMMARY = n_("{object}: {width} x {height} texture, {used} of {colours} colors, {density} px/m")
NO_IMAGE = n_("Pick an image to paint first (Texture Slots)")
UNDO_FAILED = n_("Angelo could not record Make Pixel Art in Undo")
RESULT_CHANGED = n_("This Pixel Art result changed. Make it again before using its result card")


def _receipt(context, receipt):
    context.window_manager.angelo_pixel_art_receipt = json.dumps(receipt, sort_keys=True)


def _begin(context, operation, obj):
    run = dict(operation=operation, run_id=uuid4().hex, status="RUNNING",
               object_uid=obj.session_uid if obj is not None else None,
               mesh_uid=obj.data.session_uid if obj is not None and obj.type == "MESH" else None)
    _receipt(context, run)
    return run


def _report_refusal(operator, context, run, error):
    from . import script_confinement
    _receipt(context, dict(run, status="REFUSED", reason=str(error)))
    operator.report({"ERROR"}, str(error) if script_confinement.confined() else uv_layout_refusals.text(error))
    return {"CANCELLED"}


def _alone_in_edit_mode(layer, obj, viewport=None):
    """Refusal when another edit session is active in ``layer``: viewport-aware by hand (honouring Local View),
    full-layer + shared-datablock only under script confinement (confined stock mode exit)."""
    if layer is None:
        return
    from . import uv_layout, uv_layout_snapshot
    confined = uv_layout_snapshot.is_confined()
    uv_layout.require_clean_edit_context(
        [obj] if obj is not None else [], layer,
        include_hidden=confined, viewport=None if confined else viewport,
        include_shared_data=confined)


def _undo_make():
    if bpy.ops.ed.undo_push(message="Pixel Art") != {"FINISHED"}:   # i18n: Undo history entry, in English.
        raise pixel_art.Refusal(UNDO_FAILED)


class ANGELO_OT_pixel_art(bpy.types.Operator):
    bl_idname = "angelo.pixel_art"
    bl_label = TITLE
    bl_description = WHY
    bl_options = {"REGISTER", "UNDO"}

    # Hard RNA limits here would turn invalid inputs into valid ones before the check.
    density: bpy.props.FloatProperty(name="Pixels per Metre", default=32.0, soft_min=1.0, soft_max=4096.0,
                                     precision=0, step=100,
                                     description="Average texels per world Blender unit of base mesh surface, "
                                     "set per UV island")
    colours: bpy.props.IntProperty(name="Colors", default=32, soft_min=2, soft_max=256,
                                   description="How many colors the palette has")
    spec_json: bpy.props.StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})
    palette: bpy.props.StringProperty(name="Palette Colors", default="", options={"SKIP_SAVE"},
                                      description="Hex colors to use instead (#1a2b3c ...); empty builds one")
    from_palette: bpy.props.StringProperty(name="Palette", default="", options={"SKIP_SAVE"},
                                           description="A palette in this file to use instead; empty builds one")
    unwrap: bpy.props.EnumProperty(name="Unwrap", default="SMART", items=(
        ("SMART", n_("Smart Project"), n_("New islands split at sharp angles")),
        ("SEAMS", n_("From Seams"), n_("New islands cut at the marked seams")),
        ("KEEP", n_("Keep UVs"), n_("The islands the active UV map has"))))
    snap: bpy.props.EnumProperty(name="Snap", default="ISLANDS", items=(
        ("ISLANDS", n_("Islands"), n_("Each island's corner on the texel grid")),
        ("CORNERS", n_("Every Corner"), n_("Every UV on a texel corner: crisp edges on boxy models")),
        ("NONE", n_("None"), n_("Islands where the packer put them"))))
    source: bpy.props.EnumProperty(name="Start From", default="LOOK", items=(
        ("LOOK", n_("Current Look"), n_("The model's colors baked in and reduced to the palette")),
        ("BLANK", n_("Blank"), n_("One color to paint over"))))
    shading: bpy.props.EnumProperty(name="Shading", default="LIT", items=(
        ("LIT", n_("Lit"), n_("Lit by the scene, matte")),
        ("FLAT", n_("Flat"), n_("Exactly the palette's colors, unlit"))))

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def invoke(self, context, event):
        """By hand: the Pixel Art card over the 3D view (pixel_art_card), which runs the set-up itself."""
        from . import card_host, card_scene, launch_targets, pixel_art_card
        if not card_host.is_active(pixel_art_card.KIND):
            try:   # The mesh of one scene and view layer, which its card then sets up (W-20; launch_targets).
                scope = card_scene.resolve(context)
                active = launch_targets.active(context, scope.view_layer())
                obj = scope.take([active])[0] if active is not None else None
            except card_scene.Refused as why:
                self.report({"ERROR"}, str(why))
                return {"CANCELLED"}
            palettes = [p.name for p in bpy.data.palettes if len(p.colors) and not p.name.startswith(".")]
            name = obj.name if obj is not None and obj.type == "MESH" else None
            card_host.request(pixel_art_card.PixelArtCard(name, palettes, CardActions(obj, scope)), scope=scope)
            card_host.pump(lambda: True)
        return {"CANCELLED"}

    def execute(self, context):
        from . import card_scene, launch_targets
        run = None
        try:   # The launch layer's mesh (a script's explicit one when that layer holds it), set up there (W-20 r4).
            scope = card_scene.resolve(context)
            layer, obj = scope.view_layer(), launch_targets.active(context, scope.view_layer())
            run = _begin(context, "pixel_art", obj)
            _alone_in_edit_mode(layer, obj, getattr(context, "space_data", None))
            if self.spec_json:
                if any(self.properties.is_property_set(name) for name in pixel_art.DEFAULTS):
                    raise ValueError("use spec_json or the individual Pixel Art properties")  # i18n: script spec error
                spec = json.loads(self.spec_json)
            else:
                spec = {name: getattr(self, name) for name in pixel_art.DEFAULTS}
            with context.temp_override(scene=scope.scene, view_layer=layer, active_object=obj, object=obj):
                receipt = pixel_art.setup(obj, spec)
        except (ValueError, RuntimeError) as error:   # card_scene.Refused too: its receipt says so (W-20 r3).
            return _report_refusal(self, context, run or _begin(context, "pixel_art", None), error)
        receipt.update(run, status="FINISHED")
        _receipt(context, receipt)
        density = receipt["density_px_per_m"] or {"mean": 0.0}
        self.report({"INFO"}, iface_(SUMMARY, object=obj.name, width=receipt["size"][0], height=receipt["size"][1],
                                     used=receipt["colours_used"], colours=len(receipt["palette"]),
                                     density=round(density["mean"], 1)))
        return {"FINISHED"}


class CardActions:
    """What the Pixel Art card does in Blender: the set-up (one Undo step), painting, export and the thumbnail."""

    def __init__(self, obj, scope=None):
        self.name = obj.name if obj is not None else None   # Shown and kept clear; the object itself held below.
        self._held = live_target.object_ref(obj) if obj is not None else (lambda: None)
        self.scope = scope   # The launch's scene and view layer (card_scene.Scope): its mesh is changed only there.
        self._result_mesh_uid = None
        self._result_image_uid = None

    def _object(self):
        """The mesh, by identity (a rename followed, a namesake never), while the launch's scene holds it (W-20)."""
        obj = self._held()
        if obj is not None and self.scope is not None and not self.scope.holds(obj):
            return None
        return obj

    def _context(self):
        from . import card_host, card_host_area, live_windows
        state = card_host._active
        window = card_host.Host(state).window() if state else bpy.context.window
        # The area the card is shown in (the person's click), else the one a card would take in that window.
        area = next((a for a in live_windows.areas(window) if state and a.session_uid == state.area), None) \
            if window else None
        area = area or (card_host_area.target_area(window) if window else None)
        region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None
        obj = self._object()
        override = {"window": window, "area": area, "region": region, "active_object": obj, "object": obj}
        layer = self.scope.layer_ref() if self.scope is not None else None   # Never another once deleted (W-20).
        if self.scope is not None and layer is None:
            from . import launch_view
            raise pixel_art.Refusal(launch_view.LAYER_GONE)
        if layer is not None and window is not None and window.scene == layer.id_data:   # The launch's layer, not
            override["view_layer"] = layer                                                   # the window's other one.
        return override, obj

    def run(self, spec):
        """Make, and with ``start_painting`` enter Texture Paint, as one Undo step: Redo brings both back."""
        try:
            override, obj = self._context()
            viewport = getattr(getattr(override.get("area"), "spaces", None), "active", None)
            _alone_in_edit_mode(override.get("view_layer") or getattr(override["window"], "view_layer", None),
                                obj, viewport)
        except Exception as error:   # A refused Make replaces an earlier receipt (W-20 review r4 SHOULD).
            _receipt(bpy.context, dict(_begin(bpy.context, "pixel_art", None), status="REFUSED", reason=str(error)))
            raise

        def push():
            entered = bool(spec.get("start_painting")) and obj.mode != "TEXTURE_PAINT"
            put_back = pixel_art_history.editors_kept(bpy.context, bpy.context.area) if entered else None
            if spec.get("start_painting"):
                _start_painting(bpy.context, obj)
            try:
                _undo_make()
            except Exception as reason:   # The set-up rolls back: so do the mode, editors, shading and tool it changed.
                if entered and obj.mode == "TEXTURE_PAINT":
                    try:
                        put_back()
                    except Exception as error:   # Noted on the refusal; the mode is left all the same.
                        reason.add_note("editors not given back: %r" % error)   # i18n: an exception's note
                    bpy.ops.paint.texture_paint_toggle()
                raise
        run = _begin(bpy.context, "pixel_art", obj)
        self._result_image_uid = None
        window = override["window"]
        if window is not None and not bpy.app.background:
            window.cursor_modal_set("WAIT")
        try:
            with bpy.context.temp_override(**override):
                receipt = pixel_art.setup(obj, {k: spec.get(k, v) for k, v in pixel_art.DEFAULTS.items()},
                                          undo_push=push)
        except Exception as error:
            _receipt(bpy.context, dict(run, status="REFUSED", reason=str(error)))
            raise
        finally:
            if window is not None and not bpy.app.background:
                window.cursor_modal_restore()
        self._result_image_uid = receipt["image_uid"]
        self._result_mesh_uid = receipt["mesh_uid"]
        receipt.update(run, status="FINISHED")
        _receipt(bpy.context, receipt)
        return receipt

    def screen(self):
        """What the card keeps clear of in the 3D view it draws in, and the mesh's screen rect
        (``card_keep_clear.view_screen``); read while the card draws without scanning the scene."""
        from . import card_keep_clear
        obj = self._held()
        if obj is None:
            return card_keep_clear.NOTHING
        if self.scope is not None:
            scene = self.scope.scene
            if scene is None or getattr(bpy.context, "scene", None) != scene:
                return card_keep_clear.NOTHING
        return card_keep_clear.view_screen((obj,))

    def check(self):
        """Raise the refusal Paint would meet (a deleted launch layer) while its card is still open to say it."""
        self._context()

    def paint(self):
        override, obj = self._context()
        if obj is not None and override["area"] is not None:
            with bpy.context.temp_override(**override):
                _start_painting(bpy.context, obj)

    def export(self):
        override, obj = self._context()
        if obj is None or obj.type != "MESH" or override["area"] is None:
            raise pixel_art.Refusal(RESULT_CHANGED)
        with bpy.context.temp_override(**override):
            image = self._result_image(obj)
            if image is None:
                raise pixel_art.Refusal(RESULT_CHANGED)
            bpy.ops.angelo.pixel_art_export("INVOKE_DEFAULT", source_object_uid=obj.session_uid,
                                            source_image_uid=image.session_uid)

    def _result_image(self, obj):
        if (obj is not None and obj.type == "MESH" and obj.data.session_uid == self._result_mesh_uid
                and self._result_image_uid is not None):
            image, _node = pixel_art.pixel_image(obj)
            if image is not None and image.session_uid == self._result_image_uid:
                return image
        return None

    def painter(self, receipt):
        image = self._result_image(self._object())
        return pixel_art_thumbnail.Thumbnail(image).paint if image is not None and image.size[0] else None


class ANGELO_OT_pixel_paint(bpy.types.Operator):
    bl_idname = "angelo.pixel_paint"
    bl_label = n_("Pixel Pencil")
    bl_description = n_("Paint or erase whole texels with the palette's color; Ctrl-click takes a texel's color")
    bl_options = {"INTERNAL"}   # Each stroke is one native Undo step of its own (_bpy._angelo_texels).

    mode: bpy.props.EnumProperty(name="Mode", items=pp.MODES, default="PENCIL")
    size: bpy.props.IntProperty(name="Size", default=1, min=1, max=64, description="Brush size in texels")
    round_tip: bpy.props.BoolProperty(name="Round Tip", default=False, description="A round brush instead of a square")
    pixel_perfect: bpy.props.BoolProperty(name="Pixel Perfect", default=True,
                                          description="One-texel lines without doubled corner steps")

    @classmethod
    def poll(cls, context):
        space = context.space_data
        if space is not None and space.type == "IMAGE_EDITOR":
            return space.mode == "PAINT"
        obj = context.active_object
        return (space is not None and space.type == "VIEW_3D" and obj is not None and obj.type == "MESH"
                and context.mode == "PAINT_TEXTURE")

    def _track_apply(self, stroke):
        base_apply = getattr(stroke, "apply", None)
        if not callable(base_apply):
            return
        def _track(groups):
            written = base_apply(groups)
            for tile, (paint, _restore) in groups.items():
                if paint:
                    self._painted.setdefault(tile, set()).update(map(tuple, paint))
            return written
        stroke.apply = _track

    def invoke(self, context, event):
        inputs = getattr(getattr(context, "preferences", None), "inputs", None)
        if getattr(event, "alt", False) and not getattr(event, "ctrl", False) and not getattr(event, "shift", False) and getattr(inputs, "use_mouse_emulate_3_button", False):
            return {"PASS_THROUGH"}
        self._stroke, self._painted = None, {}
        if pp.texels is None or pp.texels.is_open():
            self.report({"ERROR"}, rpt_(pp.NO_NATIVE if pp.texels is None else pp.START_FAILED))
            return {"CANCELLED"}
        pp.last_stroke.clear()
        keep_open = False
        try:
            image, self._uv_map = pp.canvas(context)
            if image is None:
                raise pp.PaintRefusal(NO_IMAGE)
            mode = "PICK" if event.ctrl else self.mode
            pp.last_stroke["mode"] = mode
            self._space = context.space_data.type
            coord = (event.mouse_region_x, event.mouse_region_y)
            colour = pp.ink(context) if mode in {"PENCIL", "FILL"} else (0.0, 0.0, 0.0, 0.0)
            stroke = self._stroke = pp.Stroke(image, self.size, self.round_tip, self.pixel_perfect, colour, repeat=pp.repeats(context))
            self._track_apply(stroke)
            sample = stroke.sample(context, pp.paint_surface(context, self._uv_map), coord)
            hit, _island = sample
            if hit is None:
                return {"CANCELLED"}
            seed = stroke.canvas.read(hit)
            if mode == "PICK":
                pp.take(context, seed)
                return {"FINISHED"}
            stroke.begin("2D" if self._space == "IMAGE_EDITOR" else "3D")
            if mode == "FILL":
                stroke.fill(hit)
                return {"FINISHED"}
            stroke.paint((sample,))
            stroke.previous = coord
            if not context.window_manager.modal_handler_add(self):
                raise pp.PaintRefusal(pp.START_FAILED)
            keep_open = True
            return {"RUNNING_MODAL"}
        except pp.PaintRefusal as error:
            return self._refused(error)
        finally:
            if not keep_open:
                self.cancel(context)

    def _revert(self):
        stroke, restore = getattr(self, "_stroke", None), getattr(pp.texels, "restore", None)
        if stroke is None or not getattr(self, "_painted", None) or not (callable(restore) and pp.texels.is_open()):
            return
        for tile, coords in self._painted.items():
            if coords:
                try:
                    restore(stroke.image, tile, list(coords))
                except (ValueError, RuntimeError):
                    break

    def modal(self, context, event):
        from . import input_policy
        try:
            ended = event.type == "WINDOW_DEACTIVATE"   # Focus left mid-drag: button release may never come.
            if not ended and input_policy.overlay_passes(event, context.window_manager):
                return {"PASS_THROUGH"}   # Timers and window events pass. Ctrl+Q still quits.
            if self._stroke is None:
                return {"CANCELLED"}
            if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
                if context.space_data is None or context.space_data.type != self._space:
                    raise pp.PaintRefusal(pp.STROKE_ENDED)
                self._stroke.move(context, self._uv_map, (event.mouse_region_x, event.mouse_region_y))
            if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
                self._revert()
                self.cancel(context)
                return {"CANCELLED"}
            if ended or (event.type == "LEFTMOUSE" and event.value == "RELEASE"):
                self.cancel(context)
                return {"FINISHED", "PASS_THROUGH"} if ended else {"FINISHED"}
        except pp.PaintRefusal as error:
            self.cancel(context)
            return self._refused(error)
        except BaseException:
            self.cancel(context)
            raise
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        stroke = getattr(self, "_stroke", None)
        if stroke is not None:
            stroke.close()
            self._stroke = None

    def _refused(self, error):
        pp.last_stroke["refused"] = str(error)   # English diagnostic for the fixture.
        self.report({"ERROR"}, rpt_(str(error)))
        return {"CANCELLED"}


class ANGELO_OT_pixel_art_check(bpy.types.Operator):
    bl_idname = "angelo.pixel_art_check"
    bl_label = n_("Check Pixel Art")
    bl_description = n_("Measure the active mesh's pixel art: texel density, colors used, nearest sampling")
    bl_options = {"REGISTER"}

    density: bpy.props.FloatProperty(name="Pixels per Metre", default=0.0, soft_min=0.0, soft_max=4096.0, precision=0, description="The density the faces should have; 0 checks only that it is even")
    colours: bpy.props.IntProperty(name="Colors", default=0, soft_min=0, soft_max=256, description="The most colors the texture may use; 0 does not check")
    palette: bpy.props.StringProperty(name="Palette Colors", default="", options={"SKIP_SAVE"})
    snap: bpy.props.EnumProperty(name="Snap", default="ISLANDS", items=(("ISLANDS", n_("Islands"), ""), ("CORNERS", n_("Every Corner"), ""), ("NONE", n_("None"), "")), description="How the UVs were snapped (every corner allows more stretch)")

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        obj = context.active_object
        run = _begin(context, "pixel_art_check", obj)
        try:
            if obj is None or obj.type != "MESH":
                raise pixel_art.Refusal(pixel_art.NOT_MESH)
            pixel_art.validate({"density": self.density or pixel_art.DEFAULTS["density"], "colours": self.colours or pixel_art.DEFAULTS["colours"], "palette": self.palette})
            facts = pixel_art.facts(obj)
            facts["checks"] = pixel_art_ops.checks_from_facts(facts, self.density or None, self.colours or None, self.snap, palette=self.palette)
        except (ValueError, RuntimeError) as error:
            return _report_refusal(self, context, run, error)
        facts.update(run, status="FINISHED")
        _receipt(context, facts)
        failed = [c["name"] for c in facts["checks"] if not c["passed"]]
        self.report({"WARNING"} if failed else {"INFO"}, iface_("Pixel art checks failed: {names}", names=", ".join(failed)) if failed else iface_("Pixel art checks passed"))
        return {"FINISHED"}


def _draw_tool(context, layout, tool):
    props = tool.operator_properties(ANGELO_OT_pixel_paint.bl_idname)
    for prop in ("mode", "size", "round_tip", "pixel_perfect"):
        layout.prop(props, prop, expand=(prop == "mode"))
    layout.template_ID(context.tool_settings.image_paint, "palette", new="palette.new")
    layout.operator(ANGELO_OT_pixel_art_export.bl_idname, icon="EXPORT")


def _export_menu(self, context):
    self.layout.operator(ANGELO_OT_pixel_art_export.bl_idname)


class ANGELO_TL_pixel_pencil(bpy.types.WorkSpaceTool):
    bl_space_type, bl_context_mode = "VIEW_3D", "PAINT_TEXTURE"
    bl_idname = "angelo.pixel_pencil"
    bl_label = n_("Pixel Pencil")
    bl_description = n_("Paint or erase whole texels with the palette's color; Ctrl-click takes a texel's color")
    bl_icon, bl_cursor, bl_widget = "brush.draw", "PAINT_CROSS", None
    # Claim every press ahead of Image Paint's brush bindings. The operator handles Ctrl itself.
    bl_keymap = (("angelo.pixel_paint", {"type": "LEFTMOUSE", "value": "PRESS", "any": True}, None),
                 ("angelo.pixel_hover", {"type": "MOUSEMOVE", "value": "ANY", "any": True}, None))   # The outline.
    draw_settings = staticmethod(_draw_tool)


class ANGELO_TL_pixel_pencil_image(ANGELO_TL_pixel_pencil):
    bl_space_type, bl_context_mode = "IMAGE_EDITOR", "PAINT"
    bl_idname = "angelo.pixel_pencil_image"


CLASSES = (ANGELO_OT_pixel_art, ANGELO_OT_pixel_paint, ANGELO_OT_pixel_art_check, ANGELO_OT_pixel_art_export)
TOOLS = (ANGELO_TL_pixel_pencil, ANGELO_TL_pixel_pencil_image)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.angelo_pixel_art_receipt = bpy.props.StringProperty(options={"SKIP_SAVE", "HIDDEN"})
    pixel_art_history.register()
    pixel_art_cursor.register()
    for tool in TOOLS:
        bpy.utils.register_tool(tool, separator=True)
    pp.register()
    bpy.types.TOPBAR_MT_file_export.append(_export_menu)
    chat_destinations.register(chat_destinations.Feature("pixel_art", TITLE, WHY, glyph="pixel_art", order=48, section=n_("Model"), operator=ANGELO_OT_pixel_art.bl_idname, owner="pixel_art_ui", opens="card"))


def unregister():
    from . import chat_destinations
    chat_destinations.unregister("pixel_art")
    bpy.types.TOPBAR_MT_file_export.remove(_export_menu)
    pp.unregister()
    for tool in reversed(TOOLS):
        bpy.utils.unregister_tool(tool)
    pixel_art_cursor.unregister()
    pixel_art_history.unregister()
    del bpy.types.WindowManager.angelo_pixel_art_receipt
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
