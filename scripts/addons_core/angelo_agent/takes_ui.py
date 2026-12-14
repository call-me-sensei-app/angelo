# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Takes & Render Overrides Blender operators, card source, and chat + menu registration.

Reachable from ``+ -> Render -> Takes & Overrides`` and F3 search via ``angelo.takes_card``.
"""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    takes_card as card_mod,
    takes_engine as eng,
)
from .takes_spec import (
    CLAY_MATERIAL_TOKEN,
    COLOR_PRESETS,
    RENDER_ENGINES,
    RULE_PRESET_SPECS,
    TAKE_ACTIONS,
    plan_batch_render,
)
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Takes & Overrides")
WHY = n_("Switch non-destructive scene takes (camera, lighting, visibility, clay override) and batch render")
GLYPH = "takes"

_MSG_CAPTURED = n_("Captured take '{name}'.")
_MSG_UPDATED = n_("Updated active take '{name}' from current scene.")
_MSG_RENAMED = n_("Renamed take '{old}' to '{name}'.")
_MSG_RENAME_EMPTY = n_("Enter a new take name first.")
_MSG_CLAY = n_("Created clay take '{name}' and activated it.")
_MSG_RULE = n_("Created rule take '{name}' and activated it.")
_MSG_RULE_NONE = n_("Choose a rule override preset first.")
_MSG_ACTIVATED = n_("Activated take '{name}'.")
_MSG_RESTORED = n_("Restored Base scene.")
_MSG_DELETED = n_("Deleted take '{name}'.")
_MSG_MARKED = n_("Updated batch mark on '{name}'.")
_MSG_BATCH_NONE = n_("No marked takes to render.")
_MSG_LINKED = n_("Cannot edit takes on a linked scene.")
_MSG_NO_ACTIVE = n_("Activate a take before updating it.")

_TAG_CLAY = n_("Clay")
_TAG_CYCLES = n_("Cycles")
_TAG_EEVEE = n_("EEVEE")
_TAG_WORKBENCH = n_("Workbench")


def _engine_tag(engine_name):
    eng_id = str(engine_name or "").upper()
    if eng_id == "CYCLES":
        return iface_(_TAG_CYCLES)
    if eng_id in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        return iface_(_TAG_EEVEE)
    if eng_id == "BLENDER_WORKBENCH":
        return iface_(_TAG_WORKBENCH)
    return str(engine_name or "").replace("_", " ").strip().title()


def _take_summary(take):
    parts = []
    if take.get("camera"):
        parts.append(take["camera"])
    if take.get("override_material") == CLAY_MATERIAL_TOKEN:
        parts.append(iface_(_TAG_CLAY))
    elif take.get("override_material"):
        parts.append(take["override_material"])
    if take.get("render_engine") and take["render_engine"] != "KEEP":
        parts.append(_engine_tag(take["render_engine"]))
    if take.get("frame_start") is not None or take.get("frame_end") is not None:
        parts.append(f"{take.get('frame_start', '')}-{take.get('frame_end', '')}")
    return ", ".join(parts[:2])


def _next_take_name(scene, prefix="Take"):
    store = eng.load_store(scene)
    existing = set(store["takes"])
    idx = len(existing) + 1
    while f"{prefix}_{idx:02d}" in existing:
        idx += 1
    return f"{prefix}_{idx:02d}"


class _TakesSource:
    """Undo-safe adapter binding ``TakesCard`` to live Blender scene takes via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def clipboard(self):
        wm = getattr(bpy.context, "window_manager", None)
        return getattr(wm, "clipboard", "") if wm is not None else ""

    def _scene(self, host=None):
        _window, scene, _layer = card_scene.scene_and_layer(self.card, self.scope, host)
        return scene

    def snapshot(self):
        scene = self._scene()
        if scene is None:
            return card_mod.Snapshot()
        store = eng.load_store(scene)
        active = store.get("active_take") or ""
        items = tuple(
            card_mod.TakeItem(
                name=name,
                marked=bool(store["takes"][name].get("marked", True)),
                active=(name == active),
                summary=_take_summary(store["takes"][name]),
            )
            for name in store["order"]
        )
        tracked = [scene.camera] if scene.camera is not None else []
        return card_mod.Snapshot(
            active_take=active,
            takes=items,
            camera_name=scene.camera.name if scene.camera is not None else "",
            render_engine=str(scene.render.engine),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
        )

    def _guard_local(self, host=None):
        scene = self._scene(host)
        if scene is None:
            return None, iface_(card_scene.SCENE_GONE)
        if getattr(scene, "library", None) is not None:
            return None, iface_(_MSG_LINKED)
        return scene, ""

    def apply(self, action, value, options, host=None):
        opts = options or {}
        eng_choice = opts.get("engine_choice", "KEEP")
        color_preset = opts.get("color_preset", "KEEP")
        custom_name = str(opts.get("take_name") or "").strip()
        if action == "capture_take":
            ok, msg = self.capture_take(
                engine_choice=eng_choice, color_preset=color_preset, take_name=custom_name, host=host,
            )
        elif action == "update_active_take":
            ok, msg = self.update_active_take(engine_choice=eng_choice, color_preset=color_preset, host=host)
        elif action == "rename_take":
            ok, msg = self.rename_active_take(custom_name, host=host)
        elif action == "add_clay_take":
            ok, msg = self.add_clay_take(
                engine_choice=eng_choice, color_preset=color_preset, take_name=custom_name, host=host,
            )
        elif action == "add_rule_take":
            rule_preset = value or opts.get("rule_preset", "NONE")
            ok, msg = self.add_rule_take(
                rule_preset, engine_choice=eng_choice, color_preset=color_preset, take_name=custom_name, host=host,
            )
        elif action == "restore_base":
            ok, msg = self.restore_base(host=host)
        elif action == "batch_render":
            ok, msg = self.batch_render(host=host)
        elif action == "activate_take":
            ok, msg = self.activate_take(value, host=host)
        elif action == "toggle_mark":
            ok, msg = self.toggle_mark(value, host=host)
        elif action == "delete_take":
            ok, msg = self.delete_take(value, host=host)
        else:
            return False, "error", str(action), ""
        return ok, ("success" if ok else "error"), msg, ""

    def capture_take(self, engine_choice="KEEP", color_preset="KEEP", take_name="", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        name = take_name.strip() or _next_take_name(scene, "Take")
        try:
            res = eng.capture_current_as_take(scene, name, marked=True)
        except ValueError as exc:
            return False, str(exc)
        overrides = {}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        if overrides:
            eng.create_or_update_take(scene, res["take"]["name"], overrides=overrides)
        bpy.ops.ed.undo_push(message=f"Capture Take {res['take']['name']}")  # i18n: Blender undo step label
        return True, iface_(_MSG_CAPTURED).format(name=res["take"]["name"])

    def rename_active_take(self, new_name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        store = eng.load_store(scene)
        active = store.get("active_take") or ""
        if not active or active not in store["takes"]:
            return False, iface_(_MSG_NO_ACTIVE)
        if not str(new_name or "").strip():
            return False, iface_(_MSG_RENAME_EMPTY)
        try:
            res = eng.rename_take(scene, active, new_name)
        except (KeyError, ValueError) as exc:
            return False, str(exc.args[0] if exc.args else exc)
        bpy.ops.ed.undo_push(message=f"Rename Take {active}")  # i18n: Blender undo step label
        return True, iface_(_MSG_RENAMED).format(old=active, name=res["name"])

    def update_active_take(self, engine_choice="KEEP", color_preset="KEEP", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        store = eng.load_store(scene)
        active = store.get("active_take") or ""
        if not active or active not in store["takes"]:
            return False, iface_(_MSG_NO_ACTIVE)
        marked = bool(store["takes"][active].get("marked", True))
        eng.capture_current_as_take(scene, active, marked=marked)
        overrides = {}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        if overrides:
            eng.create_or_update_take(scene, active, overrides=overrides, activate=True)
        bpy.ops.ed.undo_push(message=f"Update Take {active}")  # i18n: Blender undo step label
        return True, iface_(_MSG_UPDATED).format(name=active)

    def add_clay_take(self, engine_choice="KEEP", color_preset="KEEP", take_name="", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        name = take_name.strip() or _next_take_name(scene, "Clay")
        overrides = {"override_material": CLAY_MATERIAL_TOKEN}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        try:
            res = eng.create_or_update_take(scene, name, overrides=overrides, marked=True, activate=True)
        except ValueError as exc:
            return False, str(exc)
        final_name = res.get("active_take") or name
        bpy.ops.ed.undo_push(message=f"Add Clay Take {final_name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_CLAY).format(name=final_name)

    def add_rule_take(self, rule_preset, engine_choice="KEEP", color_preset="KEEP", take_name="", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        rules = RULE_PRESET_SPECS.get(str(rule_preset or "").upper())
        if not rules:
            return False, iface_(_MSG_RULE_NONE)
        name = take_name.strip() or _next_take_name(scene, "Rule")
        overrides = {"override_rules": [dict(r) for r in rules]}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        try:
            res = eng.create_or_update_take(scene, name, overrides=overrides, marked=True, activate=True)
        except ValueError as exc:
            return False, str(exc)
        final_name = res.get("active_take") or name
        bpy.ops.ed.undo_push(message=f"Add Rule Take {final_name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_RULE).format(name=final_name)

    def activate_take(self, name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        try:
            eng.apply_take(scene, name)
        except KeyError as exc:
            return False, str(exc)
        bpy.ops.ed.undo_push(message=f"Activate Take {name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_ACTIVATED).format(name=name)

    def restore_base(self, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        eng.restore_base_state(scene)
        bpy.ops.ed.undo_push(message="Restore Base Take")  # i18n: Blender undo step label
        return True, iface_(_MSG_RESTORED)

    def toggle_mark(self, name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        store = eng.load_store(scene)
        if name not in store["takes"]:
            return False, str(name)
        cur = bool(store["takes"][name].get("marked", True))
        eng.set_take_marked(scene, name, not cur)
        bpy.ops.ed.undo_push(message=f"Mark Take {name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_MARKED).format(name=name)

    def delete_take(self, name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        try:
            eng.delete_take(scene, name)
        except KeyError as exc:
            return False, str(exc)
        bpy.ops.ed.undo_push(message=f"Delete Take {name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_DELETED).format(name=name)

    def batch_render(self, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        plan = plan_batch_render(eng.load_store(scene))
        if not plan:
            return False, iface_(_MSG_BATCH_NONE)
        try:
            res = eng.batch_render_marked(scene, animation=False, dry_run=False)
        except (ValueError, OSError) as exc:
            return False, str(exc)
        return True, plural_(
            len(res["rendered"]),
            "Batch rendered {count} marked take to {folder}.",
            "Batch rendered {count} marked takes to {folder}.",
            folder=res.get("output_dir", ""),
        )


class ANGELO_OT_take_manage(bpy.types.Operator):
    """Create, activate, mark, delete, or restore a non-destructive scene take"""

    bl_idname = "angelo.take_manage"
    bl_label = "Manage Scene Take"
    bl_description = "Create, activate, mark, delete, or restore a non-destructive scene take"
    bl_options = {"REGISTER", "UNDO"}

    action: bpy.props.EnumProperty(
        name="Action",
        items=[(a, a.replace("_", " ").title(), "") for a in TAKE_ACTIONS],
        default="CAPTURE_CURRENT",
    )
    take_name: bpy.props.StringProperty(name="Take Name", default="")
    render_engine: bpy.props.EnumProperty(
        name="Render Engine",
        items=[(e, e.replace("_", " ").title(), "") for e in RENDER_ENGINES],
        default="KEEP",
    )
    color_preset: bpy.props.EnumProperty(
        name="Color Preset",
        items=[(c, c.replace("_", " ").title(), "") for c in COLOR_PRESETS],
        default="KEEP",
    )
    override_material: bpy.props.StringProperty(name="Override Material", default="")
    marked: bpy.props.BoolProperty(name="Marked for Batch Render", default=True)
    activate: bpy.props.BoolProperty(name="Activate Immediately", default=False)

    def execute(self, context):
        scene = context.scene
        if getattr(scene, "library", None) is not None:
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        name = self.take_name.strip() or _next_take_name(scene, "Take")
        try:
            if self.action == "RESTORE_BASE":
                eng.restore_base_state(scene)
                self.report({"INFO"}, rpt_(_MSG_RESTORED))
            elif self.action == "CAPTURE_CURRENT":
                eng.capture_current_as_take(scene, name, marked=self.marked)
                if self.activate:
                    eng.apply_take(scene, name)
                self.report({"INFO"}, rpt_(_MSG_CAPTURED).format(name=name))
            elif self.action in ("CREATE", "UPDATE"):
                ov = {}
                if self.render_engine != "KEEP":
                    ov["render_engine"] = self.render_engine
                if self.color_preset != "KEEP":
                    ov["color_preset"] = self.color_preset
                if self.override_material.strip():
                    ov["override_material"] = self.override_material.strip()
                eng.create_or_update_take(scene, name, overrides=ov, marked=self.marked, activate=self.activate)
                self.report({"INFO"}, rpt_(_MSG_CAPTURED).format(name=name))
            elif self.action == "ACTIVATE":
                eng.apply_take(scene, name)
                self.report({"INFO"}, rpt_(_MSG_ACTIVATED).format(name=name))
            elif self.action == "DELETE":
                eng.delete_take(scene, name)
                self.report({"INFO"}, rpt_(_MSG_DELETED).format(name=name))
            elif self.action == "MARK":
                eng.set_take_marked(scene, name, self.marked)
                self.report({"INFO"}, rpt_(_MSG_MARKED).format(name=name))
        except (KeyError, ValueError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_take_batch_render(bpy.types.Operator):
    """Batch render all marked scene takes sequentially and restore the active take"""

    bl_idname = "angelo.take_batch_render"
    bl_label = "Batch Render Marked Takes"
    bl_description = "Batch render all marked scene takes sequentially into a confined folder and restore the active take"
    bl_options = {"REGISTER"}

    output_dir: bpy.props.StringProperty(name="Output Folder", default="", subtype="DIR_PATH")
    animation: bpy.props.BoolProperty(name="Render Animation", default=False)
    dry_run: bpy.props.BoolProperty(name="Dry Run Plan Only", default=False)

    def execute(self, context):
        scene = context.scene
        try:
            res = eng.batch_render_marked(
                scene, output_dir=self.output_dir.strip(), animation=self.animation, dry_run=self.dry_run,
            )
        except (ValueError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        count = len(res["plan"]) if self.dry_run else len(res["rendered"])
        if res.get("cancelled"):
            self.report({"WARNING"}, rpt_("Batch render stopped before finishing '{take}' ({count} rendered)",
                                          take=res.get("cancelled_take") or "", count=count))
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, rpt_(_MSG_BATCH_NONE))
            return {"CANCELLED"}
        self.report({"INFO"}, plural_(
            count,
            "Batch rendered {count} marked take to {folder}.",
            "Batch rendered {count} marked takes to {folder}.",
            folder=res.get("output_dir", ""),
        ))
        return {"FINISHED"}


class ANGELO_OT_takes_card(bpy.types.Operator):
    """Open the Angelo Takes & Overrides card"""

    bl_idname = "angelo.takes_card"
    bl_label = "Takes & Overrides"
    bl_description = "Open the Takes & Render Overrides corner card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _TakesSource(scope)
        card = card_mod.TakesCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_take_manage, ANGELO_OT_take_batch_render, ANGELO_OT_takes_card)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "takes", TITLE, WHY, glyph=GLYPH, order=60,
        operator="angelo.takes_card", owner="takes_ui", opens="card",
        keywords=("takes", "overrides", "render layers", "variations", "clay", "batch render"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("takes")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
