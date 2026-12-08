# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A render stopped before its passes were filled writes no EXR instead of crashing. No Blender.

A render job stopped through its job (the status bar's cancel, ``_angelo_jobs.stop``, its time budget) ends without
``G.is_break``, so ``RE_RenderFrame`` still writes the still. Cycles stopped during its sync leaves render passes
with no buffer, and ``BKE_image_render_write_exr`` read through the null buffer (SIGSEGV, fault 0x48): a bake check
picture stopped mid-render crashed both bake_maps_job variants of the b6edc4dae33 recheck 4. Upstream 5.3.1 has the
same line. The pass loop now skips a pass without a buffer, as the compositing result above it already does; with
no channel left ``IMB_exr_write_end`` refuses to write, so the stopped picture has no file (the check reads it as
stopped) while a stopped look that has samples still writes them (``view_render_runner`` relies on it)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class StoppedRenderWriteTests(unittest.TestCase):
    def body(self, path, start):
        source = (ROOT / path).read_text(encoding="utf-8")
        body = source[source.index(start):]
        return body[:body.index("\n}\n")]

    def test_every_pass_is_read_only_through_a_buffer_it_has(self):
        body = self.body("source/blender/blenkernel/intern/image_save.cc", "bool BKE_image_render_write_exr(")
        loop = body[body.index("for (RenderPass &render_pass : rl.passes)"):]
        guard = loop.index("if (!render_pass.ibuf || !render_pass.ibuf->float_data()) {")
        self.assertLess(guard, loop.index("render_pass.ibuf->float_data();"))
        self.assertIn("continue;", loop[guard:guard + 120])

    def test_an_exr_with_no_channel_is_refused_not_written(self):
        body = self.body("source/blender/imbuf/intern/openexr/openexr_api.cpp", "bool IMB_exr_write_end(")
        empty = body.index("if (handle->channels.is_empty()) {")
        self.assertIn("return false;", body[empty:empty + 200])
        self.assertLess(empty, body.index("Header header("))


if __name__ == "__main__":
    unittest.main()
