# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Custom Shelves, dynamic Radial Pie Menu, and Workflow Migrator Coach UI & operators."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    custom_shelves_store as store,
    shelves_migrator_card as card_mod,
    workspace_focus as wf,
)
from .shelves_migrator_spec import (
    WORKFLOW_MIGRATOR_ENTRIES,
    add_shelf_item,
    create_shelf,
    default_shelves_config,
    delete_shelf,
    is_safe_shelf_operator,
    remove_shelf_item,
    rename_shelf,
    reorder_shelf_item,
    set_pie_slot,
)
from .ui_text import iface_, n_, rpt_

TITLE = n_("Custom Shelves & Guide")
WHY = n_("Pin favorite tools onto custom shelves and a radial pie menu, plus the Workflow Migrator guide")
GLYPH = "shelves_migrator"

_MSG_RAN = n_("Ran shelf tool: {tool}.")
_MSG_CANCELLED = n_("Shelf tool unavailable in current context: {tool}.")
_MSG_RESET = n_("Restored default starter shelves and radial pie menu.")
_MSG_REFUSED = n_("Refused non-allowlisted shelf operator: {op}.")
_MSG_SWITCHED = n_("Switched active shelf to {name}.")
_MSG_CREATED_SHELF = n_("Created custom shelf '{name}'.")
_MSG_RENAMED_SHELF = n_("Renamed shelf '{old}' to '{name}'.")
_MSG_RENAME_EMPTY = n_("Enter a new shelf name first.")
_MSG_DELETED_SHELF = n_("Deleted shelf '{name}'.")
_MSG_ADDED_SHELF = n_("Added '{label}' to shelf '{shelf}'.")
_MSG_PINNED_PIE = n_("Pinned '{label}' to custom pie slot {slot}.")
_MSG_MOVED_ITEM = n_("Reordered item on shelf '{shelf}'.")
_MSG_REMOVED_ITEM = n_("Removed '{label}' from shelf '{shelf}'.")
_MSG_SHELF_EMPTY = n_("Active shelf has no items to remove.")
_MSG_PROP_ON = n_("Enabled Proportional Editing falloff.")
_MSG_PROP_OFF = n_("Disabled Proportional Editing falloff.")
_MSG_FOCUS_SET = n_("Switched Workspace Focus to {focus} (all tools remain searchable).")
_MSG_FOCUS_STARTER = n_("Loaded {focus} starter shelf and 8-slot radial pie.")
_DEFAULT_SHELF_PREFIX = n_("Custom Shelf")

_PIE_KEYMAPS = []


def _tool_label_for(op_id):
    for cand_op, lbl in card_mod.ADD_TOOL_CHOICES:
        if cand_op == op_id:
            return iface_(lbl)
    cfg = default_shelves_config()
    for items in list(cfg["shelves"].values()) + [cfg["pie"]]:
        for it in items:
            if it.get("operator") == op_id and it.get("label"):
                return iface_(it["label"])
    for entry in WORKFLOW_MIGRATOR_ENTRIES:
        if entry.get("operator") == op_id and entry.get("concept"):
            return iface_(entry["concept"])
    return str(op_id or "").split(".", 1)[-1].replace("_", " ").title()


def _next_shelf_name(cfg, prefix=None):
    prefix = iface_(_DEFAULT_SHELF_PREFIX) if prefix is None else prefix
    existing = set(cfg.get("shelves", ()))
    idx = 1
    while f"{prefix} {idx}" in existing:
        idx += 1
    return f"{prefix} {idx}"


class ANGELO_MT_custom_pie(bpy.types.Menu):
    """Dynamic user-editable radial pie menu populated from custom_shelves.json"""

    bl_idname = "ANGELO_MT_custom_pie"
    bl_label = "Angelo Custom Pie"
    bl_description = "Open the user-customizable 8-slot radial pie menu"

    def draw(self, _context):
        pie = self.layout.menu_pie()
        cfg = store.load_shelves()
        for item in cfg.get("pie", ())[:8]:
            op_id = item.get("operator", "")
            if not is_safe_shelf_operator(op_id):
                continue
            raw_lbl = item.get("label")
            pie_lbl = iface_(raw_lbl) if raw_lbl else _tool_label_for(op_id)
            op = pie.operator("angelo.shelf_run_item", text=pie_lbl, translate=False)
            op.operator_idname = op_id


class ANGELO_OT_shelf_run_item(bpy.types.Operator):
    """Run an allowlisted tool button from a Custom Shelf or Radial Pie Menu"""

    bl_idname = "angelo.shelf_run_item"
    bl_label = "Run Custom Shelf Item"
    bl_description = "Execute a verified non-destructive tool pinned to a custom shelf or pie slot"
    bl_options = {"REGISTER"}

    operator_idname: bpy.props.StringProperty(name="Operator", default="")

    def execute(self, _context):
        op_id = self.operator_idname.strip()
        if not is_safe_shelf_operator(op_id):
            self.report({"ERROR"}, rpt_(_MSG_REFUSED).format(op=op_id))
            return {"CANCELLED"}
        try:
            ok, detail = store.run_safe_shelf_operator(op_id)
        except (ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if not ok:
            self.report({"WARNING"}, detail or rpt_(_MSG_CANCELLED).format(tool=_tool_label_for(op_id)))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_RAN).format(tool=_tool_label_for(op_id)))
        return {"FINISHED"}


class ANGELO_OT_custom_pie_open(bpy.types.Operator):
    """Open the user's custom Radial Pie Menu"""

    bl_idname = "angelo.custom_pie_open"
    bl_label = "Open Custom Pie Menu"
    bl_description = "Display the customizable 8-slot Angelo radial pie menu"
    bl_options = {"REGISTER"}

    def execute(self, _context):
        bpy.ops.wm.call_menu_pie(name="ANGELO_MT_custom_pie")
        return {"FINISHED"}


class ANGELO_OT_toggle_proportional_edit(bpy.types.Operator):
    """Toggle Proportional Editing (soft selection falloff) in the active scene"""

    bl_idname = "angelo.toggle_proportional_edit"
    bl_label = "Toggle Proportional Editing"
    bl_description = "Toggle proportional editing falloff for soft selection edits in the active scene"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ts = context.scene.tool_settings
        is_obj = context.mode == "OBJECT"
        has_obj_prop = hasattr(ts, "use_proportional_edit_objects")
        if is_obj and has_obj_prop:
            new_state = not bool(ts.use_proportional_edit_objects)
        else:
            new_state = not bool(ts.use_proportional_edit)
        ts.use_proportional_edit = new_state
        if has_obj_prop:
            ts.use_proportional_edit_objects = new_state
        self.report({"INFO"}, rpt_(_MSG_PROP_ON if new_state else _MSG_PROP_OFF))
        return {"FINISHED"}


class _ShelvesSource:
    """Adapter binding ``ShelvesMigratorCard`` to ``custom_shelves.json`` and safe operators."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def clipboard(self):
        wm = getattr(bpy.context, "window_manager", None)
        return getattr(wm, "clipboard", "") if wm is not None else ""

    def snapshot(self):
        cfg = store.load_shelves()
        active = cfg["active_shelf"]
        items = tuple((it["label"], it["operator"]) for it in cfg["shelves"].get(active, ()))
        pie_items = tuple((it["label"], it["operator"]) for it in cfg.get("pie", ())[:8])
        return card_mod.Snapshot(
            active_shelf=active,
            shelf_names=tuple(cfg["shelves"].keys()),
            items=items,
            pie_count=len(pie_items),
            pie_items=pie_items,
            keep_clear=card_keep_clear.NOTHING,
            focus_profile=wf.active_profile_id(),
        )

    def apply(self, action, value, _host=None):
        if action == "set_focus":
            st = wf.set_active_profile(str(value or wf.DEFAULT_PROFILE_ID))
            prof = wf.get_profile(st["primary"])
            return True, "success", iface_(_MSG_FOCUS_SET).format(focus=iface_(prof.short_label)), ""
        if action == "load_focus_starter":
            pid = str(value or wf.active_profile_id())
            prof = wf.get_profile(pid)
            merged = wf.merge_starter_shelves_config(store.load_shelves(), prof.id)
            store.save_shelves(merged)
            return True, "success", iface_(_MSG_FOCUS_STARTER).format(focus=iface_(prof.short_label)), ""
        if action == "select_shelf":
            cfg = store.load_shelves()
            if value in cfg["shelves"]:
                cfg["active_shelf"] = value
                store.save_shelves(cfg)
                return True, "success", iface_(_MSG_SWITCHED).format(name=iface_(value)), ""
            return False, "error", str(value), ""
        if action == "create_shelf":
            cfg = store.load_shelves()
            sname = str(value).strip() if value else _next_shelf_name(cfg)
            try:
                cfg = create_shelf(cfg, sname)
            except ValueError as exc:
                return False, "error", str(exc), ""
            store.save_shelves(cfg)
            return True, "success", iface_(_MSG_CREATED_SHELF).format(name=cfg["active_shelf"]), ""
        if action == "rename_shelf":
            new_name = str(value or "").strip()
            if not new_name:
                return False, "error", iface_(_MSG_RENAME_EMPTY), ""
            cfg = store.load_shelves()
            old_name = cfg["active_shelf"]
            try:
                cfg = rename_shelf(cfg, old_name, new_name)
            except (KeyError, ValueError) as exc:
                return False, "error", str(exc.args[0] if exc.args else exc), ""
            store.save_shelves(cfg)
            return True, "success", iface_(_MSG_RENAMED_SHELF).format(old=iface_(old_name), name=cfg["active_shelf"]), ""
        if action == "delete_shelf":
            cfg = store.load_shelves()
            target = str(value or cfg["active_shelf"])
            try:
                cfg = delete_shelf(cfg, target)
            except (KeyError, ValueError) as exc:
                return False, "error", str(exc.args[0] if exc.args else exc), ""
            store.save_shelves(cfg)
            return True, "success", iface_(_MSG_DELETED_SHELF).format(name=iface_(target)), ""
        if action == "add_shelf_tool":
            if not is_safe_shelf_operator(value):
                return False, "error", iface_(_MSG_REFUSED).format(op=value), ""
            cfg = store.load_shelves()
            shelf = cfg["active_shelf"]
            label = _tool_label_for(value)
            try:
                cfg = add_shelf_item(cfg, shelf, label, value)
            except ValueError as exc:
                return False, "error", str(exc), ""
            store.save_shelves(cfg)
            return True, "success", iface_(_MSG_ADDED_SHELF).format(label=label, shelf=shelf), ""
        if action == "pin_pie_tool":
            if isinstance(value, dict):
                op_id = str(value.get("operator") or "").strip()
                slot = int(value.get("slot", 0))
            elif isinstance(value, (tuple, list)) and len(value) >= 2:
                op_id = str(value[0] or "").strip()
                slot = int(value[1])
            else:
                op_id = str(value or "").strip()
                raw_slot = getattr(self.card, "pie_slot", "1") if self.card is not None else "1"
                slot = max(0, min(7, int(raw_slot) - 1))
            if not is_safe_shelf_operator(op_id):
                return False, "error", iface_(_MSG_REFUSED).format(op=op_id), ""
            cfg = store.load_shelves()
            label = _tool_label_for(op_id)
            try:
                cfg = set_pie_slot(cfg, slot, label, op_id)
            except (ValueError, IndexError) as exc:
                return False, "error", str(exc), ""
            store.save_shelves(cfg)
            return True, "success", iface_(_MSG_PINNED_PIE).format(label=label, slot=slot + 1), ""
        if action in ("move_item_up", "move_item_down"):
            cfg = store.load_shelves()
            shelf = cfg["active_shelf"]
            delta = -1 if action == "move_item_up" else 1
            idx = 0 if value is None else int(value)
            try:
                cfg = reorder_shelf_item(cfg, shelf, idx, delta)
            except (ValueError, IndexError) as exc:
                return False, "error", str(exc), ""
            store.save_shelves(cfg)
            return True, "success", iface_(_MSG_MOVED_ITEM).format(shelf=shelf), ""
        if action in ("remove_selected_item", "remove_last_item"):
            cfg = store.load_shelves()
            shelf = cfg["active_shelf"]
            items = cfg["shelves"].get(shelf, [])
            if not items:
                return False, "error", iface_(_MSG_SHELF_EMPTY), ""
            if action == "remove_selected_item" or value is not None:
                idx = max(0, min(len(items) - 1, int(value or 0)))
            else:
                idx = len(items) - 1
            removed_lbl = iface_(items[idx]["label"])
            cfg = remove_shelf_item(cfg, shelf, idx)
            store.save_shelves(cfg)
            return True, "success", iface_(_MSG_REMOVED_ITEM).format(label=removed_lbl, shelf=iface_(shelf)), ""
        if action == "reset_shelves":
            store.reset_shelves()
            return True, "success", iface_(_MSG_RESET), ""
        if action == "open_pie":
            bpy.ops.wm.call_menu_pie(name="ANGELO_MT_custom_pie")
            return True, "success", "", ""
        if action == "run_item":
            if not is_safe_shelf_operator(value):
                return False, "error", iface_(_MSG_REFUSED).format(op=value), ""
            tool_lbl = _tool_label_for(value)
            try:
                ok, detail = store.run_safe_shelf_operator(value)
            except (ValueError, RuntimeError) as exc:
                return False, "error", str(exc), ""
            if not ok:
                return False, "error", detail or iface_(_MSG_CANCELLED).format(tool=tool_lbl), ""
            return True, "success", iface_(_MSG_RAN).format(tool=tool_lbl), ""
        return False, "error", str(action), ""


class ANGELO_OT_shelves_migrator_card(bpy.types.Operator):
    """Open the Angelo Custom Shelves & Workflow Migrator Coach corner card"""

    bl_idname = "angelo.shelves_migrator_card"
    bl_label = "Custom Shelves & Guide"
    bl_description = "Open the Custom Shelves, Radial Pie Editor, and Workflow Migrator Coach card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _ShelvesSource(scope)
        card = card_mod.ShelvesMigratorCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (
    ANGELO_MT_custom_pie,
    ANGELO_OT_shelf_run_item,
    ANGELO_OT_custom_pie_open,
    ANGELO_OT_toggle_proportional_edit,
    ANGELO_OT_shelves_migrator_card,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "shelves_migrator", TITLE, WHY, glyph=GLYPH, order=64,
        operator="angelo.shelves_migrator_card", owner="shelves_migrator_ui", opens="card",
        keywords=("shelf", "shelves", "pie", "radial", "shortcut", "maya", "zbrush", "3ds max", "cinema 4d", "migrator", "coach"),  # i18n: search keywords
    ))
    wm = getattr(bpy.context, "window_manager", None)
    kc = wm.keyconfigs.addon if (wm is not None and getattr(wm, "keyconfigs", None) is not None) else None
    if kc is not None:
        km = kc.keymaps.new(name="3D View Generic", space_type="VIEW_3D")
        kmi = km.keymap_items.new("wm.call_menu_pie", "A", "PRESS", shift=True, alt=True)
        kmi.properties.name = "ANGELO_MT_custom_pie"
        _PIE_KEYMAPS.append((km, kmi))


def unregister():
    for km, kmi in _PIE_KEYMAPS:
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _PIE_KEYMAPS.clear()
    chat_destinations.unregister("shelves_migrator")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
