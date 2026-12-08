# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""May Bake Maps' admission evaluate the file's scenes now? Not while a Blender job's thread syncs them.

A render, a bake, a Geometry Nodes or cache bake, an import, a scene thumbnail... evaluates the document's scenes (or
writes data their evaluation reads) on its own thread; admission's own evaluations (the view layer's checks, the
cage's reach, ``ViewLayer.angelo_render_materials``) would race it. ``check_writers`` refuses then, WRITER_BUSY, naming
the jobs (``details["busy_jobs"]``: the card and a queued job's failure name them translated), and the card's Bake stays
ready for the same choices (2.2.0 reviews r22 to r25).

* The jobs come from ``_angelo_jobs.running_scene_jobs``, Angelo's native classification of every job type
  (``bpy_angelo_jobs_work.cc``). A preview job (``RENDER_PREVIEW``) counts only while
  ``_angelo_jobs.document_previews`` says one uses a document depsgraph on its thread (a scene's thumbnail); material,
  world and object previews render copies in a Main of their own and run whenever a material changes, so they never
  refuse.
* Fail closed where the build cannot tell: without the classification nothing else sees every such job (the public
  ``bpy.app.is_job_running`` knows five types, Angelo's progress lookup nine), so admission refuses UNSUPPORTED; without
  ``document_previews`` any running preview counts, named as a preview of any kind.
* A status query that fails refuses WRITER_BUSY (a job may be running), with its own sentence.
"""

from .job_spec import JobRequestError
from .ui_text import n_

PREVIEW = "RENDER_PREVIEW"
# A preview job on a build that cannot tell a scene thumbnail from a material preview (no document_previews): named
# as a preview of any kind, never as a scene's.
ANY_PREVIEW = "PREVIEW"

# Each job type as the person reads it, by kind (the classification's names).
RENDERING, PREVIEWING = n_("Rendering"), n_("Scene or pose preview")
BAKING, IMPORTING, EXPORTING = n_("Baking"), n_("Importing"), n_("Exporting")
OTHER_JOB = n_("Another Angelo job")   # Tracking, a remesh, a trace, UV packing, or a type Blender adds later.
LABELS = {"RENDER": RENDERING, "RENDER_PREVIEW": PREVIEWING, ANY_PREVIEW: n_("Preview"),
          **dict.fromkeys(("OBJECT_BAKE", "OBJECT_BAKE_TEXTURE", "LIGHT_BAKE", "POINTCACHE", "BAKE_GEOMETRY_NODES",
                           "OBJECT_SIM_FLUID", "OBJECT_SIM_OCEAN", "DPAINT_BAKE", "LINEART",
                           "CALCULATE_SIMULATION_NODES"), BAKING),
          **dict.fromkeys(("ALEMBIC_IMPORT", "USD_IMPORT"), IMPORTING),
          **dict.fromkeys(("ALEMBIC_EXPORT", "USD_EXPORT", "SOUND_MIXDOWN"), EXPORTING)}
BUSY = n_("Another job is running in this file: {jobs}. Start the texture set once it ends.")
UNKNOWN = n_("Could not tell whether a render or bake is running in this file. Try starting the texture set again.")
UNSUPPORTED = n_("This Angelo build cannot tell whether a render or bake is running, so Bake Maps cannot start.")


def label(kind):
    """The English label of one job type's kind (``LABELS``, else ``OTHER_JOB``); translate it where shown."""
    return LABELS.get(kind, OTHER_JOB)


def labels(kinds):
    """The labels of ``kinds``, each once, in their order."""
    found = []
    for kind in kinds:
        if label(kind) not in found:
            found.append(label(kind))
    return found


def _native():
    """``_bpy._angelo_jobs`` when it classifies every job type, else None (the build cannot tell)."""
    try:
        from _bpy import _angelo_jobs
    except ImportError:
        return None
    return _angelo_jobs if callable(getattr(_angelo_jobs, "running_scene_jobs", None)) else None


def writers():
    """The job types (the classification's names, in its order, each once) whose threads evaluate the document's
    scenes now; ``()`` when none. Raises JobRequestError UNSUPPORTED on a build that cannot tell; any other error
    propagates (the caller refuses WRITER_BUSY)."""
    native = _native()
    if native is None:
        raise JobRequestError(UNSUPPORTED, code="UNSUPPORTED")
    document_previews = getattr(native, "document_previews", None)
    found = []
    for kind in tuple(native.running_scene_jobs()):
        if kind == PREVIEW and callable(document_previews) and document_previews() is not True:
            continue
        if kind == PREVIEW and not callable(document_previews):
            kind = ANY_PREVIEW   # It may be a scene thumbnail: it counts (fail closed), named as any preview.
        if kind not in found:
            found.append(kind)
    return tuple(found)


def check_writers():
    """Refuse (WRITER_BUSY, to start again once it ends, naming the jobs) while a Blender job evaluates the
    document's scenes on its own thread; unsure refuses too (fail closed), with its own sentence."""
    try:
        busy = writers()
    except JobRequestError:
        raise
    except Exception:   # noqa: BLE001  Fail closed: a job may be running.
        raise JobRequestError(UNKNOWN, code="WRITER_BUSY") from None
    if busy:   # The agent reads the job types too; the card names their kinds in its language (bake_maps_text).
        named = ", ".join("%s (%s)" % (label(kind), kind) for kind in busy)
        raise JobRequestError(BUSY.format(jobs=named).rstrip("."), code="WRITER_BUSY",
                              details={"busy_jobs": list(busy)})


def busy_jobs(error_or_receipt):
    """The job types a WRITER_BUSY refusal named: from the error (``details``) or a failed job's receipt
    (``refusal_details``, ``job_manager``); ``()`` for anything else."""
    if isinstance(error_or_receipt, dict):
        details = error_or_receipt.get("refusal_details")
    else:
        details = getattr(error_or_receipt, "details", None)
    jobs = details.get("busy_jobs") if isinstance(details, dict) else None
    return tuple(kind for kind in jobs if isinstance(kind, str)) if isinstance(jobs, list) else ()


def shown(jobs):
    """The busy sentence in the interface language, the jobs' kinds each once."""
    from .ui_text import iface_, list_join
    return iface_(BUSY, jobs=list_join(iface_(text) for text in labels(jobs)))
