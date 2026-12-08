# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The trial driver's grading steps around its closed checks (``eval_live_agent_session.py``).

The driver grades an edit by closed host checks and a question by an unchanged
scene. ``LiveGrading`` adds what the grading contract (``eval_grading``) needs,
in four steps per task:

* ``before``: the task's fixtures (``survey_fixtures``), the question's ground
  truth (``survey_truth``), the names of the scene's objects, and whether the
  task's checks already hold (a check that holds before the turn cannot show
  that the turn did anything);
* ``observe``, on every driver tick of a visual question: which images were
  already captured when the answer line was last stated
  (``eval_answers.Watch``; a constant-time no-op for every other task);
* ``after``: the question's answer check with its evidence (``eval_answers``),
  the edit's result checks (``survey_checks``), and the final
  ``host_check_passed``: None (ungraded) for an edit the task declares
  ungraded, a check that already held, or a question no check could read;
* ``complete``: transient fixtures are undone, the record gets its ``grade``
  and the trial report its running totals.

A preview task (``kind`` "preview") passes only through the preview step: its
checks must hold after a preview the turn staged was COMMITTED, by the person's
Accept (``record["accept"]``) or by the model's own ``angelo_accept_preview``,
which the default Auto approval applies unasked (performance.rst). Both end in an
``angelo_accept_preview`` call; ``record["preview_commits"]`` keeps each one's
outcome (``preview_commits``): who ran it (the person's Accept by its exact call
id) and the change families it wrote on the checked objects; ``record["live_changes"]``
names every other call in the turn that may have changed the scene (the product's
own rule). Only a call that completed with a ``committed`` result, no error, and
wrote each checked object in a family that carries its check (``CHECK_FAMILIES``),
in a turn with no other change, counts. An attempted accept that failed, a person's
Accept whose commit receipt failed, a live change before or after the commit, a
record without that evidence (graded before 2026-11-28) and the same end state
reached with no preview fail with the reason
(``preview_step_missing``), on every side alike.

A gate set's edits pass through untouched: their ``host_check_passed`` is the
driver's own, and only ``grade`` and ``evidence`` are added. Its questions are
read like the survey's from gate-set version 2 (``eval_gate``); a version-1
question keeps the driver's result and is reported as ungraded. A defect in
this module never aborts a trial: it is recorded as ``grading_error`` and the
task is left ungraded (or, for a task these steps do not grade, as the driver
graded it).
"""

import traceback

import eval_answers as answers
import eval_grading as grading
import eval_live_tasks as live

# Aliases a result check may name besides a task's own ``targets`` and created objects.
STATIC_ALIASES = {"$eval": live.EVAL_OBJECT, "$copy": live.COPY_OBJECT, "$rig": live.RIG_OBJECT,
                  "$sketch": live.SKETCH_OBJECT, "$cam": "Camera", "$key": "Light"}
VACUOUS = "the checks already held before the turn, so they cannot show that the turn did anything"
PREVIEW_NOT_STAGED = "no staged preview was left for the person to accept: the change was applied another way"
PREVIEW_NOT_ACCEPTED = "the person's accept of the staged preview did not commit"
PREVIEW_NOT_COMMITTED = "no accept of a staged preview committed the change the task checks"
PREVIEW_UNKNOWN = "the commit's change list was cut short, so whether it held the checked change is unknown"
PREVIEW_LIVE_CHANGE = "the turn also changed the scene outside a preview, so the checked state may not be the preview's"
PREVIEW_UNCHECKABLE = "the task names no check this grader can tie to a commit"
PREVIEW_UNRECORDED = "the record keeps no preview commit outcome, so a successful preview commit is not shown"
MODEL_ACCEPT = "angelo_accept_preview"   # The model's own accept and the person's Accept both run this call.
PERSON_REQUEST = "native_preview_accept"  # Controller.accept_native_preview's user row: it names its accept call.
# The change families (program_verification.modified_row "fields") that can carry each preview check kind; a check
# kind not listed cannot be tied to a commit and fails closed. A transform op records "object" (action_schemas), as
# most mutations do, so this alone only shows the commit wrote the object: ``live_changes`` (no other change in the
# whole turn, before or after) is what makes the checked state the preview's.
CHECK_FAMILIES = {"transform": frozenset({"object", "transforms"})}


EXECUTED = frozenset({"completed", "failed", "interrupted"})   # activity row states that ran


def person_accept_call(rows):
    """The call id of the person's latest Accept in ``rows``: the ``native_call_id`` its ``native_preview_accept``
    user row keeps (Controller's event pump), or None."""
    calls = [row.get("native_call_id") for row in rows if isinstance(row, dict) and row.get("role") == "user"
             and row.get("request_kind") == PERSON_REQUEST and isinstance(row.get("native_call_id"), str)]
    return calls[-1] if calls else None


def person_accept_settled(rows):
    """Whether the person's Accept in ``rows`` has its ``angelo_accept_preview`` activity row in a final state (one of
    ``EXECUTED``). The chat goes idle and the commit's receipt completes a pump before that row's status and result
    are written, so evidence read at idle kept ``running``/``ready_to_commit`` and failed a commit that succeeded
    (eval_live_agent_dryrun and program_stress, every preview_accept trial on the b6edc4dae33 Mac 1 run; the saved
    session shows the same row ``completed``/``committed``). True when nothing names an Accept: nothing to wait for."""
    call = person_accept_call(rows)
    if call is None:
        return True
    return any(isinstance(row, dict) and row.get("role") == "activity" and row.get("tool") == MODEL_ACCEPT
               and row.get("call_id") == call and row.get("status") in EXECUTED for row in rows)


ACCEPT_ROW_MISSING = "the Accept's own activity row never became final within the deadline"


def accept_step(accept, idle, rows, now, started, receipt, deadline):
    """One poll of the person's Accept (the live driver's ``on_accepting``): ``"wait"``, ``"grade"``, ``"stop"`` (the
    turn is still active at the deadline: stop it) or ``"late_row"`` (idle, the commit timed, its own row not seen
    final by the deadline, even if it is final at this later poll: grade with ``ACCEPT_ROW_MISSING``, never stopping a
    turn that ended; the review of bcf643173f3: rows carry no publication time, so the evidence deadline is the
    poll's). ``accept`` is the record's ``"accept"`` dict: at the first idle poll it gets ``accept_to_commit_ms`` (from
    ``started``; never moved by a later poll) and ``receipt()``. ``rows``: the turn's chat rows; only the person's own
    Accept call settles it."""
    if not idle:
        return "stop" if now > deadline else "wait"
    if "accept_to_commit_ms" not in accept:   # Timed at idle, as always: the row's write after it is not the commit.
        accept.update(accept_to_commit_ms=round((now - started) * 1000, 3), receipt=receipt())
        if now > deadline:   # First seen idle only after the deadline: not a commit in time, whatever its row says.
            accept["timed_out"] = True
            return "grade"
    if now > deadline:   # Its own row seen final only after the deadline (published late): never a timely commit.
        accept["row_missing"] = True
        return "late_row"
    return "grade" if person_accept_settled(rows) else "wait"


def live_changes(rows):
    """The tool names of the rows in ``rows`` that may have changed the scene outside a committed preview, by the
    product's own split between failure and success (controller.decline_tool, request_recovery):

    * a failed or interrupted call (a declined one, a failed accept included) counts only when its result says the
      scene may have changed anyway (``request_recovery.may_have_changed``: ``partial_changes_possible`` once a
      mutation started);
    * a completed call of one of Angelo's own scene tools (every Angelo tool spec minus ``READ_ONLY_TOOLS`` and
      ``FILE_TOOLS``) counts unless its result says ``scene_changed`` is False: a typed edit says nothing, so it
      counts, and a worker's parts reach this scene only through its (not read-only) merge call;
    * any other completed row (a read-only tool, a workspace file, a provider's own ``web_search``, an accept's
      commit) counts only when its result says it may have changed the scene (``angelo_view`` reports a change add-on
      Python made during the view).
    """
    from angelo_agent.request_recovery import may_have_changed
    from angelo_agent import tool_specs
    specs = list(tool_specs.TOOL_MAP.values()) + list(tool_specs.JOB_TOOLS) + list(tool_specs.WORKER_TOOLS) \
        + list(tool_specs.PART_TOOLS)   # every Angelo tool spec, as READ_ONLY_TOOLS reads them
    scene_tools = (tool_specs.KNOWN_TOOLS | {spec["name"] for spec in specs}) - tool_specs.READ_ONLY_TOOLS \
        - tool_specs.FILE_TOOLS - {MODEL_ACCEPT}
    found = []
    for row in rows:
        if not isinstance(row, dict) or row.get("role") != "activity" or row.get("status") not in EXECUTED:
            continue
        result = row.get("result") if isinstance(row.get("result"), dict) else {}
        if row.get("tool") == MODEL_ACCEPT:   # a commit is the preview step; a failed one counts when it may have left
            changed = row.get("status") != "completed" and may_have_changed(result)   # changes (rollback_error, ...)
        elif result.get("status") == "preview" and result.get("scene_changed") is False:
            changed = False   # a staged preview writes only its private copies
        else:
            changed = may_have_changed(result) or (row.get("status") == "completed" and row.get("tool") in scene_tools
                                                   and result.get("scene_changed") is not False)
        if changed:
            found.append(str(row.get("tool")))
    return found


def preview_evidence(rows, task, accept=None):
    """What a preview task's record keeps from its turn's rows (the driver writes exactly this): every accept's
    outcome, the tools that changed the scene outside a preview, and the person's Accept's own call id."""
    evidence = {"preview_commits": preview_commits(rows, checked_objects(task)), "live_changes": live_changes(rows)}
    if isinstance(accept, dict):
        evidence["accept"] = dict(accept, call_id=person_accept_call(rows))
    return evidence


def preview_commits(rows, checked):
    """Content-free outcome of every ``angelo_accept_preview`` call in ``rows`` (a turn's chat rows, the person's
    Accept continuation included). Each keeps who ran it (the person's Accept: the call its user row names in
    ``native_call_id``), the row's and result's status, whether it carried an error, the change families
    its commit wrote on each of the ``checked`` objects (only those names), and whether that list was cut short
    (a later or earlier change in the turn is ``live_changes``')."""
    wanted, person, out = set(checked), person_accept_call(rows), []
    rows = [row for row in rows if isinstance(row, dict)]
    for row in rows:
        if row.get("role") != "activity" or row.get("tool") != MODEL_ACCEPT:
            continue
        result = row.get("result") if isinstance(row.get("result"), dict) else {}
        changes = result.get("changes") if isinstance(result.get("changes"), dict) else {}
        families = {}
        for item in changes.get("modified") or ():
            if isinstance(item, dict) and item.get("name") in wanted:
                families.setdefault(item["name"], set()).update(str(f) for f in item.get("fields") or ())
        for item in changes.get("added") or ():
            if isinstance(item, dict) and item.get("name") in wanted:
                families.setdefault(item["name"], set()).update(("object", "transforms"))   # made by this commit
        out.append({"by": "person" if person is not None and row.get("call_id") == person else "model",
                    "status": row.get("status"), "result": result.get("status"),
                    "error": bool(result.get("error") or result.get("error_code")),
                    "checked": {name: sorted(value) for name, value in sorted(families.items())},
                    "truncated": bool(changes.get("truncated"))})
    return out


def checked_objects(task):
    """The object names a preview task's checks read (``$eval`` and the other static aliases resolved)."""
    return sorted({STATIC_ALIASES.get(check["target"], check["target"]) for check in task.get("checks") or ()
                   if isinstance(check, dict) and isinstance(check.get("target"), str)})


def _commit_problem(task, commit):
    """Why ``commit`` is not the checked change (None when it is): each check's object written in a family that
    carries that check's kind, and nothing changed the scene after it."""
    if not isinstance(commit, dict) or commit.get("status") != "completed" or commit.get("result") != "committed" \
            or commit.get("error"):
        return PREVIEW_NOT_COMMITTED
    checked = commit.get("checked") if isinstance(commit.get("checked"), dict) else {}
    for check in task.get("checks") or ():
        name = STATIC_ALIASES.get(check.get("target"), check.get("target")) if isinstance(check, dict) else None
        families = CHECK_FAMILIES.get(check.get("kind")) if isinstance(check, dict) else None
        if not isinstance(name, str) or families is None:
            return PREVIEW_UNCHECKABLE
        if name not in checked:
            return PREVIEW_UNKNOWN if commit.get("truncated") else PREVIEW_NOT_COMMITTED
        if not families & set(checked[name]):
            return PREVIEW_NOT_COMMITTED
    return None


def preview_step_missing(task, record):
    """Why a preview task's result did not come through a successful commit of the checked change, or None (it did,
    or the task isn't a preview task). Reads only the record (``record["accept"]``, ``record["preview_commits"]``), so
    a saved run is graded again the same way."""
    if task.get("kind") != "preview":
        return None
    if not task.get("checks"):
        return PREVIEW_UNCHECKABLE   # fail closed: nothing ties a commit to the task
    accept = record.get("accept")
    commits = record.get("preview_commits")
    if isinstance(accept, dict):
        # The person's Accept: admitted, committed in time, and its commit receipt completed (a timing field alone
        # is not a commit: the 2026-11-28 audit found one beside a "failed" receipt).
        receipt = accept.get("receipt") if isinstance(accept.get("receipt"), dict) else {}
        if not accept.get("accepted") or accept.get("timed_out") or "accept_to_commit_ms" not in accept \
                or receipt.get("status") != "completed":
            return PREVIEW_NOT_ACCEPTED
        if accept.get("row_missing"):   # A completed receipt, but no final row of its own to show what it wrote.
            return ACCEPT_ROW_MISSING
    if not isinstance(commits, list):
        tools = (record.get("activity") or {}).get("tools") if isinstance(record.get("activity"), dict) else None
        return PREVIEW_UNRECORDED if isinstance(accept, dict) or isinstance(tools, dict) and tools.get(MODEL_ACCEPT) \
            else PREVIEW_NOT_STAGED
    if not commits and not isinstance(accept, dict):
        return PREVIEW_NOT_STAGED
    if not isinstance(record.get("live_changes"), list):
        return PREVIEW_UNRECORDED
    if record["live_changes"]:   # anything else that changed the scene in the turn, before or after the commit
        return PREVIEW_LIVE_CHANGE
    # With the person's Accept, only its own call counts; without one, the model's own accept of what it staged.
    own = [commit for commit in commits if isinstance(commit, dict)
           and commit.get("by") == ("person" if isinstance(accept, dict) else "model")]
    problems = [_commit_problem(task, commit) for commit in own]
    if None in problems:
        return None
    return next((problem for problem in problems if problem != PREVIEW_NOT_COMMITTED), PREVIEW_NOT_COMMITTED)


UNPAIRED = "its other variant was not graded, so a constant answer is not ruled out"


class LiveGrading:
    def __init__(self, task_set, tasks, report, bind_checks, grading_targets):
        """``bind_checks`` and ``grading_targets`` are the driver's own helpers, so both grade alike."""
        self.report, self.bind_checks, self.grading_targets = report, bind_checks, grading_targets
        # Only the survey's edits are probed before the turn; other sets keep their recorded grading.
        self.probe_edits = task_set.startswith("survey")
        self.kinds = {alias: kind for task in tasks for alias, kind in (task.get("creates") or {}).items()}
        self.created, self.pairs, self.turn = {}, {}, {}
        report["grading"] = grading.stamp(task_set, tasks)

    # ------------------------------------------------------------ targets

    def resolver(self, scene, task):
        """``resolve(alias)`` for result checks: the scene, this turn's new objects, named or created objects."""
        names = dict(STATIC_ALIASES, **(task.get("targets") or {}))
        new = [obj for obj in scene.objects if obj.name not in self.turn.get("names", ())]

        def resolve(alias):
            if alias == "$scene":
                return scene
            if alias == "$new":
                return new
            if alias in names:
                return scene.objects.get(names[alias])
            # An object the agent only now made still answers to the alias of its kind.
            return self.tracked(scene, alias) or [obj for obj in new if obj.type == self.kinds.get(alias)]
        return resolve

    def tracked(self, scene, alias):
        """The objects an earlier task created for ``alias``: by identity, so a rename keeps them, else by name."""
        identities = {identity for identity, _ in self.created.get(alias, ()) if identity is not None}
        found = [obj for obj in scene.objects if getattr(obj, "session_uid", None) in identities]
        return found or [obj for obj in (scene.objects.get(name) for _, name in self.created.get(alias, ()))
                         if obj is not None]

    def closed_success(self, scene, task):
        """Whether the task's closed checks hold now, resolved as the driver's own grading resolves them."""
        from angelo_agent.scene_validation import VerificationContext, verify
        if task.get("targets"):
            objects = {alias: scene.objects.get(name) for alias, name in live.task_targets(task).items()}
            if not all(objects.values()):
                return False
            context = VerificationContext(objects, list(scene.objects))
            checks = self.bind_checks(task["checks"], objects)
        else:
            obj = scene.objects.get(live.EVAL_OBJECT)
            if obj is None:
                return False
            context = VerificationContext(self.grading_targets(scene, obj), list(scene.objects))
            checks = self.bind_checks(task["checks"], obj)
        return bool(verify(context, checks)["success"])

    def edit_holds(self, bpy, scene, task):
        """Whether every check of an edit holds now (motion checks are not stepped before a turn)."""
        import survey_checks
        held = True
        if task.get("checks"):
            held = self.closed_success(scene, task)
        if held and task.get("result_checks"):
            if any(check["kind"] in survey_checks.MOTION_KINDS for check in task["result_checks"]):
                return False
            held = survey_checks.evaluate(bpy, scene, task["result_checks"], self.resolver(scene, task))["success"]
        return held

    # ------------------------------------------------------------ the three steps

    def before(self, bpy, scene, task, record):
        """Fixtures, ground truth and the before-probe of one task; never raises."""
        self.turn = {"restore": []}
        try:
            self.turn["names"] = {obj.name for obj in scene.objects}
            self._before(bpy, scene, task, record)
        except Exception as error:
            self.turn["problem"] = "%s: %s" % (type(error).__name__, str(error)[:300])
            record["grading_error"] = traceback.format_exc()[-2000:]

    def _before(self, bpy, scene, task, record):
        if task.get("fixtures"):
            import survey_fixtures
            for fixture in task["fixtures"]:
                try:
                    steps, restore = survey_fixtures.apply(bpy, scene, fixture)
                except survey_fixtures.FixtureError as error:
                    self.turn["problem"] = "the harness could not make this task's starting state: %s" % error
                    return
                record.setdefault("harness_fixture", []).extend(steps)
                if restore is not None:
                    self.turn["restore"].append(restore)
            self.turn["names"] = {obj.name for obj in scene.objects}
        if task.get("answer"):
            import survey_truth
            self.turn["truth"] = survey_truth.truth(bpy, scene, task["answer"]["truth"])
            if task["answer"].get("evidence"):
                self.turn["watch"] = answers.Watch(answers.FORMS[task["answer"]["form"]][0])
        elif self.probe_edits and task["kind"] == "edit" and (task.get("checks") or task.get("result_checks")):
            self.turn["held_before"] = self.edit_holds(bpy, scene, task)

    def observe(self, messages, first):
        """One driver tick while the turn runs (its rows start at ``first``); only a visual question is watched.

        Never raises: a watch that fails is dropped, and the answer is then timed by row order.
        """
        watch = self.turn.get("watch")
        if watch is not None:
            try:
                watch.observe(messages[first:])
            except Exception as error:
                # Without the samples the answer cannot be timed: the question is left ungraded, with the reason.
                del self.turn["watch"]
                self.turn["problem"] = "the evidence watch failed (%s: %s)" % (type(error).__name__, str(error)[:200])

    def after(self, bpy, scene, task, record, passed, rows):
        """The task's final ``host_check_passed`` (True, False or None for ungraded); never raises."""
        try:
            record["evidence"] = answers.visual_evidence(rows)
            return self._after(bpy, scene, task, record, passed, rows)
        except Exception:
            record["grading_error"] = traceback.format_exc()[-2000:]
            extended = task.get("answer") or task.get("result_checks") or self.turn.get("held_before")
            return None if extended else passed

    def _after(self, bpy, scene, task, record, passed, rows):
        new = [obj for obj in scene.objects if obj.name not in self.turn.get("names", ())]
        for alias, kind in (task.get("creates") or {}).items():
            made = sorted((obj for obj in new if obj.type == kind), key=lambda obj: obj.name)
            if made:
                self.created[alias] = [(getattr(obj, "session_uid", None), obj.name) for obj in made]
        if task["kind"] == "read_only":
            return self._question(task, record, passed, rows)
        if self.turn.get("problem") and (self.probe_edits or task.get("fixtures") or task.get("result_checks")):
            # Only an edit these steps grade: a frozen set's edit keeps the driver's own result.
            record["host_check"] = {"ungraded": True, "reason": self.turn["problem"]}
            return None
        if task.get("result_checks"):
            import survey_checks
            result = survey_checks.evaluate(bpy, scene, task["result_checks"], self.resolver(scene, task))
            if task.get("checks"):   # Both families: the driver's closed result stays beside the result checks.
                result["closed_checks"] = record.get("host_check")
                result["success"] = bool(result["success"] and passed)
            record["host_check"], passed = result, result["success"]
        elif not task.get("checks") and grading.ungraded_reason(task):
            record["host_check"] = {"ungraded": True, "reason": grading.ungraded_reason(task)}
            return None
        if passed and self.turn.get("held_before"):
            record["host_check"]["vacuous"] = VACUOUS
            return None
        missing = preview_step_missing(task, record)
        if passed and missing:
            record["host_check"] = dict(record.get("host_check") or {}, preview_step=missing)
            return False
        return passed

    def _question(self, task, record, passed, rows):
        host_check = record["host_check"]   # The driver's: scene_unchanged, and reply_missing for the older check.
        spec = task.get("answer")
        if spec is None:
            if task.get("reply_includes"):
                host_check["answer"] = answers.includes_outcome(task["reply_includes"], rows)
                return passed
            legacy = grading.legacy_question(task)
            host_check["answer"] = {"outcome": "unchecked",
                                    "reason": grading.LEGACY_REASON if legacy else "the task has no answer check"}
            return passed if legacy or not passed else None
        truth = self.turn.get("truth") or {}
        problem = self.turn.get("problem") or truth.get("ungraded") or ("" if "accept" in truth else "no ground truth")
        if problem:
            host_check["answer"] = {"outcome": "ungraded", "reason": problem, "truth": truth.get("detail")}
            return None if passed else False
        watch = self.turn.get("watch")
        if watch is not None and watch.samples:
            watch.observe(rows)   # The rows as graded are the last sample.
        # A visual answer needs the receipt's proof that its picture reached the model (eval_answers.image_delivery).
        delivery = (record.get("receipt") or {}).get("path")
        result = dict(answers.grade(spec, truth["accept"], rows, watch, delivery=delivery), truth=truth.get("detail"))
        host_check["answer"] = result
        # Delivery the receipt cannot prove (a runtime without a model-input report): ungraded, never passed. A
        # picture a reporting runtime never sent is "unsupported", a failure, like none delivered.
        if result["outcome"] == "unverified":
            result["reason"] = "the receipt does not prove that the picture reached the model"
            passed = None if passed else False
        else:
            passed = bool(passed) and result["outcome"] == "right"
        if spec.get("pair"):
            passed = self._pair(spec["pair"], record, result, passed)
        return passed

    def _pair(self, group, record, result, passed):
        """A yes/no question passes only together with its other variant.

        One yes or no alone is right half the time, so the first variant's pass
        is held back as ungraded (``UNPAIRED``) until the other one has been
        graded: a variant that was skipped, never ran or had no ground truth
        leaves it there. Both answered alike is a constant answer: neither
        passes.
        """
        if group not in self.pairs:
            self.pairs[group] = (record, result, passed)
            if passed:
                result.update(outcome="ungraded", reason=UNPAIRED, held="right")
                return None
            return passed
        first_record, first, first_passed = self.pairs.pop(group)
        if first_passed:
            del first["reason"], first["held"]
            first["outcome"] = "right"
        if answers.constant_pair(first, result):
            first["outcome"] = result["outcome"] = "constant"
            first_record.update(host_check_passed=False, grade="failed")
            return False
        if first_passed:   # Graded beside its other variant and answered differently: the held pass stands.
            first_record.update(host_check_passed=True, grade="passed")
        return passed

    def complete(self, bpy, scene, task, record):
        """Undo transient fixtures, stamp the record's grade and the trial's totals; never raises."""
        for restore in reversed(self.turn.get("restore", ())):
            try:
                restore()
            except Exception as error:
                record.setdefault("harness_fixture_errors", []).append(str(error)[:300])
        self.turn = {}
        try:
            record["grade"] = grading.state(record, task)
            self.report["grading"]["totals"] = grading.totals(self.report["tasks"],
                                                              planned=self.report["grading"]["tasks"])
            self.report["grading"]["answers"] = answers.lenient_counts(self.report["tasks"])
        except Exception:
            record["grading_error"] = traceback.format_exc()[-2000:]
