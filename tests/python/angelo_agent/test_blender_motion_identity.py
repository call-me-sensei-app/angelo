# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""AI Motion keeps track of IDs by ``ID.session_uid``, never by address, in a real background Blender: Blender gives a
freed ID's address to the next one it may make (2.2.0 freeze triage: a failed control-rig job left its transfer action
behind, motion_control_transfer), so each case frees an action and makes another at once, where the allocator most
often puts the new one at the freed address.

* **A slice that frees and makes** (motion_workspace.Workspace.override): the new action is the job's wherever it
  lands, and ``close`` leaves nothing of the job's.
* **The person's copy of a job's action** (it carries the job's token), made right after the job freed one of its
  own: never the job's, and ``close`` leaves it, at whatever address it landed (a later job's sweep may still remove
  an unused copy carrying a dead token: ``motion_workspace._sweep_leftovers``; this case reads ``close`` only).
* **Rollback's fallback for a job on the rig itself** (motion_job_safety.Rollback with ``owned=None`` and
  ``assign=True``; the MOTION and In-between runners pass ``owned=work.removable_actions`` and ``assign=False``, so this
  is direct coverage of the fallback path, not of those runners): an action made where a pre-job one was freed is the
  job's and goes at ``undo``; the rig's own action comes back and an NLA strip's pre-job action stays.

Each case runs 20 trials and reports in how many the address was reused (``address_reused``). A case whose
allocator never reused it is reported ``inconclusive`` (its checks pass, and say they proved nothing about reuse);
test_native_motion_identity guards the class at the source, whatever the allocator does.

Run: run_native_suites.py --include test_blender_motion_identity (it picks the add-on source and an isolated
profile; check motion-identity.json for success, and "inconclusive" for cases without reuse).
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
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-identity-qa"))
OUT.mkdir(parents=True, exist_ok=True)
state = {"success": False, "checks": {}, "details": {}, "inconclusive": []}
TRIALS = 20


def check(name, value, detail=None, reused=None):
    state["checks"][name] = bool(value)
    detail = dict(detail or {})
    if reused is not None:
        detail["address_reused"] = "%d/%d" % (reused, TRIALS)
        if not reused:   # Passing says nothing about reuse here: never claimed as coverage it didn't have.
            state["inconclusive"].append(name)
    state["details"][name] = detail


def _gone(names):
    for action in [a for a in bpy.data.actions if a.name.startswith(names)]:
        bpy.data.actions.remove(action)


def slice_frees_and_makes_case():
    """A slice that removes one of the job's actions and makes another (a control rig's proxy, then its transfer
    action) owns the new one wherever Blender puts it. A copy the person keeps of a job's action is never the job's."""
    from angelo_agent import motion_workspace
    persons = bpy.data.actions.new("PersonsOwnAction")
    persons.use_fake_user = True
    left, unowned, copies, reused = [], 0, 0, 0
    for _ in range(TRIALS):
        work = motion_workspace.Workspace(bpy.context.scene)
        holder = bpy.data.objects.new("WorkHolder", None)
        work.link(holder)
        with work.override():
            first = bpy.data.actions.new("JobProxyAction")
            holder.animation_data_create().action = first
        address = first.as_pointer()
        with work.override():
            holder.animation_data.action = None
            bpy.data.actions.remove(first)
            second = bpy.data.actions.new("JobTransferAction")
            holder.animation_data.action = second
        reused += second.as_pointer() == address
        unowned += not work.mine(second)
        copy = second.copy()   # The person's, kept, between slices: the same token, another ID.
        copy.name, copy.use_fake_user = "PersonsCopyOfJobs", True
        copies += work.mine(copy)
        work.close()
        left += [a.name for a in bpy.data.actions if a.name.startswith(("JobProxy", "JobTransfer"))]
        copies += "PersonsCopyOfJobs" not in bpy.data.actions
        _gone(("JobProxy", "JobTransfer", "PersonsCopy"))   # Each trial on its own.
    check("a_slice_that_frees_and_makes_leaves_nothing", not left and not unowned and not copies and
          "PersonsOwnAction" in bpy.data.actions, {"left": left[:5], "unowned": unowned, "copies_taken": copies},
          reused)


def persons_copy_at_a_freed_address_case():
    """The job frees one of its actions in a slice; the person then copies another of the job's actions (the copy
    carries the job's token, nothing holds it yet). Where the copy lands at the freed action's address, ownership by
    address read it as the job's and ``close`` removed it; by session_uid it is never the job's."""
    from angelo_agent import motion_workspace
    taken, removed, reused, unarmed = 0, [], 0, []
    for _ in range(TRIALS):
        work = motion_workspace.Workspace(bpy.context.scene)
        holders = [bpy.data.objects.new("WorkHolder", None) for _i in range(2)]
        for holder in holders:
            work.link(holder)
        with work.override():
            freed = bpy.data.actions.new("JobFreedAction")
            kept = bpy.data.actions.new("JobKeptAction")
            holders[0].animation_data_create().action = freed
            holders[1].animation_data_create().action = kept
        armed = work.mine(freed) and work.mine(kept)   # A collision is credited only when both were the job's
        if not armed:                                  # and the copy carries the token with nothing holding it.
            unarmed.append("seeds not the job's")
        address = freed.as_pointer()
        with work.override():
            holders[0].animation_data.action = None
            bpy.data.actions.remove(freed)
        copy = kept.copy()   # The person's, right after the free: often at the freed address.
        copy.name = "PersonsFreshCopy"
        if copy.get(motion_workspace.MARK) != work.token or copy.users:
            unarmed.append("copy without the token, or held")
        elif armed:
            reused += copy.as_pointer() == address
        taken += work.mine(copy)
        work.close()
        if "PersonsFreshCopy" not in bpy.data.actions:
            removed.append("PersonsFreshCopy")
        _gone(("JobFreed", "JobKept", "PersonsFresh"))
    check("the_persons_copy_at_a_freed_address_is_theirs", not taken and not removed and not unarmed,
          {"taken": taken, "removed_by_close": len(removed), "unarmed": unarmed[:3]}, reused)


def rollback_on_the_rig_case():
    """A job that works on the rig itself (``Rollback`` without ``owned``) frees an action that was there before it
    began (an earlier proxy of its own, held by nothing) and makes one on the rig: the new one is the job's and goes at
    ``undo``, wherever it landed; the rig's own action comes back, and an NLA strip's pre-job action stays."""
    from angelo_agent import motion_job_safety
    data = bpy.data.armatures.new("IdentityRig")
    rig = bpy.data.objects.new("IdentityRig", data)
    bpy.context.scene.collection.objects.link(rig)
    own = bpy.data.actions.new("PersonsRigAction")
    strip_action = bpy.data.actions.new("PersonsStripAction")
    ad = rig.animation_data_create()
    ad.action = own
    track = ad.nla_tracks.new()
    track.strips.new("PersonsStrip", 1, strip_action)
    left, wrong, reused, failed = [], [], 0, []
    for _ in range(TRIALS):
        earlier = bpy.data.actions.new("JobEarlierProxy")   # Before the job's rollback point; nothing holds it.
        rollback = motion_job_safety.Rollback(rig, pose=False, assign=True, owned=None)   # The fallback, named.
        address = earlier.as_pointer()
        bpy.data.actions.remove(earlier)
        made = bpy.data.actions.new("JobMadeOnRig")
        reused += made.as_pointer() == address
        rig.animation_data.action = made
        failed += rollback.undo()
        left += [a.name for a in bpy.data.actions if a.name.startswith(("JobMadeOnRig", "JobEarlier"))]
        if rig.animation_data.action != own or "PersonsStripAction" not in bpy.data.actions \
                or track.strips[0].action != strip_action:
            wrong.append(getattr(rig.animation_data.action, "name", None))
            rig.animation_data.action = own
        _gone(("JobMadeOnRig", "JobEarlier"))
    check("rollback_fallback_removes_its_own_and_keeps_the_rigs", not left and not wrong and not failed,
          {"left": left[:5], "wrong": wrong[:5], "unrestored": failed[:5]}, reused)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    slice_frees_and_makes_case()
    persons_copy_at_a_freed_address_case()
    rollback_on_the_rig_case()
    state["success"] = bool(state["checks"]) and all(state["checks"].values())


try:
    main()
except Exception as error:   # noqa: BLE001 - reported, the suite fails.
    state["error"] = "".join(traceback.format_exception(error))
finally:
    state["failed"] = [name for name, ok in state["checks"].items() if not ok]
    (OUT / "motion-identity.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_IDENTITY", json.dumps({"success": state["success"], "failed": state["failed"],
                                                 "inconclusive": state["inconclusive"]}), flush=True)
