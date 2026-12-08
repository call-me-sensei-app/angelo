# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout by hand: the selected meshes unwrapped and packed for one texture set (doc/angelo/uv_layout.rst).

One operator with Blender's dialog (also runs via EXEC_DEFAULT for the agent's uv_layout operation). Confirmed in its
dialog, it hands the layout to ``angelo.uv_layout_run``, running each pack as Pack Islands' own job (``uv_layout_job``)
so the UI keeps drawing and Esc stops and restores the meshes. ``cancel`` and ``unregister`` end active runs the same
way; quitting puts nothing back (quit.blend already holds exit state). Reached from the chat bar's + menu and F3.
"""

import json
import logging

import bpy

from . import (edit_tool_hold, live_target, uv_layout, uv_layout_context, uv_layout_job, uv_layout_ops,
               uv_layout_refusals, uv_layout_snapshot)
from .ui_text import iface_, join, n_, plural_

NAVIGATION = frozenset({"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM",
                        "MOUSEROTATE", "MOUSEMOVE", "INBETWEEN_MOUSEMOVE", "NDOF_MOTION"})

LOG = logging.getLogger(__name__)
FILE_GONE = "UV Layout ended: its scene was closed or removed"   # i18n: the log's line for a drain that lost its scene
NOT_STARTED = "UV Layout could not start"   # i18n: the log's line (Layout.error) for a run Blender never held
TITLE = n_("UV Layout")
WHY = n_("Unwrap and pack the selection for one texture, at a texel density")
MARGIN_LOWERED = n_("Margin lowered to {mips} mip levels so {islands} islands fit; raise the texture size to keep "
                    "{wanted}")
TOO_LITTLE_ROOM = n_("Padding leaves the {islands} islands only {percent}% of the texture: lower Mip Levels Kept, "
                     "use a larger texture or set a Texel Density")


class ANGELO_OT_uv_layout(bpy.types.Operator):
    bl_idname = "angelo.uv_layout"
    bl_label = TITLE
    bl_description = WHY
    bl_options = {"REGISTER"}   # The Undo step is angelo.uv_layout_run's by hand, the program's for the agent.

    texture_size: bpy.props.EnumProperty(name="Texture", default="2048", items=[
        (str(2 ** p), "%d px" % 2 ** p, "") for p in range(8, 14)])
    use_density: bpy.props.BoolProperty(name="Texel Density", default=False,
                                        description="Keep this many pixels per metre, using more UDIM tiles if needed")
    density: bpy.props.FloatProperty(name="Pixels per Metre", default=1024.0, min=1.0, max=1e6)
    mips: bpy.props.IntProperty(name="Mip Levels Kept", default=4, min=0, max=13, options={"SKIP_SAVE"},
                                description="Islands stay apart down to this mip level (padding 2^n px)")
    unwrap: bpy.props.EnumProperty(name="Unwrap", default="KEEP", items=(
        ("KEEP", n_("Keep UVs"), ""), ("SEAMS", n_("From Seams"), ""), ("SMART", n_("Smart Project"), "")))
    stack: bpy.props.BoolProperty(name="Stack Identical Parts", default=False)
    mirrored: bpy.props.BoolProperty(name="Include Mirrored", default=False)
    group_by: bpy.props.EnumProperty(name="Tile per", default="NONE", items=(
        ("NONE", n_("Nothing"), ""), ("MATERIAL", n_("Material"), ""), ("OBJECT", n_("Object"), "")))
    search: bpy.props.IntProperty(name="Search", default=0, min=0, max=256,
                                  description="Extra layouts the packer tries; the tightest is kept")
    packer: bpy.props.EnumProperty(name="Packer", default="QUALITY", items=(
        ("QUALITY", n_("Quality"), n_("Islands packed by their shapes: the tightest layout")),
        ("FAST", n_("Fast"), n_("Islands packed by their boxes: far quicker, with more empty space"))))

    @classmethod
    def poll(cls, context):
        meshes = list(context.selected_objects) + [context.active_object]
        return any(o is not None and o.type == "MESH" for o in meshes) and context.mode in {"OBJECT", "EDIT_MESH"}

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        objects = [o for o in context.selected_objects if o.type == "MESH"]
        active = context.active_object
        if active is not None and active.type == "MESH" and active not in objects:
            objects.insert(0, active)   # The staged target of the uv_layout operation, selected or not.
        spec = uv_layout_ops.to_layout({name: getattr(self, name) for name in uv_layout_ops.NAMES   # mips only when
                                        if name != "mips" or self.properties.is_property_set("mips")})   # set.
        if self.options.is_invoke:   # By hand: run as jobs, so the interface keeps working.
            started = bpy.ops.angelo.uv_layout_run("INVOKE_DEFAULT", spec=json.dumps(spec),
                                                   objects=json.dumps([o.name for o in objects]))
            # The runner is the modal one; this dialog is done either way.
            return {"FINISHED"} if started & {"RUNNING_MODAL", "FINISHED"} else {"CANCELLED"}
        opened, layer, give_back = {}, context.view_layer, None
        viewport = uv_layout_context.viewport(context, layer)
        scene_ref, layer_ref = live_target.scene_ref(context.scene), live_target.view_layer_ref(layer)
        confined, refusal = uv_layout_snapshot.is_confined(), None
        try:
            if not objects:
                raise uv_layout_refusals.Refusal(uv_layout_refusals.NO_MESH)
            uv_layout.require_clean_edit_context(objects, layer, viewport=viewport)
            give_back = uv_layout_context.take_active(layer, objects)
            active = layer.objects.active
            if _needs_edit_entry(active):
                if confined:
                    uv_layout.require_clean_edit_context([], layer, include_hidden=True, include_shared_data=True)
                opened = _enter_edit(layer)
            objects = uv_layout.require_edit_ready(objects)
            with uv_layout_context.native(layer, objects):
                receipt = uv_layout.run(objects, spec)
        except ValueError as error:
            refusal = error
        finally:
            cleanup_error = _leave_edit(opened, scene_ref(), layer_ref, allow_stock=confined)
            uv_layout_context.give_back(layer_ref(), give_back)
        if refusal is not None:
            self.report({"ERROR"}, uv_layout_refusals.text(refusal))
            if cleanup_error is not None:
                self.report({"WARNING"}, cleanup_error)
            return {"CANCELLED"}
        if cleanup_error is not None:
            self.report({"ERROR"}, uv_layout_snapshot.late_exit_report(cleanup_error))
            return {"CANCELLED"}
        self.report(*_finish_report(receipt))
        return {"FINISHED"}


def _finish_report(receipt):
    """The finished layout as the person reads it: its summary, or, when padding left the islands too little room
    (doc/angelo/uv_layout.rst, "Too little room"), a warning naming the fixes. A banner in Director's top bar too."""
    room = receipt.get("room")
    if room and room["too_little"]:
        return {"WARNING"}, iface_(TOO_LITTLE_ROOM, islands=receipt["islands"], percent=round(room["share"] * 100, 1))
    lowered = receipt.get("margin_lowered")
    if lowered:   # Never lowered silently.
        return {"WARNING"}, iface_(MARGIN_LOWERED, mips=lowered["to"], islands=receipt["islands"],
                                   wanted=lowered["from"])
    return {"INFO"}, _summary(receipt)


def _summary(receipt):
    density = receipt["density_px_per_m"]
    return join([plural_(receipt["islands"], "{count} island", "{count} islands"),
                 plural_(len(receipt["tiles"]), "{count} tile", "{count} tiles"),
                 iface_("{efficiency}% covered", efficiency=round(receipt["efficiency"] * 100)),
                 iface_("{low}-{high} px/m", low=round(density["low"]), high=round(density["high"]))])


def _needs_edit_entry(active):
    """Whether ``active`` is a mesh needing Blender's native transition into Edit Mode (Object/Sculpt/Paint, not
    already editing and not an Alt+D duplicate of a mesh datablock already in Edit Mode)."""
    return (active is not None and active.type == "MESH" and active.mode != "EDIT"
            and not getattr(getattr(active, "data", None), "is_editmode", False))


class ANGELO_OT_uv_layout_run(bpy.types.Operator):
    """UV Layout's packs as Pack Islands' jobs (uv_layout_job); Esc stops and restores meshes."""
    bl_idname = "angelo.uv_layout_run"
    bl_label = TITLE
    bl_description = ""   # Internal: no button shows it, so no tooltip.
    bl_options = {"UNDO", "INTERNAL", "LOCK_BYPASS"}   # Modal runs while UV_PACK locks UI so Esc reaches it.

    spec: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    objects: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        if context.window_manager.is_interface_locked:   # Never touch a mesh while a job locks the interface.
            self.report({"ERROR"}, iface_("Waits for a running job to finish first"))
            return {"CANCELLED"}
        names = json.loads(self.objects or "[]")
        layer = context.view_layer
        shown = layer.objects   # In its view layer, never the file's object of that name.
        objects = [o for n in names if (o := shown.get(n)) is not None and o.type == "MESH"]
        self._opened, self._faulted, self._give_back = {}, False, None
        self._scene_ref, self._layer_ref = live_target.scene_ref(context.scene), live_target.view_layer_ref(layer)
        viewport, confined = uv_layout_context.viewport(context, layer), uv_layout_snapshot.is_confined()
        try:
            if not objects:
                raise uv_layout_refusals.Refusal(uv_layout_refusals.NO_MESH)
            uv_layout.require_clean_edit_context(objects, layer, viewport=viewport)
            self._give_back = uv_layout_context.take_active(layer, objects)
            active = layer.objects.active
            if _needs_edit_entry(active):
                if confined:
                    uv_layout.require_clean_edit_context([], layer, include_hidden=True, include_shared_data=True)
                self._opened = _enter_edit(
                    layer, lambda: uv_layout_context.enter_edit(layer, objects, self._give_back))
            objects = uv_layout.require_edit_ready(objects)
            with uv_layout_context.native(layer, objects):
                self._layout = uv_layout_job.Layout(objects, json.loads(self.spec))
        except ValueError as error:
            self._end(context)
            self.report({"ERROR"}, uv_layout_refusals.text(error))
            return {"CANCELLED"}
        except Exception:
            self._end(context)
            raise
        self._timer = context.window_manager.event_timer_add(0.1, window=context.window)
        try:   # Tracked before Blender holds the run: a failure here leaves no handler on a cancelled operator.
            self._run = _Run(self._layout, self._timer, context.window, context.view_layer, self._opened)
        except Exception:
            context.window_manager.event_timer_remove(self._timer)
            self._layout.abandon(NOT_STARTED, restore=True)
            self._end(context)
            raise
        self._run.give_back = self._give_back   # A drain gives it back too (window closed, add-on disabled).
        _running.append(self._run)
        context.window_manager.modal_handler_add(self)
        self._show(context, 0.0)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        """Each event in the run's own scene and view layer with its own meshes (``_Run``; W-20 r2 MUST-2)."""
        run = self._run
        scene, layer = run.scene_ref(), run.view_layer_ref()
        if scene is None or layer is None:
            if run in _running:
                _running.remove(run)
            context.window_manager.event_timer_remove(self._timer)
            context.workspace.status_text_set(None)
            if scene is None:   # Its scene was deleted: nothing of it left to touch.
                self._layout.forget(FILE_GONE)
            else:   # Only its view layer went: stopped and put back in the scene as a cancelled run is (W-20 r1 MUST-2).
                _Drain(run).start()
            return {"CANCELLED"}
        with uv_layout_context.native(layer, self._layout.objects):
            if event.type == "ESC" and event.value == "PRESS":
                self._layout.stop(scene)
                return {"RUNNING_MODAL"}
            if event.type != "TIMER":
                return {"PASS_THROUGH"} if event.type in NAVIGATION else {"RUNNING_MODAL"}
            if edit_tool_hold.running():   # The person's operation in another window: the layout's mesh waits.
                edit_tool_hold.note_waiting()
                return {"RUNNING_MODAL"}
            try:
                state, fraction = self._layout.advance(scene, context.window_manager.is_interface_locked)
            except Exception as error:   # Never left running half way, as the job runner ends one:
                reason = str(error) or type(error).__name__
                # first the layout fails: the next advance puts the meshes back once no pack runs;
                if not self._faulted:
                    self._faulted = True
                    self._layout.fail(scene, reason)
                    return {"RUNNING_MODAL"}
                if context.window_manager.is_interface_locked:   # again: at once, but never while a job locks the
                    return {"RUNNING_MODAL"}                     # interface.
                try:
                    self._layout.abandon(reason, restore=True)
                except Exception:
                    pass
                state, fraction = "FAILED", 1.0
            if state == "PACKING":
                self._show(context, fraction)
                return {"RUNNING_MODAL"}
            context.window_manager.event_timer_remove(self._timer)
            cleanup_error = self._end(context)
            if state == "DONE":
                if isinstance(cleanup_error, str):
                    self.report({"ERROR"}, uv_layout_snapshot.late_exit_report(cleanup_error))
                    return {"CANCELLED"}
                self.report(*_finish_report(self._layout.receipt))
                return {"FINISHED"}
            if state == "STOPPED":
                self.report({"WARNING"}, iface_("UV Layout stopped: the meshes are as they were"))
                if isinstance(cleanup_error, str):
                    self.report({"WARNING"}, cleanup_error)
            else:
                layout = self._layout   # A refusal in the person's language, unless meshes stayed changed (named).
                translated = layout.failure is not None and not layout.unrestored
                self.report({"ERROR"}, uv_layout_refusals.text(layout.failure) if translated else layout.error)
                if translated and layout.cleanup:   # The refusal first; the settings that could not go back after it.
                    self.report({"WARNING"}, layout.cleanup)
                if isinstance(cleanup_error, str):
                    self.report({"WARNING"}, cleanup_error)
            return {"CANCELLED"}

    def cancel(self, context):
        """Blender ends the run itself (window closed, file load): stop via ``_Drain`` on an app timer (not on quit)."""
        run = getattr(self, "_run", None)
        if run not in _running:   # Already ended (unregister's sweep): never a second drain on an ended layout.
            return
        _running.remove(run)
        try:
            context.window_manager.event_timer_remove(self._timer)
        except Exception:   # Freed with its window already.
            pass
        try:
            context.workspace.status_text_set(None)
        except Exception:
            pass
        if not _exiting:
            _Drain(run).start()

    def _show(self, context, fraction):
        layout = getattr(self, "_layout", None)
        text = iface_("UV Layout: tile {done} of {tiles}, {percent}% (Esc to stop)",
                      done=min(layout.done + 1, layout.tiles) if layout else 1, tiles=layout.tiles if layout else 1,
                      percent=round(fraction * 100))
        context.workspace.status_text_set(text)

    def _end(self, context):
        run = getattr(self, "_run", None)
        cleanup_error = None
        if run in _running:
            _running.remove(run)
            cleanup_error = _leave_edit(run.opened_sessions, run.scene_ref(), run.view_layer_ref)
            layer = run.view_layer_ref()
        else:
            if self._opened:   # Invoke failed before Blender held the run: exit only sessions opened here.
                cleanup_error = _leave_edit(self._opened, self._scene_ref(), self._layer_ref)
            layer = self._layer_ref()
        context.workspace.status_text_set(None)
        uv_layout_context.give_back(layer, getattr(self, "_give_back", None))   # The person's active object.
        return cleanup_error


def _enter_edit(view_layer, enter=None):
    """Enter Edit Mode from Object Mode, returning ``{session_uid: edit_lifetime}`` for sessions opened here."""
    before = {o.session_uid for o in uv_layout_snapshot.edit_mode_meshes(view_layer, include_hidden=True)}
    bpy.ops.object.mode_set(mode="EDIT") if enter is None else enter()
    return {o.session_uid: life
            for o in uv_layout_snapshot.edit_mode_meshes(view_layer, include_hidden=True)
            if o.session_uid not in before and (life := uv_layout_snapshot.edit_lifetime(o)) is not None}


class _Run:
    """Plain-Python record of a modal run (held by identity at ``invoke``) for ``unregister`` and ``_Drain``."""

    def __init__(self, layout, timer, window, view_layer, opened_sessions):
        self.layout, self.timer = layout, timer
        self.window_ref = live_target.window_ref(window)
        self.scene_ref = live_target.scene_ref(view_layer.id_data)
        self.view_layer_ref = live_target.view_layer_ref(view_layer)
        self.opened_sessions = dict(opened_sessions)


_running = []   # Runs still modal (``_Run``): disabling the add-on frees them without ``cancel``.
_exiting = False   # Blender is quitting (``_exit_pre``): nothing is put back.


@bpy.app.handlers.persistent
def _exit_pre(*_args):
    global _exiting
    _exiting = True


def _leave_edit(opened_sessions, scene, view_layer_ref, *, allow_stock=False):
    """Exit sessions opened here via ``uv_layout_snapshot``; if the launch view layer was removed and every remaining
    layer excludes a still-owned mesh (W-20 r2 MUST-2), use ``uv_layout_context.leave_elsewhere``."""
    err = uv_layout_snapshot.leave_edit_sessions(opened_sessions, scene, view_layer_ref, LOG, allow_stock=allow_stock)
    if err is not None and not allow_stock and scene is not None and view_layer_ref and view_layer_ref() is None:
        left = [o for o in bpy.data.objects if o.session_uid in opened_sessions and o.mode == "EDIT"
                and (opened_sessions[o.session_uid] is None
                     or uv_layout_snapshot.edit_lifetime(o) in (None, opened_sessions[o.session_uid]))]
        if left:
            uv_layout_context.leave_elsewhere(left)
            if not any(o.mode == "EDIT" for o in left):
                return None
    return err


_draining = []   # Layouts a cancelled run is still putting back; empty once each has ended.


class _Drain:
    """Drives a cancelled run's layout to completion on a persistent app timer (under ``edit_tool_hold.guarded``),
    restoring UVs and Object Mode for opened sessions in the originating scene without depending on the timer's window."""

    def __init__(self, run):
        self.layout, self.scene_ref, self.view_layer_ref = run.layout, run.scene_ref, run.view_layer_ref
        self.opened_sessions = dict(run.opened_sessions)
        self.give_back = getattr(run, "give_back", None)   # The person's active object (uv_layout_context).
        self.stopped = self.faulted = False
        self.timer = None

    def start(self):
        """Register the guarded persistent drain timer without touching scene data inside ``cancel``."""
        _draining.append(self)
        # Through the one gate for Angelo's main-thread work (waiting=True names it in the status bar).
        self.timer = edit_tool_hold.guarded(self.step, waiting=True)
        bpy.app.timers.register(self.timer, first_interval=0.0, persistent=True)

    def _stop(self, scene):
        self.stopped = True
        try:
            self.layout.stop(scene)
        except Exception as error:   # Stopping the job failed: it ends failed, its meshes still put back.
            self.faulted = True
            self.layout.fail(scene, str(error) or type(error).__name__)

    def step(self):
        layout, locked, scene = self.layout, bpy.context.window_manager.is_interface_locked, self.scene_ref()
        if scene is None:
            layout.forget(FILE_GONE)
            return self._ended("FAILED")
        if not self.stopped:
            self._stop(scene)
            return 0.1
        try:
            state, _fraction = layout.advance(scene, locked)
        except Exception as error:   # As the modal ends one: failed, then put back once no pack runs.
            reason = str(error) or type(error).__name__
            if not self.faulted:
                self.faulted = True
                layout.fail(scene, reason)
                return 0.1
            if locked:
                return 0.1
            try:
                layout.abandon(reason, restore=True)
            except Exception:
                pass
            state = "FAILED"
        if state == "PACKING":
            return 0.1
        _leave_edit(self.opened_sessions, scene, self.view_layer_ref)
        self._give_back_active()
        return self._ended(state)

    def end_now(self):
        """Disable-time drain: stop and finish immediately if nothing packs, else keep its timer running."""
        scene = self.scene_ref()
        if scene is not None:
            if not self.stopped:
                self._stop(scene)
            locked = bpy.context.window_manager.is_interface_locked
            try:
                state, _fraction = self.layout.advance(scene, locked)
            except Exception as error:
                if locked:
                    return False
                self.layout.abandon(str(error) or type(error).__name__, restore=True)
                state = "FAILED"
            if state == "PACKING":
                return False
            _leave_edit(self.opened_sessions, scene, self.view_layer_ref)
            self._give_back_active()
        else:
            self.layout.forget(FILE_GONE)
            state = "FAILED"
        if self.timer is not None and bpy.app.timers.is_registered(self.timer):
            bpy.app.timers.unregister(self.timer)
        self._ended(state)
        return True

    def _give_back_active(self):
        if self.give_back is None:
            return
        original = self.view_layer_ref()   # The borrowed active object goes back only there (W-20 review r4 MUST-3).
        if original is not None:
            uv_layout_context.give_back(original, self.give_back)

    def _ended(self, state):
        if self in _draining:
            _draining.remove(self)
        quiet = state in ("STOPPED", "DONE") and not self.layout.unrestored   # Put back as Esc does: nothing to say.
        detail = ": %s" % self.layout.error if self.layout.error else ""
        if quiet:
            LOG.info("UV Layout ended by Blender: %s%s", state, detail)
        else:   # A failure or a layout not fully put back: the log says so.
            LOG.warning("UV Layout ended by Blender: %s%s", state, detail)
        return None


def _end_running():
    """End modal runs at add-on disable (``WM_operator_handlers_clear`` skips ``cancel``), draining immediately or on a timer."""
    for run in list(_running):
        _running.remove(run)
        window = run.window_ref()
        try:
            if window is not None:
                bpy.context.window_manager.event_timer_remove(run.timer)
                window.workspace.status_text_set(None)
        except Exception:
            LOG.exception("UV Layout: a running layout's timer could not be removed at disable")
        drain = _Drain(run)
        try:
            if not drain.end_now():
                drain.start()   # A pack job still runs: its timer ends the layout once the job does.
        except Exception:
            LOG.exception("UV Layout: a running layout could not end at disable")


CLASSES = (ANGELO_OT_uv_layout, ANGELO_OT_uv_layout_run)


def register():
    from . import chat_destinations
    if _exit_pre not in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.append(_exit_pre)
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "uv_layout", TITLE, WHY, glyph="uv_layout", order=47, section=n_("Model"),
        operator=ANGELO_OT_uv_layout.bl_idname, owner="uv_layout_ui", opens="dialog"))


def unregister():
    from . import chat_destinations
    if _exit_pre in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(_exit_pre)
    if not _exiting:   # Quitting puts nothing back (``cancel``): the screens are gone and quit.blend is written.
        _end_running()
        for drain in list(_draining):   # Disabled while a cancelled layout is put back: end what can end now.
            try:
                drain.end_now()
            except Exception:   # Never stops the add-on unregistering; the drain's timer, if kept, still ends it.
                LOG.exception("UV Layout: a cancelled layout could not end at disable")
    chat_destinations.unregister("uv_layout")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
