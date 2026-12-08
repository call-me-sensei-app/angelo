# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``Guide`` entry of the agent's feature guide (``feature_guide``) and the placeholders its examples use, shared by
the modules that hold guide entries (``feature_guide``, ``feature_guide_scene``). Model-visible English. No Blender.

A path through the chat bar's + menu is data, never prose: ``Guide.paths`` holds each as a tuple of the menu's drawn
labels (a tuple of labels at one step: alternatives, written "A / B"), and ``reach`` names it by its place, "§1" for
the first: "Chat bar §1 or F3 > Camera Look". The text people read is rendered from both ("Chat bar + menu > Create >
Render > Camera Look or F3 > Camera Look"), so ``test_native_feature_reach_paths`` checks the tuples themselves against
the menu, with nothing to parse.
"""

import re
from dataclasses import dataclass, field

MENU = "+ menu > "
_PLACE = re.compile(r"§(\d+)")


def render_path(path):
    """A path's text: "+ menu > " and its steps by " > ", alternatives at a step by " / "."""
    return MENU + " > ".join(" / ".join(step) if isinstance(step, tuple) else step for step in path)


def render_reach(reach, paths):
    """``reach`` with each "§n" replaced by the text of ``paths[n - 1]``; a place with no path, or a path no place
    names, is an error in the entry."""
    return render_with_spans(reach, paths)[0]


def render_with_spans(reach, paths):
    """(``render_reach``'s text, each path's (start, end) in it, in path order): where substitution put it."""
    places = [int(found) for found in _PLACE.findall(reach)]
    if sorted(places) != list(range(1, len(paths) + 1)):
        raise ValueError("a reach names its paths §1..§%d exactly once each, not %s" % (len(paths), sorted(places)))
    out, spans, last = [], {}, 0
    for found in _PLACE.finditer(reach):
        out.append(reach[last:found.start()])
        at = sum(map(len, out))
        rendered = render_path(paths[int(found.group(1)) - 1])
        out.append(rendered)
        spans[int(found.group(1)) - 1] = (at, at + len(rendered))
        last = found.end()
    out.append(reach[last:])
    return "".join(out), tuple(spans[index] for index in range(len(paths)))


@dataclass(frozen=True)
class Guide:
    id: str
    name: str
    what: str           # What it does, one or two sentences.
    reach: str          # Where the person finds it, by the labels they see (English; relayed in their language).
    agent: str          # How the agent turns it on or uses it.
    menu: tuple = ()    # chat_destinations feature ids that reach it.
    doc: str = ""       # Its contract: doc/angelo/<doc>.rst.
    requires: tuple = ()   # Operator idnames that must be registered for the entry to be offered.
    suggest: str = ""   # When to recommend it unasked.
    heading: str = ""   # Its section in the people's guide (doc/angelo/features.rst); not sent to the model.
    examples: tuple = ()   # Calls as the agent makes them: {"tool", "arguments"} or {"operation"} of a program;
    # test_native_feature_guide validates each with the tool's own validator, so the guide can't teach a refused call.
    instead_of: tuple = ()   # Action kinds whose work this feature does as a whole: an ACTIONS lookup naming one of them
    # answers with a see_also line pointing here (feature_guide.see_also), so a feature is visible where its work is.
    # Only deferred kinds (a kind exact in a plan is never looked up), one feature per kind; test_native_feature_guide.
    paths: tuple = ()   # The + menu paths ``reach`` names as "§1", "§2"...: tuples of drawn labels (module docstring).

    path_spans: tuple = field(default=(), compare=False, repr=False)   # Set here: each path's place in reach.

    def __post_init__(self):
        text, spans = render_with_spans(self.reach, self.paths)
        object.__setattr__(self, "reach", text)   # The text people read.
        object.__setattr__(self, "path_spans", spans)


U = "123e4567-e89b-42d3-a456-426614174000"   # Example ids and handles: placeholders the note says to replace.
H = "scn:" + "a" * 32 + ":1"
