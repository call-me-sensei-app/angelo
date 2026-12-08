# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a Stop pressed on the Bake Maps card really cut short the bake check's render it landed in (split from
``bake_card_qa``; ``test_blender_bake_maps_job``'s third phase). Runs inside Blender (GUI suite).

What proves it is the render's own record, kept by Blender's job list for the scene it renders
(``_angelo_jobs.last_progress``: the progress it last reported and the seconds since its first), read when the card
handles the Stop and again once that render's job has ended, before the check's scratch folder goes
(``bake_check_host.advance`` is watched). A Stop that did nothing lets the picture render to its end: its record
reaches the end. A stopped picture ends short of the end; it may still write
a partial picture (Blender writes a still its job's stop ended), so the file proves nothing either way. Never a poll
of the running job: one poll can miss the last stretch of a render that finishes between two (reviews 7 and 8 of
556aedb8eaa).

``slow_pictures`` makes the check's pictures long, adaptive sampling off so none converges before the press lands
(a fixture setting only: the check's rule is unchanged). ``landed``: the Stop reached the card under the interface
lock while its own check rendered; ``fair``: landed early enough in its picture (``LATE``) for an early end to be
told from a finished one. A press that is not fair is the fixture's miss, retried a bounded number of times
(``again``), never passed.
"""

import os
import time

END = 0.98    # A record at or past this is a picture rendered to its end.
LATE = 0.6    # A Stop landing past this far into its picture is retried: too little is left to tell an early end.


def watch_cancel_card(card, checks):
    """Read the draw text immediately after the real Stop action, before any job timer can reach Stopped."""
    from angelo_agent.bake_maps_card_corner import phase_text
    from angelo_agent.job_chat import STATUS_LABELS
    from angelo_agent.ui_text import iface_

    act = card.act

    def handled(action, value, host):
        act(action, value, host)
        if action == "stop":
            del card.act
            _icon, title, subtitle, _parts = phase_text(card)
            checks["stop_switches_the_card_at_once"] = (
                card.phase == "stopping" and title == iface_(STATUS_LABELS["stopping"]) and not subtitle)
    card.act = handled


def stopped_card_text(card, receipt):
    """The expanded card's subtitle comes from the terminal receipt in the interface language."""
    from angelo_agent.bake_maps_card import STOPPED
    from angelo_agent.bake_maps_card_corner import phase_text
    from angelo_agent.ui_text import iface_

    _icon, title, subtitle, _parts = phase_text(card)
    return card.phase == "stopped" and title == iface_(STOPPED) and subtitle == iface_(receipt["note"])


def _record(pictures):
    """The render's own record for the check's scene: (progress, seconds since its first progress or None), or
    None (no record for that scene, or the scene is gone)."""
    from angelo_agent import bake_check_host
    try:
        return bake_check_host._native().last_progress(pictures.scene, bake_check_host.RENDER_JOB)
    except (ReferenceError, ValueError):
        return None


def ready_to_stop(start=0.02, stop=LATE / 2):
    """Whether the bake check's picture is rendering and its own record shows it under way (past ``start``, short of
    ``stop``): a Stop pressed then has a record to be judged by and most of the picture still ahead (a press at
    progress 0, during the scene's sync, can never be judged; recheck 7a of afaa121e43f)."""
    import bpy
    from angelo_agent import bake_check_host
    scene = bpy.data.scenes.get(bake_check_host.SCENE_NAME)
    if scene is None or not bpy.app.is_job_running(bake_check_host.RENDER_JOB):
        return False
    try:
        record = bake_check_host._native().last_progress(scene, bake_check_host.RENDER_JOB)
    except (ReferenceError, ValueError):
        return False
    return bool(record) and record[1] is not None and start <= record[0] <= stop


def watch_stop(measured):
    """Record what held when the card HANDLED a Stop (a press lands later than it is sent; b6edc4dae33 recheck 3):
    ``stop_handled_under_the_lock``, ``stop_handled_while_its_check_rendered`` (a picture of the card's OWN job's
    check in flight, never any render), the render's record then (``stop``: [progress, seconds]) and once its job
    ended (``ended``: [progress, seconds, picture file written]). Returns the restore."""
    import bpy
    from angelo_agent import bake_check_host, bake_maps_card, job_ui
    act, advance = bake_maps_card.BakeMapsCard.act, bake_check_host.advance

    def handled(card, action, value, host):
        if action == "stop":
            runner = job_ui.manager().runners.get(card.job) if card.job else None
            measured["stop_handled_under_the_lock"] = bool(bpy.context.window_manager.is_interface_locked)
            busy = [pictures for _name, pictures in getattr(runner, "checks", ()) if pictures.busy()]
            measured["stop_handled_while_its_check_rendered"] = bool(busy)
            measured["stopped_picture"] = busy[0].pending[0] if busy and busy[0].pending else None
            record = _record(busy[0]) if busy else None
            measured["stop"] = list(record) if record else None
        return act(card, action, value, host)

    def watched(pictures, stopping, run_step):
        path = pictures.pending[0] if pictures.pending else None
        if (stopping and path is not None and path == measured.get("stopped_picture") and not pictures.busy()
                and "ended" not in measured):   # Its job has ended; the scratch folder and its scene are still there.
            record = _record(pictures)
            measured["ended"] = (list(record) if record else [None, None]) + [os.path.isfile(path)]
            measured["ended_at"] = time.monotonic()
        return advance(pictures, stopping, run_step)
    bake_maps_card.BakeMapsCard.act, bake_check_host.advance = handled, watched

    def restore():
        bake_maps_card.BakeMapsCard.act, bake_check_host.advance = act, advance
    return restore


def landed(measured):
    """The Stop reached the card under the interface lock while its own check rendered (else the press missed)."""
    return all(measured.get(key) is True for key in ("stop_handled_under_the_lock",
                                                     "stop_handled_while_its_check_rendered"))


def fair(measured):
    """``landed``, with the render's record read at the Stop, early enough in its picture (``LATE``) and with progress
    (some progress over some time) to judge its end by."""
    stop = measured.get("stop")
    return landed(measured) and bool(stop) and stop[0] is not None and stop[1] is not None \
        and 0.0 < stop[0] <= LATE and stop[1] > 0.0


def stopped_mid_render(measured):
    """Whether a ``fair`` Stop cut its picture short: the render's own retained final record, read once its job had
    ended and before cleanup, is short of the end (``END``). A Stop that did nothing lets the picture render on to
    its end (the record reaches it); a fair Stop landed no later than ``LATE``, so a picture cut short there ends
    well before it. No timing enters: the record's seconds are those at the read, which include the job timer's and
    the manager's polling (review 9 of 8c77be0322c). ``measured["stop_verdict"]`` says what was seen."""
    ended = measured.get("ended")
    if not fair(measured) or not ended or ended[0] is None:
        measured["stop_verdict"] = "no fair Stop with its render's final record seen"
        return False
    final = ended[0]
    measured["stop_verdict"] = {"at_stop": round(measured["stop"][0], 4), "final": round(final, 4),
                                "short_of_end": final < END}
    return final < END


def slow_pictures(samples=4096, size=512):
    """Make the bake check's pictures render long (more samples, larger, adaptive sampling off so none ends early by
    converging) until the returned restore runs, so a Stop clicked while one renders lands inside it whatever the
    machine's speed. A fixture setting only: the check's rule is unchanged."""
    from angelo_agent import bake_check_host
    init, setup = bake_check_host.Pictures.__init__, bake_check_host.Pictures._setup

    def slow(self, target, baked, sources=(), size_=None, samples_=None, blocking=False, **kwargs):
        return init(self, target, baked, sources, size, samples, blocking, **kwargs)

    def steady(self):
        setup(self)
        self.scene.cycles.use_adaptive_sampling = False
    bake_check_host.Pictures.__init__, bake_check_host.Pictures._setup = slow, steady

    def restore():
        bake_check_host.Pictures.__init__, bake_check_host.Pictures._setup = init, setup
    return restore


def forget(measured):
    """Clear one attempt's Stop records before the suite tries again (a missed press)."""
    for key in ("stop_handled_under_the_lock", "stop_handled_while_its_check_rendered", "stopped_picture", "stop",
                "ended", "ended_at", "stop_verdict"):
        measured.pop(key, None)


def again(state, tries=3):
    """True, with ``state`` set for the next attempt (the suite's third phase), when the Stop was not ``fair`` (it
    missed its picture, or landed too late in it: the fixture's miss, never a pass) and fewer than ``tries`` were
    made."""
    if fair(state["measured"]) or state.setdefault("check_tries", 1) >= tries:
        return False
    state["check_tries"] += 1
    forget(state["measured"])
    state.pop("third_opened", None), state.pop("check_stop", None)
    state["phase"] = "third"
    return True
