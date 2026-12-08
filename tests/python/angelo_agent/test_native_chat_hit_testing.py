# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geometry invariants for every scissored transcript/popover action."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent.chat_hit_testing import clip_rect, clipped_hits, contains, release_active


def _clips_the_drawn_hits(module):
    """Whether the transcript's hits are clipped to what shows before the shown-approvals sweep, read by structure:
    ``state["hits"] = chat_guard.shown_approvals(controller, clipped_hits(H, shown))`` where ``H`` is ``state["hits"]``
    or a name bound to it by the statement just before (``transcript = state["hits"]``: Tab still reaches the
    transcript's controls out of view)."""
    for node in ast.walk(module):
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            continue
        for before, stmt in zip([None] + body[:-1], body):
            if not (isinstance(stmt, ast.Assign) and [ast.unparse(t) for t in stmt.targets] == ["state['hits']"]
                    and isinstance(stmt.value, ast.Call)
                    and ast.unparse(stmt.value.func) == "chat_guard.shown_approvals"):
                continue
            inner = [a for a in stmt.value.args if isinstance(a, ast.Call) and ast.unparse(a.func) == "clipped_hits"]
            if not inner or [ast.unparse(a) for a in inner[0].args][1:] != ["shown"]:
                continue
            hits = inner[0].args[0]
            if ast.unparse(hits) == "state['hits']":
                return True
            if (isinstance(hits, ast.Name) and isinstance(before, ast.Assign)
                    and [ast.unparse(t) for t in before.targets] == [hits.id]
                    and ast.unparse(before.value) == "state['hits']"):
                return True
    return False


class ChatHitTestingTests(unittest.TestCase):
    def test_hidden_and_zero_area_hits_are_not_registered(self):
        viewport = (0, 140, 593, 760)
        actions = ('accept_native_preview', 'discard_native_preview', 'expand', 'stop_native_job',
            'approve', 'decline', 'review', 'restore', 'copy', 'url')
        hits = [((210, 72, 172, 28), action, 'exact') for action in actions]
        self.assertEqual(clipped_hits(hits, viewport), [])
        for rect in ((0, 140, 0, 28), (0, 140, 20, 0), (0, 112, 20, 28)):
            self.assertIsNone(clip_rect(rect, viewport))

    def test_partial_controls_only_activate_their_visible_pixels(self):
        viewport = (0, 140, 593, 760)
        hits = clipped_hits([((-5, 132, 100, 28), 'approve', 'call')], viewport)
        self.assertEqual(hits, [((0, 140, 95, 20), 'approve', 'call')])
        rect = hits[0][0]
        self.assertFalse(contains(rect, 50, 139))
        self.assertTrue(contains(rect, 50, 140))
        self.assertFalse(contains(rect, 95, 150))
        self.assertFalse(contains(rect, 50, 160))

    def test_all_four_edges_and_composer_resize_change_the_effective_hit_area(self):
        self.assertEqual(clip_rect((-10, -10, 120, 120), (0, 0, 100, 100)), (0, 0, 100, 100))
        hits = [((12, 130, 120, 35), 'restore', 'point'), ((12, 870, 120, 35), 'url', 'https://example.invalid')]
        self.assertEqual(clipped_hits(hits, (0, 160, 100, 720)),
            [((12, 160, 88, 5), 'restore', 'point'), ((12, 870, 88, 10), 'url', 'https://example.invalid')])
        self.assertEqual(clipped_hits(hits, (0, 200, 100, 0)), [])

    def test_release_revalidates_exact_control_identity_and_current_geometry(self):
        pressed = ((20, 150, 80, 28), 'discard_native_preview', ('chat', 'stage'))
        self.assertTrue(release_active(pressed, [pressed], 40, 160))
        self.assertFalse(release_active(pressed, [], 40, 160))
        self.assertFalse(release_active(pressed, [(pressed[0], pressed[1], ('chat', 'other-stage'))], 40, 160))
        self.assertFalse(release_active(pressed, [((20, 170, 80, 8), pressed[1], pressed[2])], 40, 160))
        self.assertFalse(release_active(pressed, [pressed], 40, 178))
        # 2.0.1: a granting control re-laid out between press and release (rows streaming in) takes the release where
        # it is now, when the pointer stayed on it (approval_arming.Arming.stayed); dragged off, it cancels.
        moved = [((20, 154, 80, 28), pressed[1], pressed[2])]
        self.assertTrue(release_active(pressed, moved, 40, 180, stayed=True))
        self.assertFalse(release_active(pressed, moved, 40, 150, stayed=True))
        self.assertFalse(release_active(pressed, moved, 40, 160, stayed=False), "dragged off, then laid out under it")
        self.assertFalse(release_active(pressed, moved, 40, 180), "any other control: both rectangles, as before")

    def test_a_one_pixel_clip_keeps_its_hits(self):
        """At 4x a band from y 40 to 40.25 is one device pixel (160..161). Read back without rounding again, the hit
        across it stays; rounded again in layout units (the old read-back) it became empty and the visible strip took
        no click (2.2.0 empty-clip review r1). Both reading directions."""
        from angelo_agent import canvas_rtl
        from angelo_agent.chat_hit_testing import clip_rect
        hit = (10, 39, 100, 2)
        from unittest import mock
        for width in (None, 400):   # The mirror axis a right-to-left draw sets (canvas_rtl.begin).
            with self.subTest(mirrored=width is not None), mock.patch.object(canvas_rtl, "_width", width):
                device = canvas_rtl.scissor(0, 40, 300, 0.25, scale=4)
                self.assertEqual(device[3], 1)
                read_back = canvas_rtl.drawn(tuple(value / 4 for value in device))
                self.assertIsNotNone(clip_rect(hit, read_back))
                rounded_again = canvas_rtl.scissor(*(value / 4 for value in device))
                self.assertIsNone(clip_rect(hit, rounded_again))   # Negative control: the old read-back.

    def test_native_source_clips_transcript_popup_and_hover_before_input(self):
        root = Path(__file__).resolve().parents[3] / 'scripts/addons_core/angelo_agent'
        source = (root / 'chat_view.py').read_text()
        # The transcript and the popover keep a hit only where their clip shows it: the clip as drawn, in whole
        # device pixels, read back in layout coordinates (scaled back, then mirrored in Arabic) without rounding
        # again (test_a_one_pixel_clip_keeps_its_hits).
        self.assertTrue(_clips_the_drawn_hits(ast.parse(source)),   # Then the shown-approvals sweep.
                        'state["hits"] = chat_guard.shown_approvals(controller, clipped_hits(<the drawn hits>, shown))')
        self.assertIn('clip_rect(rect, shown)', source)
        self.assertIn('shown = canvas_rtl.drawn(tuple(value / _scale for value in band.rect))', source)
        # The popover's clip moved into chat_picker_draw (the picker's draw): the same read-back, the same keep rule.
        picker = (root / 'chat_picker_draw.py').read_text()
        self.assertIn('shown = canvas_rtl.drawn(tuple(value / view._scale for value in clipping.rect))', picker)
        self.assertIn('visible = clip_rect(rect, shown)', picker)
        module = ast.parse(source)
        modal = next(node for node in ast.walk(module) if isinstance(node, ast.FunctionDef) and node.name == 'modal')
        text = ast.unparse(modal)
        self.assertLess(text.index("state.get('composer'"), text.index("for rect, action, value in hits"))
        self.assertIn('release_active((rect, action, value)', text)
        self.assertIn("state.get('hit_region') == (region.width, region.height)", text)


if __name__ == '__main__':
    unittest.main()
