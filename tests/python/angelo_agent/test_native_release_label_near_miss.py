# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Release notes name interface labels exactly: near misses of a label are reported (2.2.0 F5 follow-up, release-labels
near-miss checks). Advisory in 2.3.0: a warning of `cli.py release-labels`, never a refusal (review of 0c6c20b7680).

`shortened_labels` already refuses a newest-release line that names a label's first words ("Fit Collision" for "Fit
Collision Hulls"). `near_miss_labels` adds the other near misses: the same words in another order or number, and the
label with one inner word left out. It was measured on every release's notes (1.0.0-2.3.0, 625 lines) before becoming
anything: one hit, a real one in an old release (1.0.7's "Add Angelo Link to a Godot Project…" for the menu item
"Add Angelo Link to a Godot project…"). The cases below are written independently of those lines, each negative with a
competing label that would match if its exemption were removed.

The per-language half of the follow-up: a translation of a line that declares a translatable control must contain that
control's full catalogue text, so dropping it (as below) fails as a "label mismatch"; a full occurrence elsewhere in the
same translation masks a shortened one, and labels declared as prose or untranslated are not compared. A prefix check on
translated prose was measured at 10,107 raw matches over 16 languages on the 625 lines (no Title Case to tell a label
from prose), so it is not run.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from i18n import po, release_labels  # noqa: E402


class NearMissTests(unittest.TestCase):
    LABELS = {"Fit Collision Hulls", "Use Baked Material", "Baked Materials", "Windows Credential Manager",
              "Add Link to a project…", "Angelo team", "Media Studio", "Export Splats (.ply)", "Render Presets",
              "Edit Bevel", "Godot Add Link", "Bevel Add Link", "Mark Seam Meshes",
              "Show UVs", "LM Studio Model", "Bake Maps", "Stop and Key", "Stop Live", "Link", "Godot",
              "Add Angelo Link to a Godot project…"}
    KNOWN = LABELS | {"Edit Bevels"}
    PRODUCTS = ("LM Studio", "Godot")

    def near(self, line, declared=()):
        return release_labels.near_miss_labels(line, self.LABELS, self.KNOWN, self.PRODUCTS, declared)

    def test_near_misses_are_named_with_the_label_and_their_kind(self):
        cases = {
            "Fit Hulls no longer fills the corner.": [("Fit Hulls", "Fit Collision Hulls", "dropped")],
            "It ends with Fit Hulls.": [("Fit Hulls", "Fit Collision Hulls", "dropped")],       # sentence end
            "Choose Fit Hulls now.": [("Fit Hulls", "Fit Collision Hulls", "dropped")],          # inside a phrase
            "Fit Hulls and Bake Maps run.": [("Fit Hulls", "Fit Collision Hulls", "dropped")],
            "Use Material keeps names.": [("Use Material", "Use Baked Material", "dropped")],   # a label's own "Use"
            "Keys go to Credential Manager Windows now.": [
                ("Credential Manager Windows", "Windows Credential Manager", "variant")],
            "The Baked Material button follows renames.": [("Baked Material", "Baked Materials", "variant")],
            "From the menu (Add Link to a Project…), link it.": [("Add Link to a Project", "Add Link to a project…",
                                                                   "variant")],
            "Mark Seam Mesh in the menu.": [("Mark Seam Mesh", "Mark Seam Meshes", "variant")],   # -es plural
            "Show UV in the overlay.": [("Show UV", "Show UVs", "variant")],                      # acronym plural
            "Fit Hulls, then Fit Collision Hulls, run.": [("Fit Hulls", "Fit Collision Hulls", "dropped")],
            # Products and one-word labels ("Link", "Godot") inside a name do not exempt it.
            "Use the menu (Add Angelo Link to a Godot Project…) now.": [
                ("Add Angelo Link to a Godot Project", "Add Angelo Link to a Godot project…", "variant")],
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                self.assertEqual(self.near(line), expected)

    def test_exact_labels_declarations_and_products_exempt_only_what_they_cover(self):
        declared = ["Open Render Preset (for the current view only)"]
        line = "Open Render Preset (for the current view only) lists them."
        self.assertEqual(self.near(line, declared), [])        # "Render Preset" lies inside the declared label
        for line in ("Use Baked Material now follows the object.",     # inside a label the line quotes
                     "Fit Collision Hulls no longer fills the corner.",   # the label itself
                     "Angelo Teams can share keys.",                      # opens with a product's name
                     "LM Studio Models load.",                            # opens with a multi-word product
                     "In Media Studio, clips play.",                      # a known label after a leading word
                     "Edit Bevels works on bevels.",                      # a known message (Edit Bevel competes)
                     "Godot, Add Link opens it.",                         # punctuation ends a name (Godot Add Link)
                     "Bevel, Add Link opens it.",                         # the same without a product (Bevel Add Link)
                     "fit collision hulls in prose.",                     # not Title Case
                     "Face: Stop and Key and Stop Live failed."):         # "Key and Stop" crosses two labels
            with self.subTest(line=line):
                self.assertEqual(self.near(line), [])

    def test_the_declaration_alone_exempts_the_label_it_declares(self):
        line = "Open Render Preset (for the current view only) lists them."
        self.assertEqual(self.near(line), [("Render Preset", "Render Presets", "variant")])   # not in the catalogue
        self.assertEqual(self.near(line, ["Open Render Preset (for the current view only)"]), [])

    def test_a_note_line_is_no_exemption_and_older_releases_are_not_checked(self):
        # A label-shaped note (no closing period), so only the note-line exemption keeps it from naming a control.
        newest, older = "Fit Hulls…", "Fit Hulls once filled the corner."
        tag = ["src: " + release_labels.NOTES]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            notes = {"releases": [{"version": "9.1.0", "date": None, "title": "Angelo 9.1", "blender": "5.2.2 LTS",
                                   "summary": newest, "highlights": [], "sections": []},
                                  {"version": "9.0.0", "date": "2026-01-01", "title": "Angelo 9", "blender": "5.2.2 LTS",
                                   "summary": older, "highlights": [], "sections": []}]}
            (root / "scripts/addons_core/angelo_agent/assets").mkdir(parents=True)
            (root / release_labels.NOTES).write_text(json.dumps(notes), encoding="utf-8")
            # The note lines are messages of the template too, as release-note extraction makes them.
            for path, entries in (("locale/po/sv.po", []),
                                  ("locale/angelo/po/sv.po", [po.Entry(newest, "Passa skal."), po.Entry(older, "Förr.")]),
                                  ("locale/angelo/angelo.pot", [po.Entry("Fit Collision Hulls", ""),
                                                                po.Entry(newest, "", extracted=tag),
                                                                po.Entry(older, "", extracted=tag)])):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                po.write(str(root / path), "Language: x", entries)
            _, warnings = release_labels.check(root, table={newest: [], older: []}, codes=["sv"])
            near = [(w.kind, w.label, w.line) for w in warnings if w.kind == "near-miss label"]
            self.assertEqual(near, [("near-miss label", "Fit Hulls", newest)])

    def test_a_near_miss_in_the_newest_release_is_an_advisory_warning(self):
        line = "Fit Hulls no longer fills the corner."
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            notes = {"releases": [{"version": "9.0.0", "date": None, "title": "Angelo 9", "blender": "5.2.2 LTS",
                                   "summary": line, "highlights": [], "sections": []}]}
            (root / "scripts/addons_core/angelo_agent/assets").mkdir(parents=True)
            (root / release_labels.NOTES).write_text(json.dumps(notes), encoding="utf-8")
            for path, entries in (("locale/po/sv.po", []), ("locale/angelo/po/sv.po", [po.Entry(line, "Passa skal.")]),
                                  ("locale/angelo/angelo.pot", [po.Entry("Fit Collision Hulls", "")])):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                po.write(str(root / path), "Language: x", entries)
            findings, warnings = release_labels.check(root, table={line: []}, codes=["sv"])
            self.assertIn(("near-miss label", "Fit Hulls"), [(w.kind, w.label) for w in warnings])
            self.assertNotIn("near-miss label", [f.kind for f in findings])   # advisory in 2.3.0, never a refusal

    def test_a_translation_that_truncates_a_declared_label_is_already_a_mismatch(self):
        line = "Fit Collision Hulls no longer fills the corner."
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            notes = {"releases": [{"version": "9.0.0", "date": None, "title": "Angelo 9", "blender": "5.2.2 LTS",
                                   "summary": line, "highlights": [], "sections": []}]}
            (root / "scripts/addons_core/angelo_agent/assets").mkdir(parents=True)
            (root / release_labels.NOTES).write_text(json.dumps(notes), encoding="utf-8")
            for path, entries in (("locale/po/de.po", []),
                                  ("locale/angelo/po/de.po", [po.Entry("Fit Collision Hulls", "Kollisionshüllen anpassen"),
                                                              po.Entry(line, "Kollisionshüllen füllt die Ecke nicht mehr.")]),
                                  ("locale/angelo/angelo.pot", [po.Entry("Fit Collision Hulls", "")])):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                po.write(str(root / path), "Language: x", entries)
            findings, _ = release_labels.check(root, table={line: [["Fit Collision Hulls", None]]}, codes=["de"])
            self.assertIn(("label mismatch", "Fit Collision Hulls"), [(f.kind, f.label) for f in findings])


if __name__ == "__main__":
    unittest.main()
