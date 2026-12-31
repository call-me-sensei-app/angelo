# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The + menu's glyphs drawn once at any size: a grid row's 32 px tile (``draw_tile``) and the small mark beside a
bar button or a footer link (``small``).

Each glyph is one drawing on a 32-unit square (y up), so a destination looks the same wherever the menu shows it. In
2.2.0 the bar's Attach and Mark up both drew a plain +, and the footer's four links (Folder as context, Rules, Report
a bug, Request a feature) one speech bubble, because those spots drew only the few marks they knew and fell back to a
shared one; ``small`` returns False for a glyph it cannot draw, and test_native_plus_menu_glyphs fails when a bar or
footer destination has no mark of its own, or two shown together look the same.

markup (a picture frame with a ring drawn on it), photo_3d (a photo beside a cube: a photo made a 3D model), workflow
(three steps climbing, the last done: a ready-made run), web_preview (a browser window playing), folder, rules (a page
of lines), bug, idea (a light bulb: a feature request); on the group pages, a family shares a motif, never the whole
glyph: the Rig rows a smaller figure with their own mark (retarget, game, root, clips, ik, ik_fk, markers, twist,
inbetween; the face rows a head: face_expressions, face_controls, face_capture, face_live), the Video rows a
film frame or camera (video_generate, video_shot, video_motion), and Apps and settings' rows team, providers,
approval, forget, snapshot_settings and snapshot_review. Shapes and strokes only: no icon font, nothing mirrored.
"""

import math

from . import ui_tokens


class _Pen:
    """Draws a 32-unit drawing into a ``size`` square at (x, y): ``ink`` for marks, ``paper`` for cut-outs."""

    def __init__(self, view, x, y, size, ink, paper):
        self.view, self.x, self.y, self.k, self.ink, self.paper = view, x, y, size / 32, ink, paper
        self.weight = 0.5 + 0.5 * self.k   # A small mark's strokes stay readable (1.6 at 32 px, 1.2 at 16 px).

    def line(self, ax, ay, bx, by, width=1.6):
        k = self.k
        self.view.stroke(self.x + ax * k, self.y + ay * k, self.x + bx * k, self.y + by * k, self.ink,
                         width * self.weight)

    def box(self, x, y, w, h, r, cut=False):
        k = self.k
        self.view.shape(self.x + x * k, self.y + y * k, w * k, h * k, self.paper if cut else self.ink, r * k)

    def ring(self, cx, cy, rx, ry, width=1.6, steps=16, gap=()):
        """An ellipse of ``steps`` strokes, leaving out the steps in ``gap`` (an opening, never a cut-out shape: a
        cut drawn over the tile is invisible, qa_plus_menu.invisible)."""
        for step in range(steps):
            if step in gap:
                continue
            a0, a1 = math.tau * step / steps, math.tau * (step + 1) / steps
            self.line(cx + rx * math.cos(a0), cy + ry * math.sin(a0), cx + rx * math.cos(a1), cy + ry * math.sin(a1),
                      width)


def _markup(p):
    p.box(7, 9, 18, 14, 3)
    p.box(8.6, 10.6, 14.8, 10.8, 2, cut=True)
    p.ring(19, 18, 4.5, 3.5)


def _lasso_target(p):   # A freehand lasso loop with its knot, trailing cord and centre target dot.
    pts = ((10.5, 13.0), (7.0, 16.5), (7.5, 21.5), (11.5, 25.5), (17.5, 26.5),
           (23.5, 24.5), (25.5, 20.0), (24.0, 15.0), (19.5, 12.5), (14.5, 12.0))
    for a, b in zip(pts, (*pts[1:], pts[0])):
        p.line(*a, *b, 1.6)
    p.box(9.5, 10.0, 3.0, 3.0, 1.5)
    p.line(10.4, 10.0, 7.0, 5.8, 1.6)
    p.line(7.0, 5.8, 13.0, 5.2, 1.6)
    p.box(15.2, 18.0, 2.8, 2.8, 1.4)


def _photo_3d(p):
    p.box(3, 9, 13, 12, 2)
    p.box(4.4, 10.4, 10.2, 9.2, 1.2, cut=True)
    for a, b in (((5.5, 11.5), (9, 16.5)), ((9, 16.5), (11, 14)), ((11, 14), (13.5, 17))):
        p.line(*a, *b, 1.3)
    cx, cy, r = 23.5, 16, 6
    corners = [(cx + r * math.cos(math.radians(90 + 60 * n)), cy + r * math.sin(math.radians(90 + 60 * n)))
               for n in range(6)]
    for n in range(6):
        p.line(*corners[n], *corners[(n + 1) % 6], 1.4)
    for n in (1, 3, 5):   # The near corner's three edges: upper left, bottom, upper right.
        p.line(cx, cy, *corners[n], 1.3)


def _workflow(p):
    for n, (x, y) in enumerate(((5, 6), (12.5, 12.5), (20, 19))):
        p.box(x, y, 7, 7, 2)
        if n < 2:
            p.box(x + 1.5, y + 1.5, 4, 4, 1, cut=True)
    for a, b in (((12, 9.5), (16, 9.5)), ((16, 9.5), (16, 12.5)), ((19.5, 16), (23.5, 16)), ((23.5, 16), (23.5, 19))):
        p.line(*a, *b, 1.4)


def _web_preview(p):
    p.box(5, 7, 22, 18, 3)
    p.box(6.5, 8.5, 19, 12.5, 1.8, cut=True)
    for x in (8, 11, 14):
        p.box(x, 22, 2, 2, 1, cut=True)
    for a, b in (((13.5, 11), (13.5, 18.5)), ((13.5, 18.5), (19.5, 14.75)), ((19.5, 14.75), (13.5, 11))):
        p.line(*a, *b, 1.5)


def _folder(p):
    p.box(5, 19, 10, 5, 2)
    p.box(5, 8, 22, 14, 2.5)
    p.box(6.6, 9.6, 18.8, 10.4, 1.5, cut=True)


def _rules(p):
    p.box(8, 5, 16, 22, 2.5)
    p.box(9.6, 6.6, 12.8, 18.8, 1.5, cut=True)
    for y, w in ((21, 8), (17, 8), (13, 8), (9, 5)):
        p.box(12, y, w, 1.8, 0.9)


def _bug(p):
    for side in (-1, 1):
        for y0, y1 in ((16, 18.5), (13, 13), (10, 7.5)):
            p.line(16 + side * 5, y0, 16 + side * 10, y1, 1.4)
        p.line(16 + side * 2, 24, 16 + side * 4.5, 27, 1.3)
    p.box(10.5, 6, 11, 15, 5.5)
    p.box(12.5, 19.5, 7, 5.5, 2.75)
    p.box(15.3, 7.5, 1.4, 11.5, 0.7, cut=True)


def _idea(p):   # As large as the folder and the bug beside it in the footer (2.2.0: a 7-unit bulb read as a dot).
    p.ring(16, 19, 8.5, 8.5, 1.8, 22)
    p.box(11.5, 6.8, 9, 2.6, 1.3)
    p.box(13, 3, 6, 2.6, 1.3)
    for a, b in (((12.5, 16), (16, 20.5)), ((16, 20.5), (19.5, 16))):
        p.line(*a, *b, 1.5)


def _figure(p):   # The rig family's motif: the Rig group's figure, smaller, at the left; each row's mark beside it.
    from .skeleton_menu import draw_glyph
    draw_glyph(p.view, p.x - 1 * p.k, p.y + 2 * p.k, 24 * p.k, p.ink)


def _arrow(p, ax, ay, bx, by, head=3.2):
    p.line(ax, ay, bx, by)
    dx, dy = bx - ax, by - ay
    n = math.hypot(dx, dy) or 1
    ux, uy = dx / n, dy / n
    for side in (-1, 1):
        p.line(bx, by, bx - head * (ux - side * 0.8 * uy), by - head * (uy + side * 0.8 * ux))


def _turning_ring(p, cx, cy, rx, ry, steps, gap, width=1.6, head=3.2):
    """A ring that turns back: open at the steps in ``gap``, its arrow on the step just before the opening, pointing
    into it. That step is left out of the ring, so the arrow's shaft is never drawn over the rim (an arrow retracing
    a drawn stroke adds no pixels: qa_plus_menu.invisible)."""
    at = lambda step: (cx + rx * math.cos(math.tau * step / steps), cy + ry * math.sin(math.tau * step / steps))  # noqa
    first = min(gap)
    p.ring(cx, cy, rx, ry, width, steps, gap=tuple(gap) + (first - 1,))
    _arrow(p, *at(first - 1), *at(first), head)


def _rig_retarget(p):   # Animation copied across: arrows both ways.
    _figure(p)
    _arrow(p, 19.5, 25, 29.5, 25)
    _arrow(p, 29.5, 19, 19.5, 19)


def _rig_game(p):   # A game rig: a gamepad.
    _figure(p)
    p.box(18.5, 18.5, 12, 8, 4)
    for x in (20.6, 26.4):
        p.box(x, 21.5, 2, 2, 1, cut=True)


def _rig_root(p):   # Root motion: the hips' travel along the ground.
    _figure(p)
    _arrow(p, 5, 2.5, 29, 2.5, 2.6)


def _rig_clips(p):   # Clips: three frames in a row.
    _figure(p)
    for x in (18.5, 22.7, 26.9):
        p.box(x, 19, 3.4, 7, 1)


def _rig_ik(p):   # IK controls: a target at the hand.
    _figure(p)
    p.ring(25, 22.5, 5, 5)
    p.box(23.8, 21.3, 2.4, 2.4, 1.2)


def _rig_ik_fk(p):   # IK/FK: a switch.
    _figure(p)
    p.box(18.5, 19, 12, 7, 3.5)
    p.box(24.2, 20.2, 4.6, 4.6, 2.3, cut=True)


def _rig_markers(p):   # Rig from Markers: three joint markers on a line (the rows 2.2.0 added share the motif too).
    _figure(p)
    p.line(19.5, 19.5, 28.5, 26.5, 1.2)
    for x, y in ((18.5, 18.5), (22.7, 21.8), (26.9, 25.1)):
        p.box(x, y, 3, 3, 1.5)


def _rig_twist(p):   # Twist limits: a turn about the bone's own length, its arrow at the end.
    _figure(p)
    p.line(24.5, 16.5, 24.5, 29, 1.4)
    _turning_ring(p, 24.5, 22.5, 5.5, 2.6, 16, (3, 4, 5), head=2.4)


def _rig_pose(p):   # Pose Body: the figure reaching toward a target mark.
    _figure(p)
    p.ring(24.5, 23.5, 4.2, 4.2, 1.4)
    p.box(23.5, 22.5, 2, 2, 1)


def _rig_inbetween(p):   # In-between: two key poses, the filled motion between them.
    _figure(p)
    for x in (18.5, 27.1):
        p.box(x, 21, 3.6, 3.6, 0.8)
    for x in (22.8, 24.6):
        p.box(x, 22.2, 1.2, 1.2, 0.6)


def _face(p, eyes=True):   # The face family's mark: a head beside the figure.
    p.ring(24.5, 22.5, 5.5, 6, 1.5)
    if eyes:
        for x in (22.6, 26.4):
            p.box(x - 0.8, 23.5, 1.6, 1.6, 0.8)


def _face_expressions(p):   # Face Expressions: a smiling face.
    _figure(p)
    _face(p)
    p.line(22.3, 20.8, 24.5, 19.6, 1.2)
    p.line(24.5, 19.6, 26.7, 20.8, 1.2)


def _face_controls(p):   # Face Controls: a face's board, two sliders.
    _figure(p)
    p.box(18.5, 17.5, 12, 11, 2)
    for y, knob in ((20.5, 21.5), (25, 26)):
        p.box(20, y, 9, 1.6, 0.8, cut=True)
        p.box(knob, y - 1.2, 3, 4, 1.2, cut=True)


def _face_capture(p):   # Face Capture: a face inside a frame's corners (a recorded take).
    _figure(p)
    _face(p)
    for cx, cy, sx, sy in ((18, 15.5, 1, 1), (31, 15.5, -1, 1), (18, 29.5, 1, -1), (31, 29.5, -1, -1)):
        p.line(cx, cy, cx + 2.6 * sx, cy, 1.2)
        p.line(cx, cy, cx, cy + 2.6 * sy, 1.2)


def _face_live(p):   # Live Face Capture: a phone, a face on its screen.
    _figure(p)
    p.box(20, 15.5, 9.5, 15, 2)
    p.box(21.2, 17.5, 7.1, 11.5, 1.2, cut=True)
    p.ring(24.75, 23.2, 2.6, 3, 1.2, 12)


def _film(p, x0=5, y0=8, x1=27, y1=24):   # The video family's motif: a film frame with sprockets.
    for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        p.line(*a, *b)
    for n in range(4):
        x = x0 + (x1 - x0) * (n + 0.5) / 4 - 1
        p.box(x, y0 - 3.5, 2, 2, 1)
        p.box(x, y1 + 1.5, 2, 2, 1)


def _video_generate(p):   # Generate a clip: a spark inside the frame.
    _film(p)
    points = [(16, 10.5), (17.4, 14.6), (21.5, 16), (17.4, 17.4), (16, 21.5), (14.6, 17.4), (10.5, 16), (14.6, 14.6)]
    for n, a in enumerate(points):
        p.line(*a, *points[(n + 1) % len(points)], 1.4)


def _camera(p, x, y, w, h):
    p.box(x, y, w, h, 2)
    p.box(x + 1.5, y + 1.5, w - 3, h - 3, 1.2, cut=True)
    for a, b in (((x + w, y + h / 2), (x + w + 6, y + h - 1)), ((x + w + 6, y + h - 1), (x + w + 6, y + 1)),
                 ((x + w + 6, y + 1), (x + w, y + h / 2))):
        p.line(*a, *b, 1.4)


def _video_shot(p):   # Video from this shot: a camera playing.
    _camera(p, 4, 9, 17, 14)
    for a, b in (((10, 12.5), (10, 19.5)), ((10, 19.5), (15.5, 16)), ((15.5, 16), (10, 12.5))):
        p.line(*a, *b, 1.4)


def _video_motion(p):   # Video from this camera move: a camera on its dashed path.
    _camera(p, 12, 16, 12, 10)
    for n in range(4):
        t0, t1 = n / 4, (n + 0.55) / 4
        point = lambda t: (4 + 8 * t, 4 + 12 * t * t)   # noqa: E731
        p.line(*point(t0), *point(t1), 1.4)


def _team(p):   # Sign in to a team: two people.
    for x in (6.5, 15.5):
        p.box(x + 2.5, 17.5, 5.5, 5.5, 2.75)
        p.box(x, 7, 10.5, 8.5, 4)
    p.box(14.3, 7, 1.4, 8.5, 0.7, cut=True)


def _providers(p):   # AI providers: a chip with its pins.
    p.box(9, 9, 14, 14, 3)
    p.box(10.8, 10.8, 10.4, 10.4, 2, cut=True)
    p.box(13.5, 13.5, 5, 5, 1.2)
    for k in (12.5, 16, 19.5):
        p.line(k, 5, k, 9, 1.3)
        p.line(k, 23, k, 27, 1.3)
        p.line(5, k, 9, k, 1.3)
        p.line(23, k, 27, k, 1.3)


def _approval(p):   # Approval policy: a shield with a check.
    outline = [(16, 27), (25, 23.5), (25, 15), (16, 5), (7, 15), (7, 23.5)]
    for n, a in enumerate(outline):
        p.line(*a, *outline[(n + 1) % len(outline)])
    for a, b in (((11.5, 16), (14.8, 12.8)), ((14.8, 12.8), (20.5, 19.5))):
        p.line(*a, *b, 1.8)


def _forget(p):   # Forget agent changes in a folder: a folder with a cross.
    _folder(p)
    for a, b in (((13, 11.5), (19, 17.5)), ((19, 11.5), (13, 17.5))):
        p.line(*a, *b, 1.6)


def _snapshot_settings(p):   # Snapshots: a clock whose rim turns back, an arrow at the end of its opening.
    _turning_ring(p, 16, 16, 9, 9, 20, (8, 9))   # Its arrow on 126-144 degrees, as before, now the rim's own end.
    p.line(16, 16, 16, 21.5, 1.6)
    p.line(16, 16, 20, 13.5, 1.6)


def _snapshot_review(p):   # Review snapshots: kept pictures, one over the other.
    for n, (x, y) in enumerate(((5, 5), (9, 9), (13, 13))):
        p.box(x, y, 14, 12, 2)
        p.box(x + 1.5, y + 1.5, 11, 9, 1.2, cut=True)
    for a, b in (((15.5, 16), (19, 20.5)), ((19, 20.5), (21, 18)), ((21, 18), (24, 22))):
        p.line(*a, *b, 1.2)


def _render_tools(p):   # An image with a horizon and a light.
    p.box(5, 7, 22, 18, 3)
    p.box(6.6, 8.6, 18.8, 14.8, 1.5, cut=True)
    p.box(19, 17, 4, 4, 2)
    p.line(7, 10, 13, 17)
    p.line(13, 17, 20, 9)


def _model_tools(p):   # The visible edges of a cube.
    corners = ((16, 27), (25, 22), (25, 11), (16, 6), (7, 11), (7, 22))
    for a, b in zip(corners, (*corners[1:], corners[0])):
        p.line(*a, *b)
    for end in (1, 3, 5):
        p.line(16, 17, *corners[end])


def _rig_tools(p):   # Joint hierarchy.
    for x, y in ((16, 23), (9, 10), (23, 10)):
        p.box(x - 2.5, y - 2.5, 5, 5, 2.5)
    for a, b in (((16, 21), (16, 16)), ((9, 16), (23, 16)), ((9, 16), (9, 12)), ((23, 16), (23, 12))):
        p.line(*a, *b)


def _inspect_tools(p):
    p.ring(13, 19, 7, 7)
    p.line(18, 14, 26, 6, 2.2)


def _app_settings(p):
    for x, y in ((7, 7), (17, 7), (7, 17), (17, 17)):
        p.box(x, y, 8, 8, 2)


def _inherit_chat(p):   # A chat bubble handing context forward into a new bubble.
    p.box(4.5, 13.5, 14, 11, 3)
    p.box(6.1, 15.1, 10.8, 7.8, 1.8, cut=True)
    p.box(13.5, 7.5, 14, 11, 3)
    p.box(15.1, 9.1, 10.8, 7.8, 1.8, cut=True)
    p.line(17.5, 13, 23.5, 13, 1.5)
    p.line(21, 15.5, 23.5, 13, 1.5)
    p.line(21, 10.5, 23.5, 13, 1.5)


DRAWINGS = {"markup": _markup, "lasso_target": _lasso_target, "photo_3d": _photo_3d, "workflow": _workflow,
            "web_preview": _web_preview,
            "folder": _folder, "rules": _rules, "bug": _bug, "idea": _idea,
            "rig_retarget": _rig_retarget, "rig_game": _rig_game, "rig_root": _rig_root, "rig_clips": _rig_clips,
            "rig_ik": _rig_ik, "rig_ik_fk": _rig_ik_fk,
            "rig_markers": _rig_markers, "rig_pose": _rig_pose, "rig_twist": _rig_twist,
            "rig_inbetween": _rig_inbetween, "face_expressions": _face_expressions, "face_controls": _face_controls,
            "face_capture": _face_capture, "face_live": _face_live,
            "video_generate": _video_generate, "video_shot": _video_shot,
            "video_motion": _video_motion, "team": _team, "providers": _providers, "approval": _approval,
            "forget": _forget, "snapshot_settings": _snapshot_settings, "snapshot_review": _snapshot_review,
            "inherit_chat": _inherit_chat,
            "render_tools": _render_tools, "model_tools": _model_tools, "rig_tools": _rig_tools,
            "inspect_tools": _inspect_tools, "app_settings": _app_settings}

SMALL = 18   # A small mark's square: a footer link's icon room (chat_add_layout.LINK_ICON), a bar button's mark.


def draw_tile(view, glyph, tx, ty):
    """A grid row's 32 px tile for ``glyph`` (False when it is not one of these, so the caller draws its own)."""
    drawing = DRAWINGS.get(glyph)
    if drawing is None:
        return False
    from .chat_add_menu import opening
    view.shape(tx, ty, 32, 32, ui_tokens.TEAL_SOFT, 8)
    drawing(_Pen(view, tx, ty, 32, ui_tokens.TEAL, opening()))
    return True


def small(view, glyph, x, y, paper):
    """``glyph``'s mark in the ``SMALL`` square at (x, y) over ``paper`` (the colour behind it, for cut-outs): a bar
    button's or a footer link's. False when ``glyph`` has no small mark (the caller must not stand in a shared one)."""
    teal, cx, cy = ui_tokens.TEAL, x + SMALL / 2, y + SMALL / 2
    if glyph == "attach":   # Image or file…: the + of adding something to the message.
        view.icon("plus", cx, cy, ui_tokens.TEXT)
    elif glyph == "goal":   # A target: a ring and a centre.
        view.shape(cx - 7, cy - 7, 14, 14, teal, 7)
        view.shape(cx - 5.4, cy - 5.4, 10.8, 10.8, paper, 5.4)
        view.shape(cx - 2.5, cy - 2.5, 5, 5, teal, 2.5)
    elif glyph == "markup":   # Mark up: the tile's framed picture with its ring, sized to sit with Goal and Plan (the
        view.shape(cx - 7, cy - 5.5, 14, 11, teal, 2.5)    # tile's drawing at 18 px came out 10 px wide).
        view.shape(cx - 5.6, cy - 4.1, 11.2, 8.2, paper, 1.5)
        for step in range(14):
            a0, a1 = math.tau * step / 14, math.tau * (step + 1) / 14
            view.stroke(cx + 1.6 + 3.2 * math.cos(a0), cy + 0.2 + 2.4 * math.sin(a0), cx + 1.6 + 3.2 * math.cos(a1),
                        cy + 0.2 + 2.4 * math.sin(a1), teal, 1.3)
    elif glyph == "plan":   # Plan first: a short checklist, as its tile's.
        for row in (-1, 0, 1):
            view.shape(cx - 7, cy - 1.5 + row * 5, 3, 3, teal, 1.5)
            view.shape(cx - 2, cy - 1 + row * 5, 9, 2, teal, 1)
    elif glyph == "learn":   # An open book: two pages at the spine, rimmed as the bubbles are.
        for px in (x + 2, x + 9.5):
            view.shape(px, y + 4, 6.5, 11, teal, 1.5)
            view.shape(px + 1.4, y + 5.4, 3.7, 8.2, paper, 0.8)
    elif glyph == "more":   # Three dots: the footer's links folded into one (More).
        for dx in (2.5, 7.5, 12.5):
            view.shape(x + dx, y + 8, 3.5, 3.5, teal, 1.75)
    elif glyph == "feedback":   # A speech bubble: a teal rim, the popover inside, its tail at the lower left.
        view.shape(x + 2, y + 5, 14, 10, teal, 3.5)
        view.shape(x + 3.5, y + 6.5, 11, 7, paper, 2.2)
        view.stroke(x + 5, y + 5.5, x + 3.5, y + 1.5, teal, 1.4)
        view.stroke(x + 3.5, y + 1.5, x + 8.5, y + 5.5, teal, 1.4)
    elif glyph in DRAWINGS:
        DRAWINGS[glyph](_Pen(view, x, y, SMALL, teal, paper))
    else:
        return False
    return True
