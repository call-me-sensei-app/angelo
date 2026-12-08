# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Helpers of the face card's GUI suite (``test_blender_face_rig_gui``) that need none of its run state: packets on
loopback as a phone app sends them, the scene's meshes, the language and the interface scale, and what the card
covers of the face (card_keep_clear; 2.2.0 UI/UX audit CK-1), its corner layouts judged from before it opens
(``card_corner_qa.watch``, started as this module loads). Split from the suite to keep it under 500 lines."""

import time

import bpy

import card_corner_qa

card_corner_qa.watch()


def frames(*packets, pause=0.0):
    """Packets to the card's port on loopback, as a phone app sends them."""
    import socket
    def run():
        from angelo_agent import face_rig_live as live
        port = live.receiver().port if live.receiver() is not None else 11111
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as phone:
            for packet in packets:
                phone.sendto(packet, ("127.0.0.1", port))
                if pause:
                    time.sleep(pause)
    return run


# Every language or scale change goes through qa_look and comes back to the look the run started in, never to a fixed
# English or 1x: a German or Arabic variant draws its own language in every capture (2.2.0 UI/UX audit).
_LOOKS, _BACK = [], {}


def variant_look(code):
    """The variant's language for the whole run (its starting look: nothing restores it)."""
    import qa_look
    qa_look.apply(language=code)
    _redraw()


def look(language=None, scale=None):
    """A step that changes the language and/or scale until ``look_back``."""
    def run():
        import qa_look
        _LOOKS.append(qa_look.apply(language=language, scale=scale))
        _redraw()
    return run


def look_back():
    """A step that puts back the look before the last ``look`` (``looked_back`` says what it was)."""
    def run():
        import qa_look
        token = _LOOKS.pop()
        _BACK.clear()
        _BACK.update(token["values"])
        qa_look.restore(token)
        _redraw()
    return run


def looked_back(name):
    """``name`` (language, ui_scale) as the last ``look_back`` put it back."""
    return _BACK.get(name)


def narrow(on):
    """A narrow window, as the card lays itself out: the interface at 4x scale leaves the 3D view about 380 points
    wide (the card's own width is 400), then back to the run's own scale."""
    return look(scale=4.0) if on else look_back()


def rows_of(plan):
    """The marker rows in their order, those scrolled out of the card's window too (its Tab order holds them all)."""
    if plan is None:
        return []
    order = [v for a, v in getattr(plan, "focus_order", ()) if a == "select"]
    return order or [v for _r, a, v in plan.hits if a == "select"]


EDGE = 1e-3   # Pixels: the card kit cuts a hit rect at the window's edge exactly (card_kit_section.moved).


def clipped(rect, plan):
    """``rect`` (x, y, w, h; y up) is a scrolled control only partly on screen: the kit cuts a scrolled control's hit
    rect to its window, so it is one inside the window with an edge on the window's and more to scroll that way (after
    one wheel turn a control can show a sub-pixel sliver whose rounded centre misses it). A rect reaching outside the
    window is no scrolled control (the card's header over a folded card's 0.6 px window, kit 658340f57fe): never."""
    x, y, w, h = rect
    for box in (getattr(plan, "scroll", None) or {}).values():
        bx, by, bw, bh = box["rect"]
        if not (bx <= x and x + w <= bx + bw and by <= y and y + h <= by + bh):
            continue
        offset, most = box.get("offset", 0.0), max(0.0, box["content"] - box["visible"])
        if (abs(y - by) < EDGE and offset < most - EDGE) or (abs(y + h - by - bh) < EDGE and offset > EDGE):
            return True   # Cut at the bottom with more below, or at the top with more above.
    return False


def whole(rect, plan):
    """``rect`` lies whole on the card as drawn (``plan.card``) and is no scrolled control cut at its window: what a
    click asserts before it presses, so a looser ``clipped`` can never hide a real clip (v15 delta check)."""
    x, y, w, h = rect
    cx, cy, cw, ch = plan.card
    on_card = cx - EDGE <= x and x + w <= cx + cw + EDGE and cy - EDGE <= y and y + h <= cy + ch + EDGE
    return w > EDGE and h > EDGE and on_card and not clipped(rect, plan)


def _redraw():
    from angelo_agent import card_host
    card_host._redraw()


def mesh_object(name, points, triangles, matrix):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(p) for p in points], [], [tuple(int(i) for i in t) for t in triangles])
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    obj.matrix_world = matrix
    return obj


def covered(shown, plan):
    """The share of the face the drawn card hides (card_keep_clear; 2.2.0 UI/UX audit CK-1), or None off the card."""
    from angelo_agent import card_keep_clear as keep
    if not shown or plan is None:
        return None
    target = (keep.targets_of(shown.screen[1]) or [None])[0]
    return keep.covered(plan.card, target) if target else None


def corner_judgement(shown, plan):
    """The Face Expressions card's corner layouts judged by the rule since it opened (``card_corner_qa.judgement``:
    its corner against the four it had, its fold as it opened, its peek), what it draws being one of them; None off
    the card."""
    if not shown or plan is None:
        return None
    return card_corner_qa.judgement(shown.fold, plan.card)


def opening_respects_face_coverage(after):
    """The card opens in the corner that hides least of the face among those clearest of the overlays, folded exactly
    when open there it would hide more than FOLD_SHARE, and peeks exactly when open it still hides more than
    COVER_LIMIT (card_fold, card_keep_clear; doc/angelo/ui_kit.rst, "Cards that act on objects"), at every scale."""
    judged = after.get("corner_judgement")
    return bool(after["card"] and judged and judged["ok"] and judged["opened_folded"] == after["folded"])


def guessed_first(after):
    """Rows to check (placed by proportion) come before the rows found on the mesh."""
    order = [after["statuses"].get(n) == "GUESSED" for n in after["row_order"]]
    return order == sorted(order, reverse=True)
