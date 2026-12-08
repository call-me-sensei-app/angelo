# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the runner checks around a wrapped operator call (doc/angelo/wrapped_ops.rst, "The runner").

Every refusal names its ``reason`` in its details; ``test_native_wrapped_op_runner`` fails on a reason here that no
Blender case triggers.

* ``animation_guard`` (before): a written object's Action is refused when shared with other users or kept live by
  an earlier ``action_set ASSIGN`` (the native animation kinds' guard, ``anim_channels.guard``); tweak mode is
  refused by staging, for every kind.
* ``claim`` (from the span the runner opens before it measures or evaluates anything, to its end, however the call
  ends: the mutation boundary, AUD-PB-01): every new ID is the stage's or the document's, by who allocated it
  (``span_begin``: Blender records who made each ID when its session uid is given, once, never changed by later Main
  membership: a pre-existing ID that leaves Main and comes back, or gets a new uid, is never the run's;
  BKE_angelo_id_ownership.hh). The run's own code is the runner's and the sealed operator's own methods; anything
  Blender calls back meanwhile (an application handler, a Python driver, a property's update, get or set, another
  registered class's method) is a callback. Message-bus notifications and draw callbacks are not scoped; no path from
  the three enabled operators reaches them inside a call (stated limit: an operator added later is checked for it).
  The span is the run's: only its token reads or closes it, agent code reaches none of it, and a span no longer open
  refuses the call (``SPAN_LOST``). The stage's: what the run itself allocated that nothing outside the stage uses and
  that has no fake user; it is tracked on the stage, so a refusal never leaves one in the file. The span is bound to
  the document it opened on: a document cleared or replaced meanwhile refuses the call (``DOCUMENT_REPLACED``).
  Everything else (a callback's, one linked or overridden, one the document came to use, directly or through another
  of the document's, even after an earlier claim tracked it) is the document's: left in place, never removed with the
  stage, and the call is refused (``CALLBACK_CREATED``, partial changes possible). Allocations on other threads are
  not recorded (stated limit: Blender's ID creation is main-thread only for the operators wrapped here).
* ``account`` (last, after every callback-capable step): a freed ID, an object ``creates`` does not allow, one
  outside the stage, or another ID of a type ``new_ids`` does not name is refused.
* ``written_families`` (after): a written object may change only the families the declaration names (``mutates``),
  which are the ones commit carries; a change in any other family would be dropped at commit, so it is refused.
  A pose bone's constraint settings are carried when the kind names ``pose_constraints``; its constraint stack
  (added, removed, renamed, reordered), the settings commit cannot write, custom properties and custom shape never
  are (``POSE_DATA``).
* ``finite`` (after): a written object's transforms, pose channels and Action keys are finite numbers.
* ``status`` (checks): a check row is ``{"check", "status", "why"}`` or ``{"name", "passed", "detail"}``; anything else
  is the lane's error (``INTERNAL_ERROR``), never a silent ``unknown``.
"""

import math
import time

import bpy

from .refusal_codes import RefusalError

def _family_needs():
    """``needs(family, object_type)``: the declared families that let a run change ``family`` (none: never carried for
    a wrapped kind). The tables live in this closure (break-it S2-R3: a module-level dict can be edited in place by a
    script, which switched POSE_DATA off for the session)."""
    needs = {"transforms": ("transforms",), "modifiers": ("modifiers",), "vertex_groups": ("vertex_groups",),
             "materials": ("mesh", "data"), "animation": ("animation",), "nla_stack": ("nla_stack",), "pose": ("pose",),
             "pose_constraints": ("pose_constraints",), "constraints": (), "properties": (), "visibility": (),
             "pose_extras": ()}
    data_needs = {"MESH": ("mesh", "data"), "ARMATURE": ("armature", "data"), "CURVE": ("curve", "data"),
                  "SURFACE": ("curve", "data"), "FONT": ("curve", "data"), "CURVES": ("curve", "data")}

    def needed(family, object_type):
        return data_needs.get(object_type, ("data",)) if family == "data" else needs.get(family, ())
    return needed


family_needs = _family_needs()


def refuse(message, code, reason, **details):
    error = RefusalError(message, code=code, details=dict(details, reason=reason))
    error.partial_changes_possible = False   # On the stage only: nothing reaches the scene.
    raise error


def partial_refuse(message, code, reason, **details):
    """A refusal after something outside the stage changed the document (``claim``): it stays as it is."""
    error = RefusalError(message, code=code, details=dict(details, reason=reason))
    error.partial_changes_possible = True
    raise error


def animation_guard(context, item, objects, roles):
    if "animation" not in item["mutates"]:
        return
    from .anim_channels import guard
    for handle, role in roles:
        obj = objects[handle]
        data = obj.animation_data
        if role != "write" or data is None:
            continue   # Tweak mode never reaches here: staging refuses it for every kind (program_objects).
        guard(context, handle, "object")   # ACTION_SHARED, ACTION_ASSIGNED, as the native animation kinds refuse.


def span_begin():
    """Open this thread's allocation span (``claim``): its owner, which ``claim`` and ``span_end`` need, or None when a
    span is open already (one run at a time on a thread). The owner stays with the run (a local), never in a module;
    if it is ever dropped without ``span_end`` (an exception before the runner's ``try``), the span closes with it, so
    it can never hold the document for the rest of the session."""
    import _bpy
    return _bpy._angelo_id_ownership_begin()


def span_end(token):
    """Close the run's span: False when it was no longer open (something closed it), which refuses the call."""
    import _bpy
    return bool(_bpy._angelo_id_ownership_end(token))


SPAN_LOST = "The wrapped operation's record of new data-blocks was closed before the call ended"


def _journal(token):
    """``(made, called_back, freed)`` since ``span_begin``: the live local IDs the run itself allocated, and those
    callbacks allocated with any the run allocated linked or as an override (one pass over Main in C, never a Python
    scan), and the session uids of IDs that existed before the span and left Main during it. A span no longer open is never read as "nothing happened": the call is refused."""
    import _bpy
    try:
        read = _bpy._angelo_id_ownership_read(token)
    except RuntimeError as error:   # The document was cleared or replaced, or changed while it was being read.
        for tag, reason, words in (("ANGELO_DOCUMENT_REPLACED", "DOCUMENT_REPLACED", "the document was replaced"),
                                   ("ANGELO_JOURNAL_CHANGED", "JOURNAL_CHANGED", "its data-blocks changed while they were read")):
            if tag in str(error):
                raise RefusalError("While the wrapped operation ran, %s; what it made cannot be accounted for"
                                   % words, code="INTERNAL_ERROR", details={"reason": reason}) from None
        raise
    if read is None:
        raise RefusalError(SPAN_LOST, code="INTERNAL_ERROR", details={"reason": "SPAN_LOST"})
    return read


def document_side(candidates, inside, document=()):
    """Of the created IDs in ``candidates``, ``document`` grown to every one the document uses, directly or through
    another of the document's (a fixpoint): an ID one of whose users is outside ``inside`` (the stage's IDs and the
    run's), or is the document's already. Blender is asked about every candidate's users whatever its user count (a
    parent or a constraint target holds none); one nothing uses at all is never the document's, so only those with a
    user enter the fixpoint, and ``inside`` (a set, or a function that makes it) is built only then. Shared by
    ``claim`` and the stage's teardown recheck (``program_storage._spared_live``), so both see the same IDs as the
    document's."""
    document = set(document)
    candidates = [block for block in candidates if block not in document]
    if not candidates:
        return document
    started = time.perf_counter()
    users = bpy.data.user_map(subset=candidates)
    walk_noted(time.perf_counter() - started)
    used = [block for block in candidates if users.get(block)]
    if not used:
        return document
    inside = inside() if callable(inside) else inside
    grew = True
    while grew:
        grew = False
        for block in used:
            if block not in document and any(user not in inside or user in document for user in users.get(block, ())):
                document.add(block)
                grew = True
    return document


def _local(block):
    return getattr(block, "library", None) is None and getattr(block, "override_library", None) is None


def _walk_costs():
    """``(noted, estimate)``: the ``user_map`` walk's measured seconds per Main ID in this process, kept in this closure
    (a script cannot edit it), and what one walk costs on the open file now: that rate times the file's ID count, the
    walk measured here once when nothing measured it yet (break-it r2 S2; the claim walks once per call, last)."""
    rate, names = [], []

    def is_id(struct):
        while struct is not None:
            if struct.identifier == "ID":
                return True
            struct = struct.base
        return False

    def size():
        if not names:   # bpy.data's ID collections, found once.
            names.extend(prop.identifier for prop in bpy.data.bl_rna.properties
                         if prop.type == 'COLLECTION' and is_id(getattr(prop, "fixed_type", None)))
        return sum(len(getattr(bpy.data, name, ())) for name in names)

    def noted(seconds):
        ids = size()
        if ids:
            rate[:] = [seconds / ids]

    def estimate(context):
        if not rate:
            started = time.perf_counter()
            bpy.data.user_map(subset=[context.scene])
            noted(time.perf_counter() - started)
        return rate[0] * size() if rate else 0.0
    return noted, estimate


walk_noted, walk_estimate = _walk_costs()


def claim(context, token, walk=True):
    """``(the stage's, the document's, freed)`` from the allocation journal of the run's span (``token``; module
    docstring). The stage's (what the run allocated that nothing outside the stage uses; a fake user does not make it
    the document's) are tracked on it, so its cleanup removes them. The document's (a callback's, one linked or
    overridden, one the document came to use, even after an earlier claim tracked it: ``document_side``) are left as
    they are and untracked. ``freed``: pre-existing IDs that left Main.

    ``walk=False`` (the claims before the last): what the journal alone tells, every ID the run made tracked, no walk
    of the file's pointers; the last claim walks once, a refusal's claim walks too (its result says what the document
    kept), and the stage's teardown asks the same question (``stage_recheck``), so an ID the document came to use is
    never removed either way. One walk per call, not one per claim: the cost follows the run's own IDs, not the file
    (r6 latency)."""
    made, called_back, freed = _journal(token)   # Linked or overridden ones the run made come as the document's.
    document = set(called_back)
    candidates = made
    if candidates and walk:
        document = document_side(candidates, lambda: set(made) | document | set(context.owned_ids), document)
    owned = [block for block in candidates if block not in document]
    tracked = context.owned_ids
    for block in owned:
        if block not in tracked:   # Already tracked by an earlier claim: one call per ID per run, not per claim.
            context.track_id(block)
    for block in document:   # One the document came to use since an earlier claim: never removed with the stage.
        if _local(block):
            context.untrack_id(block)
    return owned, [block for block in list(made) + list(called_back) if block in document], list(freed)


def document_created(item, made, error=None):
    """The document's new IDs (``claim``) refuse the call, or mark the refusal already raised: partial changes. Any
    other exception (an internal error, an interrupt) propagates as it is; the IDs are left either way."""
    if not made:
        return
    names = sorted("%s %s" % (block.id_type, block.name) for block in made)[:8]
    if error is not None:
        if isinstance(error, RefusalError):
            error.partial_changes_possible = True
            error.details = dict(getattr(error, "details", None) or {}, document_created=names)
        return
    partial_refuse("While %s ran, %s became the document's (made by a handler, a property or another add-on's code "
                   "it called, linked or overridden, or used by the document); left as it is, and the call is refused"
                   % (item["operator"], ", ".join(names)), "UNSUPPORTED", "CALLBACK_CREATED", document_created=names)


def allowed_creates(item, parameters):
    creates = set(item["creates"] or ())
    for member, condition in (item.get("creates_if") or {}).items():
        name, values = condition
        if parameters.get(name, item["parameters"]["properties"][name].get("default")) not in values:
            creates.discard(member)
    return creates


def account(context, item, parameters, freed, new):
    """Refuse what the new and freed IDs say the run did outside its declaration; returns the new objects."""
    if freed:
        refuse("%s removed a datablock; a wrapped operation may only add" % item["operator"], "UNSUPPORTED",
               "FREED_DATA")
    objects = [block for block in new if isinstance(block, bpy.types.Object)]
    if objects and not allowed_creates(item, parameters):
        refuse("%s created %d object(s); this call creates none" % (item["operator"], len(objects)), "UNSUPPORTED",
               "NEW_OBJECTS")
    if any(context.scene.objects.get(obj.name) != obj for obj in objects):
        refuse("%s created an object outside the program's stage" % item["operator"], "UNSUPPORTED",
               "OUTSIDE_STAGE")
    allowed = set(item.get("new_ids") or ()) | {"KEY"}   # A shape-key block comes with shape keys.
    others = sorted({block.id_type for block in new if not isinstance(block, bpy.types.Object)
                     and block.id_type not in allowed})
    if others:
        refuse("%s added %s, which it does not declare" % (item["operator"], ", ".join(others)), "UNSUPPORTED",
               "NEW_DATABLOCKS")
    return objects


def written_families(item, before, after, written):
    """Refuse a written object's change in a family the declaration does not name (commit would drop it)."""
    declared = set(item["mutates"])
    for name in sorted(written):
        then, now = before["objects"].get(name), after["objects"].get(name)
        if then is None or now is None:
            continue
        # What commit never carries first: an added constraint also changes the carried settings, and must read as
        # the stack change it is.
        for family in sorted(set(then["families"]) | set(now["families"]), key=lambda name: (name != "pose_extras",
                                                                                               name)):
            if then["families"].get(family) == now["families"].get(family):
                continue
            needs = family_needs(family, then["type"])
            if declared & set(needs):
                continue
            if family == "pose_extras":
                refuse("%s changed a bone's constraint stack, custom properties or custom shape on %s, which the "
                       "commit does not carry yet; run it from the Rig menu or a reviewed script"
                       % (item["kind"], name), "UNSUPPORTED", "POSE_DATA")
            refuse("%s changed %s's %s, which it does not declare (the commit would drop it)"
                   % (item["kind"], name, family.replace("_", " ")), "UNSUPPORTED", "UNDECLARED_CHANGE",
                   family=family)


def _numbers(values):
    return all(math.isfinite(value) for value in values)


def finite(obj):
    """Names of what holds a non-finite number on ``obj``: transforms, pose channels, its Action's keys and handles."""
    import numpy
    from . import wrapped_op_snapshots
    bad = []
    if not _numbers(list(obj.location) + list(obj.rotation_euler) + list(obj.rotation_quaternion) + list(obj.scale)):
        bad.append("transforms")
    if obj.pose is not None and not all(_numbers(getattr(bone, name)) for bone in obj.pose.bones
                                        for name in ("location", "rotation_quaternion", "rotation_euler",
                                                     "rotation_axis_angle", "scale")):
        bad.append("pose")
    action = obj.animation_data.action if obj.animation_data else None
    if action is not None and not all(numpy.isfinite(numpy.frombuffer(values)).all()
                                      for _path, _index, values, _modes in wrapped_op_snapshots._keys(action)):
        bad.append("keys")
    return bad


def status(item, row):
    """A check row in either shape the lanes wrote, as ``{"check", "status", "why"}``; a malformed row refuses."""
    if isinstance(row, dict) and isinstance(row.get("status"), str) and row["status"] in ("pass", "fail", "unknown"):
        state = row["status"]
    elif isinstance(row, dict) and "passed" in row and row["passed"] in (True, False, None):
        state = "unknown" if row["passed"] is None else ("pass" if row["passed"] else "fail")
    else:
        refuse(("%s's checks returned a row the runner cannot read: %r" % (item["kind"], row))[:300],
               "INTERNAL_ERROR", "MALFORMED_CHECK")
    return {"check": str(row.get("check", row.get("name", "check")))[:64], "status": state,
            "why": str(row.get("why", row.get("detail", "")))[:300]}
