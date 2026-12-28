# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The render job of one RENDERED look (``view_render``): Blender's F12 render of the scene camera to a private PNG.

``LookRunner`` is the job ``view_render.begin`` submits to the shared ``JobManager``. It admits the scene (no add-on
or script Python without the person's render approval: ``render_extensions.refuse_look``), sets the look's settings
on the scene for the job only (``view_render_restore.LookSettings``) in its own Render Result slot, stops the render
once it is past its budget with samples to show, and puts the person's settings and slot back however it ends.
Model-facing text is English and never translated.
"""

import os
import time
from pathlib import Path

import bpy

from . import job_deadline, job_render_route, job_render_samples, render_extensions, view_scene_check
from . import job_failure_reports as failure_reports
from .job_manager import JobStartError
from .job_runners import SAMPLES as SAMPLE_PATHS, RenderRunner, native
from .job_settings import DisplayNone
from .view_render_restore import LookSettings, ResultSlot, picture_values, written_keys

NO_IMAGE = "Blender ended the render without writing an image; see its Info log"
# Settings a look writes besides its render settings (ResultSlot, job_settings.DisplayNone): message-bus keys.
OTHER_WRITES = frozenset({("RenderSlots", "active_index"), ("PreferencesView", "render_display_type"),
                          ("Preferences", "is_dirty")})
LOOK_PERSISTENT_ENV = "ANGELO_LOOK_PERSISTENT"
GPU_LOOK_PERSISTENT_ENV = "ANGELO_GPU_LOOK_PERSISTENT"
LOOK_PNG_SINK_ENV = "ANGELO_LOOK_PNG_SINK"
_GPU_PERSISTENT_ENGINES = frozenset({"BLENDER_EEVEE", "BLENDER_WORKBENCH"})
_GPU_PERSISTENT_EXCLUDED_MODIFIERS = frozenset({
    "CLOTH", "SOFT_BODY", "FLUID", "DYNAMIC_PAINT", "COLLISION",
    "PARTICLE_SYSTEM", "PARTICLE_INSTANCE", "OCEAN",
})
LOOK_PERSISTENT_TTL_SECONDS = 90.0
LOOK_PERSISTENT_MAX_AGE_SECONDS = 600.0
LOOK_PERSISTENT_MAX_REUSES = 30
LOOK_PERSISTENT_RETRY_SECONDS = 5.0

_persistent_started_at = None
_persistent_reuse_count = 0
_persistent_expires_at = None


def _look_persistent_enabled():
    return os.environ.get(LOOK_PERSISTENT_ENV, "1").strip().lower() not in {"0", "false", "no", "off"}


def _gpu_look_persistent_enabled():
    return os.environ.get(GPU_LOOK_PERSISTENT_ENV, "1").strip().lower() not in {"0", "false", "no", "off"}


def _look_png_sink_enabled():
    return os.environ.get(LOOK_PNG_SINK_ENV, "1").strip().lower() not in {"0", "false", "no", "off"}


def _scene_allows_gpu_persistent(scene):
    """Conservative guard for EEVEE/Workbench engine retention across consecutive looks.

    Excludes Freestyle, multiview, motion blur, multi-scene compositing, simulation zones,
    particles, and physics modifiers until proven safe with A/B parity evidence.
    """
    try:
        render = scene.render
        if getattr(render, "use_freestyle", False):
            return False
        if getattr(render, "use_multiview", False):
            return False
        if getattr(render, "use_motion_blur", False):
            return False
        if getattr(render, "use_compositing", False):
            comp_tree = getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
            if comp_tree is not None:
                for node in getattr(comp_tree, "nodes", ()):
                    if getattr(node, "mute", False):
                        continue
                    ntype = getattr(node, "type", "")
                    if ntype in {"R_LAYERS", "CRYPTOMATTE_V2", "CRYPTOMATTE"}:
                        node_scene = getattr(node, "scene", None)
                        if node_scene is not None and node_scene != scene:
                            return False
        for obj in getattr(scene, "objects", ()):
            if len(getattr(obj, "particle_systems", ())):
                return False
            for mod in getattr(obj, "modifiers", ()):
                mtype = getattr(mod, "type", "")
                if mtype in _GPU_PERSISTENT_EXCLUDED_MODIFIERS:
                    return False
                if mtype == "NODES":
                    ng = getattr(mod, "node_group", None)
                    if ng is not None:
                        for node in getattr(ng, "nodes", ()):
                            if getattr(node, "type", "") == "SIMULATION_INPUT":
                                return False
        return True
    except Exception:
        return False


def _memory_allows_persistent():
    """Return False when system RAM is under pressure (do not retain Cycles device/scene caches)."""
    try:
        total = job_render_route.physical_mb()
        if total is not None and total > 0:
            low, _free = job_render_route.memory_low(total, job_render_route.reserve_mb(total))
            if low:
                return False
    except Exception:
        pass
    return True


def _timers():
    return getattr(getattr(bpy, "app", None), "timers", None)


def _cancel_persistent_timer():
    timers = _timers()
    if timers is not None and timers.is_registered(_idle_persistent_release):
        timers.unregister(_idle_persistent_release)


def _reset_persistent_tracking():
    global _persistent_started_at, _persistent_reuse_count, _persistent_expires_at
    _persistent_started_at = None
    _persistent_reuse_count = 0
    _persistent_expires_at = None


def release_look_persistent(scene=None, *, _from_timer=False):
    """Disarm and free any Cycles engine transiently kept across consecutive RENDERED looks.

    Returns the native status (0=none, 1=freed, 2=deferred while rendering). When deferred,
    keeps a short retry timer armed so VRAM/host caches are never orphaned.
    """
    if not _from_timer:
        _cancel_persistent_timer()
    status = 0
    try:
        release = getattr(native(), "look_persistent_release", None)
        if release is not None:
            res = release(scene)
            status = int(res) if isinstance(res, int) else 0
    except Exception:
        status = 0
    if status == 2:
        if not _from_timer:
            _schedule_persistent_release(delay=LOOK_PERSISTENT_RETRY_SECONDS)
    else:
        _reset_persistent_tracking()
    return status


def _idle_persistent_release():
    try:
        is_running = getattr(bpy.app, "is_job_running", lambda _kind: False)
        if is_running("RENDER") or is_running("OBJECT_BAKE") or is_running("RENDER_PREVIEW"):
            return LOOK_PERSISTENT_RETRY_SECONDS
    except Exception:
        pass
    now = time.monotonic()
    if _persistent_expires_at is not None and now < _persistent_expires_at - 0.1:
        return max(LOOK_PERSISTENT_RETRY_SECONDS, _persistent_expires_at - now)
    status = release_look_persistent(None, _from_timer=True)
    return LOOK_PERSISTENT_RETRY_SECONDS if status == 2 else None


def arm_cycles_fast_session(scene):
    """Arm native C++ headless + persistent Cycles session for fast consecutive renders; returns (headless, persistent)."""
    engine = getattr(getattr(scene, "render", None), "engine", "")
    headless_armed = persistent_armed = False
    if engine == "CYCLES":
        headless_arm = getattr(native(), "look_headless_arm", None)
        if headless_arm is not None:
            headless_arm(scene, True)
            headless_armed = True
    wants_persistent = _look_persistent_enabled() and (
        engine == "CYCLES"
        or (engine in _GPU_PERSISTENT_ENGINES and _gpu_look_persistent_enabled() and _scene_allows_gpu_persistent(scene))
    )
    if wants_persistent:
        now = time.monotonic()
        aged_out = (
            _persistent_started_at is not None
            and (now - _persistent_started_at >= LOOK_PERSISTENT_MAX_AGE_SECONDS
                 or _persistent_reuse_count >= LOOK_PERSISTENT_MAX_REUSES)
        )
        if not _memory_allows_persistent():
            release_look_persistent(None)
        else:
            if aged_out:
                release_look_persistent(None)
            _cancel_persistent_timer()
            arm = getattr(native(), "look_persistent_arm", None)
            if arm is not None:
                arm(scene, True)
                persistent_armed = True
    return headless_armed, persistent_armed


def disarm_cycles_fast_session(scene, headless_armed, persistent_armed, *, succeeded=True):
    """Disarm per-call flags while retaining the live Cycles session across consecutive renders when healthy."""
    global _persistent_started_at, _persistent_reuse_count
    if headless_armed:
        try:
            fn = getattr(native(), "look_headless_arm", None)
            if fn is not None:
                fn(scene, False)
        except Exception:
            pass
    if persistent_armed:
        try:
            fn = getattr(native(), "look_persistent_arm", None)
            if fn is not None:
                fn(scene, False)
        except Exception:
            pass
        if succeeded and _memory_allows_persistent():
            now = time.monotonic()
            if _persistent_started_at is None:
                _persistent_started_at = now
            _persistent_reuse_count += 1
            if (_persistent_reuse_count >= LOOK_PERSISTENT_MAX_REUSES
                    or now - _persistent_started_at >= LOOK_PERSISTENT_MAX_AGE_SECONDS):
                release_look_persistent(scene)
            else:
                _schedule_persistent_release()
        else:
            release_look_persistent(scene)


def _schedule_persistent_release(delay=None):
    global _persistent_expires_at
    wait = LOOK_PERSISTENT_TTL_SECONDS if delay is None else float(delay)
    _persistent_expires_at = time.monotonic() + wait
    timers = _timers()
    if timers is None:
        return
    _cancel_persistent_timer()
    timers.register(_idle_persistent_release, first_interval=wait, persistent=True)


class LookRunner(RenderRunner):
    """One still of the scene camera on Blender's render job, written to a private PNG."""

    def __init__(self, window, request, path, limit, sampling, mode="ASK"):
        # ``limit``: seconds after which a first sample ends the look; ``sampling``: seconds it samples at least.
        self.path, self.limit, self.sampling = Path(path), limit, sampling
        self.progress, self.began, self.first_sample, self.seconds = 0.0, None, None, 0.0
        self.unrestored, self.slot, self.over, self.exact_colour = [], None, False, True
        self.mode, self.check, self.scene_check, self.handlers_ran = mode, None, None, []  # Approval mode; check.
        self.unknown = False  # Whether this build could not list message-bus subscribers.
        self._persistent_armed = False
        self._headless_armed = False
        self._sink_armed = False
        self.cpu_fast_gi = False
        self.cpu_draft = False
        super().__init__(window, request, None)  # Admission: camera, stereoscopy, File Output nodes, bounds.

    def admit(self):
        super().admit()
        # Add-on or script Python runs only after a render approval; the Auto modes let depsgraph handlers and
        # message-bus subscribers to the look's own settings run.
        written = written_keys(self.scene, self._values()) | OTHER_WRITES
        self.extensions = render_extensions.refuse_look(self.scene, self.mode, written)

    def _values(self):
        """The job's settings, in the order they are written (the image format last, its type first)."""
        scene, render, request = self.scene, self.scene.render, self.request
        frame = request.get("frame_size") or request["resolution"]
        values = {"render.resolution_x": frame[0], "render.resolution_y": frame[1],
                  "render.resolution_percentage": 100, "render.filepath": str(self.path),
                  "render.use_file_extension": False}
        if "border" in request:  # A region: Blender renders that part of the frame only and crops to it.
            values.update({"render.use_border": True, "render.use_crop_to_border": True})
            values.update(zip(("render.border_min_x", "render.border_min_y", "render.border_max_x",
                               "render.border_max_y"), request["border"]))
        values.update({"render." + name: False for name in ("use_render_cache", "use_auto_generate_texture_cache")
                       if hasattr(render, name)})
        if "samples" in request:  # With every rendered layer's count: held for the render (job_render_samples).
            values[SAMPLE_PATHS[render.engine]] = request["samples"]
            values.update(job_render_samples.settings(self.window, request["samples"], look=True))
            if render.engine == "CYCLES" and (request.get("aether_preview") or (os.environ.get("ANGELO_MARS_AETHER_PREVIEW", "").strip() == "1" and "ANGELO_CPU_DRAFT" not in os.environ and "ANGELO_CPU_FAST_GI" not in os.environ)):
                values.update(job_render_samples.aether_look_settings(scene, purpose="VIEW", preserve_samples=True))
        picture, self.exact_colour = picture_values(scene)
        values.update(picture)
        return values

    def start(self):
        native()
        if self.window.scene != self.scene:
            raise JobStartError("The look's scene is no longer shown in its window")
        self.admit()
        failure_reports.discard(self.scene, self.job_type)   # An earlier render's reports: never this look's cause.
        self.handlers_ran = self.extensions.view_python  # Run by the writes below (Auto modes only).
        self.unknown = self.extensions.subscribers is None
        self.check = view_scene_check.SceneCheck(self.window, deep=bool(self.handlers_ran))
        self.overrides, self.slot = LookSettings(self.scene, self.identity), ResultSlot()
        try:
            values = self._values()
            self.cpu_fast_gi, self.cpu_draft = job_render_samples.cpu_look_mutations(self.scene, values)
            self.overrides.apply(values)
            self.slot.enter()
            if _look_png_sink_enabled() and self.request.get("format", "PNG") == "PNG":
                sink_arm = getattr(native(), "look_sink_arm", None)
                if sink_arm is not None:
                    sink_arm(self.scene, True)
                    self._sink_armed = True
            engine = self.scene.render.engine
            if engine == "CYCLES":
                headless_arm = getattr(native(), "look_headless_arm", None)
                if headless_arm is not None:
                    headless_arm(self.scene, True)
                    self._headless_armed = True
            wants_persistent = _look_persistent_enabled() and (
                engine == "CYCLES"
                or (engine in _GPU_PERSISTENT_ENGINES
                    and _gpu_look_persistent_enabled()
                    and _scene_allows_gpu_persistent(self.scene))
            )
            if wants_persistent:
                now = time.monotonic()
                aged_out = (
                    _persistent_started_at is not None
                    and (now - _persistent_started_at >= LOOK_PERSISTENT_MAX_AGE_SECONDS
                         or _persistent_reuse_count >= LOOK_PERSISTENT_MAX_REUSES)
                )
                if not _memory_allows_persistent():
                    release_look_persistent(None)
                else:
                    if aged_out:
                        release_look_persistent(None)
                    _cancel_persistent_timer()
                    arm = getattr(native(), "look_persistent_arm", None)
                    if arm is not None:
                        arm(self.scene, True)
                        self._persistent_armed = True
            with DisplayNone():
                self._invoke(bpy.ops.render.render, write_still=True, use_viewport=False)
        except Exception:
            self._restore(release=True)
            raise
        self.began = time.monotonic()

    def run_sync(self, identity="bg-look"):
        """Execute this look synchronously on the main thread (for ``--background`` workers without a WM loop)."""
        from . import owned_paths
        self.identity = identity
        native()
        if self.window.scene != self.scene:
            raise JobStartError("The look's scene is no longer shown in its window")
        self.admit()
        failure_reports.discard(self.scene, self.job_type)
        self.handlers_ran = self.extensions.view_python
        self.unknown = self.extensions.subscribers is None
        self.check = view_scene_check.SceneCheck(self.window, deep=bool(self.handlers_ran))
        self.overrides, self.slot = LookSettings(self.scene, self.identity), ResultSlot()
        self.began = time.monotonic()
        render_error = None
        try:
            values = self._values()
            if self.scene.render.engine == "CYCLES" and hasattr(getattr(self.scene, "cycles", None), "time_limit"):
                values["cycles.time_limit"] = max(1.0, float(self.limit))
            self.cpu_fast_gi, self.cpu_draft = job_render_samples.cpu_look_mutations(self.scene, values)
            self.overrides.apply(values)
            self.slot.enter()
            if _look_png_sink_enabled() and self.request.get("format", "PNG") == "PNG":
                sink_arm = getattr(native(), "look_sink_arm", None)
                if sink_arm is not None:
                    sink_arm(self.scene, True)
                    self._sink_armed = True
            self._headless_armed, self._persistent_armed = arm_cycles_fast_session(self.scene)
            with DisplayNone(), owned_paths.angelo_writes(str(self.path.parent)), \
                    bpy.context.temp_override(window=self.window):
                result = bpy.ops.render.render("EXEC_DEFAULT", write_still=True, use_viewport=False)
            if "FINISHED" not in set(result):
                render_error = "Blender did not finish the render"
        except Exception as error:  # noqa: BLE001
            render_error = " ".join(str(error).split()).removeprefix("Error: ")[:300] or type(error).__name__
        finally:
            own = list(self.overrides.originals) if self.overrides is not None else []
            was_h, was_p = self._headless_armed, self._persistent_armed
            self._headless_armed = self._persistent_armed = False
            self._restore(release=False)
            disarm_cycles_fast_session(self.scene, was_h, was_p, succeeded=(render_error is None))
            if self.check is not None:
                self.scene_check = self.check.finish(own)
            self.seconds = time.monotonic() - self.began
            self.progress = 1.0 if render_error is None else 0.0
        checked = {"scene_check": self.scene_check} if self.scene_check is not None else {}
        image = render_error is None and self.written()
        if image:
            status, reason, receipt = "done", "", dict(checked, image=True)
        else:
            status = "failed"
            reason = render_error or NO_IMAGE
            receipt = failure_reports.attach(dict(checked, image=False),
                                             failure_reports.take(self.scene, self.job_type))
        return {"id": identity, "status": status, "reason": reason, "detail": dict(self.facts),
                "request": dict(self.request), "receipt": receipt}

    def _restore(self, *, release=False):
        try:
            if self.overrides is not None:
                self.unrestored = self.overrides.restore() or self.unrestored
        finally:   # The person's render slot comes back whatever the settings did (break-it SW-M-1).
            try:
                if self.slot is not None:
                    self.slot.leave()
            finally:
                if self._sink_armed:
                    self._sink_armed = False
                    try:
                        sink_arm = getattr(native(), "look_sink_arm", None)
                        if sink_arm is not None:
                            sink_arm(self.scene, False)
                    except Exception:
                        pass
                if self._headless_armed:
                    self._headless_armed = False
                    try:
                        headless_arm = getattr(native(), "look_headless_arm", None)
                        if headless_arm is not None:
                            headless_arm(self.scene, False)
                    except Exception:
                        pass
                if self._persistent_armed:
                    self._persistent_armed = False
                    try:
                        arm = getattr(native(), "look_persistent_arm", None)
                        if arm is not None:
                            arm(self.scene, False)
                    except Exception:
                        pass
                if release:
                    release_look_persistent(None)

    def poll(self):
        progress = native().progress(self.scene, self.job_type)
        if progress is None:
            return None
        elapsed = time.monotonic() - self.began
        if progress > 0 and self.first_sample is None:
            self.first_sample = elapsed
        self.progress = max(self.progress, min(1.0, progress))
        if self.progress > 0 and not self.over and elapsed > max(self.limit, self.first_sample + self.sampling):
            self.over = True  # Past its budget with something to show: stop here (finish reports a partial look).
            self.stop()
        return {"progress": min(self.progress, 0.999)}

    def written(self):
        try:
            with self.path.open("rb") as handle:
                return handle.read(8) == b"\x89PNG\r\n\x1a\n"
        except OSError:
            return False

    def finish(self, stopped):
        """Restore the person's settings and slot, then say whether an image exists: ``(status, reason, receipt)``."""
        global _persistent_started_at, _persistent_reuse_count
        own = list(self.overrides.originals) if self.overrides is not None else []
        was_persistent_armed = self._persistent_armed
        self._restore()
        if self.check is not None:  # Did anything else change the document meanwhile?
            self.scene_check = self.check.finish(own)
        self.seconds = time.monotonic() - self.began if self.began is not None else 0.0
        job_deadline.catch_up(self)   # Samples its render reported after the last poll.
        # A stopped render still writes the samples that finished; one stopped before its first has none.
        image = self.written() and (not (stopped or self.over) or self.progress > 0)
        if was_persistent_armed:
            if image and not stopped and not self.over and _memory_allows_persistent():
                now = time.monotonic()
                if _persistent_started_at is None:
                    _persistent_started_at = now
                _persistent_reuse_count += 1
                if (_persistent_reuse_count >= LOOK_PERSISTENT_MAX_REUSES
                        or now - _persistent_started_at >= LOOK_PERSISTENT_MAX_AGE_SECONDS):
                    release_look_persistent(self.scene)
                else:
                    _schedule_persistent_release()
            else:
                release_look_persistent(self.scene)
        checked = {"scene_check": self.scene_check} if self.scene_check is not None else {}
        if stopped:
            return "cancelled", "", dict(checked, image=image)  # The manager's reason stands.
        if self.over:
            return "cancelled", "time_budget", dict(checked, image=image)
        if image:
            return "done", "", dict(checked, image=True)
        # Why, in Blender's words: its own reports, as every job kind's failure carries them (job_failure_reports).
        return "failed", NO_IMAGE, failure_reports.attach(dict(checked, image=False),
                                                          failure_reports.take(self.scene, self.job_type))

    def abandon(self):
        self._restore(release=True)
