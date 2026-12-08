# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The child script of ``test_blender_wrapped_op_ownership``'s ``partial_registration_rolled_back`` (Codex r7/r8 N2):
a ``register()`` that fails part-way is undone exactly, on both routes (the wrapped operations' fallback, and the
window's deferred stages), and nothing that was there before the attempt is touched.

Cases per route: the rigging module failing late (after a real menu row), early (one class in) and before any class
(with a rigging class registered before it); a synthetic module that replaces a registered operator under the same
``bl_idname``, adds a menu row and a handler, and fails in a class's own ``register`` hook after Blender published it
(with a row and a handler of the same kind there before, which its ``unregister`` also removes); and a nested attempt
that succeeds inside an outer one that then fails. Prints ``ANGELO_OWNERSHIP_SEAL {json}``.
"""

PARTIAL = r"""
import json
import bpy
import angelo_agent
from angelo_agent import chat_destinations, rig_auto_markers, rig_twist_ui, rigging_ops, wrapped_op_seal as seal
from angelo_agent import registration_attempt as reg_attempt
from angelo_agent.registration_attempt import recording, undo_part_way
out = {}
real_rows, real_register, real_unregister = chat_destinations.register, rigging_ops.register, rigging_ops.unregister
def left():
    return {"classes": [cls.__name__ for module in (rigging_ops, rig_auto_markers, rig_twist_ui)
                        for cls in module.CLASSES if getattr(cls, "is_registered", False)],
            "menu": [item.id for item in chat_destinations.features() if item.owner == "rigging_ops"]}
def late():   # The real sequence, failing at its last step after one real menu row is in.
    calls = []
    def rows(feature):
        calls.append(feature.id)
        if len(calls) == 2:
            raise RuntimeError("QA late failure")
        real_rows(feature)
    chat_destinations.register = rows
    real_register()
def early():   # One class in, then a failure.
    bpy.utils.register_class(rigging_ops.CLASSES[0])
    raise RuntimeError("QA early failure")
def none():   # Fails on a class already there, before registering anything.
    bpy.utils.register_class(rig_twist_ui.CLASSES[0])

def op(idname, label, hook=False):
    body = {"bl_idname": idname, "bl_label": label, "execute": lambda self, context: {'FINISHED'}}
    if hook:
        body["register"] = classmethod(lambda cls: (_ for _ in ()).throw(RuntimeError("QA register hook")))
    return type("QA_OT_" + label.replace(" ", "_"), (bpy.types.Operator,), body)
PRE, REPLACER, HOOKED, INNER = (op("qa.pre_existing", "QA pre"), op("qa.pre_existing", "QA replacer"),
                                op("qa.hooked", "QA hooked", hook=True), op("qa.inner", "QA inner"))
def row_pre(self, context): pass
def row_new(self, context): pass
def handler_pre(*args): pass
def handler_new(*args): pass
MENU, LOAD = bpy.types.VIEW3D_MT_object, bpy.app.handlers.load_post
def synthetic():   # Replaces PRE, adds a row and a handler, then fails in HOOKED's register hook.
    MENU.append(row_new)
    LOAD.append(handler_new)
    bpy.utils.register_class(REPLACER)
    bpy.utils.register_class(HOOKED)
def nested():   # An inner attempt that succeeds, then the outer fails.
    with recording([]):
        bpy.utils.register_class(INNER)
    MENU.append(row_new)
    raise RuntimeError("QA outer failure")
def inner_rollback():   # An inner attempt replaces PRE, fails and rolls back inside an outer attempt that then fails.
    inner = []
    try:
        with recording(inner):
            bpy.utils.register_class(REPLACER)
            raise RuntimeError("QA inner failure")
    except RuntimeError:
        undo_part_way("qa_inner", None, inner)
    MENU.append(row_new)
    raise RuntimeError("QA outer failure after inner rollback")
def synthetic_unregister():   # The module's own unregister: it removes the kind of things it adds, old ones too.
    for cls in (HOOKED, REPLACER, INNER):
        bpy.utils.unregister_class(cls)
    for row in (row_new, row_pre):
        MENU.remove(row)
    for handler in (handler_new, handler_pre):
        if handler in LOAD:
            LOAD.remove(handler)
def state():
    pre = bpy.types.Operator.bl_rna_get_subclass_py("QA_OT_pre_existing")
    rows = MENU._dyn_ui_initialize()
    return {"pre": getattr(pre, "bl_label", None), "replacer": REPLACER.is_registered, "hooked": HOOKED.is_registered,
            "inner": INNER.is_registered, "row_pre": row_pre in rows, "row_new": row_new in rows,
            "handler_pre": handler_pre in LOAD, "handler_new": handler_new in LOAD}

routes = {"fallback": lambda: (seal.release(), seal.ensure_sealed()),
          "deferred": lambda: angelo_agent._run_stage_items(
              (("rigging_ops", lambda: (rigging_ops.register, rigging_ops.unregister)),), catch_errors=True)}
for route, attempt in routes.items():
    for name, failing in (("late", late), ("early", early), ("none", none)):
        if name != "late":
            bpy.utils.register_class(rig_twist_ui.CLASSES[0])   # Registered before the attempt: never touched.
        rigging_ops.register = failing
        try:
            attempt()
        finally:
            rigging_ops.register, chat_destinations.register = real_register, real_rows
        found = left()
        out["%s_%s" % (route, name)] = {"left": found["classes"], "menu": found["menu"]}
        if getattr(rig_twist_ui.CLASSES[0], "is_registered", False):
            bpy.utils.unregister_class(rig_twist_ui.CLASSES[0])
    for name, failing in (("synthetic", synthetic), ("nested", nested), ("inner_rollback", inner_rollback)):
        bpy.utils.register_class(PRE)
        MENU.append(row_pre)
        LOAD.append(handler_pre)
        rigging_ops.register, rigging_ops.unregister = failing, synthetic_unregister
        try:
            attempt()
        finally:
            rigging_ops.register, rigging_ops.unregister = real_register, real_unregister
        out["%s_%s" % (route, name)] = state()
        for cls in (PRE, REPLACER, HOOKED, INNER):
            if getattr(cls, "is_registered", False):
                bpy.utils.unregister_class(cls)
        for row in (row_pre, row_new):
            MENU.remove(row)
        for handler in (handler_pre, handler_new):
            while handler in LOAD:
                LOAD.remove(handler)
orig_reg = bpy.utils.register_class
real_generic_ui = reg_attempt._generic_ui
try:
    reg_attempt._generic_ui = lambda _bpy: (_ for _ in ()).throw(RuntimeError("QA install failed"))
    try:
        with recording([]):
            pass
        install_ok = False
    except RuntimeError:
        install_ok = (bpy.utils.register_class is orig_reg and not reg_attempt._stack and not reg_attempt._real)
finally:
    reg_attempt._generic_ui = real_generic_ui
out["install_failed"] = install_ok
out["sealed_failed"] = seal.is_sealed()
seal.release()   # A fresh cycle (Reload Scripts): registers whole and seals.
seal.ensure_sealed()
out["sealed_after_fresh"] = seal.is_sealed()
print("ANGELO_OWNERSHIP_SEAL " + json.dumps(out), flush=True)
"""

# What each synthetic case must leave: the operator registered before under the name (never the replacer), no class
# the attempt published, the row and handler that were there before, none the attempt added; the nested attempt's own
# class stays (it succeeded inside the outer one).
SYNTHETIC = {"pre": "QA pre", "replacer": False, "hooked": False, "inner": False, "row_pre": True, "row_new": False,
             "handler_pre": True, "handler_new": False}
NESTED = dict(SYNTHETIC, inner=True)
