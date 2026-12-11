# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a motion job works: a temporary scene holding a copy of the person's rig (doc/angelo/ai_motion.rst, "The
job"; 2.2.0 break-it v3 M1, S1-S4).

Every evaluation a job makes (working out a control rig, retargeting, planting, writing the controls, measuring)
happens on the copy, in this scene only: the person's meshes, simulations and other characters never evaluate, the
person's rig is never posed, its switches and other actions are never written, and the person's mode, active object
and frame stay as they are. Only the finished action is assigned to the person's rig, in one step at the end.

* ``Workspace(scene)``: the temporary scene, at the person's frame rate and frame. ``copy_rig(rig)`` copies the rig
  object and its armature (drivers and constraints that point at the rig itself point at the copy; Blender remaps an
  ID's references to itself), with its action taken off (its pose is the one the person sees now) and its NLA kept.
  ``override()`` is the context every step runs in: ``bpy.context.scene`` and ``view_layer`` are this scene's.
  ``close()`` removes the scene and every object, armature and action made in it.
* The scene and what it holds carry ``MARK``: Edit Mode toggles made in it push no undo step (rig_edit.edit_bones), and
  ``sweep()`` removes any left behind (a crash, an undo to a moment during a job), run when a job starts and after
  undo, redo or a file load.
"""

import contextlib
import re

import bpy

from . import edit_tool_hold, live_target

MARK = "angelo_work_scene"   # Also read by rig_edit.edit_bones (no undo step for a toggle in a work scene).
_live = set()                # Names of the work scenes of jobs still running.
_live_tokens = set()         # Tokens of the jobs still running (each job's actions and collections carry its token).
_rates = {}   # {work scene session_uid: the job's frame rate}: what ``scene_fps`` answers for a live work scene.


def _point_drivers_at(copy, rig):
    """A copied driver (the object's or its armature's) that reads the rig or its armature reads the copy instead:
    Blender remaps a copy's references to itself, not its armature's references to the object that owns it."""
    swap = {rig: copy, rig.data: copy.data}
    for owner in (copy, copy.data):
        ad = owner.animation_data
        for driver in (ad.drivers if ad is not None else ()):
            for var in driver.driver.variables:
                for target in var.targets:
                    if target.id in swap:
                        target.id = swap[target.id]


def scene_fps(scene):
    """The frame rate motion is timed at in ``scene``: a job's work scene answers the rate its job started with, kept
    as a value (a frame handler may set the scene's own mid-slice; r10 MUST 3); any other scene its own."""
    try:   # Only a work scene (MARK), by its session_uid: never reused, unlike a freed scene's address.
        rate = _rates.get(scene.session_uid) if scene.get(MARK) else None
    except ReferenceError:
        rate = None
    return rate if rate is not None else scene.render.fps / scene.render.fps_base


class Workspace:
    # By identity (live_target): held across time slices, read again each time, never a freed scene or layer.
    scene = live_target.SceneAttribute()

    @property
    def view_layer(self):
        """The work scene's one view layer, found again from the scene held by identity (None once it is gone)."""
        scene = self.scene
        return scene.view_layers[0] if scene is not None else None

    def __init__(self, scene):
        sweep()
        self.scene = bpy.data.scenes.new("Angelo motion work")
        self.scene[MARK] = True
        render, person = self.scene.render, scene.render
        render.fps, render.fps_base = person.fps, person.fps_base
        self.fps = person.fps / person.fps_base   # The job's rate as a value: an edit to every scene can't move it.
        self.rate = (person.fps, person.fps_base)   # Put back on the work scene at every slice (``override``).
        self.rate_disturbed = None   # The rate a frame handler set mid-slice, if one did (``_rate_kept``).
        self._rate_key = self.scene.session_uid
        _rates[self._rate_key] = self.fps
        self.scene.frame_start, self.scene.frame_end = scene.frame_start, scene.frame_end
        self.scene.frame_current = scene.frame_current
        self.scene.unit_settings.scale_length = scene.unit_settings.scale_length
        # Its first update makes its depsgraph an active one: evaluated poses are copied back to its objects (the
        # copies), so code that reads a pose after ``frame_set`` reads it here as it would in the person's scene.
        self.view_layer.update()
        self.made = []   # IDs to remove on close.
        self.collections = []   # Collections the job made (``own``): removed on close even with the scene gone.
        import uuid
        self.token = uuid.uuid4().hex
        # {session_uid: name} of the actions this job made (``override``), until one is handed over. By session_uid,
        # never the address: Blender gives a freed action's address to the next one made, so a job that removes one
        # and makes another in a slice would read the new one as old and leave it behind (2.2.0 freeze triage).
        self.owned = {}
        _live.add(self.scene.name)
        _live_tokens.add(self.token)

    def copy_rig(self, rig, values=None):
        """A copy of ``rig`` in this scene (its own armature data, so temporary bones never touch the person's), at
        the pose the person sees now, then ``values`` ({(data path, index): value}: ``rest_values`` or
        ``values_at``) set on it."""
        copy = rig.copy()
        from .motion_job_safety import own_copy
        copy.data = own_copy(rig.data)   # Never an override the job would write into (hardening r1 MUST 2).
        # Always posed (Rest Position plays rest matrices; motion_conditions refuses Rest/animated Pose Position).
        copy.data.pose_position = 'POSE'
        _point_drivers_at(copy, rig)   # Its drivers read the copy, never the person's rig (r12 MUST 4).
        for item in (copy, copy.data):
            item[MARK] = True
            self.made.append(item)
        if copy.animation_data is not None:
            copy.animation_data.action = None
        # Unparented where the rig is now: nothing of the person's (an animated root, a prop) evaluates for it.
        world, was_parented = rig.matrix_world.copy(), rig.parent is not None
        copy.parent, copy.matrix_world = None, world
        self.scene.collection.objects.link(copy)
        # On a parented rig, object-level transform curves are parent-local; never apply them in world space!
        filtered = ({k: v for k, v in values.items() if k[0] not in _OBJECT_COPY_PROPS}
                    if (was_parented and values) else (values or {}))
        apply_values(copy, filtered)
        self.view_layer.update()
        return copy

    def copy_reader_rig(self, rig):
        """Copy ``rig`` with its active Action bound, preserving a static parent frame in ``self.scene``."""
        copy = self.copy_rig(rig)
        if rig.parent is not None:
            try:
                p_world = (rig.parent.matrix_world.copy() if getattr(rig, "parent_type", "OBJECT") == 'OBJECT'
                           else rig.matrix_world @ rig.matrix_local.inverted())
            except (ValueError, AttributeError, TypeError):
                p_world = None
            if p_world is not None:
                carrier = bpy.data.objects.new(rig.name + "_parent", None)
                carrier.matrix_world = p_world
                self.link(carrier)
                copy.parent, copy.parent_type = carrier, 'OBJECT'
                copy.matrix_parent_inverse = rig.matrix_parent_inverse.copy()
                for prop in _OBJECT_COPY_PROPS:
                    val = getattr(rig, prop, None)
                    if val is not None:
                        setattr(copy, prop, val.copy() if hasattr(val, "copy") else val)
                self.view_layer.update()
        ad, real = copy.animation_data_create(), rig.animation_data
        if real is not None and real.action is not None:
            ad.action, ad.action_slot = real.action, real.action_slot
        return copy

    def own(self, collection):
        """A collection the job made, removed by ``close`` however the job ends (and by ``sweep`` after a crash)."""
        collection[MARK] = self.token
        self.collections.append(collection)
        return collection

    def link(self, obj):
        obj[MARK] = True
        self.made.append(obj)
        self.scene.collection.objects.link(obj)

    @contextlib.contextmanager
    def override(self):
        """The context a slice runs in: the work scene. Gone (removed with its file, or by the person) it raises, so
        the job's slice stops as an interruption (motion_steps.Slices: an error), never runs in no scene. Every action
        made during the slice is the job's (a slice runs alone on the main thread): registered by its exact ID as it
        ends (``owned``), the only actions the job may remove (2.2.0 ai-motion v6 review r4 MUST 3, r5 MUST 2; audit
        #294 P1)."""
        scene = self.scene
        if scene is None:
            raise RuntimeError("the job's work scene is gone")
        before = {a.session_uid for a in bpy.data.actions}
        render = scene.render   # The job's own rate, whatever an edit to every scene set meanwhile: anchors, staged
        if (render.fps, render.fps_base) != self.rate:   # keys and measures all read it here (r8 MUST 4).
            render.fps, render.fps_base = self.rate
        try:
            with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
                yield
        finally:
            self._rate_kept(scene)
            new = [a for a in bpy.data.actions if a.session_uid not in before]
            for action in self._made_here(new, scene):
                action[MARK] = self.token   # With the uid: a copy the person makes later is never the job's.
                self.owned[action.session_uid] = action.name

    def _rate_kept(self, scene):
        """A frame handler that set the work scene's rate during the slice: a driver reading it evaluated at another
        rate, so the job is refused at its next check (``motion_conditions.hold``, the runner's own failure path; r11
        MUST 3); the rate is put back. Never raised here, from a slice's cleanup."""
        try:
            render = scene.render
            if (render.fps, render.fps_base) != self.rate:   # The pair: 60/2 and 30/1 differ to a driver (r12).
                self.rate_disturbed = (render.fps, render.fps_base)
                render.fps, render.fps_base = self.rate
        except ReferenceError:
            pass

    def _made_here(self, actions, scene):
        """Of the actions new since a slice began (or the job's, at cleanup), the job's: those only the work scene's
        objects use (one the job made and hasn't attached yet is registered where it is made: ``adopt``), and nobody
        kept with a fake user. A frame change in a slice runs the person's own frame handlers, and one of those may
        key a prop of theirs, keep a copy of a clip with a fake user, or hold one unattached for later: those actions
        are theirs, never removed with the job's; and one of the job's that someone adopted since is theirs too
        (2.2.0 ai-motion v6 review r6 MUST 5, r7 MUST 2, r8 MUST 2). The job sets a fake user only at its hand-over,
        after its last slice."""
        if not actions:
            return []
        try:
            inside = {scene} if scene is not None else set()
            objects = list(scene.collection.all_objects) if scene is not None else []
        except ReferenceError:
            inside, objects = set(), []
        for obj in objects + [i for i in self.made if isinstance(i, bpy.types.Object)]:
            inside.add(obj)
            data = obj.data
            if data is not None:
                inside.add(data)
                keys = getattr(data, "shape_keys", None)
                if keys is not None:
                    inside.add(keys)
        inside.update(self.made)
        users = bpy.data.user_map(subset=actions)
        going = [a for a in actions if not a.use_fake_user and (users.get(a) or a.session_uid in self.owned)]
        while True:   # Another candidate counts as inside only while it goes too: one that stays (kept by someone)
            kept = [a for a in going   # keeps what it references, a custom property's action too (r10 MUST 1).
                    if not all(u in inside or u in going for u in users.get(a, ()))]
            if not kept:
                return going
            going = [a for a in going if a not in kept]

    def adopt(self, action):
        """``action``, just made by the job and not attached yet, is the job's (``_made_here``)."""
        action[MARK] = self.token
        self.owned[action.session_uid] = action.name
        return action

    def removable_actions(self):
        """The job's own actions that are still only the job's: what any cleanup (``close``, a rollback) removes."""
        return self._made_here(self.owned_actions(), self.scene)

    def mine(self, action):
        """Whether ``action`` is one this job made and still owns (the same ID, carrying this job's token)."""
        try:
            return action.session_uid in self.owned and action.get(MARK) == self.token
        except ReferenceError:
            return False

    def release(self, action):
        """``action`` is the person's now (handed over): never removed by this job, nor by a sweep."""
        self.owned.pop(action.session_uid, None)
        if action.get(MARK) is not None:
            del action[MARK]

    def own_again(self, action):
        """A hand-over that failed: ``action`` is the job's again."""
        action[MARK] = self.token
        self.owned[action.session_uid] = action.name

    def owned_actions(self):
        return [a for a in bpy.data.actions if self.mine(a)]

    def evaluated(self, obj):
        obj.update_tag()   # A custom property set from Python tags nothing by itself: its drivers must re-run.
        self.view_layer.update()
        return obj.evaluated_get(self.view_layer.depsgraph)

    def close(self):
        """Remove the scene and everything made in it (kept: an action handed to the person's rig)."""
        scene = self.scene   # None once it is gone: only what the job made is removed then.
        name = getattr(scene, "name", None)
        try:   # Anything still linked here is the job's (the person never links into a work scene).
            extra = [o for o in scene.collection.all_objects if o not in self.made] if scene is not None else []
            collections = list(scene.collection.children_recursive) if scene is not None else []
        except ReferenceError:
            extra, collections = [], []
        _remove_made(self.made + [o for o in extra] + [o.data for o in extra if isinstance(o.data, bpy.types.Armature)])
        self.made = []
        for collection in self.collections:   # With what's in them, found without the scene.
            remove_collection(collection)
        self.collections = []
        for collection in collections:
            try:
                bpy.data.collections.remove(collection)
            except ReferenceError:   # Removed already (by the job's own cleanup).
                pass
        # Exactly the job's own, and still only the job's: one a handler of the person's adopted since stays.
        for action in self._made_here(self.owned_actions(), scene):   # ``removable_actions``, scene read once.
            bpy.data.actions.remove(action)
        self.owned = {}
        try:
            if scene is not None:
                bpy.data.scenes.remove(scene)
        except ReferenceError:
            pass
        _live.discard(name)
        _live_tokens.discard(self.token)
        _rates.pop(self._rate_key, None)


_OBJECT_COPY_PROPS = (
    "location", "rotation_mode", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale",
    "delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale",
)
_TRANSFORM = re.compile(r'^pose\.bones\["(?:[^"\\]|\\.)*"\]\.(location|rotation_quaternion|rotation_euler|'
                        r'rotation_axis_angle|scale)$')
_REST = {"location": (0.0, 0.0, 0.0), "rotation_quaternion": (1.0, 0.0, 0.0, 0.0), "rotation_euler": (0.0, 0.0, 0.0),
         "rotation_axis_angle": (0.0, 0.0, 1.0, 0.0), "scale": (1.0, 1.0, 1.0)}


def _curves(rig):
    from .motion_layers import curves
    return curves(rig)   # Every layer's: the channels the rig's action keys anywhere get a rest value.


def _playing(rig):
    from .motion_layers import playing_curves
    # What plays: a muted or influence-0 layer, or a muted/empty curve, never seeds the copy (r4 MUST 1, AUD-AL-09).
    return playing_curves(rig)


def rest_values(rig):
    """{(data path, index): rest value} of every bone transform channel the rig's active action keys. A new motion
    starts from these and keys each one it doesn't move at its rest value (``key_constant``), so nothing of the
    previous action at the current frame (a squash, an offset, a raised finger) becomes a constant in the new one.
    Custom properties (IK/FK switches) keep the value they have now on the rig and its copy alike."""
    out = {}
    for curve in _curves(rig):
        match = _TRANSFORM.match(curve.data_path)
        if match and curve.array_index < len(_REST[match.group(1)]):
            out[(curve.data_path, curve.array_index)] = _REST[match.group(1)][curve.array_index]
    return out


def values_at(rig, frame):
    """{(data path, index): value} of every channel the rig's action plays at ``frame``."""
    return {(c.data_path, c.array_index): c.evaluate(frame) for c in _playing(rig)}


def apply_values(obj, values):
    """Set ``values`` ({(data path, index): value}) on ``obj``: transforms, constraint settings, custom properties."""
    for (path, index), value in values.items():
        owner, _, last = path.rpartition(".")
        try:
            if last.endswith("]") and "[" in last and not owner.endswith("]"):
                raise ValueError
            holder = obj.path_resolve(owner) if owner else obj
            current = getattr(holder, last)
            if hasattr(current, "__setitem__"):
                current[index] = value
            else:
                setattr(holder, last, type(current)(value) if isinstance(current, (bool, int)) else value)
        except (ValueError, AttributeError, TypeError):
            match = re.match(r'^(.*)\[(["\'])((?:(?!\2)[^\\]|\\.)*)\2\]$', path)   # A custom property.
            if match is None:
                continue
            try:
                holder = obj.path_resolve(match.group(1)) if match.group(1) else obj
                key = re.sub(r"\\(.)", r"\1", match.group(3))
                had = holder[key]
                holder[key] = type(had)(value) if isinstance(had, (bool, int)) else value
            except (ValueError, KeyError, TypeError, AttributeError):
                continue


def key_constant(rig, values, frame):
    """One key at ``frame`` for each channel of ``values`` the rig's active action doesn't key yet (constant)."""
    from . import anim_channels
    bag = anim_channels.absolute_channelbag(rig, ensure=True)   # Rest values are absolute: the bottom layer's.
    have = {(c.data_path, c.array_index) for c in bag.fcurves}
    added = 0
    for (path, index), value in values.items():
        if (path, index) in have:
            continue
        group = None
        match = re.match(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]', path)
        if match:
            name = re.sub(r"\\(.)", r"\1", match.group(1))
            group = bag.groups.get(name) or bag.groups.new(name)
        curve = bag.fcurves.new(path, index=index)
        if group is not None:
            curve.group = group
        curve.keyframe_points.insert(frame, value, options={'FAST'})
        added += 1
    return added


def _remove_made(items):
    """Objects first, then armatures nothing uses any more (each at most once; one already gone is skipped)."""
    objects, armatures = [], []
    for item in items:
        try:
            if isinstance(item, bpy.types.Object) and item not in objects:
                objects.append(item)
            elif isinstance(item, bpy.types.Armature) and item not in armatures:
                armatures.append(item)
        except ReferenceError:
            continue
    for obj in objects:
        try:
            data = obj.data
            bpy.data.objects.remove(obj)
            if isinstance(data, bpy.types.Armature) and data not in armatures and data.get(MARK):
                armatures.append(data)
        except ReferenceError:
            continue
    for data in armatures:
        try:
            if data.users == 0:
                bpy.data.armatures.remove(data)
        except ReferenceError:
            continue


def remove_collection(collection):
    """Remove a collection a job made, with every object in it (and their armatures and actions nothing else uses)."""
    try:
        objects = list(collection.all_objects)
    except ReferenceError:
        return
    for obj in objects:
        try:
            action = obj.animation_data.action if obj.animation_data else None
            data = obj.data
            bpy.data.objects.remove(obj)
            if isinstance(data, bpy.types.Armature) and data.users == 0:
                bpy.data.armatures.remove(data)
            if action is not None and action.users == 0 and not action.use_fake_user:
                bpy.data.actions.remove(action)
        except ReferenceError:
            continue
    try:
        bpy.data.collections.remove(collection)
    except ReferenceError:
        pass


def sweep():
    """Remove work scenes (and objects, armatures and actions marked as made in one) no running job owns."""
    stale = [s for s in bpy.data.scenes if s.get(MARK) and s.name not in _live]
    if not stale:
        _sweep_leftovers()
        return 0
    owned = {o.name for s in bpy.data.scenes if s.name in _live for o in s.collection.all_objects}
    for scene in stale:
        try:
            bpy.data.scenes.remove(scene)
        except (ReferenceError, RuntimeError):
            continue
    for obj in [o for o in bpy.data.objects if o.get(MARK) and o.name not in owned and not o.users_scene]:
        data = obj.data
        bpy.data.objects.remove(obj)
        if isinstance(data, bpy.types.Armature) and data.get(MARK) and data.users == 0:
            bpy.data.armatures.remove(data)
    _sweep_leftovers()
    return len(stale)


def _sweep_leftovers():
    """A job's collections and actions no running job owns (a crash or a quit wrote them with the file): removed. An
    action only when nothing holds it (a copy the person made of one, and kept, carries the token too)."""
    for collection in [c for c in bpy.data.collections if c.get(MARK) and c.get(MARK) not in _live_tokens]:
        remove_collection(collection)
    for action in [a for a in bpy.data.actions if isinstance(a.get(MARK), str) and a.get(MARK) not in _live_tokens
                   and a.users == 0]:
        bpy.data.actions.remove(action)


@bpy.app.handlers.persistent   # Blender drops the others before load_post runs: the sweep of a file a crash or a quit
def _deferred_sweep(*_args):    # saved a work scene in would never run, nor any undo's after one File > Open.
    # Never change data inside an undo or load handler: a timer does it right after.
    if not bpy.app.timers.is_registered(_sweep_timer):
        bpy.app.timers.register(_sweep_timer, first_interval=0.0)
    if _sweep_timer not in _queued:   # Every one queued, so unregister drops each (a reload makes another).
        _queued.append(_sweep_timer)


_queued = globals().get("_queued", [])   # Kept across importlib.reload (the same namespace).


def _sweep_now():
    sweep()
    return None


# Removing scenes and objects waits while the person's own operation is in progress (edit_tool_hold.guarded).
_sweep_timer = edit_tool_hold.guarded(_sweep_now)


_HANDLERS = (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post, bpy.app.handlers.load_post)


def register():   # Idempotent, a reloaded copy replaced (app_hooks).
    from . import app_hooks
    for handlers in _HANDLERS:
        app_hooks.add_handler(handlers, _deferred_sweep)


def unregister():   # The sweep a handler queued goes too: none runs after the add-on is gone.
    from . import app_hooks
    for handlers in _HANDLERS:
        app_hooks.remove_handler(handlers, _deferred_sweep)
    for timer in _queued + [_sweep_timer]:
        app_hooks.remove_timer(bpy.app.timers, timer)
    _queued.clear()
