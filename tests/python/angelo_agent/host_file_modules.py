# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""While a host test file's tests run, the product imports the module objects that file holds.

Many test files import product modules inside ``mock.patch.dict(sys.modules, ...)`` (under a stand-in ``bpy``). The
block's end drops every module first imported inside it from ``sys.modules``, but the package still holds it as an
attribute, and so do the test file and every test helper that took it. From then on two readers can get two
objects under one name: ``from angelo_agent import x`` reads the package's attribute, while the product's own
``from .x import ...`` inside a function reads ``sys.modules`` and, finding nothing, imports a second copy. A test
then patches one copy and the code runs the other. Which test met it depended on which files shared a process (VM
CI, Windows shard 1 of 4 at 02a5d0bb885: ``test_native_edit_tool_hold_review`` after
``test_native_asset_shelf_add``, "the predicate was read 0 times" while the call ran).

The suite also relies on that attribute: a file imports a helper test module "first: it stands in for bpy" and then
takes the product module the helper imported, from the package. So nothing is removed and no import is changed
(removing the attributes, the first fix, broke 56 such tests on VM CI of 57d43cfa3c9). What a file holds is made
true of ``sys.modules`` for as long as its own tests run, and put back after:

* ``held(module)``: the product modules a test module holds: those in its globals, those its imported names came
  from, then the same of each test helper module it took names from. The file's own come first.
* ``bound(modules)``: inside the block ``sys.modules`` and each parent package's attribute hold them.
* ``Loader``: every file's tests are one ``FileModules`` suite, which runs them, and their class and module
  tear-downs, inside ``kept_whole(file)`` and, within it, ``bound(held(file))``. Named files and discovery both load
  through it.

``held`` reads a file's globals when the file is loaded, so it can't bind a module nothing has imported yet. A test
that first imports a product module inside such a block, at run time, parts it the same way for every later file:
VM CI of 89edda38180, Windows shard 3 of 4: ``test_native_worker_mirror_cards_rows`` took ``chat_card_draw`` from
the package inside a test and patched it, while ``chat_guard``'s own ``from .chat_card_draw import`` found nothing in
``sys.modules`` and imported an unpatched copy ("No module named 'blf'", "'approve' not found in []"); it passed at
12484412217, whose shards held other files. So no file's tests leave a module parted that wasn't parted before them:

* ``parted()``: the product modules a product package holds as an attribute while ``sys.modules`` holds another
  object or nothing under the name.
* ``kept_whole(label)``: every module the block parted is put back as it was before (the package's attribute and the
  ``sys.modules`` entry, each present or absent), and the block's label is printed with their names. A module
  parted before the block (by a file's import, which later files rely on, above) is left as it is.

Only modules loaded from the product's folders are bound: never a stand-in, the standard library or a test module.

A file can also put a stand-in for one of Blender's modules into ``sys.modules`` as it is imported
(``sys.modules.setdefault("bpy", ...)`` at its top). Discovery imports every file before any test runs, so that
stand-in outlived its file and every later test's product code found it: VM CI of df60630bfac, Windows shard 1 of 4:
``test_native_sheet_scroll``'s ``bpy`` (``app=None``) made ``library_host._wake``, ``worker_queue.drive`` and
``parallel_access.chosen``, which import ``bpy`` inside a function and expect no ``bpy`` in a host test, fail in
``test_native_library_leases`` and the ``test_native_worker_*`` files, which pass alone. So:

* ``Loader`` notes the stand-ins each file's import put in for Blender's modules, puts each changed entry back
  exactly as it was before that import (a real module or None included), on every way out of the import (it raised,
  skipped, or discovery refused it), and holds them for that file: the next file imports as it would alone.
* ``FileModules`` puts them in place while the file's own tests (and its tear-downs) run, and takes them out after.
  A stand-in for Blender's modules left behind by the file's tests or tear-downs fails the run, named, and is taken
  out (``run_host_tests.IsolatedResult`` checks each test; this catches what the module and class fixtures leave).

What it does not do: a test helper module imported by two files gives its import-time stand-in to the first only (the
second gets the cached helper and no change), and a product module keeps the ``bpy`` it bound when it was imported. A
stand-in a file needs while its tests run belongs in that file (or a fixture it calls), not in a shared import. Only
whole files are loaded through this: the runner names files or discovers the folder. One load at a time: a
``load_tests`` hook that loads another file through the same loader takes the outer file's snapshot with it.

Standard library only.
"""

import contextlib
import os
from pathlib import Path
import sys
import types
import unittest

HERE = Path(__file__).resolve().parent
PRODUCT = (str(HERE.parents[2] / "scripts"),)   # Folders whose modules are the product's.
TESTS = (str(HERE),)
_MISSING = object()
# Blender's own modules: outside Blender, an entry under these names (or below them) that no import loaded is a stand-in.
BLENDER_MODULES = frozenset({"bpy", "_bpy", "bpy_types", "bpy_extras", "bmesh", "mathutils", "gpu", "gpu_extras", "blf",
                             "bl_math", "bl_ui", "bl_operators", "addon_utils", "aud", "idprop", "imbuf", "freestyle"})
_real = {}   # A module file's path -> its real path (asked once per file).


def _inside(module, folders):
    """True for a module an import loaded from a file under one of ``folders``."""
    path = getattr(module, "__file__", None)
    if not isinstance(path, str) or getattr(module, "__spec__", None) is None:
        return False
    real = _real.get(path)
    if real is None:
        real = _real[path] = os.path.realpath(path)
    return any(real.startswith(os.path.realpath(folder) + os.sep) for folder in folders)


def _came_from(value):
    """The module a global that is no module came from: the one its ``__module__`` names, as an import or the
    package would give it now, when that module's own name for it is this very object. None otherwise."""
    try:
        name, own = getattr(value, "__module__", None), getattr(value, "__name__", None)
        if not isinstance(name, str) or not isinstance(own, str):
            return None
        candidates = [sys.modules.get(name)]
        walked = sys.modules.get(name.partition(".")[0])
        for part in name.split(".")[1:]:
            walked = vars(walked).get(part) if isinstance(walked, types.ModuleType) else None
        candidates.append(walked)
        for module in candidates:
            if isinstance(module, types.ModuleType) and vars(module).get(own) is value:
                return module
    except Exception:  # noqa: BLE001 - a global that cannot be asked holds no module for this.
        return None
    return None


def held(module, product=PRODUCT, tests=TESTS):
    """``{name: module}`` of the product modules test module ``module`` holds (see the module's text)."""
    found, seen, queue = {}, {id(module)}, [module]
    while queue:
        values = list(vars(queue.pop(0)).values())
        owners = [value if isinstance(value, types.ModuleType) else _came_from(value) for value in values]
        # Modules held by name first, then the modules the other names came from.
        for direct in (True, False):
            for value, owner in zip(values, owners):
                if owner is None or (value is owner) is not direct:
                    continue
                if _inside(owner, product):
                    found.setdefault(owner.__name__, owner)
                elif _inside(owner, tests) and id(owner) not in seen:
                    seen.add(id(owner))
                    queue.append(owner)
    return found


@contextlib.contextmanager
def bound(modules):
    """Inside the block ``sys.modules`` holds each of ``modules`` under its name, and its parent package holds it as
    its attribute. Afterwards each is as it was, unless something else replaced it meanwhile."""
    undo = []

    def put(mapping, key, module):
        before = mapping.get(key, _MISSING)
        if before is not module:
            undo.append((mapping, key, before, module))
            mapping[key] = module
    for name in sorted(modules, key=lambda name: name.count(".")):   # A package before its submodules.
        put(sys.modules, name, modules[name])
    for name, module in modules.items():
        parent = sys.modules.get(name.rpartition(".")[0])
        if isinstance(parent, types.ModuleType):
            put(vars(parent), name.rpartition(".")[2], module)
    try:
        yield
    finally:
        for mapping, key, before, ours in reversed(undo):
            if mapping.get(key, _MISSING) is ours:
                if before is _MISSING:
                    del mapping[key]
                else:
                    mapping[key] = before


def _packages(product):
    """``{name: package}`` of the product's packages ``sys.modules`` holds."""
    return {name: package for name, package in list(sys.modules.items())
            if isinstance(package, types.ModuleType) and hasattr(package, "__path__") and _inside(package, product)}


def parted(product=PRODUCT):
    """Names of the product modules a product package holds as an attribute while ``sys.modules`` holds another object
    or nothing under that name: there ``from package import x`` and the product's own ``from .x import`` part."""
    found = set()
    for name, package in _packages(product).items():
        for attribute, value in list(vars(package).items()):
            full = name + "." + attribute
            if (isinstance(value, types.ModuleType) and value.__name__ == full and sys.modules.get(full) is not value
                    and _inside(value, product)):
                found.add(full)
    return found


def _stand_in(value):
    """True for a ``sys.modules`` value no import loaded: anything but a module with a spec (None included)."""
    return not isinstance(value, types.ModuleType) or getattr(value, "__spec__", None) is None


def blender_entries():
    """``{name: value}`` of every ``sys.modules`` entry under Blender's modules' names, real or not, exactly."""
    return {name: value for name, value in list(sys.modules.items()) if name.partition(".")[0] in BLENDER_MODULES}


def blender_stand_ins():
    """``{name: value}`` of the stand-ins for Blender's modules ``sys.modules`` holds now."""
    return {name: value for name, value in blender_entries().items() if _stand_in(value)}


def _changed(before, after):
    """Names whose entry differs between two ``blender_entries()`` (added, replaced or removed)."""
    return sorted(name for name in set(before) | set(after)
                  if before.get(name, _MISSING) is not after.get(name, _MISSING))


def _set(entries, names):
    """``sys.modules`` holds exactly ``entries[name]`` (None too) under each of ``names``; nothing where it has none or
    ``_MISSING``."""
    for name in names:
        value = entries.get(name, _MISSING)
        if value is _MISSING:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = value


def _settled(before):
    """What a file's import changed among Blender's modules' entries that is a stand-in's doing (``{name: value}``,
    ``_MISSING`` for an entry it removed), after putting each changed entry back exactly as ``before`` held it. A real
    module the import loaded under such a name (none outside Blender, unless a wheel provides it) stays loaded."""
    after = blender_entries()
    own = {}
    for name in _changed(before, after):
        now = after.get(name, _MISSING)
        if now is _MISSING or _stand_in(now):
            own[name] = now
    _set(before, own)
    return own


def _report(line):
    print("\n" + line, flush=True)


@contextlib.contextmanager
def kept_whole(label, product=PRODUCT, report=None):
    """Afterwards no product module is parted (``parted``) that wasn't before the block: each the block parted gets
    back the package attribute and the ``sys.modules`` entry it had before (or neither), and ``report`` names them."""
    before, entries = parted(product), dict(sys.modules)
    attributes = {name: dict(vars(package)) for name, package in _packages(product).items()}
    try:
        yield
    finally:
        put_back = sorted(parted(product) - before)
        for name in put_back:
            parent, _, attribute = name.rpartition(".")
            package = sys.modules.get(parent)
            had = attributes.get(parent, {}).get(attribute, _MISSING)
            if isinstance(package, types.ModuleType):
                if had is _MISSING:
                    vars(package).pop(attribute, None)
                else:
                    vars(package)[attribute] = had
            if entries.get(name, _MISSING) is _MISSING:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = entries[name]
        if put_back:
            (report or _report)("MODULE PARTED %s by %s: put back as before its tests (an import inside a "
                                "sys.modules patch, or a sys.modules entry removed)" % (", ".join(put_back), label))


class FileModules(unittest.TestSuite):
    """One test file's tests, run while the product imports the modules that file holds, and leaving no module
    parted that wasn't before them."""

    def __init__(self, tests=(), modules=None, label="a test file", product=PRODUCT, stand_ins=None):
        super().__init__(tests)
        self.modules, self.label, self.product = dict(modules or {}), label, product
        # Blender stand-ins this file's import put in (_MISSING: removed by it), in place only while its tests run.
        self.stand_ins = dict(stand_ins or {})

    def run(self, result, debug=False):
        nested = getattr(result, "_testRunEntered", False) is not False
        before = blender_entries()
        ours = dict(before)
        ours.update(self.stand_ins)
        ours = {name: value for name, value in ours.items() if value is not _MISSING}
        _set(ours, _changed(before, ours))
        try:
            with kept_whole(self.label, self.product), bound(self.modules):
                super().run(result, debug)
                if nested:
                    # The file's last class and its module are torn down here, inside the block, as unittest does at
                    # the end of a whole run; otherwise they would run when the next file's first test starts.
                    self._tearDownPreviousClass(None, result)
                    self._handleModuleTearDown(result)
                    result._previousTestClass = None
        finally:
            after = blender_entries()
            left = [name for name in _changed(ours, after) if name in after and _stand_in(after[name])]
            _set(before, _changed(before, after))
            if left:
                try:
                    raise AssertionError(
                        "stand-in module(s) %s for Blender's modules outlived %s's tests (a class or module fixture, "
                        "or a test the per-test check missed); taken out so later files see what they would alone. "
                        "Stop every sys.modules patch in reverse order, with addCleanup." % (", ".join(left), self.label))
                except AssertionError:
                    result.addError(unittest.suite._ErrorHolder("stand-ins (%s)" % self.label), sys.exc_info())
        return result


class Loader(unittest.TestLoader):
    """A file's tests as one ``FileModules`` suite, for named files and for discovery alike."""

    product, tests = PRODUCT, TESTS
    _before_import = None   # blender_entries() just before the file being loaded was imported, until settled.
    _own = None             # What that import put in, settled: the file's own stand-ins.

    def _importing(self):
        self._settle()
        self._before_import, self._own = blender_entries(), None

    def _settle(self):
        """Puts back what the last import changed among Blender's modules' entries; idempotent. Called on every way
        out of an import: a file that raised, skipped or was refused after its import leaves the next file nothing."""
        if self._before_import is not None:
            self._own, self._before_import = _settled(self._before_import), None
        return self._own or {}

    def _get_module_from_name(self, name):   # Discovery's import of each file.
        self._importing()
        try:
            return super()._get_module_from_name(name)
        except BaseException:   # Discovery turns it into a failed or skipped test without loadTestsFromModule.
            self._settle()
            raise

    def loadTestsFromName(self, name, module=None):   # A named file's import (and what unittest makes of a failure).
        if module is None:
            self._importing()
        try:
            return super().loadTestsFromName(name, module)
        finally:
            self._settle()
            self._own = None

    def discover(self, start_dir, pattern="test*.py", top_level_dir=None):
        try:
            return super().discover(start_dir, pattern, top_level_dir)
        finally:   # Discovery can end after an import without loading it (a file it refuses, a test it can't make).
            self._settle()
            self._own = None

    def loadTestsFromModule(self, module, *, pattern=None):
        try:
            loaded = super().loadTestsFromModule(module, pattern=pattern)   # A load_tests hook runs before the settle.
        finally:
            stand_ins, self._own = self._settle(), None
        return FileModules([loaded], held(module, self.product, self.tests), module.__name__, self.product, stand_ins)
