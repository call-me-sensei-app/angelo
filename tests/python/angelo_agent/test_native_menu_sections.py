# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's sections in Blender's own menus draw in their documented order, whatever order the modules register in.
No Blender.

Blender draws the functions appended to a menu in the order they were appended. On the 2.2.0 candidate d6c1755433d,
Edit Bevels (bevel_edit_tool) registered after Loops (loops_menu) and drew below it in the Edge menu, though Loops is
that menu's last entry (doc/angelo/features.rst); ``test_blender_loops_menu`` pressed End in the Edge menu and reached
Edit Bevels. ``menu_sections`` puts each menu end's sections back in rank order whenever one is added.

Covered:

* the order itself, on a stand-in for Blender's menu draw list (its append/prepend/remove as ``_bpy_types`` defines
  them): every registration order of LAST, FIRST and ordinary sections at both ends draws them by rank; adding again
  moves; removing one leaves the rest in place; another add-on's function keeps its place; a reload keeps the record;
* the sources, with every registration form the add-on uses (``bpy.types.X.append``, ``getattr(bpy.types, "X")`` and
  a name bound to it, a loop over a tuple of menu names): each documented order in ``DOCUMENTED`` follows from the
  sections' ranks (so Edit Bevels is pinned above Loops); a menu ordered through ``menu_sections`` takes no direct
  ``append``/``prepend``; LAST and FIRST are each the strict extreme of their menu end;
* the class guard: a Blender menu or header that two Angelo modules add to directly, at the same end, is either ordered
  through ``menu_sections`` or listed in ``UNORDERED`` with the reason no document states an order there.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import importlib.util
import itertools
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
MODULE = ADDON / "menu_sections.py"
HOST = re.compile(r"[A-Z0-9]+_(MT|HT|PT)_\w+")

# Orders a document states among Angelo's own sections of one Blender menu end: [module, ...] in drawing order.
DOCUMENTED = {
    ("VIEW3D_MT_edit_mesh_edges", "bottom"): (["bevel_edit_tool", "loops_menu"],
                                              "features.rst: Edge > Loops is the Edge menu's last entry"),
    ("VIEW3D_MT_edit_mesh_context_menu", "top"): (["loops_menu"], "features.rst: Loops at the top of the menu"),
    ("TOPBAR_MT_help", "bottom"): (["intro", "update_ui"], "app_identity.rst: Welcome to Angelo, then Check for "
                                   "Updates… and What's New"),
}

# Blender menus and headers that two Angelo modules add to directly at the same end, where the audit of 2026-12-02 found
# no document stating an order among Angelo's items. A new shared host fails until it is ordered or listed here.
UNORDERED = {
    ("STATUSBAR_HT_header", "append"):
        "status items: documents place them only 'right of the version number', which every append is",
    ("TOPBAR_HT_upper_bar", "append"):
        "Director's top-bar indicators (engine link, pending update), which can show together; their documents "
        "(engine_link.rst, updates_and_reports.rst) state no order between them",
    ("TOPBAR_MT_file_export", "append"):
        "File > Export entries (engine export, engine link, web export); no document orders them",
    ("TOPBAR_MT_render", "append"):
        "Render menu entries below Blender's (Render Region Over Last Render, Make Video from This Shot); "
        "render_region.rst and long_jobs.rst state no order between them",
    ("VIEW3D_MT_view", "append"):
        "3D View > View entries below Blender's (UV Checker, Angelo tools submenu); no document orders them",
}


class FakeMenu:
    """Blender's dynamic draw list as ``_bpy_types._GenericUI`` keeps it: the menu's own draw first; ``append`` adds
    after, ``prepend`` inserts at the front, ``remove`` ignores a function it does not hold."""

    def __init__(self, name):
        self.name = name
        self.funcs = [self.own]

    def own(self, drawn):
        drawn.append("<%s>" % self.name)

    def append(self, func):
        self.funcs.append(func)

    def prepend(self, func):
        self.funcs.insert(0, func)

    def remove(self, func):
        if func in self.funcs:
            self.funcs.remove(func)

    def draw(self):
        drawn = []
        for func in self.funcs:
            func(drawn)
        return drawn


def section(name):
    return lambda drawn: drawn.append(name)


def load(menus, module=None):
    """menu_sections.py alone (or run again into ``module``, as importlib.reload does), with stand-in menus."""
    fake_bpy = types.SimpleNamespace(types=types.SimpleNamespace(**menus))
    spec = importlib.util.spec_from_file_location("_angelo_menu_sections_under_test", MODULE)
    module = module or importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
        spec.loader.exec_module(module)
    return module


class Refusals(unittest.TestCase):
    """A refused ``add`` or ``remove`` changes nothing (2.2.0 final audit: ``add`` took the menu end's sections out,
    then its sort raised on an unorderable rank, so the menu lost them; ``remove`` took any ``end``)."""

    def test_an_unorderable_rank_leaves_the_menu_as_it_was(self):
        for rank in (None, "100", float("nan"), True, object()):
            with self.subTest(rank=rank):
                menu = FakeMenu("Edge")
                sections = load({"EDGE": menu})
                sections.add("EDGE", section("bevel"))
                sections.add("EDGE", section("loops"), sections.LAST)
                with self.assertRaises(ValueError):
                    sections.add("EDGE", section("new"), rank)
                self.assertEqual(menu.draw(), ["<Edge>", "bevel", "loops"])
                self.assertEqual([r for r, _s in sections._placed[("EDGE", "bottom")]], [sections.DEFAULT, sections.LAST])

    def test_an_unknown_end_is_refused_by_add_and_remove_alike(self):
        menu = FakeMenu("Edge")
        sections = load({"EDGE": menu})
        kept = section("kept")
        sections.add("EDGE", kept)
        for call in (lambda: sections.add("EDGE", section("x"), end="middle"),
                     lambda: sections.remove("EDGE", kept, end="middle")):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual(menu.draw(), ["<Edge>", "kept"])

    def test_a_menu_blender_lacks_is_refused_before_anything_changes(self):
        menu = FakeMenu("Edge")
        sections = load({"EDGE": menu})
        sections.add("EDGE", section("kept"))
        with self.assertRaises(AttributeError):
            sections.add("NO_SUCH_MENU", section("x"))
        self.assertEqual(menu.draw(), ["<Edge>", "kept"])
        self.assertNotIn(("NO_SUCH_MENU", "bottom"), sections._placed)


class Order(unittest.TestCase):
    def test_every_registration_order_draws_by_rank_at_both_ends(self):
        names = ("last", "bevel", "other", "first", "top_default")
        for order in itertools.permutations(range(len(names))):
            with self.subTest(order=order):
                edge, context = FakeMenu("Edge"), FakeMenu("Context")
                sections = load({"EDGE": edge, "CONTEXT": context})
                f = {name: section(name) for name in names}
                steps = (lambda: sections.add("EDGE", f["last"], sections.LAST),
                         lambda: sections.add("EDGE", f["bevel"]),
                         lambda: sections.add("EDGE", f["other"], sections.DEFAULT + 1),
                         lambda: sections.add("CONTEXT", f["first"], sections.FIRST, end="top"),
                         lambda: sections.add("CONTEXT", f["top_default"], end="top"))
                for index in order:
                    steps[index]()
                self.assertEqual(edge.draw(), ["<Edge>", "bevel", "other", "last"])
                self.assertEqual(context.draw(), ["first", "top_default", "<Context>"])

    def test_equal_ranks_keep_the_order_added(self):
        menu = FakeMenu("Edge")
        sections = load({"EDGE": menu})
        sections.add("EDGE", section("one"))
        sections.add("EDGE", section("two"))
        self.assertEqual(menu.draw(), ["<Edge>", "one", "two"])

    def test_adding_again_moves_and_removing_leaves_the_rest_in_place(self):
        menu = FakeMenu("Edge")
        sections = load({"EDGE": menu})
        a, b, c = section("a"), section("b"), section("c")
        sections.add("EDGE", a, sections.LAST)
        sections.add("EDGE", b)
        sections.add("EDGE", c, sections.DEFAULT + 1)
        sections.add("EDGE", a, sections.FIRST)
        self.assertEqual(menu.draw(), ["<Edge>", "a", "b", "c"])
        self.assertEqual(len(menu.funcs), 4, "each section once, however often it was added")
        sections.remove("EDGE", b)
        self.assertEqual(menu.draw(), ["<Edge>", "a", "c"])
        sections.remove("EDGE", b)   # Removing twice is harmless.
        sections.remove("EDGE", a)
        sections.remove("EDGE", c)
        self.assertEqual(menu.funcs, [menu.own])
        self.assertEqual(sections._placed, {})

    def test_another_add_ons_function_keeps_its_place_and_last_stays_last(self):
        menu = FakeMenu("Edge")
        sections = load({"EDGE": menu})
        sections.add("EDGE", section("loops"), sections.LAST)
        foreign = section("foreign")
        menu.append(foreign)   # Another add-on, after Angelo's first section.
        sections.add("EDGE", section("bevel"))
        self.assertEqual(menu.draw(), ["<Edge>", "foreign", "bevel", "loops"])

    def test_a_reload_keeps_the_record_of_placed_sections(self):
        menu = FakeMenu("Edge")
        sections = load({"EDGE": menu})
        loops = section("loops")
        sections.add("EDGE", loops, sections.LAST)
        load({"EDGE": menu}, module=sections)   # importlib.reload re-runs the module in its own namespace.
        sections.add("EDGE", section("bevel"))
        self.assertEqual(menu.draw(), ["<Edge>", "bevel", "loops"])
        sections.remove("EDGE", loops)
        self.assertEqual(menu.draw(), ["<Edge>", "bevel"])

    def test_an_unknown_end_is_refused(self):
        sections = load({"EDGE": FakeMenu("Edge")})
        with self.assertRaises(ValueError):
            sections.add("EDGE", section("x"), end="middle")


def text_of(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def sources():
    return [(path, ast.parse(path.read_text(encoding="utf-8"))) for path in sorted(ADDON.rglob("*.py"))]


def constants():
    """menu_sections' module-level integer ranks, read from its source."""
    found = {}
    for node in ast.parse(MODULE.read_text(encoding="utf-8")).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, int)):
            found[node.targets[0].id] = node.value.value
    return found


def rank_value(node, ranks):
    """A rank expression: an int, ``menu_sections.NAME``, or a sum or difference of those."""
    if node is None:
        return ranks["DEFAULT"]
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) == "menu_sections":
        return ranks[node.attr]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
        left, right = rank_value(node.left, ranks), rank_value(node.right, ranks)
        return left + right if isinstance(node.op, ast.Add) else left - right
    raise ValueError("rank %s is not a constant expression" % ast.unparse(node))


def ordered_sections(trees, ranks):
    """[(module, host, end, rank, rank source)] for every ``menu_sections.add("<host>", f, ...)`` call."""
    found = []
    for path, tree in trees:
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "add"
                    and getattr(node.func.value, "id", None) == "menu_sections"):
                host = text_of(node.args[0]) if node.args else None
                end = next((text_of(k.value) for k in node.keywords if k.arg == "end"), "bottom")
                rank = node.args[2] if len(node.args) > 2 else next(
                    (k.value for k in node.keywords if k.arg == "rank"), None)
                found.append((path.stem, host, end, rank_value(rank, ranks),
                              ast.unparse(rank) if rank is not None else "DEFAULT"))
    return found


def _strings(node, tuples):
    """The menu names an expression can hold: a literal, or a name bound to a tuple/list of literals."""
    if text_of(node) is not None:
        return [text_of(node)]
    if isinstance(node, ast.Name) and node.id in tuples:
        return tuples[node.id]
    return []


def _literal_tuple(node):
    if isinstance(node, (ast.Tuple, ast.List)) and node.elts and all(text_of(e) is not None for e in node.elts):
        return [text_of(e) for e in node.elts]
    return None


def _is_types(node):
    return isinstance(node, ast.Attribute) and node.attr == "types" and getattr(node.value, "id", None) == "bpy"


def _hosts_of(node, tuples, bound):
    """Menus ``node`` names: ``bpy.types.X``, ``getattr(bpy.types, E[, default])``, or a name bound to either."""
    if isinstance(node, ast.Attribute) and _is_types(node.value):
        return [node.attr]
    if (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "getattr" and node.args
            and _is_types(node.args[0]) and len(node.args) >= 2):
        return _strings(node.args[1], tuples)
    if isinstance(node, ast.Name):
        return bound.get(node.id, [])
    return []


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _own_nodes(scope):
    """The nodes of one Python scope, not those of the functions or classes defined inside it (those are scopes of
    their own); the nested definitions themselves are yielded, so the caller can enter them."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, _SCOPES):
            stack.extend(ast.iter_child_nodes(node))


def direct_additions(trees):
    """{(host, 'append'|'prepend'): {module}} for every direct addition of a draw function to a Blender UI class.

    Each scope is read in source order, so a name resolves to the menu it held at the call; a nested function starts
    from the names its enclosing scope held where it was defined, and its own assignments stay its own."""
    found = {}

    def scan(path, scope, tuples, bound):
        nodes = sorted((n for n in _own_nodes(scope) if isinstance(n, (ast.For, ast.Assign, ast.Call) + _SCOPES)),
                       key=lambda n: (n.lineno, n.col_offset, not isinstance(n, (ast.For, ast.Assign))))
        tuples, bound = dict(tuples), dict(bound)
        for node in nodes:
            if isinstance(node, ast.For):
                if isinstance(node.target, ast.Name):
                    names = _literal_tuple(node.iter)
                    if names is None and isinstance(node.iter, ast.Name):
                        names = tuples.get(node.iter.id)
                    if names:
                        tuples[node.target.id] = names
            elif isinstance(node, ast.Assign):
                if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    hosts = _hosts_of(node.value, tuples, {})
                    if hosts:
                        bound[node.targets[0].id] = hosts
                    else:
                        bound.pop(node.targets[0].id, None)
            elif isinstance(node, _SCOPES):
                scan(path, node, tuples, bound)
            elif isinstance(node.func, ast.Attribute) and node.func.attr in ("append", "prepend"):
                for host in _hosts_of(node.func.value, tuples, bound):
                    if HOST.fullmatch(host):
                        found.setdefault((host, node.func.attr), set()).add(path.stem)

    for path, tree in trees:
        module_tuples = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                values = _literal_tuple(node.value)
                if values is not None:
                    module_tuples[node.targets[0].id] = values
        scan(path, tree, module_tuples, {})
    return found


class Sources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ranks = constants()
        cls.trees = sources()
        cls.ordered = ordered_sections(cls.trees, cls.ranks)
        cls.direct = direct_additions(cls.trees)

    def test_the_scans_read_every_registration_form(self):
        self.assertEqual({"FIRST", "DEFAULT", "LAST"} - set(self.ranks), set())
        self.assertGreaterEqual(len(self.ordered), 5, "read too few menu_sections calls to prove anything")
        for module, host, end, _, _ in self.ordered:
            self.assertIsNotNone(host, "%s: menu_sections.add needs the menu's idname as a literal" % module)
            self.assertIn(end, ("bottom", "top"), module)
        # One of each form the add-on uses, so a reader that stopped seeing one fails here, not silently.
        self.assertIn("update_ui", self.direct.get(("STATUSBAR_HT_header", "append"), ()))        # bpy.types.X
        self.assertIn("shot_capture_ui", self.direct.get(("TOPBAR_MT_render", "append"), ()))     # loop + bound getattr
        self.assertIn("settings_import_ui", self.direct.get(("USERPREF_MT_save_load", "append"), ()))   # getattr(...)
        self.assertIn("media_menus", self.direct.get(("ASSETBROWSER_MT_context_menu", "append"), ()))   # bound literal
        self.assertIn("render_engines", self.direct.get(("TOPBAR_MT_render", "prepend"), ()))

    def test_a_rebound_name_counts_at_the_menu_it_held(self):
        source = (
            "import bpy\n"
            "def register():\n"
            "    menu = bpy.types.TOPBAR_MT_help\n"
            "    menu.append(draw)\n"
            "    menu = getattr(bpy.types, 'TOPBAR_MT_render')\n"
            "    menu.append(draw)\n"
            "    other = bpy.types.VIEW3D_MT_view\n"
            "    other = None\n"
            "    other.append(draw)\n")
        found = direct_additions([(Path("rebinding.py"), ast.parse(source))])
        self.assertEqual(found, {("TOPBAR_MT_help", "append"): {"rebinding"},
                                 ("TOPBAR_MT_render", "append"): {"rebinding"}})

    def test_a_nested_scope_keeps_its_own_names(self):
        source = (
            "import bpy\n"
            "def register():\n"
            "    menu = bpy.types.TOPBAR_MT_help\n"
            "    def helper():\n"
            "        menu = None\n"
            "        menu.append(draw)\n"
            "    def closure():\n"
            "        menu.prepend(draw)\n"
            "    menu.append(draw)\n")
        found = direct_additions([(Path("scopes.py"), ast.parse(source))])
        self.assertEqual(found, {("TOPBAR_MT_help", "append"): {"scopes"}, ("TOPBAR_MT_help", "prepend"): {"scopes"}})

    def test_documented_orders_follow_from_the_ranks(self):
        for (host, end), (modules, why) in DOCUMENTED.items():
            with self.subTest(host=host, end=end):
                placed = sorted((rank, module) for module, h, e, rank, _ in self.ordered if (h, e) == (host, end))
                self.assertEqual([module for _, module in placed], modules, why)
                ranks = [rank for rank, _ in placed]
                self.assertEqual(len(set(ranks)), len(ranks), "%s: equal ranks leave the order to registration" % why)

    def test_last_and_first_are_the_strict_extremes_of_their_menu_end(self):
        places = {}
        for module, host, end, rank, source in self.ordered:
            places.setdefault((host, end), []).append((rank, module, source))
        for place, entries in places.items():
            for claim, pick in (("menu_sections.LAST", max), ("menu_sections.FIRST", min)):
                claimed = [entry for entry in entries if entry[2] == claim]
                if not claimed:
                    continue
                with self.subTest(place=place, claim=claim):
                    self.assertEqual(len(claimed), 1, "%s claimed by %s" % (claim, [e[1] for e in claimed]))
                    others = [entry for entry in entries if entry is not claimed[0]]
                    self.assertTrue(all(pick(claimed[0][0], other[0]) == claimed[0][0] != other[0] for other in others),
                                    "%s at %s is not alone at its end: %s" % (claim, place, entries))

    def test_loops_holds_the_places_features_rst_gives_it(self):
        sources_of = {(m, h, e): s for m, h, e, _, s in self.ordered}
        self.assertEqual(sources_of.get(("loops_menu", "VIEW3D_MT_edit_mesh_edges", "bottom")), "menu_sections.LAST")
        self.assertEqual(sources_of.get(("loops_menu", "VIEW3D_MT_edit_mesh_context_menu", "top")),
                         "menu_sections.FIRST")

    def test_an_ordered_menu_takes_no_direct_additions(self):
        ordered_hosts = {host for _, host, _, _, _ in self.ordered}
        for (host, how), modules in sorted(self.direct.items()):
            with self.subTest(host=host):
                self.assertNotIn(host, ordered_hosts, "%s %s %s directly, outside menu_sections' order"
                                 % (sorted(modules), how, host))

    def test_a_shared_menu_is_ordered_or_audited(self):
        for key, modules in sorted(self.direct.items()):
            if len(modules) > 1:
                with self.subTest(host=key):
                    self.assertIn(key, UNORDERED, "%s add to %s directly at the same end: order them through "
                                  "menu_sections, or record in UNORDERED why no order is stated"
                                  % (sorted(modules), key))

    def test_unordered_entries_are_still_shared(self):
        for key in UNORDERED:
            with self.subTest(host=key):
                self.assertGreater(len(self.direct.get(key, ())), 1, "%s is no longer shared: drop it from UNORDERED"
                                   % (key,))


if __name__ == "__main__":
    unittest.main()
