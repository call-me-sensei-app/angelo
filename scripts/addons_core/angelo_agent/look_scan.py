# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera Look's one scan of what in the file may read or animate the look's pieces: every driver's variables and
expression and every animation path, made at most once per Apply or Take Off (``one_scan``; ``look_owned`` reads it).

The scan is native (``_bpy._angelo_driver_scan``: a C++ pass over the file, its rows turned into Python values,
then a second pass whose rows must equal the first's, with every wrapped datablock and the file itself still
alive; else ``ScanDropped``. ~51 ms -> ~4 ms per call on a file with 3,000 driven objects,
doc/angelo/camera_look.rst). ``_python_scan`` below is its reference, kept for the parity
test (test_blender_look_driver_scan) and used only where the native module is missing.
"""

import bpy


try:
    from _bpy import _angelo_driver_scan as _native
except ImportError:   # A build without the native module (and the stand-in bpy of host tests).
    _native = None
# The native scan's own refusal (a RuntimeError); only it becomes the look's STALE_CONTEXT refusal. () catches nothing.
_DROPPED = getattr(_native, "ScanDropped", ())


def _animated():
    """Every datablock that can hold drivers, once each (``bpy.data.all_ids`` lists every ID again): each ID in the
    file and the node trees embedded in materials, worlds, lights and textures."""
    seen = set()
    for name in dir(bpy.data):
        try:
            blocks = getattr(bpy.data, name)
        except (AttributeError, RuntimeError):
            continue
        if not isinstance(blocks, bpy.types.bpy_prop_collection):
            continue
        for block in blocks:
            if not isinstance(block, bpy.types.ID):
                break
            if block.as_pointer() in seen:
                continue
            seen.add(block.as_pointer())
            yield block
            embedded = getattr(block, "node_tree", None)
            if isinstance(embedded, bpy.types.NodeTree) and embedded.is_embedded_data:
                yield embedded


def _scan():
    """("var", target ID, path) for every driver variable target, ("driver", the driver's owner, "expression\npath\n
    self?") for every driver ("self" when it reads its owner through ``self`` or runs a Python expression), and
    ("path", action, path) for every channel of every Action slot, in the file."""
    if _native is not None:   # Its ScanDropped (the file changed while read, a file being freed) and any other error
        return _native.scan()  # reach the caller: the look refuses rather than trust a stale scan.
    return list(_python_scan())


def _python_scan():
    """The scan in Python, as ``_bpy._angelo_driver_scan.scan()`` makes it natively."""
    for block in _animated():
        animation = getattr(block, "animation_data", None)
        for curve in (animation.drivers if animation is not None else ()):
            driver = curve.driver
            if driver is None:   # A driver F-Curve without its driver (damaged data): nothing reads.
                continue
            for var in driver.variables:
                for target in var.targets:
                    yield "var", target.id, target.data_path or ""
            python = driver.type == "SCRIPTED" and not driver.is_simple_expression
            yield "driver", block, "%s\n%s\n%s" % (driver.expression, curve.data_path,
                                                    "self" if driver.use_self or python else "")
    for action in bpy.data.actions:   # Every stored channel, however its Action is used (assigned, NLA, constraint),
        for slot in action.slots:     # on every layer (each one animates, not only the active one).
            for layer in action.layers:
                for strip in layer.strips:
                    bag = strip.channelbag(slot) if strip.type == "KEYFRAME" else None
                    for curve in (bag.fcurves if bag is not None else ()):
                        yield "path", action, curve.data_path


_SCOPE = []   # One entry per running Apply or Take Off (``one_scan``): _PENDING while its scan is made, then the scan.
_PENDING = object()


def one_scan(function):
    """Run ``function`` (``look_system.apply`` or ``clear``) with the file's driver reads scanned once, before it runs
    (translating the native scan's ``ScanDropped`` refusal into a ``STALE_CONTEXT`` ``LookError`` before the Look body
    runs, while letting any other exception propagate unchanged), and reused by every check inside it, nested calls
    included (CLEAN -> ``clear``). A call that arrives while the scan is still being made (Python a wrapper's
    constructor runs) refuses: it would act on a file being read. Only an operator's Apply or Take Off runs it, never
    a draw or a depsgraph handler."""
    import functools

    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        from .look_spec import LookError
        if _SCOPE:
            if _SCOPE[0] is _PENDING:
                raise LookError("Camera Look is already reading this file's drivers; try again", code="STALE_CONTEXT")
            return function(*args, **kwargs)
        try:
            _SCOPE.append(_PENDING)   # Inside the try: however this returns or raises, the marker goes.
            try:
                scan = _scan()
            except _DROPPED as error:   # Only the scan's refusal; any other error stays what it is.
                raise LookError("Camera Look could not read this file's drivers (%s); try again" % error,
                                code="STALE_CONTEXT") from error
            _SCOPE[0] = scan
            return function(*args, **kwargs)
        finally:
            _SCOPE.clear()
    return wrapped


def _scanned():
    """The running Apply's or Take Off's scan, or outside one a scan of its own. A read while that scan is still being
    made (Python a wrapper's constructor runs) refuses, as a call does."""
    if not _SCOPE:
        return _scan()
    if _SCOPE[0] is _PENDING:
        from .look_spec import LookError
        raise LookError("Camera Look is already reading this file's drivers; try again", code="STALE_CONTEXT")
    return _SCOPE[0]


def driver_reads():
    """(target ID, data path) of every driver variable target in the file, whatever it targets."""
    return [(block, path) for kind, block, path in _scanned() if kind == "var"]


def drivers_text():
    """(owner, "expression\\npath\\nself?") of every driver in the file."""
    return [(block, text) for kind, block, text in _scanned() if kind == "driver"]
