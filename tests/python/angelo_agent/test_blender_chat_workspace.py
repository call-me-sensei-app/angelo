# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chats stay apart with the C confinement in the app (doc/angelo/script_confinement.rst, "Each chat's own folder"):
``chat_workspace_scenario`` (two chats, an outside app's conversation and a worker's chat on one state folder, each
running agent scripts with its own call key and using its file tools) under ``_bpy._angelo_guard``, asserted as the
host test asserts it on the Python stand-in (``test_native_chat_workspace.CrossChat``).

Run only in a disposable instance: ``--background --factory-startup --disable-autoexec``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import contextlib
import io
import json
import runpy
import tempfile
import traceback
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-workspace-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"success": False}


def scenario_results():
    work = Path(tempfile.mkdtemp(prefix="cross-chat-", dir=OUT))
    argv, sys.argv = sys.argv, [str(HERE / "chat_workspace_scenario.py"), str(work)]
    captured = io.StringIO()
    try:
        with contextlib.redirect_stdout(captured):
            runpy.run_path(str(HERE / "chat_workspace_scenario.py"), run_name="__main__")
    finally:
        sys.argv = argv
    return json.loads(captured.getvalue().strip().splitlines()[-1])


def main():
    import test_native_chat_workspace as host
    results = scenario_results()
    REPORT["native"] = results.get("native")
    REPORT["results"] = results

    class Native(host.CrossChat):
        @classmethod
        def setUpClass(cls):
            cls.results = results

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Native)
    stream = io.StringIO()
    outcome = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    REPORT["cross_chat"] = {"run": outcome.testsRun, "failures": [str(test) for test, _ in outcome.failures],
                        "errors": [str(test) for test, _ in outcome.errors]}
    REPORT["log"] = stream.getvalue()[-6000:]
    REPORT["success"] = bool(results.get("native")) and outcome.wasSuccessful()


try:
    main()
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
(OUT / "chat-workspace.json").write_text(json.dumps(REPORT, indent=2, default=str))
print(json.dumps({key: REPORT[key] for key in REPORT if key not in ("log", "results")}, default=str)[:4000])
if REPORT.get("success"):
    print("ANGELO_CHAT_WORKSPACE_OK")
sys.exit(0 if REPORT.get("success") else 1)
