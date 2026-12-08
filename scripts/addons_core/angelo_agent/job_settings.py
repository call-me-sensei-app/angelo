# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene settings a background job changes for itself, and their restore.

A job's own resolution, samples, image format, output path, engine (texture
bake) or frame range (USD) are set on the scene only while it runs. The values
they replaced are recorded on the scene first, as the ``_angelo_job_restore``
custom property (JSON: ``{"job": id, "values": {path: original}, "extras":
{key: data}}``), so:

* the job restores them when it ends (``Overrides.restore``), whatever its outcome;
* a file saved while the job ran is restored when it is next opened, or when
  Angelo next starts after a crash (``restore_tags``, from ``job_ui``);
* a request admitted while another job's values are applied reads the
  person's own settings, not the running job's (``scene_value``).

Paths are RNA paths from the scene: dotted settings (``render.resolution_x``,
``cycles.samples``) and items found by name
(``compositing_node_group.nodes["File Output"].directory``). A setting can
constrain another (an image format limits its colour depth and its view
format), so a restore repeats until every recorded value is back and returns
the paths Blender did not take. ``extras`` are a runner's other temporary
changes as plain data, each put back by its own module (``EXTRA_RESTORERS``).
Animation on the scene that writes a recorded setting is muted for the job
(``job_animated_settings``; extras key ``held_channels``) so the job's value is
what renders on every frame, and unmuted with the restore.
Main thread only.
"""

import json

import bpy

from . import job_animated_settings as animated, live_target, owned_paths
from .job_manager import deferred_scenes
from .job_spec import JobRequestError
from .rna_fields import property_declarations
from .ui_text import iface_, n_

TAG = "_angelo_job_restore"
RECOVERY_EVIDENCE = "_angelo_job_recovery_evidence"
RECOVERY_WARNING = n_("Job recovery is incomplete")
# Settings that name where Blender writes once the job or look renders or bakes: the render's images
# (``render.filepath``), a File Output node's folder (``.directory``), a simulation's disk cache (``.bake_directory``).
# Blender's own writer reads them later, so what a job sets in them is asked of C first, like any write of Angelo's
# (``owned_paths.require_writable``; doc/angelo/script_confinement.rst, "Angelo's own I/O"), whatever object named it.
WRITE_TARGETS = frozenset({"filepath", "directory", "bake_directory"})


def check_write_targets(values):
    """Raise ``PermissionError`` before anything is set when one of ``values`` names a place Angelo may not write."""
    for path, value in values.items():
        if path.rpartition(".")[2] in WRITE_TARGETS and isinstance(value, str) and value:
            # Output path templates read ``{`` and ``}`` doubled (job_render_scene.escape): the folder as written.
            owned_paths.require_writable(value.replace("{{", "{").replace("}}", "}"))


def _restore_bake_nodes(data, scene=None):
    from . import job_bake_targets
    return job_bake_targets.restore(data, scene, recover=True)


def _remove_bake_image(data, scene=None):
    from . import job_bake_targets
    return job_bake_targets.remove_created(data, scene, recover=True)


# A runner's temporary changes beyond scene settings: recorded key -> the function that puts its data back.
def _restore_bake_maps(data, scene=None):
    from . import bake_maps_steps
    return bake_maps_steps.restore_notes(data, scene)


EXTRA_RESTORERS = {"bake_nodes": _restore_bake_nodes, "bake_image": _remove_bake_image, "bake_maps": _restore_bake_maps}
RESTORE_PASSES = 3


def _owner(scene, path):
    """The RNA struct that owns the last attribute of ``path``, and that attribute's name."""
    head, _, name = path.rpartition(".")
    if "[" in head:
        return scene.path_resolve(head), name  # Items by name or index, as RNA resolves them.
    owner = scene
    for part in head.split(".") if head else ():
        owner = getattr(owner, part)
    return owner, name


def get(scene, path):
    return getattr(*_owner(scene, path))


def put(scene, path, value):
    owner, name = _owner(scene, path)
    setattr(owner, name, value)


def rna_key(scene, path):
    """``(struct identifier, property)`` that writing ``path`` changes: the key ``bpy.msgbus`` publishes it to."""
    owner, name = _owner(scene, path)
    return owner.bl_rna.identifier, name


def _read_record(scene, key):
    try:
        data = json.loads(scene.get(key, "{}"))
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _tag(scene):
    """What a job recorded on this scene: ``(values, extras)``, each {} when none or unreadable."""
    data = _read_record(scene, TAG)
    values, extras = data.get("values"), data.get("extras")
    return (values if isinstance(values, dict) else {}), (extras if isinstance(extras, dict) else {})


def _recorded(scene):
    """``{path: original}`` a job recorded on this scene ({} when none or unreadable)."""
    return _tag(scene)[0]


def _differs(scene, path, value):
    try:
        return get(scene, path) != value
    except (AttributeError, KeyError, ReferenceError, RuntimeError, TypeError, ValueError):
        return True  # No longer there (a renamed node, a removed object): reported as not restored.


def put_back(scene, originals):
    """Set every recorded value again, last applied first; returns the paths that did not take their value."""
    recorded = list(reversed(list(originals.items())))
    pending = recorded
    for _attempt in range(RESTORE_PASSES):
        for path, value in pending:
            try:
                if get(scene, path) != value:
                    put(scene, path, value)
            except (AttributeError, KeyError, ReferenceError, RuntimeError, TypeError, ValueError):
                pass  # A later pass may succeed once the setting it depends on is back.
        pending = [(path, value) for path, value in recorded if _differs(scene, path, value)]
        if not pending:
            break
    return [path for path, _value in pending]


def _restore_extras(extras, scene=None):
    pending = {}
    for key, data in extras.items():
        restorer = EXTRA_RESTORERS.get(key)
        if restorer is not None:
            try:
                remaining = restorer(data, scene)
            except Exception:
                remaining = data  # Keep its evidence and put back everything else we can.
            if remaining:
                pending[key] = remaining
    return pending


def scene_value(scene, path):
    """The person's own value of a setting, even while a running job has replaced it."""
    recorded = _recorded(scene)
    return recorded[path] if path in recorded else get(scene, path)


def keep_recovery_evidence(scene, job, pending):
    """Keep unresolved settings or resources on their owning scene, keyed by the job that changed them."""
    if scene is None or not pending:
        return
    evidence = _read_record(scene, RECOVERY_EVIDENCE)
    entries = evidence.setdefault(str(job), [])
    if pending not in entries:
        entries.append(pending)
        scene[RECOVERY_EVIDENCE] = json.dumps(evidence)
    print(f"Angelo: {RECOVERY_WARNING} ({scene.name}, job {job})")


def _restore_settings(scene, values, held):
    paths = put_back(scene, values)
    pending = {"values": {path: values[path] for path in paths}} if paths else {}
    channels = []
    paths += animated.release(scene, held, pending=channels)
    if channels:
        pending[animated.HELD] = channels
    return paths, pending


def restore_tags(busy_scenes=()):
    """Restore what a job left on a saved scene; ``busy_scenes`` (session UIDs) still have a running job."""
    restored = []
    for scene in bpy.data.scenes:
        if (TAG not in scene or getattr(scene, "library", None) is not None
                or scene.session_uid in busy_scenes or scene.session_uid in deferred_scenes):
            continue
        values, extras = _tag(scene)
        _paths, pending = _restore_settings(scene, values, extras.get(animated.HELD))
        pending.update(_restore_extras(extras, scene))
        if pending:
            keep_recovery_evidence(scene, _read_record(scene, TAG).get("job", "unknown"), pending)
        else:
            restored.append(scene.name)
        del scene[TAG]
    return restored


def recovery_status(scene):
    if scene is not None and RECOVERY_EVIDENCE in scene:
        return iface_(RECOVERY_WARNING), 'ERROR', "", None
    return None


class Overrides:
    """Settings applied for one job and restored when it ends, recorded on the scene meanwhile."""
    scene = live_target.SceneAttribute()   # Held across the job's ticks: None once its scene is deleted (a load stops it).

    def __init__(self, scene, identity):
        if getattr(scene, "session_uid", None) in deferred_scenes:
            raise JobRequestError(RECOVERY_WARNING, code="RECOVERY_REQUIRED")
        self.scene, self.identity, self.originals, self.extras = scene, identity, {}, {}
        self.deferred_scene = None

    def _record(self):
        self.scene[TAG] = json.dumps({"job": self.identity, "values": self.originals, "extras": self.extras})

    def apply(self, values, also_record=()):
        """Record the originals, then set ``values`` in order. ``also_record`` are settings the job does not set
        itself but one of its values changes (a file format coerces the colour depth): restored with the rest."""
        check_write_targets(values)
        for path in (*also_record, *values):
            self.originals.setdefault(path, get(self.scene, path))
        self.hold((*also_record, *values))
        for path, value in values.items():
            put(self.scene, path, value)

    def hold(self, paths):
        """Mute the scene's animation of ``paths`` for the job (recorded first, so a saved file gets it back)."""
        held = self.extras.setdefault(animated.HELD, [])
        held += animated.hold(self.scene, paths)
        self._record()

    def note(self, key, data):
        """Record a runner's other temporary change (JSON data its ``EXTRA_RESTORERS`` entry can put back)."""
        self.extras[key] = data
        self._record()

    def defer(self):
        """The cleanup timer owns the live tag until it can safely restore this scene."""
        if (scene := self.scene) is not None:
            self.deferred_scene = scene.session_uid
            deferred_scenes.add(self.deferred_scene)

    def retire(self):
        deferred_scenes.discard(self.deferred_scene)
        self.deferred_scene = None
        self.originals, self.extras = {}, {}

    def restore(self, *, for_copy=False):
        """Put everything back; returns the setting paths Blender did not take (normally none)."""
        unrestored = []
        retire = not for_copy
        try:
            if (scene := self.scene) is not None:
                unrestored, pending = _restore_settings(scene, self.originals, self.extras.get(animated.HELD))
                if for_copy and unrestored:
                    self.originals = pending.get("values", {})
                    self.extras[animated.HELD] = pending.get(animated.HELD, [])
                    self._record()
                    return unrestored
                keep_recovery_evidence(scene, self.identity, pending)
                if TAG in scene:
                    del scene[TAG]
                retire = True
        except ReferenceError:
            if for_copy:
                return [RECOVERY_WARNING]
        finally:
            if retire:
                self.retire()
        return unrestored


class DisplayNone:
    """Keep the artist's layout: a job's render never opens a render view (restored at once)."""

    def __enter__(self):
        prefs = bpy.context.preferences
        self.view, self.dirty = prefs.view.render_display_type, prefs.is_dirty
        prefs.view.render_display_type = 'NONE'

    def __exit__(self, *_):
        prefs = bpy.context.preferences
        prefs.view.render_display_type = self.view
        if not property_declarations(prefs.bl_rna)['is_dirty'].is_readonly:
            prefs.is_dirty = self.dirty
