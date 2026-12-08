# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the MOTION jobs (job_motion, job_motion_between) do around applying a clip, so a failure leaves the rig as it
was and says so truthfully, and nothing private stays behind (doc/angelo/ai_motion.rst, "The job"; 2.2.0 break-it
S1, S4, S7).

* ``Rollback``: taken before anything changes (the active action and slot, the rig's bones, the pose values every
  unkeyed channel holds, which actions exist). ``undo()`` puts every one back: the action and slot, actions this job
  made removed, IK controls it added removed, the pose values restored. Then the receipt's ``scene_changed`` is False.
* ``path_free``: a failure's text with the motion folder named ``<motion folder>`` and any other absolute path reduced to
  its file name, so neither the agent nor the card sees a home folder; the full text goes to Angelo's log.
* ``remove_clip`` / ``sweep_clips``: a clip holds the person's words (its header's ``source``), so it is deleted once
  read (every outcome), and leftovers older than ``STALE_S`` go when the next job starts.
"""

import logging
import os
import re
import time
from pathlib import Path

from . import owned_paths

log = logging.getLogger(__name__)
STALE_S = 3600
_QUOTED = re.compile(r"(['\"])((?:file:/+)?(?:[A-Za-z]:[\\/]|\\\\|/)[^'\"\n]*?)\1")   # May hold spaces.
# An unquoted path: a folder name may hold spaces (D:\Motion Clips\...), the last part doesn't. Never inside a
# word or right after a placeholder ("<motion folder>/clips/x.npz" keeps its folder).
_ABSOLUTE = re.compile(r"(?<![\w>.])(?:file:/+)?(?:[A-Za-z]:[\\/]|\\\\|/)(?:[^\\/\n'\"<>|:*?]+[\\/])+"
                       r"([^\\/\s'\"<>|:*?]*)")


def snapshot(target):
    """{(data_path, index): value} of every pose-bone transform and constraint influence on ``target``: the values an
    unkeyed channel holds at every frame, taken before retargeting writes over them."""
    import bpy
    out = {}
    for bone in target.pose.bones:
        base = 'pose.bones["%s"]' % bpy.utils.escape_identifier(bone.name)
        for prop in ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale"):
            for index, value in enumerate(getattr(bone, prop)):
                out[("%s.%s" % (base, prop), index)] = float(value)
        for constraint in bone.constraints:
            path = '%s.constraints["%s"].influence' % (base, bpy.utils.escape_identifier(constraint.name))
            out[(path, 0)] = float(constraint.influence)
    return out


def restore(target, values):
    """Put a ``snapshot``'s values back (keyed channels are evaluated from the action anyway)."""
    for (data_path, index), value in values.items():
        try:
            owner, _, prop = data_path.rpartition(".")
            holder = target.path_resolve(owner)
            current = getattr(holder, prop)
            if hasattr(current, "__setitem__"):
                current[index] = value
            else:
                setattr(holder, prop, value)
        except (ValueError, AttributeError, TypeError):
            continue


class Rollback:
    def __init__(self, target, pose=True, assign=True, owned=None):
        """``pose``: also the rig's bones, Angelo IK and unkeyed values (False when the job works on a copy of the
        rig, motion_workspace, and only assigns the action: the person may pose the rig meanwhile). ``assign``: the
        rig's action put back too (False when the job assigns nothing before its finish's hand-over, job_motion_apply:
        the action the person has then is theirs); ``owned``: a callable giving exactly the actions the job made
        (motion_workspace.Workspace.owned_actions), the only ones removed; without it, a job that worked on the rig
        itself, the new actions the rig holds."""
        import bpy
        from .ik_controls import limbs
        data = target.animation_data
        self.target, self.assign, self.owned = target, assign, owned
        self.action = data.action if data is not None else None
        self.slot = data.action_slot if data is not None and self.action is not None else None
        self.fake = self.action.use_fake_user if self.action is not None else False
        self.bones = {b.name for b in target.data.bones} if pose else None
        self.had_ik = bool(limbs(target)) if pose else True
        self.values = snapshot(target) if pose else {}
        # By session_uid: names are the person's to reuse, and a freed action's address is reused by the next one.
        self.actions = {a.session_uid for a in bpy.data.actions}

    def undo(self):
        """Everything back as it was; returns the steps that could not be undone (empty when all were)."""
        import bpy
        from .ik_controls import _remove
        failed, target = [], self.target
        held = set()   # A job that worked on the rig itself: the new actions the rig holds now are the job's.
        data = target.animation_data
        if self.assign and data is not None:
            held = {a.session_uid for a in [data.action] + [s.action for t in data.nla_tracks for s in t.strips]
                    if a is not None and a.session_uid not in self.actions}
        try:
            if self.assign and (self.action is not None or target.animation_data is not None):
                data = target.animation_data_create()
                data.action = self.action
                if self.slot is not None:
                    data.action_slot = self.slot
        except (ReferenceError, RuntimeError, TypeError) as error:
            failed.append("action: %s" % error)
        if self.assign and self.action is not None:
            set_fake(self.action, self.fake)   # Never on linked data (it was never changed there).
        # Only the job's own, by identity: never an action the person made meanwhile, whoever holds it (a shape
        # key's: r4 MUST 3, audit #294 P1).
        doomed = list(self.owned()) if self.owned is not None else [
            a for a in bpy.data.actions if a.session_uid in held and not _theirs(a)]
        for action in doomed:
            bpy.data.actions.remove(action)
        if self.bones is not None and not self.had_ik and {b.name for b in target.data.bones} - self.bones:
            try:
                _remove(target)
            except Exception as error:   # noqa: BLE001 - named in the result, never hidden.
                failed.append("controls: %s" % error)
        restore(target, self.values)
        return failed


KEPT = "angelo_previous_action"   # On a job's new action: the linked or overridden action it replaced.


def local(datablock):
    """Whether this file owns ``datablock``: neither linked from a library nor a library override. A motion job writes
    only such data (anim-layers finding 12-04: In-between set a fake user on a linked action)."""
    return datablock.library is None and datablock.override_library is None


def set_fake(action, value):
    """``action``'s fake user set to ``value`` only where this file owns it and it differs: linked and override data
    are never written, a rollback included."""
    if local(action) and action.use_fake_user != value:
        action.use_fake_user = value


def own_copy(datablock):
    """A copy of ``datablock`` this file owns outright: ``ID.copy`` keeps a library override's override data, and
    a reload rebuilds an override from its linked reference, dropping what a job wrote into it (hardening r1 MUST 2)."""
    copy = datablock.copy()
    if copy.override_library is not None:
        copy.make_local()
    return copy


def keep(previous, made):
    """The action a motion job replaced, kept for the person to switch back to; the receipt's note. This file's own:
    its fake user. A linked or overridden one is never written: the job's new action (this file's) holds it by a
    reference (``KEPT``), so it stays linked across a save and reload instead of being dropped unused."""
    if local(previous):
        previous.use_fake_user = True
        return "previous action kept: %s" % previous.name
    made[KEPT] = previous
    source = previous.library.name if previous.library is not None else "an override"
    return "previous action kept: %s (linked from %s; held by %s)" % (previous.name, source, made.name)


def _theirs(action):
    """Whether someone else made or uses an action that appeared during the job: a fake user, or an object outside a
    motion job's work scene (motion_workspace.MARK) holding it (the person kept working meanwhile)."""
    import bpy
    if action.use_fake_user:
        return True
    for obj in bpy.data.objects:
        ad = obj.animation_data
        if ad is not None and not obj.get("angelo_work_scene") and (
                ad.action == action or any(s.action == action for t in ad.nla_tracks for s in t.strips)):
            return True
    return False


class ApplyFailed(Exception):
    """Applying the clip failed and ``Rollback.undo`` ran: ``cause`` (the exception), ``unrestored`` (what couldn't
    be put back; empty when the rig is exactly as it was)."""
    def __init__(self, cause, unrestored):
        super().__init__(str(cause))
        self.cause, self.unrestored = cause, unrestored


def path_free(text, base=None):
    """``text`` without absolute paths (module doc): the motion folder named, any other path reduced to its file
    name, or to ``<folder>`` when it ends in a folder (a home folder's last part is someone's name)."""
    text = str(text)
    if base is not None:
        for spelled in sorted({str(base), os.path.realpath(str(base))}, key=len, reverse=True):
            spelled = spelled.rstrip("\\/") or spelled
            text = text.replace(spelled, "<motion folder>")
    text = _QUOTED.sub(lambda m: m.group(1) + _last(m.group(2)) + m.group(1), text)
    return _ABSOLUTE.sub(lambda m: _last(m.group(0)), text)


def _last(path):
    """A path's file name; ``<folder>`` for a path whose last part has no extension (a folder, a home folder)."""
    name = re.split(r"[\\/]", path.rstrip("\\/"))[-1]
    return name if re.search(r"\.[A-Za-z0-9]{1,8}$", name) and not name.startswith(".") else "<folder>"


def log_failure(what, code, detail, tail=()):
    """The whole story for support, in Angelo's log only."""
    log.warning("%s failed (%s): %s%s", what, code, detail, ("\nworker log:\n" + "\n".join(tail)) if tail else "")


def remove_clip(stem):
    for suffix in (".json", ".npz"):
        try:
            owned_paths.require_writable(Path(str(stem) + suffix)).unlink(missing_ok=True)
        except OSError:
            pass


def sweep_clips(base, now=None):
    """Delete clips older than ``STALE_S`` (a crash, a quit mid-job) from ``<base>/clips``."""
    folder = Path(base) / "clips"
    now = time.time() if now is None else now
    try:
        entries = list(folder.iterdir())
    except OSError:
        return 0
    removed = 0
    for path in entries:
        try:
            if path.suffix in (".json", ".npz") and now - path.stat().st_mtime > STALE_S:
                owned_paths.require_writable(path).unlink()
                removed += 1
        except OSError:
            continue
    return removed
