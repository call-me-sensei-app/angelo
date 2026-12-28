# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Custom Shelves / Pie Menu Editor & Workflow Migrator Coach corner card (``card_host``).

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, ui_kit_field as field, workspace_focus as wf
from .shelves_migrator_spec import is_safe_shelf_operator, search_migrator_entries
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "shelves_migrator"
WIDTH = 440
SHELF_PAGE_SIZE = 6
MIGRATOR_PAGE_SIZE = 3

TITLE = n_("Custom Shelves & Workflow Guide")
FOCUS_LABEL = n_("Workspace Focus (Prioritizes UI)")
LOAD_FOCUS_STARTER_BTN = n_("Load Focus Starter Shelf & Pie")
SHELF_LABEL = n_("Active Shelf")
CHIP_ITEMS = n_("{count} Tools")
CHIP_PIE = n_("{count} Pie Slots (Shift+Alt+A)")
OPEN_PIE_BTN = n_("Open Custom Pie")
NEW_SHELF_BTN = n_("+ New Shelf")
RESET_SHELVES_BTN = n_("Reset Starter Shelves")
CONFIRM_RESET_BTN = n_("Confirm Reset?")
CANCEL_BTN = n_("Cancel")
EDIT_SECTION = n_("Customize Shelf & Pie")
RENAME_SHELF_PLACEHOLDER = n_("New name for active shelf…")
RENAME_SHELF_BTN = n_("Rename Shelf")
DELETE_SHELF_BTN = n_("Delete Shelf")
CONFIRM_DELETE_SHELF_BTN = n_("Delete '{name}'?")
TOOL_PICKER_LABEL = n_("Tool to Pin")
PIE_SLOT_LABEL = n_("Pie Slot (1-8)")
PIE_SLOT_PINNED_FMT = n_("{slot} — {tool}")
ADD_SHELF_BTN = n_("Add to Shelf")
PIN_PIE_BTN = n_("Pin to Pie")
REORDER_ITEM_LABEL = n_("Selected Item ({pos}/{total}): {label}")
ITEM_PREV_BTN = n_("Prev Item")
ITEM_NEXT_BTN = n_("Next Item")
MOVE_UP_BTN = n_("Move Up")
MOVE_DOWN_BTN = n_("Move Down")
REMOVE_SELECTED_BTN = n_("Remove Selected")
MIGRATOR_SECTION = n_("Workflow Migrator Coach")
SEARCH_PLACEHOLDER = n_("Search: bevel, extrude, pivot, mirror, drape, puppet…")
CATEGORY_LABEL = n_("Workflow Discipline")
FILTER_LABEL = n_("Quick Keyword Filter")
RUN_GUIDE_BTN = n_("Run Tool")
NO_MATCH_HINT = n_("No workflow guide entries match the active filter.")
PAGE_PREV_BTN = n_("Prev")
PAGE_NEXT_BTN = n_("Next")
PAGE_STATUS = n_("Page {page} / {pages}")
DONE = n_("Done")

PIE_SLOT_CHOICES = (
    ("1", n_("Slot 1 (West)")), ("2", n_("Slot 2 (East)")),
    ("3", n_("Slot 3 (South)")), ("4", n_("Slot 4 (North)")),
    ("5", n_("Slot 5 (NW)")), ("6", n_("Slot 6 (NE)")),
    ("7", n_("Slot 7 (SW)")), ("8", n_("Slot 8 (SE)")),
)
MIGRATOR_FILTER_CHIPS = (
    ("", n_("All")), ("vfx", n_("VFX")), ("retopo", n_("Retopo")), ("uv", n_("UV")),
    ("light", n_("Light")), ("snap", n_("Snap")), ("takes", n_("Takes")), ("rig", n_("Rig")),
)
CATEGORY_CHOICES = (
    ("ALL", n_("All Disciplines")), ("BOX_SUBD_MODELING", n_("Box & SubD Modeling")),
    ("CAD_ARCHITECTURAL", n_("CAD & Architectural")), ("CHARACTER_RIGGING", n_("Character & Rigging")),
    ("LOOKDEV_RENDER", n_("Lookdev & Render")), ("ANIMATION_LAYOUT", n_("Animation & Layout")),
)

ADD_TOOL_CHOICES = (
    ("angelo.garment_studio_card", n_("Garment Studio")), ("angelo.garment_draw_panel", n_("Draw Garment Panel")),
    ("angelo.garment_sew_drape", n_("Sew & Drape Garment")), ("angelo.garment_sketch_folds", n_("Sketch Cloth Folds")),
    ("angelo.wrinkle_tension_maps", n_("Dynamic Wrinkle Maps")), ("angelo.cloth_refit_card", n_("Clothing Refit")),
    ("angelo.char_precision_card", n_("Character Precision")), ("angelo.char_conform_card", n_("Character Conform")),
    ("angelo.rig_transfer_card", n_("Transfer Rig & Skinning")), ("angelo.rig_transfer_joints_modal", n_("Adjust Transfer Joints")),
    ("angelo.char_conform_pin_modal", n_("Pin Conform Landmarks")), ("angelo.retopo_surface_draw", n_("Manual Retopo")),
    ("angelo.mesh_set_flow", n_("Set Flow")), ("angelo.mesh_smart_extrude", n_("Smart Extrude")),
    ("angelo.volume_array_card", n_("Volume, Array & Metric UV")), ("angelo.volume_sdf_build", n_("Volume Builder SDF")),
    ("angelo.parametric_array_build", n_("Parametric Array")), ("angelo.uv_real_world_scale", n_("Real-World UV")),
    ("angelo.snap_25d", n_("2.5D Surface Snap")), ("angelo.takes_card", n_("Takes & Overrides")),
    ("angelo.light_mixer_card", n_("Light Mixer & Camera / VFX")), ("angelo.animator_pack_card", n_("Animator Pack & MoCap")),
    ("angelo.v30_pipeline_card", n_("Pipeline, USD & VFX Color")), ("angelo.v30_fluids_card", n_("Fluids & VDB Cache")),
    ("angelo.fracture_damage_card", n_("Fracture & Edge Damage")), ("angelo.openpbr_card", n_("OpenPBR & MaterialX")),
    ("angelo.puppet_pose_modal", n_("Puppet Body Pose")), ("angelo.tactile_hand_feel", n_("Tactile Hand Feel")),
    ("angelo.stylized_hair_card", n_("Stylized Hair")), ("angelo.mirror_across", n_("Mirror Across")),
    ("object.transform_apply", n_("Apply All Transforms")), ("mesh.bevel", n_("Bevel Edges")),
)

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW = "done", "preview"  # i18n: ui_kit_status chip kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    active_shelf: str = ""  # i18n: user-defined shelf name from custom_shelves.json
    shelf_names: tuple = ()
    items: tuple = ()  # tuple of (label, operator)
    pie_count: int = 8
    pie_items: tuple = ()  # tuple of (label, operator) for slots 1..8
    keep_clear: tuple = keep.NOTHING
    focus_profile: str = wf.DEFAULT_PROFILE_ID


class ShelvesMigratorCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "run_item", "open_pie", "reset_shelves", "select_shelf", "create_shelf",
        "rename_shelf", "delete_shelf", "add_shelf_tool", "pin_pie_tool",
        "move_item_up", "move_item_down", "remove_selected_item", "remove_last_item",
        "set_focus", "load_focus_starter",
    })

    def __init__(self, source):
        self.source = source
        self.category = "ALL"
        self.filter_query = ""
        self.add_tool = ADD_TOOL_CHOICES[0][0]
        self.pie_slot = "1"
        self.edit_index = 0
        self.edit_open = False
        self.migrator_open = False
        self.confirm_reset = False
        self.confirm_delete_shelf = None
        self.rename_field = field.FieldState(text="", editing=False)
        self.search_field = field.FieldState(text="", editing=False)
        self.shelf_page = 0
        self.migrator_page = 0
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.active_shelf, state.shelf_names, state.items, state.pie_count, state.pie_items, state.keep_clear,
            state.focus_profile,
            self.category, self.filter_query, self.add_tool, self.pie_slot, self.edit_index,
            self.edit_open, self.migrator_open, self.confirm_reset, self.confirm_delete_shelf,
            self.rename_field.text, self.rename_field.caret(), self.rename_field.editing,
            self.search_field.text, self.search_field.caret(), self.search_field.editing,
            self.shelf_page, self.migrator_page, self.open_choice, self.status, self.error,
            self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE), iface_(state.active_shelf) if state.active_shelf else ""]
        b.heading(join([p for p in parts if p], card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current, *, enabled=True):
        b.choice(
            key,
            choices,
            current,
            "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k,
            enabled=enabled,
            close_action="choice_close",
        )

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("shelves_migrator", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 5 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)

        b.chips([
            (CHIP_DONE, iface_(CHIP_ITEMS, count=len(state.items))),
            (CHIP_PREVIEW, iface_(CHIP_PIE, count=state.pie_count)),
        ])
        b.gap(5)
        b.paragraph(iface_(FOCUS_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        focus_choices = [(p.id, iface_(p.label)) for p in wf.FOCUS_PROFILES]
        self._choice(b, "set_focus", focus_choices, state.focus_profile)
        b.gap(3)
        b.buttons([
            ("load_focus_starter", state.focus_profile, iface_(LOAD_FOCUS_STARTER_BTN), "secondary", True),
        ], align="left", height=24)
        b.gap(5)
        b.paragraph(iface_(SHELF_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        shelf_choices = [(n, iface_(n)) for n in state.shelf_names]
        self._choice(b, "select_shelf", shelf_choices, state.active_shelf)
        b.gap(5)

        s_pages = max(1, (len(state.items) + SHELF_PAGE_SIZE - 1) // SHELF_PAGE_SIZE)
        s_page = max(0, min(self.shelf_page, s_pages - 1))
        visible_items = state.items[s_page * SHELF_PAGE_SIZE:(s_page + 1) * SHELF_PAGE_SIZE]
        for row_start in range(0, len(visible_items), 2):
            chunk = visible_items[row_start:row_start + 2]
            b.buttons([
                ("run_item", op, iface_(lbl), "secondary", True) for lbl, op in chunk
            ], align="left", height=28)
            b.gap(3)
        if s_pages > 1:
            b.buttons([
                ("shelf_prev", None, iface_(PAGE_PREV_BTN), "secondary", s_page > 0),
                ("shelf_next", None, iface_(PAGE_NEXT_BTN), "secondary", s_page + 1 < s_pages),
            ], align="left", height=24)
            b.paragraph(iface_(PAGE_STATUS, page=s_page + 1, pages=s_pages), 11.5, kit.MUTED, leading=1.2)

        b.gap(4)
        if self.confirm_reset:
            b.buttons([
                ("reset_shelves", None, iface_(CONFIRM_RESET_BTN), "destructive", True),
                ("confirm_cancel", None, iface_(CANCEL_BTN), "secondary", True),
            ], align="left", height=30)
        else:
            b.buttons([
                ("open_pie", None, iface_(OPEN_PIE_BTN), "primary", True),
                ("create_shelf", None, iface_(NEW_SHELF_BTN), "secondary", True),
                ("reset_shelves_arm", None, iface_(RESET_SHELVES_BTN), "secondary", True),
            ], align="left", height=30)
        b.gap(6)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_edit", iface_(EDIT_SECTION), self.edit_open, size=12.5)
        if self.edit_open:
            b.gap(4)
            b.text_field("rename_field", None, self.rename_field, placeholder=iface_(RENAME_SHELF_PLACEHOLDER))
            b.gap(3)
            if self.confirm_delete_shelf == state.active_shelf:
                b.buttons([
                    ("delete_shelf", state.active_shelf,
                     iface_(CONFIRM_DELETE_SHELF_BTN, name=iface_(state.active_shelf)), "destructive", True),
                    ("confirm_cancel", None, iface_(CANCEL_BTN), "secondary", True),
                ], align="left", height=26)
            else:
                b.buttons([
                    ("rename_shelf", None, iface_(RENAME_SHELF_BTN), "secondary", bool(self.rename_field.text.strip())),
                    ("delete_shelf_arm", state.active_shelf, iface_(DELETE_SHELF_BTN), "destructive",
                     len(state.shelf_names) > 1),
                ], align="left", height=26)
            b.gap(4)
            b.paragraph(iface_(TOOL_PICKER_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            tool_choices = [(op, iface_(lbl)) for op, lbl in ADD_TOOL_CHOICES]
            self._choice(b, "add_tool", tool_choices, self.add_tool)
            b.gap(4)
            b.paragraph(iface_(PIE_SLOT_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            slot_choices = [
                (k, iface_(PIE_SLOT_PINNED_FMT, slot=iface_(lbl), tool=iface_(state.pie_items[s_i][0])))
                if s_i < len(state.pie_items) else (k, iface_(lbl))
                for s_i, (k, lbl) in enumerate(PIE_SLOT_CHOICES)
            ]
            self._choice(b, "pie_slot", slot_choices, self.pie_slot)
            b.gap(4)
            b.buttons([
                ("add_shelf_tool", self.add_tool, iface_(ADD_SHELF_BTN), "secondary", True),
                ("pin_pie_tool", self.add_tool, iface_(PIN_PIE_BTN), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            n_items = len(state.items)
            idx = max(0, min(self.edit_index, max(0, n_items - 1)))
            if n_items > 0:
                b.paragraph(
                    iface_(REORDER_ITEM_LABEL, pos=idx + 1, total=n_items, label=iface_(state.items[idx][0])),
                    12.0, kit.MUTED, x=b.pad, leading=1.2,
                )
                b.gap(2)
                if n_items > 1:
                    win_start = max(0, min(idx - 2, n_items - 6)) if n_items > 6 else 0
                    win_end = min(n_items, win_start + 6)
                    sel_btns = [
                        ("edit_index", (idx - 1) % n_items, iface_(ITEM_PREV_BTN), "secondary", True),
                        ("edit_index", (idx + 1) % n_items, iface_(ITEM_NEXT_BTN), "secondary", True),
                    ] + [
                        ("edit_index", i, str(i + 1), "selected" if i == idx else "secondary", True)
                        for i in range(win_start, win_end)
                    ]
                    b.buttons(sel_btns, align="left", height=24)
                    b.gap(3)
            b.buttons([
                ("move_item_up", idx, iface_(MOVE_UP_BTN), "secondary", n_items > 1 and idx > 0),
                ("move_item_down", idx, iface_(MOVE_DOWN_BTN), "secondary", n_items > 1 and idx < n_items - 1),
                ("remove_selected_item", idx, iface_(REMOVE_SELECTED_BTN), "destructive", bool(state.items)),
            ], align="left", height=26)
        b.gap(5)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_migrator", iface_(MIGRATOR_SECTION), self.migrator_open, size=12.5)
        if self.migrator_open:
            b.gap(4)
            b.text_field("search_field", None, self.search_field, placeholder=iface_(SEARCH_PLACEHOLDER))
            b.gap(4)
            b.paragraph(iface_(CATEGORY_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            cat_choices = [(k, iface_(lbl)) for k, lbl in CATEGORY_CHOICES]
            self._choice(b, "category", cat_choices, self.category)
            b.gap(4)
            b.paragraph(iface_(FILTER_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            for row_start in range(0, len(MIGRATOR_FILTER_CHIPS), 4):
                chunk = MIGRATOR_FILTER_CHIPS[row_start:row_start + 4]
                b.buttons([
                    ("filter_query", q, iface_(lbl), "selected" if self.filter_query == q else "secondary", True)
                    for q, lbl in chunk
                ], align="left", height=24)
                b.gap(2)
            b.gap(2)
            all_entries = search_migrator_entries(self.filter_query, category=self.category)
            if not all_entries:
                b.notice(INFO_KIND, iface_(NO_MATCH_HINT))
            m_pages = max(1, (len(all_entries) + MIGRATOR_PAGE_SIZE - 1) // MIGRATOR_PAGE_SIZE)
            m_page = max(0, min(self.migrator_page, m_pages - 1))
            entries = all_entries[m_page * MIGRATOR_PAGE_SIZE:(m_page + 1) * MIGRATOR_PAGE_SIZE]
            for entry in entries:
                b.paragraph(
                    f"{iface_(entry['concept'])} — {iface_(entry['shortcut'])}",
                    12.0, kit.TEXT, leading=1.2,
                )
                b.paragraph(iface_(entry["angelo_path"]), 11.0, kit.MUTED, leading=1.15)
                if is_safe_shelf_operator(entry.get("operator", "")):
                    b.gap(2)
                    b.buttons([("run_item", entry["operator"], iface_(RUN_GUIDE_BTN), "secondary", True)], align="left", height=24)
                b.gap(4)
            if m_pages > 1:
                b.buttons([
                    ("migrator_prev", None, iface_(PAGE_PREV_BTN), "secondary", m_page > 0),
                    ("migrator_next", None, iface_(PAGE_NEXT_BTN), "secondary", m_page + 1 < m_pages),
                ], align="left", height=24)
                b.paragraph(iface_(PAGE_STATUS, page=m_page + 1, pages=m_pages), 11.5, kit.MUTED, leading=1.2)

        b.gap(8)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def key_event(self, event, host):
        if self.fold.folded:
            return False
        active_fs = self.search_field if self.search_field.editing else (
            self.rename_field if self.rename_field.editing else None
        )
        if active_fs is None:
            return False
        clip = getattr(self.source, "clipboard", lambda: "")
        outcome = field.handle_event(active_fs, event, clipboard=clip)
        if outcome in ("submit", "cancel"):
            active_fs.editing = False
        elif outcome is None:
            return False
        active_fs.text = active_fs.text[:48]
        if active_fs is self.search_field:
            self.filter_query, self.migrator_page = self.search_field.text, 0
        self._version += 1
        host.redraw()
        return True

    def _clear_transient(self):
        self.open_choice, self.confirm_reset, self.confirm_delete_shelf = None, False, None
        self.rename_field.editing = self.search_field.editing = False

    def act(self, action, value, host):
        if action == "rename_field":
            self._clear_transient()
            self.rename_field.editing = True
        elif action == "search_field":
            self._clear_transient()
            self.search_field.editing = True
        elif action == "paste":
            clip = getattr(self.source, "clipboard", lambda: "")
            fs = self.search_field if self.search_field.editing else self.rename_field
            field.paste(fs, str(clip() or "").strip())
            fs.text = fs.text[:48]
            if fs is self.search_field:
                self.filter_query, self.migrator_page = self.search_field.text, 0
        elif action == "reset_shelves_arm":
            self._clear_transient()
            self.confirm_reset = True
        elif action == "delete_shelf_arm":
            self._clear_transient()
            self.confirm_delete_shelf = value
        elif action == "confirm_cancel":
            self.confirm_reset, self.confirm_delete_shelf = False, None
        elif action in ("collapse", "expand"):
            self._clear_transient()
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_edit":
            self._clear_transient()
            self.edit_open = not self.edit_open
        elif action == "toggle_migrator":
            self._clear_transient()
            self.migrator_open = not self.migrator_open
        elif action == "shelf_prev":
            self.shelf_page = max(0, self.shelf_page - 1)
        elif action == "shelf_next":
            self.shelf_page += 1
        elif action == "migrator_prev":
            self.migrator_page = max(0, self.migrator_page - 1)
        elif action == "migrator_next":
            self.migrator_page += 1
        elif action == "choice_open":
            prev = self.open_choice
            self._clear_transient()
            self.open_choice = None if prev == value else value
        elif action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "category":
            self.category, self.migrator_page, self.open_choice = value, 0, None
        elif action == "filter_query":
            self.filter_query, self.migrator_page, self.open_choice = str(value or ""), 0, None
            self.search_field.text = self.filter_query
        elif action == "add_tool":
            self.add_tool, self.open_choice = value, None
        elif action == "pie_slot":
            self.pie_slot, self.open_choice = str(value), None
        elif action == "edit_index":
            self.edit_index, self.open_choice = max(0, int(value)), None
        elif action in self.scene_actions:
            self.open_choice, self.confirm_reset, self.confirm_delete_shelf, self.error = None, False, None, ""
            self.rename_field.editing = self.search_field.editing = False
            payload = value
            if action == "select_shelf":
                self.shelf_page, self.edit_index = 0, 0
            elif action == "rename_shelf":
                payload = self.rename_field.text.strip() if value is None else str(value).strip()
            elif action == "pin_pie_tool" and isinstance(value, str):
                payload = {"operator": value, "slot": max(0, min(7, int(self.pie_slot) - 1))}
            elif action in ("move_item_up", "move_item_down", "remove_selected_item"):
                payload = self.edit_index if value is None else int(value)
            ok, kind, title, body = self.source.apply(action, payload, host)
            if ok:
                if action == "move_item_up":
                    self.edit_index = max(0, (self.edit_index if value is None else int(value)) - 1)
                elif action == "move_item_down":
                    self.edit_index = (self.edit_index if value is None else int(value)) + 1
                elif action == "remove_selected_item":
                    self.edit_index = max(0, (self.edit_index if value is None else int(value)) - 1)
                elif action == "rename_shelf":
                    self.rename_field.text = ""
                elif action in ("delete_shelf", "reset_shelves"):
                    self.shelf_page, self.edit_index = 0, 0
                elif action == "set_focus":
                    self.migrator_page = 0
                elif action == "load_focus_starter":
                    self.shelf_page, self.edit_index = 0, 0
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
