# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``test_blender_composer_gui``'s steps for what the composer's third break-it round found, in the running app.

With the composer holding the keyboard and the pointer over the 3D view, Home and the numpad's view keys are the
3D view's (View All and Front run, the draft stays as typed: ``input_policy.POINTER_KEYS``). Typing over a
double-clicked word is an Undo step of its own (Undo brings the word back, selected), and Up and Down keep their
column through a shorter row. ``test_native_composer_field_keys`` has the same through the handler's stand-ins.

``suite`` is the running suite's module (its ``send``, ``key``, ``set_text``, ``check``, ``pixels`` ...).
"""

import sys

import qa_hit


def transcript_edge(region, run, *, right=False):
    bounds = qa_hit.transcript_rect(run)
    inset = 1 / bounds[2]
    return qa_hit.point(qa_hit.COMPOSER_TEXT, region, bounds, fx=1 - inset if right else inset)


def transcript_copy_steps(suite, *, after_reload=False):
    """Drag over both kinds of transcript message and copy through Blender's window events."""
    import bpy
    from angelo_agent import chat_view, input_policy

    controller = suite.controller()
    _, region = suite.chat()
    messages = controller.state["messages"]
    previous_messages = list(messages)
    manager = bpy.context.window_manager
    previous_clipboard = manager.clipboard
    expected = {"user": "A sent prompt", "assistant": "An assistant reply"}
    phase = "after_reload" if after_reload else "before_reload"
    running = lambda: input_policy.handler_running(suite.window(), chat_view.ANGELO_OT_chat_input.bl_idname)
    try:
        messages[:] = [{"role": role, "text": text} for role, text in expected.items()]
        controller.version += 1
        suite.redraw()
        yield lambda: set(expected.values()) <= {run.value for run in suite.view_state().get("transcript_runs", ())}
        yield running
        for role, text in expected.items():
            run = next(run for run in suite.view_state()["transcript_runs"] if run.value == text)
            start, end = transcript_edge(region, run), transcript_edge(region, run, right=True)
            manager.clipboard = "clipboard fixture"
            suite.send('MOUSEMOVE', *start)
            suite.send('LEFTMOUSE', *start, value='PRESS')
            suite.send('MOUSEMOVE', *end)
            suite.send('LEFTMOUSE', *end, value='RELEASE')
            yield 0.2
            suite.send('C', *end, value='PRESS', **suite.primary())
            suite.send('C', *end, value='RELEASE', **suite.primary())
            yield 0.2
            suite.check(f"transcript_{phase}_{role}_copies_selected_text", manager.clipboard == text)
        if after_reload:
            yield from clipboard_bootstrap(suite, running, end, expected["assistant"])
    finally:
        manager.clipboard = previous_clipboard
        messages[:] = previous_messages
        controller.version += 1


def clipboard_bootstrap(suite, running, point, reply):
    """Force the next clipboard press down the add-on Console keymap with the usual area state still present."""
    import bpy
    from angelo_agent import chat_view

    manager = bpy.context.window_manager
    sentinel = "keymap bootstrap sentinel"
    aliases = ((('C', {"ctrl": True}), ('X', {"ctrl": True}), ('V', {"ctrl": True}))
               if sys.platform == "darwin" else
               (('INSERT', {"ctrl": True}), ('DEL', {"shift": True}), ('INSERT', {"shift": True})))

    def first_key(name, position, kind, held):
        chat_view._input_generation += 1
        suite.send('MOUSEMOVE', *position)
        yield lambda: not running()
        manager.clipboard = sentinel
        suite.send(kind, *position, value='PRESS', **held)
        suite.send(kind, *position, value='RELEASE', **held)
        yield 0.3
        suite.check(name + "_starts_chat_handler", running())

    ensure_input = chat_view.ensure_input
    chat_view.ensure_input = lambda *_: None   # The next handler must come from the Console keymap.
    try:
        draft = suite.line().body
        yield from first_key("primary_copy", point, 'C', suite.primary())
        suite.check("first_keymap_dispatched_copy_uses_the_transcript", manager.clipboard == reply)
        for valid in (True, False):
            if not valid:
                controller = suite.controller()
                controller.state["messages"][-1]["text"] += " has continued"
                controller.version += 1
                suite.redraw()
                yield lambda: not suite.view_state().get("transcript_selection")
            for (kind, held), action in zip(aliases, ("copy", "cut", "paste")):
                label = f"first_alias_{action}_{'valid' if valid else 'expired'}"
                yield from first_key(label, point, kind, held)
                wanted = reply if valid and action == "copy" else sentinel
                suite.check(label + "_keeps_transcript_readonly",
                            suite.line().body == draft and manager.clipboard == wanted
                            and suite.view_state().get("transcript_focus"))

        suite.set_text("draft before restart", len("draft before restart"))
        center = suite.centre()
        suite.send('LEFTMOUSE', *center, value='PRESS')
        suite.send('LEFTMOUSE', *center, value='RELEASE')
        suite.key('A', **suite.primary())
        yield 0.2
        draft = suite.line().body
        selection = (0, len(draft))
        suite.check("select_all_focused_the_draft", suite.view_state().get("selection") == selection)
        yield from first_key("first_draft_copy", center, 'C', suite.primary())
        suite.check("first_draft_copy_keeps_the_range", manager.clipboard == draft
                    and suite.view_state().get("selection") == selection)
        yield from first_key("first_draft_paste", center, 'V', suite.primary())
        suite.check("first_draft_paste_replaces_the_range", suite.line().body == sentinel)
    finally:
        chat_view.ensure_input = ensure_input


def transcript_cache_churn(suite):
    """The normal draw lays out an offscreen reply that evicts a visible prompt's rows."""
    import bpy
    from angelo_agent import chat_selection

    controller = suite.controller()
    _, region = suite.chat()
    messages = controller.state["messages"]
    original = list(messages)
    manager = bpy.context.window_manager
    clipboard = manager.clipboard
    source = "Keep this selected prompt"

    def prompt_run():
        return next((run for run in suite.view_state().get("transcript_runs", ()) if run.value == source), None)

    try:
        messages[:] = [{"role": "assistant", "text": "An older reply"}, {"role": "user", "text": source}]
        controller.version += 1
        suite.redraw()
        yield prompt_run
        run = prompt_run()
        start, end = transcript_edge(region, run), transcript_edge(region, run, right=True)
        suite.send('MOUSEMOVE', *start)
        suite.send('LEFTMOUSE', *start, value='PRESS')
        suite.send('MOUSEMOVE', *end)
        suite.send('LEFTMOUSE', *end, value='RELEASE')
        yield 0.2
        old_layout = suite.view_state()["transcript_documents"][run.key].layout
        messages[0]["text"] = "\n\n".join(f"Offscreen reply paragraph {i}"
                                        for i in range(chat_selection.wrap.cache_info().maxsize + 1))
        controller.version += 1
        suite.redraw()
        yield prompt_run
        refreshed = prompt_run()
        suite.check("the_native_draw_rebuilt_the_prompt_layout",
                    suite.view_state()["transcript_documents"][refreshed.key].layout is not old_layout)
        manager.clipboard = "cache eviction sentinel"
        point = transcript_edge(region, refreshed, right=True)
        suite.send('C', *point, value='PRESS', **suite.primary())
        suite.send('C', *point, value='RELEASE', **suite.primary())
        yield 0.2
        suite.check("cache_eviction_keeps_the_visible_prompt_selection", manager.clipboard == source)
    finally:
        manager.clipboard = clipboard
        messages[:] = original
        controller.version += 1


def transcript_controls(suite):
    """Use the native modal for a link click, a link drag and the transcript's Copy buttons."""
    import bpy
    from angelo_agent import chat_view, rtl_text
    from qa_input import chat_point

    area, region = suite.chat()
    controller = suite.controller()
    messages = controller.state["messages"]
    original_messages = list(messages)
    manager = bpy.context.window_manager
    clipboard = manager.clipboard
    url = "https://example.invalid/transcript"
    code = "shade()"
    label = "a link"
    markdown = f"Open [{rtl_text.isolate(label)}]({url}) now.\n\n~~~\n{code}\n~~~"
    opened, dispatch = [], chat_view.dispatch_action

    def record_link(context, controller, action, value):
        if action == "url":
            opened.append(value)
        else:
            dispatch(context, controller, action, value)

    def hit(action, value):
        return next((rect for rect, kind, data in suite.view_state()["hits"] if (kind, data) == (action, value)), None)

    def tap(point):
        suite.send('MOUSEMOVE', *point)
        suite.send('LEFTMOUSE', *point, value='PRESS')
        suite.send('LEFTMOUSE', *point, value='RELEASE')

    try:
        chat_view.dispatch_action = record_link
        messages[:] = [{"role": "assistant", "text": markdown}]
        controller.version += 1
        suite.redraw()
        yield lambda: hit("url", url) is not None and hit("copy", code) is not None
        tap(chat_point(region, hit("url", url)))
        yield 0.2
        suite.check("click_dispatches_reply_link_once", opened == [url])
        run = next(run for run in suite.view_state()["transcript_runs"] if run.value == label)
        start, end = transcript_edge(region, run), transcript_edge(region, run, right=True)
        manager.clipboard = "link drag sentinel"
        suite.send('LEFTMOUSE', *start, value='PRESS')
        suite.send('MOUSEMOVE', *end)
        suite.send('LEFTMOUSE', *end, value='RELEASE')
        suite.send('C', *end, value='PRESS', **suite.primary())
        suite.send('C', *end, value='RELEASE', **suite.primary())
        yield 0.2
        suite.check("drag_copies_link_label_without_opening_it", opened == [url] and manager.clipboard == label)
        yield lambda: hit("copy", markdown) is not None
        tap(chat_point(region, hit("copy", markdown)))
        yield 0.2
        suite.check("reply_copy_keeps_the_markdown_payload", manager.clipboard == markdown)
        tap(chat_point(region, hit("copy", code)))
        yield 0.2
        suite.check("code_copy_keeps_the_code_payload", manager.clipboard == code)

        draft = suite.line().body
        with bpy.context.temp_override(window=suite.window(), area=area, region=region):
            assert chat_view.show_popover(bpy.context, "models")
        chords = [("primary", 'V', suite.primary())]
        if sys.platform == "darwin":
            chords.append(("control", 'V', {"ctrl": True}))
        elif sys.platform == "win32":
            chords.append(("shift_insert", 'INSERT', {"shift": True}))
        query = ""
        for name, key, modifiers in chords:
            manager.clipboard = "picker" if not query else " search"
            query += manager.clipboard
            suite.send(key, *end, value='PRESS', **modifiers)
            suite.send(key, *end, value='RELEASE', **modifiers)
            yield 0.2
            suite.check(f"{name}_paste_reaches_the_open_model_search",
                        suite.view_state()["popover"]["query"] == query and suite.line().body == draft)
        suite.send('ESC', *end)
        yield 0.1
        suite.send('ESC', *end)
        yield 0.1
    finally:
        chat_view.dispatch_action = dispatch
        manager.clipboard = clipboard
        messages[:] = original_messages
        controller.version += 1


def transcript_across_areas(suite):
    """Copy across areas while the range is live, then return Paste to the Text Editor."""
    import bpy
    from angelo_agent import chat_view, editor_types, live_windows

    window = suite.window()
    area, region = suite.chat()
    view = max((a for a in live_windows.areas(window) if a.type == 'VIEW_3D'), key=lambda a: a.width)
    pointers = {a.session_uid for a in live_windows.areas(window)}
    view_region = next(r for r in view.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=window, area=view, region=view_region):
        if 'FINISHED' not in bpy.ops.screen.area_split(direction='VERTICAL', factor=0.5):
            raise RuntimeError("Could not create a second chat area")
    other = next(a for a in live_windows.areas(window) if a.session_uid not in pointers and a.type == 'VIEW_3D')
    editor_types.select_console(window, other, coding=True)

    controller = suite.controller()
    messages = controller.state["messages"]
    original_messages = list(messages)
    manager = bpy.context.window_manager
    clipboard = manager.clipboard
    keyconfigs = manager.keyconfigs
    binding_id = None
    source = "Across two chat areas"

    def runs():
        return chat_view._views.get(area.session_uid, {}).get("transcript_runs", ())

    text = bpy.data.texts.new("Clipboard routing")
    try:
        messages[:] = [{"role": "assistant", "text": source}]
        controller.version += 1
        suite.redraw()
        yield lambda: any(run.value == source for run in runs()) and bool(other.spaces.active.history)
        run = next(run for run in runs() if run.value == source)
        start = transcript_edge(region, run, right=area.x >= other.x)
        other_region = next(r for r in other.regions if r.type == 'WINDOW')
        end = qa_hit.point(qa_hit.RAW, other_region, (0, 0, other_region.width, other_region.height))
        draft = other.spaces.active.history[-1].body
        manager.clipboard = "second area sentinel"
        suite.send('MOUSEMOVE', *start)
        suite.send('LEFTMOUSE', *start, value='PRESS')
        suite.send('MOUSEMOVE', *end)
        suite.send('LEFTMOUSE', *end, value='RELEASE')
        suite.send('C', *end, value='PRESS', **suite.primary())
        suite.send('C', *end, value='RELEASE', **suite.primary())
        yield 0.2
        selection = chat_view._views[area.session_uid].get("transcript_selection")
        suite.check("cross_area_release_ends_the_originating_chat_drag", selection is not None and not selection.dragging)
        suite.check("cross_area_copy_uses_the_originating_range", manager.clipboard == source)
        suite.check("cross_area_copy_keeps_the_other_draft", other.spaces.active.history[-1].body == draft)

        other.type = 'TEXT_EDITOR'
        other.spaces.active.text = text
        primary = suite.primary()
        # Give the native Text Editor a different action on the same chord chat uses to copy.
        copy = next(item for item in keyconfigs.user.keymaps["Text"].keymap_items
                    if item.idname == "text.copy" and item.type == 'C' and item.active
                    and item.ctrl == primary.get("ctrl", False) and item.oskey == primary.get("oskey", False)
                    and not (item.shift or item.alt))
        binding_id = copy.id
        copy.idname = "text.paste"
        keyconfigs.update()
        target = qa_hit.point(qa_hit.RAW, other, (0, 0, other.width, other.height))
        suite.send('MOUSEMOVE', *target)
        manager.clipboard = "text editor sentinel"
        suite.send('C', *target, value='PRESS', **suite.primary())
        suite.send('C', *target, value='RELEASE', **suite.primary())
        yield 0.2
        suite.check("a_live_range_copies_over_the_text_editor", manager.clipboard == source and text.as_string() == "")

        messages[0]["text"] += " continues to stream"
        controller.version += 1
        suite.redraw()
        yield lambda: not chat_view._views[area.session_uid].get("transcript_selection")
        draft = area.spaces.active.history[-1].body
        manager.clipboard = "Text Editor receives Paste"
        suite.send('V', *target, value='PRESS', **suite.primary())
        suite.send('V', *target, value='RELEASE', **suite.primary())
        yield 0.2
        suite.check("expired_range_returns_paste_to_the_text_editor",
                    text.as_string() == "Text Editor receives Paste" and area.spaces.active.history[-1].body == draft)
        manager.clipboard = " through a customized Copy chord"
        suite.send('C', *target, value='PRESS', **primary)
        suite.send('C', *target, value='RELEASE', **primary)
        yield 0.2
        suite.check("expired_range_returns_copy_chord_to_the_customized_native_paste",
                    text.as_string() == "Text Editor receives Paste through a customized Copy chord"
                    and area.spaces.active.history[-1].body == draft)
    finally:
        if binding_id is not None:
            keyconfigs.user.keymaps["Text"].keymap_items.from_id(binding_id).idname = "text.copy"
            keyconfigs.update()
        bpy.data.texts.remove(text)
        manager.clipboard = clipboard
        messages[:] = original_messages
        controller.version += 1


def steps(suite):
    import bpy
    from angelo_agent import chat_composer
    view3d = next(a for a in suite.window().screen.areas if a.type == 'VIEW_3D')
    region3d = view3d.spaces.active.region_3d
    vx, vy = view3d.x + view3d.width / 2, view3d.y + view3d.height / 2

    def view():
        return tuple(region3d.view_location), round(region3d.view_distance, 6), tuple(region3d.view_rotation)

    def tap(kind, x, y, **extra):
        suite.send(kind, x, y, 'PRESS', **extra)
        suite.send(kind, x, y, 'RELEASE', **extra)

    with bpy.context.temp_override(window=suite.window()):
        bpy.ops.mesh.primitive_uv_sphere_add('EXEC_DEFAULT', True, location=(6, 0, 0))   # View All would move.
    suite.set_text(suite.LONG, len(suite.LONG))
    yield 0.3
    before = view()
    suite.send('MOUSEMOVE', vx, vy)
    yield 0.1
    tap('HOME', vx, vy)
    yield 0.4
    suite.redraw()
    kept = (suite.line().body, suite.line().current_character) == (suite.LONG, len(suite.LONG))
    suite.check("home_over_the_3d_view_is_the_3d_views", kept and view() != before,
                first=suite.view_state()["composer_first"], caret=suite.line().current_character,
                view_changed=view() != before)
    suite.pixels("review-home-over-3d-view.png")
    typed, before = suite.line().body, view()
    tap('NUMPAD_1', vx, vy)
    yield 0.4
    suite.check("the_numpad_view_keys_stay_the_3d_views", view() != before and suite.line().body == typed)
    # Typing over a double-clicked word, then Undo.
    x, y = suite.centre()
    suite.send('MOUSEMOVE', x, y)
    suite.send('LEFTMOUSE', x, y, 'PRESS')
    suite.send('LEFTMOUSE', x, y, 'RELEASE')
    suite.set_text("", 0)
    yield 0.7   # Past the double-click time.
    for char in "hello world":
        suite.send('A', x, y, 'PRESS', unicode=char)
    yield 0.3
    value, _, row_y = suite.view_state()["draft_rows"][0]
    size, drawn = suite.view_state()["font_size"], suite.view_state()["text_scale"]
    cx, cy = suite.at(chat_composer.column_x(value, 8, size, drawn) + 0.5, row_y + size * 0.35)
    suite.send('MOUSEMOVE', cx, cy)
    for _ in range(2):
        tap('LEFTMOUSE', cx, cy)
    yield 0.2
    suite.check("a_double_click_selects_world", suite.view_state().get("selection") == (6, 11),
                selection=suite.view_state().get("selection"))
    suite.send('A', x, y, 'PRESS', unicode="x")
    yield 0.2
    suite.key('Z', **suite.primary())
    yield 0.3
    suite.check("typing_over_a_selection_undoes_to_the_selected_text", suite.line().body == "hello world"
                and suite.view_state().get("selection") == (6, 11), body=suite.line().body,
                selection=suite.view_state().get("selection"))
    suite.pixels("review-undo-over-selection.png")
    # Up and Down keep their column through a shorter row.
    suite.set_text("0123456789\nab\n0123456789", 8)
    yield 0.2
    for _ in range(2):
        suite.key('DOWN_ARROW')
        yield 0.1
    suite.check("down_twice_keeps_the_column_through_a_short_row", suite.line().current_character == 22,
                caret=suite.line().current_character)
    suite.pixels("review-goal-column.png")
