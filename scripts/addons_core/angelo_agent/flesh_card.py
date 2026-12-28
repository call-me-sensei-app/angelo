# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Flesh card: a corner card (``card_host``, non-modal) over the 3D view after the + menu's click, so posing,
orbiting and playback go on while it is open (doc/angelo/flesh.rst).

Its title bar drags it, and its chevron folds it to that bar; both stay for the session (``SESSION``). Where no corner
leaves the posed body in view it opens folded, its title saying what it holds, and its title row opens it; open over
the body it is see-through while the pointer is elsewhere (``card_fold``, the kit's rule for object cards). It shows the
bodies, the Strength of the whole effect, the colliders (each row's x removes its collider; Add
selected adds the selected objects), how much contacts press in (Collider Influence), the flesh shown or hidden in the
viewport, a heavy mesh's cost, Remove and Done. Each choice
is one Undo step (``flesh.Live``); the card only reads a ``flesh_logic.Snapshot`` and draws it. Every other setting
is on the Flesh modifier's panel in the Properties editor.
"""

from . import card_fold, card_keep_clear, card_kit as kit, flesh_logic as logic
from .ui_text import iface_, join, language, list_join, n_

KIND = "flesh"
TITLE = n_("Flesh")
ON = n_("On {names}")
NO_BODY = n_("Select a mesh that an armature poses")
SHOW = n_("Show in the Viewport")
SHOW_CAPTION = n_("Pose the rig: joints squash and bulge")
STRENGTH = n_("Strength")
COLLIDERS = n_("What presses into it")
NO_COLLIDERS = n_("Select a chair, a hand or another body, then Add Selected")
ADD_SELECTED = n_("Add Selected")
ADD_SELECTED_COUNT = n_("Add Selected ({count})")
INFLUENCE = n_("How much contacts press in")
PANEL_HINT = n_("Every setting is on the Flesh modifier in the Properties editor.")
HEAVY = n_("Heavy mesh: Flesh takes tens of milliseconds a frame here. Fastest on a lighter mesh with Subdivision "
           "after Flesh.")
REMOVE, DONE = n_("Remove"), n_("Done")
BODY_JIGGLE = n_("Body Jiggle")
REMOVE_NAMED = n_("Remove {name}")   # A collider row's x, as its tooltip names it (card_tips).
CYCLE = n_("These read this body back, so they cannot press into it: {names}")
WARN = "warn"   # i18n: a notice kind (ui_kit_status), never shown
# What the person chose for the card this session, kept as it closes and opens again (2.2.0 UI/UX audit, FL-7): folded
# to its title bar (None until they fold or open it: the kit's rule decides as it opens, card_fold), and where they
# dragged it (its left edge and its top's distance from the view's top, region pixels).
SESSION = {"collapsed": None, "anchor": None}
WIDTH = 380
SHOWN_NAMES = 3
# Below this 3D view height (times the interface scale) the card is compact: no captions or hint, and the colliders as
# one row that opens the list, so the posed body stays in view while a step is chosen (2.2.0 UI/UX audit, FL-4).
COMPACT_HEIGHT = 800


def place_at(builder, region_w, region_h, anchor):
    """The card where the person dragged it: ``anchor`` (left edge, top's distance from the view's top), kept inside
    the view however it was resized since, its heading in view when it cannot fit."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


class FleshCard(kit.BaseCard):
    kind, modal, priority, cancel_action = KIND, False, 20, "done"
    drag_action = "move_card"   # Its title bar drags it (card_host_input.dragged).
    # The actions that change the scene it was opened for: they run only while its window shows that scene
    # (card_scene); folding, dragging, opening the list and closing always run.
    scene_actions = frozenset({"show", "strength", "influence", "add_selected", "drop_collider", "remove"})

    def __init__(self, source):
        """``source``: ``snapshot()`` reads what the card shows; ``apply(action, value)`` changes it; ``screen()``,
        when it has one, the rects the card keeps clear of and the posed body's screen rect (``flesh.Live``)."""
        self.source = source
        self.expanded = False   # A compact card's collider list, opened.
        self.screen = card_keep_clear.NOTHING
        self.fold = card_fold.Fold(SESSION["collapsed"])   # Folded, and the corner it stands in.
        self.region_h = 0       # The view's height it was last laid out in, for a drag's anchor.

    def version(self):
        screen = getattr(self.source, "screen", None)
        self.screen = screen() if screen else card_keep_clear.NOTHING
        return (self.source.snapshot(), language(), self.expanded, self.screen, self.fold.folded, SESSION["anchor"])

    def drag(self, x, top):
        """Dragged by its title bar (``card_host_input.dragged``): its top-left to ``(x, top)``, region pixels, y up.
        It stays where it is let go, this session, kept inside the view as the view changes (``Builder.place``)."""
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        """Back to its own corner: shown over another area (``card_host_area.move``), a place dragged in the old one
        means nothing there."""
        SESSION["anchor"] = None

    def layout(self, view, region_w, region_h, scale, ui):
        from .ui_text import is_rtl
        state = self.source.snapshot()
        compact = region_h < COMPACT_HEIGHT * scale
        keep_clear, body, *edges = self.screen   # (card_keep_clear.view_screen)
        self.region_h = region_h

        def build(size, folded):
            return self._build(view, size, region_w, ui, state, compact, folded)
        anchor = SESSION["anchor"]   # Where the person put it: no corner rule, their fold as it is.
        return card_fold.layout(self.fold, build, region_w, region_h, scale,
                                (keep_clear, body, edges[0] if edges else (0, 0, 0)), is_rtl(),
                                anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None)

    def _build(self, view, scale, region_w, ui, state, compact=False, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=20)
        # The title bar: the heading clear of the chevron and the x, a drag handle (2.2.0 UI/UX audit, FL-7). Folded,
        # it says what the card holds, and a click on it opens the card (card_fold).
        b.heading(card_fold.title(iface_(TITLE), summary(state)) if folded else iface_(TITLE), 17,
                  width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand" if folded else None)
        b.collapse_button("collapse", folded)
        if folded:
            b.close_button("done")
            return b
        b.paragraph(on_bodies(state), 12.5, kit.MUTED)
        if state.ready:
            b.gap(8 if compact else 12)
            b.toggle("show", None, iface_(SHOW), state.shown, caption="" if compact else iface_(SHOW_CAPTION))
            b.gap(8 if compact else 12)
            _label(b, STRENGTH)
            b.segmented("strength", [(v, iface_(t, logic.LEVELS)) for v, t in logic.STRENGTH_STEPS],
                        logic.chosen_step(state.strength, logic.STRENGTH_STEPS), width=b.inner)
            b.gap(10 if compact else 14)
            _label(b, COLLIDERS)
            if state.colliders and compact and not self.expanded:
                # One row of names; it opens the list with each collider's x, Add Selected and how much contacts
                # press in (the 2.2.0 UI/UX audit, FL-4: the posed body stays in view on a short screen).
                b.list_row("colliders_open", None, collider_summary(state.colliders), trailing=("chevron",))
                self._warnings(b, state)
                return self._footer(b, state, compact)
            elif state.colliders:
                for index, name in enumerate(state.colliders):
                    # The row is a label; its trailing x removes it (the 2.2.0 UI/UX audit, FL-3), by the collider's
                    # identity when the source gives one. Every collider has its row: a long list scrolls.
                    key = state.collider_ids[index] if index < len(state.collider_ids) else name
                    top = b.y
                    height = b.list_row("collider", key, name, trailing=("space", 32), clickable=False)
                    b.row_close_button("drop_collider", key, top, height, tip=(REMOVE_NAMED, None, {"name": name}))
            elif not compact:
                b.paragraph(iface_(NO_COLLIDERS), 12, kit.MUTED)
            b.gap(8)
            label = iface_(ADD_SELECTED_COUNT, count=len(state.selectable)) if state.selectable else iface_(ADD_SELECTED)
            b.buttons([("add_selected", None, label, "secondary", bool(state.selectable))], align="left")
            b.gap(8 if compact else 12)
            _label(b, INFLUENCE)
            b.segmented("influence", [(v, iface_(t, logic.LEVELS)) for v, t in logic.INFLUENCE_STEPS],
                        logic.chosen_step(state.influence, logic.INFLUENCE_STEPS), width=b.inner,
                        enabled=bool(state.colliders))
            self._warnings(b, state)
            if not compact:
                b.gap(10)
                b.paragraph(iface_(PANEL_HINT), 12, kit.MUTED)
                b.gap(6)
                b.buttons([("open_body_jiggle", None, iface_(BODY_JIGGLE), "secondary", True)], align="left")
        return self._footer(b, state, compact)

    def _warnings(self, b, state):
        """What the person must know in every layout, compact too: colliders refused by the last Add Selected, and a
        heavy mesh's cost."""
        if state.refused:
            b.gap(10)
            b.notice(WARN, iface_(CYCLE, names=list_join(state.refused)))
        if state.editing:
            b.gap(10)
            b.notice(WARN, iface_(logic.IN_EDIT_MODE if state.editing_mode == 'EDIT' else logic.IN_OTHER_MODE,
                                  object=state.editing))
        if state.heavy:
            b.gap(10)
            b.paragraph(iface_(HEAVY), 12, kit.MUTED)

    def _footer(self, b, state, compact):
        b.gap(10 if compact else 14)
        # Nothing set up: no Remove, nothing to remove (2.2.0 UI/UX audit, FL-5).
        b.buttons([("done", None, iface_(DONE), "primary", True)],
                  left=[("remove", None, iface_(REMOVE), "destructive", True)] if state.ready else [])
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action == "colliders_open":
            self.expanded = True
        elif action in {"collapse", "expand"}:   # The chevron, or a click on the folded title row.
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == self.drag_action:
            pass   # A press on the title bar without a move: nothing to do.
        elif action in {"show", "strength", "influence", "add_selected", "drop_collider", "open_body_jiggle"}:
            _apply(self.source, action, value, host)
        elif action == "remove":
            if _apply(self.source, "remove", None, host) is not False:   # Refused: stay open to say why.
                host.close("done")
                return
        elif action in {"done", "close", "dismiss"}:
            host.close("done")
            return
        host.redraw()


def _apply(source, action, value, host):
    """The source's change, told the window the card is in now (its Undo step goes there), when it takes one."""
    window = getattr(host, "window", None)
    return source.apply(action, value, window=window() if callable(window) else None)


def summary(state):
    """What a folded card holds, for its title: the Strength step and the colliders (translated; names are data)."""
    if not state.ready:
        return []
    step = dict(logic.STRENGTH_STEPS).get(logic.chosen_step(state.strength, logic.STRENGTH_STEPS))
    return [iface_(step, logic.LEVELS) if step else "", collider_summary(state.colliders) if state.colliders else ""]


def collider_summary(names):
    shown = list(names[:SHOWN_NAMES])
    more = len(names) - len(shown)
    # Names in the language's own list separator and reading order (list_join), the count after them (join: in
    # Arabic a "+2" concatenated after visual text would land on the wrong side).
    return join([list_join(shown), "+%d" % more], " ") if more else list_join(shown)   # i18n: names (data), a count


def on_bodies(state):
    if not state.ready:
        return iface_(NO_BODY)
    shown = list(state.bodies[:SHOWN_NAMES]) + (["…"] if len(state.bodies) > SHOWN_NAMES else [])
    return iface_(ON, names=list_join(shown))


def _label(b, label):
    b.paragraph(iface_(label), 12.5, x=b.pad + 2 * b.s)
    b.gap(4)
