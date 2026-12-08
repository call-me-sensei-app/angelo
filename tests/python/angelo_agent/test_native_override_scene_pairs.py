# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No ``temp_override`` gives ``window`` (or ``screen``) together with ``scene`` or ``view_layer`` in one call. No
Blender.

``CTX_wm_window_set`` (``context.cc``) sets the window's own scene and clears ``scene`` from the override's members, so
``bpy.context.temp_override(window=W, scene=S)`` runs on W's scene, silently, not on S; a ``screen`` that switches the
window's workspace reaches the same setter. A GUI test that exports "the QA scene" that way checks the window's scene
and passes checking the wrong thing (2.3.0 review: ``test_blender_fal_trellis_gui`` exported the startup scene with
``use_active_scene`` and passed). The fork refuses only a ``view_layer`` of another scene (``bpy_rna_context.cc``); a
dropped ``scene`` stays silent. The form that works is nested: the window first, then ``scene``, ``view_layer`` and the
rest inside it.

A bounded lint over every Python file under tests/python and the add-on and Angelo script folders. It sees explicit
keywords, ``**{...}`` unpacks and ``**dict(...)`` with keyword arguments (nested unpacks of either too), and a call to
a function that forwards its own ``**kwargs`` into a ``temp_override`` naming ``window`` or ``screen``, bound by name in
its module, by ``from module import name`` or as ``alias.name`` after ``import module [as alias]`` (modules are matched
by their file name, so two files of one name share their wrappers). It does not see a mapping built elsewhere and
unpacked by name (``ctx = context.copy(); temp_override(window=w, **ctx)``), ``dict()`` given a positional mapping,
``package.module.name(...)`` after an unaliased dotted import, ``functools.partial``, ``getattr`` or a re-bound alias.
A call written flat on purpose (a test of the rule itself) carries the comment ``# override pair: flat on purpose`` on
one of its own lines: the comment excuses the one flat call whose lines it is on, and a comment on the lines of no
flat call, or of two, fails.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import functools
import io
import tokenize
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FOLDERS = (ROOT / "tests" / "python", ROOT / "scripts" / "addons_core" / "angelo_agent", ROOT / "scripts" / "angelo")
# Ours: a file here that does not parse is a failure, not skipped.
OWNED = (ROOT / "tests" / "python" / "angelo_agent", ROOT / "tests" / "python" / "angelo_review",
         ROOT / "scripts" / "addons_core" / "angelo_agent", ROOT / "scripts" / "angelo")
WINDOWING = frozenset({"window", "screen"})
DROPPED = frozenset({"scene", "view_layer"})
ON_PURPOSE = "# override pair: flat on purpose"


def _names(value):
    """Keyword names an unpacked ``**value`` shows in the source: a dict literal's string keys and ``dict(...)``'s
    keywords, nested unpacks included."""
    names = set()
    if isinstance(value, ast.Dict):
        for key, item in zip(value.keys, value.values):
            if key is None:
                names |= _names(item)
            elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                names.add(key.value)
    elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dict":
        for keyword in value.keywords:
            names |= {keyword.arg} if keyword.arg is not None else _names(keyword.value)
    return names


def _keywords(call):
    """Keyword names ``call`` gives, and the names of the mappings it unpacks by name."""
    names, forwarded = set(), []
    for keyword in call.keywords:
        if keyword.arg is not None:
            names.add(keyword.arg)
        elif isinstance(keyword.value, ast.Name):
            forwarded.append(keyword.value.id)
        else:
            names |= _names(keyword.value)
    return names, forwarded


def _is_override(call):
    return isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "temp_override"


def wrappers(tree):
    """Names of this module's functions that pass their own ``**kwargs`` into a window or screen override."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.args.kwarg is not None:
            for call in ast.walk(node):
                if _is_override(call):
                    names, forwarded = _keywords(call)
                    if names & WINDOWING and node.args.kwarg.arg in forwarded:
                        found.add(node.name)
    return found


def _bound(tree, by_module):
    """``(local names, {module alias: wrapper names})`` of the wrappers ``tree`` can call: its own, those it imports
    by name and those of the modules it imports. ``by_module`` maps a module's name (dotted or its last part) to its
    wrappers."""
    local, modules = set(wrappers(tree)), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            own = by_module.get(node.module) or by_module.get(node.module.rpartition(".")[2], set())
            local |= {alias.asname or alias.name for alias in node.names if alias.name in own}
        elif isinstance(node, ast.Import):
            for alias in node.names:
                own = by_module.get(alias.name) or by_module.get(alias.name.rpartition(".")[2])
                if own:
                    modules[alias.asname or alias.name] = own
    return local, modules


def _marks(text):
    """Line numbers of the on-purpose comments (comment tokens only, never a string)."""
    try:
        return {token.start[0] for token in tokenize.generate_tokens(io.StringIO(text).readline)
                if token.type == tokenize.COMMENT and ON_PURPOSE in token.string}
    except (tokenize.TokenError, SyntaxError):
        return set()


def scan(text, tree=None, by_module=None):
    """``(flat, unused)``: ``(line, names)`` of each call that gives ``window`` or ``screen`` with ``scene`` or
    ``view_layer`` at once (not excused by a mark), and the lines of marks that excuse no call or more than one."""
    tree = tree or ast.parse(text)
    local, modules = _bound(tree, by_module or {})
    marks, used, flat = _marks(text), {}, []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        names, _forwarded = _keywords(node)
        if not names & DROPPED:
            continue
        func = node.func
        if _is_override(node):
            pair = bool(names & WINDOWING)
        elif isinstance(func, ast.Name):
            pair = func.id in local
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            pair = func.attr in modules.get(func.value.id, ())
        else:
            pair = False
        if not pair:
            continue
        excused = [line for line in marks if node.lineno <= line <= node.end_lineno]
        if excused:
            for line in excused:
                used[line] = used.get(line, 0) + 1
        else:
            flat.append((node.lineno, sorted(names)))
    unused = sorted(line for line in marks if used.get(line, 0) != 1)
    return sorted(flat), unused


@functools.cache   # Read when a test asks, not when discovery imports this file.
def _sources():
    """``[(path, text, tree)]`` of every file in ``FOLDERS`` (each once) and ``[path]`` of owned files that did not
    parse. An upstream fixture that is not a Python 3 source is left out."""
    found, broken, seen = [], [], set()
    for folder in FOLDERS:
        for path in sorted(folder.rglob("*.py")):
            if path in seen:
                continue
            seen.add(path)
            try:
                text = path.read_text(encoding="utf-8")
                found.append((path, text, ast.parse(text)))
            except (SyntaxError, UnicodeDecodeError, ValueError):
                if any(path.is_relative_to(owned) for owned in OWNED):
                    broken.append(path)
    return found, broken



class SourceTests(unittest.TestCase):
    def test_every_folder_is_read_and_every_file_of_ours_parses(self):
        sources, broken = _sources()
        for folder in FOLDERS:
            with self.subTest(folder=folder.relative_to(ROOT).as_posix()):
                self.assertTrue(any(path.is_relative_to(folder) for path, _text, _tree in sources))
        self.assertEqual([path.relative_to(ROOT).as_posix() for path in broken], [])

    def test_no_override_gives_a_window_its_scene_or_view_layer_in_the_same_call(self):
        sources, _broken = _sources()
        by_module = {}
        for path, _text, tree in sources:
            own = wrappers(tree)
            if own:
                by_module.setdefault(path.stem, set()).update(own)
        found = []
        for path, text, tree in sources:
            flat, unused = scan(text, tree, by_module)
            name = path.relative_to(ROOT).as_posix()
            found += ["%s:%d %s" % (name, line, names) for line, names in flat]
            found += ["%s:%d the mark excuses no flat call, or more than one" % (name, line) for line in unused]
        self.assertEqual(found, [], "give the window first and scene / view_layer in a nested temp_override")

    def test_the_rules_own_tests_are_the_only_flat_calls(self):
        sources, _broken = _sources()
        marked = sorted(path.relative_to(ROOT).as_posix() for path, text, _tree in sources if _marks(text))
        self.assertEqual(marked, ["tests/python/angelo_agent/test_blender_context_override_pair.py",
                                  "tests/python/angelo_agent/test_native_stage_override_pair.py"])


class DetectorTests(unittest.TestCase):
    def assertFlat(self, text, count, by_module=None):
        self.assertEqual(len(scan(text, by_module=by_module)[0]), count, text)

    def test_each_way_of_naming_the_pair_is_found(self):
        for text in ("bpy.context.temp_override(window=w, scene=s)\n",
                     "bpy.context.temp_override(window=w, area=a, view_layer=v)\n",
                     "bpy.context.temp_override(screen=c, scene=s)\n",
                     "bpy.context.temp_override(window=w, **{'scene': s})\n",
                     "bpy.context.temp_override(**{'window': w, **{'scene': s}})\n",
                     "bpy.context.temp_override(window=w, **dict(scene=s))\n",
                     "bpy.context.temp_override(window=w,\n                          scene=s)\n"):
            with self.subTest(text=text):
                self.assertFlat(text, 1)

    def test_a_wrapper_is_found_where_it_is_bound_and_only_there(self):
        wrapper = "def override(**extra):\n    return bpy.context.temp_override(window=w, **extra)\n\n\n"
        self.assertFlat(wrapper + "with override(scene=s):\n    pass\n", 1)   # Found in its own module, unseeded.
        qa = {"bevel_card_qa": {"override"}}
        self.assertFlat("import bevel_card_qa as qa\n\nwith qa.override(view_layer=v):\n    pass\n", 1, qa)
        self.assertFlat("from bevel_card_qa import override\n\nwith override(scene=s):\n    pass\n", 1, qa)
        # Another module's unrelated override(**context) of the same name is not the wrapper.
        self.assertFlat("import view_source_fakes as fakes\n\nfakes.override(scene=s)\n", 0, qa)
        self.assertFlat("def override(**context):\n    return dict(context)\n\n\noverride(scene=s)\n", 0, qa)

    def test_the_nested_form_and_overrides_without_the_pair_pass(self):
        for text in (
                "with bpy.context.temp_override(window=w), "
                "bpy.context.temp_override(scene=s, view_layer=v):\n    pass\n",
                "bpy.context.temp_override(window=w, area=a, region=r)\n",
                "bpy.context.temp_override(scene=s, view_layer=v)\n",
                "def override(**extra):\n    return bpy.context.temp_override(window=w, **extra)\n\n\n"
                "with override(object=o):\n    pass\n"):
            with self.subTest(text=text):
                self.assertFlat(text, 0)

    def test_a_mark_excuses_exactly_one_call_on_its_own_lines_and_only_as_a_comment(self):
        marked = "bpy.context.temp_override(window=w,  # override pair: flat on purpose\n    scene=s)\n"
        self.assertEqual(scan(marked), ([], []))
        elsewhere = "# override pair: flat on purpose\n\nbpy.context.temp_override(window=w, scene=s)\n"
        self.assertEqual(scan(elsewhere), ([(3, ["scene", "window"])], [1]))
        in_a_string = "bpy.context.temp_override(window=w, scene=s, note='# override pair: flat on purpose')\n"
        self.assertEqual(len(scan(in_a_string)[0]), 1)
        two = ("f(bpy.context.temp_override(window=w, scene=s), bpy.context.temp_override(window=w, scene=t))"
               "  # override pair: flat on purpose\n")
        self.assertEqual(scan(two), ([], [1]))


if __name__ == "__main__":
    unittest.main()
