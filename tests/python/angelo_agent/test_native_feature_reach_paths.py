# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The + menu paths Angelo tells people are data, and walk the labels the menu draws. No Blender.

2.3.0 regression this pins (found by the website lane, 12-04): the agent's feature guide (``feature_guide``) told people
"Chat bar + menu > Render tools > Camera Look" for five features while the menu's tile reads "Render" under "Create"
(``chat_destinations`` ``render_tools``), and the people's documents said the same; the agent reads the guide, so it
sent people down a path that does not exist. The class: a path written by hand drifts from the labels the menu draws
when a tile is renamed or a tool moves into a group. A free-text check of such paths (2.3.0 rounds 1-7) kept missing
constructed inputs, so paths are data now (orchestrator ruling 12-04), checked with ``reach_paths``:
* the guide: each entry holds its paths as tuples of labels (``Guide.paths``) rendered into its text where it names
  them ("§1"); each path, each alternative on its own, walks the drawn labels exactly (headings only over their tiles,
  members only through their group, nothing after a row, never ending on a heading); none of five fields (name,
  what, reach, agent, suggest; its examples are not scanned) names the + menu except through those renderings;
  nothing continues a rendering, and no row of its level or of the page it opens is listed after it in its sentence
  (as a whole item after a comma, "or", "and" or a slash; parenthetical notes dropped);
  each + menu feature an entry names in ``menu`` is a step of one of its paths;
* the documents (``doc/angelo/*.rst``, top level): each + menu path is one :menuselection:`+ --> A --> B` role whose
  first step is "+" alone, walked the same way; no lead into the + menu is written another way; nothing continues a
  role; no row of its level or of the page it opens is named in bold in its sentence (up to a full stop or a blank
  line: a semicolon does not end it), and no sentence that mentions the + menu outside a role (by a fixed token) names a
  row it draws in bold (a bold run whose whole text is a drawn label); each role stands apart from the words around
  it, and no simple table has text in a column margin (the two RST rules docutils enforces where paths sit; the rest
  of RST is not checked);
* the registry: every Angelo row declares the first surface its click reaches (``chat_destinations.OPENS``; a tuple
  where it depends on the state), checked call by call before rows are combined, rows built as dicts (such as the Render
  Engine rows) each with its own ``opens=`` value (both branches of its conditionals; such run-time values are checked
  for validity, not against the operator's code);
  a declaration names one of the surfaces its operator's own code visibly opens
  (the text of its invoke, or execute, and an invoke's own execute it hands over to) when that shows any of the
  recognised calls (a file browser, a dialog or popup menu, a modal tool, a web page, a card request, a window): an
  overlap, not the click's context or the row's properties; each external app's row is checked in each of its states;
* mutants: each listed way a path, a lead, a declaration or a role has drifted is refused; the real forms pass.
What this reads: the add-on's source (English labels) and the product's own row builders; a run-time-titled row (a
template's, a saved flow's, or the linked-asset Stop editing row's) by the call that builds it. The path walk omits
dynamic row labels: Render Engine labels (read from the scene at run time, though their ``opens=`` values and both
branches of their conditionals are still validated above), the base meshes' "Match the size of {name}" fit toggle,
saved-flow names, and the asset-specific Stop editing label. Also not checked: the release notes (CHANGELOG.md, plain
translated text) and packaged Markdown; Blender's own menus (F3, File, Properties); whether a row is shown in a given
state (Turn off the live link, only while on); a declaration whose operator shows none of the recognised calls (it is
read, not confirmed), and a declared surface beyond the first one its code shows (a declaration names at least one, the
overlap rule); whether a path that ends on a group page is all a sentence promises. Leads written in free prose are
found only by fixed tokens ("+ menu", "**+**", "chat bar's +", "(+" before an arrow): a sentence that names the menu any
other way ("the composer's plus menu, then Render tools") is not caught, which is why paths are data and the guide's
text names the menu only as "§n" (orchestrator ruling 12-04: a stated limit).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import ast
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reach_paths  # noqa: E402
from reach_paths import Menu, document_paths, document_problems, guide_problems, other_leads, table_problems  # noqa
from angelo_agent import chat_destinations as cd, feature_guide  # noqa: E402
from angelo_agent.feature_guide_types import render_reach  # noqa: E402
from plus_menu_features import ADDON, group_rows, shipped_features  # noqa: E402

DOCS = HERE.parents[2] / "doc/angelo"
_MENU = []


def shipped_menu():
    """The + menu people get, read once per run."""
    if not _MENU:
        _MENU.append(Menu())
    return _MENU[0]


def guide(reach, paths, **fields):
    from angelo_agent.feature_guide_types import render_with_spans
    values = dict(id="made_up", name="Made up", what="It does a thing.", agent="angelo_x.", menu=())
    values.update(fields)
    text, spans = render_with_spans(reach, paths)
    return SimpleNamespace(reach=text, paths=paths, path_spans=spans, suggest=values.pop("suggest", ""), **values)


class GuideTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.menu = shipped_menu()

    def test_every_guide_path_walks_the_drawn_labels(self):
        problems = ["%s: %s" % (entry.id, problem) for entry in feature_guide.GUIDES for path in entry.paths
                    for problem in self.menu.check(path)[0]]
        self.assertEqual(problems, [], "\n".join(problems))

    def test_a_guide_names_the_menu_only_through_its_paths(self):
        problems = ["%s: %s" % (entry.id, problem) for entry in feature_guide.GUIDES
                    for problem in guide_problems(entry, self.menu)]
        self.assertEqual(problems, [], "\n".join(problems))

    def test_every_menu_feature_of_a_guide_is_a_step_of_its_paths(self):
        missing = []
        for entry in feature_guide.GUIDES:
            reached = set().union(set(), *(self.menu.check(path)[1] for path in entry.paths))
            missing += ["%s: %s" % (entry.id, feature_id) for feature_id in entry.menu if feature_id not in reached]
        self.assertEqual(missing, [], "\n".join(missing))

    def test_a_reach_names_each_of_its_paths_once(self):
        self.assertEqual(render_reach("Chat bar §1 or F3", (("Create", "Scatter"),)),
                         "Chat bar + menu > Create > Scatter or F3")
        for text, paths in (("Chat bar §1", ()), ("No place", (("Create",),)), ("§1 and §1", (("Create",),)),
                            ("§2", (("Create",),))):
            with self.assertRaises(ValueError, msg=text):
                render_reach(text, paths)

    def test_drifted_guide_text_is_refused(self):
        camera = (("Create", "Render", "Camera Look"),)
        for name, entry in (
                ("a mention in what", guide("Chat bar §1.", camera, what="Open the + menu, then Render tools.")),
                ("a mention in agent", guide("Chat bar §1.", camera, agent="It is in the chat bar's **+** menu.")),
                ("a lead beside a path", guide("Chat bar §1; or open the chat bar's + menu, then choose Render tools > "
                                               "Camera Look.", camera)),
                ("a sibling listed", guide("Chat bar §1 or Sky and Sun.", camera)),
                ("a child listed", guide("Chat bar §1, then Turn on the live link.",
                                         (("Share", "Game engine live link"),))),
                ("a path continued", guide("Chat bar §1 > Apply.", camera))):
            with self.subTest(name):
                self.assertTrue(guide_problems(entry, self.menu), name)
        self.assertEqual(guide_problems(guide("Chat bar §1 (its card shows the looks), or F3.", camera), self.menu), [])
        # One path's text inside another's.
        nested = guide("Chat bar §2, then Chat bar §1.", (("Rig",), ("Rig", "Flesh")))
        self.assertEqual(guide_problems(nested, self.menu), [])


class DocumentTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.menu = shipped_menu()

    def test_every_document_path_and_lead_keeps_its_one_form(self):
        problems = ["%s:%d: %s" % (document.name, line, problem) for document in sorted(DOCS.glob("*.rst"))
                    for line, problem in document_problems(document.read_text(encoding="utf-8"), self.menu)]
        self.assertEqual(problems, [], "\n".join(problems))

    def test_every_simple_table_keeps_its_column_margins(self):
        problems = ["%s:%d: %s" % (document.name, line, problem) for document in sorted(DOCS.glob("*.rst"))
                    for line, problem in table_problems(document.read_text(encoding="utf-8"))]
        self.assertEqual(problems, [], "\n".join(problems))

    def test_a_role_across_lines_is_one_path(self):
        self.assertEqual(document_paths("chat bar :menuselection:`+ --> Create\n  --> Render --> Camera Look`."),
                         [(9, ("Create", "Render", "Camera Look"))])
        self.assertEqual(document_paths(":menuselection:`File --> Export`"), [])   # Another menu's path.

    def test_drifted_documents_are_refused(self):
        for text in (":menuselection:`+ menu --> Create --> Render tools --> Camera Look`.",   # Not "+" alone.
                     ":menuselection:`+ --> Rig` > **Rig from Markers**.",                     # Continued past it.
                     ":menuselection:`+ --> Rig` holds **Rig from Markers** and more.",        # A child beside it.
                     ":menuselection:`+ --> Create --> Video --> Make Video from This Shot` or **Video from This "
                     "Camera Move**.",                                                          # A sibling beside it.
                     ":menuselection:`+ --> Share --> Game engine live link`Add Angelo Link.",  # No boundary.
                     ":menuselection:`+ --> Share --> Web export` or **Live browser\npreview**.",  # Bold over a break.
                     "**Add Angelo Link to a Unity project…** (the chat bar's :menuselection:`+ --> Share --> Game "
                     "engine live link`) copies the package.",                                  # A row before it.
                     "chat bar **+** > **Create** > **Render**.",                               # Another lead.
                     "The + menu's **Goal** button puts a chip in the composer.",               # A route in prose.
                     "**Insert Detail** (chat bar :menuselection:`+ --> Model`; Object > Insert Detail).",   # ; too.
                     ":menuselection:`+ --> Render tools --> Camera Look`."):                  # A label not drawn.
            with self.subTest(text):
                self.assertTrue(document_problems(text, self.menu), text)
        self.assertEqual(document_problems("Chat bar :menuselection:`+ --> Rig` (**F3** too). **Rig from Markers** "
                                           "rigs a character.", self.menu), [])   # The next sentence is its own.

    def test_a_table_with_text_in_its_margin_is_refused(self):
        table = "=====  =====\nA      B\n=====  =====\nlonger x\n=====  =====\n"
        self.assertEqual([line for line, _ in table_problems(table)], [4])
        self.assertEqual(table_problems(table.replace("longer x", "long   x")), [])
        self.assertEqual(table_problems(table.replace("longer x", "x      a longer last cell")), [])

    def test_document_problems_name_the_line(self):
        self.assertEqual([line for line, _ in document_problems("one\ntwo :menuselection:`+ --> Nope`.", self.menu)],
                         [2])


SIGNALS = (("files", r"fileselect_add"), ("dialog", r"invoke_props_dialog|invoke_popup|invoke_confirm|call_menu"),
           ("tool", r"modal_handler_add"), ("web", r"url_open|open_in_browser|webbrowser\."),
           ("card", r"card_host\.request"), ("window", r"userpref_show|new_window|open_studio\("))


def _operator_classes():
    found = {}
    for path in ADDON.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ClassDef):
                found[node.name] = (node, text)
                for item in node.body:
                    if (isinstance(item, ast.Assign) and getattr(item.targets[0], "id", "") == "bl_idname"
                            and isinstance(item.value, ast.Constant)):
                        found[item.value.value] = (node, text)
    return found


def shown_by(node, text):
    """The first surfaces an operator's own invoke shows by a recognised call (with no invoke: an Export or Import
    helper's file browser, else its execute; an invoke that hands over to its own execute: both)."""
    methods = {item.name: item for item in node.body if isinstance(item, ast.FunctionDef)}
    bases = [ast.unparse(base) for base in node.bases]
    if "invoke" not in methods and any(base.endswith(("ExportHelper", "ImportHelper")) for base in bases):
        return {"files"}
    method = methods.get("invoke") or methods.get("execute")
    source = ast.get_source_segment(text, method) if method else ""
    if "invoke" in methods and "self.execute(" in source and "execute" in methods:
        source += ast.get_source_segment(text, methods["execute"])
    return {kind for kind, pattern in SIGNALS if re.search(pattern, source)}


class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.menu = shipped_menu()

    def test_every_row_declares_its_first_surface(self):
        for feature_id, item in self.menu.features.items():
            self.assertTrue(cd.valid_opens(item.opens, group=item.children is not None), feature_id)
            if item.children is None:
                self.assertTrue(item.opens, "%s declares no opens=" % feature_id)
        for group, rows in group_rows(strict=True).items():   # Call by call, before rows are combined.
            for title, declared in rows.items():
                for opens in declared - {"from its map", "from its rows"}:
                    self.assertTrue(opens and cd.valid_opens(opens), (group, title, opens))

    def test_the_bundled_base_mesh_rows_declare_their_first_surface(self):
        """Review of reach (b), SHOULD: the rows the real builder returns (``chosen_tools.base_mesh_rows``) each carry
        a valid, non-empty ``opens``, read from the row itself (the reader's empty default would hide a dropped
        declaration). Outside every declaration check, as stated: the fit toggle ("Match the size of {name}", a
        state change, no surface) and the composer's folded toolbar controls."""
        from angelo_agent import chosen_tools
        picks = [row for row in chosen_tools.base_mesh_rows(fit_target="Cube") if row["kind"] == "row"]
        self.assertTrue(picks, "the bundled base meshes are listed")
        for row in picks:
            self.assertIn("opens", row, row["label"])
            self.assertTrue(row["opens"] and cd.valid_opens(row["opens"]), (row["label"], row["opens"]))

    def test_each_declaration_agrees_with_what_its_operator_shows(self):
        classes, wrong = _operator_classes(), []
        calls = [(item.id, item.operator, item.opens) for item in shipped_features(strict=True)
                 if item.operator and item.operator != "angelo.feature"]
        for path in ADDON.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Call,)) and getattr(node.func, "attr", getattr(node.func, "id", "")) in (
                        "Feature", "leaf"):
                    keywords = {k.arg: k.value for k in node.keywords}
                    operator = keywords.get("operator")
                    if operator is None and getattr(node.func, "attr", getattr(node.func, "id", "")) == "leaf" \
                            and len(node.args) >= 6:
                        operator = node.args[5]
                    name = (operator.value if isinstance(operator, ast.Constant) else
                            ast.unparse(operator).split(".")[-2] if operator is not None
                            and ast.unparse(operator).endswith(".bl_idname") else None)
                    opens = keywords.get("opens")
                    if name and opens is not None:
                        try:
                            declared = ast.literal_eval(opens)
                        except ValueError:
                            continue   # Read from its row at run time (render_engines).
                        calls.append((ast.unparse(node.args[1]) if len(node.args) > 1 else name, name, declared))
        for row, operator, declared in calls:
            if operator in classes:
                declared = set(declared) if isinstance(declared, tuple) else {declared}
                shown = shown_by(*classes[operator])
                if shown and not shown & declared:
                    wrong.append("%s (%s) declares %s; its invoke shows %s" % (row, operator, sorted(declared),
                                                                                sorted(shown)))
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_each_app_state_declares_its_own(self):
        for app in cd.CONNECTED_APPS:
            self.assertEqual({state: cd._app_row(app, state, None)["opens"] for state in ("connected", "found",
                                                                                           "missing")},
                             {"connected": "window", "found": "done", "missing": "window"}, app)

    def test_the_real_paths_pass(self):
        for path in (("Create", "Render", "Camera Look"), ("Render", "Sky and Sun"), ("Model", "Shape Cut"),
                     ("Share", ("Web export", "Live browser preview")),
                     ("Start from", "Base meshes", "Body Female – Stylized"),
                     ("Apps and settings", "Connect Codex"), ("Create", "Generation Flows", "Character in parts"),
                     ("Rig", "Work on hands"),
                     ("Create", "Video", ("Make Video from This Shot", "Video from This Camera Move")),
                     ("Share", "Game engine live link", "Game physics for the selected object…"), ("Learn",),
                     (("Report a bug…", "Request a feature…"),), ("Create", "Render Engine")):
            self.assertEqual(self.menu.check(path)[0], [], path)

    def test_drifted_paths_are_refused(self):
        for path in (("Render tools", "Camera Look"),                 # The 2.3.0 case: a label that is not drawn.
                     ("Create", "Render", "Camera Looks"),
                     ("Create", "Render", "Camera Look Pro"),
                     ("Splats to mesh",),                              # A group's member reached from the top.
                     ("Create", "Render", "AI render"),                # Case: the row reads "AI Render".
                     ("Tools", "Shape Cut"),                           # A heading over a tile it is not over.
                     ("Create",),                                      # A heading is no place to click.
                     ("Attach", "Image or file…"),                     # The bar draws no heading.
                     ("Feedback", "Report a bug…"),                    # Nor does the footer.
                     ("Rig", "Work on hands", "Left hand"),            # A pick: nothing follows.
                     ("Share", "Game engine live link", "Turn off the live link", "Confirm"),
                     ("Learn", "Teach me as you work"),                # Learn's card is not the menu.
                     ("Create", "Render", "Camera Autofocus", "Apply"),  # Its dialog is not the menu either.
                     ("Create", ("Render", "Media Studio"), "Camera Look"),   # One alternative opens a window.
                     ("Create", ("Render", "Video"), "Camera Look"),   # Each alternative walked on its own.
                     (("Create", "Learn"),),                           # A clickable alternative hides no heading.
                     ("Create", (), "Camera Look"),                    # An empty alternative walks nothing.
                     ("Create", ("Render",), "Camera Look"),           # Nor does one of a single label.
                     ("Create", "", "Camera Look"),
                     ("Share", ("Web export", "Live preview")),       # An alternative that is not drawn.
                     ()):
            self.assertTrue(self.menu.check(path)[0], path)

    def test_other_leads_are_refused_and_the_role_is_not(self):
        for text in ("chat bar **+** > **Create**", "the chat bar's + menu, **Inspect > Tension Map**",
                     "the chat bar's + > Rig", "the chat bar’s + > Rig", "(+ > Game engine live link)",
                     "the + menu: Rig > Animation Layers", "chat bar **+** ▸ **Create**", "+ menu > Create > Scatter"):
            self.assertTrue(other_leads(text), text)
        for text in ("chat bar :menuselection:`+ --> Rig --> Flesh`", "Keychain Access > Certificates > + > Developer",
                     "the chat bar's + menu and the card; File > Export", "Ctrl+wheel > 3"):
            self.assertEqual(other_leads(text), [], text)

    def test_a_renamed_tile_fails_the_shipped_guide(self):
        renamed = [item if item.id != "camera_look" else cd.Feature(
            "camera_look", "Camera Looks", item.why, glyph=item.glyph, order=item.order, operator=item.operator,
            opens=item.opens) for item in shipped_features(strict=True)]
        entry = next(entry for entry in feature_guide.GUIDES if entry.id == "camera_look")
        self.assertTrue(any(Menu(renamed).check(path)[0] for path in entry.paths))

    def test_an_unreadable_or_undeclared_row_is_refused(self):
        for module in ("Feature('made_up', run_time(), 'W', operator='angelo.x', opens='card')",
                       "Feature(FEATURE_ID, 'Made up', 'W', operator='angelo.x', opens='card')",
                       "Feature(1, 'Made up', 'W', operator='angelo.x', opens='card')",
                       "Feature('made_up', 'Made up', 'W', operator='angelo.x')",                # No opens=.
                       "Feature('made_up', 'Made up', 'W', operator='angelo.x', opens='somewhere')"):
            with tempfile.TemporaryDirectory() as folder:
                Path(folder, "made_up_ui.py").write_text(
                    "from . import chat_destinations\nchat_destinations.register(chat_destinations.%s)\n" % module,
                    encoding="utf-8")
                with self.assertRaises(ValueError, msg=module):
                    shipped_features(strict=True, folder=Path(folder))
        for rows in ("rows = [leaf(feature_id='flows', row_id=NEW + a, title=entry['title'])]\n",   # By keyword.
                     "ROW_OPENS = {'angelo.set': 'done'}\n"                     # A map missing a row's operator.
                     "rows = [{'operator': 'angelo.set'}, {'operator': 'angelo.other'}]\n"
                     "rows = [leaf('render_engine', row['value'], row['label'], opens=ROW_OPENS[row['operator']])"
                     " for row in rows]\n",
                     "ROW_OPENS = {'angelo.set': 'somewhere'}\n"                # A map holding no valid declaration.
                     "rows = [leaf('render_engine', v, l, opens=ROW_OPENS[o])]\n",
                     "ROW_OPENS = {'angelo.set': ''}\n"                         # Nor an empty one.
                     "rows = [leaf('render_engine', v, l, opens=ROW_OPENS[o])]\n",
                     "rows = [{'operator': 'angelo.set', 'opens': 'done'}, {'operator': 'angelo.other'}]\n"
                     "rows = [leaf('render_engine', r['value'], r['label'], opens=r['opens']) for r in rows]\n",
                     "rows = [{'operator': 'angelo.set', 'opens': 'done' if x else ''}]\n"   # A branch: nothing.
                     "rows = [leaf('render_engine', r['value'], r['label'], opens=r['opens']) for r in rows]\n"):
            with tempfile.TemporaryDirectory() as folder:
                Path(folder, "made_up_rows.py").write_text("from .chat_destinations import leaf\n" + rows,
                                                           encoding="utf-8")
                with self.assertRaises(ValueError, msg=rows):
                    group_rows(strict=True, folder=Path(folder))
        with tempfile.TemporaryDirectory() as folder:   # One call missing it among calls that share a key.
            Path(folder, "made_up_rows.py").write_text(
                "from .chat_destinations import leaf\n"
                "rows = [leaf('flows', NEW + a, entry['title'], opens='window')]\n"
                "rows += [leaf('flows', NEW + b, entry['title'])]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                group_rows(strict=True, folder=Path(folder))
        with self.assertRaises(ValueError):
            cd.leaf("flows", "row", "Row", opens="somewhere")
        with self.assertRaises(ValueError):
            cd.register(cd.Feature("made_up", "Made up", operator="angelo.x", opens="somewhere"))
        self.assertEqual(cd.leaf("flows", "row", "Row")["opens"], "")   # An add-on outside Angelo: undeclared, kept.
        self.assertEqual(cd.leaf("flows", "row", "Row", opens=("dialog", "done"))["opens"], ("dialog", "done"))


if __name__ == "__main__":
    unittest.main()
