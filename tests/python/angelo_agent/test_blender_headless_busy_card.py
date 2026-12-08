# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's launch while a hidden session holds the state folder and doesn't come up, in a real window
(mcp_headless_window.rst, "The person's launch"; UI audit 2.2.0 MW-3).

Where Angelo works without its window (macOS, Windows) a stand-in Angelo started here in the background takes the
state folder's lock as Claude Code's hidden session (its label ``claude-code``), takes the session's requests and
ignores the reveal, as a session busy on its main thread would. This launch then enables Angelo, which must return at
once (never waiting on the main thread, break-it NIT-4) and show Angelo's own card bringing the work up, naming the
app "Claude Code" (NIT-7); after ``REVEAL_SECONDS`` the card asks (never the platform's dialog), nothing else of
Angelo starts, and it reads in English, German and Arabic (captures). End That Work (a real click) must end the
stand-in, which "saves" and quits, and then really start Angelo again as the person launched it (break-it SHOULD-4):
the relaunched Angelo takes the state folder, and whether it came to the front is recorded (this run's window is
behind other applications by the runner's flags, so it can't pass the front on). Return and Escape must answer
Quit This Launch, Tab then Return End That Work, on fresh cards. Elsewhere the same card is shown directly (no hidden
sessions there). Run in a window: ``--factory-startup`` without ``--background``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and not bpy.app.background, "Run in a window"
import qa_hit  # noqa: E402
import qa_look  # noqa: E402  The one way to change the language: the run's own look comes back after.
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-busy-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
# The stand-in, this launch and the relaunch share the state folder: the runner's, inside QA, never the person's.
assert Path(os.environ["ANGELO_STATE_DIR"]).resolve().is_relative_to(OUT.resolve()), "ANGELO_STATE_DIR must be inside QA"
state = {"success": False, "checks": {}, "phase": "setup", "screenshots": []}
STARTED = time.monotonic()
DEADLINE = 240.0   # Seconds: the run ends itself, saying where it was, before the runner has to.
bpy.context.preferences.view.show_splash = False
# A session of this run alone (32 hex, as a launcher writes it): a fixed id let a stand-in an earlier variant left
# running hold the next variant's session (Windows build6c 11-27: the narrow variant's stand-in never came up).
SESSION = uuid.uuid4().hex
# A build without interface languages (WITH_INTERNATIONAL off: the Lite build) has only DEFAULT: its translated
# captures are not taken and the report says so; every other check still runs.
LANGUAGES = bool(getattr(bpy.app.build_options, "international", False))
STAND_INS = []   # Every stand-in this run started: ended however the run ends.
HIDDEN = sys.platform in ("darwin", "win32")
STAND_IN = """
import os, queue, sys, time
from angelo_agent import headless_window_lock as lock, headless_window_signal as requests, ui
inbox = queue.Queue()
if not lock.take(ui.state_directory(), %r, wait=20, app="claude-code"):
    print("STAND_IN_REFUSED", flush=True)
    os._exit(3)
requests.listen(%r, inbox.put)
print("STAND_IN_READY", flush=True)
end = time.monotonic() + 240
while time.monotonic() < end:
    try:
        message = inbox.get(timeout=0.2)
    except queue.Empty:
        continue
    if any(one.get("close") for one in message.get("requests") or (message,)):   # END (alone, or in the Windows
        # listener's batch of the requests one wake took): it would stop, save beside its source and quit.
        print("STAND_IN_ENDED", flush=True)
        break
os._exit(0)
""" % (SESSION, SESSION)
said = []
recorded = {"restart": 0, "exit": 0}
RELAUNCHED = OUT / "relaunched.json"
# The relaunch's program: the person's launch again, which takes the state folder once the session ended; written once
# its window has had time to come up, then it ends.
RELAUNCH = """
import addon_utils, bpy, json, os
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
def report():
    from angelo_agent import headless_window, headless_window_lock as lock, ui
    try:
        front = bool(headless_window.display().front())
    except Exception:
        front = None
    holder = lock.holder(ui.state_directory()) or {}
    open(%r, "w").write(json.dumps({"pid": os.getpid(), "holder": holder.get("pid"), "front": front}))
    os._exit(0)
bpy.app.timers.register(report, first_interval=3.0)
""" % str(RELAUNCHED)


def check(name, passed):
    state["checks"][name] = bool(passed)
    phase(name)


def phase(name):
    """Where the run is, written at once: a run the runner has to end still says how far it got."""
    state["phase"] = name
    state["elapsed"] = round(time.monotonic() - STARTED, 1)
    print("ANGELO_BUSY_PHASE", name, state["elapsed"], flush=True)
    write()


def write():
    (OUT / "headless-busy-card.json").write_text(json.dumps(state, indent=2))


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state["screenshots"].append(name)


def drawn(name):
    """Whether the capture shows the card's own opaque backdrop near the window's corner (not the 3D view under it):
    a card that only lays out but cannot draw (its shader missing) left the bare viewport, Windows 2026-11-27."""
    image = bpy.data.images.load(str(OUT / name), check_existing=False)
    try:
        width, height = image.size
        pixels = image.pixels[:]
    finally:
        bpy.data.images.remove(image)
    from angelo_agent import card_host
    backdrop = card_host._active.card.backdrop[:3]
    samples = [(20, 20), (width - 20, height // 2), (width // 2, 20)]
    found = [tuple(pixels[(y * width + x) * 4:(y * width + x) * 4 + 3]) for x, y in samples]
    state.setdefault("backdrop", {})[name] = [[round(c, 3) for c in pixel] for pixel in found]
    # One flat colour (a viewport has its grid), darker than the backdrop under the modal card's scrim, whichever
    # encoding the window writes it in (as given, or linear to sRGB): what the 3D view alone never shows.
    srgb = tuple(c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in backdrop)
    state.setdefault("backdrop_given", [list(backdrop), [round(c, 3) for c in srgb]])
    flat = max(max(pixel) - min(pixel) for pixel in found) < 0.02 and max(
        abs(a - b) for pixel in found for a, b in zip(pixel, found[0])) < 0.005
    dimmed = all(max(pixel) < min(min(backdrop), min(srgb)) - 0.03 for pixel in found)
    return flat and dimmed


def region_of_card():
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    return active, next(r for r in area.regions if r.type == 'WINDOW')


def click(action):
    """A real pointer click on the card's own control (``card_host``'s hit geometry)."""
    active, region = region_of_card()
    rect = next(r for r, a, v in reversed(active.plan.hits) if a == action)
    # The card's own rectangle in a right-to-left language (qa_hit.CARD, card kit 08ca4d1b616); a tree without the kit
    # draws cards unmirrored, so its hits are the region's pixels as laid out (RAW). Never PIXELS: mirrored about the
    # region, a press in Arabic misses the card (native-decals, 11-27).
    x, y = qa_hit.ipoint(getattr(qa_hit, "CARD", qa_hit.RAW), region, rect)
    for kind, value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        window().event_simulate(type=kind, value=value, x=x, y=y)


def key(name):
    _active, region = region_of_card()
    x, y = region.x + region.width // 2, region.y + region.height // 2   # Keys go to a card under the pointer.
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    window().event_simulate(type=name, value='PRESS', x=x, y=y)
    window().event_simulate(type=name, value='RELEASE', x=x, y=y)


def texts():
    from angelo_agent import card_host
    return " ".join(str(op[1]) for op in card_host._active.plan.ops if op[0] in {"text", "mono"})


def start_stand_in():
    process = subprocess.Popen([bpy.app.binary_path, "--background", "--factory-startup", "--python-expr", STAND_IN],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    threading.Thread(target=lambda: [said.append(line.strip()) for line in process.stdout], daemon=True).start()
    STAND_INS.append(process)
    return process


def in_languages(pairs):
    """``pairs`` of (language, name) this build can draw: all of them, or none on a build without languages."""
    if LANGUAGES:
        return pairs
    state["languages"] = "not built (WITH_INTERNATIONAL off): translated captures not taken"
    return ()


# English, as the translations are compared with it. A build without languages draws only English and its language
# enum has DEFAULT alone, so assigning en_US there raises before the suite reaches its checks (Codex, b54b5e18e7b
# MUST 8): it keeps its look.
ENGLISH = "en_US" if LANGUAGES else None


class Recorder:
    def __init__(self):
        self.calls = []

    def quit(self):
        self.calls.append("quit")

    def end(self):
        self.calls.append("end")


def fresh_card(busy=True):
    from angelo_agent import card_host, headless_busy_card
    if card_host._active is not None:
        card_host.close("replaced", wake=False)
    recorder = Recorder()
    from angelo_agent import headless_window_busy   # The theme's backdrop, as the launch gives its own card.
    card_host.request(headless_busy_card.BusyCard("QA App", busy, recorder, None, headless_window_busy._backdrop()))
    return recorder


def wait_card(limit=40):
    from angelo_agent import card_host
    for _ in range(limit):
        card_host.pump(lambda: True)
        if card_host.is_active("headless_busy") and card_host._active.plan is not None:
            return True
        yield 0.25
    return False


def steps():
    from angelo_agent import card_host
    stand_in = None
    if HIDDEN:
        phase("stand_in_starting")
        stand_in = start_stand_in()
        for _ in range(240):
            if "STAND_IN_READY" in said or stand_in.poll() is not None:
                break
            yield 0.25
        check("stand_in_holds_the_folder", "STAND_IN_READY" in said)
        started = time.monotonic()
    phase("enabling_angelo")
    from angelo_agent import headless_window_busy as early, headless_window_lock   # Imported, not registered.
    early._exit = lambda: recorded.__setitem__("exit", recorded["exit"] + 1)   # Recorded: the run goes on.
    real_restart = early._restart   # Run for real (with the relaunch program as the person's arguments) and counted.
    early._restart = lambda: (recorded.__setitem__("restart", recorded["restart"] + 1), real_restart())[1]
    import gui_launch   # The relaunch is a test window too: behind, never taking the person's input (its front
    # state is only recorded, never judged).
    sys.argv[:] = [bpy.app.binary_path, "--factory-startup", *gui_launch.window_flags(), "--python-expr", RELAUNCH]
    headless_window_lock.ask = lambda *args, **kwargs: recorded.__setitem__("dialog", True) or False   # Never
    # a platform dialog nobody can click: the fallback is recorded, and the check below fails on it.
    enabling = time.monotonic()
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)   # Its hand-over follows the reveal.
    state["enable_seconds"] = round(time.monotonic() - enabling, 2)
    phase("angelo_enabled")
    from angelo_agent import headless_window_busy as busy, headless_busy_card
    if HIDDEN:
        check("the_launch_never_waits_on_its_main_thread", state["enable_seconds"] < 4.0)   # Windows ghosts at 5 s.
        check("this_launch_waits_for_the_persons_choice", busy.waiting())
        check("nothing_else_of_angelo_started", not hasattr(bpy.types, "ANGELO_OT_open_chat"))
    else:   # No hidden sessions here: Angelo starts as usual (its first tab build included), then the same card.
        import qa_boot   # The hidden path needs no gate: that launch starts nothing else of Angelo (busy.waiting()).
        for _ in range(int(qa_boot.GATE_SECONDS / 0.25)):
            if qa_boot.started():
                break
            yield 0.25
        check("angelo_started", qa_boot.started())
        fresh_card()
    shown = yield from wait_card(80)
    check("angelos_card_is_shown", shown)
    if not shown:
        return
    if HIDDEN:
        check("it_brings_the_work_up_first", card_host._active.card.phase == headless_busy_card.REVEALING)
        check("naming_the_app_not_its_label", "Claude Code" in texts() and "claude-code" not in texts())
        capture("busy-card-revealing.png")
        for language, name in in_languages((("de_DE", "de"), ("ar_EG", "ar"))):   # Every state, every script (S5).
            with qa_look.look(language=language):
                yield 0.6
                capture("busy-card-revealing-%s.png" % name)
        yield 0.3   # The run's own look again (never a fixed English: de/ar variants stay theirs).
        for _ in range(int((headless_window_lock.REVEAL_SECONDS + 10) / 0.25)):
            if card_host._active is not None and card_host._active.card.phase == headless_busy_card.ASK:
                break
            yield 0.25
        state["waited_seconds"] = round(time.monotonic() - started, 1)
        check("it_asks_once_the_work_doesnt_come_up", card_host._active is not None
              and card_host._active.card.phase == headless_busy_card.ASK)
        yield 0.4
    check("never_the_platform_dialog", not recorded.get("dialog") and not busy._state["acted"])
    with qa_look.look(language=ENGLISH):   # The English the translations are compared with, whatever the variant.
        yield 0.5
        english = texts()
        check("it_names_the_app", ("Claude Code" if HIDDEN else "QA App") in english)
        capture("busy-card-en.png")
        check("the_card_is_drawn_over_an_angelo_backdrop", drawn("busy-card-en.png"))
    for language, name in in_languages((("de_DE", "de"), ("ar_EG", "ar"))):
        with qa_look.look(language=language):
            yield 0.8
            check("translated_" + name, texts() != english)
            capture("busy-card-%s.png" % name)
    yield 0.5
    if HIDDEN:   # End That Work, for real: the stand-in ends, then Angelo really starts again (break-it SHOULD-4).
        click("end")
        yield 0.5
        check("ending_shows_a_spinner", card_host._active.card.phase == headless_busy_card.ENDING)
        capture("busy-card-ending.png")
        for _ in range(240):
            if recorded["restart"]:
                break
            yield 0.25
        check("end_it_ended_the_session", "STAND_IN_ENDED" in said)
        check("end_it_starts_angelo_again", recorded["restart"] == 1)
        for _ in range(240):   # The relaunched Angelo: its start, its add-on, its window, then its report.
            if RELAUNCHED.exists():
                break
            yield 0.25
        relaunched = json.loads(RELAUNCHED.read_text()) if RELAUNCHED.exists() else {}
        state["relaunched"] = relaunched
        check("the_relaunched_angelo_takes_the_folder", relaunched.get("pid") and
              relaunched.get("holder") == relaunched.get("pid"))
        if stand_in.poll() is None:
            stand_in.kill()
    for keys, expected in ((["RET"], ["quit"]), (["ESC"], ["quit"])):
        recorder = fresh_card()
        yield from wait_card()
        key(keys[0])
        yield 0.4
        check("%s_answers_quit" % keys[0].lower(), recorder.calls == expected)
    recorder = fresh_card()
    yield from wait_card()
    for _ in range(4):   # Tab to End it, then Return: only a chosen button ends the work.
        key("TAB")
        yield 0.2
        if (card_host._active.ui.focus or (None,))[0] == "end":   # Focus is (action, value).
            break
    yield 1.0   # A Return just after a focus change is refused (card_host_input.key_lands): a person's pause.
    key("RET")
    yield 0.4
    check("tab_then_return_ends_it", recorder.calls == ["end"])
    for busy_case, card_phase, name in ((True, headless_busy_card.FAILED, "busy-card-failed"),
                                         (False, headless_busy_card.ASK, "busy-card-held")):
        fresh_card(busy_case)
        yield from wait_card()
        card_host._active.card.set_phase(card_phase)
        for language, suffix in ((ENGLISH, "-en"),) + tuple(in_languages((("de_DE", "-de"), ("ar_EG", "-ar")))):
            with qa_look.look(language=language):
                yield 0.6
                capture(name + suffix + ".png")
    card_host.close("done", wake=False)


def run():
    generator = steps()

    def tick():
        try:
            if time.monotonic() - STARTED > DEADLINE:
                raise TimeoutError("no answer within %d s at phase %s" % (DEADLINE, state["phase"]))
            return next(generator)
        except StopIteration:
            state["phase"] = "complete"
            state["success"] = bool(state["checks"]) and all(state["checks"].values())
        except Exception:
            state["error"] = traceback.format_exc()
        for process in STAND_INS:   # Never left holding a session for the next variant, whatever ended the run.
            if process.poll() is None:
                process.kill()
        if not state["success"]:
            state["stand_in_said"] = said[-20:]   # What the stand-in printed (READY, REFUSED or a traceback).
        write()
        print("ANGELO_HEADLESS_BUSY_CARD", json.dumps({"success": state["success"]}), flush=True)
        bpy.ops.wm.quit_blender()
        return None

    bpy.app.timers.register(tick, first_interval=1.0)


run()
