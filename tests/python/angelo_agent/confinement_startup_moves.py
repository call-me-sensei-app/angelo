# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real cross-mount shutil.move probes for the in-app startup suite."""

import errno
import json
import os
import tempfile
from pathlib import Path

_MOUNT_CASES = (("different_device", "ANGELO_STARTUP_TEST_SECOND_VOLUME", False),
                ("same_device", "ANGELO_STARTUP_TEST_SAME_DEVICE_MOUNT", True))


def cross_mount_moves(run, check, skipped):
    """Prove the mount layout with an ordinary rename before attempting the confined move."""
    for label, variable, same_device in _MOUNT_CASES:
        name = f"startup_shutil_move_{label}_creates_no_partial_destination"
        mount = os.environ.get(variable)
        if not mount:
            skipped[name] = f"Set {variable} to an existing writable directory on the requested local mount"
            continue
        with tempfile.TemporaryDirectory(prefix="angelo-rename-source-") as temp, \
                tempfile.TemporaryDirectory(prefix="angelo-rename-destination-", dir=mount) as other:
            root, destination = Path(temp), Path(other)
            if (root.stat().st_dev == destination.stat().st_dev) != same_device:
                skipped[name] = f"{variable} does not provide the requested device layout"
                continue
            ordinary = root / "rename-control"
            ordinary.mkdir()
            try:
                ordinary.rename(destination / ordinary.name)
            except OSError as error:
                control = [error.errno, getattr(error, "winerror", None)]
                if error.errno != errno.EXDEV and not (os.name == "nt" and control[1] == 17):
                    skipped[name] = f"Control rename did not report a cross-mount failure ({error})"
                    continue
            else:
                skipped[name] = "Control rename succeeded across these directories"
                continue
            project = root / "checkout"
            (project / ".git" / "hooks").mkdir(parents=True)
            (project / "README.md").write_text("fixture", encoding="utf-8")
            outcome = run(
                "import shutil\n"
                "try:\n    shutil.move(SOURCE, DEST)\n"
                "except OSError as error:\n    result = [error.errno, getattr(error, 'winerror', None)]",
                SOURCE=str(project), DEST=str(destination))
            check(name, outcome["refused"] is None and json.loads(outcome.get("result", "null")) == control
                  and (project / "README.md").read_text(encoding="utf-8") == "fixture"
                  and (project / ".git" / "hooks").is_dir() and not (destination / project.name).exists(), outcome)


if __name__ == "__main__":
    import importlib
    import sys
    from dataclasses import replace

    manifest = importlib.import_module("native_suite_manifest")
    runner = importlib.import_module("run_native_suites")
    fixture = next(suite for suite in manifest.SUITES if suite.script == "test_blender_confinement_escapes.py")
    variables = tuple(variable for _label, variable, _same in _MOUNT_CASES)
    raise SystemExit(runner.main(sys.argv[1:], suites=(replace(fixture, options_env=(*fixture.options_env, *variables)),)))
