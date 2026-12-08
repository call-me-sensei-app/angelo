# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shipped text never offers a feature its product flag has switched off.

2.1.0 shipped with ``reviewed_scripts.OFFERED`` off, yet its release notes (CHANGELOG, the bundled What's New) and the
Ask before changes tooltip offered "Always run this exact script in this project", and the people's feature guide
said the mark-up bar removes backgrounds while ``markup_tools.AI_EDITS`` kept that off (found while the 2.1.0 release
film and site docs were made, 2026-11-25). The class: text written while a feature was on (or planned) outlives the
decision to ship it off.

``SWITCHED_OFF`` names each flag that keeps a person-facing feature off and the phrases that offer it. While the flag
is off, none of its phrases may appear in:

* the newest release's notes: ``CHANGELOG.md``'s top section and the bundled ``release_notes.json`` built from it;
* the people's feature guide, ``doc/angelo/features.rst``;
* interface text in the add-on (string literals, docstrings excluded) outside the modules that show it only while the
  flag is on (``gated_in``), and the Ask tooltip as drawn.

``test_every_off_feature_flag_is_listed`` keeps the list from falling behind: a public module-level flag set False
whose comment says it switches something off for a release, or offers or ships a feature, is listed here (or in
``NOT_PERSON_FACING`` with why).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
if str(ADDON.parent) not in sys.path:
    sys.path.insert(0, str(ADDON.parent))

SWITCHED_OFF = {
    ("reviewed_scripts", "OFFERED"): {
        "phrases": ("always run this exact script", "always run that exact script"),
        "gated_in": ("chat_cards.py", "chat_settings.py")},
    ("markup_tools", "AI_EDITS"): {
        "phrases": ("remove bg", "removes a background", "remove a background", "remove the background",
                    "removes the background"),
        "gated_in": ("markup_layout.py", "markup_edit.py", "markup_edit_host.py", "markup_tools.py")},
    ("chat_toggle", "FOLLOW_TABS"): {
        "phrases": ("follows the workspace tab", "follows workspace tabs", "follow the workspace tab"),
        "gated_in": ()},
    ("script_overlay", "SHOWN"): {
        "phrases": ("script preview well", "watch the script as it is written"),
        "gated_in": ()},
}
# Off flags that switch no person-facing feature, so no shipped text can offer them.
NOT_PERSON_FACING = {
    ("debug_thinking", "SHOWN_TO_EVERYONE"): "which display Claude Code asks for; nothing a person chooses or reads",
}
OFF_COMMENT = re.compile(r"(?i)\boff (in|for) \d|\boffer|\bships?\b")
NOTES = ADDON / "assets/release_notes.json"
GUIDE = ROOT / "doc/angelo/features.rst"


def _newest_changelog_section():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    sections = re.split(r"(?m)^## ", text)
    return sections[1] if len(sections) > 1 else ""


def _newest_bundled_notes():
    data = json.loads(NOTES.read_text(encoding="utf-8"))
    releases = data.get("releases") if isinstance(data, dict) else data
    return json.dumps(releases[0], ensure_ascii=False) if releases else ""


def _literals(path):
    """The string literals of a module that are not docstrings."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(node.value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                  for node in node.body[:1]
                  if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in docstrings]


def _flag(module, flag):
    """A module-level flag's value as written in its source (no import: several flag modules need Blender)."""
    for node in ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8")).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == flag and isinstance(node.value, ast.Constant)):
            return node.value.value
    raise LookupError("%s.%s is not a module-level constant" % (module, flag))


def _off(module, flag):
    return _flag(module, flag) is False


class SwitchedOffClaims(unittest.TestCase):
    def found(self, text, phrases):
        folded = text.casefold()
        return [phrase for phrase in phrases if phrase in folded]

    def test_the_newest_notes_offer_no_switched_off_feature(self):
        sources = {"CHANGELOG.md (newest release)": _newest_changelog_section(),
                   "release_notes.json (newest release)": _newest_bundled_notes(),
                   "doc/angelo/features.rst": GUIDE.read_text(encoding="utf-8")}
        for (module, flag), entry in SWITCHED_OFF.items():
            if not _off(module, flag):
                continue
            for name, text in sources.items():
                with self.subTest(flag=module + "." + flag, source=name):
                    self.assertEqual(self.found(text, entry["phrases"]), [],
                                     "%s offers a feature %s.%s ships off" % (name, module, flag))

    def test_interface_text_offers_it_only_where_the_flag_gates_it(self):
        for (module, flag), entry in SWITCHED_OFF.items():
            if not _off(module, flag):
                continue
            for path in sorted(ADDON.rglob("*.py")):
                if path.name in entry["gated_in"]:
                    continue
                hits = [text for text in _literals(path) if self.found(text, entry["phrases"])]
                with self.subTest(flag=module + "." + flag, module=path.name):
                    self.assertEqual(hits, [], "ungated interface text offers %s.%s" % (module, flag))

    def test_the_ask_tooltip_as_drawn_offers_only_what_ships(self):
        from angelo_agent import chat_settings, reviewed_scripts
        tooltip = chat_settings.APPROVALS["ASK"][1]
        found = self.found(tooltip, SWITCHED_OFF[("reviewed_scripts", "OFFERED")]["phrases"])
        self.assertEqual(bool(found), bool(reviewed_scripts.OFFERED), tooltip)

    def test_every_off_feature_flag_is_listed(self):
        unlisted = []
        for path in sorted(ADDON.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            lines = source.split("\n")   # Not splitlines: a literal may hold U+2028 or U+0085.
            for node in ast.parse(source).body:
                if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name) and node.targets[0].id.isupper()
                        and isinstance(node.value, ast.Constant) and node.value.value is False):
                    continue
                comment, row = [lines[node.lineno - 1]], node.lineno - 2
                while row >= 0 and lines[row].lstrip().startswith("#"):
                    comment.append(lines[row])
                    row -= 1
                key = (path.stem, node.targets[0].id)
                if OFF_COMMENT.search(" ".join(comment)) and key not in SWITCHED_OFF and key not in NOT_PERSON_FACING:
                    unlisted.append("%s.%s" % key)
        self.assertEqual(unlisted, [], "list each off feature flag in SWITCHED_OFF with the phrases that offer it")

    def test_the_listed_flags_exist(self):
        for module, flag in list(SWITCHED_OFF) + list(NOT_PERSON_FACING):
            with self.subTest(flag=module + "." + flag):
                self.assertIsInstance(_flag(module, flag), bool)

    def test_a_phrase_in_the_notes_is_caught(self):
        text = "- Always run this exact script in this project lets a script you have read run again."
        self.assertEqual(self.found(text, SWITCHED_OFF[("reviewed_scripts", "OFFERED")]["phrases"]),
                         ["always run this exact script"])
        self.assertEqual(_literals_of("def f():\n    '''Always run this exact script.'''\n    return 'x'\n"), ["x"])


def _literals_of(source):
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "m.py")
        path.write_text(source, encoding="utf-8")
        return _literals(path)


if __name__ == "__main__":
    unittest.main()
