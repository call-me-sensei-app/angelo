# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A motion read stays truthful when a handler of the scene's acts during opening, sampling, or restoration (AI Motion
identity follow-ups, reviews r4 and r5 of bugfix/v2.3.0-ai-motion-identity-followups):

* A ``depsgraph_update_post`` handler removing a sampled top or child during restoration: both ``at_frames`` and
  ``after_edit`` name it (``not_measured``), never raise, duplicate the name, or state a partial box (r4 MUST 1, r5).
* A handler removing an unevaluated (viewport-disabled, render-enabled) child during restoration, both with <= 8 and
  > 8 unread parts: ``at_frames``, ``motion_at_frames``, ``after_edit`` and ``script_after.motion`` name it and never
  raise ``ReferenceError`` in ``_notes()`` (r5 MUST 1).
* A handler removing a requested top or edited child during the opening update (``Sampler.open`` on a dirty depsgraph):
  both ``at_frames`` and ``after_edit`` (including a removed edited child whose top survives) name it before planning
  (r5 SHOULD 1).
* A restoration handler that both removes an object and moves the playhead: both ``at_frames`` and ``after_edit`` keep
  ``frame_not_restored: True`` beside the named ``not_measured`` reason (r5 SHOULD 2).
* Four removed objects put ``and 1 more`` beside the removed names, never at the end of the sentence (r5 NIT).
* A handler reparenting a part from A to B: the live parent is B and the ``QA Part`` offset row names A (r4 SHOULD 1,
  r5 SHOULD 3).
* An animated object removed before its channels are put back: the others' unkeyed edits still go back (r4 SHOULD 2).
* A handler removing the scene's active camera during a read: ``Sampler.close`` finishes cleanly without crashing.

Run: run_native_suites.py --include test_blender_motion_handlers
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-handlers-qa"))
OUT.mkdir(parents=True, exist_ok=True)
state = {"success": False, "checks": {}, "details": {}}
START = 30


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    state["details"][name] = detail


def clear():
    from angelo_agent import motion_frames
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    motion_frames.ESTIMATES.clear()
    scene = bpy.context.scene
    scene.camera = None
    scene.frame_start, scene.frame_end = 1, 120
    scene.frame_set(START)


def cube(name, location=(0, 0, 0), parent=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x, y, z) for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)], [],
                     [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    obj.parent = parent
    bpy.context.scene.collection.objects.link(obj)
    return obj


def keyed(obj, path, keys):
    for frame, value in keys:
        setattr(obj, path, value)
        obj.keyframe_insert(path, frame=frame)


def build_top_and_child(unread_count=0, extra_children=0):
    """Build a keyed top + keyed child (+ optional unread/extra children) with a dirty unkeyed edit at START."""
    top = cube("QA Top")
    keyed(top, "location", ((1, (0, 0, 0)), (120, (10, 0, 0))))
    child = cube("QA Child", (2, 0, 0), parent=top)
    keyed(child, "location", ((1, (2, 0, 0)), (120, (2, 5, 0))))
    for idx in range(extra_children):
        extra = cube("QA Child %d" % (idx + 1), (0, idx + 1, 0), parent=top)
        keyed(extra, "location", ((1, (0, idx + 1, 0)), (120, (0, idx + 4, 0))))
    for idx in range(unread_count):
        name = "QA Unread" if unread_count == 1 else "QA Unread %d" % idx
        unread = cube(name, (0, 0, idx + 2), parent=top)
        unread.hide_viewport = True   # Render-enabled, viewport-disabled -> group["unread"].
        unread.hide_render = False
    bpy.context.scene.frame_set(START)
    top.location = (1.0, 1.0, 1.0)   # Dirty & unkeyed: fires opening update AND restoration update.
    return top, child


class OnUpdate:
    """A ``depsgraph_update_post`` handler that counts calls and runs ``act`` on call ``at`` (1-based).
    ``done`` is set strictly after ``act()`` completes so a raised exception never records a false pass (r5 SHOULD 3)."""

    def __init__(self, act=None, at=0):
        self.act, self.at, self.calls, self.done = act, at, 0, False

    def __call__(self, _scene, _depsgraph=None):
        self.calls += 1
        if self.act is not None and self.calls == self.at and not self.done:
            self.act()
            self.done = True

    def __enter__(self):
        bpy.app.handlers.depsgraph_update_post.append(self)
        return self

    def __exit__(self, *_exc):
        bpy.app.handlers.depsgraph_update_post.remove(self)
        return False


def at_restoration(build, read, act):
    """``(result, acted, calls)``: dry-read once to count updates, then run ``act`` at the last update (restoration)."""
    clear()
    build()
    with OnUpdate() as counter:
        read()
    clear()
    build()
    with OnUpdate(act, counter.calls) as handler:
        try:
            result = read()
        except Exception as error:   # noqa: BLE001 - raising is a failure under test.
            result = {"raised": repr(error)}
    return result, handler.done, counter.calls


def at_opening(build, read, act):
    """``(result, acted, calls)``: run ``act`` on call 1 (``Sampler.open``'s opening update on a dirty depsgraph)."""
    clear()
    build()
    with OnUpdate(act, 1) as handler:
        try:
            result = read()
        except Exception as error:   # noqa: BLE001 - raising is a failure under test.
            result = {"raised": repr(error)}
    return result, handler.done, handler.calls


def remove_named(*names):
    for name in names:
        bpy.data.objects.remove(bpy.data.objects[name], do_unlink=True)


def removed_top_and_child_case():
    from angelo_agent import motion_facts
    window = bpy.context.window
    seen = {}
    readers = {
        "at_frames": lambda: motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120]),
        "after_edit": lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Child"]]) or {},
    }
    for path_name, read in readers.items():
        for removed in ("QA Top", "QA Child"):
            result, acted, calls = at_restoration(
                build_top_and_child, read, lambda name=removed: remove_named(name))
            seen["%s:%s" % (path_name, removed)] = {"read": result, "acted": acted, "updates": calls}
    ok = all(
        entry["acted"] and "raised" not in entry["read"]
        and ("'%s' was removed" % key.split(":")[1]) in entry["read"].get("not_measured", "")
        and "with_children" not in entry["read"] and "moving" not in entry["read"]
        for key, entry in seen.items()
    )
    check("a_handler_removing_a_sampled_top_or_child_is_named", ok, seen)


def removed_unread_child_case():
    from angelo_agent import motion_facts, scene_queries, script_after
    window = bpy.context.window
    seen = {}

    # Baseline proof that group["unread"] is genuinely populated for <= 8 and > 8 unread parts.
    clear()
    build_top_and_child(unread_count=1)
    base_one = motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120])
    clear()
    build_top_and_child(unread_count=9)
    base_nine = motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120])
    seen["baseline"] = {"one": base_one.get("parts_not_evaluated"), "nine": base_nine.get("parts_not_evaluated")}
    baseline_ok = base_one.get("parts_not_evaluated") == ["QA Unread"] and base_nine.get("parts_not_evaluated") == 9

    def read_motion_at_frames():
        handle = scene_queries.object_handle(bpy.data.objects["QA Top"])
        return motion_facts.motion_at_frames(window, handle, [1, 60, 120])

    def read_script_after():
        out = {}
        script_after.motion(window, out, {"modified": [{"name": "QA Child", "fields": ["motion"]}]})
        return out.get("motion") or {}

    def read_program_commit():
        from types import SimpleNamespace
        from angelo_agent.program_commit_report import ProgramCommitReportMixin
        reporter = type("R", (ProgramCommitReportMixin,), {})()
        reporter.scene, reporter.view_layer, reporter.screen = window.scene, window.view_layer, window.screen
        stage = SimpleNamespace(originals={"h": bpy.data.objects["QA Child"]}, binding={"writes": ["h"]})
        return reporter._motion_after(stage, ()).get("motion") or {}

    cases = [
        ("at_frames_le8", 1, "QA Unread",
         lambda: motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120])),
        ("motion_at_frames_le8", 1, "QA Unread", read_motion_at_frames),
        ("after_edit_le8", 1, "QA Unread",
         lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Child"]]) or {}),
        ("script_after_le8", 1, "QA Unread", read_script_after),
        ("program_commit_le8", 1, "QA Unread", read_program_commit),
        ("at_frames_gt8", 9, "QA Unread 0",
         lambda: motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120])),
        ("after_edit_gt8", 9, "QA Unread 0",
         lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Child"]]) or {}),
    ]
    for label, count, target, read in cases:
        result, acted, calls = at_restoration(
            lambda c=count: build_top_and_child(unread_count=c), read, lambda name=target: remove_named(name))
        seen[label] = {"read": result, "acted": acted, "updates": calls, "target": target}
    ok = baseline_ok and all(
        entry["acted"] and "raised" not in entry["read"]
        and ("'%s' was removed" % entry["target"]) in entry["read"].get("not_measured", "")
        and "the read failed" not in entry["read"].get("not_measured", "")
        for label, entry in seen.items() if label != "baseline"
    )
    check("a_handler_removing_an_unread_child_is_named", ok, seen)


def removed_at_opening_case():
    from angelo_agent import motion_facts
    window = bpy.context.window
    seen = {}

    # 1. at_frames: opening update removes requested top before plan().
    res_at, acted_at, calls_at = at_opening(
        build_top_and_child,
        lambda: motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120]),
        lambda: remove_named("QA Top"),
    )
    seen["at_frames_top"] = {"read": res_at, "acted": acted_at, "calls": calls_at}

    # 2. after_edit: opening update removes the group's top before plan().
    res_ed_top, acted_ed_top, calls_ed_top = at_opening(
        build_top_and_child,
        lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Child"]]) or {},
        lambda: remove_named("QA Top"),
    )
    seen["after_edit_top"] = {"read": res_ed_top, "acted": acted_ed_top, "calls": calls_ed_top}

    # 3. after_edit: opening update removes the edited child in `moving` while its top survives.
    res_ed_child, acted_ed_child, calls_ed_child = at_opening(
        build_top_and_child,
        lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Child"]]) or {},
        lambda: remove_named("QA Child"),
    )
    top_survived = "QA Top" in bpy.data.objects and "QA Child" not in bpy.data.objects
    seen["after_edit_child_top_survives"] = {
        "read": res_ed_child, "acted": acted_ed_child, "calls": calls_ed_child, "top_survived": top_survived,
    }

    ok = (
        acted_at and "raised" not in res_at and "'QA Top' was removed" in res_at.get("not_measured", "")
        and acted_ed_top and "raised" not in res_ed_top
        and "'QA Top' was removed" in res_ed_top.get("not_measured", "")
        and acted_ed_child and top_survived and "raised" not in res_ed_child
        and "'QA Child' was removed" in res_ed_child.get("not_measured", "")
    )
    check("a_handler_removing_a_requested_object_at_opening_is_named", ok, seen)


def removal_and_playhead_disturbance_case():
    from angelo_agent import motion_facts
    window = bpy.context.window
    seen = {}

    def remove_and_move(name):
        remove_named(name)
        bpy.context.scene.frame_current = 99

    cases = [
        ("at_frames_child", 0, "QA Child",
         lambda: motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120])),
        ("after_edit_child", 0, "QA Child",
         lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Child"]]) or {}),
        ("at_frames_unread", 1, "QA Unread",
         lambda: motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120])),
        ("after_edit_unread", 1, "QA Unread",
         lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Child"]]) or {}),
    ]
    for label, unread_count, target, read in cases:
        result, acted, calls = at_restoration(
            lambda c=unread_count: build_top_and_child(unread_count=c), read,
            lambda name=target: remove_and_move(name))
        seen[label] = {"read": result, "acted": acted, "updates": calls, "target": target,
                       "frame_after": bpy.context.scene.frame_current}
    ok = all(
        entry["acted"] and "raised" not in entry["read"] and entry["frame_after"] == 99
        and entry["read"].get("frame_not_restored") is True
        and ("'%s' was removed" % entry["target"]) in entry["read"].get("not_measured", "")
        for entry in seen.values()
    )
    check("frame_not_restored_is_kept_when_a_removal_invalidates_the_read", ok, seen)


def four_removals_overflow_case():
    from angelo_agent import motion_facts
    window = bpy.context.window
    seen = {}
    targets = ("QA Child 1", "QA Child 2", "QA Child 3", "QA Child 4")
    readers = {
        "at_frames": lambda: motion_facts.at_frames(window, bpy.data.objects["QA Top"], [1, 60, 120]),
        "after_edit": lambda: motion_facts.after_edit(window, objects=[bpy.data.objects["QA Top"]]) or {},
    }
    for label, read in readers.items():
        result, acted, calls = at_restoration(
            lambda: build_top_and_child(extra_children=4), read, lambda: remove_named(*targets))
        seen[label] = {"read": result, "acted": acted, "updates": calls}
    prefix = "'QA Child 1', 'QA Child 2', 'QA Child 3' and 1 more were removed "
    ok = all(
        entry["acted"] and "raised" not in entry["read"]
        and entry["read"].get("not_measured", "").startswith(prefix)
        and not entry["read"].get("not_measured", "").endswith("and 1 more")
        for entry in seen.values()
    )
    check("four_removals_place_the_overflow_count_beside_the_names", ok, seen)


def reparented_part_case():
    from angelo_agent import motion_facts
    window = bpy.context.window

    def build():
        rig = cube("QA Rig")
        keyed(rig, "location", ((1, (0, 0, 0)), (120, (6, 0, 0))))
        first = cube("QA Parent A", (1, 0, 0), parent=rig)
        cube("QA Parent B", (-1, 0, 0), parent=rig)
        part = cube("QA Part", (0, 0, 1), parent=first)
        keyed(part, "location", ((1, (0, 0, 1)), (120, (0, 8, 1))))   # Its own motion: an offset from its parent.
        bpy.context.scene.frame_set(START)
        rig.location = (2.0, 2.0, 2.0)   # Unkeyed: the restoration writes it back, so its update runs.

    def read():
        return motion_facts.after_edit(window, objects=[bpy.data.objects["QA Part"]]) or {}

    def reparent():
        bpy.data.objects["QA Part"].parent = bpy.data.objects["QA Parent B"]

    result, acted, calls = at_restoration(build, read, reparent)
    live_parent = bpy.data.objects["QA Part"].parent
    part_rows = [row for row in result.get("apart", ()) if row.get("part") == "QA Part"]
    check("an_offset_names_the_parent_it_was_sampled_under",
          acted and live_parent is not None and live_parent.name == "QA Parent B"
          and bool(part_rows) and all(row.get("parent") == "QA Parent A" for row in part_rows),
          {"live_parent": getattr(live_parent, "name", None), "part_rows": part_rows,
           "read": result, "acted": acted, "updates": calls})


def vanished_owner_case():
    """r4 SHOULD 2, where it lives (animated_values._restore): an owner removed before the channels are put back.
    An allowed handler can't remove it there in a background read (its only update before restoration comes before
    the channels are listed), so the restoration is driven directly."""
    from angelo_agent import animated_values
    clear()
    doomed = cube("QA Doomed", (5, 0, 0))   # First, so its channels come first in the restoration.
    keyed(doomed, "location", ((1, (5, 0, 0)), (120, (5, 9, 0))))
    kept = cube("QA Kept", (0, 0, 0))
    keyed(kept, "location", ((1, (0, 0, 0)), (120, (0, 0, 7))))
    bpy.context.scene.frame_set(START)
    kept.location = (3.0, 3.0, 3.0)   # An unkeyed edit of an animated channel: it must go back.
    channels = animated_values.Channels([doomed, kept])
    bpy.context.scene.frame_set(60)
    bpy.data.objects.remove(doomed, do_unlink=True)
    try:
        animated_values._restore(channels, channels.values, channels.read())
        raised = None
    except Exception as error:   # noqa: BLE001
        raised = repr(error)
    location = tuple(round(v, 5) for v in bpy.data.objects["QA Kept"].location)
    check("a_vanished_owner_leaves_the_others_edits_restored", raised is None and location == (3.0, 3.0, 3.0),
          {"location": location, "raised": raised})


def removed_scene_camera_case():
    """Removing the active scene camera before Sampler.close() does not crash restoration."""
    from angelo_agent import motion_frames
    window = bpy.context.window
    clear()
    cam = bpy.data.objects.new("QA Cam", bpy.data.cameras.new("QA Cam"))
    other = bpy.data.objects.new("QA Cam 2", bpy.data.cameras.new("QA Cam 2"))
    bpy.context.scene.collection.objects.link(cam)
    bpy.context.scene.collection.objects.link(other)
    bpy.context.scene.camera = cam
    keyed(cam, "location", ((1, (0, 0, 5)), (120, (10, 0, 5))))
    bpy.context.scene.frame_set(START)
    raised = None
    try:
        with motion_frames.Sampler(window) as sampler:
            opened = sampler.open()

            def drop_camera():
                bpy.context.scene.camera = other   # Forces scene.camera != self.camera in close().
                bpy.data.objects.remove(cam, do_unlink=True)
            sampler.at(60, drop_camera)
    except Exception as error:   # noqa: BLE001
        raised = repr(error)
        opened = None
    ok = (opened is None and raised is None and "QA Cam" not in bpy.data.objects
          and bpy.context.scene.frame_current == START and sampler.restored)
    check("a_removed_scene_camera_does_not_crash_restoration", ok,
          {"opened": opened, "raised": raised, "frame": bpy.context.scene.frame_current,
           "restored": getattr(sampler, "restored", None)})


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    cases = (
        removed_top_and_child_case,
        removed_unread_child_case,
        removed_at_opening_case,
        removal_and_playhead_disturbance_case,
        four_removals_overflow_case,
        reparented_part_case,
        vanished_owner_case,
        removed_scene_camera_case,
    )
    for case in cases:
        try:
            case()
        except Exception:   # noqa: BLE001 - a crashed case is a failed case.
            check(case.__name__, False, traceback.format_exc()[-1500:])
    state["success"] = bool(state["checks"]) and all(state["checks"].values())


try:
    main()
except Exception as error:   # noqa: BLE001 - reported, the suite fails.
    state["error"] = "".join(traceback.format_exception(error))
finally:
    state["failed"] = [name for name, ok in state["checks"].items() if not ok]
    (OUT / "motion-handlers.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_HANDLERS", json.dumps({"success": state["success"], "failed": state["failed"]}), flush=True)
