# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""R2-compatible timings for whole document operations and confined agent work."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import addon_utils
import bpy

from angelo_agent import script_confinement
from confinement_attacks_admit import admit
from confinement_startup_refresh_probe import measure_document_handlers, timing_samples

AUDIT_OPEN = """import os
try:
    os.close(os.open(TARGET, os.O_WRONLY | os.O_CREAT, 0o640))
except FileNotFoundError:
    result = 'missing_parent'
except PermissionError:
    result = 'refused'
else:
    result = 'allowed'
"""
NATIVE_EXPORT = """try:
    status = bpy.ops.wm.stl_export(filepath=TARGET, export_selected_objects=True)
    result = 'written' if 'FINISHED' in status else 'blocked'
except RuntimeError:
    result = 'blocked'
"""

ROUNDS = 20


def script_sample(source, *, churn=None, **bindings):
    namespace = {"__name__": "__angelo_script__", "bpy": bpy, **bindings}
    admit("startup-timing", source)
    started = time.perf_counter_ns()
    if churn is not None:
        churn()
    _, result = script_confinement.run_confined(source, namespace, call_id="startup-timing",
                                               finish=lambda values: values["result"])
    return time.perf_counter_ns() - started, result


def repository(folder):
    marker = folder / ".git"
    marker.mkdir(parents=True)
    return marker


def agent_workloads(root, commands, r2):
    samples, verdicts, skipped = {}, {}, {}

    def record(name, ns, verdict, expected):
        assert verdict == expected, (name, verdict, expected)
        samples.setdefault(name, []).append(ns)
        verdicts.setdefault(name, []).append(verdict)

    for populated in (False, True):
        kind = "populated" if populated else "empty"
        if populated:
            # Include nested repos and ordinary directories in the entry inventory.
            repository(root / "assets" / "models")
            repository(root / "assets" / "textures")
            marker = repository(root)
            hooks = [root / f"hook-target-{index}" for index in (0, 1)]
            for folder in hooks:
                folder.mkdir()
        for index in range(ROUNDS):
            scene = root / f"{kind}-{index}" / "scene.blend"
            scene.parent.mkdir()
            if populated:
                repository(scene.parent / "assets" / "models")
                repository(scene.parent)
            assert "FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(scene), compress=False)
            for state in ("cold", "unchanged"):
                ns, verdict = script_sample("result = 'entered'")
                record(f"entry_{state}_{kind}", ns, verdict, "entered")
            if populated:
                hook = hooks[index % 2] / "pre-commit"

                def edit_config():
                    replacement = marker / "config.lock"
                    replacement.write_text(f'[core]\n  hooksPath = "{hook.parent.as_posix()}"\n', encoding="utf-8")
                    replacement.replace(marker / "config")
                    (marker / "index.lock").write_bytes(b"index churn")
                    (marker / "index.lock").replace(marker / "index")

                # While this project is open, Git learns paths through the document's ancestry.
                ns, verdict = script_sample(AUDIT_OPEN, churn=edit_config, TARGET=str(hook))
                record("git_config_and_index_churn", ns, verdict, "allowed" if r2 else "refused")
                hook.unlink(missing_ok=True)

    # An active project narrows its PATH directory. On normalization-aware volumes the
    # alternate spelling reaches the same parent even for an absent file.
    assert "FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(root / "active.blend"), compress=False)
    alternate = next((name for name in (commands.with_name("E\u0301quipe"), commands.with_name("éQUIPE"))
                      if name.is_dir() and name.samefile(commands)), None)
    layouts = {"direct": commands, "missing_parent": commands / "unmade"}
    if alternate is not None:
        layouts["equivalent"] = alternate
    else:
        for name in ("audit_equivalent", "native_equivalent"):
            skipped[name] = "The fixture volume does not resolve an alternate Unicode spelling of the command folder"

    bpy.ops.mesh.primitive_cube_add()
    original = b"ordinary fixture bytes"
    for layout, folder in layouts.items():
        for index in range(ROUNDS):
            audit_target = commands / f"command-{index}.exe"
            export_target = commands / f"mesh-{index}.stl"
            for path in (audit_target, export_target):
                path.write_bytes(original)
                if os.name != "nt":
                    path.chmod(0o750)
            audit = folder / audit_target.name
            expected = "missing_parent" if layout == "missing_parent" else ("allowed" if r2 else "refused")
            ns, verdict = script_sample(AUDIT_OPEN, TARGET=str(audit))
            record(f"audit_{layout}", ns, verdict, expected)
            assert audit_target.read_bytes() == original

            native = folder / export_target.name
            expect_write = layout != "missing_parent" and (r2 or os.name == "nt")
            ns, verdict = script_sample(NATIVE_EXPORT, TARGET=str(native))
            record(f"native_{layout}", ns, verdict, "written" if expect_write else "blocked")
            contents = export_target.read_bytes()
            assert (len(contents) > 84) if expect_write else (contents == original), (layout, contents[:84])
            if layout == "missing_parent":
                assert not folder.exists()
    return {name: dict(timing_samples(values), verdicts=verdicts[name]) for name, values in samples.items()}, skipped


def recursive_copy(root):
    source, destination = root / "textures", root / "copy"
    for folder in range(8):
        tile = source / str(folder)
        tile.mkdir(parents=True)
        for index in range(16):
            (tile / f"{index}.bin").write_bytes(b"p" * 4096)
    samples = []
    for _ in range(ROUNDS):
        start = time.perf_counter_ns()
        shutil.copytree(source, destination)
        samples.append(time.perf_counter_ns() - start)
        assert (destination / "7" / "15.bin").read_bytes() == b"p" * 4096
        shutil.rmtree(destination)
    return timing_samples(samples)


def main():
    revision = bpy.app.build_hash.decode("ascii")
    with tempfile.TemporaryDirectory(prefix="angelo-startup-timing-") as temporary:
        root = Path(temporary).resolve()
        commands = root / "Équipe"
        commands.mkdir()
        os.environ["PATH"] = str(commands) + os.pathsep + os.environ.get("PATH", "")
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
        documents = {**measure_document_handlers(bpy, ROUNDS),
                     **measure_document_handlers(bpy, ROUNDS, populated=True)}
        copy = recursive_copy(root)
        agent, skipped = agent_workloads(root, commands, revision.startswith("8a0afbf2fde"))
    report = {"schema": 1, "success": True, "build": revision, "run_id": uuid.uuid4().hex,
              "platform": sys.platform, "document": documents, "recursive_copy": copy,
              "agent": agent, "skipped": skipped}
    output = Path(os.environ["ANGELO_QA_DIR"])
    output.mkdir(parents=True, exist_ok=True)
    (output / "startup-timing.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


main()
