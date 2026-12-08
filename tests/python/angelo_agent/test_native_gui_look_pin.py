# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""GUI suites never set the interface language or scale directly: they go through ``qa_look``.

2.2.0 (orchestrator, from ref-attach's audit): about 70 suites assigned ``view.language = "en_US"`` or a fixed
``ui_scale`` at setup or mid-run, so the German and Arabic variants of those suites drew English and their passes
proved nothing. ``qa_look.apply``/``restore``/``look`` record the starting look and put it back. This pin reads every
``test_blender_*.py`` and ``qa_*.py`` (an AST scan, so a comment or string never counts) and fails on an assignment
to ``.language``, ``.use_translate_interface`` or ``.ui_scale`` (tuple targets and ``setattr`` included) outside
``qa_look.py``. ``RATCHET`` lists today's offenders with their counts: a count may only go down, a file not listed
may have none, and a listed count above the file's real one fails until it is lowered (so a fix is recorded).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIELDS = {"language", "use_translate_interface", "ui_scale"}
HELPER = "qa_look.py"

# file -> direct look assignments still in it (2026-11-27, release/v2.2.0 6b8357334d3). Each owning lane lowers its
# own entries by moving them to qa_look; delete an entry at 0.
RATCHET = {
    "test_blender_about_card.py": 5, "test_blender_agent_workspace_ui.py": 3, "test_blender_api_providers.py": 8,
    "test_blender_approval_wait.py": 3, "test_blender_asset_browser_states.py": 8,
    "test_blender_card_tips.py": 5, "test_blender_change_chip_details.py": 2, "test_blender_chat_cards.py": 9,
    "test_blender_chat_history.py": 2, "test_blender_chat_hit_scale.py": 5, "test_blender_chat_launcher.py": 2,
    "test_blender_chat_scroll_caret.py": 2, "test_blender_chat_toggle.py": 2,
    "test_blender_chat_usage.py": 3, "test_blender_chosen_tools.py": 2, "test_blender_complete_review_ui.py": 7,
    "test_blender_composer_gui.py": 5, "test_blender_director_reports.py": 3, "test_blender_external_mcp.py": 2,
    "test_blender_fal_video_gui.py": 4, "test_blender_feedback_gui.py": 3,
    "test_blender_file_browser_before_refresh.py": 2, "test_blender_first_run.py": 2,
    "test_blender_flow_node_rows.py": 2, "test_blender_flow_node_theme.py": 3, "test_blender_flow_setup_states.py": 4,
    "test_blender_goal_gui.py": 3, "test_blender_gpu_subdivision_status_gui.py": 2,
    "test_blender_job_card.py": 4, "test_blender_learn_cards.py": 7, "test_blender_learn_routes.py": 4,
    "test_blender_legacy_migration.py": 4, "test_blender_markup_director_gui.py": 2,
    "test_blender_node_drop_targets.py": 4, "test_blender_plan_gui.py": 3,
    "test_blender_plan_progress.py": 4, "test_blender_plus_menu_audit.py": 5,
    "test_blender_plus_menu_glyphs.py": 1, "test_blender_rail_crowd.py": 2, "test_blender_rail_positions.py": 2,
    "test_blender_report_untranslated.py": 1, "test_blender_runtime_recovery.py": 4,
    "test_blender_session_rail.py": 5, "test_blender_share_notice_director_gui.py": 4,
    "test_blender_shelf_preview_race.py": 2, "test_blender_shot_video_gui.py": 2,
    "test_blender_signin_reconnect.py": 1, "test_blender_start_panel.py": 5,
    "test_blender_stock_asset_recovery_gui.py": 1, "test_blender_studio_assets_gui.py": 2,
    "test_blender_studio_discoverability.py": 8, "test_blender_studio_library_cards.py": 2,
    "test_blender_studio_palette.py": 5, "test_blender_studio_tabs.py": 8, "test_blender_sub_data_ui_lifetime.py": 1,
    "test_blender_top_bar_permanence.py": 13,
    "test_blender_translation.py": 2, "test_blender_turn_recovery.py": 3, "test_blender_ui_kit_gallery.py": 5,
    "test_blender_welcome_slides.py": 10,
}


def assignments(source):
    """Line numbers of every direct look assignment in ``source``."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        targets = node.targets if isinstance(node, ast.Assign) else \
            [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
        stack = list(targets)
        while stack:
            target = stack.pop()
            if isinstance(target, (ast.Tuple, ast.List)):
                stack.extend(target.elts)
            elif isinstance(target, ast.Starred):
                stack.append(target.value)
            elif isinstance(target, ast.Attribute) and target.attr in FIELDS:
                lines.append(node.lineno)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr" \
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and node.args[1].value in FIELDS:
            lines.append(node.lineno)
    return sorted(lines)


def scanned():
    return sorted(path for path in HERE.glob("*.py")
                  if (path.name.startswith("test_blender_") or path.name.startswith("qa_")) and path.name != HELPER)


class ScannerTests(unittest.TestCase):
    def test_each_shape_is_found(self):
        source = ("view.language = 'en_US'\n"
                  "view.language, view.use_translate_interface = 'ar_EG', True\n"
                  "prefs.view.ui_scale = 2.0\n"
                  "view.ui_scale *= 2\n"
                  "setattr(view, 'language', 'de_DE')\n")
        self.assertEqual([1, 2, 2, 3, 4, 5], assignments(source))

    def test_reads_and_comparisons_are_not_assignments(self):
        source = ("start = view.language\n"
                  "if view.ui_scale == 2.0:\n    pass\n"
                  "# view.language = 'en_US'\n"
                  "text = \"view.language = 'en_US'\"\n"
                  "qa_look.apply(language='en_US')\n")
        self.assertEqual([], assignments(source))


class LookPinTests(unittest.TestCase):
    def test_no_suite_sets_the_look_directly_beyond_the_ratchet(self):
        problems = []
        for path in scanned():
            found = assignments(path.read_text(encoding="utf-8"))
            allowed = RATCHET.get(path.name, 0)
            if len(found) > allowed:
                problems.append("%s sets the interface language or scale directly at line(s) %s; use qa_look "
                                "(apply/restore or look) so a variant run keeps its language"
                                % (path.name, ", ".join(map(str, found))))
            elif len(found) < allowed:
                problems.append("%s now has %d direct look assignment(s); lower RATCHET[%r] from %d to %d"
                                % (path.name, len(found), path.name, allowed, len(found)))
        self.assertEqual([], problems, "\n".join(problems))

    def test_every_ratchet_entry_is_a_real_file(self):
        names = {path.name for path in scanned()}
        self.assertEqual([], sorted(name for name in RATCHET if name not in names))


if __name__ == "__main__":
    unittest.main()
