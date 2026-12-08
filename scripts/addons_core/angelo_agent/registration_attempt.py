# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Undo exactly what one failed ``register()`` did (AUD-PB-01 r7/r8 N2), for the window's deferred stages and the
wrapped operations' fallback alike.

``recording(attempt)`` wraps one module's ``register()``. It records, into ``attempt``:

* every class it asks ``bpy.utils.register_class`` to register that was not registered already, BEFORE the call, so
  a class Blender publishes and then fails on (a deferred property, the class's own ``register`` hook) is still
  undone; with the class registered under the same RNA identifier before it, which Blender replaces (an operator with
  the same ``bl_idname``), so the rollback can put that one back;
* every menu, panel or header row it adds (``_GenericUI.append`` / ``prepend``);
* the application handler lists as they were before it ran.

Only the innermost attempt records: an outer attempt never undoes an inner module that registered successfully.
``undo_part_way(name, unregister, attempt)`` then runs the module's own ``unregister()`` with ``unregister_class``
and row removal limited to what the attempt added, unregisters any recorded class it did not reach, re-registers the
classes the attempt replaced, and restores the handler lists (removing what the attempt added, putting back what its
``unregister()`` removed that was there before). Best effort: each failure is printed and the rest still runs.
"""

_stack = []   # The attempts being recorded, innermost last.
_real = {}    # While recorders are installed: the real register_class (a rollback's restorations are never recorded).


def _rna_identifier(bpy, cls):
    idname = getattr(cls, "bl_idname", None)
    if idname and "." in idname and issubclass(cls, bpy.types.Operator):   # "module.name" -> MODULE_OT_name
        module, name = idname.split(".", 1)
        return module.upper() + "_OT_" + name
    return idname or cls.__name__


def _replaced(bpy, cls):
    """The registered class Blender replaces when ``cls`` registers under the same identifier, or None."""
    base = next((base for base in cls.__mro__[1:] if "bl_rna" in base.__dict__), None)   # Its registered RNA base.
    try:
        previous = base.bl_rna_get_subclass_py(_rna_identifier(bpy, cls)) if base is not None else None
    except Exception:   # noqa: BLE001  Not an RNA type Blender can look up: nothing replaced.
        return None
    return previous if previous is not None and previous is not cls else None


def _generic_ui(bpy):
    """Blender's ``_GenericUI`` (menus', panels' and headers' rows), or None where there is none (a host stand-in)."""
    menu = getattr(getattr(bpy, "types", None), "Menu", None)
    for base in getattr(menu, "__mro__", ()):
        if "append" in base.__dict__ and "remove" in base.__dict__:
            return base
    return None


def _handler_lists(bpy):
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is None:
        return {}
    return {name: list(getattr(handlers, name)) for name in dir(handlers)
            if not name.startswith("_") and isinstance(getattr(handlers, name), list)}


class recording:
    """While a module registers: what it adds goes into ``attempt`` (a list, module docstring). Only the outermost
    attempt installs the recorders; a recorder that fails to install puts back what it installed and leaves no
    attempt on the stack."""

    def __init__(self, attempt):
        self.attempt = attempt
        self.utils = self.real_register = self.ui = None
        self.real_rows = {}
        self._active = False

    def __enter__(self):
        import bpy
        self.attempt.append(("handlers", _handler_lists(bpy)))
        _stack.append(self.attempt)
        if len(_stack) > 1:
            return self   # The outermost attempt installed the recorders; entries go to the innermost.
        try:
            self._install(bpy)
        except BaseException:
            try:
                self._uninstall()
            finally:
                _stack.pop()
            raise
        return self

    def _install(self, bpy):
        self._active = True
        utils = getattr(bpy, "utils", None)
        real = getattr(utils, "register_class", None)
        if real is not None:
            def register(cls):
                if self._active and _stack and not getattr(cls, "is_registered", False):
                    _stack[-1].append(("class", cls, _replaced(bpy, cls)))
                return real(cls)
            utils.register_class = register
            self.utils, self.real_register = utils, real
            _real["register"] = real
        ui = _generic_ui(bpy)
        if ui is not None:
            self.ui = ui
            for verb in ("append", "prepend"):
                method = ui.__dict__[verb]
                def add(cls, draw_func, _method=method):
                    if self._active and _stack:
                        _stack[-1].append(("row", cls, draw_func))
                    return _method.__func__(cls, draw_func)
                setattr(ui, verb, classmethod(add))
                self.real_rows[verb] = method

    def _uninstall(self):
        self._active = False
        _real.clear()
        failure = None
        if self.utils is not None:
            try:
                self.utils.register_class = self.real_register
            except BaseException as error:
                failure = error
        if self.ui is not None:
            for verb, method in list(self.real_rows.items()):
                try:
                    setattr(self.ui, verb, method)
                except BaseException as error:
                    failure = failure or error
        if failure is not None:
            raise failure

    def __exit__(self, *_exc):
        _stack.pop()
        if not _stack:
            self._uninstall()


def _changed(bpy, attempt):
    before = next((entry[1] for entry in attempt if entry[0] == "handlers"), None)
    return before is not None and before != _handler_lists(bpy)


def undo_part_way(name, unregister, attempt):
    """Undo what the failed attempt added (module docstring); an attempt that added nothing is left alone."""
    import bpy
    classes = [(entry[1], entry[2]) for entry in attempt if entry[0] == "class"]
    rows = [(entry[1], entry[2]) for entry in attempt if entry[0] == "row"]
    if not classes and not rows and not _changed(bpy, attempt):
        return
    mine = {cls for cls, _previous in classes}
    added = {(owner, function) for owner, function in rows}
    utils = getattr(bpy, "utils", None)
    real_unregister = getattr(utils, "unregister_class", None)
    ui = _generic_ui(bpy)
    real_remove = ui.__dict__["remove"] if ui is not None else None

    def remove(cls, draw_func):
        if any(issubclass(cls, owner) and function is draw_func for owner, function in added):
            return real_remove.__func__(cls, draw_func)
        return None
    if real_unregister is not None:
        utils.unregister_class = lambda cls: (real_unregister(cls) if cls in mine
                                              and getattr(cls, "is_registered", False) else None)
    if ui is not None:
        setattr(ui, "remove", classmethod(remove))
    try:
        if unregister is not None:
            unregister()
    except Exception as error:   # noqa: BLE001
        print("Angelo: undoing %s after its registration failed: %s" % (name, error))
    finally:
        if real_unregister is not None:
            utils.unregister_class = real_unregister
        if ui is not None:
            setattr(ui, "remove", real_remove)
    _finish(bpy, name, attempt, classes, rows, real_unregister, real_remove)


def _finish(bpy, name, attempt, classes, rows, real_unregister, real_remove):
    for owner, function in reversed(rows):   # Rows its unregister() did not reach.
        try:
            if function in getattr(owner, "_dyn_ui_initialize")():
                real_remove.__func__(owner, function)
        except Exception as error:   # noqa: BLE001
            print("Angelo: could not remove a row of %s after %s failed: %s" % (owner.__name__, name, error))
    for cls, previous in reversed(classes):
        try:
            if getattr(cls, "is_registered", False):
                real_unregister(cls)
            if previous is not None and _replaced(bpy, cls) is None:   # Nothing under the name now: put it back.
                if "bl_rna" in previous.__dict__:   # Blender replaced its type without unregistering the class.
                    delattr(previous, "bl_rna")
                # The one this attempt replaced under the same identifier, never recorded into an outer attempt.
                (_real.get("register") or bpy.utils.register_class)(previous)
        except Exception as error:   # noqa: BLE001
            print("Angelo: could not restore %s after %s failed: %s" % (cls.__name__, name, error))
    before = next((entry[1] for entry in attempt if entry[0] == "handlers"), {})
    for list_name, now in _handler_lists(bpy).items():
        then = before.get(list_name, [])
        live = getattr(bpy.app.handlers, list_name)
        for function in now:
            if function not in then:   # Added by the attempt.
                live.remove(function)
        for function in then:
            if function not in live:   # Removed by its unregister(): it was there before.
                live.append(function)
