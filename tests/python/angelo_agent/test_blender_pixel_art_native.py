# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Pixel Pencil stroke and fill regressions in a background Angelo.

Run with ``run_native_suites.py --include test_blender_pixel_art_native``.
Writes results.json, including the 2048² fill time and the active Undo step
observed when an unrelated push interrupts the Pencil.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from array import array
from contextlib import contextmanager
import ctypes
import json
from pathlib import Path
import struct
from time import perf_counter
import traceback

import bpy
import numpy as np
from _bpy import _angelo_texels as texels, _angelo_undo

from qa_person import as_person
from qa_waits import machine_limit

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
RED = (1.0, 0.0, 0.0, 1.0)
GREEN = (0.0, 1.0, 0.0, 1.0)
BLUE = (0.0, 0.0, 1.0, 1.0)
# Production regression ceiling for a 2048² (4M-texel, 1024-tile) O(N) native scanline fill + Undo encode
# (texels.fill + texels.end), scaled by machine_limit: generous headroom for parallel suite load while catching
# quadratic or per-texel Undo / tile-liveness regressions.
LARGE_FILL_MAX_SECONDS = 5.0


def peak_rss():
    try:
        import resource
    except ImportError:  # Windows.
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else 1024 * peak


def check(name, condition):
    report["checks"][name] = bool(condition)


def refuses(error_type, function, *args, message="", **kwargs):
    try:
        function(*args, **kwargs)
    except error_type as error:
        return message in str(error)
    return False


def canvas(name, width=9, height=7, **options):
    image = bpy.data.images.new(name, width, height, alpha=True, **options)
    image.use_fake_user = True
    return image


def keep_undo():
    edit = bpy.context.preferences.edit
    edit.use_global_undo = True
    edit.undo_steps = 32
    edit.undo_memory_limit = 0
    assert _angelo_undo.keep_background_document()


def undo_operator(operator, **kwargs):
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        return operator(**kwargs)


def push(message):
    assert undo_operator(bpy.ops.ed.undo_push, message=message) == {"FINISHED"}


def active_step():
    history = bpy.context.window_manager.undo_stack
    return history.active_index, history.active.name, history.active.type


def visible_steps():
    return [(step.name, step.type) for step in bpy.context.window_manager.undo_stack.steps if not step.is_substep]


def writes_refused(label, image):
    check(label + "_paint", refuses(ValueError, texels.paint, image, 0, [(2, 1)], RED, message="stroke is gone"))
    check(label + "_restore", refuses(ValueError, texels.restore, image, 0, [(2, 1)], message="stroke is gone"))
    check(label + "_fill", refuses(ValueError, texels.fill, image, 0, 2, 1, RED, message="stroke is gone"))


def interrupted_stroke():
    image = canvas("Interrupted stroke")
    original_start = bpy.context.scene.frame_start
    baseline = "Before the Pencil"
    push(baseline)
    assert texels.begin(image, space="2D") and texels.is_open()
    bpy.context.scene.frame_start = original_start + 2
    label = "Interleaved frame-range edit"
    push(label)
    pushed = active_step()
    texels.end(image)
    check("end_after_undo_push_adds_no_step", active_step() == pushed and not texels.is_open())
    writes_refused("consumed_stroke", image)
    undone = undo_operator(bpy.ops.ed.undo) == {"FINISHED"}
    check("undo_after_interruption_reaches_baseline", undone and active_step()[1] == baseline)
    # Blender's generic push still takes the initialized image step. Record that ownership gap
    # so the guard's crash regression cannot be mistaken for an independent interleaved Undo step.
    report["observed"]["interrupting_push"] = {
        "requested_name": label,
        "active_name": pushed[1],
        "active_type": pushed[2],
        "has_own_step": pushed[1] == label,
        "frame_start_after_undo": bpy.context.scene.frame_start,
    }

    before_edit = bpy.context.scene.frame_start
    bpy.context.scene.frame_start = before_edit + 5
    push("Following frame-range edit")
    check("following_edit_has_own_step", active_step()[1] == "Following frame-range edit")
    # Undo returns to the baseline step. Its snapshot predates the interleaved edit that the image step absorbed
    # (the stated limit above), so the scene comes back as the baseline recorded it, not as it was before this edit.
    check("following_edit_undo", undo_operator(bpy.ops.ed.undo) == {"FINISHED"}
          and active_step()[1] == baseline and bpy.context.scene.frame_start == original_start)


def interruption_during_argument_conversion():
    image = canvas("Argument conversion")
    push("Before argument conversion")
    assert texels.begin(image, space="2D")
    original = texels.read(image, 0, 3, 4)

    class PushOnIndex:
        def __index__(self):
            push("During coordinate conversion")
            return 3

    check("write_rechecks_step_after_python_conversion",
          refuses(ValueError, texels.paint, image, 0, [[PushOnIndex(), 4]], RED, message="stroke is gone")
          and texels.read(image, 0, 3, 4) == original and not texels.is_open())
    texels.end()

    class ReplaceOnIndex:
        def __index__(self):
            texels.end(image)
            assert texels.begin(image, space="2D")
            return 3

    assert texels.begin(image, space="2D")
    check("write_rejects_reentrant_replacement",
          refuses(ValueError, texels.paint, image, 0, [[ReplaceOnIndex(), 4]], RED, message="stroke is gone")
          and texels.read(image, 0, 3, 4) == original and texels.is_open())
    texels.end(image)


def changed_canvas():
    other = canvas("Unrelated canvas")
    other_pixel = texels.read(other, 0, 2, 1)
    for change in ("removed_during_conversion", "removed_before_poll", "reloaded_before_end"):
        image = canvas(change)
        push("Before " + change)
        history = visible_steps()
        assert texels.begin(image, space="2D")
        assert texels.paint(image, 0, [(2, 1)], RED) == 1   # A pending tile refers to this canvas.
        check(change + "_different_canvas_refused",
              refuses(RuntimeError, texels.paint, other, 0, [(2, 1)], BLUE, message="another image")
              and texels.is_open() and texels.read(other, 0, 2, 1) == other_pixel)

        if change == "removed_during_conversion":
            name = image.name

            class RemoveOnIndex:
                def __index__(self):
                    bpy.data.images.remove(bpy.data.images[name])
                    return 2

            check(change + "_write", refuses(ValueError, texels.paint, image, 0, [(RemoveOnIndex(), 1)], GREEN,
                                             message="stroke is gone"))
        elif change == "removed_before_poll":
            name, uid = image.name, image.session_uid
            bpy.data.images.remove(image)
            replacement = canvas(name)
            check(change + "_poll", replacement.name == name and replacement.session_uid != uid
                  and not texels.is_open())
            writes_refused(change + "_same_name", replacement)
        else:
            image.reload()
            texels.end(image)

        writes_refused(change, image)
        texels.end(image)
        check(change + "_no_image_step", visible_steps() == history and not texels.is_open())
        as_person(push, "After " + change)
        check(change + "_following_push_owns_step", active_step()[1] == "After " + change)
        assert texels.begin(other, space="2D")
        check(change + "_fresh_stroke", texels.paint(other, 0, [(3, 1)], BLUE) == 1)
        texels.end(other)


def fill_pixels(image, colour):
    width, height = image.size
    image.pixels.foreach_set(np.broadcast_to(np.array(colour, dtype=np.float32), (height, width, 4)).ravel())


def generic_push_claims_stale_step():
    """A pending Pencil step claimed by any other Undo push after its canvas went (removed, reloaded, cache-freed
    with the same source revision, or resized in place — both out-of-bounds and in-bounds) before the Pencil checked
    again: Blender's image Undo drops those tiles instead of reading the freed image, reacquiring an uncached buffer,
    or encoding a mismatched buffer (image_undo.cc, ptile_is_live). Deterministic same-address ImBuf reuse is pinned
    by the C++ GTest ImageUndoLivenessTest.SameAddressRevisionMismatchDropsTile."""
    cases = ("removed", "reloaded", "reloaded_unacquired", "unacquired_same_revision", "resized", "resized_in_bounds")
    for change in cases:
        big = change in ("resized", "resized_in_bounds")
        image = canvas("Generic " + change, width=128, height=128) if big else canvas("Generic " + change)
        name = image.name
        # Paint a distinct pre-stroke colour (BLUE) while the replacement / reloaded / resized canvas is GREEN so a
        # stale tile written back on Undo cannot match texels_before.
        if change in ("reloaded", "reloaded_unacquired"):
            image.generated_color = GREEN
        fill_pixels(image, BLUE)
        push("Before generic " + change)
        rev_before = image.angelo_source_revision
        assert texels.begin(image, space="2D")
        coord = (90, 90) if change == "resized" else (2, 1)
        assert texels.paint(image, 0, [coord], RED) == 1   # Pending tile snapshots BLUE at coord.
        expect_unacquired = False
        if change == "removed":
            bpy.data.images.remove(image)
            image = canvas(name)   # Same name: an Undo decoding tiles by name would write into it.
            image.generated_color = GREEN
            texels_before = pixel_values(image).copy()
        elif change == "reloaded":
            image.reload()
            assert image.angelo_source_revision != rev_before
            texels_before = pixel_values(image).copy()
        elif change == "reloaded_unacquired":
            image.reload()   # Revision advances and cache is freed.
            assert image.angelo_source_revision != rev_before and not image.has_data
            expect_unacquired = True
            texels_before = np.broadcast_to(np.array(GREEN, dtype=np.float32), (7, 9, 4)).copy()
        elif change == "unacquired_same_revision":
            # Changing generated_color calls IMA_SIGNAL_FREE without advancing angelo_source_revision, so
            # ptile_is_live reaches its cached-only buffer lookup and must leave Image.has_data False across push.
            image.generated_color = GREEN
            assert image.angelo_source_revision == rev_before and not image.has_data
            expect_unacquired = True
            texels_before = np.broadcast_to(np.array(GREEN, dtype=np.float32), (7, 9, 4)).copy()
        else:
            # Shrink in place on the same ImBuf* and angelo_source_revision: "resized" has tile (1, 1) out-of-bounds
            # of 32x32, while "resized_in_bounds" has tile (0, 0) in-bounds so Release builds catch stale restoration.
            image.scale(32, 32)
            assert image.angelo_source_revision == rev_before
            fill_pixels(image, GREEN)
            texels_before = pixel_values(image).copy()
        assert np.allclose(texels_before, GREEN, atol=1 / 255)
        steps_before = visible_steps()
        as_person(push, "Generic after " + change)   # Claims the pending step: no Pencil call in between.
        has_data_after_push = bool(bpy.data.images[name].has_data) if name in bpy.data.images else None
        claimed = active_step()
        report["observed"]["generic_push_" + change] = {
            "active": list(claimed), "open": texels.is_open(),
            "has_data_after_push": has_data_after_push,
            "steps_before": steps_before[-3:], "steps_after": visible_steps()[-3:]}
        # Blender's generic push claims the initialized IMAGE step ("Pixel Pencil", as in interrupted_stroke),
        # drops its dead tiles without crashing or encoding them, and closes the Pencil stroke.
        check("generic_push_" + change + "_claims_and_closes_stale_step",
              claimed[1] == "Pixel Pencil" and claimed[2] == "IMAGE" and not texels.is_open())
        if expect_unacquired:
            check("generic_push_" + change + "_stays_unacquired_across_push", has_data_after_push is False)
        if change == "removed":
            as_person(push, "Following after removed")
            owns_followup = active_step()[1] == "Following after removed"
            undone = undo_operator(bpy.ops.ed.undo) == {"FINISHED"} and active_step()[1] == "Pixel Pencil"
            same = bpy.data.images.get(name)
            intact_at_claimed = same is not None and bool(np.array_equal(pixel_values(same), texels_before))
            # Un-apply the claimed step to baseline, then redo back to it: the replacement stays GREEN.
            undone = undone and undo_operator(bpy.ops.ed.undo) == {"FINISHED"}
            undone = undone and active_step()[1] == "Before generic removed"
            redone = undo_operator(bpy.ops.ed.redo) == {"FINISHED"} and active_step()[1] == "Pixel Pencil"
            same = bpy.data.images.get(name)
            intact_after_redo = same is not None and bool(np.array_equal(pixel_values(same), texels_before))
            report["observed"]["generic_push_" + change].update(
                owns_followup=owns_followup, undone=undone, redone=redone,
                intact_at_claimed=intact_at_claimed, intact_after_redo=intact_after_redo)
            check("generic_push_removed_undo_writes_no_stale_tile",
                  owns_followup and undone and redone and intact_at_claimed and intact_after_redo)
        else:
            # Undo the claimed step directly back to baseline: image Undo un-applies first while MemFile keeps
            # the reloaded/resized buffer. If ptile_is_live kept the stale tile, (2, 1) reverts from GREEN to BLUE.
            undone = undo_operator(bpy.ops.ed.undo) == {"FINISHED"} and active_step()[1] == "Before generic " + change
            same = bpy.data.images.get(name)
            intact = same is not None and bool(np.array_equal(pixel_values(same), texels_before))
            as_person(push, "Following after " + change)
            owns_followup = active_step()[1] == "Following after " + change
            report["observed"]["generic_push_" + change].update(
                undone=undone, intact=intact, owns_followup=owns_followup)
            check("generic_push_" + change + "_undo_writes_no_stale_tile",
                  undone and intact and owns_followup)


def file_replacement():
    old = canvas("Old document canvas")
    assert texels.begin(old, space="2D")
    assert texels.paint(old, 0, [(2, 1)], RED) == 1
    assert bpy.ops.wm.read_factory_settings(use_empty=True) == {"FINISHED"}
    writes_refused("after_file_load", old)
    texels.end(old)
    check("file_load_forgets_stroke", not texels.is_open())

    keep_undo()
    image = canvas("New document canvas")
    assert texels.begin(image, space="2D")
    check("fresh_stroke_after_file_load", texels.paint(image, 0, [(3, 2)], GREEN) == 1 and texels.is_open())
    texels.end(image)
    check("fresh_stroke_closed", not texels.is_open())


def image_sources():
    for source in ("MOVIE", "SEQUENCE"):
        image = canvas(source.capitalize())
        image.source = source
        history = active_step()
        check("reject_" + source.lower(),
              image.source == source
              and refuses(ValueError, texels.begin, image, message="file, generated, or tiled")
              and not texels.is_open() and active_step() == history)

    tiled = canvas("UDIM canvas", tiled=True)
    assert texels.begin(tiled, space="2D")
    check("accept_udim", texels.paint(tiled, 1001, [(1, 2)], BLUE) == 1
          and texels.read(tiled, 1001, 1, 2) == BLUE)
    texels.end(tiled)


class PyBuffer(ctypes.Structure):
    """CPython's public Py_buffer layout, for formats memoryview.cast cannot construct."""

    _fields_ = [
        ("buf", ctypes.c_void_p), ("obj", ctypes.c_void_p),
        ("len", ctypes.c_ssize_t), ("itemsize", ctypes.c_ssize_t),
        ("readonly", ctypes.c_int), ("ndim", ctypes.c_int), ("format", ctypes.c_char_p),
        ("shape", ctypes.POINTER(ctypes.c_ssize_t)), ("strides", ctypes.POINTER(ctypes.c_ssize_t)),
        ("suboffsets", ctypes.POINTER(ctypes.c_ssize_t)), ("internal", ctypes.c_void_p),
    ]


@contextmanager
def coordinate_buffer(format_code, data, offset=0):
    # Keep the payload and buffer description alive for the full life of the view.
    storage = ctypes.create_string_buffer(bytes(offset) + data)
    shape, stride = ctypes.c_ssize_t(len(data) // 4), ctypes.c_ssize_t(4)
    buffer = PyBuffer(ctypes.addressof(storage) + offset, None, len(data), 4, 1, 1,
                      format_code.encode("ascii"), ctypes.pointer(shape), ctypes.pointer(stride))
    from_buffer = ctypes.pythonapi.PyMemoryView_FromBuffer
    from_buffer.argtypes = [ctypes.POINTER(PyBuffer)]
    from_buffer.restype = ctypes.py_object
    with from_buffer(ctypes.byref(buffer)) as view:
        assert view.format == format_code
        yield view


def coordinate_inputs():
    image = canvas("Coordinate inputs")
    assert texels.begin(image, space="2D")
    try:
        check("accept_list_pairs", texels.paint(image, 0, [[1, 2]], RED) == 1
              and texels.read(image, 0, 1, 2) == RED)
        check("accept_tuple_pairs", texels.paint(image, 0, [(2, 2)], GREEN) == 1
              and texels.read(image, 0, 2, 2) == GREEN)
        native, foreign = ("<", ">") if sys.byteorder == "little" else (">", "<")
        for x, (label, format_code) in enumerate((("bare", "i"), ("at", "@i"), ("equal", "=i"),
                                                  ("explicit", native + "i")), start=3):
            with coordinate_buffer(format_code, struct.pack("=ii", x, 3), offset=(label == "equal")) as view:
                check("accept_" + label + "_int32", texels.paint(image, 0, view, BLUE) == 1
                      and texels.read(image, 0, x, 3) == BLUE)
        for label, format_code, data in (
            ("foreign_endian", foreign + "i", struct.pack(f"{foreign}ii", 2, 4)),
            ("empty_format", "", struct.pack("=ii", 2, 4)),
            ("unsigned", "I", struct.pack("=ii", 2, 4)),
            ("compound_format", "ii", struct.pack("=ii", 2, 4)),
            ("odd_coordinate_count", "i", struct.pack("=i", 2)),
        ):
            with coordinate_buffer(format_code, data) as view:
                check("reject_" + label, refuses(TypeError, texels.paint, image, 0, view, RED))
        check("accept_empty_native_buffer", texels.paint(image, 0, array("i"), RED) == 0)
        check("reject_wrong_pair_length", refuses(TypeError, texels.paint, image, 0, [[5, 6, 7]], RED))
        check("reject_coordinate_overflow", refuses(OverflowError, texels.paint, image, 0, [[1 << 42, 2]], RED))
    finally:
        texels.end(image)


def pixel_values(image):
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(height, width, 4)


def scanline_shapes():
    """A masked comb spans partial Undo tiles. A colour break cuts a tooth and a diagonal joins a tail."""
    width, height = 131, 67
    comb = {(x, 0) for x in range(width)} | {(x, y) for x in range(0, width, 4) for y in range(1, 62)}
    tail = {(129, 62), (130, 63), (129, 64), (130, 65), (130, 66)}
    separate = {(2, 64), (3, 64)}
    allowed = bytearray(width * height)
    for x, y in comb | tail | separate:
        allowed[y * width + x] = 1
    for diagonal in (False, True):
        image = canvas(f"Comb {diagonal}", width, height, float_buffer=diagonal)
        assert texels.begin(image, space="2D")
        try:
            assert texels.paint(image, 0, [(64, 30)], BLUE) == 1
            expected = comb - {(64, y) for y in range(30, 62)}
            if diagonal:
                expected |= tail
            expected_red = np.zeros((height, width), dtype=bool)
            for x, y in expected:
                expected_red[y, x] = True
            count = texels.fill(image, 0, 0, 0, RED, diagonal=diagonal, mask=allowed)
            check(f"scanline_{8 if diagonal else 4}_connected",
                  count == len(expected) and np.array_equal(pixel_values(image)[..., 0] > 0.5, expected_red))
        finally:
            texels.end(image)


def large_fill():
    size = 2048
    fill_limit = machine_limit(LARGE_FILL_MAX_SECONDS)
    image = canvas("Large uniform canvas", size, size)
    name = image.name
    before_pixels = pixel_values(image)
    push("Before uniform fill")
    before_steps = visible_steps()
    assert texels.begin(image, space="2D")
    started = perf_counter()
    count = texels.fill(image, 0, size - 1, size // 2, GREEN)
    fill_seconds = perf_counter() - started
    finished = perf_counter()
    texels.end(image)
    end_seconds = perf_counter() - finished
    total_seconds = fill_seconds + end_seconds
    report["observed"]["uniform_fill"] = {
        "size": [size, size], "texels_written": count,
        "fill_ms": fill_seconds * 1000, "end_ms": end_seconds * 1000,
        "total_ms": total_seconds * 1000, "fill_limit_ms": fill_limit * 1000,
        "margin_factor": (fill_limit / total_seconds) if total_seconds > 0 else None,
        "process_peak_rss_bytes": peak_rss(),
    }
    check("large_fill_within_time_budget", total_seconds <= fill_limit)
    check("large_fill_uniform", count == size * size and np.all(pixel_values(image) == GREEN))
    after_steps = visible_steps()
    check("large_fill_one_visible_step",
          len(after_steps) == len(before_steps) + 1 and after_steps[:-1] == before_steps
          and active_step()[1] == "Pixel Pencil")
    check("large_fill_exact_after_one_undo", undo_operator(bpy.ops.ed.undo) == {"FINISHED"}
          and active_step()[1] == "Before uniform fill"
          and np.array_equal(pixel_values(bpy.data.images[name]), before_pixels))


try:
    keep_undo()
    interrupted_stroke()
    interruption_during_argument_conversion()
    changed_canvas()
    generic_push_claims_stale_step()
    file_replacement()
    image_sources()
    coordinate_inputs()
    scanline_shapes()
    large_fill()
    report["success"] = bool(report["checks"]) and all(report["checks"].values())
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("PIXEL_ART_NATIVE failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
