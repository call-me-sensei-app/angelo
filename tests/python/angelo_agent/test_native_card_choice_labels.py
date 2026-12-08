# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The buttons a card shows together read as different choices in every language the app ships.

2.2.0 audit MW-7: the hidden-session card offered "End it" and "Quit". German showed "Arbeit beenden" beside
Blender's own "Beenden" for Quit, Swedish "Avsluta arbetet" beside "Avsluta": one choice read as part of the other,
on the one card where choosing wrong ends someone's work (or doesn't). English alone never shows it, so this reads
every card's button rows from the source and resolves each label the way the app does (``iface_``: Blender's
catalogue first, then Angelo's; ``i18n.release_labels.Catalogues``) in every language.

A row is a list literal of tuples, each holding one ``iface_(...)`` label and a ``card_kit.STYLES`` style, which is
the shape of every ``buttons(...)`` call and ``actions()`` list. Labels are followed through module constants, local
names, conditional expressions, constants of sibling modules (also through ``from .x import *``), keys of
module-level dict literals and ``self.<attribute>.<NAME>``, where a card class names its words' module (``T = T``):
the class's own and every package subclass's override are possible modules (the motion cards' ``T``); every
combination of a row's possible labels is checked. Two labels collide when they are the same text, or when every word
of one is a word of the other ("Beenden" inside "Arbeit beenden"); sharing a word is fine ("Nicht speichern" /
"Speichern und neu starten" reads as two choices, as "Don't Save" / "Save and Restart" does). Words are split on
spaces (and Thai's break hints); Chinese and Japanese runs count as their character pairs. A row whose labels can't be
read fails: a card that builds its labels some new way is extended here, never skipped.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import itertools
import re
import tempfile
import sys
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from i18n import languages, release_labels  # noqa: E402

STYLES = ("primary", "secondary", "ghost", "destructive")
CLASS = "<class>"   # In a row's local names: the class whose method holds it (never an identifier).   # card_kit.STYLES, read below and compared.
_SPLIT = re.compile(r"[\s​.,!?;:()\"'«»…，。、？！：（）]+")


class Source:
    """One module of the package, parsed once: its top-level assignments and imports."""

    def __init__(self, path):
        self.path, self.name = path, path.stem
        self.tree = ast.parse(path.read_text(encoding="utf-8"))
        self.assigned, self.modules, self.imported, self.stars, self.classes = {}, {}, {}, [], {}
        for node in ast.walk(self.tree):   # Imports inside functions too (``from . import first_run`` in a body).
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None:
                for alias in node.names:
                    self.modules.setdefault(alias.asname or alias.name, alias.name)
        for node in self.tree.body:
            if isinstance(node, ast.ClassDef):   # Its body's assignments and the names of its bases.
                body = {}
                for item in node.body:
                    if isinstance(item, ast.Assign):
                        for target in item.targets:
                            for name, value in _pairs(target, item.value):
                                body.setdefault(name, []).append(value)
                self.classes[node.name] = (node, body, [base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
                                                        for base in node.bases])
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    for name, value in _pairs(target, node.value):
                        self.assigned.setdefault(name, []).append(value)
            elif isinstance(node, ast.ImportFrom) and node.level == 1:
                for alias in node.names:
                    if node.module is None:
                        self.modules[alias.asname or alias.name] = alias.name
                    elif alias.name == "*":
                        self.stars.append(node.module)
                    else:
                        self.imported[alias.asname or alias.name] = (node.module, alias.name)


def _pairs(target, value):
    if isinstance(target, ast.Name):
        return [(target.id, value)]
    if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple) and len(target.elts) == len(value.elts):
        return [pair for t, v in zip(target.elts, value.elts) for pair in _pairs(t, v)]
    return []


class Resolver:
    def __init__(self, package=PACKAGE):
        self.sources = {path.stem: Source(path) for path in sorted(package.glob("*.py"))}

    def values(self, source, node, local, depth=0):
        """The literal nodes ``node`` may evaluate to, or ``None`` when one of them can't be read."""
        if depth > 12:
            return None
        again = lambda s, n, loc=local: self.values(s, n, loc, depth + 1)   # noqa: E731
        if isinstance(node, ast.Constant) or isinstance(node, ast.Dict):
            return [(source, node)]
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("n_", "iface_") and node.args:
            return again(source, node.args[0])
        if isinstance(node, ast.IfExp):
            return _join(again(source, node.body), again(source, node.orelse))
        if isinstance(node, ast.Name):
            if node.id in local:
                return _join(*(again(source, value) for value in local[node.id]))
            if node.id in source.assigned:
                return _join(*(again(source, value, {}) for value in source.assigned[node.id]))
            if node.id in source.imported:
                module, name = source.imported[node.id]
                other = self.sources.get(module)
                return again(other, ast.Name(id=name), {}) if other else None
            for module in source.stars:   # ``from .x import *``: the first that binds it.
                other = self.sources.get(module)
                if other is not None and (node.id in other.assigned or node.id in other.imported or other.stars):
                    found = again(other, node, {})
                    if found is not None:
                        return found
            return None
        if isinstance(node, ast.Attribute):
            modules = self.modules_of(source, node.value, local)
            if not modules:
                return None
            return _join(*(again(other, ast.Name(id=node.attr), {}) for other in modules))
        if isinstance(node, ast.Subscript):
            bases = again(source, node.value)
            if bases is None:
                return None
            key = node.slice.value if isinstance(node.slice, ast.Constant) else None
            found = []
            for owner, base in bases:
                if not isinstance(base, ast.Dict):
                    return None
                for k, v in zip(base.keys, base.values):
                    if key is None or (isinstance(k, ast.Constant) and k.value == key):
                        part = self.values(owner, v, {}, depth + 1)
                        if part is None:
                            return None
                        found.extend(part)
            return found or None
        return None

    def modules_of(self, source, node, local):
        """The sibling modules ``node`` may name (an import alias, or ``self.<attribute>`` set to one in the class
        body of the method's class or of any package subclass that overrides it), or None."""
        if isinstance(node, ast.Name):
            other = self.sources.get(source.modules.get(node.id, ""))
            return [other] if other else None
        if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"):
            return None
        owner = local.get(CLASS)
        if owner is None:
            return None
        found = []
        for other, name in self.family(source, owner[0]):
            values = other.classes[name][1].get(node.attr)
            for value in values or ():
                modules = self.modules_of(other, value, {})
                if modules is None:
                    return None
                found.extend(modules)
        return found or None

    def family(self, source, name):
        """``(source, class)`` for ``name`` and every package class that inherits from it, by base name."""
        family, grown = [(source, name)], True
        while grown:
            grown = False
            names = {member for _, member in family}
            for other in self.sources.values():
                for cls, (_node, _body, bases) in other.classes.items():
                    if (other, cls) not in family and names & set(bases):
                        family.append((other, cls))
                        grown = True
        return family

    def labels(self, source, node, local):
        found = self.values(source, node, local)
        if found is None or not all(isinstance(n, ast.Constant) and isinstance(n.value, str) for _, n in found):
            return None
        return sorted({n.value for _, n in found})

    def rows(self):
        """``(where, [[possible labels of each button]])`` for every button row of the package, or ``labels=None``."""
        for source in self.sources.values():
            scopes = [(node, _locals(node)) for node in ast.walk(source.tree)
                      if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for node in ast.walk(source.tree):
                if not isinstance(node, ast.List) or len(node.elts) < 2:
                    continue
                calls = [_button_label(element) for element in node.elts]
                if not all(calls):
                    continue
                local = dict(_innermost(scopes, node))
                owner = next((cls for cls, (definition, _body, _bases) in source.classes.items()
                              if definition.lineno <= node.lineno <= definition.end_lineno), None)
                if owner is not None:
                    local[CLASS] = [owner]
                where = "%s:%d" % (source.path.name, node.lineno)
                yield where, [self.labels(source, call, local) for call in calls]


def _button_label(element):
    if not isinstance(element, ast.Tuple):
        return None
    calls = [e for e in element.elts if isinstance(e, ast.Call) and getattr(e.func, "id", "") == "iface_"]
    styled = any(isinstance(e, ast.Constant) and e.value in STYLES for e in element.elts)
    return calls[0].args[0] if len(calls) == 1 and calls[0].args and styled else None


def _locals(function):
    found = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                for name, value in _pairs(target, node.value):
                    found.setdefault(name, []).append(value)
    return found   # Loop targets and parameters stay unread: a row using one fails, and is taught here.


def _innermost(scopes, node):
    best = None
    for function, local in scopes:
        if function.lineno <= node.lineno <= getattr(function, "end_lineno", function.lineno):
            if best is None or function.lineno >= best[0].lineno:
                best = (function, local)
    return best[1] if best else {}


def _join(*parts):
    if any(part is None for part in parts):
        return None
    return [item for part in parts for item in part]


def words(text):
    if any("ﭐ" <= ch <= "﷿" or "ﹰ" <= ch <= "ﻼ" for ch in text):
        text = release_labels.readable(text)   # Shaped Arabic, read in logical order.
    found = set()
    for token in _SPLIT.split(text.casefold()):
        if not token:
            continue
        if any(unicodedata.name(ch, "").startswith(("CJK", "HIRAGANA", "KATAKANA")) for ch in token):
            found |= {token[i:i + 2] for i in range(len(token) - 1)} or {token}
        else:
            found.add(token)
    return found


def collide(first, second):
    a, b = words(first), words(second)
    return first.strip().casefold() == second.strip().casefold() or bool(a and b and (a <= b or b <= a))


class ChoiceLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalogues = release_labels.Catalogues(ROOT)
        cls.resolver = Resolver()

    def test_styles_match_card_kit(self):
        kit = Source(PACKAGE / "card_kit.py")
        styles = tuple(node.value for node in kit.assigned["STYLES"][0].elts)
        self.assertEqual(styles, STYLES)

    def test_every_row_is_read(self):
        rows = list(self.resolver.rows())
        self.assertGreater(len(rows), 15, "the scan finds the package's button rows")
        unread = [where for where, labels in rows if None in labels]
        self.assertEqual(unread, [], "rows whose labels this test can't follow: teach the resolver their shape")
        self.assertIn("headless_busy_card.py", {where.split(":")[0] for where, _ in rows})

    def collisions(self, rows):
        """Every pair of a row's buttons (distinct choices, whatever their message) that reads as one choice in a
        language: two buttons showing the same message collide in every language (review of 69b27d9a1cc)."""
        found = []
        for where, labels in rows:
            if None in labels:
                continue
            for combination in itertools.product(*labels):
                for first, second in itertools.combinations(combination, 2):
                    for language in languages.LANGUAGES:
                        a = self.catalogues.resolve(language.code, first, None).text
                        b = self.catalogues.resolve(language.code, second, None).text
                        if collide(a, b):
                            found.append("%s %s: %r = %r beside %r = %r" % (where, language.code, first, a, second, b))
        return found

    def test_choices_differ_in_every_language(self):
        self.assertEqual(self.collisions(self.resolver.rows()), [])

    def test_two_choices_showing_one_message_collide(self):
        """A held-out row: the apply button given the preview's message by mistake reads as the same choice."""
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "fixture_card.py").write_text(
                'PREVIEW = n_("Preview Cleanup")\n\n\ndef draw(b):\n'
                '    b.buttons([("preview", None, iface_(PREVIEW), "secondary", True),\n'
                '               ("apply", None, iface_(PREVIEW), "primary", True)])\n', encoding="utf-8")
            rows = list(Resolver(Path(folder)).rows())
        self.assertEqual([labels for _where, labels in rows], [[["Preview Cleanup"], ["Preview Cleanup"]]])
        self.assertEqual(len(self.collisions(rows)), len(languages.LANGUAGES), "the same text in every language")

    def test_the_hidden_session_dialog_choices_differ(self):
        """The platform dialog (headless_window_lock.ask) offers the card's two choices without a button row."""
        lock = self.resolver.sources["headless_window_lock"]
        end = self.resolver.labels(lock, ast.Name(id="END_LABEL"), {})
        keep = self.resolver.labels(lock, ast.Name(id="QUIT_LABEL"), {})
        self.assertEqual((len(end), len(keep)), (1, 1))
        for language in languages.LANGUAGES:
            a = self.catalogues.resolve(language.code, end[0], None).text
            b = self.catalogues.resolve(language.code, keep[0], None).text
            self.assertFalse(collide(a, b), "%s: %r beside %r" % (language.code, a, b))

    def test_collision_rule(self):
        self.assertTrue(collide("Arbeit beenden", "Beenden"))
        self.assertTrue(collide("Avsluta arbetet", "Avsluta"))
        self.assertTrue(collide("終了する", "終了"))
        self.assertTrue(collide("끝내기", "끝내기"))
        self.assertFalse(collide("Nicht speichern", "Speichern und neu starten"))
        self.assertFalse(collide("No guardar", "Guardar y reiniciar"))
        self.assertFalse(collide("保存しない", "保存して再起動"))
        self.assertFalse(collide("खत्म करें", "बंद करें"))
        self.assertFalse(collide("จบ​งาน​นั้น", "ออก​จาก​การ​เปิด​ครั้ง​นี้"))


if __name__ == "__main__":
    unittest.main()
