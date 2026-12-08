# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Definition pins that read the same on every Python version (source_pins), unlike ast.dump's.

The golden digest below was computed once; it must match on every interpreter that runs the host suites, which is
the version independence itself (ast.dump-based pins failed on Python 3.11 for unchanged code).
"""
import suite_isolation  # noqa: F401

import unittest

import source_pins

FIXTURE = '''\
import os


@decorated
def pinned(path, *, mode=0o600):   # A trailing comment.
    """Opens ``path`` privately."""
    # A whole-line comment.

    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, mode)
    return f"{descriptor}: {path!r}"   # f-strings tokenize differently on 3.12+; text does not.
'''
GOLDEN = 'a9d7ba8e4c0cc08bec8f7a9ee8e490fc9dc5c076170dbd4256c078df54a01c0b'


class SourcePinTests(unittest.TestCase):
    def pin(self, source):
        return source_pins.digest(source, source_pins.find(source, 'pinned'))

    def test_the_golden_digest_holds_on_this_python(self):
        self.assertEqual(self.pin(FIXTURE), GOLDEN)

    def test_comments_and_blank_lines_never_repin(self):
        changed = FIXTURE.replace('# A trailing comment.', '# Reworded.').replace('    # A whole-line comment.\n', '')
        self.assertEqual(self.pin(changed + '\n\n'), self.pin(FIXTURE))

    def test_code_names_strings_docstrings_and_decorators_repin(self):
        for old, new in (('0o600', '0o644'), ('descriptor', 'handle'), ('"{descriptor}: {path!r}"', '"{descriptor}"'),
                         ('Opens', 'Makes'), ('@decorated', '@other')):
            with self.subTest(old=old):
                self.assertNotEqual(self.pin(FIXTURE.replace(old, new)), self.pin(FIXTURE))

    def test_a_missing_definition_is_none(self):
        self.assertIsNone(source_pins.find(FIXTURE, 'absent'))
        self.assertIsNone(source_pins.find(FIXTURE, 'pinned.inner'))


if __name__ == '__main__':
    unittest.main()
