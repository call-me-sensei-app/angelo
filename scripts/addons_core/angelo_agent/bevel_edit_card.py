# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Edit Bevels card (``card_host``, a corner card, non-modal, so the view can be orbited while it is open).

Contract: doc/angelo/bevel_edit.rst, "The card". Opened by ``angelo.bevel_edit_tool`` from the chat bar's + menu and
F3 on the active mesh. It shows what the bevels measure and offers their width (steps of the measured width, or an
exact width typed in the scene's units), segment count and shape; every choice previews at once
(``bevel_edit_live.Live``). **Apply** commits to the original mesh (one Undo step), **Remove Bevels** restores
sharp edges (one Undo step), and **Cancel**, Escape or the close button discard the preview.

States: no mesh; a mesh with shape keys (not changed: its other shapes could not follow); no bevels found; bevels found, none of
which can be changed; bevels found, some of which cannot be changed; an exact width that is not a width.
"""

from . import bevel_edit_logic as logic
from .bevel_edit_live import DISPLACEMENT, Live
from .bevel_edit_view import STALE, UNSUPPORTED_VIEW
from .live_target import Gone
from . import card_fold
from . import card_keep_clear as keep
from . import card_kit as kit
from .ui_text import iface_, is_rtl, language, n_, rpt_
from .rna_fields import property_declarations

KIND = "bevel_edit"
WIDTH = 400
FOUND = n_("Bevel strips on {name}: {count}")
MEASURED = n_("As found: {width} wide, {segments} segments")   # What the bevels were, while a preview shows others.
SOFTENED = n_("New bevels: {width} wide, {segments} segments")
SHAPE_KEYS = n_("This mesh has shape keys")
SHAPE_KEYS_HELP = n_("Edit Bevels does not change it: its other shapes would not follow the new edges. Apply or "
                     "remove the shape keys first.")
DONE = n_("Done")
PARENT_BINDINGS = n_("Bevels left as they were to preserve vertex parents")
LOCAL_WIDTH = n_("Width is measured in the object's mesh units, before its scale.")
INFO_KIND, WARNING_KIND = "info", "warn"   # ui_kit_status.NOTICE_KINDS


class BevelEditCard(kit.BaseCard):
    """Kept clear of its mesh (card-kit CK-1, ``card_keep_clear``): it stands in the corner that hides least of the
    mesh, opens folded to its title bar when every corner would hide more than a quarter of it (``card_fold``), is
    dragged by its title bar and folded or opened by its chevron."""
    kind, modal, priority, cancel_action, drag_action = KIND, False, 20, "cancel", "move"

    def __init__(self, source=None, *, launch=None):
        from . import ui_kit_field as field
        self.source = source
        self.launch = launch
        self.width_field = field.FieldState(text=self._width_text() if source is not None else "")
        self._version = 0
        self._view_error = ""
        self.fold, self.screen, self.anchor = card_fold.Fold(), keep.NOTHING, None

    def target_area(self, window):
        return self.launch.target_area(window) if self.launch is not None else None

    def opened(self, host):
        """The host may queue or requeue this request. Only a valid visible opening owns a Live session."""
        window = host.window()
        area = self.target_area(window)
        if area is None or area.session_uid != host.state.area:
            host.close("lost")
            return
        try:
            with self.launch.override():
                obj = self.launch.opening_object()
                self.source = Live(obj if Live.usable(obj) else None, self.launch)
        except Gone:
            host.close("lost")
            return
        self.width_field.text = self._width_text()
        self.width_field.editing, self.width_field.error = False, ""
        from . import bevel_edit_watch
        bevel_edit_watch.monitor()

    def _width_text(self):
        """The width every bevel has: a typed one, or the bevels' own (scaled) when they all have one. Bevels of
        different widths leave the field empty, their range as its placeholder."""
        state = self.source.snapshot()
        if state.width_exact > 0:
            return logic.format_width(state.width_exact, state.unit_scale, state.imperial)
        if state.measured_width_max > 0 and state.measured_width_max <= state.measured_width_min * 1.01:
            return logic.format_width(state.measured_width * state.width_scale, state.unit_scale, state.imperial)
        return ""

    def version(self):
        import bpy

        self._view_error = ""
        if self.launch is not None and not self.launch.matches(bpy.context.window, bpy.context.area):
            from . import bevel_edit_watch
            self._view_error = STALE
            bevel_edit_watch.schedule(self)
        elif self.launch is not None and not self.launch.shading_available():
            from . import bevel_edit_watch
            self._view_error = UNSUPPORTED_VIEW
            if self.source is not None and self.source.changed:
                bevel_edit_watch.schedule(self)
        state = self.source.snapshot() if self.source is not None else logic.Snapshot()
        # Where the mesh is on screen, read while the card draws (the view may have been orbited since).
        self.screen = keep.view_screen([state.name]) if state.mesh else keep.NOTHING
        if self.launch is not None and self.source is not None and self.source.preview_bounds and not self._view_error:
            from types import SimpleNamespace

            obj = self.source.object()
            if obj is not None:
                displayed = SimpleNamespace(bound_box=self.source.preview_bounds, matrix_world=obj.matrix_world)
                rect = keep.screen_rect(bpy.context.region, bpy.context.region_data, [displayed])
                clear, _opening, edges = self.screen
                self.screen = clear, tuple(round(value / 16) * 16 for value in rect) if rect else None, edges
        return (self._version, state, self.width_field.text, self.width_field.caret(), self.width_field.editing,
                self.width_field.error, language(), self.screen, self.fold.folded, self.anchor,
                getattr(self.source, "error", ""), getattr(self.source, "admission", ""), self._view_error)

    def drag(self, x, top):
        """Dragged by its title bar: anchored where the person let it go (region pixels, y up)."""
        self.anchor = (x, top)
        self._version += 1

    # -- layout --------------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot() if self.source is not None else logic.Snapshot()
        anchored = None
        if self.anchor is not None:
            x, top = self.anchor
            anchored = lambda builder: builder.place(x, top, False, (region_w, region_h))   # noqa: E731
        return card_fold.layout(self.fold, lambda size, folded: self._build(view, size, region_w, ui, state, folded),
                                region_w, region_h, scale, self.screen, is_rtl(), anchored)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=20)
        title = iface_(logic.TITLE)
        # Folded, the title bar is all there is: a warning the open card shows keeps its mark there.
        mark = 22 * scale if folded and self._warns(state) else 0
        if mark:
            b.icon("alert", b.pad, b.y + 1 * scale, 20)
        b.heading(card_fold.title(title, [state.name]) if folded and state.mesh else title, 17,
                  x=b.pad + mark if mark else None, width=b.inner - 72 * scale - mark)
        b.title_handle(self.drag_action, b.y + 6 * scale, click="expand" if folded else None)
        b.collapse_button("collapse", folded)
        if folded:
            b.close_button("cancel")
            return b
        refusal = self._view_error or getattr(self.source, "admission", "")
        if self.source is None or refusal:
            if refusal:
                b.gap(8)
                b.notice(WARNING_KIND, iface_(refusal))
            b.gap(14)
            b.buttons([("cancel", None, iface_(DONE), "primary", True)])
        elif self.source.shape_keys():
            b.gap(8)
            b.notice(INFO_KIND, iface_(SHAPE_KEYS), iface_(SHAPE_KEYS_HELP))
            b.gap(14)
            b.buttons([("cancel", None, iface_(DONE), "primary", True)])
        elif self.source.has_displacement():
            b.gap(8)
            b.notice(INFO_KIND, iface_(DISPLACEMENT))
            b.gap(14)
            b.buttons([("cancel", None, iface_(DONE), "primary", True)])
        elif not state.mesh:
            b.paragraph(iface_(logic.NO_MESH), 12.5, kit.MUTED)
            b.gap(14)
            b.buttons([("cancel", None, iface_(DONE), "primary", True)])
        elif state.strips == 0 and state.refused:
            # Bevels found, but none can be changed: never "No bevels found", and nothing to bevel either.
            b.gap(8)
            b.notice(WARNING_KIND, iface_(logic.ALL_REFUSED, name=state.name), iface_(logic.ALL_REFUSED_HELP))
            b.gap(14)
            b.buttons([("cancel", None, iface_(DONE), "primary", True)])
        elif state.strips == 0 and state.softened and not state.changed:
            b.gap(8)
            if self.source.refused_parents:
                b.notice(WARNING_KIND, rpt_(PARENT_BINDINGS))
            else:
                b.notice(INFO_KIND, iface_(logic.NOTHING_SHARP))
            b.gap(14)
            b.buttons([("cancel", None, iface_(DONE), "primary", True)])
        elif state.strips == 0 and not state.changed:
            b.gap(8)
            b.notice(INFO_KIND, iface_(logic.NONE_FOUND, name=state.name), iface_(logic.NONE_FOUND_HELP))
            b.gap(8)
            b.paragraph(iface_(logic.SOFTEN_HELP), 12, kit.MUTED)
            b.gap(14)
            b.buttons([("soften", None, iface_(logic.SOFTEN), "primary", True)],
                      left=[("cancel", None, iface_(DONE), "secondary", True)])
        else:
            self._controls(b, state)
        b.close_button("cancel")
        return b

    def _warns(self, state):
        """Whether the open card shows a warning notice: some or all of the mesh's bevels can't be changed."""
        return bool(self.source is not None and (getattr(self.source, "admission", "") or
                    (state.mesh and (state.refused or state.refused_settings or state.refused_unreproduced or
                                    self.source.refused_parents) and
                     not self.source.shape_keys())))

    def _controls(self, b, state):
        if state.strips:
            b.paragraph(iface_(FOUND, name=state.name, count=state.strips), 12.5, kit.MUTED)
        b.paragraph(iface_(SOFTENED if state.softened else MEASURED,
                           width=logic.format_range(state.measured_width_min, state.measured_width_max,
                                                    state.unit_scale, state.imperial),
                           segments=logic.count_range(state.measured_segments_min, state.measured_segments_max)),
                    12.5, kit.MUTED)
        if state.refused > state.refused_settings + state.refused_unreproduced:
            b.gap(8)
            b.notice(WARNING_KIND, iface_(logic.REFUSED))
        if state.refused_unreproduced:
            b.gap(8)
            b.notice(WARNING_KIND, iface_(logic.NOT_REPRODUCED))
        if self.source.refused_parents:
            b.gap(8)
            b.notice(WARNING_KIND, rpt_(PARENT_BINDINGS))
        if state.refused_settings:
            b.gap(8)
            b.notice(WARNING_KIND, iface_(logic.REBUILD_SETTINGS))
        if getattr(self.source, "error", "") and not state.refused_settings and not self.source.refused_parents:
            b.gap(8)
            b.notice(WARNING_KIND, self.source.error)
        b.gap(12)
        _label(b, logic.WIDTH)
        steps = [(step, logic.WIDTH_LABELS[step]) for step in logic.WIDTH_STEPS]
        # A step scales each bevel's own width; a typed width selects none.
        chosen = None if state.width_exact > 0 else next(
            (step for step, _ in steps if abs(step - state.width_scale) < 1e-4), None)
        b.segmented("width_step", steps, chosen, width=b.inner)
        b.gap(8)
        b.text_field("width_field", None, self.width_field, placeholder=logic.format_range(
            state.measured_width_min * state.width_scale, state.measured_width_max * state.width_scale,
            state.unit_scale, state.imperial), label=iface_(logic.WIDTH_FIELD))
        if state.scaled:
            b.paragraph(iface_(LOCAL_WIDTH), 11.5, kit.MUTED)
        b.gap(12)
        _label(b, logic.SEGMENTS)
        segments = [(count, str(count)) for count in logic.segment_steps(state.measured_segments)]
        if state.mixed_segments:
            segments.insert(0, (0, iface_(logic.OWN_SHAPE, logic.SHAPE_CONTEXT)))
        b.segmented("segments", segments,
                    logic.segments_selected(state.segments, state.measured_segments_min,
                                            state.measured_segments_max), width=b.inner)
        b.gap(12)
        _label(b, logic.SHAPE)
        shapes = logic.shape_steps(state.measured_profile, state.mixed_profile)
        b.segmented("shape", [(value, iface_(label, logic.SHAPE_CONTEXT)) for value, label in shapes],
                    logic.shape_selected(state.profile, shapes, state.measured_profile, state.mixed_profile,
                                         state.measured_segments_max),
                    width=b.inner)
        b.gap(16)
        remove = [("remove", None, iface_(logic.REMOVE), "destructive", True)] if state.strips and not state.softened else []
        b.buttons([("cancel", None, iface_(logic.CANCEL), "secondary", True),
                   ("apply", None, iface_(logic.APPLY), "primary", state.changed)],
                  left=remove)

    # -- input ---------------------------------------------------------------------------------------------------
    def key_event(self, event, host):
        from . import ui_kit_field as field
        if event.type in {'TAB', 'ESC'} and event.value == 'PRESS' and not self.width_field.editing:
            # Into Edit Mode with the mesh as it was: the preview has no Undo step to enter with. Opened from Edit
            # Mode, cancelling already returns there, so the Tab is spent; from Object Mode it goes on to Blender.
            restored = self.source.cancel() if self.source is not None else False
            host.close("cancelled")
            return event.type == 'ESC' or restored
        if not self.width_field.editing:
            return False
        import bpy
        outcome = field.handle_event(self.width_field, event,
                                     clipboard=lambda: bpy.context.window_manager.clipboard)
        if outcome == "submit":
            self.width_field.editing = False
            self._typed_width(host)
        elif outcome == "cancel":
            self.width_field.editing = False
            self.width_field.text = self._width_text()
            self.width_field.error = ""
        elif outcome is None:
            return False
        self._version += 1
        host.redraw()
        return True

    def _typed_width(self, host):
        import bpy

        state = self.source.snapshot()
        maximum = property_declarations(bpy.ops.mesh.bevel_edit.get_rna_type())["width"].hard_max
        width = logic.parse_width(self.width_field.text, state.unit_scale, state.bare_unit, maximum)
        if width is None:
            self.width_field.error = iface_(logic.BAD_WIDTH)   # Shown under the field, in coral.
            return
        self.width_field.error = ""
        self.source.set(width=width)
        self.width_field.text = self._width_text()

    def act(self, action, value, host):
        if action in {"cancel", "close", "dismiss"}:
            if self.source is not None:
                self.source.cancel()
            host.close("cancelled")
            return
        if self.source is None:
            return
        if self.launch is not None and hasattr(host, "state") and host.state.area != self.launch.area_pointer:
            self.source.view_lost()
            return
        state = self.source.snapshot()
        if action == "width_field":
            self.width_field.editing = True
        elif action == "paste":
            from . import ui_kit_field as field
            import bpy
            field.paste(self.width_field, (bpy.context.window_manager.clipboard or "").strip())
        elif action == "width_step" and value is not None and state.measured_width > 0:
            self.source.set(width_scale=float(value))
            self.width_field.text, self.width_field.error = self._width_text(), ""
        elif action == "segments" and value is not None:
            self.source.set(segments=int(value))
        elif action == "shape" and value is not None:
            self.source.set(profile=float(value))
        elif action == "soften":
            self.source.soften()
            self.width_field.text, self.width_field.error = self._width_text(), ""
        elif action == "apply":
            if state.changed and self._commit():
                host.close("applied")
                return
        elif action == "remove":
            if not state.softened and self._commit(remove=True):
                host.close("removed")
                return
        elif action in {"collapse", "expand"}:
            self.fold.toggle()
        self._version += 1
        host.redraw()

    def _commit(self, remove=False):
        import bpy
        try:
            with self.source._window_override():
                return 'FINISHED' in bpy.ops.angelo.bevel_edit_commit('EXEC_DEFAULT', True, remove=remove)
        except (Gone, RuntimeError) as error:
            self.source.error = str(error)
            return False

    def closed(self, how):
        if self.source is None:
            return
        if how == "lost" and not self.source.closed and self.source.left_edit and self.source.launch_lost():
            from . import bevel_edit_watch
            bevel_edit_watch.defer_view_loss(self.source)
        elif how in {"lost", "applied", "removed", "cancelled"}:
            self.source.lost()
        else:
            self.source.cancel()
        if how == "replaced":
            # A higher-priority notice may requeue the request. Its next opening must measure again.
            self.source = None


def _label(b, label):
    b.paragraph(iface_(label), 12.5, x=b.pad + 2 * b.s)
    b.gap(4)
