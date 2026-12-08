# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each brace field of Blender's own right-to-left catalogues fills with the argument its translator put there.

Angelo offers Blender's languages, Urdu among them. Blender's visual-order catalogues (ar, fa, he, ur) are laid out by
fribidi and filled left to right by ``str.format``/fmt, so two automatic fields could swap: 18 Urdu entries did
("copied attributes from {} to {}" named the destination as the source), and 18 more had fields broken by the
reordering ("{!r}" stored as "{r!}": formatting raised). The swapped ones number their fields in the stored line, a
single reversed field is restored, broken ones whose fields keep identifiable roles are restored numbered, and five
whose fields and wording interleave past recovery are cleared (Blender shows the English); msgids are untouched.
``rtl_catalogue_braces`` reads the placement; where the Urdu word order differs from the English, each field's argument
comes from its role at the caller (``ROLE_ORDERS``).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest

import rtl_catalogue_braces as braces
from host_test_policy import environment_skip
from i18n import po

ROOT = braces.ROOT
UNDETERMINED = {   # Reviewed: no read-back of the stored line reproduces it under Blender's layout; left as shipped.
    ("ur", 'Cannot find class {:s} in {:s}'),
    ("ur", 'Drop {} on slot {} (active slot) of {}'),
}
# Each argument's stored position where the translation's word order differs from the English, read from the
# caller's argument roles and the Urdu labels beside each field (review r1): the reading order alone can't say.
ROLE_ORDERS = {
    # interface_dropboxes.cc: material, slot number, replaced material, object. "{0} to {3}'s slot {1} ({2}'s place)".
    ("ur", 'Drop {} on slot {} (replacing {}) of {}'): [2, 1, 3, 0],
    # The same caller: material, slot number, object. "{2}'s slot {1}: drop {0}" in reading order.
    ("ur", 'Drop {} on slot {} of {}'): [0, 1, 2],
    # object_relations.cc: material, object, slot number, replaced material. "(slot {2}, {3}'s place)".
    ("ur", 'Drop {} on {} (slot {}, replacing {})'): [3, 2, 1, 0],
    # object_relations.cc: node group, object. "on object {1}, with node group {0}".
    ("ur", 'Add modifier with node group "{}" on object "{}"'): [0, 1],
    # node_geo_store_named_attribute.cc: attribute, domain, type; beside the attribute, domain and type labels.
    ("ur", 'Failed to write to attribute "{}" with domain "{}" and type "{}"'): [2, 1, 0],
    # node_geo_bake.cc: status, size on disk; the size beside "on disk".
    ("ur", '{} ({} on disk)'): [1, 0],
    # interface_region_tooltip.cc: library name on the label's line, its path on the next.
    ("ur", 'Source library: {}\n{}'): [0, 1],
    # userpref.py: the light's name, the folder it went into.
    ("ur", 'StudioLight Installed {!r} into {!r}'): [1, 0],
    # The tool, the space.
    ("ur", 'Tool {!r} not found for space {!r}'): [1, 0],
    # properties_grease_pencil_common.py: the frame number beside "Frame", the lock state in parentheses.
    ("ur", 'Frame: {:d} ({:s})'): [1, 0],
}
# Cleared (Blender shows the English): their wording and fields interleave past recovery, so no numbering gives each
# value the place its words describe (review r1, r2).
CLEARED = {
    ("ur", 'Modules Installed ({:s}) from {!r} into {!r}'),
    ("ur", 'Template Installed ({:s}) from {!r} into {!r}'),
    ("ur", "Object {!r} already has {!r} F-Curve(s). Remove these before trying again"),
    ("ur", 'Original frame range: {:d}-{:d} ({:d})'),
    ("ur", 'Copied {:s} parameters to {:d} bones'),
}
# Every Urdu entry this work rewrote: a run of Blender's cleanup_po (which compares literal token spellings) would
# clear the numbered ones, and the checks above skip empty translations, so each must stay translated.
AUDITED = [   # (context, msgid): each must ship in its own gettext context.
    ('', 'Add-on path {!r} could not be found'),
    ('', "Bone {:s} has a broken reference to {:s} collection '{:s}'"),
    ('', 'Cannot do anything in mode {!r}'),
    ('', 'Collection {:s} has the same uid {:d} as {:s}'),
    ('', "Could not add a new UV map to object '{:s}' (Mesh '{:s}')"),
    ('', 'Drop {} on slot {} (replacing {}) of {}'),
    ('', 'Drop {} on {} (slot {})'),
    ('', 'Drop {} on {} (slot {}, replacing {})'),
    ('', 'Expected a zip-file {!r}'),
    ('', 'Failed to write to attribute "{}" with domain "{}" and type "{}"'),
    ('', 'File already installed to {!r}'),
    ('', 'File {!r} not found'),
    ('', 'Ignored {} (not of the same type as {})'),
    ('', 'Image path {!r} not found, image may be packed or unsaved'),
    ('', 'Move catalog {} into {}'),
    ('', 'Move {} above {}'),
    ('', 'Move {} below {}'),
    ('', 'Move {} {} above {}'),
    ('', 'Move {} {} below {}'),
    ('', 'No animation data to convert on object: {!r}'),
    ('', 'Object {!r} already has a particle system'),
    ('', "Object: {:s}, Mesh: '{:s}' has no UVs"),
    ('', "Object: {:s}, Mesh: '{:s}' has {:d} loops (for {:d} faces), expected {:d}"),
    ('', 'Path: {!r}'),
    ('', 'Remove Add-on: {!r}?'),
    ('', 'Source file is in the add-on search path: {!r}'),
    ('', 'Source library: {}\n{}'),
    ('', 'StudioLight Installed {!r} into {!r}'),
    ('', 'Successfully copied attributes from {} to {}'),
    ('', 'Tool {!r} not found for space {!r}'),
    ('', 'Unable to remove preset: {!r}'),
    ('', 'Unknown file type: {!r}'),
    ('', 'Unpack - Files: {}, Bakes: {}'),
    ('', '{} ({} on disk)'),
    ('', 'Frame: {:d} ({:s})'),
]


def entries():
    for code in braces.CODES:
        for entry in po.read(str(ROOT / "locale/po" / ("%s.po" % code)))[1]:
            if not entry.obsolete and entry.str and braces.format_tokens.brace_order(entry.id):
                yield code, entry


class FieldTests(unittest.TestCase):
    def test_every_translation_formats_its_msgids_fields(self):
        wrong = ["%s %r: %s" % (code, entry.id[:50], problem) for code, entry in entries()
                 if (problem := braces.fields_problem(entry.id, entry.str))]
        self.assertEqual([], wrong)

    def test_a_broken_or_doubled_field_is_found(self):   # Held out: shapes from no shipped entry.
        self.assertIn("parse", braces.fields_problem("Tool {!r} in {!r}", "{r!} x {r!}"))   # "{r!}" is no field.
        self.assertIn("differ", braces.fields_problem("{:d} of {}", "{} of {}"))
        self.assertIn("once", braces.fields_problem("{} to {}", "{0} to {0}"))
        self.assertIsNone(braces.fields_problem("{} to {:d}", "{1:d} to {0}"))
        self.assertIn("differ", braces.fields_problem("{:s} {:d}", "{1:s} {0:d}"))   # Specs follow the argument.
        self.assertIn("parse", braces.fields_problem("{} to {}", "{1} to {0} }"))     # A stray brace.

    def test_role_ordered_entries_store_each_argument_where_its_role_reads(self):   # Runs without FriBidi.
        # Each in the default gettext context (review r4): an entry of the same msgid in another context ("Operator")
        # is a different string with its own translation.
        stored = {(code, entry.key): entry.str for code, entry in entries()}
        for (code, msgid), order in ROLE_ORDERS.items():
            key = (code, ("", msgid))
            with self.subTest(entry=msgid[:50]):
                self.assertIn(key, stored, "translated")
                self.assertEqual(order, braces.format_tokens.brace_order(stored[key]))

    def test_every_audited_entry_stays_translated_and_ships(self):
        """A rewritten entry is translated and not fuzzy (Blender's compiler drops a fuzzy one)."""
        shipped = {(entry.ctxt, entry.id) for code, entry in entries() if code == "ur" and "fuzzy" not in entry.flags}
        self.assertEqual([], [key for key in AUDITED if key not in shipped])

    def test_every_audited_entry_balances_its_parentheses(self):
        """Where the msgid opens and closes as many parentheses, so does the stored translation (the on-disk bake
        status had two opening ones; review r4)."""
        stored = {entry.key: entry.str for code, entry in entries() if code == "ur"}
        unbalanced = [key[1] for key in AUDITED if key in stored and key[1].count("(") == key[1].count(")")
                      and stored[key].count("(") != stored[key].count(")")]
        self.assertEqual([], unbalanced)

    def test_cleared_entries_stay_cleared(self):
        stored = {(code, entry.id) for code, entry in entries()}
        self.assertEqual(set(), CLEARED & stored)

    def test_the_source_library_tooltip_keeps_its_two_lines(self):
        """Label and library name on the first line, the path on the second (its old translation put both fields on
        the second line, which the role order alone cannot see)."""
        stored = next(entry.str for code, entry in entries()
                      if code == "ur" and entry.key == ("", 'Source library: {}\n{}'))   # Default context: review r4.
        first, second = stored.split("\n")
        self.assertIn("{}", first)
        self.assertIn("ﯼﺮﯾﺮﺒﺋﻻ", first)   # The "library" label, as stored.
        self.assertEqual("{}", second.strip("\u202a\u202b\u202c\u200e\u200f "))


@unittest.skipUnless(braces.FRIBIDI, environment_skip("the fribidi library (Blender's RTL layout) is not installed"))
class PlacementTests(unittest.TestCase):
    def test_every_field_reads_the_argument_placed_there(self):
        swapped, undetermined = [], set()
        for code, entry in entries():
            # The exemptions name default-context entries (review r5): an entry of the same msgid in another
            # context ("Operator") is its own translation, checked here like any other.
            default = entry.ctxt == ""
            if not braces.automatic(entry.id) or default and (code, entry.id) in ROLE_ORDERS:
                continue   # Role-ordered entries are pinned by their callers' roles, not the reading order.
            tags = braces.placement(entry.str)
            if tags is None:
                undetermined.add((code, entry.id) if default else (code, entry.ctxt, entry.id))
            elif braces.format_tokens.brace_order(entry.str) != tags:
                swapped.append("%s %r reads %s, placed %s" % (code, entry.id[:50], braces.format_tokens.brace_order(
                    entry.str), tags))
        self.assertEqual([], swapped)
        self.assertEqual(set(), undetermined - UNDETERMINED, "reviewed ones only")
        self.assertEqual(set(), UNDETERMINED - undetermined, "a reviewed entry that reads now: drop it from the list")

    def test_a_swap_is_seen(self):   # Held out: a sentence written for this test, through Blender's own layout.
        source = "{} سے {} میں منتقل کیا گیا"   # "Moved from {} to {}" in reading order.
        laid = braces._log2vis(source)
        self.assertEqual([1, 0], braces.placement(laid))   # Stored last-first: "{}" fills the destination first.


if __name__ == "__main__":
    unittest.main()
