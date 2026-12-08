# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An open list's keys, for every host that lays cards out with the kit (``card_host`` over the 3D view and its
overlapping regions, ``providers_page_host``'s sheets in Preferences): one routing rule on ``ui_kit_select.list_key``.

While a list is open it owns the keyboard: a text field still editing stops (its opener was a click elsewhere), the
arrows, Home and End move its lit option, Return or Space act on it as its click does (a grant through the host's own
key arming and ticket), and Escape or Tab closes it (Tab again then moves the focus). Keys the list does not take,
and every key while no list is open, go where they went before. Found by the reviews of
bugfix/v2.3.0-card-list-keys (r1 of a58d486777d)."""

import weakref

from . import ui_kit_select


MODIFIERS = frozenset({'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_ALT', 'RIGHT_ALT', 'OSKEY'})
DISMISSALS = frozenset({"close", "dismiss", "cancel", "done"})   # The kit's own words for leaving a card.


def popover_route(event, plan, ui, card, act, end_editing=None, lands=None, refused=None):
    """Unified host open-picker routing: held-select guard, ``ui_kit_select.popover_key`` (with edit-blur and grant
    arming), and clearing a held pointer press on a non-modifier keyboard press going on to the card."""
    if getattr(event, "value", None) == 'PRESS' and held(plan, ui) and event.type in ui_kit_select.LIST_KEYS:
        return True
    taken = ui_kit_select.popover_key(
        plan, ui, event, act,
        end_editing=(lambda: end_editing(card)) if end_editing is not None else None,
        lands=lands, refused=refused)
    if not taken and getattr(event, "value", None) == 'PRESS' and event.type not in MODIFIERS \
            and not _pointer(event.type):
        ui.pressed = None
        if hasattr(ui, "pressed_select"):
            ui.pressed_select = None
    return taken


def route(event, plan, ui, card, act, end_editing=None, lands=None, refused=None):
    """True when ``event`` was the open list's (``_route``); a key that goes on to the card ends a held press."""
    taken = _route(event, plan, ui, card, act, end_editing, lands, refused)
    if not taken and getattr(event, "value", None) == 'PRESS' and event.type not in MODIFIERS \
            and not _pointer(event.type):   # A key: a wheel notch (sent as a PRESS) never ends the gesture (r11).
        ui.pressed = None   # A key the card acts on ends a held pointer gesture: its release then acts on nothing
                            # (r9: Right moved Decals to the next picture under a held mask row, whose release wrote it).
    return taken


def _pointer(kind):
    """Whether ``kind`` is the pointer's (a button, the wheel, a trackpad or a 3D mouse), not a keyboard key."""
    return kind.endswith("MOUSE") or kind.startswith(("WHEEL", "TRACKPAD", "NDOF", "EVT_TWEAK")) or kind in {
        "MOUSEMOVE", "INBETWEEN_MOUSEMOVE", "MOUSESMARTZOOM", "MOUSEROTATE", "MOUSEPAN", "MOUSEZOOM"}


def _route(event, plan, ui, card, act, end_editing=None, lands=None, refused=None):
    """True when ``event`` was the open list's (the host takes it and redraws); False to go on. While a list is open,
    any key press first ends a field's typing (a field left editing when the list opened would take Backspace); the
    list's keys then act: ``act(action, value)`` runs the card's act in the host's grant scope; ``lands(target)`` and
    ``refused(target)``: the host's key arming for a grant (``card_host_input``)."""
    if getattr(event, "value", None) != 'PRESS':
        return False
    if (opening(plan, ui) or held(plan, ui)) and event.type in ui_kit_select.LIST_KEYS:
        return True   # A list's control just acted and the card is not laid out again yet: its keys wait for it,
                      # never reaching the card's default (Return queued with the opening release ran Make Pixel Art)
                      # or a control of the old layout (Shift+Tab then Return wrote a Decals picture's use).
    if ui_kit_select.open_list(plan, ui) is None:
        return False
    if end_editing is not None:
        end_editing(card)   # The list has the keyboard while it is open.
    result = ui_kit_select.list_key(plan, ui, event.type)
    if result is None:
        return False
    target = result[0]
    if target is not None:
        if lands is not None and not lands(target):
            if refused is not None:
                refused(target)
        else:
            act(target[0], target[1])   # The host's act: the lists open behind this one close with it (acted).
    return True


def _is_plan_ref(ref, plan, _ref_type=weakref.ref, _deref=weakref.ref.__call__):
    """Dereference only an exact ``weakref.ref`` (never an arbitrary callable or subclass planted in ``ui.list_keys``)."""
    return plan is not None and type(ref) is _ref_type and _deref(ref) is plan


def opening(plan, ui):
    """True while ``plan`` is the layout a select's own control acted on (``acted``): the card's next layout shows
    what its click or key did (r6 of a4c43d1e918: a guard held by the press stuck when the release fell outside the
    sheet, and never covered a key opening the list)."""
    lit = getattr(ui, "list_keys", None)
    if type(lit) is not dict:
        return False
    held = lit.get("opening")
    if held is None:
        return False
    if _is_plan_ref(held, plan):
        return True
    lit.pop("opening", None)
    return False


def _retire_rows(plan, lists):
    """The rows of ``lists`` (each closed, chosen in or toggled by this transition) take no more clicks on ``plan``: a
    click queued before the next layout lands on the panel's cover, never on a row of a list already gone (r8: a
    queued click wrote a Decals picture's mask after Escape closed its list). Its cover stays until the redraw."""
    actions = {params.get("action") for params in ui_kit_select.popover_ops(plan) if params.get("list") in lists}
    if actions and isinstance(getattr(plan, "hits", None), list):
        plan.hits[:] = [hit for hit in plan.hits if hit[1] not in actions]


def card_key(card, event, host, plan, ui):
    """``card.key_event(event, host)``, as card hosts dispatch a key to a card (its view's, over a region drawn over
    the view): True when the card took it, and then the plan drawn before is stale (``changed``), since a key the card
    acts on itself can change what that plan's lists were for (Decals' Right; r11, r13). The providers sheet runs
    ``card.key_event`` in its grant ticket instead (``providers_page_actions.sheet_key``) and calls ``changed``
    itself when the sheet took the key."""
    taken = bool(getattr(card, "key_event", None) and card.key_event(event, host))
    changed(plan, ui, taken)
    return taken


def changed(plan, ui, differs):
    """When ``differs`` (the card changed itself since ``plan`` was drawn: it took a key, ``card_key``), ``plan``'s
    lists take nothing more: the open one's keys wait (a stale list: Return and the arrows act on nothing, Tab moves
    the focus) and every list's rows take no click, until the card is laid out again. A row is a choice for what the
    card showed; after Right moved Decals to the next picture, the old row saved its mask to that picture (r11).
    True when it did."""
    if not differs or plan is None:
        return False
    ui_kit_select.stale(plan, ui)
    _retire_rows(plan, {params.get("list") for params in ui_kit_select.popover_ops(plan)})
    return True


def held(plan, ui):
    """True while the pointer holds a press on a list's own control (r7: Return before the release ran Make Pixel
    Art). Read from the host's live press, which every host clears when the gesture ends or leaves its region."""
    pressed = getattr(ui, "pressed", None)
    return pressed is not None and _select(plan, *tuple(pressed)) is not None


def _select(plan, action, value):
    return next((op[3] for op in getattr(plan, "ops", ()) or () if op[0] == "kit" and op[1] == "select"
                 and (op[3].get("action"), op[3].get("value")) == (action, value)), None)


def acted(plan, ui, action, value, act, dismissals=DISMISSALS):
    """Every host calls this as a card's action runs (a click's release, a key, an open list's key), before the card
    acts: one transition for the pointer and the keyboard. After a list's control or one of its options acts, at most
    that one list is open, and any other action of the card (a section collapsed, the card folded, another control)
    closes them all first, as a click beside a dropdown does: every list the card holds open closes through its own
    control (``act``), read from the controls' own state (``card_open``), so a list scrolled out of view, open behind
    the drawn one, or about to lose its control to a collapse never stays open unseen (r7, r8). A select's own control becomes the list the keys drive (``list_keys["active"]``) and guards its keys until
    the card is laid out again (``opening``). A list is closed once per layout: one a queued key or choice already
    closed is never toggled open again from a stale layout (r6, r7)."""
    lit = getattr(ui, "list_keys", None)
    if type(lit) is not dict:
        lit = {}
        if ui is not None:
            ui.list_keys = lit
    dismissing = action in dismissals and not lit.get("closing") and any(
        op[0] == "kit" and op[1] == "select" and op[3].get("card_open") for op in getattr(plan, "ops", ()) or ())
    done = lit.get("acted")
    if not (type(done) is tuple and len(done) == 2 and _is_plan_ref(done[0], plan) and type(done[1]) is set):
        done = lit["acted"] = (weakref.ref(plan), set())
    select = _select(plan, action, value)
    if lit.get("closing"):   # A list this transition closes: counted, nothing more.
        if select is not None:
            done[1].add(select.get("list"))
        return False
    chosen = next((params for params in ui_kit_select.popover_ops(plan) if params.get("action") == action), None)
    ui_kit_select.stale(plan, ui)   # Any action changes the card: the old layout's list takes no more keys (r10:
                                    # Right moved Decals to the next picture, a queued Return chose in the old list).
    keep = select.get("list") if select is not None else None
    if select is not None:
        lit["active"], lit["opening"] = keep, weakref.ref(plan)
        lit["layouts"] = lit.get("layouts", 0) + 1
    if chosen is not None:
        done[1].add(chosen.get("list"))   # A choice closes its own list (the card's act).
    closes = [op[3] for op in getattr(plan, "ops", ()) or () if op[0] == "kit" and op[1] == "select"
              and op[3].get("card_open") and op[3].get("list") not in done[1] and op[3].get("list") != keep]
    if select is not None:
        done[1].add(keep)
    _retire_rows(plan, done[1] | {other.get("list") for other in closes})
    lit["closing"] = True
    try:
        for other in closes:
            if other.get("list") not in done[1]:
                done[1].add(other.get("list"))
                act(other.get("action"), other.get("value"))
    finally:
        lit.pop("closing", None)
    return dismissing   # True: a dismissal only closed the open lists; the host runs nothing more (r9: Cancel with
                        # Palette open discarded Pixel Art's set-up instead of closing the list first).


def moved(plan, ui, target, event=None):
    """The pointer moved onto ``target``: on a row of the open list, that row is the lit one, so the keys go on from
    where the pointer is and draw where it is. Only real motion moves it (Blender's motionless hover refresh never
    takes the row back from the keys: ``input_policy.refresh_move``). True when the lit row changed: the host redraws,
    so the row Return acts on is the row shown."""
    from . import input_policy
    params = ui_kit_select.open_list(plan, ui)
    if params is None or ui is None or target is None or target[0] != params.get("action"):
        return False
    if event is not None and input_policy.refresh_move(event):
        return False
    lit = getattr(ui, "list_keys", None)
    if lit is None:
        lit = ui.list_keys = {}
    key = params.get("list")
    changed = key not in lit or lit[key] != target[1]
    lit[key] = target[1]
    highlights = getattr(ui, "list_highlights", None)
    if highlights is not None and key in highlights:
        highlights[key] = target[1]
    return changed


def pressed(plan, ui, target=None, end_editing=None):
    """A pointer press or release on ``plan``: its open list takes no queued key until the next layout
    (``ui_kit_select.stale``). A press on a select's own control (opening a list) ends a field's typing then, so a key
    queued with it never reaches the field (``end_editing()``). What the control does is ``acted``'s, when it acts."""
    ui_kit_select.stale(plan, ui)
    if target is not None and _select(plan, *tuple(target)) is not None and end_editing is not None:
        end_editing()
