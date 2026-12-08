# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The colour libraries' audit Angelo ships (scripts/addons_core/angelo_agent/assets/colour_audited.json, built by
scripts/angelo/colour_audit.py; doc/angelo/script_confinement_pipeline.rst, "Every call classified").

A callable is allowed unjudged only with a signature digest the audit recorded, and its ``__doc__`` (what is digested)
holds default arguments that differ by platform: an audit missing a platform's enumeration refuses that platform's
ordinary calls (build3 of 0428d9409b3: MaterialX's FileSearchPath on Windows). So the audit names every platform
Angelo ships on, each with its whole enumeration (every core module's callables), each allowed id holds a digest,
and nothing the builder's reviewed REFUSED list or a module it hasn't reviewed yet names is allowed (the file can't
drift from its builder). test_blender_confinement_pipeline checks the digests against the running build on each
platform.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util  # noqa: E402
import json  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
AUDIT = ROOT / "scripts/addons_core/angelo_agent/assets/colour_audited.json"


def builder():
    spec = importlib.util.spec_from_file_location("colour_audit", ROOT / "scripts/angelo/colour_audit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Audit(unittest.TestCase):
    def setUp(self):
        self.audit = json.loads(AUDIT.read_text(encoding="utf-8"))
        self.builder = builder()

    def test_it_was_built_from_every_platform_angelo_ships_on(self):
        self.assertEqual(sorted(self.audit.get("platforms", [])), sorted(self.builder.PLATFORMS),
                         "rebuild it with colour_audit.py from each platform's colour enumeration")

    def test_each_platform_gave_its_whole_enumeration(self):
        counts = self.audit.get("platform_callables", {})
        self.assertEqual(sorted(counts), sorted(self.builder.PLATFORMS))
        self.assertTrue(all(isinstance(count, int) and count > 0 for count in counts.values()), counts)

    def test_every_allowed_id_holds_a_digest(self):
        empty = sorted(ident for ident, digests in self.audit["allowed"].items()
                       if not digests or not all(isinstance(digest, str) for digest in digests))
        self.assertEqual(empty, [])

    def test_nothing_reviewed_as_refused_is_allowed(self):
        self.assertEqual(sorted(set(self.audit["allowed"]) & self.builder.REFUSED), [])

    def test_nothing_of_a_module_not_reviewed_yet_is_allowed(self):
        self.assertEqual(sorted(ident for ident in self.audit["allowed"]
                                if ident.split(":", 1)[0].startswith(self.builder.UNREVIEWED_MODULES)), [])

    def test_the_builder_refuses_an_audit_missing_a_platform(self):
        core = [{"id": module + ":x", "module": module, "kind": "function", "digest": "0", "overloads": []}
                for module in self.builder.CORE_MODULES]
        enumeration = {"versions": {module: "1" for module in self.builder.CORE_MODULES}, "callables": core}
        with self.assertRaises(SystemExit):
            self.builder.merge([dict(enumeration, platform=platform) for platform in self.builder.PLATFORMS[:-1]])
        merged = self.builder.merge([dict(enumeration, platform=platform) for platform in self.builder.PLATFORMS])
        self.assertEqual(merged["platforms"], sorted(self.builder.PLATFORMS))
        with self.assertRaises(SystemExit):   # The same platform twice.
            self.builder.merge([dict(enumeration, platform=platform) for platform in self.builder.PLATFORMS] +
                               [dict(enumeration, platform=self.builder.PLATFORMS[0])])
        with self.assertRaises(SystemExit) as caught:   # Every platform, one of them naming no module versions.
            self.builder.merge([dict(enumeration, platform=platform) for platform in self.builder.PLATFORMS[:-1]] +
                               [dict(enumeration, platform=self.builder.PLATFORMS[-1], versions={})])
        self.assertIn("names no module versions", str(caught.exception))
        partial = dict(enumeration, callables=core[1:])   # A platform's enumeration missing a core module.
        with self.assertRaises(SystemExit):
            self.builder.merge([dict(enumeration, platform=platform) for platform in self.builder.PLATFORMS[:-1]] +
                               [dict(partial, platform=self.builder.PLATFORMS[-1])])


if __name__ == "__main__":
    unittest.main()
