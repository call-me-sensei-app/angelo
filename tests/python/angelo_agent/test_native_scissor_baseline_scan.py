# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every draw path that reaches ``ui_kit.clip`` runs inside a draw callback's boundary (``scissor_rect.host``).

``ui_kit.clip`` cuts itself to its caller's clip, and ``gpu.state`` cannot always say whether the test is on, so a
host that draws a clipping kit component (a text field's text, a code block) must take Blender's scissor as it finds
it (``scissor_rect.host``); otherwise a rectangle an earlier draw left behind on the 3D view (Metal keeps it across
draws) becomes the component's clip and cuts what is drawn after it (2.2.0 F5b: the Bake card's Cancel and Bake after
its file-name field). This scan reads the add-on's source, follows calls back from ``ui_kit.clip`` (module functions
called by name or through a module alias, kit components through ``ui_kit.draw_op``'s table, card ops through
``card_draw._op``) and fails on a caller with no caller of its own (a draw callback, a host's entry) reached without
passing a function that opens the boundary before that call: a ``with scissor_rect.host():`` around it, or a
``scissor_rect.host().begin()`` statement of the function's own body ahead of it, as ``card_draw.draw``, the AI
Providers page and Markup do."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from collections import defaultdict
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
PACKAGE = "angelo_agent"


def _modules():
    for path in sorted(ADDON.rglob("*.py")):
        rel = path.relative_to(ADDON).with_suffix("")
        if "vendor" in rel.parts or "web_preview" in rel.parts:
            continue
        yield ".".join(rel.parts), path.read_text(encoding="utf-8")


def graph(sources=None):
    """``(callers, baseline)`` for ``sources`` (``(module, text)`` pairs; the add-on's own by default): for each
    ``(module, function)`` the ``(caller, (line, column))`` places that reach it, and for each function the position
    ranges its host boundary covers (``scissor_rect.host``: the rest of the ``with`` it is an item of, or the rest of
    the block after a ``host().begin()`` statement; ``@scissor_rect.hosted``: the whole function).

    Followed, as an over-approximation (a function that names another may call it): a module-level ``f`` named in
    the function (called, or handed on in a tuple such as Studio's panels); ``alias.f`` for an add-on module imported
    as ``alias``, ``(a if c else b).f`` included (chat_view's usage or goal card); ``obj.m`` for a method ``m`` that
    exactly one class of the add-on defines, on a receiver that is not an imported module, in its own module or one
    that imports it (Library's ``Painter.clip``).
    Kit components are reached from ``ui_kit.draw_op`` (its dispatch table)."""
    callers, baseline, top, methods = defaultdict(set), {}, defaultdict(set), defaultdict(set)
    parsed = [(name, ast.parse(text)) for name, text in (sources if sources is not None else _modules())]
    for name, tree in parsed:
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                top[name].add(node.name)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        methods[item.name].add((name, item.name))
    for name, tree in parsed:
        aliases, imported, foreign = {}, {}, set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                foreign.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and (node.level or (node.module or "").startswith(PACKAGE)):
                base = (node.module or "") if node.level else node.module[len(PACKAGE) + 1:]
                for alias in node.names:
                    target = (base + "." if base else "") + alias.name
                    if target in top:
                        aliases[alias.asname or alias.name] = target
                    elif base in top and alias.name in top[base]:
                        imported[alias.asname or alias.name] = (base, alias.name)
            elif isinstance(node, ast.ImportFrom):
                foreign.update(alias.asname or alias.name for alias in node.names)
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            here = (name, func.name)
            if _hosted(func):   # ``@scissor_rect.hosted``: all of it is one host.
                baseline.setdefault(here, []).append(((func.lineno, 0), (func.end_lineno, float("inf"))))
            for node in ast.walk(func):
                for target in _targets(node, name, top, aliases, imported, foreign, methods):
                    if target == ("scissor_rect", "host"):
                        baseline.setdefault(here, []).extend(_covers(func, node))
                    if target != here:
                        callers[target].add((here, (node.lineno, node.col_offset)))
    for name in top:   # ui_kit.draw_op draws every kit component by name from its table.
        if name.startswith("ui_kit_"):
            for function in top[name]:
                callers[(name, function)].add((("ui_kit", "draw_op"), (0, 0)))
    return callers, baseline


def _targets(node, name, top, aliases, imported, foreign, methods):
    """The ``(module, function)`` names ``node`` refers to (see ``graph``)."""
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        if node.id in top[name]:
            return [(name, node.id)]
        return [imported[node.id]] if node.id in imported else []
    if not (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load)):
        return []
    value = node.value
    receivers = [value.body, value.orelse] if isinstance(value, ast.IfExp) else [value]
    found = [(aliases[r.id], node.attr) for r in receivers if isinstance(r, ast.Name) and r.id in aliases]
    if found:
        return found
    if isinstance(value, ast.Name) and value.id in foreign:
        return []
    # A method only one class defines, reached only from its own module or one that imports it (an array's ``clip``
    # elsewhere is not Library's ``Painter.clip``).
    near = {name} | set(aliases.values()) | {module for module, _f in imported.values()}
    found = [target for target in methods.get(node.attr, ()) if target[0] in near]
    return found if len(methods.get(node.attr, ())) == 1 else []


def _covers(func, node):
    """The ``(start, end)`` positions a ``scissor_rect.host`` reference ``node`` covers in ``func``: after its call,
    to the end of the ``with`` it is an item of (later items included), or after a ``host().begin()`` statement, to
    the end of the block that statement is in (never past an if, try or loop it sits in)."""
    parent = {}
    for outer in ast.walk(func):
        for child in ast.iter_child_nodes(outer):
            parent[child] = outer
    call = parent.get(node)
    if not (isinstance(call, ast.Call) and call.func is node):
        return []
    end = lambda n: (n.end_lineno, n.end_col_offset)   # noqa: E731
    for outer in ast.walk(func):
        if isinstance(outer, ast.With) and any(item.context_expr is call for item in outer.items):
            return [(end(call), end(outer))]
    begin = parent.get(call)
    stmt = parent.get(parent.get(begin)) if isinstance(begin, ast.Attribute) and begin.attr == "begin" else None
    if isinstance(stmt, ast.Call):
        stmt = parent.get(stmt)
    if isinstance(stmt, (ast.Assign, ast.Expr)):
        holder = parent.get(stmt)
        for field in ("body", "orelse", "finalbody"):
            block = getattr(holder, field, None)
            if isinstance(block, list) and stmt in block:
                return [(end(stmt), end(block[-1]))]
    return []


def unguarded(callers, baseline, start=("ui_kit", "clip")):
    """Each path from ``start`` back to a function nothing reaches (a draw callback) on which no caller has opened
    its boundary (``scissor_rect.host``) around the place it reaches toward the clip: one opened only in cleanup,
    after it, under a condition, or in a ``with`` that ended before it guards nothing."""
    found, seen, stack = [], set(), [(start, (start,))]
    while stack:
        node, path = stack.pop()
        above = callers.get(node, set())
        if not above:
            if node != start:
                found.append(" <- ".join("%s.%s" % part for part in path))
            continue
        for caller, place in sorted(above):
            if any(first < place <= last for first, last in baseline.get(caller, ())):
                continue   # Inside the boundary, reached toward the clip.
            if caller not in seen:
                seen.add(caller)
                stack.append((caller, path + (caller,)))
    return found


def callbacks(sources=None):
    """``{(module, function): host_first}`` for every function the add-on registers with ``draw_handler_add``:
    ``host_first`` says whether it is ``@scissor_rect.hosted`` or its body opens its ``scissor_rect.host`` before
    anything but guards (imports, a
    docstring, assignments without calls, early returns) and keeps it to the end (a ``with`` that is the last
    statement, or a ``host().begin()`` statement whose rest of the body is one ``try`` with ``finally``)."""
    parsed = [(name, ast.parse(text)) for name, text in (sources if sources is not None else _modules())]
    functions = {(name, node.name): node for name, tree in parsed for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    found = {}
    for name, tree in parsed:
        imported = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                for alias in node.names:
                    imported[alias.asname or alias.name] = ((node.module or "") + "." + alias.name).strip(".")
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "draw_handler_add" and node.args):
                continue
            target = node.args[0]
            if isinstance(target, ast.Name) and (name, target.id) in functions:
                key = (name, target.id)
            elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                key = (imported.get(target.value.id, target.value.id), target.attr)
            else:
                continue
            if key in functions:
                found[key] = _host_first(functions[key])
    return found


def _is_host(call):
    return (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "host"
            and isinstance(call.func.value, ast.Name) and call.func.value.id == "scissor_rect")


def _calls_anything(node):
    return any(isinstance(inner, ast.Call) for inner in ast.walk(node))


def _hosted(func):
    """Whether ``func`` is decorated ``@scissor_rect.hosted``: all of it is one host."""
    return any(isinstance(d, ast.Attribute) and d.attr == "hosted" and isinstance(d.value, ast.Name)
               and d.value.id == "scissor_rect" for d in func.decorator_list)


def _host_first(func):
    if _hosted(func):
        return True
    body = func.body
    for index, stmt in enumerate(body):
        if isinstance(stmt, ast.With) and any(_is_host(item.context_expr) for item in stmt.items):
            return index == len(body) - 1
        value = getattr(stmt, "value", None)
        if (isinstance(stmt, (ast.Assign, ast.Expr)) and isinstance(value, ast.Call)
                and isinstance(value.func, ast.Attribute) and value.func.attr == "begin" and _is_host(value.func.value)):
            rest = body[index + 1:]
            return len(rest) == 1 and isinstance(rest[0], ast.Try) and bool(rest[0].finalbody)
        guard = (isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Pass))
                 or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))
                 or (isinstance(stmt, (ast.Assign, ast.AnnAssign)) and not _calls_anything(stmt))
                 or (isinstance(stmt, ast.If) and all(isinstance(s, ast.Return) for s in stmt.body)
                     and not stmt.orelse))
        if not guard:
            return False
    return False


def reaching(callers, starts):
    """Every function from which a path leads to one of ``starts`` (the callers' closure)."""
    seen, stack = set(), list(starts)
    while stack:
        node = stack.pop()
        for caller, _place in callers.get(node, ()):
            if caller not in seen:
                seen.add(caller)
                stack.append(caller)
    return seen


class ScissorBaselineScanTests(unittest.TestCase):
    def test_every_draw_path_to_a_kit_clip_starts_unclipped(self):
        """From ``ui_kit.clip`` and from the helper's own clips and scopes: every path runs inside a host."""
        callers, baseline = graph()
        for start in (("ui_kit", "clip"), ("scissor_rect", "clip"), ("scissor_rect", "scope")):
            with self.subTest(start=start):
                self.assertEqual(unguarded(callers, baseline, start), [])

    def test_every_draw_callback_that_clips_is_a_host_from_its_start(self):
        """A registered draw callback that can reach a clip opens its host before it paints anything and keeps it
        to its end: a clip or mask another draw leaked is then drawn over for all of the callback, and Blender's state comes back
        exactly (2.2.0 empty-clip review r6: cards painted a showcase before, and tooltips after, the renderer's
        own host)."""
        callers, _baseline = graph()
        clips = reaching(callers, [("ui_kit", "clip"), ("scissor_rect", "clip"), ("scissor_rect", "scope")])
        # And every surface that tells C where its controls are (consent regions): under another draw's leaked
        # scissor its host draws it whole, as 6434e7c did, so no region sits on something hidden (2.2.0 ruling).
        regions = reaching(callers, [("grant_guard", "canvas_regions")])
        registered = callbacks()
        self.assertIn(("chat_view", "draw"), registered)
        self.assertIn(("flow_window", "_draw"), registered)
        publishers = {("chat_view", "draw"), ("card_host", "_draw"), ("studio", "draw"), ("library_overlay", "_draw"),
                      ("flow_menu", "_draw"), ("flow_window", "_draw"), ("providers_page_host", "_draw")}
        self.assertEqual(publishers - set(registered), set(), "every consent publisher is found registered")
        self.assertEqual(publishers - regions, set(), "and reaching grant_guard.canvas_regions")
        late = sorted("%s.%s" % key for key, first in registered.items() if key in clips | regions and not first)
        self.assertEqual(late, [])

    def test_a_callback_that_paints_before_or_after_its_host_is_reported(self):
        def first(body):
            return _host_first(ast.parse("def draw():\n" + body).body[0])
        self.assertTrue(first("    import gpu\n    if not ok:\n        return\n    with scissor_rect.host():\n"
                              "        paint()\n"))
        self.assertTrue(first("    h = scissor_rect.host().begin()\n    try:\n        paint()\n    finally:\n"
                              "        h.end()\n"))
        self.assertFalse(first("    showcase()\n    with scissor_rect.host():\n        paint()\n"))
        self.assertFalse(first("    with scissor_rect.host():\n        paint()\n    tooltip()\n"))
        self.assertFalse(first("    h = scissor_rect.host().begin()\n    paint()\n    h.end()\n"))
        self.assertTrue(_host_first(ast.parse("@scissor_rect.hosted\ndef draw():\n    showcase()\n").body[0]))
        self.assertFalse(_host_first(ast.parse("@other.hosted\ndef draw():\n    showcase()\n").body[0]))

    def test_the_scan_sees_the_hosts_and_their_baselines(self):
        """Held to what it must find, so an empty answer is never a scan that read nothing."""
        callers, baseline = graph()
        for host in (("card_draw", "draw"), ("providers_page_draw", "draw"), ("markup_draw", "draw")):
            self.assertIn(host, baseline, host)
        self.assertIn(("ui_kit", "draw_op"), {c for c, _l in callers[("ui_kit_field", "draw_field")]})
        self.assertIn(("card_draw", "_op"), {c for c, _l in callers[("ui_kit", "draw_op")]})
        self.assertIn(("providers_page_draw", "draw"), {c for c, _l in callers[("card_draw", "_op")]})
        for host in (("studio", "draw"), ("chat_view", "draw"), ("library_overlay", "_draw"), ("flow_menu", "paint")):
            self.assertIn(host, baseline, host)
        # Dispatch the scan follows: a conditional receiver, a tuple of panels, a method only one class defines.
        self.assertIn(("chat_view", "draw_popover"), {c for c, _l in callers[("chat_usage", "draw")]})
        self.assertIn(("chat_view", "draw_popover"), {c for c, _l in callers[("chat_goal", "draw")]})
        self.assertIn(("studio", "draw"), {c for c, _l in callers[("studio_draw", "create_panel")]})
        self.assertIn(("library_overlay_draw", "draw_panel"), {c for c, _l in callers[("library_overlay_draw", "clip")]})

    def test_a_boundary_only_in_cleanup_after_the_call_or_conditional_is_reported(self):
        """From source: a host that opens its boundary only in ``finally``, after drawing, under a condition or in a
        ``with`` that ends before the call guards nothing; one around the call, or begun first in its body, does."""
        field = ("ui_kit_field", "from . import ui_kit\ndef draw_field():\n    with ui_kit.clip(0, 0, 1, 1):\n"
                 "        pass\n")
        kit = ("ui_kit", "def clip(x, y, w, h):\n    pass\n")
        rect = ("scissor_rect", "def host():\n    pass\n")
        hosts = {
            "cleanup": "    try:\n        draw_field()\n    finally:\n        scissor_rect.host().begin()\n",
            "after": "    draw_field()\n    h = scissor_rect.host().begin()\n",
            "conditional": "    if notice:\n        h = scissor_rect.host().begin()\n    draw_field()\n",
            "ended": "    with scissor_rect.host():\n        pass\n    draw_field()\n",
            "with": "    with scissor_rect.host():\n        draw_field()\n",
            "hosted": "    draw_field()\n",
            "first": "    h = scissor_rect.host().begin()\n    draw_field()\n",
        }
        for kind, body in hosts.items():
            with self.subTest(kind=kind):
                decorator = "@scissor_rect.hosted\n" if kind == "hosted" else ""
                host = ("overlay", "from . import scissor_rect\nfrom .ui_kit_field import draw_field\n" + decorator
                        + "def draw(notice=None):\n" + body)
                callers, baseline = graph([kit, rect, field, host])
                found = [path for path in unguarded(callers, baseline) if "overlay.draw" in path]
                self.assertEqual(bool(found), kind not in ("with", "first", "hosted"), found)

    def test_a_path_without_the_baseline_is_reported(self):
        callers, baseline = graph()
        baseline.pop(("markup_draw", "draw"))
        baseline.pop(("markup_overlay", "_draw"))   # The callback is a host too (@scissor_rect.hosted): both go.
        self.assertTrue(any("markup_draw.draw" in path for path in unguarded(callers, baseline)))
        callers, baseline = graph()
        callers[("ui_kit_field", "draw_field")].add((("some_overlay", "draw_callback"), 1))
        self.assertIn("some_overlay.draw_callback", " ".join(unguarded(callers, baseline)))


if __name__ == "__main__":
    unittest.main()
