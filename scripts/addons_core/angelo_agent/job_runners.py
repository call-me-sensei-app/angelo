# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender's own jobs behind the job contract: the runner base, renders and background exports.

The bake runners are in ``job_bakes``. Each runner starts one window-manager job with Blender's operator (INVOKE, or the
exporter's background-job option), reads its progress and stops it through ``_bpy._angelo_jobs`` (Python has neither),
and on the job's end restores the settings it applied for the job (``job_settings``) and publishes or discards its
output (``job_outputs``).

Admission (``admit``, run by the constructor before approval and again at start,
since a queued job's scene can change meanwhile) refuses what Blender would refuse
or ask about later, and applies every documented bound (``job_spec``) to the values
the job will really use, the scene's inherited ones included: no camera, an
engine without samples, too many frames, pixels or samples, an object without UVs
or a bake image, a disk cache in an unsaved file, a simulation that bakes to disk
(Blender asks before replacing its files), a render whose files the job could
not name in advance. ``start`` attempts cleanup after a failed native start;
unclassified failures do not prove restoration. The output's folders are verified at start, on every poll and before
publishing (``job_outputs.Staging``); a link or moved folder stops the job and
publishes nothing. All of this runs on the main thread from the job timer or an
approved call, never inside a staged program.

Reasons and notes are English (the model reads them); fixed ones are marked with
``n_`` so the chat card can translate them where it shows them.
"""

import bpy
from . import job_dispatch, job_manager, job_outputs, job_recovery, live_target, owned_paths
from . import job_failure_reports as failure_reports, job_render_outputs as render_outputs
from . import job_render_child, job_render_video, render_extensions, render_reach
from .job_manager import NOT_PUBLISHED, JobStartError
from .job_render_keep import KeepFrames
from .job_render_samples import SAMPLES  # The scene's sample count per engine; view_render reads it here.
from .job_settings import DisplayNone, Overrides, scene_value
from .job_spec import (FORMATS, PREVIEW, VIDEO_FORMATS, JobRequestError, check_frames, check_resolution,
                       check_samples, check_work)
from .ui_text import n_

NOTHING_WRITTEN = n_("Nothing was written.")
CANCELLED_NOTHING = n_("Cancelled; nothing was written.")
CHANGED = n_("The scene's views or File Output nodes changed since this render was approved, so it would write other "
             "files; start it again")
SETTINGS_CHANGED = n_("The scene's frame step or output format changed since this render was approved, so it would "
                      "write other frames or files; start it again")
STRIPS_CHANGED = n_("The scenes the Sequencer renders changed since this render was approved; start it again")
UNEXPECTED = n_("The render wrote a file its approval did not list; nothing was published")
SILENT = n_("Some File Output items wrote no file: Angelo writes one only when its input is an image.")


def native():
    try:
        from _bpy import _angelo_jobs
    except ImportError:
        raise JobStartError("This build of Angelo cannot run background jobs; update the application", code="UNSUPPORTED") from None
    return _angelo_jobs


class Runner:
    job_type = ""
    skip_requested = False   # Its output's name was taken at admission: it writes under the next free one (job_host).
    beside = ()              # Names its exporter writes beside the output, published with it (taken: the set moves).
    window = live_target.WindowAttribute()   # Live at each tick, or None once freed (a load, a closed window).
    scene = live_target.SceneAttribute()     # Live at each tick, or None once deleted.
    layer = live_target.ViewLayerAttribute()

    def __init__(self, window, request, workspace):
        self.window, self.scene, self.layer = window, window.scene, getattr(window, "view_layer", None)
        self.scene_uid = self.scene.session_uid
        # The manager names the job (JobManager.submit) after admission and before start.
        self.identity, self.request, self.workspace = None, request, workspace
        self.output = job_outputs.admit_output(workspace, request["output"]) if request.get("output") else None
        self.output_name = request.get("output")  # Workspace-relative, as the agent and the card name it.
        self.staging = self.overrides = self.published = None
        self.moved = None  # The OutputMoved a poll found: the job was stopped and publishes nothing.

    publishes = "folder"  # How its output is published: job_output_names.fallback_name ("folder", "file", "file_set").

    @property
    def locks_interface(self):
        return False

    def admit(self):
        """Refuse (JobRequestError) what this job could not do now, on the values it would really use."""

    def describe(self):
        """Admission facts for the approval and the record (no absolute paths)."""
        return {}

    def start(self):
        """Start Blender's job; attempt cleanup on failure without claiming unproved recovery."""
        self.startup_effects_possible = False  # Only this admission phase can prove no startup effects.
        native()
        if self.window is None or self.scene is None or self.window.scene != self.scene:
            raise JobStartError("The job's scene is no longer shown in its window", code="STALE_CONTEXT")
        self.admit()  # Again: a queued job's scene may have changed since its approval.
        failure_reports.discard(self.scene, self.job_type)   # An earlier run's reports: never this job's cause.
        render_extensions.recheck(self)  # The add-on or script Python it would run, too.
        self.start_facts = self.describe()   # Still admission. A launch callback can change what this reads.
        self.startup_effects_possible = True  # Never reset by cleanup: callbacks may have other effects.
        try:
            self.overrides = Overrides(self.scene, self.identity)
            if self.output is not None:
                self.staging = job_outputs.Staging(self.workspace.root, self.output, self.identity,
                                                   self.skip_requested, self.publishes == "file_set",
                                                   self._announce).create()
            if self.staging is not None:
                self.staging.verify()  # Blender writes by path: the path must reach the folders held.
            self._start()
        except Exception:
            self._undo_start()
            raise

    def _start(self):
        raise NotImplementedError

    def _announce(self, relative):
        """Where a publication that takes more than one link goes, saved on the job's record before it starts (None
        when it is taken back), so a crash during it is said (``job_ui._reconcile``)."""
        from .job_manager import shared
        jobs = shared()
        record = jobs.store.get(self.identity) if jobs is not None and self.identity else None
        if record is not None:
            record["detail"].pop("publishing", None) if relative is None else record["detail"].__setitem__(
                "publishing", relative)
            jobs.store.save()

    def _undo_start(self):
        try:
            self.startup_unrestored = self.overrides.restore() if self.overrides is not None else []
        finally:
            self.abandon()

    def _check_output_path(self):
        """Stop the job at once if its output's folders stopped being the verified ones."""
        if self.staging is None or self.moved is not None:
            return
        try:
            self.staging.verify()
        except job_outputs.OutputMoved as error:
            self.moved = error
            try:
                self.stop()
            except Exception:
                pass  # Blender's job may have just ended; finish still publishes nothing.

    def poll(self):
        self._check_output_path()
        progress = native().progress(self.scene, self.job_type)
        return None if progress is None else {"progress": progress}

    def stop(self):
        native().stop(self.scene, self.job_type)

    def finish(self, stopped):
        """Restore the job's settings, then publish or discard: ``(status, reason, receipt)``."""
        unrestored = self.unrestored = (self.overrides.restore() if self.overrides is not None   # Early: EncodePhase.
                      else list(getattr(self, "restored_early", None) or []))
        if self.moved is not None:
            status, reason, receipt = self._moved(job_outputs.MOVED)
        else:
            try:
                status, reason, receipt = self._finish(stopped)
            except job_outputs.OutputMoved as error:  # Found again just before publishing.
                status, reason, receipt = self._moved(str(error))
        if unrestored:  # Never silent: the person hears which of their settings Blender did not take back.
            receipt = dict(receipt, unrestored=unrestored[:8])
        if status == "failed":   # Why, in Blender's words: the job's own reports (job_failure_reports).
            receipt = failure_reports.attach(receipt, failure_reports.take(self.scene, self.job_type))
        return status, reason, receipt

    def abandon(self):
        if self.staging is not None:
            self.staging.discard()

    def _invoke(self, operator, override=None, **properties):
        try:
            roots = [self.staging.path] if self.staging is not None else []   # Only its staging is Angelo's own.
            with owned_paths.angelo_writes(*roots), bpy.context.temp_override(window=self.window), \
                    bpy.context.temp_override(**(override or {})):
                result = operator('INVOKE_DEFAULT', **properties)
        except RuntimeError as error:  # Blender's own refusal: its error report says what to change.
            reason = " ".join(str(error).split()).removeprefix("Error: ")
            raise JobStartError("Angelo refused to start the job: %s" % reason[:300]) from None
        if not {'RUNNING_MODAL', 'FINISHED'} & set(result):
            raise JobStartError("Angelo did not start the job; see the Info log for its reason")

    def _published(self, receipt):
        """Release the staging folder after a publication, and name the output when it took the next free name."""
        self.published = self.staging.published
        if self.published != self.output:  # The name (or one of the set's) was taken: never overwritten.
            receipt["output"] = self.staging.relative_output()
        receipt["files"] = self.staging.linked
        self.staging.close()
        return receipt

    def _publish_file(self, name, receipt=None):
        self.staging.publish_file(name)
        return self._published(dict(receipt or {}))

    def _publish_folder(self, receipt):
        self.staging.publish_folder()
        return self._published(dict(receipt))

    def _discard(self, status, reason, note):
        self.abandon()
        return status, reason, {"note": note}

    def _moved(self, reason):
        """Its output's folders stopped being the verified ones: nothing is published (an animation keeps its
        finished frames, ``RenderRunner._moved``). Every name taken is no reason to lose what it wrote: its staging
        folder is kept, named (``job_manager.kept_outputs``)."""
        left = getattr(self.staging, "left_published", None)   # Moved files that stay published: never discarded.
        if (reason == job_outputs.TAKEN or left) and (kept := job_manager.kept_outputs(self.staging)) is not None:
            self.published = self.staging.path
            return "failed", reason, job_manager.unpublished_receipt(self.staging, kept)
        if left:
            self.abandon()
            return "failed", reason, job_manager.unpublished_receipt(self.staging, None)
        return self._discard("failed", reason, NOT_PUBLISHED)


class RenderRunner(job_render_child.ChildPhase, job_render_video.EncodePhase, KeepFrames, Runner):
    """A still or an animation on Blender's render job.

    With an output folder of its own the job plans every file the render writes
    (``job_render_scene.Plan``): one per view, and one per compositor File
    Output item, all sent into its staging folder. A render without one (a
    subclass that writes a single private image) cannot redirect those files
    and refuses Stereoscopy and File Output nodes instead.
    """
    job_type = "RENDER"

    def __init__(self, window, request, workspace):
        super().__init__(window, request, workspace)
        self.suffixes = (FORMATS.get(request["format"]) or "",)   # The plan's, once admitted (SCENE: the scene's).
        self.plan = self.approved = self.names = None
        self.frame_polled, self.view_pass, self.last_progress, self.reported = 0, 0, 0.0, 0.0
        self.retained = None   # The staging folder kept for the next start when publishing its frames failed.
        self.resume_into = None   # The folder name of the render this one finishes (job_ui.resume), beside its output.
        # Document and scene identity for both stills and animations (resume + duplicate render signature).
        self.blend_path, self.scene_name, self.plan_main_file = getattr(bpy.data, "filepath", ""), self.scene.name, None
        self.admit()
        if self.plan is not None:
            self.approved = render_outputs.signature(self.plan.outputs)
            self.approved_facts = dict(self.facts)
            self.approved_strips = list(self.strip_scenes)
            if self.folder_output and request["kind"] == "RENDER_STILL":
                # Several files: the output is a folder named like the still, without its file suffix.
                self.output_name = request["output"].rsplit(".", 1)[0]
                self.output = job_outputs.admit_output(workspace, self.output_name)

    @property
    def folder_output(self):
        """Whether the job publishes a folder: an animation, or a still of several files."""
        return self.request["kind"] != "RENDER_STILL" or not self.plan.single

    @property
    def publishes(self):
        return "folder" if self.folder_output else "file"

    def admit(self):
        scene, render = self.scene, self.scene.render
        if scene.camera is None:
            raise JobRequestError("The scene has no active camera to render from", code="VALIDATION")
        render_extensions.refuse_headless(scene)   # No add-on's engine without a window.
        self.strip_scenes = []  # Other scenes the Sequencer renders, with their own settings (render_reach).
        if self.output is None:  # No folder of its own to send their files to.
            if render.use_multiview:
                raise JobRequestError("Stereoscopy writes several images per frame; turn it off for a background render", code="UNSUPPORTED")
            render_reach.admit_look(scene)
        else:
            from . import job_render_scene
            requested = self.request["format"]   # A video's frames are written in its frame format first.
            self.plan = job_render_scene.Plan(scene, VIDEO_FORMATS.get(requested, requested), self.request.get("name"))
            self.suffixes = (self.plan.extension,)
            if requested in VIDEO_FORMATS:
                self.video = job_render_video.admit(self.plan, self.output_name)
                self.fps = job_render_video.frame_rate(scene)
            self._still_suffix()
            if self.approved is not None and render_outputs.signature(self.plan.outputs) != self.approved:
                raise JobRequestError(CHANGED, code="STALE_SETTING")
            self.strip_scenes = render_reach.admit_job(scene)
            if self.approved is not None and self.strip_scenes != self.approved_strips:
                raise JobRequestError(STRIPS_CHANGED, code="STALE_SETTING")
        self.facts = self._measure()   # Its estimate is a fact, never a refusal: the deadline ends it at its budget.

    def _still_suffix(self):
        """A still in the scene's own format (SCENE) is named with that format's suffix, checked here, not before."""
        request, extension = self.request, self.plan.extension
        aliases = {".tif": (".tif", ".tiff"), ".jpg": (".jpg", ".jpeg")}.get(extension, (extension,))
        if request["kind"] != "RENDER_STILL" or request["output"].lower().endswith(aliases):
            return
        if "." in request["output"].rsplit("/", 1)[-1]:
            raise JobRequestError("The scene writes %s files; name the output with %s"
                                  % (self.plan.file_format, extension), code="VALIDATION")
        request["output"] += extension
        self.output_name = request["output"]
        self.output = job_outputs.admit_output(self.workspace, request["output"])

    def _measure(self):
        """The frames, resolution, samples and engine this render uses: the request's, else the person's settings."""
        scene, request = self.scene, self.request
        still = request["kind"] == "RENDER_STILL"
        start = request.get("frame_start", scene.frame_current if still else scene_value(scene, "frame_start"))
        end = start if still else request.get("frame_end", scene_value(scene, "frame_end"))
        explicit = "frame_start" in request and (still or "frame_end" in request)
        # The scene's own frame step unless the request names one, as F12 renders an animation.
        self.step = (request.get("frame_step") or max(1, scene_value(scene, "frame_step"))
                     if request["kind"] == "RENDER_ANIMATION" else 1)
        self.start_frame, self.end_frame = start, end
        self.total = check_frames(start, end, "the request" if explicit else "the scene", self.step)
        # ``engine`` is host-only, never a tool field (shot_capture), at that engine's own samples in the scene.
        engine = request.get("engine") or scene_value(scene, "render.engine")
        if "engine" in request and "samples" in request:
            raise JobRequestError("A render with its own engine uses that engine's samples", code="VALIDATION")
        if "samples" in request and engine not in SAMPLES:
            raise JobRequestError("The %s engine has no sample count; leave samples out" % engine, code="VALIDATION")
        from . import job_render_samples
        # What the job sets it holds for every frame; what it inherits counts at its greatest animated value.
        held, live = job_render_samples.reader(self.window), job_render_samples.reader(self.window, (start, end))
        percentage = live("render.resolution_percentage")
        width, height = request.get("resolution") or (live("render.resolution_x") * percentage // 100,
                                                      live("render.resolution_y") * percentage // 100)
        check_resolution(width, height, "the request" if "resolution" in request else "the scene")
        read = held if "samples" in request or request["kind"] == PREVIEW else live
        scene_samples = read(SAMPLES[engine]) if engine in SAMPLES else 1
        if "engine" in request and engine != scene_value(scene, "render.engine"):
            layers = [(None, scene_samples)]   # The layers' own counts are the scene engine's, not this one's.
        else:
            layers = job_render_samples.counts(self.window, scene_samples, requested=request.get("samples"),
                                              preserve_inherited=request["kind"] == PREVIEW, read=read)
        samples = max((count for _layer, count in layers), default=request.get("samples", scene_samples))
        check_samples(samples, "the rendered layers")
        views = max(1, len(self.plan.views)) if self.plan is not None else 1
        try:
            check_work(request, width, height, sum(count for _layer, count in layers), self.total * views)
        except JobRequestError as error:
            if len(layers) > 1:
                raise JobRequestError("Across the rendered layers: " + str(error), code=error.code, details=error.details) from None
            raise
        facts = {"engine": engine, "resolution": [width, height], "samples": samples, "frames": [start, end]}
        if views > 1:   # Each view is rendered in full: its work and an estimate's like renders (render_device).
            facts["views"] = views
        if request["kind"] == "RENDER_ANIMATION":   # Always, so a queued job's record never keeps an older step.
            facts["frame_step"] = self.step
        if self.video:   # The video the approval also covers, published beside the frames.
            facts["video"] = {"file": self.video, "codec": job_render_video.CODEC,   # It plays at the scene's speed.
                              "fps": round(self.fps[0] / self.fps[1] / self.step, 3)}
        if self.plan is not None and request["format"] == "SCENE":   # The scene's own image settings, kept.
            from . import job_render_scene
            facts["format"] = job_render_scene.format_facts(scene)
        approved = getattr(self, "approved_facts", None)
        if approved is not None and any(facts.get(key) != approved.get(key) for key in ("frame_step", "format", "video")):
            # A queued job whose scene now steps or encodes its frames differently than its approval said.
            raise JobRequestError(SETTINGS_CHANGED, code="STALE_SETTING")
        if engine == "CYCLES":  # The device it renders on, and an estimate from the last render there (render_device).
            from . import render_device
            render_device.describe(scene, facts)
        if request["kind"] != PREVIEW and layers and layers[0][0] is not None and (
                len(layers) > 1 or getattr(scene.render, "use_single_layer", False)):
            facts["layer_samples"] = [{"name": layer.name, "samples": count} for layer, count in layers]
        if getattr(self, "strip_scenes", None):  # Named in the approval: they render with their own settings.
            facts["strip_scenes"] = self.strip_scenes[:12]
        self.plan_main_file = render_outputs.entries(self.plan.outputs, None)[0]["file"] if (self.plan and self.plan.outputs) else None
        if self.plan is not None and (not self.plan.single or self.plan.name):
            # The exact files, for the approval: a still's by name, an animation's with #### for the frame.
            facts["outputs"] = render_outputs.entries(self.plan.outputs, start if still else None)
            if still:
                facts["output"] = request["output"].rsplit(".", 1)[0]
        return facts

    @property
    def locks_interface(self):
        return self.child is None and bool(self.scene.render.use_lock_interface)   # A child locks nothing here.

    def describe(self):
        return dict(self.facts)

    def _start(self):
        request, values = self.request, {}
        if "engine" in request:
            values["render.engine"] = request["engine"]
        if "resolution" in request:
            values.update({"render.resolution_x": request["resolution"][0], "render.resolution_y": request["resolution"][1],
                           "render.resolution_percentage": 100})
        if "samples" in request:  # Every rendered layer's count and the policy too: held for every frame.
            from . import job_render_samples
            values[SAMPLES[self.scene.render.engine]] = request["samples"]
            values.update(job_render_samples.settings(self.window, request["samples"]))
        from . import job_render_scene
        if request["format"] != job_render_scene.SCENE_FORMAT:   # SCENE keeps the person's own image settings.
            # A still image format: a scene set to write a video offers no other until its media type changes.
            values.update({job_render_scene.FORMAT + "media_type": "IMAGE",
                           job_render_scene.FORMAT + "file_format": VIDEO_FORMATS.get(request["format"],
                                                                                      request["format"])})
        if request["format"] == "JPEG" and self.scene.render.image_settings.color_mode == 'RGBA':
            values["render.image_settings.color_mode"] = 'RGB'
        values.update(self.plan.settings(self.staging.path))
        values.update({"render.use_file_extension": True, "render.use_overwrite": True, "render.use_placeholder": False,
                       "frame_step": self.step,
                       # An OpenEXR render with Preview on also writes a JPEG beside each frame (image_save.cc,
                       # R_IMF_FLAG_PREVIEW_JPG), a file the plan does not name: the job then published nothing.
                       job_render_scene.FORMAT + "use_preview": False})
        self.overrides.apply(values, also_record=job_render_scene.FORMAT_DEPENDENTS)
        self.plan.check_paths(self.scene, self.start_frame)
        self.names = render_outputs.main_names(self.plan.outputs, self.start_frame, self.end_frame, self.step)
        if job_render_child.begin(self):   # A heavy Cycles render: in a child Angelo, on a copy (job_render_route).
            return
        with DisplayNone():
            self._invoke(bpy.ops.render.render, animation=True, frame_start=self.start_frame,
                         frame_end=self.end_frame, use_viewport=False)

    def _frames_done(self):
        """Finished frames: Blender writes a frame's own image files only once it finished rendering it."""
        written = {}
        for name in self.staging.files(self.suffixes):
            if name in self.names:
                written[self.names[name]] = written.get(self.names[name], 0) + 1
        per_frame = len(self.names) // self.total
        return sum(count == per_frame for count in written.values())

    def poll(self):
        if self.encoder is not None:   # Every frame is whole and the MP4 is being made (job_render_video).
            return job_render_video.poll(self)
        self._check_output_path()
        progress = (job_render_child.progress(self) if self.child is not None
                    else native().progress(self.scene, self.job_type))
        if progress is None:   # Blender's render ended: a format MP4 job encodes its frames before it finishes.
            return job_render_video.begin(self) if self.video else None
        done, views = self._frames_done(), max(1, len(self.plan.views))
        # Blender renders a frame's views one after the other and starts its progress again for each.
        if done != self.frame_polled:
            self.frame_polled, self.view_pass = done, 0
        elif progress + 0.2 < self.last_progress:
            self.view_pass = min(self.view_pass + 1, views - 1)
        self.last_progress = progress
        within = (self.view_pass + progress) / views if done < self.total else 0
        self.reported = max(self.reported, (done + within) / self.total)  # Never backwards on the card.
        return {"progress": min(self.reported, 1.0 if done >= self.total else 0.999),
                "frames_done": done, "frames_total": self.total}

    def _finish(self, stopped):
        job_render_video.detach(self)   # Ended without its poll seeing the child end: no video, never a wait.
        if self.request["kind"] != "RENDER_STILL":
            return self._finish_animation(stopped)
        present = self.staging.tree()
        found = render_outputs.sort_files(self.plan.outputs, self.start_frame, self.end_frame, present)
        if found["unexpected"]:  # Never publish what the approval did not list.
            status, reason, receipt = self._discard("failed", UNEXPECTED, NOT_PUBLISHED)
            receipt["unexpected"] = [name.rsplit("/", 1)[-1][:80] for name in found["unexpected"][:5]]
            return status, reason, receipt
        # A frame counts as finished only when its files are whole: Blender writes straight to the final name, so a
        # failed write (a full disk) leaves a torn file there (job_frame_check).
        torn = render_outputs.torn_frames(self.plan.outputs, found["frames"], present,
                                          lambda path: job_recovery.staged_whole(self.staging, path))
        frames = [frame for frame in found["frames"] if frame not in torn]
        if stopped:
            return self._discard("cancelled", "", CANCELLED_NOTHING)
        if torn:
            return self._discard("failed", TORN_STILL, NOTHING_WRITTEN)
        if not frames:
            return self._discard("failed", n_("Angelo ended the render without writing the image; see its Info log"),
                                 NOTHING_WRITTEN)
        if self.plan.single:
            return "done", "", self._publish_file(render_outputs.file_name(self.plan.outputs[0], frames[0]))
        return "done", "", self._publish_folder(self._receipt(found, frames[0]))

    def _receipt(self, found, frame):
        """The outputs that wrote a file (their identity for the agent), and the File Output items that wrote none."""
        silent = set(found["silent"])
        written = [output for index, output in enumerate(self.plan.outputs) if index not in silent]
        receipt = {"outputs": render_outputs.entries(written, frame)}
        if silent:
            receipt.update(missing=[entry["file"] for entry in render_outputs.entries(
                [self.plan.outputs[index] for index in sorted(silent)], frame)][:8], note=SILENT)
        return receipt

    def _published(self, receipt):
        receipt = super()._published(receipt)
        if self.folder_output and self.request["kind"] == "RENDER_STILL" and "output" not in receipt:
            receipt["output"] = self.output_name
        return receipt


TORN_STILL = n_("Angelo wrote an incomplete image (the disk may be full); nothing was published")


# USD and Alembic exports (job_exports), named here as the other runners are; imported after Runner exists.
from .job_exports import DANGLING, ExportRunner, unresolved_usd_references  # noqa: E402,F401


def build(window, request, workspace, target=None, resolved=None):
    """The runner for one validated request (raises JobRequestError at admission).

    ``target`` and ``resolved`` are the datablocks the request's handles and resource IDs name
    (``job_host._admit``): a request never reaches Blender data by a name.
    """
    runner = job_dispatch.runner(window, request, workspace, target, resolved)
    render_extensions.bind(runner)  # Its approval names the add-on or script Python it would run and binds to it.
    return runner
