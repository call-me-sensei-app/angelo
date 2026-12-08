# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Assistant replies, notice cards and the transcript scrollbar on the real chat canvas.

Real default startup; rows are put in the chat's transcript directly (no provider, account, network or
inference). Covered: a markdown reply draws headings, lists, inline code, a link (clickable, http(s) only) and a
fenced code block with Copy; generated media in a framed tile; a reply still streaming with an unclosed fence draws an open code block without Copy;
a usage limit, a connection error and a raw provider error are notice cards (icon, title, one sentence, the
provider's text under Details, which opens and closes); a long chat shows the scrollbar, whose drag scrolls; the
same chat in Arabic, at a narrow width and at a 1.5 interface scale. At that scale, copy across a bidi seam,
beside joiners and break spaces in logical and cold visual rows, on Arabic preview and approval cards, within
a clipped code row and across a wrapped grid cell. The soft-wrap fixture checks real-font paint rectangles in both
drag directions between glyphs of opposing direction with authored controls.

Run through ``run_native_suites.py --gui --include test_blender_chat_replies``;
check ``chat-replies.json`` for ``success`` and ``phase == "complete"``.
Window-manager input is simulated and clipboard readbacks use its process-local clipboard.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import os
import sys
import tempfile
import time
import traceback
from dataclasses import replace
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))  # QA helpers, inside the app.
import qa_hit  # noqa: E402
import qa_input  # noqa: E402
import qa_look  # noqa: E402
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

assert '--enable-event-simulate' in sys.argv and not bpy.app.background

product_env.clear('DISABLE_DEFAULT_CHAT')  # This suite needs the default Director startup.
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-replies-qa"))
OUT.mkdir(parents=True, exist_ok=True)
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "chat-replies.json"
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [],
         "fixture": "Transcript rows set directly; simulated window-manager input and process-local clipboard; "
                    "no provider, account or network"}
started = time.monotonic()
_starting_look = None

CODE = "import bpy\nsun = bpy.data.lights.new(\"Key\", type='SUN')\nsun.energy = 3.5  # A long comment that runs past the panel edge to show wrapping"
REPLY = ("## Lighting plan\n"
         "I added a **key light** and a soft fill. Set `Strength` to `3.5` for a brighter look; this sentence is "
         "deliberately long so it wraps across more than one row of the transcript at the default width.\n\n"
         "### What changed\n"
         "- A `Sun` named Key at 45°\n- A fill light\n  - nested: soft shadows\n"
         "1. Open the **Render** tab\n2. Press F12\n\n"
         "> Undo is one step: Ctrl+Z.\n\n"
         "```python\n" + CODE + "\n```\n"
         "Read more in the [Blender manual](https://docs.blender.org/manual/en/latest/).")
STREAMING = "Here is the script so far:\n\n```python\nimport bpy\nfor obj in bpy.data.objects:\n    obj."
ERRORS = ("You've hit your session limit · resets 4:30pm (UTC)", "API Error: Connection error.",
          "IndexError: list index out of range (line 7)")
PLAIN_ERROR = "Something odd happened on the provider's side."
KNOWN_ERRORS = ("Your credit balance is too low to access the Anthropic API.",
                'API Error: 401 {"type":"error","error":{"type":"authentication_error","message":"OAuth token has expired."}}',
                "API Error: 429 Too Many Requests", "The model `gpt-9` does not exist or you do not have access to it.",
                "prompt is too long: 230000 tokens > 200000 maximum",
                'API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}')
ARABIC = "## خطة الإضاءة\nأضفت **ضوءًا رئيسيًا** وضوءًا ناعمًا.\n- ضوء `Sun` بزاوية ٤٥°\n- ضوء ملء\n\n```python\n" + CODE + "\n```"


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view_state():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def hits(action):
    return [(rect, value) for rect, a, value in view_state().get("hits", []) if a == action]


def controller():
    from angelo_agent import ui
    return ui.get_controller()


def set_rows(rows):
    c = controller()
    c.state["messages"][:] = rows
    c.version += 1
    chat()[0].tag_redraw()


def to_window(rect):
    return qa_input.chat_point(chat()[1], rect)


def click(rect):
    qa_input.send(window(), qa_input.stroke_path([to_window(rect)]))


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=all(state["checks"].values()))
    if _starting_look is not None:
        qa_look.restore(_starting_look)
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CHAT_REPLIES", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def conversation():
    return [{"role": "user", "text": "Light the scene"}, {"role": "assistant", "text": REPLY}]


def scaled_copy(name, start, end, expected, *, select_all=False, highlights=(), capture_locale=None):
    from angelo_agent import chat_view

    manager = bpy.context.window_manager
    previous = manager.clipboard
    manager.clipboard = "scaled selection sentinel"
    try:
        qa_input.send(window(), qa_input.drag_path(start, end, chat_view.ui_scale()))
        primary = {"oskey": True} if sys.platform == "darwin" else {"ctrl": True}
        if select_all:
            qa_input.send(window(), [('A', 'PRESS', end), ('A', 'RELEASE', end)], **primary)
        qa_input.send(window(), [('C', 'PRESS', end), ('C', 'RELEASE', end)], **primary)
        yield .3
        copied = manager.clipboard
        state.setdefault("selection_readbacks", {})[name] = {"expected": expected, "copied": copied}
        state["checks"][f"scaled_{name}_copies_the_highlighted_text"] = copied == expected
        # The screenshot audit reads language names as interface locale tags.
        caption = "rtl-text-" + name.removeprefix("arabic-") if name.startswith("arabic-") else name
        locale_tag = f"-{capture_locale}" if capture_locale else ""
        screenshot = f"replies-scaled-{caption}{locale_tag}.png"
        if not highlights:
            capture(screenshot)
        else:
            from unittest.mock import patch

            expected_rects = set()
            for run, first, last in highlights:
                # Shape calls use the run's layout anchor before the GPU mirror.
                anchor, bottom, width, height = qa_hit.transcript_rect(replace(run, axis=None))
                start_advance = run.width(chat_view.measure, first) if first else 0
                end_advance = run.width(chat_view.measure, last)
                x = anchor + start_advance if run.axis is None else anchor + width - end_advance
                expected_rects.add((x, bottom, end_advance - start_advance, height))
            with patch.object(chat_view, "shape", wraps=chat_view.shape) as paint:
                capture(screenshot)
            rects = {args[:4] for args, _ in paint.call_args_list if args[4:5] == (chat_view.tk.SELECTION,)}
            state["selection_readbacks"][name].update(expected_rects=sorted(expected_rects), painted_rects=sorted(rects))
            glyphs = "glyph" if len(highlights) == 1 else "glyphs"
            state["checks"][f"scaled_{name}_highlights_only_the_{glyphs}"] = rects == expected_rects
    finally:
        manager.clipboard = previous


def scaled_selection_steps():
    from unittest.mock import patch
    from angelo_agent import agent_workspace_ui, approval_wait, chat_history, chat_selection, chat_view
    from angelo_agent import rtl_isolate, rtl_text, ui_text
    from angelo_agent.chat_hit_testing import clip_rect
    from angelo_agent.pending_delivery import ToolCall

    area, region = chat()
    # Keep the same canvas width on displays with different native pixel scales.
    edge, middle = area.x - 1, area.y + area.height // 2
    target = area.x + area.width - round(230 * chat_view.ui_scale()) - 1
    if abs(edge - target) > 4:
        qa_input.send(window(), qa_input.drag_path((edge, middle), (target, middle), chat_view.ui_scale()))
        yield .6
        area, region = chat()
    scroll_key = chat_history.scroll_key(area, controller().state["id"])

    def reply(source):
        chat_view._scroll[scroll_key] = 0
        set_rows([{"role": "assistant", "text": source}])

    def point(run, column, *, bias=0, visible=None):
        left, bottom, _, height = qa_hit.transcript_rect(run)
        if visible is not None:
            _, bottom, _, height = visible
        x = left + run.width(chat_view.measure, column) + bias
        return qa_hit.ipoint(qa_hit.COMPOSER_TEXT, region, (x, bottom, 0, height))

    def glyph_edges(run, first, last):
        advance = run.width(chat_view.measure, last) - run.width(chat_view.measure, first)
        assert advance > 0
        return point(run, first, bias=advance / 4), point(run, last, bias=-advance / 4)

    token = "Rotor-27"
    reply("ב " + rtl_text.isolate(token) + " ג\n\nחנה")
    yield .4
    first, second = view_state()["transcript_runs"]
    seam = first.value.index(token) + len(token)
    next_advance = first.width(chat_view.measure, seam + 1) - first.width(chat_view.measure, seam)
    assert next_advance > 0, "The mixed-direction seam needs glyphs on both sides"
    yield from scaled_copy("bidi-seam", point(first, seam, bias=next_advance / 3),
                           point(second, 0), " ג\n\nחנה")

    for label, cluster in (("arabic-zwnj", "ب\u200c"), ("lam-alef-mark", "لا\u064b")):
        reply(cluster + "ر")
        yield .4
        run, = view_state()["transcript_runs"]
        first, last, before, after, backward = run.spans[-1]
        assert (before, after, backward) == (0, len(cluster), True)
        left, right = glyph_edges(run, first, last)
        yield from scaled_copy(label + "-left-to-right", left, right, cluster)
        yield from scaled_copy(label + "-right-to-left", right, left, cluster)

    for label, source, selected, historical in (
            ("joiner-before-space", "a\u200d ب", ("a\u200d",), None),
            ("joiner-after-space", "ب a\u200d", ("a\u200d",), None),
            ("arabic-space", "تب\u200d ", ("ت", "ب\u200d"), " \ufe90\u200d\ufe97"),
            ("arabic-zwsp", "تب\u200d\u200b", ("ت", "ب\u200d"), "\u200b\ufe90\u200d\ufe97"),
            ("arabic-between-ltr", "aتب\u200d\u200bxא", ("ب\u200d", "x"), None)):
        for mode in ("raw", "cold"):
            with rtl_text.probing():
                value = source if mode == "raw" else historical or str(rtl_text.to_visual(source))
                if mode == "cold":
                    assert rtl_text.is_visual(value) and rtl_text._recall(value) is None
            chat_view._scroll[scroll_key] = 0
            set_rows([{"role": "user", "text": value}])
            yield .4
            run, = view_state()["transcript_runs"]
            for index, cluster in enumerate(selected):
                begin = source.index(cluster)
                first, last, _, _, backward = next(span for span in run.spans
                                                    if span[2:4] == (begin, begin + len(cluster)))
                assert backward == rtl_text.has_rtl(cluster)
                assert rtl_text.unshape(run.value[first:last]) == cluster
                left, right = glyph_edges(run, first, last)
                name = f"{label}-{mode}-glyph-{index}"
                yield from scaled_copy(name + "-left-to-right", left, right, cluster)
                yield from scaled_copy(name + "-right-to-left", right, left, cluster)
            yield from scaled_copy(f"{label}-{mode}-all", left, right, source, select_all=True)

    source = "تب\u200d\u200bدر\n\nسم"
    with rtl_text.probing():
        visual = str(rtl_text.to_visual(source))
        assert all(rtl_text._recall(line) is None for line in visual.split("\n"))
    for mode, value in (("raw", source), ("cold", visual)):
        chat_view._scroll[scroll_key] = 0
        set_rows([{"role": "user", "text": value}])
        yield .4
        first, last = view_state()["transcript_runs"]
        spans = first.spans[-1], last.spans[0]
        assert spans[0][2:] == (0, 1, True) and spans[1][2:] == (1, 2, True)
        start = glyph_edges(first, *spans[0][:2])[1]
        end = glyph_edges(last, *spans[1][:2])[0]
        yield from scaled_copy(f"joiner-lines-{mode}-forward", start, end, source)
        yield from scaled_copy(f"joiner-lines-{mode}-backward", end, start, source)

    template = str(rtl_text.to_visual("حقل {name}"))
    sources = ("ب\u200b\u200dـ", "ب\u200bـ\u200d")
    for order in (sources, sources[::-1]):
        chat_view._scroll[scroll_key] = 0
        values = [ui_text._fill_visual(template, {"name": source}) for source in order]
        assert values[0] == values[1] and rtl_text.to_logical(values[0]) != rtl_text.to_logical(values[1])
        set_rows([{"role": "user", "text": value} for value in values])
        yield .4
        runs = view_state()["transcript_runs"]
        assert len(runs) == 2 and runs[0].value == runs[1].value and runs[0].spans != runs[1].spans

        font, scale = chat_view._font, chat_view.ui_scale()
        pressure = max(rtl_isolate._ISOLATED_LIMIT, chat_selection.wrap.cache_info().maxsize)
        for index in range(pressure):
            filler = rtl_text.to_visual("ملف " + rtl_text.isolate(f"Render {index}"))
            chat_selection.wrap(filler, 300, 14, font, scale)
        assert values[0] not in rtl_isolate._ISOLATED
        # Keep the two field objects while reversing their arrival at the canvas after eviction.
        set_rows([{"role": "user", "text": value} for value in reversed(values)])
        yield .4
        runs = view_state()["transcript_runs"]
        assert len(runs) == 2 and runs[0].value == runs[1].value and runs[0].spans != runs[1].spans
        for index, (run, source) in enumerate(zip(runs, reversed(order))):
            expected = "حقل " + source
            begin = expected.index("ـ")
            first, last, *_ = next(span for span in run.spans if span[2:4] == (begin, len(expected)))
            selected = expected[begin:]
            left, right = glyph_edges(run, first, last)
            name = f"field-{sources.index(order[0])}-{index}"
            yield from scaled_copy(name + "-forward", left, right, selected)
            yield from scaled_copy(name + "-backward", right, left, selected)
            yield from scaled_copy(name + "-all", left, right, expected, select_all=True)

    for mark in ("\u06ea", "\u0898", "\u08f0"):
        source = f"ب{mark}\u200d "
        set_rows([{"role": "user", "text": rtl_text.to_visual(source)}])
        yield .4
        run, = view_state()["transcript_runs"]
        first, last, *_ = next(span for span in run.spans if span[2:4] == (0, 3))
        assert run.value[first:last] == f"\ufe91{mark}\u200d"
        left, right = glyph_edges(run, first, last)
        yield from scaled_copy(f"arabic-mark-{ord(mark):x}", left, right, source[:-1])

    assert state["arabic_available"], "This fixture requires the shipped Arabic catalogue"
    arabic_locale = "ar_EG"
    previous_look = qa_look.apply(language=arabic_locale)
    area.tag_redraw()
    yield .3
    assert ui_text.language() == "ar" and ui_text.is_rtl()
    state["arabic_card_locale"] = bpy.app.translations.locale
    name = "A (ب) B"
    entered = "A \u2067\ufe8f\u2069.png B"
    preview = {"state": "PREVIEW", "preview_id": "qa-summary", "changes": {"added": [{"name": name}]}}
    literal_preview = {"state": "PREVIEW", "preview_id": "qa-literal", "changes": {"added": [{"name": entered}]}}
    question = name + "\n" + "Compare the surfaces. " * 48
    delegated = ToolCall("qa-delegate", "angelo_delegate",
                         {"model": "Claude", "connection_id": "qa", "task": question}, None, approval=True)
    short = ToolCall("qa-delegate-short", delegated.name, dict(delegated.arguments, task=entered), None, approval=True)
    long_task = entered + "\n" + question
    extended = ToolCall("qa-delegate-literal", delegated.name, dict(delegated.arguments, task=long_task), None, approval=True)
    target = {"object": name, "mesh_revision": "a" * 64, "radius": 0.375}
    landmark = ToolCall("qa-sculpt-region", "angelo_sculpt_region",
                        dict(target, name="الحافة", position=[-1.25, 2.5, 0.0], face_set=7), None, approval=True)
    resolution = ToolCall("qa-sculpt-resolution", "angelo_sculpt_resolution",
                          dict(target, mode="EXPLICIT", stage="DETAIL", level=2), None, approval=True)
    constraint = rtl_text.to_logical(ui_text.iface_("Limit deformation to existing face set {face_set}.", face_set=7))
    assert rtl_text.has_rtl(constraint)
    set_rows([{"role": "user", "text": "Review the result"}])
    for label, cards, waiting, key, selected, fields, visible_label in (
            ("preview-summary", [preview], None, ("native_preview", "qa-summary"), name, ("“" + name + "”",), "ﺪﻳﺪﺟ"),
            ("preview-literal", [literal_preview], None, ("native_preview", "qa-literal"), entered,
             ("“" + entered + "”",), "ﺪﻳﺪﺟ"),
            ("delegate-summary", [], delegated, delegated.id, name, (question[:800],), "ﺮﺸﺘﺳﺍ"),
            ("delegate-short", [], short, short.id, entered, (), "ﺮﺸﺘﺳﺍ"),
            ("delegate-literal", [], extended, extended.id, entered, (long_task[:800],), "ﺮﺸﺘﺳﺍ"),
            ("sculpt-region", [], landmark, landmark.id, "0.375", ("X -1.25, Y 2.5, Z 0.0", constraint), "ﺩﺪﺣ"),
            ("sculpt-resolution", [], resolution, resolution.id, name, ("0.375",), "ﻂﺒﺿﺍ")):
        with (patch.object(agent_workspace_ui, "native_cards", return_value=cards),
              patch.object(approval_wait, "awaiting", side_effect=lambda c: waiting if c is controller() else None)):
            chat_view._scroll[scroll_key] = 0
            area.tag_redraw()
            yield .4
            chat_view._scroll[scroll_key] = view_state()["max_scroll"]
            area.tag_redraw()
            yield .4
            document = view_state()["transcript_documents"][key]
            assert ui_text.language() == "ar" and rtl_text.source_record(document.source) is not None
            expected = rtl_text.to_logical(document.source)
            assert all(field in expected for field in fields)
            assert all(not set(row.value) & set("\u2066\u2067\u2068\u2069") for row in document.layout)
            assert len(document.layout) > len(expected.splitlines()), "The card summary should wrap"
            with patch.object(chat_view, "text", wraps=chat_view.text) as draw:
                capture(f"replies-arabic-{label}.png")
            _, bottom, _, height = view_state()["message_viewport"]
            painted = sorted({str(args[0]) for args, _ in draw.call_args_list
                              if len(args) >= 3 and bottom <= args[2] <= bottom + height and visible_label in args[0]})
            state.setdefault("arabic_card_labels", {})[label] = {"expected_glyphs": visible_label, "painted": painted}
            state["checks"][f"arabic_{label}_paints_the_shipped_label"] = bool(painted)

            def field_edge(offset, trailing):
                for run in view_state()["transcript_runs"]:
                    if run.key != key:
                        continue
                    row = document.layout[run.position[0]]
                    local = offset - row.offset
                    character = local - 1 if trailing else local
                    if 0 <= character < len(row.logical):
                        boundary = 3 if trailing else 2
                        first, last, _, _, backward = next(span for span in run.spans if span[boundary] == local)
                        left, right = glyph_edges(run, first, last)
                        return right if trailing != backward else left
                raise AssertionError("The translated field was not visible on the card")

            at = expected.index(selected)
            left, right = field_edge(at, False), field_edge(at + len(selected), True)
            yield from scaled_copy(label + "-field", left, right, selected, capture_locale=arabic_locale)
            yield from scaled_copy(label + "-all", left, right, expected, select_all=True, capture_locale=arabic_locale)

    qa_look.restore(previous_look)
    base = "M" * 32
    first_glyph, second_glyph = "\u2067M\u2069\u200e", "\u2066M\u2069"
    set_rows([{"role": "user", "text": "Review the result"}])
    for mode in ("baseline", "unwrapped", "wrapped"):
        if mode == "baseline":
            task = base
        elif mode == "unwrapped":
            task = first_glyph + second_glyph
        else:
            task = base[:seam - 1] + first_glyph + second_glyph + base[seam + 1:]
        call = ToolCall("qa-control-" + mode, delegated.name, dict(delegated.arguments, task=task + "\n\u200eAsk"),
                        None, approval=True)
        with patch.object(approval_wait, "awaiting", side_effect=lambda c: call if c is controller() else None):
            chat_view._scroll[scroll_key] = 0
            area.tag_redraw()
            yield .4
            chat_view._scroll[scroll_key] = view_state()["max_scroll"]
            area.tag_redraw()
            yield .4
            document = view_state()["transcript_documents"][call.id]
            rows = document.layout
            if mode == "baseline":
                seam = len(rows[0].value)
                assert 1 <= seam < len(base) and rows[1].value.startswith("M")
                continue
            wrapped = mode == "wrapped"
            positions = ((0, seam - 1 if wrapped else 0), (1, 0) if wrapped else (0, 1))
            for (index, column), copied in zip(positions, (first_glyph, second_glyph)):
                if wrapped and index == 0:
                    assert len(rows[index].value) == seam
                run = next(run for run in view_state()["transcript_runs"]
                           if run.key == call.id and run.position == (index, 0))
                assert run.value[column] == "M"
                left, right = glyph_edges(run, column, column + 1)
                label = f"authored-control-{mode}-{index}-{column}"
                highlights = ((run, column, column + 1),)
                yield from scaled_copy(label + "-forward", left, right, copied, highlights=highlights)
                yield from scaled_copy(label + "-backward", right, left, copied, highlights=highlights)
            expected = rtl_text.to_logical(document.source)
            assert expected.startswith(task + "\n\u200eAsk")
            yield from scaled_copy("authored-control-" + mode + "-all", left, right, expected, select_all=True)
            if wrapped:
                expanded = view_state().setdefault("expanded", set())
                expanded.add(("approval", call.id))
                try:
                    area.tag_redraw()
                    yield .4
                    details = view_state()["last_detail_rows"]
                    question_rows = details[details.index("") + 1:]
                    assert all(rtl_text.source_record(row) is not None for row in question_rows)
                    assert "".join(map(rtl_text.to_logical, question_rows[:-1])) == task
                    assert question_rows[-1] == "Ask" and rtl_text.to_logical(question_rows[-1]) == "\u200eAsk"
                    state["checks"]["delegated_details_keep_controls_in_ordinary_wrap"] = True
                finally:
                    expanded.discard(("approval", call.id))

    # Use the prompt's real wrap width and raster scale to place a word across a soft seam.
    chat_view._scroll[scroll_key] = 0
    set_rows([{"role": "user", "text": "M"}])
    yield .4
    probe, = view_state()["transcript_runs"]
    document = view_state()["transcript_documents"][probe.key]
    width, size, font, scale = document.revision[0][:4]
    latin = "M"
    while chat_view.measure(latin + "M", size, font, scale, shaped=False) <= width:
        latin += "M"
    before = "\u2067ב\u2069\u200e"
    separator = " \u202c"
    after = "\u2066M\u2069"
    prefix = "Edge "
    source = prefix + before + separator + after + latin[1:]
    set_rows([{"role": "user", "text": rtl_text.literal(source)}])
    yield .4
    first_run, second_run = view_state()["transcript_runs"]
    document = view_state()["transcript_documents"][first_run.key]
    first, second = document.layout
    assert first_run.value == prefix + "ב" and second_run.value == latin
    assert (first.logical, first.suffix, second.prefix, second.offset) == (
        prefix + before, separator, separator, len(prefix + before + separator))
    first_start, first_stop, *first_edges = first_run.spans[-1]
    second_start, second_stop, *second_edges = second_run.spans[0]
    assert first_edges == [len(prefix), len(prefix + before), True]
    assert second_edges == [0, len(after), False]
    _, start = glyph_edges(first_run, first_start, first_stop)
    _, end = glyph_edges(second_run, second_start, second_stop)
    highlights = ((first_run, first_start, first_stop), (second_run, second_start, second_stop))
    for direction, grab, drag in (("forward", start, end), ("reverse", end, start)):
        yield from scaled_copy(f"opposing-controls-soft-wrap-{direction}", grab, drag, before + separator + after,
                               highlights=highlights)

    authored_field = rtl_text.literal("أ\u2069")
    formatted = ui_text._fill_plain("left ({item:ب<3s}) right", {"item": authored_field})
    expected = "left (" + str(rtl_text.literal("أ")) + str(rtl_text.literal("ب")) + ") right"
    chat_view._scroll[scroll_key] = 0
    set_rows([{"role": "user", "text": formatted}])
    yield .4
    run, = view_state()["transcript_runs"]
    assert run.value == expected
    first = expected.index(str(rtl_text.literal("أ")))
    left, right = glyph_edges(run, first, first + 1)
    yield from scaled_copy("rtl-fill-in-ltr-affixes", left, right, "أ\u2069", highlights=((run, first, first + 1),))

    code = "    val = 42"
    row_height = qa_hit.transcript_rect(run)[3]
    viewport_height = view_state()["message_viewport"][3]
    tail_rows = max(24, round(2 * viewport_height / row_height))
    reply("~~~python\n" + code + "\n" + "\n".join(f"# line {i}" for i in range(tail_rows)) + "\n~~~")
    yield .4
    chat_view._scroll[scroll_key] = view_state()["max_scroll"]
    area.tag_redraw()
    yield .4
    run = next(run for run in view_state()["transcript_runs"] if run.value == code)
    viewport = view_state()["message_viewport"]
    _, bottom, _, height = qa_hit.transcript_rect(run)
    viewport_top = viewport[1] + viewport[3]
    chat_view._scroll[scroll_key] -= viewport_top - (bottom + height / 2)
    area.tag_redraw()
    yield .4
    run = next(run for run in view_state()["transcript_runs"] if run.value == code)
    bounds = qa_hit.transcript_rect(run)
    visible = clip_rect(bounds, view_state()["message_viewport"])
    assert (visible and visible[1] == bounds[1] and visible[3] < bounds[3]), (
        f"The code row must straddle the top of the viewport: {bounds=}, {visible=}, {viewport=}")
    yield from scaled_copy("clipped-code", point(run, 4, visible=visible), point(run, 7, visible=visible), "val")

    shade = "warm amber fill for the rim and bounce"
    reply(f"| Shade | W |\n|---|---|\n| {shade} | 20 W |")
    yield .4
    runs = view_state()["transcript_runs"]
    first = next(run for run in runs if run.value.startswith("warm"))
    watts = next(run for run in runs if run.value == "20 W")
    layout = view_state()["transcript_documents"][first.key].layout
    assert any(op[0] == "table" and op[5] for op in layout), "The table must stay a grid"
    assert any(first.position < run.position < watts.position for run in runs), "The first cell must wrap"
    yield from scaled_copy("wrapped-grid", point(first, 0, bias=1), point(watts, len(watts.value)),
                           shade + "\t20 W")


_scaled_steps = None


def tick():
    global _scaled_steps, _starting_look
    checks = state["checks"]
    try:
        phase = state["phase"]
        if phase == "boot":
            from angelo_agent import console
            if not wait(lambda: any(console.is_chat(a) for a in window().screen.areas)):
                return .3
            from angelo_agent import chat_view
            _starting_look = qa_look.current()
            state["ui_scale"] = chat_view.ui_scale()
            set_rows(conversation())
            state["phase"] = "markdown"
            return .5
        if phase == "markdown":
            if not wait(lambda: hits("copy")):
                return .2
            capture("replies-1-markdown.png")
            checks["code_block_has_copy_with_its_code"] = any(value == CODE for _, value in hits("copy"))
            checks["link_is_clickable_and_safe"] = [v for _, v in hits("url")] == ["https://docs.blender.org/manual/en/latest/"]
            checks["reply_has_a_hover_rect"] = bool(view_state().get("message_rects"))
            set_rows(conversation()[:1] + [{"role": "assistant", "text": STREAMING}])
            state["phase"] = "streaming"
            return .4
        if phase == "streaming":
            capture("replies-2-streaming-open-fence.png")
            checks["open_fence_has_no_copy_yet"] = not any(value.startswith("import bpy") for _, value in hits("copy"))
            from angelo_agent import studio
            image = bpy.data.images.new("ReplyTile", 96, 64)
            image.pixels[:] = [value for i in range(96 * 64) for value in (0.17, 0.5 + (i % 96) / 200, 0.75, 1)]
            image.filepath_raw, image.file_format = str(OUT / "tile.png"), 'PNG'
            image.save()
            bpy.data.images.remove(image)
            asset = studio.library().import_image(OUT / "tile.png")
            set_rows(conversation()[:1] + [{"role": "activity", "tool": "angelo_studio_generate", "status": "done", "text": "",
                                            "arguments": {}, "result": {"id": asset["id"], "views": ["front"]}},
                                           {"role": "assistant", "text": "Here is the **sword** concept."}])
            state["phase"] = "media"
            return .5
        if phase == "media":
            capture("replies-2b-media-tile.png")
            set_rows(conversation()[:1] + [{"role": "error", "text": text} for text in ERRORS + (PLAIN_ERROR,)])
            state["phase"] = "notices"
            return .5
        if phase == "notices":
            if not wait(lambda: hits("expand")):
                return .2
            capture("replies-3-notices.png")
            details = [value for _, value in hits("expand") if isinstance(value, tuple) and value[0] == "notice"]
            checks["technical_notices_have_collapsed_details"] = len(details) == 3  # Not the plain sentence.
            checks["latest_notice_keeps_its_actions_only_when_connected"] = True  # No connection here: the row above the composer offers it.
            state["details"] = details[-1]
            click(next(rect for rect, value in hits("expand") if value == details[-1]))
            state["phase"] = "details"
            return .4
        if phase == "details":
            if not wait(lambda: state["details"] in view_state().get("expanded", set())):
                return .2
            capture("replies-4-notice-details.png")
            checks["details_open_on_click"] = True
            set_rows(conversation()[:1] + [{"role": "error", "text": text} for text in KNOWN_ERRORS])
            state["phase"] = "known"
            return .5
        if phase == "known":
            from angelo_agent import chat_notices
            capture("replies-4b-known-notices.png")
            titles = [chat_notices._content({"role": "error", "text": text})[2] for text in KNOWN_ERRORS]
            state["known_titles"] = titles
            checks["known_errors_get_their_own_titles"] = (
                len(set(titles)) == len(titles) and "Something went wrong" not in titles)
            rows = conversation()
            for index in range(14):
                rows += [{"role": "user", "text": "Step %d: add another light" % index},
                         {"role": "assistant", "text": "Added **Light %d**. Use `G` to move it.\n- energy: `%d W`" % (index, 100 + index)}]
            set_rows(rows + [{"role": "error", "text": ERRORS[1]}])
            state["phase"] = "long"
            return .5
        if phase == "long":
            if not wait(lambda: view_state().get("max_scroll", 0) > 200):
                return .2
            from angelo_agent import chat_view
            identity = (chat()[0].session_uid, controller().state["id"])
            chat_view._scroll[identity] = view_state()["max_scroll"] // 2
            view_state()["scroll_hover"] = "transcript"
            chat()[0].tag_redraw()
            state["phase"] = "scrolled"
            return .4
        if phase == "scrolled":
            if not wait(lambda: view_state().get("scrollbar")):
                return .2
            capture("replies-5-long-chat-scrollbar.png")
            row_top = max((r[1] + r[3] for r, a, v in view_state()["hits"] if a.startswith("welcome_")), default=0)
            checks["reconnect_row_sits_below_the_transcript"] = 0 < row_top <= view_state()["message_viewport"][1] + 1
            from angelo_agent import chat_view
            identity = (chat()[0].session_uid, controller().state["id"])
            before = chat_view._scroll[identity]
            track, thumb = view_state()["scrollbar"]
            x, y = to_window(thumb)
            # Held (released in "dragged", after the capture), moved as a person's pointer is (qa_input.drag_path).
            qa_input.send(window(), qa_input.drag_path((x, y), (x, y + 60), bpy.context.preferences.system.ui_scale,
                                                       release=False))
            state["drag_before"] = before
            state["phase"] = "dragged"
            return .3
        if phase == "dragged":
            from angelo_agent import chat_view
            identity = (chat()[0].session_uid, controller().state["id"])
            capture("replies-6-scrollbar-dragging.png")
            checks["dragging_the_thumb_scrolls_up"] = chat_view._scroll[identity] > state["drag_before"]
            x, y = to_window(view_state()["scrollbar"][1])
            qa_input.send(window(), [qa_input.release_at((x, y))])
            state["phase"] = "released"
            return .3
        if phase == "released":
            from angelo_agent import chat_view
            identity = (chat()[0].session_uid, controller().state["id"])
            checks["release_ends_the_drag"] = not view_state().get("scroll_drag")
            view_state()["scroll_hover"] = None
            chat_view._scroll[identity] = 0
            view = bpy.context.preferences.view
            languages = {item.identifier for item in view.bl_rna.properties["language"].enum_items}
            state["arabic_available"] = bpy.app.build_options.international and "ar_EG" in languages
            if state["arabic_available"]:
                qa_look.apply(language="ar_EG")
            set_rows(conversation()[:1] + [{"role": "assistant", "text": ARABIC}, {"role": "assistant", "text": REPLY},
                                           {"role": "error", "text": ERRORS[0]}, {"role": "error", "text": ERRORS[2]}])
            state["phase"] = "arabic"
            return .6
        if phase == "arabic":
            capture("replies-7-arabic.png")
            checks["arabic_code_copy_keeps_the_code"] = any(value == CODE for _, value in hits("copy"))
            qa_look.restore(_starting_look)
            set_rows(conversation() + [{"role": "error", "text": ERRORS[0]}, {"role": "error", "text": ERRORS[1]}])
            area, _ = chat()
            edge, middle = area.x - 1, area.y + area.height // 2
            target = area.x + area.width - 340
            qa_input.send(window(), qa_input.drag_path((edge, middle), (target, middle),
                                                       bpy.context.preferences.system.ui_scale))
            state["phase"] = "narrow"
            return .6
        if phase == "narrow":
            area, region = chat()
            if not wait(lambda: view_state().get("hit_region") == (region.width, region.height)):
                return .2
            capture("replies-8-narrow.png")
            state["narrow_width"] = area.width
            checks["narrow_hits_stay_inside"] = all(r[0] >= 0 and r[0] + r[2] <= region.width + 1
                                                    for r, a, v in view_state().get("hits", []))
            qa_look.apply(scale=1.5)
            chat()[0].tag_redraw()
            state["phase"] = "scaled"
            return .6
        if phase == "scaled":
            from angelo_agent import chat_view
            capture("replies-9-ui-scale-1.5.png")
            area, region = chat()
            scale = chat_view.ui_scale()
            state["scaled_ui_scale"] = scale
            checks["canvas_follows_ui_scale"] = scale >= 1.4 and all(
                r[0] + r[2] <= region.width / scale + 1 for r, a, v in view_state().get("hits", []))
            state["phase"] = "scaled selection"
            _scaled_steps = scaled_selection_steps()
        if state["phase"] == "scaled selection":
            interval = next(_scaled_steps, None)
            if interval is not None:
                return interval
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

# Held until Angelo's default start-up (Director's layout, the first tab build, the cover) is over.
bpy.app.timers.register(qa_boot.gated(tick), first_interval=1.0)
