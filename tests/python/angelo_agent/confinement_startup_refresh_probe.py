# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Time Open and Save As with the confinement installed (its document handlers republish the write roots)."""

import suite_isolation  # noqa: F401

import statistics
import tempfile
import time
from pathlib import Path


DOCUMENT_CASES = ("save_first", "save_repeat", "open_first", "open_repeat")


def timing_samples(values):
    return {"median_ns": statistics.median(values),
            "p95_ns": sorted(values)[(95 * len(values) + 99) // 100 - 1],
            "samples_ns": values}


def measure_document_handlers(bpy, rounds=20, *, populated=False):
    """Time the entire operator. Require a matching post-handler receipt for each document."""
    handlers = bpy.app.handlers
    samples = {name: [] for name in DOCUMENT_CASES}
    handler_calls = []

    @handlers.persistent
    def on_save(path):
        handler_calls.append(("save", path))

    @handlers.persistent
    def on_load(path):
        handler_calls.append(("open", path))

    def measure(phase, target, operator, **options):
        before = len(handler_calls)
        started = time.perf_counter_ns()
        result = operator(filepath=str(target), **options)
        ns = time.perf_counter_ns() - started
        assert "FINISHED" in result and Path(bpy.data.filepath) == target, (target, result, bpy.data.filepath)
        operation = phase.split("_", 1)[0]
        assert len(handler_calls) == before + 1 and handler_calls[-1][0] == operation
        assert Path(handler_calls[-1][1]) == target, handler_calls[-1]
        samples[phase].append(ns)

    with tempfile.TemporaryDirectory(prefix="angelo-document-timing-") as temp:
        root = Path(temp).resolve()
        pairs = []
        for index in range(rounds):
            saved, opened = root / str(index) / "save", root / str(index) / "open"
            saved.mkdir(parents=True)
            opened.mkdir()
            if populated:
                for folder in (saved, opened):
                    for project in (folder, folder / "assets" / "library"):
                        metadata = project / ".git"
                        metadata.mkdir(parents=True)
                        include = project / "config.inc"
                        include.write_text("[core]\n  hooksPath = .project-hooks\n", encoding="utf-8")
                        (metadata / "config").write_text(f'[include]\n  path = "{include.as_posix()}"\n',
                                                         encoding="utf-8")
            target = opened / "scene.blend"
            assert "FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(target), copy=True, compress=False)
            pairs.append((saved / "scene.blend", target))
        handlers.save_post.append(on_save)
        handlers.load_post.append(on_load)
        try:
            for save_path, open_path in pairs:
                for phase in ("save_first", "save_repeat"):
                    measure(phase, save_path, bpy.ops.wm.save_as_mainfile, compress=False)
                for phase in ("open_first", "open_repeat"):
                    measure(phase, open_path, bpy.ops.wm.open_mainfile, load_ui=False, use_scripts=False)
        finally:
            handlers.save_post.remove(on_save)
            handlers.load_post.remove(on_load)
    assert all(len(values) == rounds for values in samples.values()), samples
    suffix = "_populated" if populated else ""
    return {name + suffix: dict(timing_samples(values), handler_calls=len(values))
            for name, values in samples.items()}
