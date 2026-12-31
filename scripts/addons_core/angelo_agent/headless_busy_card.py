# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's launch asks about a hidden session that hasn't come up: a modal card (``card_host``).

Shown by ``headless_window_busy`` when the person opens Angelo while Angelo works for a connected app without its
window: first while that work is asked to come up (revealing, with Quit This Launch), then, if it doesn't within
``headless_window_lock.REVEAL_SECONDS``, to choose (busy: End That Work or Quit This Launch), or only to be told when
this launch can't reach it or can't verify it (Quit This Launch). Phases: revealing, ask, ending (End That Work was
chosen: the work stops and saves beside its file first) and failed (it couldn't be ended).

Escape and Return with nothing focused are Quit This Launch: the launch leaves the work running, as the platform
dialog's default button did. End That Work takes a click or Tab then Return/Space: a stray key never ends someone's
work. The card covers the whole 3D view, which fills the window: nothing behind it belongs to this launch yet.
"""

import sys

from . import card_kit as kit, headless_window_lock
from .ui_text import iface_, n_

ASK, ENDING, FAILED, REVEALING = "ask", "ending", "failed", "revealing"
TITLE = n_("Angelo is working for {app}")
REVEALING_TITLE = n_("Bringing up Angelo's work for {app}")
REVEALING_BODY = n_("Angelo is working for {app} without its window. Its window comes up here in a moment.")
ENDING_TITLE = n_("Ending that work")
ENDING_BODY = n_("Angelo stops it and saves it beside its file first. This can take up to a minute.")
FAILED_TITLE = n_("That work could not be ended")
FAILED_BODY = n_("Angelo is still working for {app}. Quit this launch, wait a moment, then open Angelo again.")
# The texts the platform dialog has shown since 2.0.1 (headless_window_lock.ask): the card says the same.
BUSY_BODY = n_("Angelo is busy working for {app} without its window and hasn't come up yet. End that work now (it "
               "stops and saves first), or quit this launch and leave it running?")
HELD_BODY_WINDOWS = n_("Angelo is working for {app} without its window, and this launch can't reach it. End it in Task "
                       "Manager, or wait for it to finish, then open Angelo again.")
HELD_BODY_MAC = n_("Angelo is working for {app} without its window, and this launch can't reach it. Quit it from "
                   "Activity Monitor, or wait for it to finish, then open Angelo again.")
AN_APP = n_("an app")
END, QUIT = headless_window_lock.END_LABEL, headless_window_lock.QUIT_LABEL   # The platform dialog's too.
WIDTH = 560


class BusyCard(kit.BaseCard):
    kind, modal, priority = "headless_busy", True, 200   # First: nothing else starts until it's answered.
    cancel_action = default_action = "quit"
    retry_when_lost = True

    def __init__(self, app, busy, actions, platform=None, backdrop=None):
        """``actions`` provides ``quit()`` and ``end()``; ``backdrop`` paints the 3D view under the card."""
        self.app, self.busy, self.actions = app, busy, actions
        self._backdrop = tuple(backdrop) if backdrop is not None else None
        self.platform = platform or sys.platform
        self.phase = ASK
        self._version = 0
        self.laid_out = False   # Once card_host's draw laid it out (headless_window_busy falls back while it isn't).

    @property
    def backdrop(self):
        return self._backdrop if self._backdrop is not None else kit.CANVAS

    @property
    def animated(self):
        return self.phase in (ENDING, REVEALING)

    def version(self):
        return (self._version, self.phase)

    def target_area(self, window):
        """The window's largest 3D view, whichever screen shows it: the one filling the window is a temporary
        screen, which ``card_host``'s default choice of window leaves out."""
        from . import live_windows
        areas = [area for area in live_windows.areas(window) if area.type == 'VIEW_3D']
        return max(areas, key=lambda area: area.width * area.height, default=None)

    def set_phase(self, phase):
        self.phase = phase
        self._version += 1

    def _name(self):
        from .external_app_names import display_name   # "Claude Code", never its label "claude-code".
        return display_name(self.app) or iface_(AN_APP)

    def headline(self, phase=None):
        """``(title, body)`` as the card shows them now (or in ``phase``)."""
        app, phase = self._name(), phase or self.phase
        if phase == ENDING:
            return iface_(ENDING_TITLE), iface_(ENDING_BODY)
        if phase == REVEALING:
            return iface_(REVEALING_TITLE, app=app), iface_(REVEALING_BODY, app=app)
        if phase == FAILED:
            return iface_(FAILED_TITLE), iface_(FAILED_BODY, app=app)
        held = HELD_BODY_WINDOWS if self.platform == "win32" else HELD_BODY_MAC
        return iface_(TITLE, app=app), iface_(BUSY_BODY if self.busy else held, app=app)

    def buttons(self, phase=None):
        """``[(action, label, style)]`` right to left as read: Quit is the primary, safe answer."""
        phase = phase or self.phase
        if phase == ENDING:
            return []
        if phase == ASK and self.busy:
            return [("end", iface_(END), "secondary"), ("quit", iface_(QUIT), "primary")]
        return [("quit", iface_(QUIT), "primary")]

    def _fill(self, view, size, width, ui, phase):
        b = kit.Builder(view, size, width, ui, padding=28)
        width = b.width   # A side strip over the view may narrow it (card_room).
        icon_x, text_x = b.pad, b.pad + 56 * size
        text_w = width - text_x - b.pad
        if phase in (ENDING, REVEALING):
            b.spinner(icon_x + 22 * size, b.y + 22 * size, 14)
        else:
            b.icon("alert", icon_x, b.y, 44)
        top = b.y
        title, body = self.headline(phase)
        b.paragraph(title, 22, kit.TEXT, x=text_x, width=text_w, leading=1.25)
        b.paragraph(body, 14, kit.MUTED, x=text_x, width=text_w, leading=1.5)
        b.y = max(b.y, top + 44 * size)
        specs = [(action, None, label, style, True) for action, label, style in self.buttons(phase)]
        if specs:
            b.gap(16)
            b.buttons(specs)
        return b

    def layout(self, view, region_w, region_h, scale, ui):
        self.laid_out = True
        # One place for every state (2.2.0 audit MW-8): the card is centred, at the size it fits, as it first asks;
        # Ending and could-not-end keep that size and that top rather than jumping by the change in their height.
        def plan(size, phase=None):
            width = min(WIDTH * size, region_w - 40 * size)
            b = self._fill(view, size, width, ui, phase or self.phase)
            asked = b.height() if (phase or self.phase) == ASK else self._fill(view, size, width, ui, ASK).height()
            margin = 10 * b.s   # Only a state that would leave the region's bottom moves up, as far as it must.
            top_y = min(max((region_h + asked) / 2, b.height() + margin), region_h - margin)
            placed = b.place((region_w - b.width) / 2, top_y, True, (region_w, region_h))
            backdrop = ("screen", ("shape", (0, 0, region_w, region_h), self.backdrop, 0))   # RTL-exempt opaque backdrop.
            placed.ops.insert(0, backdrop)
            return placed
        asking = kit.fit(lambda size: plan(size, ASK), region_w, region_h, scale)
        if self.phase == ASK:
            return asking
        placed = plan(asking.scale)
        if placed.card[3] <= region_h - 24 * placed.scale:
            return placed
        return kit.fit(plan, region_w, region_h, asking.scale)

    def act(self, action, value, host):
        if action == "quit" and self.phase != ENDING:   # While revealing too: the reveal is withdrawn.
            self.actions.quit()
        elif action == "end" and self.phase == ASK and self.busy:
            self.set_phase(ENDING)
            self.actions.end()
        self._version += 1
