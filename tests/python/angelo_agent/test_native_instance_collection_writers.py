# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every C/C++ write of ``Object::instance_collection`` tells the collection cycle check (BKE_collection_instancing_changed).

The check that refuses an instancing cycle (collection.cc, ``BKE_collection_shows``) walks each collection's cached list
of the collections it shows directly (``CollectionRuntime::shown``), so adding an instancer costs per instancer
reached, not per object (5,000 instancers of a kit reaching ~8,000 objects: 0.2 s without the cache). A collection's
own object or child change resets its list; a change of an object's instance collection cannot be seen from the
collection, so every write of the pointer resets the lists of the collections holding the object
(BKE_collection_object_instancing_changed) or bumps the process's instancing generation
(BKE_collection_instancing_changed). A write that does neither would leave a stale list: a missed cycle (the process
stopped evaluating it) or a false refusal. This scan finds every write in ``source/blender`` (C, C++, Objective-C++,
headers) and requires one of them within the next three lines, or, for a write marked "bumped after the loop" (a
batch whose later iterations read no list the write makes stale: Make Instances Real only clears), a generation bump
later in the same function; the generic rewrites (every remap and relink, the
foreach-ID walk included, in ``libblock_remap_data``; ID swaps; file read and undo through the parent-relations
rebuild) bump once each, pinned below.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "source/blender"
WRITE = re.compile(r"(->|\.)instance_collection\s*=(?!=)")
BUMPS = ("BKE_collection_instancing_changed()", "BKE_collection_object_instancing_changed(")
BUMP = BUMPS[0]
DEFERRED = "bumped after the loop"
SUFFIXES = ("*.c", "*.cc", "*.cpp", "*.mm", "*.h", "*.hh")


def writes():
    """``[(path, line number, line)]`` of every write of ``instance_collection`` outside tests (outside comments)."""
    found = []
    for path in sorted(path for suffix in SUFFIXES for path in SOURCE.rglob(suffix)):
        if path.name.endswith("_test.cc"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        for number, line in enumerate(code_lines(text), 1):
            if WRITE.search(line):
                found.append((path, number, lines))
    return found


def bumped(number, lines):
    """Whether the write on line ``number`` (1-based) of ``lines`` is followed by a bump: within three lines, or, marked
    deferred, later in the same function (to its closing brace at column 0). Comments never count, a block comment
    over several lines included."""
    code = code_lines("\n".join(lines))
    if any(bump in later for later in code[number - 1:number + 4] for bump in BUMPS):
        return True
    if DEFERRED not in lines[number - 1]:   # The mark is a comment: read on the line as written.
        return False
    rest = lines[number:]
    end = next((index for index, line in enumerate(rest) if line.startswith("}")), len(rest))
    return any(BUMP in line for line in code[number:number + end])


# Comments and literals in source order: whichever starts first wins, so ``/*`` inside a line comment or a string
# opens no block comment, and ``//`` inside a string or a block comment ends no line.
TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?(?:\*/|\Z)|//[^\n]*', re.DOTALL)


def code_lines(text):
    """``text``'s lines without their comments, line numbers kept: a block comment (over several lines too) is
    blanked to its line breaks, a line comment to the line's end, a string or character literal to its empty
    quotes. A bump named in a comment or a string is no bump (review r12)."""
    def blank(match):
        token = match.group(0)
        return "\n" * token.count("\n") if token.startswith("/") else token[0] * 2
    return TOKENS.sub(blank, text).split("\n")


class InstanceCollectionWriters(unittest.TestCase):
    def test_every_write_bumps_the_instancing_generation(self):
        missing = ["%s:%d" % (path.relative_to(ROOT), number) for path, number, lines in writes()
                   if not bumped(number, lines)]
        self.assertEqual(missing, [], "call one of %s right after writing Object::instance_collection" % (BUMPS,))

    def test_a_deferred_bump_must_follow_in_the_same_function(self):   # Held out: shapes no source file has.
        write = "    ob->instance_collection = nullptr; /* Angelo: %s. */" % DEFERRED
        body = ["static void f()", "{", "  for (;;) {", write, "    a();", "    b();", "    c();", "  }"]
        self.assertTrue(bumped(4, body + ["  %s;" % BUMP, "}"]))
        self.assertFalse(bumped(4, body + ["}", "static void g()", "{", "  %s;" % BUMP, "}"]))   # g's, not f's.
        self.assertFalse(bumped(4, [line.replace(DEFERRED, "cleared") for line in body] + ["  %s;" % BUMP, "}"]))
        self.assertFalse(bumped(4, body + ["  // %s;" % BUMP, "}"]))   # Review r8 NIT 4: a comment is no bump.
        self.assertFalse(bumped(4, body + ["  /* %s; */" % BUMP, "}"]))
        # Review r10 NIT: a call-shaped line inside a block comment over several lines is no bump either.
        self.assertFalse(bumped(4, body + ["  /*", "  %s;" % BUMP, "  */", "}"]))
        self.assertFalse(bumped(4, ["static void f()", "{", "  for (;;) {",
                                    "    ob->instance_collection = nullptr; /* Not bumped:",
                                    "      %s; */" % BUMP, "  }", "}"]))
        # Review r11 NIT: ``/*`` inside a line comment opens no block comment, so a later write is still seen.
        later = ["static void f()", "{", "  a(); // see /* here", "  ob->instance_collection = nullptr;", "  b(); */",
                 "}"]
        self.assertTrue(WRITE.search(code_lines("\n".join(later))[3]))
        self.assertEqual(code_lines('  s = "/* not a comment */"; // gone')[0], '  s = ""; ')
        self.assertFalse(bumped(4, body + ['  log("%s");' % BUMP, "}"]))   # Review r12 NIT: a string is no bump.

    def test_the_scan_sees_the_writers(self):   # Never vacuous: the RNA setter and the operators are among them.
        found = {path.name for path, _number, _lines in writes()}
        self.assertTrue({"rna_object.cc", "object_add.cc", "object_relations.cc", "collection.cc"} <= found, found)

    @staticmethod
    def body(path, signature):
        """The text of the function starting at ``signature`` in ``path``, to its closing brace at column 0."""
        text = (SOURCE / path).read_text(encoding="utf-8")
        start = text.index(signature)
        return text[start:text.index("\n}\n", start)]

    def test_generic_rewrites_bump(self):
        """Every remap and relink (the foreach-ID walk) runs libblock_remap_data; ID swaps run id_swap; file read and
        undo rebuild parent relations."""
        for path, signature in (("blenkernel/intern/lib_remap.cc", "static void libblock_remap_data("),
                                ("blenkernel/intern/lib_id.cc", "static void id_swap("),
                                ("blenkernel/intern/collection.cc",
                                 "void BKE_main_collections_parent_relations_rebuild(")):
            self.assertIn(BUMP, self.body(path, signature), signature)


if __name__ == "__main__":
    unittest.main()
