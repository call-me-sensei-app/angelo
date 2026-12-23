# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A press never lands on a connection control that only just moved under the pointer.

Connect offers arrive from threads (the Antigravity CLI search, the Claude Code and Codex sign-in checks) after a
surface has painted, and a note that wraps longer, a section that appears or an offer that goes away moves the rows
too. A press aimed at "Connect ChatGPT" in a small chat landed on "Connect Gemini", which had just taken its place,
and opened a real Google sign-in (2.2.0 cut blocker, plan_card_states_gui@small). The rule, for every surface that
lays out such controls: each rendered region keeps a ``Tracker`` of where its connection controls were painted
(``drawn``, called with the region's final hits after each layout). When one of them moved, appeared or went away,
for whatever reason, the rectangles it left and took are unsettled for ``SETTLE`` seconds, and a press inside one
lands on nothing (``lands``). A press that went down keeps its own target: each surface fires on release only when
the same control (its action and value) is still under the pointer (``chat_hit_testing.release_active``,
``providers_page_host``), so a press fires the control it started on, or nothing. Keys activate the focused control
by its identity (``canvas_focus``), never a place.

A refused press is the surface's: it and its release reach nothing beneath (2.2.0 audit P1-10).

Stated limits (2.2.0; the person's own changes are told apart in 2.3.0): the rule does not know who moved a control,
so a control the person's own action moved or revealed is unsettled too. A click within ``SETTLE`` after opening the
connection sheet's Provider dropdown, switching Subscription and API key, expanding Advanced, the ⋯ menu's Remove
step, or a scroll step of theirs, on a connection control it moved, lands on nothing and must be made again. The page's
history also stays across a closed and reopened page (its first paint can unsettle what changed meanwhile). In the
chat, a refused press owns its gesture until its own release, a new press, an overlay that reports taking the release,
or the window losing focus: if Escape, a focus change or a scroll comes between the press and the release, that
release is still the chat's (consumed), where 6434e7ca097 could pass it on. 2.3.0 settles release semantics with the
full design.

Nothing is held back or hidden: late rows show as soon as they arrive. Pure Python (no ``bpy``).
"""

import time

SETTLE = 0.6   # Seconds a moved connection control's old and new places take no press.
# The connection controls each surface tracks: what starts a connection or a sign-in, and what sits among them.
CHAT = frozenset({"welcome_connect", "welcome_api_key", "welcome_team", "welcome_reconnect", "welcome_cancel",
                  "welcome_team_cancel", "welcome_reconnect_cancel", "welcome_switch"})
AI_PROVIDERS = frozenset({"connect_opencode", "connect_acp_harness", "quick_connect", "quick_connect_cancel", "dismiss_suggestion", "add",
                          "reconnect", "enable", "edit", "team_sign_in",
                          "team_sign_out", "team_cancel", "endpoint_key", "endpoint_test", "personal_endpoint",
                          "personal_endpoint_test", "mcp_connect", "mcp_disconnect", "mcp_copy",
                          "mcp_disable_addon", "mcp_switch_addon", "fab_connect",
                          "fab_reconnect", "fab_disconnect", "menu"})
EVERY = None   # A connection's own surface (its ⋯ menu, the connection sheet): every control it draws.


class Tracker:
    """One rendered region's connection controls, as last painted, and the places that changed lately."""

    def __init__(self, actions):
        self.actions = actions
        self.painted = None   # {(action, value): rect} at the last paint, None before the first
        self.unsettled = []   # [(rect, until)]

    def drawn(self, hits, now=None):
        """Record the region's hits ``[(rect, action, value)]`` as just painted."""
        now = time.monotonic() if now is None else now
        placed = {}   # Every painted instance: the same control can be drawn twice (a notice and the reconnect row).
        for rect, action, value in hits:
            if self.actions is None or action in self.actions:
                placed.setdefault((action, value), []).append(tuple(rect))
        placed = {control: sorted(rects) for control, rects in placed.items()}
        if self.painted is not None:
            changed = []
            for control, rects in placed.items():
                before = self.painted.get(control, [])
                if before != rects:   # Moved (both places), or appeared where something else may have been.
                    changed += [rect for rect in rects if rect not in before] + [r for r in before if r not in rects]
            for control, rects in self.painted.items():
                if control not in placed:   # Went away.
                    changed += rects
            self.unsettled = [(rect, until) for rect, until in self.unsettled if until > now]
            self.unsettled += [(rect, now + SETTLE) for rect in changed]
        self.painted = placed

    def lands(self, x, y, now=None, action=None):
        """Whether a press at (x, y) on ``action`` may land: no connection control moved into or out of that place
        lately. Only a tracked control is held back (``action`` None: any); an ordinary control drawn where a row just
        left keeps its click."""
        if action is not None and self.actions is not None and action not in self.actions:
            return True
        now = time.monotonic() if now is None else now
        return not any(until > now and _inside(rect, x, y) for rect, until in self.unsettled)


def _inside(rect, x, y):
    return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def tracker(holder, actions):
    """The ``Tracker`` a region's state keeps (a dict, or an object such as ``card_kit.UiState``)."""
    if isinstance(holder, dict):
        found = holder.get("connect_settle")
        if found is None:
            found = holder["connect_settle"] = Tracker(actions)
        return found
    found = getattr(holder, "connect_settle", None)
    if found is None:
        found = Tracker(actions)
        holder.connect_settle = found
    return found
