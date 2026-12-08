# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An independent assertion for marked words, shared by the host and window menu checks."""

import suite_isolation  # noqa: F401

import unittest
from collections import deque


def marked_words_whole(lines, title, measure, width):
    """Read the visible rows against the catalogue's explicit boundaries, in reading order."""
    def words(value):
        return value.replace("\u200b", " ").split()

    remaining = deque(words(title))
    for line in lines:
        shown = words(line)
        if not shown:
            if not remaining or measure("…") <= width or measure(remaining.popleft()) <= width:
                return False
        for index, token in enumerate(shown):
            if not remaining:
                return False
            word = remaining.popleft()
            if token == word:
                continue
            if (not token.endswith("…") or index != len(shown) - 1
                    or not word.startswith(token[:-1]) or measure(word) <= width):
                return False
    return not remaining


class MarkedWordsTests(unittest.TestCase):
    def test_an_explicit_word_keeps_its_place_and_is_shortened_only_when_too_wide(self):
        title = "海辺\u200b映像編集"
        self.assertTrue(marked_words_whole(["海辺", "映像…"], title, len, 3))
        self.assertFalse(marked_words_whole(["海", "辺", "映像…"], title, len, 3))
        self.assertFalse(marked_words_whole(["海…", "映像…"], title, len, 3))
        self.assertFalse(marked_words_whole(["映像…", "海辺"], title, len, 3))
        self.assertFalse(marked_words_whole(["海辺"], title, len, 3))

    def test_marked_thai_words_may_share_a_full_row(self):
        title = "กก\u200bขข\u200bงง"
        self.assertTrue(marked_words_whole(["กก\u200bขข", "งง"], title, len, 5))
        self.assertFalse(marked_words_whole(["กก\u200bข", "ข\u200bงง"], title, len, 5))
