# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One message never names both a field and a button (2.2.0 UI/UX audit, LS-1).

A catalogue holds one translation per message and context. When "Place" labelled both the Sky card's location field
and the Lights card's Place button, every language could only hold one of them: German and Arabic showed the verb
("Platzieren", "ضع") over the location field. So across the whole add-on, a message used as a card control's label
(``label=iface_(...)`` on a field or a list) and as a button's text (a button spec, ``(action, value, label, style,
enabled)``, wherever it is built) must carry different
contexts. Read from the source with ``ast``: a module's ``NAME = n_("text"[, "context"])`` constants (tuple assignments
too) and string literals, as the calls use them.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
STYLES = {"primary", "secondary", "ghost", "destructive"}   # card_kit button styles.


def _message(node):
    """(msgid, context) of an ``n_("text"[, "ctx"])`` call, else None."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "n_" and node.args \
            and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
        ctxt = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else ""
        return node.args[0].value, ctxt or ""
    return None


def constants(tree):
    """Module-level ``NAME = n_(...)`` messages, including ``A, B = n_(...), n_(...)``."""
    found = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and _message(node.value):
                found[target.id] = _message(node.value)
            elif isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                for name, value in zip(target.elts, node.value.elts):
                    if isinstance(name, ast.Name) and _message(value):
                        found[name.id] = _message(value)
    return found


def _iface(node, names):
    """(msgid, context) an ``iface_(NAME or "text"[, "ctx"])`` call shows, else None."""
    if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "iface_" and node.args):
        return None
    first = node.args[0]
    if isinstance(first, ast.Name) and first.id in names:
        msgid, ctxt = names[first.id]
    elif isinstance(first, ast.Constant) and isinstance(first.value, str):
        msgid, ctxt = first.value, ""
    else:
        return None
    if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
        ctxt = node.args[1].value or ""
    return msgid, ctxt


def roles(path):
    """{"label": {(msgid, ctxt): [where]}, "button": {...}} for one module."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = constants(tree)
    found = {"label": {}, "button": {}}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        method = getattr(node.func, "attr", None)
        for keyword in node.keywords:
            if keyword.arg == "label" and method in {"text_field", "select"}:
                message = _iface(keyword.value, names)
                if message:
                    found["label"].setdefault(message, []).append("%s:%d" % (path.name, node.lineno))
    for node in ast.walk(tree):   # A button spec, wherever it is built: (action, value, label, style, enabled).
        if isinstance(node, ast.Tuple) and len(node.elts) == 5 and isinstance(node.elts[3], ast.Constant) \
                and node.elts[3].value in STYLES:
            message = _iface(node.elts[2], names)
            if message:
                found["button"].setdefault(message, []).append("%s:%d" % (path.name, node.lineno))
    return found


class LabelRoles(unittest.TestCase):
    def test_no_message_is_both_a_field_label_and_a_button(self):
        labels, buttons = {}, {}
        for path in sorted(ADDON.glob("*.py")):
            found = roles(path)
            for role, into in (("label", labels), ("button", buttons)):
                for message, where in found[role].items():
                    into.setdefault(message, []).extend(where)
        self.assertGreater(len(labels), 10, "the scan found the add-on's field labels")
        self.assertGreater(len(buttons), 20, "the scan found the add-on's buttons")
        both = {message: (labels[message], buttons[message]) for message in labels.keys() & buttons.keys()}
        self.assertEqual(both, {}, "give the field label its own context (n_(text, \"Angelo\") or a role context)")

    def test_the_scan_sees_a_shared_word(self):
        """The rule's own check: the 2.2.0 case (one "Place" for a field and a button) is caught."""
        import tempfile
        source = ('PLACE = n_("Place")\n'
                  'def f(b):\n'
                  '    b.text_field("field", "place", None, label=iface_(PLACE))\n'
                  '    actions = [("place", None, iface_(PLACE), "primary", True)]\n'
                  '    b.buttons(actions)\n')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "card.py"
            path.write_text(source, encoding="utf-8")
            found = roles(path)
        self.assertIn(("Place", ""), found["label"])
        self.assertIn(("Place", ""), found["button"])


if __name__ == "__main__":
    sys.exit(unittest.main())
