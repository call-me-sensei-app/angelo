# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What ships never names a test machine: evidence in a comment says "a Windows test machine", never its host name.

2.2.0 break-it NIT-6: shipped comments named the test VMs a finding came from ("ab-opus", "gate-sol-b"). The release
scan (``builder_paths``) looks for the builder's own identity in a built bundle; this reads the shipped sources for
any host by the names test machines are given: ``angelo-win-*``, ``angelo-vmci-*``, ``angelo-lane-*`` and the
bench machines' ``<role>-<model>`` (gate, ab, hbm, aids with opus, sol, astra or carbon). Machine roles such as
"Mac 1" or "the Windows VM" are not host names.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# Where Angelo's own sources ship from (the public repository and the app): Python, C++, docs and catalogues.
SHIPPED = {"scripts/addons_core/angelo_agent": ("*.py",), "scripts/startup": ("*.py",), "scripts/modules": ("*.py",),
           "intern/ghost/intern": ("*.cc", "*.hh", "*.h"), "doc/angelo": ("*.rst",), "locale/angelo": ("*.po", "*.pot")}
HOST = re.compile(r"\b(?:angelo-(?:win|vmci|lane)-[a-z0-9-]+|(?:gate|ab|hbm|aids)-(?:opus|sol|astra|carbon)"
                  r"(?:-[a-z0-9]+)?)\b", re.IGNORECASE)


# What Angelo's own tools name the files and folders they make, by a ``mktemp`` template's stem (``NAME.XXXXXXXX``):
# a document quoting one names a path on the machine that ran the tool, not a machine (final_runs.rst quotes the GCP
# launcher's ``angelo-win-ownership.*`` recovery directory). Read from the tools, so no host can be listed here.
TOOLS = {"scripts/angelo": ("*.sh", "*.py", "*.zsh", "*.ps1")}
TEMPLATE = re.compile(r"(" + HOST.pattern + r")\.X{6,}", re.IGNORECASE)


def tool_files():
    return {match.group(1) for folder, patterns in TOOLS.items() for pattern in patterns
            for path in (ROOT / folder).rglob(pattern)
            for match in TEMPLATE.finditer(path.read_text(encoding="utf-8", errors="replace"))}


def named(text, paths=frozenset()):
    """The host names in ``text``; a tool's temporary file in its template forms (``stem.*``, ``stem.XXXXXXXX``) is a
    path, but the same stem standing alone or with any other suffix is named (reviews of 69b27d9a1cc, 1848bf65da7)."""
    for stem in paths:
        text = re.sub(r"\b%s\.(?:\*|X{6,})(?![\w.-])" % re.escape(stem), " ", text)
    return sorted({match.group(0) for match in HOST.finditer(text)})


class ShippedHostNameTests(unittest.TestCase):
    def test_the_pattern_finds_test_machines_and_nothing_else(self):
        for text in ("ab-carbon", "on gate-sol-x, 2026", "angelo-win-example", "angelo-vmci-example-1",
                     "hbm-astra", "aids-opus-x-c1"):
            with self.subTest(text=text):
                self.assertTrue(named(text))
        for text in ("Mac 1", "the Windows VM", "a Windows test machine", "Opus 5.5", "sol", "tab-open",
                     "gateway", "ab-test"):
            with self.subTest(text=text):
                self.assertFalse(named(text))

    def test_a_tools_temporary_file_is_a_path_not_a_machine(self):
        paths = tool_files()
        self.assertIn("angelo-win-ownership", paths, "the GCP launcher's recovery directory (gcp_vm_bucket.sh)")
        self.assertEqual(named("its angelo-win-ownership.* folder on angelo-win-example", paths),
                         ["angelo-win-example"], "only the template's own stem is a path; a host beside it is named")
        self.assertEqual(named("angelo-win-ownership.XXXXXXXX, then angelo-win-ownership itself", paths),
                         ["angelo-win-ownership"], "a path is exempt, the same name standing alone is not")
        self.assertEqual(named("on angelo-win-ownership.example", paths), ["angelo-win-ownership"],
                         "a dotted host name sharing the stem is named")
        self.assertEqual(named("on angelo-win-ownership.XXXXXX-qa.example", paths), ["angelo-win-ownership"],
                         "only a whole template token is a path")

    def test_no_shipped_source_names_a_test_machine(self):
        found, paths = {}, tool_files()
        for folder, patterns in SHIPPED.items():
            for path in sorted(p for pattern in patterns for p in (ROOT / folder).rglob(pattern)):
                hits = named(path.read_text(encoding="utf-8", errors="replace"), paths)
                if hits:
                    found[str(path.relative_to(ROOT))] = hits
        self.assertEqual(found, {}, 'say "a Windows test machine" (or the platform), never its host name')


if __name__ == "__main__":
    unittest.main()
