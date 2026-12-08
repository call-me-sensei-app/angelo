# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Quick Helpers wheel, owned by the window, area and region that opened it."""

import math
import time
from types import SimpleNamespace

import bpy
from bpy.types import Operator

from . import agent_tool_scope, app_hooks, helper_wheel_draw, helper_wheel_layout as layout, helper_wheel_spec as spec
from . import input_policy, live_windows, ui_tokens as tk
from .helpers_reports import refusal_text
from .helpers_spec import HelperError
from .ui_text import iface_, list_join, tip_

_sessions = {}
_NUMBERS = ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT")
_MOVES = frozenset({"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"})


def _operator(idname):
    module, name = idname.split(".")
    return getattr(getattr(bpy.ops, module), name)


def _reason(context, choice):
    if choice.wheel is not None:
        return None, None
    try:
        if not _operator(choice.operator).poll():
            raise HelperError("helper_context")
        if choice.operator.startswith("angelo."):
            from .helpers_ui import wheel_preflight
            wheel_preflight(context, choice.operator, dict(choice.properties))
        else:
            # Blender owns these operators. Their RNA poll checks mode and editor,
            # and their wheel shortcuts also require a source selection.
            selected = context.selected_objects
            if not spec.satisfied(choice.needs, len(selected), context.active_object in selected):
                return choice.needs, iface_(spec.REASONS[choice.needs])
    except HelperError as error:
        return str(error), refusal_text(error)
    except (AttributeError, RuntimeError, KeyError):
        return "helper_context", refusal_text(HelperError("helper_context"))
    return None, None


def _hint(state):
    if state["layout"] == "refusal":
        return iface_(spec.TOO_SMALL), "reason"
    index = state["hover"]
    if index is None:
        return iface_(spec.COMPACT_HOW if state["layout"] == "compact" else spec.HOW), "how"
    choice = spec.WHEELS[state["wheel"]].choices[index]
    why = state["refusals"][index]
    if why is not None:
        return why, "reason"
    if choice.wheel is not None:
        inner = list_join(iface_(c.label) for c in spec.WHEELS[choice.wheel].choices)
        return iface_(spec.OPENS, choices=inner), "does"
    if choice.hint:
        return iface_(choice.hint), "does"
    return tip_(_operator(choice.operator).get_rna_type().description), "does"


def _target(context, event):
    area, region = context.area, context.region
    if area is not None and area.type == 'VIEW_3D' and region is not None and region.type == 'WINDOW':
        point = event.mouse_x - region.x, event.mouse_y - region.y
        if 0 <= point[0] < region.width and 0 <= point[1] < region.height:
            return area, region, point, False
    area = live_windows.largest_area(context.window)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area is not None else None
    if region is None:
        return None
    return area, region, (region.width / 2, region.height / 2), True


def _over_view(event, area, region):
    if event.type not in input_policy.POINTER_EVENTS:
        # The invoking key's release also uses its window coordinates.
        event = SimpleNamespace(type='MOUSEMOVE', mouse_x=event.mouse_x, mouse_y=event.mouse_y)
    return input_policy.over_region(event, area, region)


class _Wheel:
    """Resources and values for one modal invocation. RNA owners are looked up again after layout changes."""

    def __init__(self, context, area, region, centre, wheel, sticky, key, entered):
        from .card_view import View
        self.view = View()
        self.window = context.window.as_pointer()
        self.screen = context.window.screen.as_pointer()
        self.scene = context.window.scene.as_pointer()
        self.view_layer = context.window.view_layer.as_pointer()
        self.area, self.region = area.as_pointer(), region.as_pointer()
        self.bounds = layout.safe_bounds(area, region)
        self.region_rect = (region.x, region.y, region.width, region.height)
        self.entered = entered
        self.handler = None
        self.closed = False
        # Keep the exact callable used to register the timer for removal.
        self.timer = self.animate
        self.state = {"wheel": wheel, "stack": [], "centre": centre, "hover": None, "aim": None,
                      "sticky": sticky, "key": key, "keyboard": False}

    def owner(self, manager):
        window = live_windows.find(manager, live_windows.Address(self.window))   # Held by address (as_pointer).
        if (window is None or window.screen.as_pointer() != self.screen or
                window.scene.as_pointer() != self.scene or window.view_layer.as_pointer() != self.view_layer):
            return None
        area = next((a for a in live_windows.areas(window) if a.as_pointer() == self.area and a.type == 'VIEW_3D'), None)
        if area is not None:
            for region in area.regions:
                if region.as_pointer() == self.region and region.type == 'WINDOW':
                    return window, area, region
        return None

    def fits_owner(self, area, region):
        return self.region_rect == (region.x, region.y, region.width, region.height) and \
            self.bounds == layout.safe_bounds(area, region)

    def measure(self, label, size):
        return self.view.measure(iface_(label), size, self.view._font)

    def place(self, context, area, region):
        state = self.state
        scale = context.preferences.system.ui_scale
        wheel = spec.WHEELS[state["wheel"]]
        fit = layout.place(wheel, state["centre"], scale, self.measure, self.bounds)
        if fit is None:
            return False
        state.update(fit, opened=time.monotonic(), aim=None)
        with context.temp_override(area=area, region=region):
            reasons = [_reason(context, choice) for choice in wheel.choices]
        state["reasons"] = [code for code, _ in reasons]
        state["refusals"] = [text for _, text in reasons]
        state["enabled"] = [code is None and fit["layout"] != "refusal" for code, _ in reasons]
        self.hint()
        area.tag_redraw()
        return True

    def hint(self):
        state = self.state
        state["hint"], state["hint_kind"] = _hint(state)
        state["hint_plan"] = helper_wheel_draw.hint_box(self.view, state)

    def draw(self):
        context = bpy.context
        if self.closed or context.window is None or context.area is None or context.region is None:
            return
        if (context.window.as_pointer(), context.area.as_pointer(), context.region.as_pointer()) != \
                (self.window, self.area, self.region) or not self.fits_owner(context.area, context.region):
            return
        import gpu
        try:
            with tk.themed():
                helper_wheel_draw.paint(self.view, self.state)
        finally:
            gpu.state.blend_set('NONE')

    def animate(self):
        owner = self.owner(bpy.context.window_manager)
        if owner is None or not self.fits_owner(*owner[1:]):
            self.close(owner, from_timer=True)
            return None
        if helper_wheel_draw.appear(self.state) < 1.0:
            owner[1].tag_redraw()
            return 0.016
        # Keep watching the owning context, including while no input arrives there.
        if not self.state.get("settled"):
            self.state["settled"] = True
            owner[1].tag_redraw()
        return 0.125

    def close(self, owner=None, *, from_timer=False):
        if self.closed:
            return
        self.closed = True
        if _sessions.get(self.window) is self:
            del _sessions[self.window]
        if self.handler is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handler, 'WINDOW')
            self.handler = None
        if not from_timer and bpy.app.timers.is_registered(self.timer):
            bpy.app.timers.unregister(self.timer)
        owner = owner or self.owner(bpy.context.window_manager)
        if owner is not None:
            owner[1].tag_redraw()


class ANGELO_OT_helper_wheel(Operator):
    bl_idname = "angelo.helper_wheel"
    bl_label = "Quick Helpers"
    bl_description = "A wheel of everyday helpers: set down, origin, line up, tidy, mirror, modifiers, organize"
    bl_options = set()   # A holding tool (input_policy.HOLDING_TOOLS).

    wheel: bpy.props.StringProperty(name="Wheel", default=spec.ROOT, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return live_windows.largest_area(context.window) is not None

    def invoke(self, context, event):
        if agent_tool_scope.agent_acting():
            return {'CANCELLED'}
        target = _target(context, event)
        if target is None or self.wheel not in spec.WHEELS:
            return {'CANCELLED'}
        area, region, centre, sticky = target
        key = event.type if not sticky and event.value == 'PRESS' else None
        session = _Wheel(context, area, region, centre, self.wheel, sticky, key, _over_view(event, area, region))
        if not session.place(context, area, region):
            self.report({'WARNING'}, iface_(spec.TOO_SMALL))
            return {'CANCELLED'}
        previous = _sessions.get(session.window)
        if previous is not None:
            previous.close()
        self._session = _sessions[session.window] = session
        session.handler = bpy.types.SpaceView3D.draw_handler_add(session.draw, (), 'WINDOW', 'POST_PIXEL')
        context.window_manager.modal_handler_add(self)
        bpy.app.timers.register(session.timer, first_interval=0.0)
        return {'RUNNING_MODAL'}

    def _switch(self, context, owner, wheel_id=None):
        session = self._session
        state = session.state
        if wheel_id is None:
            state["wheel"] = state["stack"].pop()
        else:
            state["stack"].append(state["wheel"])
            state["wheel"] = wheel_id
        state.update(hover=0 if state["keyboard"] else None, sticky=True, settled=False)
        if session.place(context, *owner[1:]):
            return {'RUNNING_MODAL'}
        session.close(owner)
        self.report({'WARNING'}, iface_(spec.TOO_SMALL))
        return {'CANCELLED'}

    def _back(self, context, owner):
        session = self._session
        if session.state["stack"]:
            return self._switch(context, owner)
        session.close(owner)
        return {'CANCELLED'}

    def _choose(self, context, owner, index):
        session = self._session
        state = session.state
        wheel = spec.WHEELS[state["wheel"]]
        if index is None or index >= len(wheel.choices) or state["layout"] == "refusal":
            return {'RUNNING_MODAL'}
        choice = wheel.choices[index]
        _window, area, region = owner
        with context.temp_override(area=area, region=region):
            reason, text = _reason(context, choice)
            state["reasons"][index], state["refusals"][index] = reason, text
            state["enabled"][index] = reason is None
            if reason is not None:
                state["hover"] = index
                session.hint()
                area.tag_redraw()
                return {'RUNNING_MODAL'}
            if choice.wheel is not None:
                return self._switch(context, owner, choice.wheel)
            session.close(owner)
            try:
                # A Python caller has to opt in to pushing the chosen operator's Undo step.
                _operator(choice.operator)('INVOKE_DEFAULT', True, **dict(choice.properties))
            except RuntimeError as error:
                # The operator's own report, already translated; only Blender's "Error: " prefix is dropped. Kept out
                # of the report() call so the extractor never reads the prefix as interface text.
                message = str(error).removeprefix("Error: ").strip()
                self.report({'WARNING'}, message)
        return {'FINISHED'}

    def modal(self, context, event):
        session = self._session
        owner = session.owner(context.window_manager)
        if session.closed or owner is None or not session.fits_owner(*owner[1:]) or \
                context.window is None or context.window.as_pointer() != session.window or \
                event.type == 'WINDOW_DEACTIVATE':
            session.close(owner)
            return {'CANCELLED', 'PASS_THROUGH'}
        if input_policy.overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}
        _window, area, region = owner
        state = session.state
        release = state["key"] is not None and event.type == state["key"] and event.value == 'RELEASE'
        pointer = event.type in input_policy.POINTER_EVENTS
        if pointer or release:
            inside = _over_view(event, area, region)
            if not inside:
                # From chat/F3 the pointer can travel to the viewport. After entering,
                # leaving dismisses the wheel. An outside click or invoking release always dismisses it.
                if session.entered or release or event.type not in _MOVES:
                    session.close(owner)
                    return {'CANCELLED', 'PASS_THROUGH'}
                return {'PASS_THROUGH'}
            session.entered = True
        wheel = spec.WHEELS[state["wheel"]]
        point = event.mouse_x - region.x, event.mouse_y - region.y
        progress = helper_wheel_draw.appear(state)
        if event.type in _MOVES:
            index = layout.pick(state, point, progress)
            if index != state["hover"] or state["keyboard"]:
                state.update(hover=index, keyboard=False)
                session.hint()
            dx, dy = point[0] - state["centre"][0], point[1] - state["centre"][1]
            state["aim"] = math.atan2(dy, dx) if index is not None else None
            area.tag_redraw()
            return {'PASS_THROUGH'} if input_policy.refresh_move(event) else {'RUNNING_MODAL'}
        if release:
            state["key"] = None
            pick = state["hover"] is not None and not state["sticky"]
            state["sticky"] = True
            return self._choose(context, owner, layout.pick(state, point, progress)) if pick else {'RUNNING_MODAL'}
        if event.value != 'PRESS':
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE':
            if layout.over_hub(state, point, progress):
                return self._back(context, owner)
            return self._choose(context, owner, layout.pick(state, point, progress))
        if event.type in {'RIGHTMOUSE', 'ESC', 'BACK_SPACE'}:
            return self._back(context, owner)
        if state["layout"] == "refusal":
            return {'RUNNING_MODAL'}
        if event.type in _NUMBERS:
            return self._choose(context, owner, _NUMBERS.index(event.type))
        if event.type.startswith("NUMPAD_") and event.type[-1:] in "12345678":
            return self._choose(context, owner, int(event.type[-1]) - 1)
        if event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'}:
            return self._choose(context, owner, state["hover"])
        forward = {'RIGHT_ARROW', 'DOWN_ARROW'} | ({'TAB'} if not event.shift else set())
        back = {'LEFT_ARROW', 'UP_ARROW'} | ({'TAB'} if event.shift else set())
        if event.type in forward | back:
            count = len(wheel.choices)
            index = spec.step(state["hover"], count, 1 if event.type in forward else -1)
            state.update(hover=index, keyboard=True, sticky=True, aim=spec.direction(index, count))
            session.hint()
            area.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        session = getattr(self, "_session", None)
        if session is not None:
            session.close()


CLASSES = (ANGELO_OT_helper_wheel,)


def state(window=None):
    """Visible wheel values for one window, used by the GUI fixtures."""
    window = bpy.context.window if window is None else window
    session = _sessions.get(window.as_pointer()) if window is not None else None
    if session is None:
        return None
    data = session.state
    keys = ("wheel", "enabled", "reasons", "hover", "centre", "sticky", "keyboard", "scale", "hint",
            "hint_above", "hint_kind", "layout")
    result = {key: data[key] for key in keys}
    progress = helper_wheel_draw.appear(data)
    result.update(depth=len(data["stack"]) + 1, pills=[layout.pill_rect(data, p, progress) for p in data["pills"]],
                  hint_rect=data["hint_plan"][0], hint_rows=list(data["hint_plan"][1]))
    return result


@bpy.app.handlers.persistent
def _close_all(_unused=None):
    for session in list(_sessions.values()):
        session.close()


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    app_hooks.add_handler(bpy.app.handlers.load_pre, _close_all)


def unregister():
    _close_all()
    app_hooks.remove_handler(bpy.app.handlers.load_pre, _close_all)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
