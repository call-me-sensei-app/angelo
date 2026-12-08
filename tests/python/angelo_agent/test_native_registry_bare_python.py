# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The wrapped-operation registry imports under a bare ``python3``.

The macOS release build runs ``test_native_codex_approval_hold`` with the ``python3`` on the build machine's PATH
(``build_release_macos.sh``), which has no numpy, bpy or any other third-party package (the Windows stage provisions
numpy into its own Python, ``windows_release_validate.ps1``). That test imports ``wrapped_ops.registry()`` (every
operation module and everything it imports at module level), ``runtime_launch`` and ``approval_hold_probe``; the
action catalog reaches the same modules through ``wrapped_op_kinds.build``, so the probe imports it too. A numpy
import at the top of one of them stopped the 2.3.0 macOS build (W-14). This test imports all of those in a fresh
interpreter with no site-packages (``-I -S``, the checkout's own paths only) and EVERY non-stdlib module the add-on
imports anywhere blocked (``sys.modules[name] = None``), the list derived from the add-on's own source, so no module on
the gate's path can bring a third-party import-time dependency back. Such a module imports it on first use instead
(``lazy_import``).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDONS = ROOT / "scripts/addons_core"
PACKAGE = ADDONS / "angelo_agent"


def third_party_names():
    """Every top-level module name the add-on's source imports (at any depth) that is neither the standard library nor
    one of the add-on's own modules: what a bare python3 lacks."""
    own = {path.stem for path in PACKAGE.rglob("*.py")} | {path.name for path in PACKAGE.iterdir() if path.is_dir()}
    names = set()
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                names.add(node.module.split(".")[0])
    return sorted(name for name in names if name not in sys.stdlib_module_names and name not in own
                  and name not in {"angelo_agent", "__future__"})


PROBE = """
import json, sys
for name in json.loads(sys.argv[1]):
    sys.modules[name] = None   # As absent as on a bare python3: any import of it raises ImportError.
sys.path[:0] = [sys.argv[2], sys.argv[3]]   # The add-ons and the gate's own test folder, nothing installed.
from angelo_agent import action_catalog, runtime_launch, wrapped_ops  # noqa: F401  action_catalog: through
import approval_hold_probe  # noqa: F401  wrapped_op_kinds.build too; the gate's own probe, as it imports it.
print(json.dumps({"registered": len(wrapped_ops.registry()), "kinds": len(wrapped_ops.agent_kinds())}))
"""
HERE = Path(__file__).resolve().parent


class BarePythonRegistryTests(unittest.TestCase):
    def test_the_blocked_list_is_derived_and_covers_the_known_packages(self):
        names = third_party_names()
        for expected in ("numpy", "bpy", "mathutils"):
            self.assertIn(expected, names)

    def test_the_registry_imports_with_every_third_party_package_absent(self):
        names = third_party_names()
        result = subprocess.run([sys.executable, "-I", "-S", "-c", PROBE, json.dumps(names), str(ADDONS), str(HERE)],
                                capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, "with %s absent: %s" % (", ".join(names), result.stderr[-2000:]))
        counts = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertGreater(counts["registered"], 0)
        self.assertGreater(counts["kinds"], 0)


if __name__ == "__main__":
    unittest.main()
