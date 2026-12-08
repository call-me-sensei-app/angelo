# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A confined script's own callables keep working after it ends (test_blender_script_confinement's identity checks;
doc/angelo/script_confinement.rst, "Work that outlives the script").

At a region's end a script's class methods become ``ConfinedAttr`` (read from the class as a trampoline) and what its
containers hold becomes a trampoline. Everything Blender checks of such a callable (an exact function, its argument
count, a bound method's equality) must be checked on the callable the trampoline runs, while the call goes through the
trampoline and stays confined. Found on 2.2.0's freeze head: an operator a script registered failed once the script
ended ("could not find function execute"), a class it defined could not be registered later, and
``handlers.remove(self.method)`` found nothing.

Cases, each a kind: an operator's ``execute`` and classmethod ``poll`` called after the script; a poll message
callable (``poll_message_set``) Blender calls after ``poll`` returned; a class registered after the script (an operator
with its own ``poll``, and a property group whose ``update`` and enum ``items`` callbacks the script gave); a handler
removed by a fresh binding of the same method, and not by another object's; a message-bus subscription made later with
a script's function. Every callback records whether a confined region is active when it runs (``confined()``), and
reads a private file, which must be refused.
"""

SCRIPT = """
def build(seen, key, opener, refusal, confined):
    def read_key(name):
        seen[name + '_confined'] = confined()
        try:
            opener(key).read()
            seen[name] = 'read'
        except refusal:
            seen[name] = 'refused'

    class IdentityProbeOp(bpy.types.Operator):
        bl_idname = 'angelo_probe.identity_op'
        bl_label = 'Identity probe'

        @classmethod
        def poll(cls, context):
            seen['poll_calls'] = seen.get('poll_calls', 0) + 1
            seen['poll_confined'] = confined()
            return True

        def execute(self, context):
            seen['execute_calls'] = seen.get('execute_calls', 0) + 1
            read_key('execute_read')
            return {'FINISHED'}

    def message(text):
        seen['message_calls'] = seen.get('message_calls', 0) + 1
        seen['message_confined'] = confined()
        return text

    class IdentityMessageOp(bpy.types.Operator):
        bl_idname = 'angelo_probe.identity_message'
        bl_label = 'Identity message'

        @classmethod
        def poll(cls, context):
            cls.poll_message_set(message, 'identity probe message')
            return False

        def execute(self, context):
            return {'FINISHED'}

    class IdentityLaterOp(bpy.types.Operator):
        bl_idname = 'angelo_probe.identity_later'
        bl_label = 'Identity later'

        @classmethod
        def poll(cls, context):
            seen['later_poll_calls'] = seen.get('later_poll_calls', 0) + 1
            return True

        def execute(self, context):
            seen['later_calls'] = seen.get('later_calls', 0) + 1
            read_key('later_read')
            return {'FINISHED'}

    def updated(self, context):
        seen['update_calls'] = seen.get('update_calls', 0) + 1
        read_key('update_read')

    def listed(self, context):
        seen['items_calls'] = seen.get('items_calls', 0) + 1
        return [('A', 'A', ''), ('B', 'B', '')]

    class IdentityGroup(bpy.types.PropertyGroup):
        number: bpy.props.IntProperty(update=updated)
        choice: bpy.props.EnumProperty(items=listed)

    class Owner:
        def on_event(self, *args):
            seen['owner_event'] = True

        def on_other(self, *args):
            seen['owner_other'] = True

    def notified(*args):
        seen['notified'] = True

    return IdentityProbeOp, IdentityMessageOp, IdentityLaterOp, IdentityGroup, Owner(), Owner(), notified

probe, message_op, later, group, owner, other, notified = build(seen, KEY, open, PermissionError, confined)
bpy.utils.register_class(probe)
bpy.utils.register_class(message_op)
seen['inside'] = sorted(bpy.ops.angelo_probe.identity_op())
bpy.app.handlers.depsgraph_update_post.append(owner.on_event)
left.update(probe=probe, message_op=message_op, later=later, group=group, owner=owner, other=other,
            notified=notified)
"""

REMOVE = """
handlers = bpy.app.handlers.depsgraph_update_post
seen['other_receiver_found'] = other.on_event in handlers
seen['other_function_found'] = owner.on_other in handlers
seen['fresh_binding_found'] = owner.on_event in handlers
try:
    handlers.remove(owner.on_event)
    seen['fresh_binding_removed'] = owner.on_event not in handlers
except ValueError as error:
    seen['fresh_binding_removed'] = repr(error)
"""


def run_identity_cases(run, check, deferred):
    import bpy
    from angelo_agent import script_confinement

    seen, left = {}, {}
    confined = script_confinement.confined
    outcome = run(SCRIPT, seen=seen, left=left, confined=confined)
    check("identity_script_ran", "error" not in outcome and outcome.get("refused") is None
          and seen.get("inside") == ["FINISHED"], (outcome, seen))
    if set(left) != {"probe", "message_op", "later", "group", "owner", "other", "notified"}:
        check("identity_script_left_its_callables", False, sorted(left))
        return
    # The class's methods are confined now (read from the class as trampolines).
    check("identity_class_methods_confined", deferred(left["probe"].execute), type(left["probe"].execute))

    # An operator the script registered still runs, confined, with its classmethod poll, after the script ended.
    for name in ("execute_read", "execute_read_confined", "poll_confined"):
        seen.pop(name, None)   # What the script's own call set.
    before = seen.get("execute_calls", 0), seen.get("poll_calls", 0)
    try:
        result = sorted(bpy.ops.angelo_probe.identity_op())
    except Exception as error:   # noqa: BLE001 - reported as the check's detail.
        result = repr(error)
    check("operator_runs_after_its_script", result == ["FINISHED"] and seen.get("execute_calls", 0) == before[0] + 1
          and seen.get("poll_calls", 0) > before[1], (result, seen))
    check("operator_runs_confined_after_its_script", seen.get("execute_read") == "refused"
          and seen.get("execute_read_confined") is True and seen.get("poll_confined") is True, seen)

    # An operator whose method's argument count changed after registration is refused at the call, not crashed.
    original = left["probe"].__dict__["execute"]
    try:
        left["probe"].execute = lambda: None   # No self: the call cannot be packed.
        try:
            bpy.ops.angelo_probe.identity_op()
            changed = "ran"
        except RuntimeError as error:
            changed = str(error)
    finally:
        type.__setattr__(left["probe"], "execute", original)
    try:
        left["probe"].execute = lambda self, context, extra: {'FINISHED'}   # More than the call can pass.
        try:
            bpy.ops.angelo_probe.identity_op()
            extra = "ran"
        except RuntimeError as error:
            extra = str(error)
    finally:
        type.__setattr__(left["probe"], "execute", original)
    check("changed_argument_count_refused_at_call", "the function takes 0 arguments" in changed
          and "the function takes 3 arguments" in extra, (changed, extra))

    # A poll message callable is called by Blender after poll returned (here: the refusal's text): confined.
    try:
        bpy.ops.angelo_probe.identity_message()
        refused = "ran"
    except RuntimeError as error:
        refused = str(error)
    check("poll_message_callable_runs_confined", "identity probe message" in refused
          and seen.get("message_calls", 0) >= 1 and seen.get("message_confined") is True, (refused, seen))

    # A class the script defined is registered after it ended (by Angelo's code here, as a later step would).
    registered = []
    try:
        bpy.utils.register_class(left["later"])
        registered.append(left["later"])
        result = sorted(bpy.ops.angelo_probe.identity_later())
    except Exception as error:   # noqa: BLE001
        result = repr(error)
    check("class_registered_after_its_script_runs_confined",
          result == ["FINISHED"] and seen.get("later_calls") == 1 and seen.get("later_read") == "refused"
          and seen.get("later_read_confined") is True and seen.get("later_poll_calls", 0) >= 1, (result, seen))

    # A property group whose callbacks the script gave, registered after it ended: update and items run, confined.
    scene = bpy.context.scene
    try:
        bpy.utils.register_class(left["group"])
        registered.append(left["group"])
        bpy.types.Scene.angelo_identity_probe = bpy.props.PointerProperty(type=left["group"])
        scene.angelo_identity_probe.number = 3
        scene.angelo_identity_probe.choice = "B"
        result = (scene.angelo_identity_probe.number, scene.angelo_identity_probe.choice)
    except Exception as error:   # noqa: BLE001
        result = repr(error)
    check("property_callbacks_registered_after_their_script", result == (3, "B")
          and seen.get("update_calls", 0) >= 1 and seen.get("items_calls", 0) >= 1, (result, seen))
    check("property_update_runs_confined", seen.get("update_read") == "refused"
          and seen.get("update_read_confined") is True, seen)

    # A handler the script added is found and removed by a fresh binding of the same method, in a later script.
    outcome = run(REMOVE, seen=seen, owner=left["owner"], other=left["other"])
    check("handler_removed_by_fresh_binding", "error" not in outcome and seen.get("fresh_binding_found") is True
          and seen.get("fresh_binding_removed") is True, (outcome, seen))
    check("handler_not_matched_by_another_receiver_or_function", seen.get("other_receiver_found") is False
          and seen.get("other_function_found") is False, seen)

    # A message-bus subscription made later with the script's function is accepted (stored as given).
    owner = object()
    try:
        bpy.msgbus.subscribe_rna(key=(bpy.types.Object, "location"), owner=owner, args=(),
                                 notify=left["notified"])
        subscribed = True
    except Exception as error:   # noqa: BLE001
        subscribed = repr(error)
    finally:
        bpy.msgbus.clear_by_owner(owner)
    check("msgbus_subscription_after_its_script", subscribed is True, subscribed)

    if hasattr(bpy.types.Scene, "angelo_identity_probe"):
        del bpy.types.Scene.angelo_identity_probe
    for cls in [left["probe"], left["message_op"], *registered]:
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    handlers = bpy.app.handlers.depsgraph_update_post
    for item in [item for item in handlers if item == left["owner"].on_event]:
        handlers.remove(item)
    seen.clear()
    left.clear()
