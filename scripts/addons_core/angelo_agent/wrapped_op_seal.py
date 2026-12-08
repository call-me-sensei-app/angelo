# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The operators the agent's wrapped kinds run, as Angelo registered them (doc/angelo/wrapped_ops.rst, "The runner").

``seal`` ends the deferred registration stage that registers the operators it seals, in the same tick, before any
agent script runs (``__init__.register``; test_native_deferred_registration). For each enabled kind it records the
operator's class, every function its class and base classes define (``execute``, ``poll``, ``invoke``, a mixin's
``run``: what Blender or ``execute`` calls), the RNA type ``bpy.ops`` resolves the idname to, the registration itself
(the ``bl_rna`` object Blender sets on the class each time it registers it, the same class registered again included;
held by the record, so it is never another's) and its property definitions. The record is held in this module's
closure, which a confined script cannot read (script_confinement.rst), and only copies of it are handed out; it is
written once: a second ``seal`` changes nothing, and a ``seal`` called from agent code (confined) never writes it.

``ensure_sealed`` is the one registration-and-seal step, the same for a window and a worker (AUD-PB-01): it completes
the add-on's deferred registration (whose operator stage ends with the seal) or, where there is none (a worker Blender,
a process that runs scripts without the add-on enabled), registers the agent kinds' operators
(``wrapped_op_modules.OPERATOR_MODULES``) and seals them. ``script_confinement.run_confined`` and the runner call it
before any agent code or wrapped call, synchronously, so no agent code runs before the seal exists, and a window's
start stays as fast as before (the registration stays deferred until then).

``operator(idname)`` refuses a call (``UNSUPPORTED``) when the idname now resolves to another class, RNA type or
registration (``OPERATOR_REPLACED``, ``OPERATOR_REREGISTERED``), any recorded function was replaced, or a property
definition changed, and otherwise returns the class and the ``bpy.ops`` call. ``dispatch(idname, keywords)`` is the
only way the runner runs one: Blender's pre-call view-layer update (which can call back into Python) runs first, then
the check, then the native ``_angelo_call_sealed``, which finds the operator with no Python run since the check and
refuses unless the class registered under the name is the sealed one, so a class registered under it meanwhile never
runs at all. The sealed class's own ``execute`` must then have taken the call's one-shot token (installed at seal), or
the call is refused (``DISPATCH_UNVERIFIED``): an ``execute`` swapped inside the call by the class's own ``poll``.

What it does not cover: module functions the operator calls (``retarget.retarget``) and the add-on's other modules.
A confined script's rebinding of those is reverted when its region ends (the confinement journal); a change made in
place inside an object Angelo shares stays until Angelo restarts ("Objects shared in place").
"""

import contextlib
import importlib
import sys

import bpy

from .refusal_codes import RefusalError


def rna_name(idname):
    module, name = idname.split(".", 1)
    return "%s_OT_%s" % (module.upper(), name)


def members(cls):
    """``((class, name, value), ...)``: every function (and classmethod or staticmethod) ``cls`` and its bases define,
    up to Blender's own ``Operator``."""
    found = []
    for klass in cls.__mro__:
        if klass in (bpy.types.Operator, object) or klass.__module__.startswith("bpy"):
            continue
        for name, value in sorted(vars(klass).items()):
            if callable(value) or isinstance(value, (classmethod, staticmethod)):
                found.append((klass, name, value))
    return tuple(found)


def _identity(members_now, members_then):
    return len(members_now) == len(members_then) and all(
        a[0] is b[0] and a[1] == b[1] and a[2] is b[2] for a, b in zip(members_now, members_then))


def properties(call):
    """The operator's RNA property definitions as registered: what each parameter is passed into."""
    rows = []
    for prop in call.get_rna_type().properties:
        row = [prop.identifier, prop.type, prop.subtype, bool(getattr(prop, "is_enum_flag", False)),
               getattr(prop, "array_length", 0)]
        if prop.type == "ENUM":
            row.append(tuple(item.identifier for item in prop.enum_items))
        if prop.type in ("INT", "FLOAT"):
            row += [prop.hard_min, prop.hard_max]
        if prop.type == "STRING":
            row.append(prop.length_max)
        rows.append(tuple(row))
    return tuple(rows)


def _refuse(message, **details):
    error = RefusalError(message, code="UNSUPPORTED", details=details)
    error.partial_changes_possible = False
    raise error


def _captured():
    """``(confined, qa_started)``, captured as this module loads (before any agent code): the C guard's own
    ``confined`` (a host test's stand-in hook only where there is no C guard), and whether this process started as an
    isolated test (``qa_environment.STARTED``, read at registration). Held in the closure, never looked up again by a
    name a script could rebind."""
    from . import qa_environment, script_confinement
    guard = script_confinement._guard
    confined = guard.confined if guard is not None else script_confinement.confined
    return confined, any(name == "ANGELO_TEST_ISOLATED" for name, _value in qa_environment.STARTED)


def _trusted_classes():
    """``{idname: class}``: the operator classes Angelo's operator modules define (their ``CLASSES``), the only ones a
    seal records (``wrapped_op_modules.OPERATOR_MODULES``)."""
    from . import wrapped_op_modules
    found = {}
    for name in wrapped_op_modules.OPERATOR_MODULES:
        for cls in getattr(importlib.import_module("." + name, __package__), "CLASSES", ()):
            found[getattr(cls, "bl_idname", "")] = cls
    return found


def _sealing():
    confined, qa_started = _captured()
    record = None
    initializing = []   # Non-empty while ``ensure`` registers and seals: a reentrant call never initialises.
    attempted = []   # ``ensure`` ran once since the last ``release``: a failed seal is logged once, never retried.
    fallback = []   # Operator modules ``ensure`` registered itself (a worker): unregistered by ``release``.
    overlay = None   # A test's records for its own operators (``qa_records``), only in an isolated test process.
    dispatching = []   # [(class, token, taken)] per ``dispatch`` in progress (nested ones each their own).

    def _call(idname):
        module, name = idname.split(".", 1)
        return getattr(getattr(bpy.ops, module), name)

    def _verified(original):
        """``execute`` as sealed: the call's token, taken only when this class itself is what Blender dispatched."""
        def execute(self, context):
            if dispatching and type(self) is dispatching[-1][0]:
                dispatching[-1][2].append(dispatching[-1][1])
            return original(self, context)
        execute.__angelo_sealed__ = original
        return execute

    def _record(idname):
        cls = bpy.types.Operator.bl_rna_get_subclass_py(rna_name(idname))
        if cls is None:
            return None
        if getattr(vars(cls).get("execute"), "__angelo_sealed__", None) is None:   # Once per class.
            cls.execute = _verified(cls.execute)
        call = _call(idname)
        return (cls, members(cls), call.get_rna_type().identifier, properties(call), vars(cls).get("bl_rna"))

    def _publish(declarations):
        """The record, only when complete and verified: every declaration's operator is registered, and its class is
        the one Angelo's operator module defines (never a class that merely names itself Angelo's). Else nothing is
        published: every call stays refused (``NOT_SEALED``) and a later ``ensure`` tries again."""
        nonlocal record
        trusted = _trusted_classes()
        found = {}
        for item in declarations:
            idname = item["operator"]
            cls = bpy.types.Operator.bl_rna_get_subclass_py(rna_name(idname))
            if cls is None or trusted.get(idname) is not cls:
                print("Angelo: %s is not registered as Angelo's own; the agent's wrapped operations stay unsealed"
                      % idname)
                return
            found[idname] = _record(idname)
        record = found

    def seal(declarations):
        """End the deferred operator stage: publish the record, once, never from agent code, never while
        ``ensure`` is registering (it publishes after)."""
        if record is not None or initializing or confined():
            return
        _publish(declarations)

    def ensure(register, declarations):
        """Register (``register()``, which returns the modules it registered itself) and publish, synchronously, once
        until ``release``; nothing from agent code or from inside itself. Never raises: a failure is logged once and
        leaves nothing published."""
        nonlocal record
        if record is not None or initializing or attempted or confined():
            return
        attempted.append(True)
        initializing.append(True)
        try:
            fallback.extend(register())
            if record is None:
                _publish(declarations())
        except Exception as error:   # noqa: BLE001  Every caller alike (a worker's start, the runner, a script):
            # logged once, nothing published, so only the wrapped operations are refused (NOT_SEALED) (break-it r2 S4).
            record = None
            print("Angelo: the agent's wrapped operations could not be sealed; they are refused until Angelo "
                  "registers again: %s: %s" % (type(error).__name__, error))
        finally:
            initializing.clear()

    def release(unregister):
        """The add-on's own unregister (never agent code): the seal is cleared, and the modules ``ensure`` registered
        are unregistered (``unregister(name)``), so the next registration (Reload Scripts, Angelo turned off and on, a
        settings import) seals its own classes again."""
        nonlocal record, overlay
        if confined():
            return
        while fallback:
            unregister(fallback.pop())
        record, overlay = None, None
        attempted.clear()

    def current():
        return overlay if overlay is not None else (record or {})

    def sealed():
        """A fresh copy of the record (``{idname: (class, members, RNA identifier, properties, registration)}``)."""
        return dict(current())

    def is_sealed():
        return record is not None

    def operator(idname):
        """``(class, bpy.ops call)`` for a sealed operator that is still the one Angelo registered; else a refusal."""
        then = current().get(idname)
        if then is None:
            _refuse("%s is not one of Angelo's registered operators in this session" % idname, reason="NOT_SEALED")
        cls_then, members_then, rna_then, properties_then, registration_then = then
        cls = bpy.types.Operator.bl_rna_get_subclass_py(rna_name(idname))
        if cls is None:   # Unregistered: refused by name, before anything asks the name for its RNA.
            _refuse("%s is no longer registered; restart Angelo" % idname, reason="OPERATOR_REPLACED")
        call = _call(idname)
        rna = call.get_rna_type()
        if (cls is not cls_then or rna.identifier != rna_then or not _identity(members(cls), members_then)
                or properties(call) != properties_then):
            _refuse("%s is no longer the operator Angelo registered (a script replaced it); restart Angelo" % idname,
                    reason="OPERATOR_REPLACED")
        if registration_then is None or vars(cls).get("bl_rna") is not registration_then:
            _refuse("%s was registered again since Angelo sealed it; restart Angelo" % idname,
                    reason="OPERATOR_REREGISTERED")
        return cls, call

    def dispatch(idname, keywords):
        """Run the sealed operator with ``EXEC_DEFAULT``. Blender's own pre-call view-layer update runs first, here, so
        whatever it calls back (handlers, Python drivers) has run before the check; then the operator is checked, and
        the call goes through ``_angelo_call_sealed``, which finds the operator with no Python run since the check and
        refuses unless its registered class is the sealed one. A class registered under the name meanwhile never gets
        its ``poll`` or ``execute`` run. After the call, the sealed class's own ``execute`` must have taken this call's
        token, exactly once."""
        bpy.context.view_layer.update()
        cls, call = operator(idname)
        token, taken = object(), []
        dispatching.append((cls, token, taken))
        try:
            result = call._angelo_call_sealed(cls, "EXEC_DEFAULT", **keywords)
        except RuntimeError as error:
            if "ANGELO_SEALED_MISMATCH" in str(error):
                _refuse("%s is no longer the operator Angelo registered (it was replaced at the call); restart Angelo"
                        % idname, reason="OPERATOR_REPLACED")
            raise
        finally:
            dispatching.pop()
        if taken != [token]:
            _refuse("%s ran, but not as the operator Angelo sealed (something else was dispatched under its name); "
                    "the stage is discarded" % idname, reason="DISPATCH_UNVERIFIED")
        return result

    @contextlib.contextmanager
    def qa_records(idnames=(), hide=False):
        """Test-only: the sealed record plus test operators ``idnames`` (sealed as the add-on's are), or none at all
        (``hide``), for the duration. Refused outside a process started as an isolated test."""
        nonlocal overlay
        if not qa_started or confined():
            _refuse("test operators are sealed only by an isolated test, never by agent code", reason="NOT_SEALED")
        before = overlay
        overlay = {} if hide else dict(record or {}, **{idname: _record(idname) for idname in idnames})
        try:
            yield
        finally:
            overlay = before
    return seal, ensure, release, sealed, is_sealed, operator, dispatch, qa_records


_seal, _ensure, _release, sealed, is_sealed, operator, dispatch, qa_records = _sealing()


def _declarations():
    from . import wrapped_op_kinds
    return wrapped_op_kinds.agent_declarations().values()


def seal():
    _seal(_declarations())


def _register():
    """A window: every deferred stage (including the seal stage, which ``ensure`` publishes instead). A worker, with none: the
    agent kinds' operator modules, where their operators are missing or another class is registered under a name.
    Returns the modules it registered."""
    from . import ensure_deferred_registered, wrapped_op_modules
    ensure_deferred_registered(catch_errors=True)
    registered = []
    trusted = _trusted_classes()
    idnames = {item["operator"] for item in _declarations()}
    if any(bpy.types.Operator.bl_rna_get_subclass_py(rna_name(idname)) is not trusted.get(idname)
           for idname in idnames):   # Missing, or another class under the name: Angelo's own registered over it.
        from .registration_attempt import recording, undo_part_way
        for name in wrapped_op_modules.OPERATOR_MODULES:
            module, recorded = None, []
            try:
                module = importlib.import_module("." + name, __package__)
                with recording(recorded):
                    module.register()
                registered.append(name)
            except Exception as error:   # noqa: BLE001  Their calls are refused (NOT_SEALED); the rest still runs.
                print("Angelo: could not register %s for the agent's wrapped operations: %s" % (name, error))
                if module is not None:   # Only what this attempt registered goes (the window's stages do the same).
                    undo_part_way(name, module.unregister, recorded)
    return registered


def _unregister(name):
    try:
        importlib.import_module("." + name, __package__).unregister()
    except Exception as error:   # noqa: BLE001  Unregistering the add-on goes on.
        print("Angelo: could not unregister %s: %s" % (name, error))


def ensure_sealed():
    """Registration and seal, once, synchronously (module docstring): before any agent code and any wrapped call. A
    failure is logged once and refuses only the wrapped operations (``NOT_SEALED``); nothing else waits on it."""
    if not is_sealed():
        _ensure(_register, _declarations)


def release():
    """The add-on's unregister: the next registration seals again (``_release``)."""
    _release(_unregister)
