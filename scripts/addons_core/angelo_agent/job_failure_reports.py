# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A failed job's own errors, in its result: the agent reads why it failed, the person reads it in their language.

Contract: doc/angelo/long_jobs.rst, "Why a job failed". A job's fixed reason ("Angelo ended the bake without baking; see
its Info log") pointed at the Info log, which the agent never sees (``view_editor`` greys it out) and which also holds
whatever the person or another script reported meanwhile. Blender keeps each job run's own ERROR and WARNING reports
when it ends (``_angelo_jobs.job_reports``, ``WM_angelo_job_reports.hh``): ``take`` reads them once, as the runner
finishes a failed job (``Runner.finish``, for every job kind), into the receipt's ``reports``. ``for_agent`` gives the
model Blender's English text, labelled as what Blender reported during the job (a runner can fail after its Blender
job succeeded: a write, a deadline); ``for_person`` gives the person's chat card the first ERROR as they would have read
it (never a WARNING, which is not the cause). ``discard`` drops what an earlier run of the same type left, as a runner
starts, so only the job's own Blender runs supply its reports. A build without the reader, a job that ended before
Blender's job ran, or one that reported nothing adds nothing. Main thread only (the reader's own rule).

No path is rewritten here: Blender's reports name files and folders under the person's home (a render it could not
save, a baked map, a fluid cache, a missing plate), and hiding them from the model is the job of the one choke point
every line Angelo writes to a runtime passes, the path-free stack's ``model_paths.Outbound``, which labels each
absolute path (HOME, WORKSPACE, DRIVEn) so the model can still name it (its every-route proof,
test_native_job_failure_report_paths, lands with that stack, the release after 2.2.0). Until then a report reaches the model as
Blender wrote it, like every other path Angelo sends. The person's own ``shown`` stays as Blender wrote it, on their
own card (2.2.0 job reports review, M1).
"""

KEY = "reports"
LISTED, CHARS = 3, 300   # What a result carries at most: the errors first, each clipped.


def take(scene, job_type, reader=None):
    """``[{"type", "text", "shown"}]``: the run's own reports, errors first; [] when there are none to read.
    ``reader``: ``_angelo_jobs.job_reports`` (default), or a stand-in."""
    if reader is None:
        try:
            from _bpy import _angelo_jobs
            reader = _angelo_jobs.job_reports
        except (ImportError, AttributeError):   # A build without the reader: nothing to add.
            return []
    if scene is None or not job_type:
        return []
    try:
        found = reader(scene, job_type)
    except (TypeError, ValueError, RuntimeError, ReferenceError):   # An unknown job type, or a removed scene.
        return []
    reports = []
    for item in found or ():
        kind, text = item[0], item[1]
        shown = item[2] if len(item) > 2 and item[2] else text   # An older build gives (type, text) only.
        reports.append({"type": kind, "text": text[:CHARS], "shown": shown[:CHARS]})
    reports.sort(key=lambda report: report["type"] != "ERROR")   # Stable: each kind keeps its order.
    return reports[:LISTED]


def discard(scene, job_type, reader=None):
    """Drop the reports an earlier run of ``job_type`` left for ``scene`` (as a runner starts)."""
    take(scene, job_type, reader)


def attach(receipt, reports):
    """``receipt`` with the reports (a copy), or as it was when there are none."""
    return dict(receipt or {}, **{KEY: reports}) if reports else receipt


AGENT_LABEL = "Blender reported during the job"


def for_agent(receipt):
    """``["Blender reported during the job: ERROR: <English text>", …]`` for the model, or []."""
    return ["%s: %s: %s" % (AGENT_LABEL, report["type"], report["text"]) for report in (receipt or {}).get(KEY) or ()]


def for_person(receipt):
    """The first ERROR as the person reads it (their language where Blender translated it), or "": a WARNING is
    never shown as the cause."""
    return next((report["shown"] for report in (receipt or {}).get(KEY) or () if report["type"] == "ERROR"), "")
