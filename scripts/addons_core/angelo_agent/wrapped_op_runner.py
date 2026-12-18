# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The kernel of a wrapped kind: one of Angelo's reviewed operators on the program's stage
(doc/angelo/wrapped_ops.rst, "The runner"; the agent-verbs design, Part E).

``action_kernels.apply_operation`` hands a wrapped kind here with its staged target. Everything it reads about the
kind is a fresh, seal-checked copy of its declaration (``wrapped_op_kinds.declaration``) and the sealed operator
(``wrapped_op_seal``); its own tables live in a closure (``_tables``). In order:

1. **The operator as Angelo registered it** (``wrapped_op_seal.operator``), or ``OPERATOR_REPLACED``; registered and
   sealed first if nothing did yet (``ensure_sealed``: a worker). Then the allocation journal's span opens: **the
   mutation boundary** (AUD-PB-01). Everything after it may call back into the document (a measure, a price, the stage
   evaluation's handlers, a snapshot, the operator), so from here to the end, however the call ends, each new ID is
   claimed for the stage or left as the document's (``guards.claim``), and one the document uses refuses the call.
2. **Objects.** The target and every handle resolve to the program's staged copies, of the declared object type; a
   written one needs private data. The operator is given their staged names.
3. **The time, before the operator runs** (``wrapped_op_cost``). The declaration's ``measure`` counts the call's work
   (bones of every staged rig, frames stepped); input it cannot measure is refused (``UNMEASURABLE``), input past the
   bench grid's largest cell too (``LIMIT_EXCEEDED``). Then the ID scan's time, one stage evaluation and the first
   snapshot are timed, and the call is admitted when ``MARGIN`` times its predicted seconds fits what the program's
   turn has left after every earlier operation (``TURN_BUDGET``, ``PROGRAM_BUDGET``).
4. **Animation guard** (before the timing), then **run, snapshot**: the operator with ``EXEC_DEFAULT`` through
   ``wrapped_op_seal.dispatch`` (checked again at the call, and refused unless the sealed class itself ran) inside the
   stage override
   (``action_operator_modes.mode_override``: the stage's scene and view layer, the target the only selected and
   active object, no editor or window) in the declared mode; back in Object mode, the frame restored and evaluated.
   Every new ID is claimed whatever happens, so a refusal never leaves one of the stage's behind.
5. **What it may change** (``wrapped_op_guards``): new IDs as declared, nothing freed; written objects only in their
   declared families, with finite values; ``keeps_geometry`` proven; every other staged object unchanged.
6. **Checks**: a ``fail`` refuses (``CHECK_FAILED``); an ``unknown`` is an unverified effect; never a pass.
7. **Commit's facts**: a ``pose`` family copies every bone's channels; write handles report their families
   (``writes``); the receipt (capped, names only) goes in the read-back.

Approval, the preview, the one Undo step and the commit scope are the program's own: this is one of its kernels.
"""

import json
import math
import time

from . import (action_operator_modes, operator_state, wrapped_op_budget, wrapped_op_cost, wrapped_op_guards as guards,
               wrapped_op_kinds, wrapped_op_params, wrapped_op_seal, wrapped_op_snapshots)
from .action_budget import _update_stage
from .action_context import _readback
from .action_edit_context import require_stage_context
from .refusal_codes import RefusalError, refusal_code, refusal_details
from .rna_fields import property_declarations
from . import mesh_buffers

MAX_RECEIPT_BYTES = 2048
seal = wrapped_op_seal.seal   # Ends the deferred stage registering its operators (__init__.register); once, never confined.
refuse = guards.refuse


def _triangles(mesh):
    mesh.calc_loop_triangles()
    return len(mesh.loop_triangles)


def _tables():
    """The runner's own tables, held in this closure (break-it M2-R2: a module-level table hands its dict to a
    comparison a script makes): the declared modes, and the shared measures a mesh kind's input_bound may name, read
    from the staged target and handles (``objects["staged"]``)."""
    modes = {"OBJECT": "OBJECT", "POSE": "POSE", "EDIT_MESH": "EDIT", "EDIT_ARMATURE": "EDIT", "EDIT_CURVE": "EDIT"}
    measures = {
        "triangles": lambda objects: sum(_triangles(obj.data) for obj in objects["staged"] if obj.type == "MESH"),
        "faces": lambda objects: sum(len(obj.data.polygons) for obj in objects["staged"] if obj.type == "MESH"),
    }

    def mode(name):
        return modes.get(name, "OBJECT")

    def measure(name, objects):
        return measures[name](objects) if name in measures else None
    return mode, measure


mode_of, shared_measure = _tables()


def _staged(context, operation, target):
    """``{handle: staged object}`` and ``[(handle, role)]`` for the target and every handle in the parameters."""
    objects, roles = {}, []
    for path, handle, object_type, role in wrapped_op_kinds.handles(operation):
        obj = target if path == "target" else context.resolve(handle)
        if object_type is not None and obj.type != object_type:
            article = lambda word: ("an " if word[0] in "aeiou" else "a ") + word
            refuse("%s takes %s object; %s is %s" % (path, article(object_type.lower()), handle,
                                                     article(obj.type.lower())), "VALIDATION", "TARGET_TYPE")
        if role == "write" and obj.data is not None:
            context.require_private(obj.data)
        objects[handle] = obj
        roles.append((handle, role))
    return objects, roles


def _keywords(call, item, operation, objects, target):
    """The parameters as the operator receives them (names for handles, the target's name in ``target_property``),
    then mapped onto its properties: a list for an ENUM_FLAG set, canonical JSON for a structured value in a string."""
    schema = wrapped_op_kinds.program_schema(item)
    names = {handle: obj.name for handle, obj in objects.items()}
    parameters = wrapped_op_params.replaced(schema, operation["parameters"], names)
    if item.get("target_property"):
        parameters[item["target_property"]] = target.name
    keywords, properties = {}, property_declarations(call.get_rna_type())   # The operator's own properties (its RNA type).
    for name, value in parameters.items():
        prop = properties[item["map"][name]]
        if prop.type == "STRING" and not isinstance(value, str):
            value = json.dumps(value, sort_keys=True, separators=(",", ":"))
        elif prop.type == "ENUM" and prop.is_enum_flag:
            value = set(value)
        keywords[item["map"][name]] = value
    return parameters, keywords


def _view(context, target, objects, parameters):
    return {"target": target, "handles": {o.name: o for o in objects.values() if o is not target},
            "staged": list(dict.fromkeys(objects.values())), "stage": list(context.scene.objects),
            "parameters": parameters}


def _price(item, view):
    """The declaration's own seconds for this stage (``price``): work its operator does that the runner's terms
    don't see (a rig that drives its own bones re-evaluated per written bone, an operator's own probing), on this
    machine, so no factor. Added to the prediction, so admission and the deadline both count it."""
    if not item.get("price"):
        return 0.0
    try:
        seconds = float(item["price"](view))
    except Exception as error:   # noqa: BLE001  A lane's function; the program reports it, nothing runs.
        refuse("%s's price could not run: %s: %s" % (item["kind"], type(error).__name__, str(error)[:200]),
               "INTERNAL_ERROR", "PRICE_FAILED")
    if not math.isfinite(seconds) or seconds < 0:
        refuse("%s's price gave %r seconds" % (item["kind"], seconds), "INTERNAL_ERROR", "PRICE_FAILED")
    return seconds


def _measured(context, item, target, objects, parameters):
    bound = item["input_bound"]
    view = _view(context, target, objects, parameters)
    try:
        measured = dict(item["measure"](view)) if item.get("measure") else {
            name: shared_measure(name, view) for name in bound}
    except ValueError as error:   # The declaration's own words: input it can't bound (an extra object per frame).
        refuse("%s: %s" % (item["kind"], error), "UNSUPPORTED", "UNMEASURABLE")
    except Exception as error:   # noqa: BLE001  A lane's function; the program reports it, nothing runs.
        refuse("%s's measure could not run: %s: %s" % (item["kind"], type(error).__name__, str(error)[:200]),
               "INTERNAL_ERROR", "MEASURE_FAILED")
    missing = [name for name in bound if not isinstance(measured.get(name), int) or measured[name] < 0]
    if missing:
        refuse("%s's input was not measured for %s" % (item["kind"], ", ".join(missing)), "INTERNAL_ERROR",
               "UNMEASURED")
    return measured


def _geometry(obj):
    """A mesh's topology, exact vertex positions and shape keys (what keeps_geometry promises not to change)."""
    import hashlib
    import numpy
    positions = numpy.empty(len(obj.data.vertices) * 3, dtype=numpy.float32)
    mesh_buffers.read_positions(obj.data, positions)
    keys = hashlib.blake2b(digest_size=16)
    operator_state._shape_keys(getattr(obj.data, "shape_keys", None), keys)
    return operator_state.topology(obj.data), positions.tobytes(), keys.hexdigest()


def _declared(item, name, *args):
    """A declaration's own function (checks, receipt): its error refuses the operation, never escapes the kernel."""
    try:
        return item[name](*args)
    except Exception as error:   # noqa: BLE001  A lane's function; the program reports it, nothing commits.
        refuse("%s's %s could not run: %s: %s" % (item["kind"], name, type(error).__name__, str(error)[:200]),
               "INTERNAL_ERROR", "DECLARED_FAILED")


def _call(context, target, idname, keywords, mode):
    with action_operator_modes.mode_override(context, target, mode):
        require_stage_context(context)   # The stage's scene and view layer, never the artist's.
        try:
            result = wrapped_op_seal.dispatch(idname, keywords)   # Checked at the call; the sealed class itself ran.
        except (RuntimeError, TypeError) as error:   # Its own report (a rig it cannot pose): the agent can correct.
            if wrapped_op_cost.passed() is not None:   # Its stepping loop's deadline (frame_check), not a report.
                raise wrapped_op_cost.DeadlinePassed(str(error)) from None
            code = refusal_code(error)
            refuse("The operator refused: %s" % str(error).strip()[:300], "VALIDATION" if code == "UNKNOWN" else code,
                   "OPERATOR_REFUSED", **refusal_details(error))
        if wrapped_op_cost.passed() is not None:   # Cancelled by its deadline, the exception reported, not raised.
            raise wrapped_op_cost.DeadlinePassed("stopped at its deadline")
        return result


def _claims(context, timing, claim_s):
    """``timing`` for a call stopped at its deadline: the one claim it made after the call as measured
    (``claim_after_call_s``) beside that claim's charge (``claim_priced_s``); the same work on both sides."""
    return dict(timing, claim_after_call_s=round(context.extras.get("wrapped_claim_s", 0.0), 4),
                claim_priced_s=round(claim_s, 4))


def _over_deadline(item, ran, allowed, timing):
    refuse("%s ran %.2f s, past the %.2f s allowed for it here (its prediction %.2f s, with its margin and the turn's "
           "slack): its stage and what it made there are discarded. The machine may have been busy, or the prediction "
           "too low for this input: run it again, or from its menu if it keeps stopping"
           % (item["kind"], ran, allowed, timing.get("predicted_s") or 0.0), "LIMIT_EXCEEDED", "TURN_BUDGET",
           **dict(timing, limit="turn_budget", ran_s=round(ran, 3), allowed_s=round(allowed, 3)))


def _run(context, item, target, keywords, frame, token):
    """The call and Object mode, frame and evaluation back, every new ID claimed even if anything here raises."""
    try:
        result = _call(context, target, item["operator"], keywords, mode_of(item["mode"]))
        if "FINISHED" not in result:
            refuse("%s did not finish (%s)" % (item["operator"], ", ".join(sorted(result))), "CHECK_FAILED",
                   "NOT_FINISHED")
        context.assert_staged(target)   # Back in Object mode, still the private copy.
        if context.scene.frame_current != frame:
            context.scene.frame_set(frame)
        _update_stage(context)
    finally:
        # Before any refusal propagates (break-it S2), without the walk (the last claim walks); timed, for the
        # receipt's claims_s (a deadline refusal's too).
        (new, made, freed), spent = wrapped_op_cost.timed(guards.claim, context, token, walk=False)
        context.extras["wrapped_claim_s"] = spent
    guards.document_created(item, made)
    return new, freed, spent


def run(context, target, operation):
    """Run one wrapped operation on its staged ``target``; return the program's read-back for it."""
    wrapped_op_seal.ensure_sealed()
    item = wrapped_op_kinds.declaration(operation["kind"])
    _cls, call = wrapped_op_seal.operator(item["operator"])
    # The mutation boundary: from here on every new ID is recorded at allocation as this run's or a callback's
    # (BKE_angelo_id_ownership.hh), and claimed however the call ends (module docstring).
    token = None   # The span's owner stays in this frame: only the run reads or closes its span.
    try:   # Acquired inside the cleanup scope: however the run unwinds, the finally closes what was opened.
        token = guards.span_begin()
        if token is None:
            raise RefusalError("A wrapped operation is already running on this thread", code="INTERNAL_ERROR")
        context.extras["wrapped_ran"] = True   # Its stage's cleanup rechecks the IDs it made (program_storage).
        context.extras["wrapped_started"] = time.perf_counter()   # The call as a whole, for ran_ratio and the cap.
        _journal, claim_s = wrapped_op_cost.timed(guards.claim, context, token, walk=False)
        # Its last claim asks Blender who uses what it made: one walk of the file's pointers, at its measured rate.
        walk_s = guards.walk_estimate(context) if item.get("new_ids") or item.get("creates") else 0.0
        try:
            return _run_operation(context, target, operation, item, call, claim_s, walk_s, token)
        except BaseException as error:
            # A refusal asks who uses what the run made (one walk, off the fast path): an ID the document came to use
            # marks the refusal partial and stays untracked, even one the last claim already untracked (r8).
            _, made, _freed = guards.claim(context, token)
            guards.document_created(item, made, error)
            raise
    finally:
        if token is not None and not guards.span_end(token):   # Something closed the run's span: its record is gone.
            raise RefusalError(guards.SPAN_LOST, code="INTERNAL_ERROR", details={"reason": "SPAN_LOST"})


def _run_operation(context, target, operation, item, call, claim_s, walk_s, token):
    objects, roles = _staged(context, operation, target)
    parameters, keywords = _keywords(call, item, operation, objects, target)
    measured = _measured(context, item, target, objects, parameters)
    wrapped_op_budget.admit(item, measured, operation["parameters"])   # Inside the bench grid, or refused.
    guards.animation_guard(context, item, objects, roles)
    handles = {obj.name: obj for handle, obj in objects.items() if obj is not target}
    written = {objects[handle].name for handle, role in roles if role == "write"}
    shapes = ({handle: _geometry(objects[handle]) for handle, role in roles
               if role == "write" and objects[handle].type == "MESH"} if item.get("keeps_geometry") else {})
    # What the runner does around the call, measured here on this stage and file before admitting it (M1-R3, S1-R3).
    # The span opened at the mutation boundary: whatever the evaluation's handlers create is a callback's. What the
    # stage owned by now (its private copies, made while staging) is not the call's to account for.
    owned = set(context.owned_ids)
    staged = list(context.scene.objects)   # Every staged object.
    steps = measured.get("frames", 0) > 0
    evaluation, timing = wrapped_op_cost.evaluation_seconds(
        context, steps, staged, wrapped_op_cost.stepped_frames(context, staged) if steps else None)
    live = {"ids": claim_s, "walk": walk_s, "evaluation": evaluation, "timing": timing,
            "residency": context.extras.get(wrapped_op_cost.RESIDENCY_KEY, 0.0),
            "declared": _price(item, _view(context, target, objects, parameters))}
    snapshot, live["snapshot"] = wrapped_op_cost.timed(wrapped_op_snapshots.take, context, target, handles,
                                                       extra=item.get("facts"))
    timing = wrapped_op_cost.admit(item, measured, live, context.extras.get(wrapped_op_cost.SPENT_KEY, 0.0))
    frame = context.scene.frame_current
    # The turn left for it: what earlier operations spent and what this call already spent before it runs (r7 S3).
    before = time.perf_counter() - context.extras["wrapped_started"]
    allowed = wrapped_op_cost.deadline_seconds(timing, context.extras.get(wrapped_op_cost.SPENT_KEY, 0.0) + before)
    if allowed is not None and allowed <= 0:   # Its own preparation used the rest of the turn: never dispatched (r8).
        refuse("%s has no time left in this turn (what ran before it used the rest): run it again"
               % item["kind"], "LIMIT_EXCEEDED", "TURN_BUDGET", limit="turn_budget",
               **_claims(context, timing, claim_s))
    started = time.perf_counter()
    try:
        with wrapped_op_cost.deadline(allowed):
            new, freed, claimed_s = _run(context, item, target, keywords, frame, token)
    except wrapped_op_cost.DeadlinePassed:   # The stage is discarded with the refusal: nothing reaches the scene.
        _over_deadline(item, time.perf_counter() - started, allowed, _claims(context, timing, claim_s))
    ran = time.perf_counter() - started
    if allowed is not None and ran > allowed:   # A loop without frame checks: the whole call, checked after it.
        _over_deadline(item, ran, allowed, _claims(context, timing, claim_s))
    created = guards.account(context, item, parameters, freed, [block for block in new if block not in owned])
    after = wrapped_op_snapshots.take(context, target, handles, before=snapshot, extra=item.get("facts"))
    guards.written_families(item, snapshot, after, written)
    for name in sorted(written):
        bad = guards.finite(context.scene.objects[name])
        if bad:
            refuse("%s left non-finite %s on %s" % (item["kind"], ", ".join(bad), name), "CHECK_FAILED", "NON_FINITE")
    moved = [handle for handle, shape in shapes.items() if _geometry(objects[handle]) != shape]
    if moved:   # keeps_geometry is a promise the program's checks rely on (derived_geometry): proven here.
        refuse("%s moved or reconnected the points of %s, which it declares it keeps"
               % (item["kind"], objects[moved[0]].name), "CHECK_FAILED", "GEOMETRY_CHANGED")
    changed = sorted(name for name, row in snapshot["objects"].items()
                     if name not in written and after["objects"].get(name, {}).get("digest") != row["digest"])
    if changed:
        refuse("%s changed %s, which it only reads" % (item["operator"], ", ".join(changed[:4])), "CHECK_FAILED",
               "READ_HANDLE_CHANGED")
    checks = [guards.status(item, row) for row in _declared(item, "checks", parameters, snapshot, after)]
    failed = [row for row in checks if row["status"] == "fail"]
    if failed:
        refuse("%s ran but its check %s failed: %s" % (item["kind"], failed[0]["check"], failed[0]["why"]),
               "CHECK_FAILED", "CHECK_FAILED", checks=failed)
    unknown = [row["check"] for row in checks if row["status"] == "unknown"]
    if unknown:   # program_job_state.applied fills in this operation's index.
        context.extras.setdefault("unverified_effects", []).append({
            "operation": None, "root": {"target": operation["target"]}, "reason": "unobservable_check",
            "affected": [{"kind": operation["kind"], "unobserved": unknown}]})
    families = wrapped_op_kinds.families(operation)
    if "pose" in families:   # Commit copies every bone's channels and settings (bone_state.transfer_pose).
        for handle, role in roles:
            if role == "write" and objects[handle].type == "ARMATURE":
                bones = [bone.name for bone in objects[handle].pose.bones]
                context.extras.setdefault("posed_bones", {})[handle] = bones
                context.extras.setdefault("posed_channels", {})[handle] = None
    receipt = _declared(item, "receipt", after) if item.get("receipt") else {}
    if len(json.dumps(receipt, default=str)) > MAX_RECEIPT_BYTES:
        receipt = {"truncated": True}
    # Last, after every callback-capable step (the second snapshot's evaluation, the checks, the receipt): what the
    # whole run freed and made, claimed and accounted under the same boundary.
    (new, made, freed), last_s = wrapped_op_cost.timed(guards.claim, context, token)
    # What the two later claims took, beside what admission charged for them (2 x the boundary's claim_s, and the last
    # claim's one walk: break-it r2 S2): the receipt's evidence that the price bounds the work.
    timing = dict(timing, claims_s=round(claimed_s + last_s, 4), claims_priced_s=round(2 * claim_s + walk_s, 4),
                  ran_s=round(ran, 4), call_s=time.perf_counter() - context.extras["wrapped_started"])
    # The model's honesty, read by the bench, never by refusing: the whole call against the prediction, the same
    # interval on both sides (the prediction prices the poll's residency too), unrounded (r7/r8 S3).
    exact = timing.pop("predicted_exact_s", None)
    timing["ran_ratio"] = (timing["call_s"] + live["residency"]) / exact if exact else None
    if allowed is not None and time.perf_counter() - started > allowed:   # Verification counts against the turn too.
        _over_deadline(item, time.perf_counter() - started, allowed, _claims(context, timing, claim_s))
    guards.document_created(item, made)
    created = guards.account(context, item, parameters, freed, [block for block in new if block not in owned])
    extra = {"wrapped": {"operator": item["operator"], "checks": checks, "receipt": receipt, "measured": measured,
                         "time": timing, "created": [obj.name for obj in created]}}
    writes = {handle: ["object"] + families for handle, role in roles
              if role == "write" and handle != operation["target"]}
    if writes:
        extra["writes"] = writes
    return _readback(target, operation, **extra)
