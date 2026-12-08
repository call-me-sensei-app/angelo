# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An attached picture brought into the scene, in the real window (doc/angelo/agent_chat.rst, "Using an attachment in
the scene").

Real default start (Director); the chat connects through the stand-in ``claude`` CLI (``fake_provider_cli.py``),
then the suite attaches a picture as the paperclip does and asks for steps exactly as a provider's call does
(``Controller.request_tool``); the app's own pump raises the cards and runs what is approved, with the app's own
script confinement. Every string the chat canvas draws is recorded where it is drawn, with a window screenshot at
each moment checked.

1. Ask: ``angelo_attachment_file`` shows its card naming the file ("Bring “front.png” into the scene", the Scene
   changes chip, the picture's own case: a packed image Undo removes in one step; only this file is read and nothing
   in it runs), captured in Arabic, Japanese and at a large UI scale too. Approve by a real click:
   Angelo packs the picture as an image whose pixels are the attached picture's; the result names the image and no
   file or path; nothing is left in the chat's private copies folder and nothing goes into the file workspace every
   chat shares.
2. A confined script uses that image by name on an image empty: the empty shows the attached picture's pixels.
3. A confined script that opens the chat's own snapshot, or its private copies folder, is refused, and the agent
   reads that it was an attached file and the route, without the private path; the person's row says so too, never
   "private settings, keys".
4. Auto: the same tool runs without a card and returns the same image, changing nothing (``scene_changed: false``).
5. An attached STL comes in as objects in a new collection (its triangles and size), and one Undo takes exactly that
   step back: the model is gone, the picture's empty stays.
6. A folder attached as context (the person's Folder as context… pick): a picture in it comes in the same way
   (``{path}``, on the folder's own thread), and a hidden file in it is refused with nothing brought in.

Run through ``run_native_suites.py --gui --include test_blender_attachment_file_gui``; check
``attachment-file-gui.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import re
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-attachment-file-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_input  # noqa: E402  (the person's presses: qa_input.press, after_clicks)
import qa_look  # noqa: E402
from angelo_agent import product_env  # noqa: E402
import qa_boot  # noqa: E402
import eval_attachment_tasks as cases  # noqa: E402  (the picture and its pixel check)
from attachment_folder_delivery_fixture import own_ready_event  # noqa: E402  (a held folder copy, by its call)
import qa_text_draws  # noqa: E402

qa_text_draws.track()   # The GPU scissor followed from the first draw (card text probes).

product_env.clear('DISABLE_DEFAULT_CHAT')
fake_provider_cli.sign_in(os.environ["HOME"], "claude")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "attachment-file-gui.json"
PICTURE = "front_view"
LOAD = ("import bpy\nimage = bpy.data.images[%r]\nempty = bpy.data.objects.new('Reference', None)\n"
        "empty.empty_display_type = 'IMAGE'\nempty.data = image\nbpy.context.scene.collection.objects.link(empty)\n"
        "result = {'image': image.name, 'size': list(image.size)}\n")
PRIVATE_OPEN = "import bpy\nbpy.data.images.load(%r)\nresult = 'opened'\n"
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "drawn": {}, "replies": [],
         "binary": {"path": bpy.app.binary_path, "build_hash": bpy.app.build_hash.decode()},
         "fixture": "Stand-in claude CLI; steps requested as a provider's call does; real clicks; the app's own script "
                    "confinement; no account, network or inference"}
started = time.monotonic()
drawn_now = []


def install_recorder():
    from angelo_agent import chat_view
    if not getattr(chat_view.text, "_attachment_recorder", False):
        original = chat_view.text

        def text(value, *args, **kwargs):
            drawn_now.append(str(value))
            return original(value, *args, **kwargs)
        text._attachment_recorder = True
        chat_view.text = text


def window():
    return bpy.context.window_manager.windows[0]


def approval_window():
    from angelo_agent import live_windows
    pointer = state.get("approval_window")
    return live_windows.find(bpy.context.window_manager, live_windows.session(pointer)) if pointer else window()


def chat(source_window=None):
    from angelo_agent import console
    source_window = approval_window() if source_window is None else source_window
    area = next(a for a in source_window.screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def hits(view=None):
    if view is None:
        from angelo_agent import chat_view
        view = chat_view._views.get(chat()[0].session_uid, {})
    return view.get("popup_hits" if view.get("popover") else "hits", ())


LOOKS = [("ar", "ar_EG", 1.0), ("ja", "ja_JP", 1.0), ("en-large", "en_US", 1.6)]


def LANGUAGES():
    """The UI languages this build offers (an international build: all of LOOKS)."""
    return {item.identifier for item in bpy.context.preferences.view.bl_rna.properties["language"].enum_items}


def actions():
    return [(action, value) for _, action, value in hits()]


def click(action, value=None):
    """The person's click on a drawn chat control (an approval aimed as a person aims it: approval_arming)."""
    from angelo_agent import approval_arming, chat_view
    source_window = approval_window()
    area, region = chat(source_window)
    view = chat_view._views[area.session_uid]
    rect, _, hit_value = next(
        hit for hit in hits(view) if hit[1] == action and (value is None or hit[2] == value))
    scale = chat_view.ui_scale()
    if action in approval_arming.GRANTS:
        return qa_input.window_click(source_window, region, rect, action, scale=scale,
                                     ready=lambda: approval_arming.view(view).key_armed((action, hit_value)))
    return qa_input.window_click(source_window, region, rect, action, scale=scale)


def reading(text):
    """``text`` in reading order: a drawn Arabic row is visual (pre-shaped, reversed; ``rtl_text``), each on its own."""
    from angelo_agent import rtl_text
    return rtl_text.to_logical(text) if rtl_text.is_visual(text) else text


def compact(text):
    return "".join(reading(str(text)).split()).replace("\u200b", "")


def names_it(shown, line, name):
    """``line`` is drawn whole, or (a narrow chat, canvas_rtl.elide_name) with ``name`` shortened in its middle and
    the words around it shortened if they must be: the line's start and both ends of the name with its quotes survive
    (audit RA-7). A dropped or end-cut name never passes."""
    if compact(line) in compact(shown):
        return True
    from angelo_agent.canvas_rtl import NAME_KEEP, QUOTE_PAIRS
    before, _, after = compact(line).partition(compact(name))
    import re
    quotes = re.escape("".join(sorted({mark for pair in QUOTE_PAIRS for mark in pair})))
    pattern = (re.escape(before[:2]) + "[^" + quotes + "]*" + re.escape(before[-1] + compact(name)[:NAME_KEEP])
               + "[^…]*…[^…]*" + re.escape(compact(name)[-NAME_KEEP:] + after[:1]))
    return re.search(pattern, compact(shown)) is not None


def capture(name, *, redraw=True, owner_window=None):
    if redraw:
        drawn_now.clear()
    path = OUT / name
    with bpy.context.temp_override(window=owner_window or window()):
        if redraw:
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        state["drawn"][name] = list(drawn_now)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return " ".join(" ".join(reading(row) for row in state["drawn"][name]).split())   # Rows in reading order.


def finish(error=None):
    if state.get("finished"):
        return
    state["finished"] = True
    if token := state.pop("start_look", None):
        try:
            qa_look.restore(token)
        except Exception:
            state["look_cleanup_error"] = traceback.format_exc()
    try:
        release_folder_hold()
        release_copy_cleanup_hold()
        if steps := state.pop("team_steps", None):
            steps.close()
        if steps := state.pop("chip_steps", None):
            steps.close()
    except Exception:
        state["fixture_cleanup_error"] = traceback.format_exc()
    try:
        try:
            from angelo_agent import ui
            controller = ui.get_controller()
            controller.cancel_tools("Attachment file GUI fixture ended", persist=False)
            controller.busy = False
        finally:
            if "start_look" in state:
                qa_look.restore(state.pop("start_look"))
    except Exception:   # noqa: BLE001
        state["cleanup_error"] = traceback.format_exc()
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values())
                     and not any(state.get(key) for key in ("look_cleanup_error", "fixture_cleanup_error", "cleanup_error")))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_ATTACHMENT_FILE_GUI", json.dumps({"success": state["success"], "phase": state["phase"],
          "failed": [name for name, ok in state["checks"].items() if not ok]}), flush=True)
    # recheck2 of b6edc4dae33: the run completed and the process never quit. If it is still here in 60 s, every
    # thread's stack goes to qa/quit-hang-stacks.txt, so the next run names what holds the quit.
    import faulthandler
    state["_quit_stacks"] = open(OUT / "quit-hang-stacks.txt", "w")
    faulthandler.dump_traceback_later(60, exit=False, file=state["_quit_stacks"])
    # The main thread of a quit that hangs is in native code (recheck 2 and 5: no Python frame): its native stacks.
    if sys.platform == "darwin":
        import subprocess
        import threading
        sample = threading.Timer(60, lambda: subprocess.run(
            ["/usr/bin/sample", str(os.getpid()), "3", "-file", str(OUT / "quit-hang-native.txt")],
            check=False, capture_output=True))
        sample.daemon = True
        sample.start()
    # Quit from a fresh timer tick: the last step reopens the file (open_mainfile, load_ui=False) in this very tick,
    # after which this callback's context has no window, and a quit scheduled from it never ran (recheck 2, 5 and 7b:
    # every check passed, then the process idled in the event loop until the runner's timeout). From the next tick the
    # context has its window again and the quit runs (2026-12-01 Mac 1 diagnosis: context window None here, set there).
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None, first_interval=0.2)


def wait(condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None and not condition:
        state.setdefault("details", {})[name] = detail


def ask_for(controller, label, tool, arguments, *, delivery_owner=None):
    controller.busy, controller.cancelled = True, False
    state["asked"] = len(state["replies"])
    controller.request_tool(label, tool, arguments, state["replies"].append, delivery_owner=delivery_owner)
    chat()[0].tag_redraw()
    return controller.state["id"] + "/" + label


def reply():
    """The reply to the newest request, or None while it has none."""
    found = [r for r in state["replies"][state["asked"]:] if isinstance(r, dict)]
    return found[-1] if found else None


def approve_step(controller, key, then):
    """Click Approve (a reviewed script's first click opens it, the second runs it) until the call leaves the card."""
    call = controller.pending.get(state[key])
    if call is None or not call.approval:
        state["phase"] = then
        return .3
    assert state.setdefault(key + "_clicks", 0) < 3, "Approve clicked three times; the call still waits"
    if ("approve", state[key]) in actions():
        click("approve", state[key])
        state[key + "_clicks"] += 1
    return .4


def fixture_context():
    """Give timer-driven fixtures this script's helpers after Blender's script namespace has closed."""
    return SimpleNamespace(OUT=OUT, state=state, cases=cases, window=window, actions=actions,
                           chat=chat, drawn_now=drawn_now,
                           ask_for=ask_for, capture=capture, check=check, click=click, compact=compact,
                           history=history, hold_folder_delivery=hold_folder_delivery,
                           release_folder_hold=release_folder_hold, reply=reply, undo_action=undo_action, wait=wait)


def attach_picture(controller):
    """The picture, attached as the paperclip attaches it: a private snapshot in the chat's references."""
    source = cases.write_file(cases.case("attach_reference_picture"), OUT)
    record, = controller.references.import_images([str(source)], controller.attachments)
    controller.attachments.append(record)
    controller.turn_attachments = [record]   # As the turn that sends it holds them (Controller._start_turn).
    return record


def undo_action(action):
    with bpy.context.temp_override(window=window()):
        return getattr(bpy.ops.ed, action)()


def history():
    stack = bpy.context.window_manager.undo_stack
    return (stack.active_index, [(step.as_pointer(), step.type, step.name, step.is_substep)
                                for step in stack.steps])


def hold_folder_delivery(controller, call_id):
    """Simulate a modal edit at the input shared by the event and tool pumps."""
    from angelo_agent import edit_tool_hold
    global _folder_hold
    original = _folder_hold = edit_tool_hold._scan
    edit_tool_hold._scan = lambda: "Move" if call_id in controller.delegate_jobs else original()


_folder_hold = None


def release_folder_hold():
    global _folder_hold
    if _folder_hold is not None:
        from angelo_agent import edit_tool_hold
        edit_tool_hold._scan = _folder_hold
        _folder_hold = None


_copy_cleanup_hold = None


def hold_copy_cleanup(copy):
    """Refuse deletion only for this delivery's private payload."""
    original = Path.unlink
    attempts = []

    def unlink(path, *args, **kwargs):
        if path == copy.path:
            attempts.append(path)
            raise PermissionError("Fixture attachment is still shared")
        return original(path, *args, **kwargs)

    global _copy_cleanup_hold
    _copy_cleanup_hold = patch.object(Path, "unlink", unlink)
    _copy_cleanup_hold.start()
    state["held_cleanup_copy"], state["cleanup_attempts"] = copy, attempts


def release_copy_cleanup_hold():
    global _copy_cleanup_hold
    if _copy_cleanup_hold is not None:
        _copy_cleanup_hold.stop()
        _copy_cleanup_hold = None


def catalogue_quoted(message, name):
    """The quoted field as the active language's catalogue writes it around ``{name}``: the quote mark adjoining the
    field on each side and any space between it and the name, else the bare name. Read from the translation alone,
    never from the card's own bounds (the review of bcf643173f3, MUST 7)."""
    from angelo_agent import rtl_text
    from angelo_agent.ui_text import QUOTE_PAIRS
    template = bpy.app.translations.pgettext_iface(message)
    if rtl_text.has_rtl(template):
        template = rtl_text.to_logical(template)
    lead, _, tail = template.partition("{name}")
    left, right = lead.rstrip(), tail.lstrip()
    if (left[-1:], right[:1]) not in QUOTE_PAIRS and (left[-1:], right[:1]) != ("'", "'"):   # Korean: ASCII.
        return name
    return lead[len(left) - 1:] + name + tail[:len(tail) - len(right) + 1]


def quoted_attachment_layout(call):
    """Use the real card draw and picture slot, including widths smaller than its usual chat editor."""
    from angelo_agent import approval_review, attachment_approvals, canvas_rtl, chat_card_draw, chat_view
    from angelo_agent import studio_media_tiles, ui_kit_status
    from angelo_agent.ui_text import iface_

    original_draw, original_text, original_picture = chat_card_draw.draw, chat_view.text, studio_media_tiles.picture
    original_chip = ui_kit_status.draw_chip

    def clears(rect, frame):
        return (rect[0] + rect[2] <= frame[0] or frame[0] + frame[2] <= rect[0]
                or rect[1] + rect[3] <= frame[1] or frame[1] + frame[3] <= rect[1])

    area, region = chat()
    view = chat_view._views[area.session_uid]
    old_labels, old_expanded = call.target_labels, set(view["expanded"])
    name = "Schicht" * 18 + "-Nord-73.png"
    call.target_labels = {"file": name}
    view["expanded"].add(("approval", call.id))
    try:
        for locale in ("de_DE", "ar_EG", "ko_KR", "fr_FR"):
            check(locale + "_attachment_locale_available", locale in LANGUAGES())
            scales = set()
            for requested_scale, narrow in ((1.0, 150), (1.6, 168)):
                with qa_look.look(language=locale, scale=requested_scale):
                    _, title = approval_review._approval_message_with_title(call, call.arguments, call.target_labels)
                    samples = []

                    def draw(role, message, rows, key, top, bottom, ctx):
                        if role != "approval" or key != call.id:
                            return original_draw(role, message, rows, key, top, bottom, ctx)
                        titles, pictures, chips = [], [], []
                        size = ctx["size"]

                        def pixels(rect):
                            return tuple(value * chat_view._scale for value in canvas_rtl.drawn(rect))

                        def record_text(value, x, y, drawn_size, *args, **kwargs):
                            if value.strip() and drawn_size == size + 3 and kwargs.get("shaped") is False:
                                extent = chat_view.measure(value, drawn_size, shaped=False)
                                titles.append((value, pixels((x, y, extent, drawn_size))))
                            return original_text(value, x, y, drawn_size, *args, **kwargs)

                        def record_picture(path, rect):
                            shown = original_picture(path, rect)
                            if shown:
                                x, y, w, h = rect
                                pictures.append(pixels((x - 1, y - 1, w + 2, h + 2)))
                            return shown

                        def record_chip(view, rect, *args, **kwargs):
                            chips.append(pixels(rect))
                            return original_chip(view, rect, *args, **kwargs)

                        with (patch.object(chat_view, "text", record_text),
                              patch.object(studio_media_tiles, "picture", record_picture),
                              patch.object(ui_kit_status, "draw_chip", record_chip)):
                            narrow_card = dict(message)
                            extra = chat_card_draw.approval_header(narrow_card, title, narrow, size)
                            # Draw at a controlled scaled width with the real header and picture placement.
                            narrow_ctx = dict(ctx, width=narrow, state={"hits": []})
                            original_draw(role, narrow_card, rows, key, top, bottom - extra, narrow_ctx)
                            samples.append(("narrow", tuple(titles), tuple(pictures), tuple(chips), chat_view._scale))
                            titles.clear()
                            pictures.clear()
                            chips.clear()
                            with patch.object(chat_card_draw, "_code", details_probe):
                                original_draw(role, message, rows, key, top, bottom, ctx)
                            samples.append(("normal", tuple(titles), tuple(pictures), tuple(chips), chat_view._scale))

                    blocks, original_code = [], chat_card_draw._code

                    def details_probe(rows, y, width, size, line_height, band, font):
                        """This card's Details block: its rows in view (baselines in the band, as the chat draws), the
                        strings each ``chat_view.text`` call would submit (shaped as it shapes them) and the glyphs
                        actually submitted to blf while it drew (qa_text_draws), with their boxes and scissors."""
                        import qa_text_draws
                        handed, paint = [], chat_view.text

                        def record(value, *args, **kwargs):
                            # Positional after the value: x, y, size, color, font, shaped.
                            shaped = kwargs.get("shaped", args[5] if len(args) > 5 else True)
                            handed.append(canvas_rtl.visual(str(value)) if shaped else str(value))
                            return paint(value, *args, **kwargs)
                        recorder = qa_text_draws.Recorder()
                        with recorder, patch.object(chat_view, "text", record):
                            recorder.recording = True
                            result = original_code(rows, y, width, size, line_height, band, font)
                        top = y - 8 - line_height + 6
                        kept = [(row[0], top - index * line_height) for index, row in enumerate(rows)
                                if band[0] - line_height <= top - index * line_height <= band[1]]
                        visible = [row for row, _baseline in kept]
                        places = [qa_text_draws.placement(baseline, line_height, band) for row, baseline in kept
                                  if str(row).strip()]
                        at = [baseline * chat_view._scale for row, baseline in kept if str(row).strip()]
                        blocks.append({"visible": visible, "handed": handed, "draws": recorder.draws, "places": places,
                                       "viewport": qa_text_draws.intended(view["message_viewport"],
                                                                          chat_view._scale), "at": at})   # As laid out.
                        return result

                    label = "%s-%.1f" % (locale, requested_scale)
                    with patch.object(chat_card_draw, "draw", draw):
                        area.tag_redraw()
                        capture("att-1-quoted-" + label + ".png")
                    scales.update(scale for _, _, _, _, scale in samples)
                    check(label + "_both_widths_draw_title_picture_and_status",
                          {kind for kind, words, pictures, chips, _ in samples if words and pictures and chips}
                          == {"normal", "narrow"})
                    for kind in ("normal", "narrow"):
                        bounds = [(text, rect, picture) for mode, words, pictures, _, _ in samples if mode == kind
                                  for text, rect in words for picture in pictures]
                        chip_bounds = [(rect, picture) for mode, _, pictures, chips, _ in samples if mode == kind
                                       for rect in chips for picture in pictures]
                        check(label + "_" + kind + "_measured_title_clears_picture", bool(bounds) and all(
                            clears(rect, picture) for _, rect, picture in bounds), bounds)
                        check(label + "_" + kind + "_measured_status_clears_picture", bool(chip_bounds) and all(
                            clears(rect, picture) for rect, picture in chip_bounds), chip_bounds)
                    normal_title = next(("".join(text for text, _ in words) for kind, words, _, _, _ in samples
                                         if kind == "normal"), "")
                    if locale == "de_DE":
                        check(label + "_header_keeps_german_closing_quote_and_suffix", "73.png“" in normal_title, normal_title)
                    # The Details this card drew, read back through each row's own source (rtl_isolate keeps it for
                    # a row cut from an owned logical source, Latin-only rows too), must hold the quoted field as the
                    # language's own catalogue quotes it, quotes included, contiguous across the wrap, and the title
                    # must carry the field's bounds (no fall-back to the bare name). The glyphs submitted to blf must
                    # be exactly what each row's draw handed on, in order, every row touching its scissor and the
                    # rows between the first and the last wholly inside it (the reviews of a8e4be4adc2, f4a849770ff
                    # and bcf643173f3, MUST 7: a drawer that drops the closing quote on its way to the glyphs fails).
                    import qa_text_draws
                    from angelo_agent import rtl_isolate, rtl_text
                    logical, bounds = title.source[0] if title.source else title.value, title.filename
                    quoted = rtl_text.strip_isolates(logical[bounds.opening:bounds.closing]) if bounds else None
                    expected = catalogue_quoted(attachment_approvals.TITLE_NAMED, name)

                    def own(row):
                        source = rtl_isolate._source(row)
                        if source is not None:
                            return rtl_text.strip_isolates(source)
                        return reading(str(row))
                    block = blocks[-1] if blocks else {"visible": [], "handed": [], "draws": [], "places": []}
                    details = "".join(own(row) for row in block["visible"])
                    inked = [d for d in block["draws"] if d.inked]   # A blank separator puts no glyph down.
                    submitted = [draw.text for draw in block["draws"]]
                    wanted_rows = [str(row).rstrip() for row in block["visible"] if str(row).strip()]
                    judged_rows = qa_text_draws.judge_rows(block["draws"], wanted_rows, block["places"],
                                                           block.get("viewport"), block.get("at"))
                    # Each row whole, cut or past the band as the layout places it (3ebfb6d2fba, a428a4e5999).
                    in_clip = judged_rows["submitted"] and judged_rows["placed"]
                    # The rows that carry the quoted field (by their own sources) must fit the scissor whole.
                    rows_read = [own(row) for row in block["visible"] if str(row).strip()]
                    start = "".join(rows_read).find(expected)
                    spans, at = [], 0
                    for text in rows_read:
                        spans.append((at, at + len(text)))
                        at += len(text)
                    holding = [i for i, (a, b) in enumerate(spans) if start >= 0 and a < start + len(expected)
                               and b > start]
                    quote_shown = bool(holding) and len(inked) == len(rows_read) and all(
                        inked[i].shown() for i in holding)
                    state.setdefault("details_read", {})[label] = {"quoted": quoted, "expected": expected,
                                                                   "read": details[:400], "in_clip": in_clip,
                                                                   "quote_rows": holding, "quote_shown": quote_shown}
                    check(label + "_expanded_details_paint_the_rows_in_view",
                          bool(block["visible"]) and [h.rstrip() for h in block["handed"] if h.strip()]
                          == [str(row).rstrip() for row in block["visible"] if str(row).strip()]
                          and submitted == block["handed"] and in_clip)
                    check(label + "_expanded_details_keep_the_complete_filename",
                          quoted is not None and quoted == expected and expected in details and name in expected
                          and quote_shown, details)
                    check(label + "_expanded_details_describe_the_picture",
                          compact(iface_(attachment_approvals.BODY_PICTURE)) in compact(details), details)
                    check(label + "_ordinary_actions_visible",
                          all((action, call.id) in actions() for action in ("approve", "decline", "review")))
            check(locale + "_actual_scale_changed", len(scales) == 2, sorted(scales))
    finally:
        call.target_labels = old_labels
        view["expanded"] = old_expanded
        region.tag_redraw()


def thumbnail_free_attachment_layout(call, case):
    """Measure the actual fonts and viewport with the real approval card in a narrowed editor."""
    import gpu
    from angelo_agent import canvas_rtl, chat_card_draw, chat_view

    area, region = chat()
    original_width, original_region_width = area.width, region.width
    original_draw, original_text = chat_card_draw.draw, chat_view.text

    def resize(desired):
        import qa_input
        return (yield from qa_input.resize_area(approval_window(), area, desired))

    for locale, scale, width in (("de_DE", 1, 150), ("ar_EG", 1.6, 168)):
        with qa_look.look(language=locale, scale=scale):
            label = f"att-{case}-{locale}"
            samples = []

            def draw(role, message, rows, key, top, bottom, ctx):
                if role != "approval" or key != call.id:
                    return original_draw(role, message, rows, key, top, bottom, ctx)
                chips = message["header_chips"]
                labels = {chip[1] if len(chip) == 2 else chip[0] for chip in chips}
                measured = []
                actual_scale = chat_view._scale
                left = chat_card_draw.LEFT
                inner = (left * actual_scale, (ctx["width"] - left) * actual_scale)
                clip = gpu.state.scissor_get()
                expected_clip = chat_view._scissor(*ctx["state"]["message_viewport"])

                def record(value, x, y, size, color=None, font=None, shaped=True):
                    if value in labels:
                        w = chat_view.measure(value, size, font, shaped=shaped)
                        drawn_x, _, _, _ = canvas_rtl.drawn((x, y, w, 0))
                        measured.append((value, drawn_x * actual_scale, (drawn_x + w) * actual_scale))
                    return original_text(value, x, y, size, color, font, shaped)

                with patch.object(chat_view, "text", record):
                    original_draw(role, message, rows, key, top, bottom, ctx)
                right = ctx["width"] - left
                chip_ends = [left + sum(map(chat_card_draw._chip_width, line))
                             + max(0, len(line) - 1) * chat_card_draw.CHIP_GAP
                             for line in chat_card_draw.chip_rows(chips, ctx["width"], message["header_reserve"])]
                samples.append({"native_width": ctx["width"] * actual_scale, "layout_width": ctx["width"],
                                "picture": message["picture_size"], "labels": sorted(labels), "text": measured,
                                "inner": inner, "clip": list(clip), "expected_clip": list(expected_clip),
                                "after_clip": list(gpu.state.scissor_get()), "chip_ends": chip_ends, "right": right})

            moved = False
            try:
                with bpy.context.temp_override(window=approval_window()):
                    bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
                raster_scale = chat_view.ui_scale()
                moved = 'FINISHED' in (yield from resize(round(width * raster_scale)))
                check(label + "_resized", moved)
                if not moved:
                    continue
                while not wait(lambda: abs(region.width / raster_scale - width) <= 5):
                    yield
                with patch.object(chat_card_draw, "draw", draw):
                    area.tag_redraw()
                    capture(label + ".png", owner_window=approval_window())
                check(label + "_uses_actual_narrow_width", bool(samples) and all(
                    round(s["native_width"]) == region.width and abs(s["layout_width"] - width) <= 5
                    for s in samples), samples)
                check(label + "_both_chips_fit_without_picture", bool(samples) and all(
                    not s["picture"] and len(s["labels"]) == 2 and all(end <= s["right"] + .001 for end in s["chip_ends"])
                    for s in samples), samples)
                check(label + "_font_fits_inside_normal_viewport_clip", bool(samples) and all(
                    s["clip"] == s["expected_clip"] == s["after_clip"]
                    and {value for value, _, _ in s["text"]} == set(s["labels"])
                    and all(s["inner"][0] - .001 <= x <= end <= s["inner"][1] + .001
                            and s["clip"][0] <= x <= end <= s["clip"][0] + s["clip"][2]
                            for _, x, end in s["text"]) for s in samples), samples)
            finally:
                # Restored as it was resized (the pointer on the edge first), unless the steps are being closed: a
                # closing generator may not wait.
                if moved and sys.exc_info()[0] is not GeneratorExit:
                    check(label + "_resize_restored", 'FINISHED' in (yield from resize(original_width)))
                area.tag_redraw()
            while not wait(lambda: region.width == original_region_width):
                yield


def tick():
    try:
        assert time.monotonic() - started < 240, "Attachment file fixture timed out in " + state["phase"]
        from angelo_agent import attachment_file, attachment_refusal, director, quick_connect, ui
        from angelo_agent.ui_text import iface_
        phase = state["phase"]
        controller = ui.get_controller()
        if phase == "chip_layout":
            try:
                next(state["chip_steps"])
                return .2
            except StopIteration:
                state.pop("chip_steps")
                state["phase"] = state.pop("after_chip_layout")
                return .3
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: not ui._authentication.running
                        and ("welcome_connect", "claude_subscription") in actions()):
                return .2
            install_recorder()
            click("welcome_connect", "claude_subscription")
            state["phase"] = "connected"
            return .3
        if phase == "connected":
            if not wait(lambda: quick_connect.flow("claude_subscription") is None and controller.models
                        and ui.connection_available()):
                return .2
            check("starts_in_director_mode", director.is_director(window()))
            check("the_file_is_unsaved", not bpy.data.filepath)
            state["objects_before"] = sorted(o.name for o in bpy.data.objects)
            record = attach_picture(controller)
            state["record"] = {"id": record["id"], "name": record["name"], "path": record["path"]}
            controller.set_options(approval="ASK")
            state["copy"] = ask_for(controller, "att-ask", "angelo_attachment_file", {"reference": record["id"]})
            state["phase"] = "ask_card"
            return .3
        if phase == "ask_card":
            if not wait(lambda: ("approve", state["copy"]) in actions()):
                return .2
            shown = capture("att-1-ask-card.png")
            check("ask_card_names_the_file", names_it(shown, iface_("Bring “{name}” into the scene", name="front.png"),
                                                      "front.png"), shown)
            from angelo_agent import attachment_approvals
            for name, text in (("packed", iface_(attachment_approvals.BODY_PICTURE)),
                               ("not_run", iface_(attachment_approvals.WARNING))):
                check("ask_card_shows_" + name, compact(text) in compact(shown), shown)
            check("ask_card_says_the_picture_case_only",
                  compact(iface_(attachment_approvals.BODY_MODEL)) not in compact(shown), shown)
            chips = state["drawn"]["att-1-ask-card.png"]
            check("ask_chip_says_scene_changes", iface_("Scene changes") in chips, chips)
            state["phase"] = "quoted_attachment"
            return .2
        if phase == "quoted_attachment":
            from angelo_agent import studio_tile_previews
            if not wait(lambda: studio_tile_previews.previews().texture(state["record"]["path"]) is not None):
                return .2
            quoted_attachment_layout(controller.pending[state["copy"]])
            state["looks"] = [look for look in LOOKS if look[1] in LANGUAGES()]
            check("every_look_language_is_offered", len(state["looks"]) == len(LOOKS), sorted(LANGUAGES()))
            state["start_look"] = qa_look.current()
            state["phase"] = "ask_looks"
            return .2
        if phase == "ask_looks":   # The same card in Arabic (right to left), Japanese and a large UI scale.
            if state.get("look"):
                key, language, _ = state.pop("look")
                shown = capture("att-1-ask-card-%s.png" % key)
                from angelo_agent import attachment_approvals
                if language != "en_US":   # Translated where drawn: no English sentence of the card is left.
                    check("ask_card_%s_is_translated" % key, not any(compact(english) in compact(shown) for english in (
                        attachment_approvals.BODY_PICTURE, attachment_approvals.WARNING)), shown)
                else:
                    check("ask_card_%s_keeps_every_sentence" % key, compact(iface_(attachment_approvals.WARNING))
                          in compact(shown), shown)
                check("ask_card_%s_keeps_its_buttons" % key, ("approve", state["copy"]) in actions())
            if state["looks"]:
                state["look"] = state["looks"].pop(0)
                _, language, scale = state["look"]
                qa_look.apply(language=language, scale=scale)
                return .6
            qa_look.restore(state["start_look"])
            state.pop("start_look")
            state["phase"] = "ask_approve"
            return .6
        if phase == "ask_approve":
            return approve_step(controller, "copy", "ask_done")
        if phase == "ask_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = state["copy_result"] = reply()
            image = bpy.data.images.get(str(result.get("image")))
            check("the_picture_is_packed_in_the_file", image is not None and image.packed_file is not None
                  and image in cases.matching_images(bpy, PICTURE), result)
            check("the_result_is_a_scene_change_naming_no_file",
                  result.get("scene_changed") is True and not {"file", "path", "_copy"} & set(result), result)
            check("the_image_keeps_no_private_path", image is not None and ui.state_directory() not in image.filepath_raw
                  and controller.state["id"] not in image.filepath_raw, image and image.filepath_raw)
            stored = [entry.filepath for entry in image.packed_files] if image is not None else []
            written = Path(ui.state_directory()).parent / "attachment-packed-entry.blend"
            bpy.data.libraries.write(str(written), {image})   # What a saved .blend keeps, read back from disk.
            with bpy.data.libraries.load(str(written)) as (source, target):
                target.images = list(source.images)
            kept = [[entry.filepath for entry in i.packed_files] for i in target.images if i is not None]
            check("the_packed_entry_and_a_saved_file_keep_only_the_bare_name", bool(stored) and kept == [stored] and all(
                path.startswith("//") and "/" not in path[2:] and "\\" not in path[2:] for path in stored), [kept, stored])
            written.unlink(missing_ok=True), [bpy.data.images.remove(i) for i in target.images if i is not None]
            copies = Path(ui.state_directory()) / attachment_file.FOLDER / controller.state["id"]
            check("no_copy_is_left_behind", not copies.exists() or not any(copies.iterdir()))
            check("nothing_goes_into_the_shared_workspace", not (Path(controller.workspace) / "attachments").exists())
            check("no_object_is_added_by_a_picture", sorted(o.name for o in bpy.data.objects) == state["objects_before"])
            check("the_result_says_how_to_use_it", "bpy.data.images[image]" in str(result.get("note")), result)
            state["copies"] = str(copies)
            shown = capture("att-2-brought-in.png")
            check("the_row_names_the_file_it_brought_in",
                  names_it(shown, iface_("Brought in “{name}”", name="front.png"), "front.png"), shown)
            from angelo_agent import chat_rows_under   # Where it went, under the row (audit RA-3/RA-4).
            check("the_row_says_where_the_picture_went", compact(iface_(chat_rows_under.PICTURE,
                  name=str(state["copy_result"].get("image")))) in compact(shown), shown)
            state["load"] = ask_for(controller, "att-load", "angelo_execute_python",
                                    {"description": "Put the attached front view on an image empty",
                                     "code": LOAD % str(result.get("image"))})
            state["phase"] = "load_approve"
            return .3
        if phase == "load_approve":
            if not wait(lambda: ("approve", state["load"]) in actions() or controller.pending.get(state["load"]) is None):
                return .2
            return approve_step(controller, "load", "load_done")
        if phase == "load_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = state["load_result"] = reply()
            empty = bpy.data.objects.get("Reference")
            check("the_script_ran_confined_and_used_the_image", result.get("success") is True and "error" not in result,
                  result)
            check("an_image_empty_shows_the_attached_picture", empty is not None and empty.empty_display_type == 'IMAGE'
                  and empty.data in cases.matching_images(bpy, PICTURE))
            capture("att-3-reference-in-scene.png")
            state["private"] = ask_for(controller, "att-private", "angelo_execute_python",
                                       {"description": "Open the attachment where the chat keeps it",
                                        "code": PRIVATE_OPEN % state["record"]["path"]})
            state["phase"] = "private_approve"
            return .3
        if phase == "private_approve":
            if not wait(lambda: ("approve", state["private"]) in actions() or controller.pending.get(state["private"]) is None):
                return .2
            return approve_step(controller, "private", "private_done")
        if phase == "private_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = state["private_result"] = reply()
            error = str(result.get("error", ""))
            check("the_snapshot_stays_refused", "ScriptConfined" in error, result)
            check("the_agent_reads_it_was_an_attachment_and_the_route",
                  attachment_refusal.LEAD in error and state["record"]["id"] in error
                  and "angelo_attachment_file" in error, error)
            check("never_settings_or_keys", "private settings, keys" not in error, error)
            check("never_the_private_path", state["record"]["path"] not in json.dumps(result), error)
            shown = capture("att-4-snapshot-refused.png")
            check("the_refused_row_says_why_under_it",   # The person reads what the agent reads (audit RA-2).
                  compact(iface_(attachment_refusal.PERSON)) in compact(shown), shown)
            from angelo_agent import activity_text   # The failed step's headline when the person opens it.
            check("the_person_reads_it_was_an_attached_file",
                  activity_text.friendly_error(error) == iface_(attachment_refusal.PERSON), error)
            state["copies_open"] = ask_for(controller, "att-copies", "angelo_execute_python",
                                           {"description": "Open the chat's private copies folder",
                                            "code": PRIVATE_OPEN % (state["copies"] + "/x.png")})
            state["phase"] = "copies_approve"
            return .3
        if phase == "copies_approve":
            if not wait(lambda: ("approve", state["copies_open"]) in actions()
                        or controller.pending.get(state["copies_open"]) is None):
                return .2
            return approve_step(controller, "copies_open", "copies_done")
        if phase == "copies_done":
            if not wait(lambda: reply() is not None):
                return .2
            error = str(reply().get("error", ""))
            check("the_copies_folder_is_refused_to_scripts", "ScriptConfined" in error
                  and attachment_refusal.FOLDER in error, error)
            check("the_copies_folder_is_never_named", state["copies"] not in error, error)
            from angelo_agent import grant_guard   # The person picks Auto: the harness stands in.
            grant_guard.harness(controller.set_options, approval="AUTO_BOUNDED")
            state["again"] = ask_for(controller, "att-auto", "angelo_attachment_file",
                                     {"reference": state["record"]["id"]})
            state["phase"] = "auto_done"
            return .3
        if phase == "auto_done":
            if not wait(lambda: reply() is not None):
                check("auto_shows_no_card", ("approve", state["again"]) not in actions())
                return .2
            result = reply()
            check("auto_returns_the_same_image_unchanged", result.get("scene_changed") is False
                  and result.get("image") == state["copy_result"].get("image")
                  and result.get("image_status") == "reused" and "Undo step" not in result.get("note", ""), result)
            capture("att-5-auto-again.png")
            image = bpy.data.images[result["image"]]
            state["repaired_name"], state["digested_path"] = image.name, image.filepath_raw
            image.filepath_raw = image.packed_files[0].filepath = "//Legacy picture.png"
            bpy.data.objects["Reference"].location.x = 0.375
            ask_for(controller, "att-repair", "angelo_attachment_file", {"reference": state["record"]["id"]})
            state["phase"] = "repair_done"
            return .3
        if phase == "repair_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = reply()
            image = bpy.data.images[state["repaired_name"]]
            check("legacy_reuse_repairs_paths_with_undo", result.get("image_status") == "repaired"
                  and result.get("scene_changed") is True and image.filepath_raw == state["digested_path"], result)
            check("repair_undo_finishes", undo_action("undo") == {'FINISHED'})
            image = bpy.data.images[state["repaired_name"]]
            check("one_undo_restores_legacy_paths_and_keeps_the_previous_edit",
                  image.filepath_raw == image.packed_files[0].filepath == "//Legacy picture.png"
                  and bpy.data.objects["Reference"].location.x == 0.375)
            check("repair_redo_finishes", undo_action("redo") == {'FINISHED'})
            image = bpy.data.images[state["repaired_name"]]
            check("one_redo_restores_repaired_paths",
                  image.filepath_raw == image.packed_files[0].filepath == state["digested_path"])
            controller = ui.get_controller()
            source = cases.write_file(cases.case("attach_folder_reference"), OUT)
            record, = controller.references.import_images([str(source)], controller.attachments)
            controller.turn_attachments = [record]
            state["undo_enabled"] = bpy.context.preferences.edit.use_global_undo
            bpy.context.preferences.edit.use_global_undo = False
            ask_for(controller, "att-undo-off", "angelo_attachment_file", {"reference": record["id"]})
            state["phase"] = "undo_off_done"
            return .3
        if phase == "undo_off_done":
            if not wait(lambda: reply() is not None):
                return .2
            bpy.context.preferences.edit.use_global_undo = state["undo_enabled"]
            result = reply()
            check("disabled_global_undo_refuses_a_new_picture", result.get("scene_changed") is False
                  and "Global Undo" in result.get("error", "") and not cases.matching_images(bpy, "side_view"), result)
            source = cases.write_file(cases.case("attach_stl_part"), OUT)
            record, = controller.references.import_images([str(source)], controller.attachments)
            controller.turn_attachments = [record]
            state["objects_before_model"] = sorted(o.name for o in bpy.data.objects)
            state["model_reference"] = record["id"]
            from angelo_agent import console, live_windows
            manager = bpy.context.window_manager
            existing = {candidate.as_pointer() for candidate in live_windows.windows(manager)}
            with bpy.context.temp_override(window=window()):
                assert bpy.ops.wm.window_new_main() == {'FINISHED'}
            opened, = [candidate for candidate in live_windows.windows(manager)
                       if candidate.as_pointer() not in existing]
            other = bpy.data.scenes.new("Attachment approval bystander")
            opened.scene = other
            if not any(console.is_chat(area) for area in opened.screen.areas):
                area = next(area for area in opened.screen.areas if area.type == 'VIEW_3D')
                ui.setup_chat_area(opened, area)
            state["approval_window"] = opened.session_uid
            state["bystander_scene"], state["own_scene"] = other.name, window().scene.session_uid
            check("ask_click_uses_two_windows_on_different_scenes", window().scene != opened.scene)
            bpy.data.objects["Reference"].location.z = 0.875  # Live edit since the preceding Undo snapshot.
            controller.set_options(approval="ASK")
            state["model"] = ask_for(controller, "att-model", "angelo_attachment_file", {"reference": record["id"]})
            state["phase"] = "model_card"
            return .3
        if phase == "model_card":
            if not wait(lambda: ("approve", state["model"]) in actions()):
                return .2
            state["chip_steps"] = thumbnail_free_attachment_layout(controller.pending[state["model"]], "direct-model")
            state["after_chip_layout"], state["phase"] = "model_ask", "chip_layout"
            return .3
        if phase == "model_ask":
            return approve_step(controller, "model", "model_done")
        if phase == "model_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = state["model_result"] = reply()
            names = result.get("objects") or []
            made = [bpy.data.objects.get(name) for name in names]
            check("the_model_comes_in_as_objects_in_a_new_collection", bool(made) and all(made)
                  and str(result.get("collection", "")).startswith("Attached · ")
                  and result.get("scene_changed") is True, result)
            check("secondary_ask_import_lands_only_in_the_authorized_scene",
                  bool(names) and all(name in window().scene.objects for name in names)
                  and not any(name in bpy.data.scenes[state["bystander_scene"]].objects for name in names), result)
            with bpy.context.temp_override(window=approval_window()):
                check("secondary_window_closed", bpy.ops.wm.window_close() == {'FINISHED'})
            state.pop("approval_window")
            from angelo_agent import grant_guard
            grant_guard.harness(controller.set_options, approval="AUTO_BOUNDED")
            check("they_are_the_attached_part", cases._grade_stl(bpy)["it_is_the_attached_part"], result)
            shown = capture("att-6-model-in.png")
            from angelo_agent import chat_rows_under
            check("the_model_row_names_its_collection", names_it(shown, iface_(chat_rows_under.MODEL,
                  collection=str(result.get("collection"))), str(result.get("collection"))), shown)
            check("the_model_row_offers_show", any(a == chat_rows_under.SHOW for _r, a, _v in hits()))
            for obj in bpy.context.view_layer.objects:   # Something else selected first: Show replaces it.
                obj.select_set(obj.name == "Reference")
            click(chat_rows_under.SHOW)   # The person's click on Show.
            state["phase"] = "model_shown"
            return .5
        if phase == "model_shown":
            names = set(state["model_result"].get("objects") or [])
            selected = {o.name for o in bpy.context.view_layer.objects if o.select_get()}
            if not wait(lambda: selected == names):
                return .2
            check("show_selects_exactly_what_came_in", selected == names, sorted(selected))
            active = bpy.context.view_layer.objects.active
            check("show_makes_it_active", active is not None and active.name in names, active and active.name)
            capture("att-6b-shown.png")
            check("model_undo_finishes", undo_action("undo") == {'FINISHED'})
            state["scene_after_undo"] = window().scene.session_uid
            state["phase"] = "undone"
            return .5
        if phase == "undone":
            names = state["model_result"].get("objects") or []
            check("one_undo_takes_the_model_back", not any(bpy.data.objects.get(name) for name in names),
                  sorted(o.name for o in bpy.data.objects))
            check("and_only_that_step", bpy.data.objects.get("Reference") is not None
                  and bpy.data.objects["Reference"].location.x == 0.375
                  and bpy.data.objects["Reference"].location.z == 0.875
                  and sorted(o.name for o in bpy.data.objects) == state["objects_before_model"],
                  sorted(o.name for o in bpy.data.objects))
            capture("att-7-undone.png")
            check("model_redo_finishes", undo_action("redo") == {'FINISHED'})
            check("one_redo_restores_the_model", bool(names) and all(bpy.data.objects.get(name) for name in names))
            # The import was approved in a second window, then closed: Undo and Redo of its step keep this window's
            # own scene (b6edc4dae33 rechecks: Redo switched it to the closed window's scene and the chat waited,
            # "away"). Which window has the OS focus here is up to the OS; the focus case itself is pinned natively
            # by WritefileUndoWindowTest (a real Undo memfile written and read with the focus marks set).
            check("undo_and_redo_keep_the_chat_windows_scene", state["scene_after_undo"] == state["own_scene"]
                  == window().scene.session_uid, [state["own_scene"], state["scene_after_undo"], window().scene.name])
            from _bpy import _angelo_undo as native_undo
            fault = getattr(native_undo, "_test_fail_next_one_file_after", None)
            state["native_encode_fault_available"] = fault is not None
            if os.environ.get("ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE") == "1":
                assert fault is not None, "Compile WITH_GTESTS for native encode-failure acceptance"
            if fault is not None:
                assert undo_action("undo") == {'FINISHED'}
                reference = bpy.data.objects["Reference"]
                reference.location.y = 0.625   # A live edit while the successful import is on Redo.
                state["before_failed_encode"] = history()
                state["encode_baseline"] = sorted(obj.name for obj in bpy.data.objects)
                fault()
                state["fault_call"] = ask_for(ui.get_controller(), "att-encode-fault", "angelo_attachment_file",
                                              {"reference": state["model_reference"]})
                state["phase"] = "encode_failed"
                return .3
            state["phase"] = "folder_setup"
            return .2
        if phase == "encode_failed":
            if not wait(lambda: reply() is not None):
                return .2
            result = reply()
            check("native_encode_failure_restores_dirty_live_state",
                  result.get("scene_changed") is False and "record its Undo step" in result.get("error", "")
                  and sorted(obj.name for obj in bpy.data.objects) == state["encode_baseline"]
                  and bpy.data.objects["Reference"].location.y == 0.625, result)
            check("native_encode_failure_keeps_active_and_entire_history",
                  history() == state["before_failed_encode"], history())
            check("redo_existing_import_after_encode_failure", undo_action("redo") == {'FINISHED'}
                  and all(name in bpy.data.objects for name in state["model_result"]["objects"]))
            state["phase"] = "folder_setup"
            return .3
        if phase == "folder_setup":
            from angelo_agent import context_folder_host, grant_guard
            controller = ui.get_controller()
            folder = OUT / "Character refs"
            (folder / ".hidden").mkdir(parents=True, exist_ok=True)
            entry = cases.case("attach_folder_reference")
            state["folder_picture"] = str(cases.write_file(entry, OUT))
            (folder / ".hidden" / "x.png").write_bytes(Path(state["folder_picture"]).read_bytes())
            grant_guard.harness(context_folder_host.attach, controller, folder)   # The person's pick.
            state["folder_entry"] = entry["file"]
            from attachment_folder_delivery_fixture import exercise
            model = cases.write_file(cases.case("attach_stl_part"), folder)
            state["folder_steps"] = exercise(fixture_context(), controller, model.name)
            state["phase"] = "folder_ownership"
            return .3
        if phase == "folder_ownership":
            if next(state["folder_steps"], False) is not False:
                return .3
            state.pop("folder_steps")
            queued = ask_for(controller, "att-folder-queued", "angelo_attachment_file", {"path": state["folder_entry"]})
            state["folder_queued_call"] = queued
            hold_folder_delivery(controller, queued)
            state["phase"] = "folder_queued"
            return .3
        if phase == "folder_queued":
            if not wait(lambda: own_ready_event(controller, state["folder_queued_call"])):
                return .2
            check("the_folder_copy_waits_before_mutating", reply() is None and not cases.matching_images(bpy, "side_view"))
            state["undo_memory"] = bpy.context.preferences.edit.undo_memory_limit
            bpy.context.preferences.edit.undo_memory_limit = 1
            release_folder_hold()
            state["phase"] = "folder_refused"
            return .3
        if phase == "folder_refused":
            if not wait(lambda: reply() is not None):
                return .2
            bpy.context.preferences.edit.undo_memory_limit = state["undo_memory"]
            result = reply()
            from angelo_agent.one_file_feedback import MEMORY, REASONS
            displayed = capture("att-7b-folder-refusal.png")
            check("collapsed_folder_row_explains_memory_refusal",
                  compact(iface_(REASONS[MEMORY])) in compact(displayed), displayed)
            copies = Path(state["copies"])
            check("queued_folder_import_rechecks_undo_and_cleans_its_copy", result.get("scene_changed") is False
                  and result.get("refusal_details", {}).get("reason") == MEMORY
                  and not cases.matching_images(bpy, "side_view")
                  and not any(copies.iterdir()), result)
            state["from_folder"] = ask_for(controller, "att-folder", "angelo_attachment_file",
                                           {"path": state["folder_entry"]})
            hold_folder_delivery(controller, state["from_folder"])
            state["phase"] = "folder_success_held"
            return .3
        if phase == "folder_success_held":
            if not wait(lambda: own_ready_event(controller, state["from_folder"])):
                return .2
            check("successful_folder_delivery_waits_for_edit_hold", reply() is None)
            hold_copy_cleanup(controller.delegate_jobs[state["from_folder"]]._ready_copy)
            release_folder_hold()
            state["phase"] = "folder_cleanup_held"
            return .3
        if phase == "folder_cleanup_held":
            if not wait(lambda: reply() is not None and len(state["cleanup_attempts"]) >= 2):
                return .2
            from angelo_agent import owned_paths
            copy = state["held_cleanup_copy"]
            check("folder_delivery_retains_private_cleanup_after_reply",
                  len(state["cleanup_attempts"]) >= 2 and copy.path.is_file()
                  and owned_paths.owned(copy.path.parent) and state["from_folder"] not in controller.delegate_jobs)
            release_copy_cleanup_hold()
            state["phase"] = "folder_done"
            return .3
        if phase == "folder_done":
            if not wait(lambda: not state["held_cleanup_copy"].path.parent.exists()):
                return .2
            from angelo_agent import owned_paths
            check("folder_delivery_cleanup_timer_retires_ownership",
                  not owned_paths.owned(state["held_cleanup_copy"].path.parent))
            result = state["folder_result"] = reply()
            check("a_folder_picture_comes_in_packed", bpy.data.images.get(str(result.get("image"))) is not None
                  and bpy.data.images[result["image"]] in cases.matching_images(bpy, "side_view"), result)
            check("the_folder_result_never_names_a_place", str(OUT / "Character refs") not in json.dumps(result)
                  and not {"file", "path", "_copy"} & set(result), result)
            copies = Path(state["copies"])
            check("no_folder_copy_is_left_behind", not copies.exists() or not any(copies.iterdir()))
            capture("att-8-folder-in.png")
            image_name = result["image"]
            check("one_undo_removes_held_folder_import", undo_action("undo") == {'FINISHED'}
                  and image_name not in bpy.data.images)
            check("one_redo_restores_held_folder_import", undo_action("redo") == {'FINISHED'}
                  and image_name in bpy.data.images and bpy.data.images[image_name].packed_file is not None)
            controller = ui.get_controller()
            source = cases.write_file(cases.case("attach_stl_part"), OUT / "Character refs")
            state["folder_model"] = ask_for(controller, "att-folder-model", "angelo_attachment_file",
                                           {"path": source.name})
            hold_folder_delivery(controller, state["folder_model"])
            state["phase"] = "folder_model_held"
            return .3
        if phase == "folder_model_held":
            if not wait(lambda: own_ready_event(controller, state["folder_model"])):
                return .2
            check("folder_model_waits_before_writing", reply() is None)
            state["folder_origin_scene"] = window().scene.session_uid
            away = bpy.data.scenes.new("Attachment delivery alternate scene")
            window().scene = away
            state["folder_away_scene"] = away.session_uid
            release_folder_hold()
            state["phase"] = "folder_model_away"
            return .3
        if phase == "folder_model_away":
            if not wait(lambda: controller._held and controller._folder_calls_held_at is not None):
                return .2
            call_id = state["folder_model"]
            call, job = controller.pending[call_id], controller.delegate_jobs[call_id]
            check("folder_model_stays_pending_in_the_other_scene",
                  window().scene.session_uid == state["folder_away_scene"] and reply() is None
                  and not call.mutation_started and job._ready_copy.path.is_file()
                  and any(kind == "delegate_finished" and data.get("_call") is call
                          for kind, data in controller._tool_events))
            window().scene = next(scene for scene in bpy.data.scenes
                                  if scene.session_uid == state["folder_origin_scene"])
            state["phase"] = "folder_model_done"
            return .3
        if phase == "folder_model_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = reply()
            names = result.get("objects", [])
            check("held_folder_model_lands_in_the_bound_scene",
                  bool(names) and all(name in window().scene.objects for name in names), result)
            check("one_undo_removes_held_folder_model", undo_action("undo") == {'FINISHED'}
                  and bool(names) and all(name not in bpy.data.objects for name in names))
            check("one_redo_restores_held_folder_model", undo_action("redo") == {'FINISHED'}
                  and bool(names) and all(name in window().scene.objects for name in names))
            controller = ui.get_controller()
            controller.set_options(approval="ASK")
            state["folder_review"] = ask_for(controller, "att-folder-review", "angelo_attachment_file",
                                             {"path": state["folder_entry"]})
            state["phase"] = "folder_card"
            return .3
        if phase == "folder_card":
            if not wait(lambda: ("approve", state["folder_review"]) in actions()):
                return .2
            state["chip_steps"] = thumbnail_free_attachment_layout(controller.pending[state["folder_review"]], "folder-file")
            state["after_chip_layout"], state["phase"] = "folder_approve", "chip_layout"
            return .3
        if phase == "folder_approve":
            return approve_step(controller, "folder_review", "folder_review_done")
        if phase == "folder_review_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = reply()
            check("ask_returns_the_same_folder_image_unchanged", result.get("scene_changed") is False
                  and result.get("image") == state["folder_result"].get("image"), result)
            state["hidden"] = ask_for(controller, "att-hidden", "angelo_attachment_file", {"path": ".hidden/x.png"})
            state["phase"] = "hidden_done"
            return .3
        if phase == "hidden_done":
            if not wait(lambda: reply() is not None):
                return .2
            result = reply()
            check("a_hidden_file_in_the_folder_is_refused", "error" in result and "image" not in result, result)
            from team_library_import_clicks import exercise
            state["team_steps"] = exercise(fixture_context(), controller)
            state["phase"] = "team_ask"
            return .3
        if phase == "team_ask":
            if next(state["team_steps"], False) is not False:
                return .3
            state.pop("team_steps")
            from angelo_agent.live_target import view_layer_ref
            layer = window().view_layer
            before_load = view_layer_ref(layer)
            lifetime = layer.angelo_lifetime
            document = OUT / "retained-attachment.blend"
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.save_as_mainfile(filepath=str(document))
                bpy.ops.wm.open_mainfile(filepath=str(document), load_ui=False, use_scripts=False)
            check("view_layer_lifetime_changes_on_file_reopen",
                  window().view_layer.angelo_lifetime != lifetime and before_load() is None)
            image = bpy.data.images.get(state["folder_result"]["image"])
            check("an_unused_attachment_is_still_packed_after_reopen", image is not None and image.use_fake_user
                  and image.packed_file is not None and image in cases.matching_images(bpy, "side_view"))
            finish()
            return None
    except Exception as error:   # noqa: BLE001
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)   # Across checkpoint Restore.
