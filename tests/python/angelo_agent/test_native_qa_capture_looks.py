# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A language run fails when one of its captures was drawn in another language (``qa_capture_looks``).

Without Blender: the recorded looks are written by hand, the way ``qa_capture_looks._record`` writes them, and the
runner's plans are built to see which runs are checked, the recorder start and the language travel.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import tempfile
import unittest
from pathlib import Path

import native_suite_manifest as manifest
import qa_capture_looks as looks
import run_native_suites as runner


def write(folder, *lines):
    with open(Path(folder) / looks.LOG, "w", encoding="utf-8") as stream:
        for line in lines:
            stream.write((line if isinstance(line, str) else json.dumps(line)) + "\n")


def plan(suite, base_env=None):
    with tempfile.TemporaryDirectory() as folder:
        return runner.plan_suite(suite, Path(folder), Path(folder, "Angelo"), dict(base_env or {}), gui=True)


def window_suites():
    return [suite for suite in manifest.expand(manifest.SUITES)
            if suite.kind == manifest.GUI and not suite.host_launcher]


class LanguageTests(unittest.TestCase):
    def test_the_apps_own_ids_and_region_forms(self):
        ids = looks.known()
        self.assertTrue({"ar", "de", "ja", "zh_HANS", "zh_HANT", "pt_BR", "en_US"} <= ids, ids)
        cases = {"ar": "ar", "de": "de", "es": "es", "zh_HANS": "zh_HANS", "zh_HANT": "zh_HANT", "pt_BR": "pt_BR",
                 "ar_EG": "ar", "de_DE": "de", "ja_JP": "ja", "en_US": "en", "zh_Hans": "zh_HANS", "pt_PT": "pt",
                 "1440x875": "", "": "", "fast": ""}
        for value, language in cases.items():
            with self.subTest(value=value):
                self.assertEqual(language, looks.normalize(value, ids))

    def test_a_caller_language_turns_on_the_interface_language_blender_offers(self):
        """``--language de`` set ``view.language = "de"``, which Blender does not offer: every suite stopped."""
        offered = ["DEFAULT", "ar_EG", "de_DE", "en_US", "ja_JP", "pt_BR", "pt_PT", "zh_HANS", "es"]
        ids = looks.known()
        cases = {"de": "de_DE", "de_DE": "de_DE", "ar": "ar_EG", "ja": "ja_JP", "pt_BR": "pt_BR", "zh_HANS": "zh_HANS",
                 "es": "es", "en": "en_US", "en_US": "en_US", "ko": "", "fast": ""}
        for value, language in cases.items():
            with self.subTest(value=value):
                self.assertEqual(language, looks.interface_language(value, offered, ids))

    def test_variant_language_from_its_env_or_its_declaration(self):
        self.assertEqual("de", looks.variant_language(manifest.Variant("de", (("ANGELO_X_LANGUAGE", "de"),))))
        self.assertEqual("zh_HANT", looks.variant_language(manifest.Variant("zh", (("X", "zh_HANT"),))))
        self.assertEqual("ar", looks.variant_language(manifest.Variant("rtl", (), language="ar_EG")))
        self.assertEqual("", looks.variant_language(manifest.Variant("narrow", (), window=(1024, 700))))
        self.assertEqual("", looks.variant_language(manifest.Variant("w", (("ANGELO_PLUS_MENU_WINDOW", "1440x875"),))))
        self.assertEqual("", looks.variant_language(None))

    def test_named_language(self):
        cases = {"model-default-de.png": "de", "1024x700-ar_EG-page-flows-top.png": "ar", "card-zh_HANS.png": "zh_HANS",
                 "card-pt_BR-end.png": "pt_BR", "tool-text-2-arabic.png": "ar", "approval-title-en.png": "en",
                 "face-doubts.png": None, "make-it-pop.png": None, "chat-id-row.png": None, "idle-dead-end.png": None}
        for name, language in cases.items():
            with self.subTest(name=name):
                self.assertEqual(language, looks.named_language(name))


class ReasonTests(unittest.TestCase):
    def test_english_drawn_in_a_german_run_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, {"filepath": "/qa/card.png", "language": "en_US", "translate": False},
                  {"filepath": "/qa/card-open.png", "language": "de", "translate": True})
            found = looks.reasons(folder, "de")
        self.assertEqual(1, len(found))
        self.assertIn("card.png drawn in en", found[0])

    def test_translation_off_is_english_even_with_a_german_language(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, {"filepath": "/qa/x.png", "language": "de_DE", "translate": False})
            self.assertEqual(1, len(looks.reasons(folder, "de")))

    def test_a_region_form_matches_the_apps_id(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, {"filepath": "/qa/x.png", "language": "ar_EG", "translate": True})
            self.assertEqual([], looks.reasons(folder, "ar"))

    def test_a_capture_naming_its_language_is_judged_by_its_name(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, {"filepath": "/qa/card-ar.png", "language": "ar", "translate": True},
                  {"filepath": "/qa/card-en.png", "language": "en_US", "translate": False},
                  {"filepath": "/qa/card-ja.png", "language": "de", "translate": True})
            found = looks.reasons(folder, "de")
        self.assertEqual(["card-ja.png"], [reason.split()[1] for reason in found])

    def test_an_unreadable_line_is_a_reason_not_a_crash(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, {"filepath": "/qa/x.png", "language": "de", "translate": True}, '{"filepath": "/qa/y.p')
            found = looks.reasons(folder, "de")
        self.assertEqual(1, len(found))
        self.assertIn("line 2 unreadable", found[0])

    def test_no_language_or_no_record_judges_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual([], looks.reasons(folder, "de"))
            write(folder, {"filepath": "/qa/x.png", "language": "en_US", "translate": False})
            self.assertEqual([], looks.reasons(folder, ""))


class RunnerTests(unittest.TestCase):
    def test_every_language_run_is_checked(self):
        # A variant that sets a language must be read as one; a run with the caller's language checks every window
        # suite. Either way the plan carries the expected language, its env and the recorder's own argument.
        for suite in window_suites():
            named = suite.variant is not None and any(
                "LANG" in key.upper() or "LOCALE" in key.upper() for key, _ in suite.variant.env)
            if named:
                with self.subTest(suite=suite.name):
                    self.assertTrue(plan(suite)["expect_language"], "a language variant the check cannot read")
        for suite in window_suites()[:40]:
            with self.subTest(suite=suite.name, caller="de"):
                planned = plan(suite, {looks.CALLER_ENV: "de"})
                expected = looks.variant_language(suite.variant) or "de"
                self.assertEqual(expected, planned["expect_language"])
                self.assertEqual(expected, planned["env"][looks.ENV])
                lines = [planned["command"][i + 1] for i, part in enumerate(planned["command"]) if part == "--python-expr"]
                recorder = [line for line in lines if "qa_capture_looks.install(" in line]
                self.assertEqual(1, len(recorder), planned["command"])
                turned_on = "" if looks.variant_language(suite.variant) else "de"   # The variant's own: no override.
                self.assertIn("install(%r)" % turned_on, recorder[0])

    def test_runs_without_a_language_and_background_runs_start_nothing(self):
        suite = next(s for s in window_suites() if s.variant is None)
        planned = plan(suite)
        self.assertEqual("", planned["expect_language"])
        self.assertFalse(any("qa_capture_looks" in part for part in planned["command"]))
        background = next(s for s in manifest.expand(manifest.SUITES) if s.kind != manifest.GUI and not s.host_launcher)
        with tempfile.TemporaryDirectory() as folder:
            planned = runner.plan_suite(background, Path(folder), Path(folder, "Angelo"), {looks.CALLER_ENV: "de"})
        self.assertEqual("", planned["expect_language"])
        self.assertNotIn("--python-expr", planned["command"])

    def test_each_startup_line_is_its_own_argument(self):
        suite = manifest.by_name()["test_blender_stale_frames"]
        command = runner.build_command(suite, Path("angelo"), True, Path("qa"), first="a = 1", looks="b = 2")
        self.assertEqual(["--python-expr", "a = 1", "--python-expr", "b = 2", "--python"], command[-6:-1])

    def test_an_unknown_caller_language_is_refused_before_any_suite(self):
        self.assertEqual(2, runner.main(["--binary", "/bin/sh", "--language", "klingon"], base_env={},
                                        addon_check=lambda binary, root: self.fail("checked the add-on first")))


if __name__ == "__main__":
    unittest.main()
