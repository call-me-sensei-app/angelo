# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How Test connection's report reads (endpoint_sheet.py, providers_page_personal.py, ui_text.grouped).

Covers whole numbers in each interface language's digit groups, a finding's line without its ``{format}:`` prefix
wherever a translation puts it (first, or last in right-to-left visual order), problems listed before what passed
and the passed checks folded until opened, grouped under each format's name, a row's one-line summary of the first
problem, the "Your model servers" section's locked form while a policy keeps personal connections off, connection
failures in words (endpoint_network_reason) and an unnamed server's default name. Fake bpy
(notices_fakes); no window, server or provider.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import notices_fakes  # noqa: E402
from angelo_agent import endpoint_check, endpoint_check_context  # noqa: E402
from angelo_agent.display_text import Text  # noqa: E402
from angelo_agent.endpoint_check import ERROR, OK, WARNING, Finding  # noqa: E402
from angelo_agent.ui_text import grouped  # noqa: E402

API = Text(endpoint_check.FORMAT_LABELS["openai-responses"])


class Builder:
    """Records what a card builder is asked to draw, in order."""

    def __init__(self):
        self.s, self.pad, self.inner, self.y, self.drawn = 1.0, 20, 400, 0, []

    def gap(self, pixels):
        self.y += pixels

    def paragraph(self, text, size, color=None, x=None, width=None, **_):
        self.drawn.append(("text", text, x))
        self.y += 18
        return 1

    def icon(self, kind, x, y, size):
        self.drawn.append(("icon", kind))

    def disclosure(self, action, label, expanded, size=13.5):
        self.drawn.append(("disclosure", action, label, expanded))


class _Case(unittest.TestCase):
    def setUp(self):
        modules, _ = notices_fakes.build()
        patch = mock.patch.dict(sys.modules, modules)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("endpoint_sheet", "providers_page_personal", "personal_endpoint_sheet"):
            sys.modules.pop("angelo_agent." + name, None)
            self.addCleanup(sys.modules.pop, "angelo_agent." + name, None)
        self.sheet = importlib.import_module("angelo_agent.endpoint_sheet")


class GroupedTests(unittest.TestCase):
    def test_each_languages_digit_groups(self):
        self.assertEqual([grouped(65536, code) for code in ("en", "ja", "de", "pt_BR", "fr", "sv", "hi")],
                         ["65,536", "65,536", "65.536", "65.536", "65 536", "65 536", "65,536"])
        self.assertEqual(grouped(131072, "hi"), "1,31,072")      # Lakhs.
        self.assertEqual(grouped(1310720, "en"), "1,310,720")
        self.assertEqual((grouped(4096, "es"), grouped(4096, "pl"), grouped(4096, "de")), ("4096", "4096", "4.096"))
        self.assertEqual((grouped(999, "en"), grouped(-65536, "en")), ("999", "-65,536"))


class LineTests(_Case):
    def test_the_prefix_comes_off_and_the_numbers_are_grouped(self):
        found = Finding(ERROR, Text(endpoint_check_context.CONTEXT_SERVED_SHORT, format=API, model="m", window=4096,
                                    tokens=65536))
        line, label = self.sheet.finding_line(found)
        self.assertTrue(line.startswith("The server gives m a context of 4,096 tokens, but Angelo's requests need "
                                        "65,536."), line)
        self.assertEqual(label, "OpenAI-compatible API")

    def test_a_right_to_left_translation_keeps_its_prefix_last(self):
        # Visual-order Arabic puts "{format}" at the end, after its colon: that end comes off.
        def visual(text):
            return "ﺽﺮﻌﻳ ﻡﺩﺎﺨﻟﺍ :" + str(text.fields["format"]) if isinstance(text, Text) else text
        with mock.patch.object(self.sheet, "shown", visual):
            line, _ = self.sheet.finding_line(Finding(OK, Text(endpoint_check.MODELS_LISTED, format="X")))
        self.assertEqual(line, "ﺽﺮﻌﻳ ﻡﺩﺎﺨﻟﺍ")

    def test_a_finding_without_a_format_is_shown_whole(self):
        line, label = self.sheet.finding_line(Finding(ERROR, Text(endpoint_check.CHECK_FAILED, message="boom")))
        self.assertEqual((line, label), ("The check stopped: boom", None))


class ReportTests(_Case):
    FINDINGS = (Finding(OK, Text(endpoint_check.MODELS_LISTED, format=API)),
                Finding(OK, Text(endpoint_check.TOOL_OK, format=API, model="m")),
                Finding(WARNING, Text(endpoint_check.STREAMING_UNKNOWN, format=API)),
                Finding(ERROR, Text(endpoint_check_context.CONTEXT_CUT, format=API, model="m", tokens=65536, kept=4096)))

    def test_problems_first_and_what_passed_folded(self):
        b = Builder()
        self.sheet.draw_findings(b, self.FINDINGS, False)
        texts = [item[1] for item in b.drawn if item[0] == "text"]
        icons = [item[1] for item in b.drawn if item[0] == "icon"]
        self.assertEqual(texts[0], "OpenAI-compatible API")    # The group's heading, once.
        self.assertTrue(texts[1].startswith("The server cut a request of about 65,536 tokens to 4,096"), texts[1])
        self.assertTrue(texts[2].startswith("The reply was too short"), texts[2])
        self.assertEqual(icons, ["cross", "alert"])
        self.assertEqual(b.drawn[-1], ("disclosure", "findings", "Passed checks (2)", False))
        self.assertFalse(any("lists every" in t for t in texts))
        self.assertFalse(any(t.startswith("OpenAI") and ":" in t[:30] for t in texts))   # No per-line prefix.

    def test_opened_it_lists_what_passed(self):
        b = Builder()
        self.sheet.draw_findings(b, self.FINDINGS, True)
        self.assertEqual([item[1] for item in b.drawn if item[0] == "icon"], ["cross", "alert", "check", "check"])
        self.assertIn("The server lists every configured model", [item[1] for item in b.drawn if item[0] == "text"])

    def test_two_formats_get_a_heading_each(self):
        claude = Text(endpoint_check.FORMAT_LABELS["anthropic-messages"])
        b = Builder()
        self.sheet.draw_findings(b, (Finding(ERROR, Text(endpoint_check.STREAMING_UNKNOWN, format=API)),
                                     Finding(ERROR, Text(endpoint_check.STREAMING_UNKNOWN, format=claude))), False)
        texts = [item[1] for item in b.drawn if item[0] == "text"]
        self.assertEqual([t for t in texts if t.endswith("compatible API")],
                         ["OpenAI-compatible API", "Anthropic-compatible API"])

    def test_a_rows_summary_names_the_first_problem(self):
        report = endpoint_check.Report(self.FINDINGS)
        self.assertEqual(self.sheet.summary(report), "Context too short: the server kept 4,096 of 65,536 tokens")
        served = Finding(ERROR, Text(endpoint_check_context.CONTEXT_MODEL_MAX, format=API, model="m", maximum=40960,
                                     tokens=65536))
        self.assertEqual(self.sheet.summary(endpoint_check.Report((served,))), "m reads at most 40,960 of the 65,536 "
                                                                                "tokens needed")
        other = Finding(ERROR, Text(endpoint_check.CHECK_FAILED, message="boom"))
        self.assertIsNone(self.sheet.summary(endpoint_check.Report((other,))))   # The row's generic line instead.


class LockedTests(_Case):
    def test_the_section_says_why_in_its_place(self):
        page = importlib.import_module("angelo_agent.providers_page_personal")
        from angelo_agent import managed_policy
        section = page.locked(Text(managed_policy.PERSONAL_OFF))
        self.assertEqual((section["title"], section["rows"]), ("Your model servers", []))
        from angelo_agent.display_text import shown
        self.assertEqual(section["lock"], shown(Text(managed_policy.PERSONAL_OFF)))
        self.assertNotIn("add", section)


class NetworkReasonTests(unittest.TestCase):
    def test_failures_read_as_words_never_errno(self):
        import errno
        import socket
        import urllib.error
        from angelo_agent import endpoint_network_reason as why
        cases = ((ConnectionRefusedError(111, "Connection refused"), why.REFUSED),
                 (urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")), why.REFUSED),
                 (OSError(10061, "x"), why.REFUSED),            # Windows numbers it its own way (WSAECONNREFUSED).
                 (urllib.error.URLError("timed out"), why.TIMED_OUT), (TimeoutError(), why.TIMED_OUT),
                 (socket.gaierror(8, "nodename nor servname provided"), why.NO_NAME),
                 (OSError(errno.EHOSTUNREACH, "No route to host"), why.NO_ROUTE),
                 (ConnectionResetError(54, "reset"), why.RESET), (ValueError("bad url"), why.FAILED))
        for error, template in cases:
            with self.subTest(error=repr(error)):
                found = why.reason(error)
                self.assertEqual(found.template, template)
                self.assertNotIn("Errno", str(found))

    def test_find_models_says_it_in_words(self):
        from angelo_agent import endpoint_discovery
        state, text = endpoint_discovery.models("http://127.0.0.1:9", opener=endpoint_check.urllib.request.build_opener(
            endpoint_check.urllib.request.ProxyHandler({})))
        self.assertEqual((state, text.template), ("failed", endpoint_discovery.UNREACHABLE))
        self.assertNotIn("Errno", str(text))
        self.assertIsInstance(text.fields["message"], Text)


class DefaultNameTests(_Case):
    def name(self, address, existing=()):
        sheet_module = importlib.import_module("angelo_agent.personal_endpoint_sheet")
        sheet = sheet_module.PersonalEndpointSheet()
        sheet.address.text = address
        names = [mock.Mock() for _ in existing]
        for item, n in zip(names, existing):
            item.name = n   # ``name`` is a Mock constructor argument, so it is set as an attribute.
        with mock.patch.object(sheet_module.personal, "endpoints", lambda: names):
            return sheet._default_name()

    def test_what_and_where_never_the_address_twice(self):
        self.assertEqual(self.name("http://localhost:11434"), "Ollama on this computer")
        self.assertEqual(self.name("http://localhost:1234/v1"), "LM Studio on this computer")
        self.assertEqual(self.name("http://127.0.0.1:9000"), "Model server on this computer")
        self.assertEqual(self.name("http://192.168.1.20:8000"), "Model server on 192.168.1.20")
        self.assertEqual(self.name(""), "My model server")

    def test_a_taken_name_gets_the_port(self):
        self.assertEqual(self.name("http://127.0.0.1:9000", ["Model server on this computer"]),
                         "Model server on this computer (9000)")


if __name__ == "__main__":
    unittest.main()
