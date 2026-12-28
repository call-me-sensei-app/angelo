# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Shape Key Toolkit card (``card_host``): non-modal corner card over the 3D view.

Auto-detects the active mesh and any secondary selected target meshes (for Body-to-Clothing Sync),
displays live shape key counts, category breakdown, and driven/locked counts, and exposes Sync,
Cleanup & Organize (dry-run Preview, Apply Cleanup, Sort by Category), and Batch & Presets (Zero All,
Save Preset, Load Preset). Imports no Blender so layout and state stay host-tested in LTR and RTL.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .ui_text import iface_, is_rtl, join, list_join, language, n_, plural_

KIND = "shape_keys"
WIDTH = 410
SESSION = {"anchor": None}   # Dragged (x, top distance from view top) kept for this session.

TITLE = n_("Shape Key Toolkit")
NO_MESH = n_("Select a mesh in the 3D view.")
NO_KEYS = n_("No shape keys")
DRIVEN_PART = n_("{count} driven")
LOCKED_PART = n_("{count} locked")
SYNC_SECTION = n_("Sync")
SYNC_HINT = n_("Select a source mesh and one or more target meshes to sync")
SYNC_SUMMARY = n_("Sync {source} to {targets}")
APPLY_SYNC = n_("Apply Sync")
CLEANUP_SECTION = n_("Cleanup & Organize")
EMPTY_KEYS = n_("Empty keys")
DUPLICATES = n_("Duplicates")
BROKEN_DRIVERS = n_("Broken drivers")
PREVIEW_CLEANUP = n_("Preview Cleanup")
CLEAN_UP = n_("Apply Cleanup")   # Beside Preview Cleanup: a verb of its own in every language (card_choice_labels).
SORT_CATEGORY = n_("Sort by Category")
BATCH_SECTION = n_("Batch & Presets")
ZERO_ALL = n_("Zero All")
SAVE_PRESET = n_("Save Preset…")
LOAD_PRESET = n_("Load Preset…")
APPLY_MODS_KEEP = n_("Apply Modifiers (Keep Keys)")
DONE = n_("Done")

SYNC_MODES = (
    ("LINK", n_("Link Drivers")),
    ("COPY_VALUES", n_("Copy Values")),
    ("UNLINK", n_("Unlink", "Angelo")),
)
CATEGORY_LABELS = {
    "ARKIT": "ARKit",
    "VRCHAT": "VRChat",
    "MMD": "MMD",
    "FACIAL": n_("Facial"),
    "BODY": n_("Body"),
    "CORRECTIVE": n_("Corrective"),
    "OTHER": n_("Other"),
}
CATEGORY_ITEM = n_("{category} {count}")
INFO_KIND, ERROR_KIND, SUCCESS_KIND = "info", "error", "success"   # i18n: ui_kit_status notice kinds, never shown


def category_summary(categories):
    parts = []
    for key, count in categories:
        if count <= 0:
            continue
        raw = CATEGORY_LABELS.get(key, key)
        label = raw if key in ("ARKIT", "VRCHAT", "MMD") else iface_(raw)
        parts.append(iface_(CATEGORY_ITEM, category=label, count=count))
    return list_join(parts) if parts else ""


def _place_at(builder, region_w, region_h, anchor):
    """Place dragged card at ``anchor`` (left edge, top distance from view top), clamped inside view."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    """Live shape key statistics and selection shown by the Shape Key Toolkit card."""

    active_name: str = ""
    target_names: tuple = ()
    key_count: int = 0
    categories: tuple = ()
    driven_count: int = 0
    locked_count: int = 0
    keep_clear: tuple = keep.NOTHING   # card_keep_clear.view_screen: rects to keep clear, never a bpy Screen

    @property
    def has_mesh(self):
        return bool(self.active_name)

    @property
    def has_keys(self):
        return self.key_count > 0

    @property
    def has_targets(self):
        return bool(self.target_names)


class ShapeKeyCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"sync", "cleanup", "sort", "zero_all", "save_preset", "load_preset", "apply_mods_keep_keys"})

    def __init__(self, source):
        self.source = source
        self.sync_mode = "LINK"
        self.remove_empty = True
        self.remove_duplicates = False
        self.remove_broken_drivers = True
        self.open_choice = None
        self.status = None   # (notice kind, title, body): the card kit's status contract (endpoint_sheet, the gallery)
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold()
        self.region_h = 0
        self.screen = keep.NOTHING

    def drag(self, x, top):
        """Dragged by its title bar: remember position relative to top-left for this session."""
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        """Return to automatic corner placement when moved to a different viewport area."""
        SESSION["anchor"] = None

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (state.active_name, state.target_names, state.key_count, state.categories,
                state.driven_count, state.locked_count, state.keep_clear, self.sync_mode,
                self.remove_empty, self.remove_duplicates, self.remove_broken_drivers,
                self.open_choice, self.status, self.error,
                self.fold.folded, SESSION["anchor"], self._version, language())

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: _place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE)]
        if state.has_mesh:
            parts.append(state.active_name)
            parts.append(plural_(state.key_count, "{count} key", "{count} keys"))
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _header_subtitle(self, state):
        if not state.has_mesh:
            return iface_(NO_MESH)
        parts = [state.active_name]
        if state.has_keys:
            parts.append(plural_(state.key_count, "{count} shape key", "{count} shape keys"))
        else:
            parts.append(iface_(NO_KEYS))
        if state.driven_count:
            parts.append(iface_(DRIVEN_PART, count=state.driven_count))
        if state.locked_count:
            parts.append(iface_(LOCKED_PART, count=state.locked_count))
        return join(parts, card_fold.SEPARATOR)

    def _can_sync(self, state):
        if not (state.has_mesh and state.has_targets):
            return False
        return True if self.sync_mode == "UNLINK" else state.has_keys

    def _can_cleanup(self, state):
        return state.has_mesh and state.has_keys and (
            self.remove_empty or self.remove_duplicates or self.remove_broken_drivers
        )

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=20)
        if folded:
            return self._folded(b, state)
        top = b.y
        b.icon("shape_keys", b.pad, b.y, 40)
        text_x = b.pad + 52 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 17, kit.TEXT, x=text_x, width=room, leading=1.3)
        b.header_bottom = max(b.y, top + 40 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.paragraph(self._header_subtitle(state), 12.5, kit.MUTED, x=text_x, width=room)
        b.y = max(b.y, top + 40 * b.s) + 6 * b.s
        cats = category_summary(state.categories)
        if cats:
            b.paragraph(cats, 12, kit.MUTED)
            b.gap(6)
        else:
            b.gap(4)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(10)
        elif self.status:
            kind, title, body = self.status   # Named parts: the translation scanner reads each one.
            b.notice(kind, title, body)
            b.gap(10)
        _section_label(b, SYNC_SECTION)
        if state.has_mesh and state.has_targets:
            targets_text = plural_(len(state.target_names), "{count} target", "{count} targets")
            b.paragraph(iface_(SYNC_SUMMARY, source=state.active_name, targets=targets_text), 12.5, kit.MUTED)
        else:
            b.paragraph(iface_(SYNC_HINT), 12.5, kit.MUTED)
        b.gap(6)
        b.choice("sync_mode", [(key, iface_(lbl)) for key, lbl in SYNC_MODES], self.sync_mode,
                 "choice_open", open=lambda: not self.fold.folded and self.open_choice == "sync_mode",
                 close_action="choice_close")
        b.gap(8)
        b.buttons([("sync", None, iface_(APPLY_SYNC), "primary", self._can_sync(state))], align="left")
        b.gap(12)
        b.rule()
        b.gap(10)
        _section_label(b, CLEANUP_SECTION)
        b.toggle("remove_empty", None, iface_(EMPTY_KEYS), self.remove_empty)
        b.gap(4)
        b.toggle("remove_duplicates", None, iface_(DUPLICATES), self.remove_duplicates)
        b.gap(4)
        b.toggle("remove_broken_drivers", None, iface_(BROKEN_DRIVERS), self.remove_broken_drivers)
        b.gap(8)
        can_clean = self._can_cleanup(state)
        b.buttons([
            ("preview_cleanup", None, iface_(PREVIEW_CLEANUP), "secondary", can_clean),
            ("cleanup", None, iface_(CLEAN_UP), "secondary", can_clean),
            ("sort", None, iface_(SORT_CATEGORY), "secondary", state.has_mesh and state.has_keys),
        ], align="left")
        b.gap(12)
        b.rule()
        b.gap(10)
        _section_label(b, BATCH_SECTION)
        can_keys = state.has_mesh and state.has_keys
        b.buttons([
            ("zero_all", None, iface_(ZERO_ALL), "secondary", can_keys),
            ("save_preset", None, iface_(SAVE_PRESET), "secondary", can_keys),
            ("load_preset", None, iface_(LOAD_PRESET), "secondary", can_keys),
        ], align="left")
        b.gap(6)
        b.buttons([
            ("apply_mods_keep_keys", None, iface_(APPLY_MODS_KEEP), "secondary", state.has_mesh),
        ], align="left")
        b.gap(14)
        b.buttons([("done", None, iface_(DONE), "primary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            self._version += 1
            host.redraw()
            return
        if action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
            self._version += 1
            host.redraw()
            return
        if action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
            self._version += 1
            host.redraw()
            return
        if self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
            self._version += 1
            host.redraw()
            return
        if action in ("done", "close", "dismiss"):
            host.close("done")
            return
        if action == "sync_mode":
            self.sync_mode, self.open_choice = value, None
        elif action == "remove_empty":
            self.remove_empty = not self.remove_empty
        elif action == "remove_duplicates":
            self.remove_duplicates = not self.remove_duplicates
        elif action == "remove_broken_drivers":
            self.remove_broken_drivers = not self.remove_broken_drivers
        elif action in self.scene_actions or action == "preview_cleanup":
            self.open_choice = None
            self.error = ""
            options = {
                "sync_mode": self.sync_mode,
                "remove_empty": self.remove_empty,
                "remove_duplicates": self.remove_duplicates,
                "remove_broken_drivers": self.remove_broken_drivers,
            }
            ok, message = self.source.apply(action, options, host)
            if ok:
                kind = INFO_KIND if action == "preview_cleanup" else SUCCESS_KIND
                self.status = (kind, message, "") if message else None   # No text: no notice.
                self.error = ""
            else:
                self.error, self.status = message, None
        self._version += 1
        host.redraw()


def _section_label(b, label):
    b.paragraph(iface_(label), 13.5, kit.TEXT, x=b.pad)
    b.gap(6)
