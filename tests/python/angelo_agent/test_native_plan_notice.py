# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A plan's closing notice says what its operations' own results show, never "Changes applied" blindly. No Blender.

Every uncertified plan ended with ``codex_plan.NOT_CERTIFIED``, which the chat shows as "Changes applied", so a plan
of a script that only read the scene claimed changes (2.2.0 e2e screenshots, native-fbx-220). ``plan_notice`` picks
the notice from the operations' results: "Changes applied" only when a result proves a change, else a neutral "Done"
whenever the receipts fail to establish one (review 13: no receipt proves the scene unchanged, so that notice is never
chosen; the view still reads one stored by a development build). The chat's step row reads each in its own words,
translated."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import activity_text, codex_plan, plan_notice  # noqa: E402
from angelo_agent.tool_specs import READ_ONLY_TOOLS  # noqa: E402
from angelo_agent.ui_text import notice  # noqa: E402

SCRIPT = "angelo_execute_python"
READ = sorted(READ_ONLY_TOOLS)[0]
EMPTY = {"added": [], "removed": [], "modified": []}


class OutcomeTests(unittest.TestCase):
    def test_each_result_is_judged_by_its_own_fields(self):
        cases = (
            (SCRIPT, {"success": True, "scene_changed": True}, plan_notice.CHANGED),
            (SCRIPT, {"success": True, "changes": dict(EMPTY, added=[{"name": "Cube"}])}, plan_notice.CHANGED),
            (SCRIPT, {"error": "x", "partial_changes_possible": True}, plan_notice.CHANGED),
            (SCRIPT, {"success": True, "scene_changed": False}, plan_notice.UNCHANGED),
            (READ, {"objects": []}, plan_notice.UNCHANGED),
            # A script whose object read-back is empty: a material or an image's pixels it set would not show there.
            (SCRIPT, {"success": True, "changes": EMPTY}, plan_notice.UNKNOWN),
            # The script host's changed-World read-back (script_after.notes) is a change (review 7).
            (SCRIPT, {"success": True, "changes": EMPTY, "world": {"type": "flat"}}, plan_notice.CHANGED),
            (READ, {"world": {"type": "sky"}}, plan_notice.UNCHANGED),   # A read's world facts are no change.
            # Review 12: a read-only tool never changed the scene itself. A change it saw happen meanwhile (a look
            # rendering while the person moved an object) or could not rule out (add-on Python ran) is neither.
            ("angelo_view", {"success": True, "read_only": True, "scene_changed": True,
                             "changed_during_view": ["Cube moved"]}, plan_notice.UNKNOWN),
            ("angelo_view", {"success": True, "read_only": True, "scene_changed": None}, plan_notice.UNKNOWN),
            ("angelo_view", {"success": True, "read_only": True, "scene_changed": False}, plan_notice.UNCHANGED),
            (READ, {"partial_changes_possible": True}, plan_notice.UNKNOWN),   # Held out: any change report.
            (READ, {"changes": dict(EMPTY, modified=[{"name": "Cube"}])}, plan_notice.UNKNOWN),
            # A file written to the Working Folder is no scene change; the notice says so of the scene only.
            ("angelo_context_folder_write", {"success": True, "written": True, "scene_changed": False},
             plan_notice.UNCHANGED),
            # A batch's own read-back holds the scene's changes; an empty one is unknown, never "nothing changed".
            ("angelo_apply_batch", {"success": True, "operations": [{"name": "Cube"}],
                                    "changes": dict(EMPTY, added=[{"name": "Cube"}])}, plan_notice.CHANGED),
            ("angelo_apply_batch", {"success": True, "operations": [{"name": "Cube"}], "changes": EMPTY},
             plan_notice.UNKNOWN),
            (SCRIPT, None, plan_notice.UNKNOWN),
        )
        for tool, result, wanted in cases:
            with self.subTest(tool=tool, result=result):
                self.assertEqual(plan_notice.outcome(tool, result), wanted)

    def test_the_plan_notice_follows_its_operations(self):
        unchanged = {"success": True, "scene_changed": False}
        cases = (
            # Review 13: never "scene unchanged" (no receipt proves it), so a script that only read ends "Done".
            ([SCRIPT], [unchanged], plan_notice.FINISHED),
            ([READ, SCRIPT], [{}, unchanged], plan_notice.FINISHED),
            ([SCRIPT], [{"success": True, "changes": EMPTY}], plan_notice.FINISHED),
            ([SCRIPT, SCRIPT], [unchanged, {"scene_changed": True}], codex_plan.NOT_CERTIFIED),
            # Review 10: no read-back proves a change, so "Done", never "Changes applied".
            ([], [], plan_notice.FINISHED),
            ([SCRIPT], (), plan_notice.FINISHED),   # A run that read back no operations.
            ([SCRIPT, SCRIPT], [unchanged], plan_notice.FINISHED),   # Fewer read-backs than operations.
            ([READ, SCRIPT], [{}], plan_notice.FINISHED),   # Held out: the unread operation could have changed it.
            ([SCRIPT, SCRIPT], [{"scene_changed": True}], codex_plan.NOT_CERTIFIED),   # One read-back proves it.
            (iter([SCRIPT]), [{"scene_changed": True}], codex_plan.NOT_CERTIFIED),   # Any iterable of tools.
        )
        for tools, results, wanted in cases:
            with self.subTest(tools=tools, results=results):
                self.assertEqual(plan_notice.completed(tools, results), wanted)
        self.assertEqual(plan_notice.split([({"tool": READ}, {}), (type("Call", (), {"name": SCRIPT})(), None)]),
                         ([READ, SCRIPT], [{}, None]))


class RowTests(unittest.TestCase):
    def headline(self, text):
        return activity_text.notice_view(dict(notice(text), role="system"))["headline"]

    def test_the_row_says_what_happened(self):
        self.assertEqual(self.headline(plan_notice.NOTHING_CHANGED), "Done, scene unchanged")
        self.assertEqual(self.headline(plan_notice.FINISHED), "Done")
        self.assertEqual(self.headline(codex_plan.NOT_CERTIFIED), "Changes applied")

    def test_no_row_or_stored_notice_promises_undo(self):
        # Review 8: an approved script that changed the World (a change: "Changes applied") and wrote an existing
        # texture's pixels (its receipt: image_pixels_undoable False) was told Undo reverses its changes.
        mixed = {"success": True, "changes": EMPTY, "world": {"type": "flat"}, "image_pixels_undoable": False}
        ended = plan_notice.completed([SCRIPT], [mixed])
        self.assertEqual(ended, codex_plan.NOT_CERTIFIED)
        bodies = {plan_notice.NOTHING_CHANGED: "None of its steps changed the scene.",
                  plan_notice.FINISHED: "",   # Review 11: "Done" makes no claim of a change.
                  codex_plan.NOT_CERTIFIED: "The step results above show what it changed."}
        for text, wanted in bodies.items():
            with self.subTest(text=text):
                body = activity_text.notice_view(dict(notice(text), role="system"))["body"]
                self.assertEqual(body, wanted)
                for claim in ("reverses", "have Undo", "can't be undone", "nothing to undo"):
                    self.assertNotIn(claim, body + " " + text)

    def test_a_saved_notice_from_before_shows_the_current_words_in_its_details(self):
        # Review 9: a saved "Changes applied" notice (its stored text and translation recipe from before 2.2.0) showed
        # "scene edits have Undo" in its Details, though the row above used the new copy.
        old = "Native plan completed. Tool read-backs are shown above; scene edits have Undo, external effects do not."
        saved = dict(notice(old), role="system")
        self.assertEqual(saved["i18n"][0], old)   # Its original recipe.
        view = activity_text.notice_view(saved)
        details = activity_text.notice_details(view, saved)
        # Review 10: that text ended every uncertified plan then, a verification-only one too, so it proves no change.
        self.assertEqual(view["headline"], "Done")
        self.assertEqual(details, plan_notice.FINISHED)
        for text in (plan_notice.NOTHING_CHANGED, plan_notice.FINISHED, codex_plan.NOT_CERTIFIED, old):
            with self.subTest(text=text):
                message = dict(notice(text), role="system")
                shown = activity_text.notice_details(activity_text.notice_view(message), message)
                self.assertNotIn("have Undo", shown)
                self.assertNotIn("reverses", shown)

    def test_only_the_current_changed_wording_says_changes_applied(self):
        # Review 10: a saved pre-2.2.0 notice of a plan that only ran angelo_scene_verify read "Changes applied".
        legacy = ("Native plan completed. Tool read-backs are shown above; scene edits have Undo, external effects "
                  "do not.")
        for text, wanted in ((legacy, "Done"), (codex_plan.NOT_CERTIFIED, "Changes applied"),
                             (plan_notice.FINISHED, "Done"), (plan_notice.NOTHING_CHANGED, "Done, scene unchanged"),
                             # Held out: any other wording that starts the same way proves nothing either.
                             ("Native plan completed.", "Done"),
                             (codex_plan.NOT_CERTIFIED + " Extra.", "Done")):
            with self.subTest(text=text):
                self.assertEqual(self.headline(text), wanted)

    def test_a_done_row_claims_no_change_in_what_it_shows(self):
        # Review 11 of 1ca9cd9ff1f: the quiet row drew "Done · The step results above show what it changed." for a
        # saved verification-only plan and for a run that read back nothing. The whole visible row and its Details.
        # As chat_rows._draw_quiet joins them: the headline, then " · " and the body when there is one.
        legacy = ("Native plan completed. Tool read-backs are shown above; scene edits have Undo, external effects "
                  "do not.")
        for text in (legacy, plan_notice.completed([], []), plan_notice.completed(["angelo_execute_python"], ()),
                     plan_notice.completed([SCRIPT], [{"success": True, "changes": EMPTY}])):
            with self.subTest(text=text):
                message = dict(notice(text), role="system")
                view = activity_text.notice_view(message)
                row = view["headline"] + (" · " + view["body"] if view["body"] else "")
                details = activity_text.notice_details(view, message)
                self.assertEqual(row, "Done")
                self.assertEqual(details, plan_notice.FINISHED)
                # Pinned apart from the constant (review 12): true with no read-backs above.
                self.assertEqual(details, "Native plan finished. Any tool read-backs are shown above; check them for "
                                          "what it did.")
                for claim in ("changed", "what changed", "applied"):
                    self.assertNotIn(claim, row + " " + details)

    def test_the_closing_notice_never_claims_the_scene_is_unchanged(self):
        # Review 13 of b0fb973ea98: receipts that look clean but prove nothing complete. A look whose comparison ran out
        # of budget (scene_check_partial beside scene_changed False); a multi-view look whose parts' evidence sits in
        # "results" under a clean outer receipt; a verification round after an earlier round made the change.
        partial = {"success": True, "read_only": True, "scene_changed": False,
                   "uncertainty": [{"code": "scene_check_partial", "detail": "budget"}]}
        merged = {"success": True, "read_only": True, "scene_changed": False,
                  "results": [{"scene_changed": True, "changed_during_view": ["Cube moved"]}]}
        verified = {"success": True, "passed": True, "status": "pass", "checks": []}
        for tools, results in ((["angelo_view"], [partial]), (["angelo_view"], [merged]),
                               (["angelo_scene_verify"], [verified]), ([SCRIPT], [{"scene_changed": False}]),
                               ([READ], [{}])):
            with self.subTest(tools=tools):
                self.assertEqual(plan_notice.completed(tools, results), plan_notice.FINISHED)
        # The control: a result that proves a change still says so.
        self.assertEqual(plan_notice.completed(["angelo_create_cube"], [{"scene_changed": True}]),
                         codex_plan.NOT_CERTIFIED)

    def test_every_new_row_text_is_in_every_catalogue(self):
        wanted = [plan_notice.NOTHING_CHANGED, plan_notice.FINISHED, codex_plan.NOT_CERTIFIED, "Done, scene unchanged",
                  "None of its steps changed the scene.", "The step results above show what it changed."]
        catalogues = sorted((ROOT / "locale/angelo/po").glob("*.po"))
        self.assertEqual(len(catalogues), 20)
        for path in catalogues:
            text = path.read_text(encoding="utf-8")
            for message in wanted:
                with self.subTest(language=path.stem, message=message):
                    start = text.index('msgid "%s"' % message.replace('"', '\\"'))
                    self.assertNotIn('msgstr ""\n', text[start:start + len(message) + 30])

    def test_the_providers_end_with_the_chosen_notice(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/providers.py").read_text(encoding="utf-8")
        self.assertNotIn("notice(NOT_CERTIFIED)", source)
        self.assertIn("plan_notice.completed(", source)
        # Read on every path, so never by a key a batch or noted run's read-back lacks (native-fbx-220, host suite).
        self.assertIn('applied.get("operations", ())', source)
        # A batch by its own result (review 7: the child rows lack its changes, and its left-out reports miscount).
        self.assertIn('plan_notice.completed(["angelo_apply_batch"], [applied]) if batch else', source)
        plan = (ROOT / "scripts/addons_core/angelo_agent/codex_plan.py").read_text(encoding="utf-8")
        self.assertNotIn("notice(NOT_CERTIFIED)", plan)


if __name__ == "__main__":
    unittest.main()
