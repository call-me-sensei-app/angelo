# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An operator property whose empty value means "the active object" is never remembered between calls.

Blender keeps an operator's last property values and starts the next click (menu, F3, a button without that property
set) from them, unless the property is ``SKIP_SAVE``. A name property that falls back to the active object when empty
would then act on the object an earlier call named: Root Motion, Retarget, Pose Body or Rig from Markers run from F3
after a call that named another rig (a button, the agent) changed that rig instead (found 2026-12-01 by the twist-limit
suite on a branch whose Set Twist Limits had the same shape). The class: every add-on operator property read through
an empty-name fallback to the context, directly (``x if self.name else context...``) or through a module helper that
does so with its argument, is ``SKIP_SAVE``. ``test_blender_root_motion``
(``a_click_after_a_named_call_acts_on_the_active_rig``) proves the behaviour in the app.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"


def _mentions_context(node):
    return any(isinstance(n, ast.Name) and n.id == "context"
               or isinstance(n, ast.Attribute) and ast.unparse(n).startswith("context.") for n in ast.walk(node))


def _self_names(node):
    """``n`` for each ``self.n`` that ``node`` (a test such as ``self.a``, ``not self.a``, ``not (self.a or self.b)``)
    reads directly."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        node = node.operand
    parts = node.values if isinstance(node, ast.BoolOp) else [node]
    return {p.attr for p in parts if isinstance(p, ast.Attribute) and isinstance(p.value, ast.Name)
            and p.value.id == "self"}


def _fallback_helpers(tree):
    """{function name: (index, parameter name, {index: name} of the other parameters the fallback reads)} of the
    module's functions that turn one empty argument into something read from the context (``x if <param> else
    <...context...>``). The fallback works only when the call supplies the other parameters it reads
    (``context.active_object if context else None``), except one only tried first (``preferred or context...``)."""
    found = {}
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            args = [a.arg for a in fn.args.args]
            for node in ast.walk(fn):
                if (isinstance(node, ast.IfExp) and isinstance(node.test, ast.Name) and node.test.id in args
                        and _mentions_context(node.orelse)):
                    # The parameters the fallback reads (``context.active_object if context else None`` needs
                    # ``context``), except one only tried first in an ``or`` (``preferred or context...``).
                    tried = {n.id for o in ast.walk(node.orelse) if isinstance(o, ast.BoolOp)
                             and isinstance(o.op, ast.Or) for v in o.values[:-1] for n in ast.walk(v)
                             if isinstance(n, ast.Name)}
                    read = {n.id for n in ast.walk(node.orelse) if isinstance(n, ast.Name)}
                    kept = {n.id for o in ast.walk(node.orelse) if isinstance(o, ast.BoolOp)
                            and isinstance(o.op, ast.Or) for n in ast.walk(o.values[-1]) if isinstance(n, ast.Name)}
                    needs = {args.index(n): n for n in read if n in args and n != node.test.id
                             and (n not in tried or n in kept)}
                    found[fn.name] = (args.index(node.test.id), node.test.id, needs)
    return found


def _bound(call, index, name):
    """The expression ``call`` passes for the parameter at ``index`` named ``name`` (positionally or by keyword)."""
    if index < len(call.args) and not any(isinstance(a, ast.Starred) for a in call.args[:index + 1]):
        return call.args[index]
    return next((k.value for k in call.keywords if k.arg == name), None)


def _path_property(annotation):
    """Whether a property annotation is a file or folder path (``subtype`` FILE_PATH, DIR_PATH or FILE_NAME)."""
    return isinstance(annotation, ast.Call) and any(
        k.arg == "subtype" and isinstance(k.value, ast.Constant) and k.value.value in {"FILE_PATH", "DIR_PATH",
                                                                                         "FILE_NAME"}
        for k in annotation.keywords)


def _skip_save(annotation):
    """Whether a property annotation's ``options`` holds the ``SKIP_SAVE`` flag itself."""
    if not isinstance(annotation, ast.Call):
        return False
    options = next((k.value for k in annotation.keywords if k.arg == "options"), None)
    return (isinstance(options, (ast.Set, ast.Tuple, ast.List))
            and any(isinstance(e, ast.Constant) and e.value == "SKIP_SAVE" for e in options.elts))


def remembered(path):
    """[(class, property)] of ``path``'s classes whose property falls back to the context when empty and is not
    ``SKIP_SAVE``: passed for a helper's fallback parameter (with what that fallback reads supplied), tested inline
    (``x if self.n else <context>``), looked up with the context as the alternative (``find(self.n) or <context>``),
    or tested empty by an ``if`` whose branch reads the context (``if not (self.a or self.b): ... context ...``)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    helpers = _fallback_helpers(tree)
    out = []
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        props = {n.target.id: n for n in cls.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}
        used = set()
        for node in ast.walk(cls):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers:
                index, name, needs = helpers[node.func.id]
                arg = _bound(node, index, name)
                supplied = all(not (isinstance(v, ast.Constant) and v.value is None) for v in
                               (_bound(node, i, n) for i, n in needs.items()) if v is not None) and all(
                    _bound(node, i, n) is not None for i, n in needs.items())
                if arg is not None and supplied:
                    used |= _self_names(arg)
            elif isinstance(node, ast.IfExp) and _mentions_context(node.orelse):
                used |= _self_names(node.test)
            elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
                last = max((i for i, v in enumerate(node.values) if _mentions_context(v)), default=0)
                used |= {n.attr for v in node.values[:last] for n in ast.walk(v) if isinstance(n, ast.Attribute)
                         and isinstance(n.value, ast.Name) and n.value.id == "self"}
            elif (isinstance(node, ast.If) and isinstance(node.test, ast.UnaryOp)
                  and isinstance(node.test.op, ast.Not) and any(_mentions_context(b) for b in node.body)):
                # A branch that fills a path property itself (a file browser's suggested path) gives a default to
                # edit, not a target picked instead of a name: it stays remembered, as Blender's own paths do.
                filled = {t.attr for b in node.body for n in ast.walk(b) if isinstance(n, ast.Assign)
                          for t in n.targets if isinstance(t, ast.Attribute) and ast.unparse(t.value) == "self"
                          and t.attr in props and _path_property(props[t.attr].annotation)}
                used |= _self_names(node.test) - filled
        out += [(cls.name, name) for name in sorted(used) if name in props
                and ast.unparse(props[name].annotation).split("(")[0].endswith("StringProperty")
                and not _skip_save(props[name].annotation)]
    return out


class EmptyNameIsNeverRemembered(unittest.TestCase):
    def test_every_fallback_name_property_is_skip_save(self):
        found = {path.relative_to(ADDON).as_posix(): remembered(path) for path in sorted(ADDON.rglob("*.py"))}
        self.assertEqual({k: v for k, v in found.items() if v}, {})

    def test_the_scan_sees_both_shapes(self):
        """Held-out shapes (not the add-on's own), each caught without SKIP_SAVE and passed with it: a helper fallback
        (by position and by keyword; only when the call supplies what the fallback reads, never needing one only
        tried first), an inline fallback, every lookup before the context in an ``or`` chain
        (``get(self.n) or get(self.m) or context...``), a name ``if not (a or b)``
        falls back on and a name an ``if`` branch fills from the context. "SKIP_SAVE" in a description is not the
        flag. A name passed for another parameter, a name with no fallback, a boolean and a path property the
        branch fills itself are left alone."""
        source = '''
def _pick(context, name):
    return bpy.data.objects.get(name) if name else context.active_object

class A:
    target: StringProperty(name="Target")
    other: StringProperty(name="Other")
    def execute(self, context):
        obj = _pick(context, self.target)
        cam = bpy.data.objects.get(self.camera) if self.camera else context.scene.camera
        return self.other

class B:
    target: StringProperty(name="Target", options={'SKIP_SAVE'})
    camera: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    def execute(self, context):
        return _pick(context, self.target), (self.camera if self.camera else context.scene.camera)

class C:
    camera: StringProperty()
    def execute(self, context):
        return bpy.data.objects.get(self.camera) if self.camera else context.scene.camera

class D:
    rig: StringProperty(description="SKIP_SAVE")
    label: StringProperty()
    def execute(self, context):
        return _pick(name=self.rig, context=context), _pick(self.label and context, "fixed")

class F:
    rig: StringProperty()
    other: StringProperty()
    name: StringProperty()
    def execute(self, context):
        obj = bpy.data.objects.get(self.rig) or context.active_object
        lone = _pick(None, self.other)
        if not self.name:
            self.name = context.active_object.name

def _maybe(name, context=None):
    return bpy.data.objects.get(name) if name else (context.active_object if context else None)

class G:
    first: StringProperty()
    second: StringProperty()
    def execute(self, context):
        return _maybe(self.first), _maybe(self.second, context)

def _prefer(name, context, preferred=None):
    return bpy.data.objects.get(name) if name else (preferred or context.active_object)

class H:
    one: StringProperty()
    two: StringProperty()
    three: StringProperty()
    def execute(self, context):
        a = _prefer(self.one, context)
        b = bpy.data.objects.get(self.two) or bpy.data.objects.get(self.three) or context.active_object

class E:
    first: StringProperty()
    second: StringProperty(options={'SKIP_SAVE'})
    confirm: BoolProperty()
    path: StringProperty(subtype='FILE_PATH')
    def execute(self, context):
        if not (self.first or self.second):
            first = context.active_object
        if not self.path:
            self.path = context.blend_data.filepath
        if not self.confirm:
            return context.window_manager.invoke_confirm(self, None)
'''
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "shapes.py"
            path.write_text(source, encoding="utf-8")
            self.assertEqual(sorted(remembered(path)), [("A", "target"), ("C", "camera"), ("D", "rig"), ("E", "first"),
                                                        ("F", "name"), ("F", "rig"), ("G", "second"),
                                                        ("H", "one"), ("H", "three"), ("H", "two")])


if __name__ == "__main__":
    unittest.main()
