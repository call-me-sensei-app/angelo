# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Overlay release handoffs for the simulated window events in test_blender_composer_gui."""


def transcript_overlay_release(suite, kind):
    """An open overlay consumes the release at its own button."""
    import bpy
    import qa_hit
    from angelo_agent import card_host, chat_view, intro, live_windows, markup_overlay, update_card

    controller = suite.controller()
    messages = controller.state["messages"]
    original = list(messages)
    attachments = list(controller.attachments)
    window = suite.window()
    source = "Lamp guide" if kind == "welcome" else "Range before the overlay"
    url = "https://example.invalid/lamp"
    code = "warm_lamp = True"
    manager = bpy.context.window_manager
    clipboard = manager.clipboard
    sentinel = "overlay release clipboard sentinel"
    opened, dispatch = [], chat_view.dispatch_action
    actions = []
    card = update_card.NoticeCard("info", "Pointer test", "Release over this notice.",
                                  on_action=lambda action, _: actions.append(action))

    def overlay_state():
        if kind == "notice":
            shown = card_host._active
            return (shown.area, shown.plan, shown.ui.pressed) if shown and shown.card is card else (None, None, None)
        elif kind == "picture":
            shown = markup_overlay.current()
            return (shown.area, shown.plan, shown.ui["pressed"]) if shown else (None, None, None)
        return intro._open.get("area"), intro._open.get("plan"), intro._open.get("pressed")

    def still_open():
        return overlay_state()[1] is not None and not actions

    def copy_hit():
        return next((rect for rect, action, value in suite.view_state().get("hits", ())
                     if (action, value) == ("copy", code)), None)

    def record_link(context, controller, action, value):
        if action == "url":
            opened.append(value)
        else:
            dispatch(context, controller, action, value)

    try:
        chat_view.dispatch_action = record_link
        code_block = f"~~~\n{code}\n~~~"
        if kind == "welcome":
            messages[:] = [{"role": "assistant", "text": f"[{source}]({url})\n\n{code_block}"}]
        else:
            messages[:] = [{"role": "user", "text": source}, {"role": "assistant", "text": code_block}]
        controller.version += 1
        if kind == "notice":
            # A card an earlier step left open (a modal one: the connection sheet the chat's "Use an API key" row
            # opens) keeps the notice queued behind it (card_host.request): closed first, as a person closes it,
            # and named, so a stray click that opened it shows (b6edc4dae33 recheck2: connection_sheet).
            if (left := card_host.active_card()) is not None:
                suite.state.setdefault("cards_closed_before_overlay", []).append(left.kind)
                card_host.close("closed")
            card_host.request(card)
            card_host.pump(lambda: True)
        else:
            with bpy.context.temp_override(window=window):
                result = bpy.ops.angelo.markup_picture('INVOKE_DEFAULT') if kind == "picture" else bpy.ops.angelo.intro('INVOKE_DEFAULT')
            assert result == ({'FINISHED'} if kind == "picture" else {'RUNNING_MODAL'}), result
        suite.redraw()

        def shown():   # Each part kept, so a timeout here says which never came.
            parts = {"overlay_open": overlay_state()[1] is not None, "actions": list(actions),
                     "copy_control": copy_hit() is not None,
                     "source_run": any(run.value == source for run in suite.view_state().get("transcript_runs", ())),
                     "runs": len(suite.view_state().get("transcript_runs", ()))}
            if kind == "notice":   # Why card_host.pump would not show it: another card, start-up tabs, no window.
                shown_card = card_host.active_card()
                parts.update(active_card=getattr(shown_card, "kind", None),
                             queued=[getattr(c, "kind", None) for c in card_host.queued()],
                             tabs_pending=bool(card_host._tabs_pending()),
                             has_window=card_host._window_for(card) is not None)
            suite.state.setdefault("overlay_waits", {})[kind] = parts
            return parts["overlay_open"] and not actions and parts["copy_control"] and parts["source_run"]
        yield shown
        pointer, plan, _ = overlay_state()
        host = next(area for area in live_windows.areas(window) if area.session_uid == pointer)
        region = next(region for region in host.regions if region.type == 'WINDOW')
        surface, hits = (qa_hit.CARD, plan.hits) if kind == "notice" else (qa_hit.PIXELS, plan["hits"])
        rect, action, value = next(hit for hit in hits if hit[1] == "close")
        button, close_control = qa_hit.point(surface, region, rect), (action, value)
        copy_point = qa_hit.point(qa_hit.LAYOUT, suite.chat()[1], copy_hit())
        run = next(run for run in suite.view_state()["transcript_runs"] if run.value == source)
        left, y = run.left(chat_view.measure), run.y + run.height / 2
        start = suite.at(left + 1, y)
        end = suite.at(left + run.width(chat_view.measure) - 1, y)
        suite.send('MOUSEMOVE', *start)
        suite.send('LEFTMOUSE', *start, value='PRESS')
        suite.send('MOUSEMOVE', *end)
        yield 0.2
        selection = suite.view_state().get("transcript_selection")
        assert selection is not None and selection.dragging and selection.anchor != selection.caret
        bounds = selection.bounds()
        suite.send('LEFTMOUSE', *button, value='RELEASE')
        yield 0.2
        suite.check(f"{kind}_ends_the_drag_without_activating_its_button",
                    not selection.dragging and selection.bounds() == bounds and still_open())
        suite.send('MOUSEMOVE', *start)
        yield 0.2
        suite.check(f"{kind}_later_motion_leaves_the_range", selection.bounds() == bounds)
        if kind == "welcome":
            hit = next(rect for rect, action, value in suite.view_state()["hits"] if (action, value) == ("url", url))
            assert hit[1] < run.y, (hit, run)
            link = suite.at(hit[0] + hit[2] / 2, (hit[1] + run.y) / 2)
            suite.send('MOUSEMOVE', *link)
            suite.send('LEFTMOUSE', *link, value='PRESS')
            yield 0.2
            suite.check("link_hit_below_text_arms_a_click_without_selecting",
                        suite.view_state().get("pressed") == ("url", url)
                        and not suite.view_state().get("transcript_selection"))
            suite.send('LEFTMOUSE', *button, value='RELEASE')
            suite.send('MOUSEMOVE', *button)
            suite.send('LEFTMOUSE', *button, value='PRESS')
            suite.send('MOUSEMOVE', *link)
            suite.send('LEFTMOUSE', *link, value='RELEASE')
            yield 0.2
            suite.check("welcome_drops_the_old_link_click_on_the_crossed_releases", not opened and still_open())
            suite.send('LEFTMOUSE', *link, value='PRESS')
            suite.send('LEFTMOUSE', *link, value='RELEASE')
            yield 0.2
            suite.check("link_padding_still_opens_on_a_complete_click", opened == [url])

        manager.clipboard = sentinel
        suite.send('MOUSEMOVE', *copy_point)
        suite.send('LEFTMOUSE', *copy_point, value='PRESS')
        yield 0.2
        suite.check(f"{kind}_copy_press_arms_the_chat_control", suite.view_state().get("pressed") == ("copy", code))
        suite.send('LEFTMOUSE', *button, value='RELEASE')
        yield 0.2
        suite.check(f"{kind}_survives_copy_release", still_open() and manager.clipboard == sentinel)
        if kind == "picture":
            # Probe the chat release before any viewer press could blur chat and clear the old click.
            suite.send('MOUSEMOVE', *copy_point)
            suite.send('LEFTMOUSE', *copy_point, value='RELEASE')
            yield 0.2
            suite.check("picture_cancels_copy_before_the_next_viewer_press",
                        still_open() and manager.clipboard == sentinel)
        suite.send('MOUSEMOVE', *button)
        suite.send('LEFTMOUSE', *button, value='PRESS')
        yield 0.2
        suite.check(f"{kind}_close_press_arms_the_overlay_control",
                    still_open() and overlay_state()[2] == close_control)
        suite.send('LEFTMOUSE', *copy_point, value='RELEASE')
        yield 0.2
        suite.check(f"{kind}_survives_crossed_releases_without_copying",
                    still_open() and overlay_state()[2] is None and manager.clipboard == sentinel)

        if kind == "picture":
            picture = qa_hit.point(qa_hit.PIXELS, region, (0, 0, region.width, region.height))
            session = markup_overlay.current().session
            suite.send('MOUSEMOVE', *picture)
            suite.send('MIDDLEMOUSE', *picture, value='PRESS')
            yield 0.2
            suite.check("picture_pan_starts_in_the_viewer", still_open() and session.pressing)
            suite.send('MOUSEMOVE', *copy_point)
            suite.send('MIDDLEMOUSE', *copy_point, value='RELEASE')
            yield 0.2
            suite.check("picture_pan_finishes_on_release_over_chat",
                        still_open() and not session.pressing and manager.clipboard == sentinel)

        suite.send('MOUSEMOVE', *copy_point)
        suite.send('LEFTMOUSE', *copy_point, value='PRESS')
        suite.send('LEFTMOUSE', *copy_point, value='RELEASE')
        yield 0.2
        suite.check(f"{kind}_allows_a_fresh_copy_click", still_open() and manager.clipboard == code)

        yield from draft_overlay_release(suite, kind, button, still_open)
        suite.send('MOUSEMOVE', *button)
        suite.send('LEFTMOUSE', *button, value='PRESS')
        yield 0.2
        suite.check(f"{kind}_stays_open_until_close_release",
                    still_open() and overlay_state()[2] == close_control)
        suite.send('LEFTMOUSE', *button, value='RELEASE')
        yield 0.2
        suite.check(f"a_complete_click_still_belongs_to_{kind}",
                    overlay_state()[1] is None and (kind != "notice" or actions == ["close"]))
    finally:
        manager.clipboard = clipboard
        chat_view.dispatch_action = dispatch
        if card_host.active_card() is card:
            card_host.close("done")
        if kind == "picture" and markup_overlay.is_open():
            markup_overlay.close()
        if kind == "welcome" and intro.is_open():
            intro._close(bpy.context, None)
        controller.attachments[:] = attachments
        messages[:] = original
        controller.version += 1


def draft_overlay_release(suite, kind, button, still_open):
    """End a draft selection on the overlay's release and return to the draft with the button up."""
    from angelo_agent import chat_composer

    state, line = suite.view_state(), suite.line()
    previous = line.body, line.current_character, state.get("selection")
    draft = "warm lamp"
    try:
        suite.set_text(draft, 0)
        yield lambda: suite.shown() == [draft]
        _, _, row_y = state["draft_rows"][0]
        size, scale = state["font_size"], state["text_scale"]
        start = suite.at(chat_composer.column_x(draft, 0, size, scale), row_y + size * 0.35)
        end = suite.at(chat_composer.column_x(draft, 4, size, scale), row_y + size * 0.35)
        suite.send('MOUSEMOVE', *start)
        suite.send('LEFTMOUSE', *start, value='PRESS')
        suite.send('MOUSEMOVE', *end)
        yield 0.2
        suite.check(f"{kind}_draft_drag_selects_the_first_word",
                    bool(state.get("composer_drag")) and state.get("selection") == (0, 4))
        suite.send('LEFTMOUSE', *button, value='RELEASE')
        yield 0.2
        suite.check(f"{kind}_survives_the_draft_release", still_open())
        suite.check(f"{kind}_ends_the_draft_drag", "composer_drag" not in state)
        suite.send('MOUSEMOVE', *start)
        yield 0.2
        suite.check(f"{kind}_leaves_the_draft_and_range_after_returning",
                    line.body == draft and line.current_character == 4 and state.get("selection") == (0, 4))
    finally:
        suite.set_text(*previous[:2])
        state["selection"] = previous[2]
