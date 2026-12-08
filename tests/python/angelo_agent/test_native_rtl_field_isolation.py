# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A filled-in value is laid out as one unit in a right-to-left sentence (``rtl_text.isolate``).

Blender draws text left to right, so Angelo puts Arabic in visual order itself (``rtl_text``). A value filled into
an Arabic template (a network share, a folder or file path, a model name) used to be laid out letter by letter with
the sentence around it, so its neutral characters at either end ("\\\\" of a share, "/" of a path, the ")" of a
name, a trailing ".") were resolved by the Arabic and jumped to the other end of the value. Each value is now one
unit whose neutrals take its own first strong direction. Checked over every Arabic catalogue template, not one card,
with values of every shape; values with no letter, and text with no value, are laid out exactly as before.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from i18n import po  # noqa: E402
from angelo_agent import (  # noqa: E402
    canvas_rtl, hidden_text, rtl_isolate, rtl_text, share_refusal_notice, text_layout, ui_text,
)

CATALOGUE_BY_CONTEXT = {(entry.ctxt or None, entry.id): entry.str
                        for entry in po.read(str(ROOT / "locale/angelo/po/ar.po"))[1]
                        if entry.str and not entry.obsolete}
CATALOGUE = {message: value for (context, message), value in CATALOGUE_BY_CONTEXT.items() if context is None}
FIELD = re.compile(r"\{([A-Za-z_][A-Za-z_0-9]*)([:!][^}]*)?\}")
MARKS = set("\u2066\u2067\u2068\u2069")

# Left-to-right values whose first or last characters are neutral (bidi class not L).
LATIN_VALUES = (
    "\\\\fileserver\\projects",       # A UNC share: leading backslashes.
    "/Users/a/b.blend",               # A POSIX path: leading slash.
    "C:\\x\\y",                       # A Windows path: ends with a letter, colon and backslashes inside.
    "(beta)",                         # A name in parentheses: neutral at both ends.
    "Final render v2...",             # Ends with neutrals.
    "[draft] scene_01.blend",         # Starts with a bracket, ends with a letter after digits.
    "\"quoted\"",                     # Quotes at both ends.
)
ARABIC_VALUE = "مجلد المشهد (2)"       # Starts with an Arabic letter, ends with a number in parentheses.
DIGITS = "2048"
NO_LETTER = "--- / ..."


def fill(template, **fields):
    """``iface_``'s Arabic fill of the catalogue's visual ``template``."""
    return ui_text._fill_visual(CATALOGUE[template], fields)


def before(template, **fields):
    """How the fill was laid out before values were isolated: the logical sentence put in visual order as a whole."""
    return rtl_text.to_visual(rtl_text.to_logical(CATALOGUE[template]).format(**fields))


def signed(template, **fields):
    """The filled text of each field of ``template`` with a sign or unit written onto it ("~12", "45°"), or [] when it
    has none: such a field is drawn as one unit (2.2.0 review MUST 1), the one place the fill differs from ``before``."""
    logical = rtl_text.to_logical(CATALOGUE[template])
    return [logical[start:end].format(**fields) for start, end in rtl_text.bound_fields(logical)]


def single_field_templates():
    """Every Arabic catalogue template with exactly one plain named field (no format spec): many unrelated cards."""
    found = []
    for message in sorted(CATALOGUE):
        fields = FIELD.findall(message)
        if len(fields) == 1 and not fields[0][1] and FIELD.findall(rtl_text.to_logical(CATALOGUE[message])) == fields:
            found.append((message, fields[0][0]))
    return found


class FilledValueTests(unittest.TestCase):
    def test_the_refused_share_card_shows_the_share_whole(self):
        share = "\\\\angelo-share-proof.invalid\\castle"
        message = ui_text.notice(share_refusal_notice.ONE, share=share)
        with patch.dict(ui_text._pgettext, {"iface": lambda text, context=None: CATALOGUE.get(text, text)}):
            shown = ui_text.display_notice(message)
        self.assertIn("«" + share + "»", shown)
        self.assertFalse(MARKS & set(shown))

    def test_every_template_shows_each_latin_value_whole(self):
        templates = single_field_templates()
        self.assertGreater(len(templates), 100)   # The class, across the catalogue, not one card.
        broken = []
        for message, name in templates:
            for value in LATIN_VALUES:
                shown = fill(message, **{name: value})
                if value not in shown or MARKS & set(shown):
                    broken.append((message, value, shown))
        self.assertEqual(broken[:3], [])

    def test_an_arabic_value_is_one_right_to_left_unit(self):
        for message, name in single_field_templates()[:200]:
            shown = fill(message, **{name: ARABIC_VALUE})
            self.assertIn(rtl_text.to_visual(ARABIC_VALUE), shown, message)

    def test_a_value_with_no_letter_is_laid_out_as_before(self):
        for message, name in single_field_templates():
            for value in (DIGITS, NO_LETTER, ""):
                shown, units = fill(message, **{name: value}), signed(message, **{name: value})
                if units:   # Its sign or unit stays on the value, as the template draws it.
                    self.assertTrue(all(unit in shown for unit in units), (message, value, shown))
                else:
                    self.assertEqual(shown, before(message, **{name: value}), (message, value))

    def test_numbers_and_templates_without_a_string_are_unchanged(self):
        counted = [message for message in sorted(CATALOGUE)
                   if "{count}" in message and len(FIELD.findall(message)) == 1]
        self.assertTrue(counted)
        for message in counted:
            units = signed(message, count=12)
            if units:   # "~{count} changed": "~12", never "12~" (2.2.0 review MUST 1).
                self.assertTrue(all(unit in fill(message, count=12) for unit in units), message)
            else:
                self.assertEqual(fill(message, count=12), before(message, count=12), message)
        self.assertTrue(any(signed(message, count=12) for message in counted))   # The signed case is in the catalogue.
        for message in sorted(CATALOGUE)[:500]:
            if not FIELD.search(message):
                self.assertEqual(rtl_text.to_visual(rtl_text.to_logical(CATALOGUE[message])), CATALOGUE[message])

    def test_reading_order_comes_back_exactly(self):
        for message, name in single_field_templates()[:200]:
            for value in LATIN_VALUES + (ARABIC_VALUE,):
                logical = rtl_text.to_logical(CATALOGUE[message]).format(**{name: value})
                self.assertEqual(rtl_text.to_logical(fill(message, **{name: value})), logical, (message, value))

    def test_isolate_marks_inside_a_value_cannot_unbalance_it(self):
        message, name = "Angelo can use the folder “{name}” in this chat.", "name"
        shown = fill(message, **{name: "/srv/\u2069a\u2066b\u2067c\u2068"})
        self.assertIn("/srv/abc", shown)
        self.assertFalse(MARKS & set(shown))


class JoinTests(unittest.TestCase):
    def test_joining_split_quotes_keeps_their_offsets_and_directions(self):
        from angelo_agent import chat_add_layout

        def split(first, second):
            source = rtl_text.isolate(f"خذ '{first} {second}-' هنا")
            logical, spans = rtl_text.logical_for_cut(source)
            at = logical.index("'") + 1
            tail = rtl_text.cut_visual(logical[at:], spans, at, carried=rtl_text.open_isolates(logical[:at]))
            head = rtl_text.cut_visual(logical[:logical.index(second)], spans)
            return head, tail

        head, tail = split("one", "two")
        _, other = split("alpha", "beta")
        self.assertEqual("one two-' هنا", rtl_text.to_logical(tail))
        self.assertTrue(tail.endswith("one two-'"))
        for compose in (lambda a, b: ui_text.join((a, b)), chat_add_layout.joined):
            with self.subTest(compose=compose):
                inner = compose(tail, other)
                joined = compose(head, inner)
                marked, retained, _ = rtl_text.source_record(joined)
                self.assertEqual(3, len(retained))
                self.assertEqual(rtl_text.to_logical(head) + " · one two-' هنا · alpha beta-' هنا",
                                 rtl_text.to_logical(joined))
                self.assertIn("'one", joined)
                for quote in ("one two-'", "alpha beta-'"):
                    self.assertIn(quote, joined)
                    at = marked.index(quote)
                    self.assertIn((at, at + len(quote), 1), retained)
                self.assertEqual([joined], rtl_text.rows_to_visual(joined, len, len(joined) + 5))

        # Signed fields add an outer isolate and a numeric string's first-strong
        # isolate disappears. Neither transition changes the following ranges.
        template = str(rtl_text.to_visual("رقم {number} ثم {left}° · {right} هنا"))
        nested = ui_text._fill_visual(template, {"number": "42", "left": tail, "right": other})
        self.assertIn("one two-'", nested)
        self.assertIn("alpha beta-'", nested)
        marked, retained, _ = rtl_text.source_record(nested)
        self.assertEqual({"one two-'": 2, "alpha beta-'": 1},
                         {marked[start:end]: depth for start, end, depth in retained})
        self.assertEqual([nested], rtl_text.rows_to_visual(nested, len, len(nested) + 5))
        source = chat_add_layout.joined(head, tail, logical=True)
        self.assertEqual([chat_add_layout.joined(head, tail)], rtl_text.rows_to_visual(source, len, len(source)))

    def test_ltr_fallback_keeps_affixes_and_the_joined_quote_across_string_specs(self):
        original = rtl_text.isolate("خذ 'one two-' هنا")
        marked, spans = rtl_text.logical_for_cut(original)
        start = marked.index("two-")
        tail = rtl_text.cut_visual(marked[start:], spans, start, carried=rtl_text.open_isolates(marked[:start]))
        joined = ui_text.join((tail, rtl_text.to_visual("سطر")))
        logical = rtl_text.to_logical(joined)
        for spec in ("", "<31s", "·>31", "t^30", "031", ".4s", "*^21.4s", ">{width}"):
            with self.subTest(spec=spec):
                template = "left {fields[item]!s:" + spec + "} right"
                fields = dict(fields={"item": joined}, width=28)
                shown = ui_text._fill_plain(template, fields)
                expected = template.format(fields={"item": logical}, width=28)
                self.assertEqual(expected, rtl_text.to_logical(shown))
                self.assertEqual([shown], rtl_text.rows_to_visual(shown, len, 200))
                self.assertTrue(shown.startswith("left ") and shown.endswith(" right"), shown)
                source, retained, _ = rtl_text.source_record(shown)
                fragment = "two-" if ".4s" in spec else "two-'"
                self.assertIn(fragment, shown)
                self.assertEqual([fragment], [source[first:last] for first, last, _ in retained])
                self.assertEqual(expected.index(fragment), len(rtl_text.strip_isolates(source[:retained[0][0]])))

        plain = {"item": "Crème 08", "unused": joined, "digits": 12341}
        template = "left {item:*^17.6s} {digits:,} right"
        self.assertIs(type(ui_text._fill_plain(template, plain)), str)
        self.assertEqual(template.format(**plain), ui_text._fill_plain(template, plain))
        plain["item"] = rtl_text.literal(plain["item"])
        owned = ui_text._fill_plain(template, plain)
        self.assertEqual(template.format(**plain), owned)
        self.assertEqual(owned, rtl_text.to_logical(owned))

    def test_rtl_fill_occupies_its_ltr_padding_slots_through_reflow(self):
        value = "أ\u2069د"
        for spec, fill_char, before, after in (
                ("ب<4.2s", "ب", 0, 2), ("ב>4.2s", "ב", 2, 0), ("ب^5.2s", "ب", 1, 2),
                ("ב>{width}.2s", "ב", 3, 0)):
            with self.subTest(spec=spec):
                template = "left ({item:" + spec + "}) right"
                exact = template.format(item=value, width=5)
                shown = ui_text._fill_plain(template, dict(item=rtl_text.literal(value), width=5))
                visible = ("left (" + rtl_text.literal(fill_char * before) + rtl_text.literal(value[:2])
                           + rtl_text.literal(fill_char * after) + ") right")
                self.assertEqual(rtl_text.to_logical(shown), exact)
                self.assertEqual(shown, visible)
                self.assertEqual(rtl_text.rows_to_visual(shown, len, 200), [visible])
                rows = rtl_text.rows_to_visual(shown, len, 1)
                self.assertEqual("".join(map(rtl_text.to_logical, rows)), exact)
                self.assertEqual(rtl_text.unshape("".join(rows)).replace(" ", ""),
                                 rtl_text.unshape(visible).replace(" ", ""))

    def test_formatter_evaluates_each_reference_in_python_order(self):
        class Value:
            def __init__(self, events):
                self.events = events

            def __repr__(self):
                self.events.append("repr")
                return "repr"

            def __format__(self, spec):
                self.events.append(("format", spec))
                return format("field", spec)

        class Lookup:
            def __init__(self, events, values):
                self.events = events
                self.values = {key: iter(items) for key, items in values.items()}

            @property
            def table(self):
                self.events.append("attr")
                return self

            def __getitem__(self, key):
                self.events.append(key)
                return next(self.values[key])

        template = "{{{data.table[item]!r:>{data[width]}}}} {data.table[item]:{data[width]}}"
        exact = "a\u200eb"

        def compare(message, *, owned=False, error=None):
            def evaluate(formatter, value):
                events = []
                data = Lookup(events, {"item": (value if owned else Value(events), Value(events)),
                                       "width": (12, "*>9")})
                if error:
                    with self.assertRaises(error):
                        formatter(message, {"data": data})
                    return events
                shown = formatter(message, {"data": data})
                return rtl_text.to_logical(shown), events

            native = evaluate(lambda text, fields: text.format(**fields), exact)
            self.assertEqual(evaluate(ui_text._fill_plain, rtl_text.literal(exact)), native)
            self.assertEqual(evaluate(lambda text, fields: ui_text._fill(text, text, fields),
                                      rtl_text.literal(exact)), native)

        compare(template)
        compare(template, owned=True)
        compare("{data.table[item]!q:>{data[width]}}", error=ValueError)
        compare("{data.table[item]!r:>{data[missing]}}", error=KeyError)
        compare("{data.table[item]!r:{data[width]}q}", error=ValueError)

    def test_string_subclass_isolates_its_formatted_result_in_arabic(self):
        from angelo_agent.display_text import Text

        template = "تم {item} هنا"
        visual = str(rtl_text.to_visual(template))
        text = Text("Draft{name}", name="...")
        result = ui_text._fill_visual(visual, {"item": text})
        self.assertIn("Draft...", result)
        self.assertEqual(result, ui_text._fill_visual(visual, {"item": "Draft..."}))
        self.assertEqual(rtl_text.to_logical(result), "تم Draft... هنا")

        class Item(str):
            formats = 0

            def __format__(self, spec):
                events.append(("format", spec))
                self.formats += 1
                value = "Changed\u200f..." if self.formats == 1 else "Edited..."
                return format(value, spec)

            def __str__(self):
                events.append("str")
                return "(Shown...)"

            def __repr__(self):
                events.append("repr")
                return "'Read...'"

        class Width:
            def __format__(self, spec):
                events.append(("width", spec))
                return "14"

        events = []
        template = "تم {item:>{width}} ثم {item!s:*^{width}} و {item!r:~<{width}} ثم {item:.8s} هنا"
        visual = str(rtl_text.to_visual(template))
        expected = template.format(item=Item("Original..."), width=Width())
        order = [("width", ""), ("format", ">14"), "str", ("width", ""), "repr", ("width", ""), ("format", ".8s")]
        self.assertEqual(events, order)
        events.clear()
        result = ui_text._fill_visual(visual, {"item": Item("Original..."), "width": Width()})
        self.assertEqual(events, order)
        self.assertEqual(rtl_text.to_logical(result), expected)
        self.assertIn("   Changed...", result)
        self.assertIn("**(Shown...)**", result)
        self.assertIn("'Read...'~~~~~", result)
        self.assertIn("Edited..", result)
        self.assertFalse(MARKS & set(result))

    def test_arabic_assembly_does_not_reinspect_non_string_proxy(self):
        class Formatted:
            calls = 0

            @property
            def __class__(self):
                if self.calls:
                    raise RuntimeError("formatting has finished")
                return type(self)

            def __format__(self, spec):
                self.calls += 1
                return format("42", spec)

        template = "تم {item:>4} هنا"
        item = Formatted()
        expected = template.format(item=Formatted())
        result = ui_text._fill_visual(str(rtl_text.to_visual(template)), {"item": item})
        self.assertEqual(rtl_text.to_logical(result), expected)
        self.assertEqual(item.calls, 1)

    def test_string_spec_and_conversion_match_python_format(self):
        from i18n import validate
        from angelo_agent import rtl_format

        class Custom:
            def __str__(self):
                return "custom-value"

            def __repr__(self):
                return "<Custom>"

        for arabic, template in ((False, "Based on {product:s} {version:>8.5s}"),
                                 (True, str(rtl_text.to_visual("مبني على {product:s} {version:>8.5s}")))):
            logical = rtl_text.to_logical(template) if arabic else template
            for product, version in (("Blender", "5.2.0-rc1"),
                                     (rtl_text.literal("Blender"), "5.2.0"),
                                     (validate._Field(), validate._Field())):
                with self.subTest(arabic=arabic, product=type(product).__name__):
                    shown = rtl_format.fill(template, {"product": product, "version": version}, arabic=arabic)
                    self.assertEqual(logical.format(product=product, version=version), rtl_text.to_logical(shown))
            for bad, error in ((42, ValueError), (3.14, ValueError), (True, ValueError), (Custom(), TypeError)):
                with self.subTest(arabic=arabic, bad=type(bad).__name__):
                    with self.assertRaises(error):
                        rtl_format.fill(template, {"product": bad, "version": "5.2"}, arabic=arabic)

        for arabic, template in ((False, "Value {v!s:s} {v!s:>5s} {v!s:.3s} {v!r:s}"),
                                 (True, str(rtl_text.to_visual("القيمة {v!s:s} {v!s:>5s} {v!s:.3s} {v!r:s}")))):
            logical = rtl_text.to_logical(template) if arabic else template
            for value in (42, 3.14, True, Custom(), "hello"):
                with self.subTest(arabic=arabic, converted=type(value).__name__):
                    shown = rtl_format.fill(template, {"v": value}, arabic=arabic)
                    self.assertEqual(logical.format(v=value), rtl_text.to_logical(shown))
                    self.assertFalse(MARKS & set(shown))

    def test_owned_literal_and_equal_historical_glyphs_keep_distinct_sources(self):
        literal = "\u2067\ufe8f\u2069.png\u202e"
        owned = rtl_text.literal(literal, path=True)
        historic = str(owned)
        self.assertEqual("\ufe8f.png", historic)
        self.assertEqual(literal, rtl_text.to_logical(owned))
        self.assertNotEqual(literal, rtl_text.to_logical(historic))
        self.assertEqual([literal], [rtl_text.to_logical(row) for row in rtl_text.rows_to_visual(owned, len, 100)])
        template = "left {item} right"
        self.assertIs(type(ui_text._fill_plain(template, {"item": historic})), str)
        self.assertEqual(template.format(item=historic), ui_text._fill_plain(template, {"item": historic}))
        shown = ui_text._fill_plain(template, {"item": owned})
        self.assertEqual(template.format(item=literal), rtl_text.to_logical(shown))
        self.assertEqual([shown], rtl_text.rows_to_visual(shown, len, 100))
        precise = ui_text._fill_plain("left {item:*>7.3s} right", {"item": owned})
        self.assertEqual("left " + format(literal, "*>7.3s") + " right", rtl_text.to_logical(precise))

    def test_a_name_joined_to_arabic_keeps_its_brackets(self):
        label = CATALOGUE["Angelo can use the folder “{name}” in this chat."].replace("{name}", "x")
        for value in LATIN_VALUES:
            shown = ui_text.join([label, value])
            self.assertIn(value, shown)
            self.assertFalse(MARKS & set(shown))

    def test_arabic_pieces_alone_join_as_before(self):
        pieces = [CATALOGUE[message] for message in sorted(CATALOGUE) if not FIELD.search(message)][:40]
        for first, second in zip(pieces, pieces[1:]):
            expected = rtl_text.to_visual(rtl_text.to_logical(first) + " · " + rtl_text.to_logical(second))
            self.assertEqual(ui_text.join([first, second]), expected)


class SignTests(unittest.TestCase):
    """A sign that starts a Latin word stays before it in every right-to-left path ("+Z" never draws as "Z+").

    Found on face-rig's axis labels alone (v16 VM CI); checked here on words of every shape and position, laid out
    plainly, inside an isolated value and read back, with hyphens that end a word left as they were.
    """

    WORDS = ("+Z", "-Y", "--offline-mode", "-colonly", "+X1")
    SENTENCES = ("محور {w}", "{w} (أعلى العالم)", "نحو {w}، وهو", "ضغط ({w}) هنا", "استخدم {w}؛ ثم {w}.",
                 "«{w}» فقط")

    def test_a_sign_stays_before_its_word(self):
        for sentence in self.SENTENCES:
            for word in self.WORDS:
                logical = sentence.format(w=word)
                visual = rtl_text.to_visual(logical)
                self.assertIn(word, visual, logical)
                self.assertEqual(rtl_text.to_logical(visual), logical, logical)

    def test_a_sign_stays_before_its_word_in_an_isolated_value(self):
        for word in self.WORDS:
            shown = fill("Angelo can use the folder “{name}” in this chat.", name=word + " v2")
            self.assertIn(word + " v2", shown)

    def test_a_hyphen_ending_a_word_is_not_a_sign(self):
        for logical, visible in (("ملف «recovered-…» هنا", "«recovered-…»"),
                                 ("ملف recovered-… هنا", " recovered-… "),
                                 ("الكلمة half-way", "half-way ")):
            drawn = rtl_text.to_visual(logical)
            self.assertIn(visible, drawn)
            self.assertEqual(rtl_text.to_logical(drawn), logical, logical)


class QuotedLiteralTests(unittest.TestCase):
    """A Latin literal in straight quotes is one left-to-right unit, the neutrals at its edges with it: "'family-'"
    never draws as "'-family'" (2.2.0 review, d615f87b0be, MUST 3: the Object Font prefix), as brackets, « » and
    backticks already are. A quote pairs only at a word's edge, so an apostrophe ("it's", "5' tall") opens nothing."""

    LITERALS = ("family-", "-v2", "_x", ".blend", "path/", "a b-", "LOCK_BYPASS", "~/.settings/profile.ini")
    SENTENCES = ("اضبطه على {q}{w}{q} الآن", "{q}{w}{q} هنا", "مثل {q}{w}{q}، ثم", "و{q}{w}{q} إلخ", "({q}{w}{q})")

    def test_a_quoted_literal_is_drawn_whole(self):
        for quote in "'\"":
            for sentence in self.SENTENCES:
                for word in self.LITERALS:
                    logical = sentence.format(q=quote, w=word)
                    visual = rtl_text.to_visual(logical)
                    with self.subTest(logical=logical):
                        self.assertIn(quote + word + quote, visual)
                        self.assertEqual(logical, rtl_text.to_logical(visual))

    def test_an_apostrophe_opens_no_pair(self):
        before, after = map(rtl_text.to_visual, ("ملف", "هنا"))
        for logical, visible in (("it's 5' tall بالعربية", rtl_text.to_visual("بالعربية") + " it's 5' tall"),
                                 ("ملف l'heure هنا", f"{after} l'heure {before}"),
                                 ("('د') هنا", f"{after} ('{rtl_text.to_visual('د')}')"),
                                 ("«it's» هنا", f"{after} «it's»")):
            with self.subTest(logical=logical):
                drawn = rtl_text.to_visual(logical)
                self.assertEqual(visible, drawn)
                self.assertEqual(logical, rtl_text.to_logical(drawn))

    def test_the_release_notes_draw_the_dotted_literals(self):
        source = {entry.id: entry.str for entry in po.read(ROOT / "locale/angelo/src/ar.po")[1] if not entry.obsolete}
        for prefix, spellings in (("A .glb asset from Godot", {".glb": 1, ".blend": 2, ".angelo": 1}),
                                  ("The bundled Codex no longer reads", {"~/.codex/config.toml": 1})):
            message = next(key for key in CATALOGUE if key.startswith(prefix))
            with self.subTest(message=message):
                for literal, count in spellings.items():
                    self.assertEqual(count, CATALOGUE[message].count("«" + literal + "»"), literal)
                self.assertIsNone(hidden_text.find(source[message]))
                self.assertIsNone(hidden_text.find(CATALOGUE[message]))

    def test_wrapping_keeps_both_visible_quote_edges(self):
        after = rtl_text.to_visual("هنا")
        for logical, first, second, before in (
                ("خذ 'one two-' هنا", "'one", "two-'", "خذ"),
                ('لا "path to/" هنا', '"path', 'to/"', "لا"),
                ("خذ «clip v2?» هنا", "«clip", "v2?»", "خذ"),
                ("خذ `uv map/` هنا", "`uv", "map/`", "خذ"),
                (rtl_text.isolate("خذ 'one two-' هنا"), "'one", "two-'", "خذ"),
                (rtl_text.isolate("لا 'one two-' هنا"), "'one", "two-'", "لا"),
                ("خذ '" + rtl_text.isolate("one two-") + "' هنا", "'one", "two-'", "خذ")):
            expected = [first + " " + rtl_text.to_visual(before), after + " " + second]
            for value in (logical, rtl_text.to_visual(logical)):
                with self.subTest(logical=logical, value=value):
                    self.assertEqual(expected, rtl_text.rows_to_visual(value, len, 9))
                    self.assertEqual(expected, text_layout.two_lines(value, len, 9))

    def test_complete_quote_edges_follow_the_direction_of_the_literal(self):
        after = rtl_text.to_visual("هنا")
        for literal, shown, source_edges, backward in (
                ("«one»", "«one»", (3, 4, 5, 6, 7), False),
                ("«ب»", "«ﺏ»", (5, 4, 3), True)):
            logical = f"لا {literal} هنا"
            marked = rtl_text.isolate(logical)
            expected = shown + " ﻻ"
            for value in (logical, marked, rtl_text.to_visual(marked)):
                with self.subTest(literal=literal, value=value):
                    rows = list(rtl_text.iter_rows_to_visual(value, len, len(expected), source_spans=True))
                    self.assertEqual([expected, after], [row[0] for row in rows])
                    self.assertEqual([expected, after], rtl_text.rows_to_visual(value, len, len(expected)))
                    self.assertEqual(tuple((i, i + 1, edge, edge + 1, backward)
                                           for i, edge in enumerate(source_edges)), rows[0][3][:len(shown)])

    def test_hard_wrap_keeps_the_direction_of_a_partial_field(self):
        for token, retained in (("%(name)s", "%(n"), ("%+05.2f", "%+05"),
                                ("%2$+05d", "%2$"), ("{value:{width}}", "{value:")):
            logical = "لا" + token
            expected = retained + rtl_text.to_visual("لا")
            for value in (logical, rtl_text.to_visual(logical)):
                with self.subTest(token=token, value=value):
                    self.assertEqual(expected, rtl_text.rows_to_visual(value, len, len(expected))[0])

    def test_elision_keeps_the_opening_quote_with_the_literal(self):
        for logical, retained, before, width in (
                ("خذ 'one two-' هنا", "'one…", "خذ", 8),
                ('لا "path to/" هنا', '"path…', "لا", 8),
                (rtl_text.isolate("خذ 'one two-' هنا"), "'one…", "خذ", 8),
                (rtl_text.isolate("خذ `uv map/` هنا"), "`uv…", "خذ", 7),
                ("خذ «clip v2?» هنا", "«clip…", "خذ", 9)):
            expected = retained + " " + rtl_text.to_visual(before)
            for value in (logical, rtl_text.to_visual(logical)):
                with self.subTest(logical=logical, value=value):
                    self.assertEqual(expected, canvas_rtl.elide(value, len, width))


    def test_a_balanced_label_that_fits_measures_and_returns_drawable_text(self):
        marked = rtl_text.isolate("لا 'draft-'")
        shown = rtl_text.to_visual(marked)
        measured = []

        def measure(part):
            measured.append(part)
            return len(part)

        self.assertEqual([shown], text_layout.two_lines(marked, measure, len(shown)))
        self.assertEqual([shown], measured)

    def test_balanced_labels_trim_through_isolates_at_both_edges_and_the_wrap(self):
        for marked in ("\u2067 ب \u2069", "\u2067\u2009\u2067 ب \u2069\u200b\u2069"):
            with self.subTest(marked=marked):
                for value in (marked, rtl_text.to_visual(marked)):
                    row, = text_layout.two_lines(value, len, 1)
                    self.assertEqual(rtl_text.to_visual("ب"), row)
                    self.assertEqual("".join(ch for ch in marked if ch in MARKS or ch == "ب"),
                                     rtl_text.to_logical(row, isolates=True))

        marked = "\u2067 \u2067ب \u2069 \u2067 ت\u2069 \u2069"
        rows = text_layout.two_lines(rtl_text.to_visual(marked), len, 1)
        self.assertEqual(["ب", "ت"], [rtl_text.to_logical(row) for row in rows])
        for row, letter in zip(rows, "بت"):
            self.assertIn("\u2067" + letter + "\u2069", rtl_text.to_logical(row, isolates=True))

        for guarded in ("\u00a0", "\u202f", "\u2009\u0301"):
            row, = text_layout.two_lines(rtl_text.to_visual("\u2067 " + guarded + "ب \u2069"), len, 4)
            self.assertEqual(guarded + "ب", rtl_text.to_logical(row))
            self.assertIsNone(text_layout.two_lines(row, len, 1))

    def test_balanced_edge_trimming_repositions_a_retained_quote(self):
        logical, spans = rtl_text.logical_for_cut(rtl_text.isolate("خذ 'one two-' هنا "))
        at = logical.index("'") + 1
        # Carry the padding outside the slice so its offset stays inside the original quote.
        tail = rtl_text.cut_visual(logical[at:], spans, at,
                                   carried=rtl_text.open_isolates(logical[:at]) + " ")
        row, = text_layout.two_lines(tail, len, len("one two-' هنا"))
        self.assertEqual("one two-' هنا", rtl_text.to_logical(row))
        self.assertEqual(rtl_text.to_visual("هنا") + " one two-'", row)
        source, retained, _ = rtl_text.source_record(row)
        self.assertIn((1, 10, 1), retained)
        self.assertEqual("one two-'", source[1:10])

    def test_reopening_an_isolate_after_an_opening_quote_preserves_the_source_offset(self):
        marked = rtl_text.isolate("خذ 'one two-' هنا")
        logical, literals = rtl_text.logical_for_cut(marked)
        start = logical.index("'") + 1
        carried = rtl_text.open_isolates(logical[:start])
        tail = rtl_text.cut_visual(logical[start:], literals, start, carried=carried)
        self.assertEqual(rtl_text.to_visual("هنا") + " one two-'", tail)
        self.assertEqual("one two-' هنا", rtl_text.to_logical(tail))

        rows = list(text_layout.rtl_row_slices(logical, literals, len, 9))
        _, second_offset, carry = rows[1]
        self.assertEqual(logical.index("two-"), second_offset)
        self.assertEqual(rtl_text.open_isolates(logical[:second_offset]), carry)

    def test_a_split_outer_quote_leaves_the_nested_isolate_in_its_own_direction(self):
        path = rtl_text.isolate_left_to_right("مجلد/")
        prefix = "خذ 'open " + path
        logical, literals = rtl_text.logical_for_cut(prefix + " next-' هنا")
        shown = rtl_text.cut_visual(logical[:len(prefix)], literals, suffix="…")
        self.assertEqual("'open " + rtl_text.to_visual("مجلد") + "/… " + rtl_text.to_visual("خذ"), shown)

    def test_a_notice_elides_the_source_tail_of_a_wrapped_literal(self):
        from angelo_agent import studio_state

        for source in ("خذ 'one two-' هنا المزيد", rtl_text.isolate("خذ 'one two-' هنا المزيد")):
            for value in (source, rtl_text.to_visual(source)):
                with self.subTest(value=value):
                    expected = ["'one " + rtl_text.to_visual("خذ"), "…" + rtl_text.to_visual("هن") + " two-'"]
                    rows = studio_state.notice_rows(value, len, 9, max_rows=2)
                    self.assertEqual(expected, rows)
                    self.assertEqual(["خذ 'one", "two-' هن…"], [rtl_text.to_logical(row) for row in rows])

    def test_a_notice_keeps_a_combining_mark_with_its_letter_at_the_cut(self):
        from angelo_agent import studio_state

        source = rtl_text.isolate("خذ 'one two-' هَنَا المزيد")
        expected = ["'one " + rtl_text.to_visual("خذ"), "…" + rtl_text.to_visual("هَ") + " two-'"]
        self.assertEqual(expected, studio_state.notice_rows(source, len, 9, max_rows=2))


def pieces_in_order(rows, value):
    """``value`` found in ``rows`` (visual) as consecutive pieces, in reading order, each whole in one row."""
    found = ""
    for row in rows:
        size = len(value) - len(found)
        while size and value[len(found):len(found) + size] not in row:
            size -= 1
        found += value[len(found):len(found) + size]
        if value[len(found):len(found) + 1] == " ":   # A row cut at a space drops it.
            found += " "
    return found


class WrappedTests(unittest.TestCase):
    MESSAGE = share_refusal_notice.ONE   # A long sentence that wraps; other templates are checked above.

    def test_a_value_cut_over_rows_stays_whole_on_each_row(self):
        for value in ("\\\\fileserver\\projects\\shots\\2026\\final", "/Users/a/My Projects/shots/b.blend",
                      "C:\\Program Files\\Angelo\\x.blend"):
            shown = ui_text._fill_visual(CATALOGUE[self.MESSAGE], {"share": value})
            for width in (14, 23, 40, 200):
                rows = rtl_text.rows_to_visual(shown, len, width)
                self.assertFalse(MARKS & set("".join(rows)))
                self.assertEqual(pieces_in_order(rows, value), value, (value, width, rows))

    def test_a_two_line_label_keeps_its_value_whole(self):
        shown = fill("Angelo can use the folder “{name}” in this chat.", name="/Users/a/My Projects/shots")
        lines = text_layout.two_lines(shown, len, len(shown) // 2 + 6)   # Two lines, cut inside the path.
        self.assertIsNotNone(lines)
        self.assertFalse(MARKS & set("".join(lines)))
        self.assertEqual(pieces_in_order(lines, "/Users/a/My Projects/shots"), "/Users/a/My Projects/shots")

    def test_an_elided_value_draws_no_mark(self):
        shown = fill("Angelo can use the folder “{name}” in this chat.", name="\\\\fileserver\\projects")
        for width in (10, 20, 30, 80):
            self.assertFalse(MARKS & set(canvas_rtl.elide(shown, len, width)))

    def test_an_elided_last_row_keeps_the_start_of_the_value(self):
        from angelo_agent import studio_state
        for value in ("\\\\fileserver\\projects\\shots", "/Users/a/b/c/d.blend", "(beta) draft name"):
            shown = ui_text._fill_visual(CATALOGUE[self.MESSAGE], {"share": value})
            last = studio_state.notice_rows(shown, len, 30, max_rows=2)[-1]
            self.assertFalse(MARKS & set(last))
            self.assertIn(value[:6], last)   # The value's first characters, its leading neutrals included, in place.

    def test_one_row_is_the_whole_sentence(self):
        for value in LATIN_VALUES:
            shown = ui_text._fill_visual(CATALOGUE[self.MESSAGE], {"share": value})
            self.assertEqual(rtl_text.rows_to_visual(shown, len, 10_000), [shown])



class RememberedTests(unittest.TestCase):
    """The lines ``to_visual`` laid out with units are remembered (least recently used out) and only those drawn."""

    def test_whole_display_forms_preserve_registered_source_and_promote_a_hit(self):
        original = rtl_isolate._RLI + "ل\u064bا" + rtl_isolate._PDI
        equivalent = rtl_isolate._RLI + "لا\u064b" + rtl_isolate._PDI
        for draw in (lambda: canvas_rtl.visual("لا\u064b"),
                     lambda: canvas_rtl.elide(equivalent, len, 2),
                     lambda: canvas_rtl.elide_name(equivalent, len, 2)):
            with patch.object(rtl_isolate, "_ISOLATED", {}):
                shown = rtl_text.to_visual(original)
                rtl_text.to_visual(rtl_text.isolate("هنا"))
                self.assertEqual(draw(), shown)
                self.assertEqual(next(reversed(rtl_isolate._ISOLATED.items())), (shown, (original, ())))
                self.assertEqual(rtl_text.to_visual(equivalent), shown)
                self.assertEqual(rtl_isolate._ISOLATED[shown], (equivalent, ()))

    def test_a_whole_width_probe_does_not_register_an_undrawn_line(self):
        value = rtl_text.isolate("لا «abcdefgh»")
        for elide in (canvas_rtl.elide, canvas_rtl.elide_name):
            with patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 3):
                for label in ("alpha", "beta", "gamma"):
                    rtl_text.to_visual("هنا " + rtl_text.isolate(label))
                before = list(rtl_isolate._ISOLATED.items())
                whole = rtl_text.display_visual(value, remember=False)

                def measure(candidate):
                    self.assertEqual(list(rtl_isolate._ISOLATED.items()), before)
                    return len(candidate)

                self.assertNotEqual(elide(value, measure, 8), whole)
                self.assertNotIn(whole, rtl_isolate._ISOLATED)

    def test_a_menu_title_at_capacity_remembers_only_the_selected_lines(self):
        value = rtl_text.isolate("لون هنا")
        with patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 3):
            for label in ("alpha", "beta", "gamma"):
                rtl_text.to_visual("هنا " + rtl_text.isolate(label))
            before = list(rtl_isolate._ISOLATED.items())
            whole = rtl_text.display_visual(value, remember=False)

            def measure(candidate):
                self.assertEqual(list(rtl_isolate._ISOLATED.items()), before)
                return len(candidate)

            self.assertIsNone(text_layout.two_lines(value, measure, 2))
            self.assertEqual(list(rtl_isolate._ISOLATED.items()), before)
            rows = text_layout.two_lines(value, measure, 4)
            self.assertEqual(len(rows), 2)
            self.assertNotIn(whole, rtl_isolate._ISOLATED)
            self.assertEqual(list(rtl_isolate._ISOLATED), [before[-1][0], *rows])

    def test_nested_width_probes_keep_hits_and_misses_read_only_at_capacity(self):
        original = rtl_isolate._RLI + "ل\u064bا" + rtl_isolate._PDI
        with patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 3):
            hit = rtl_text.to_visual(original)
            for label in ("alpha", "beta"):
                rtl_text.to_visual("هنا " + rtl_text.isolate(label))
            before = list(rtl_isolate._ISOLATED.items())
            with rtl_text.probing():
                with rtl_text.probing():
                    self.assertEqual(rtl_text.to_logical(hit, isolates=True), original)
                    self.assertEqual(rtl_text.display_visual("لا\u064b"), hit)
                    self.assertEqual(rtl_text.display_visual(rtl_text.isolate("لا\u064b")), hit)
                    rtl_text.display_visual(rtl_text.isolate("لون هنا"))
                    self.assertEqual(len(text_layout.two_lines(rtl_text.isolate("لون هنا"), len, 4)), 2)
                self.assertEqual(text_layout.two_lines(hit, len, len(hit)), [hit])
                self.assertEqual(list(rtl_isolate._ISOLATED.items()), before)
            self.assertEqual(list(rtl_isolate._ISOLATED.items()), before)
            self.assertEqual(text_layout.two_lines(hit, len, len(hit)), [hit])
            rtl_text.to_visual("هنا " + rtl_text.isolate("gamma"))
            self.assertEqual(rtl_isolate._ISOLATED[hit], (original, ()))
            self.assertEqual(list(rtl_isolate._ISOLATED)[0], before[-1][0])

    def test_a_derived_quote_elision_keeps_and_promotes_the_registered_source(self):
        original = "ل\u064bا " + rtl_text.isolate_left_to_right("«abc…fgh»")
        with patch.object(rtl_isolate, "_ISOLATED", {}):
            shown = rtl_text.to_visual(original)
            rtl_text.to_visual(rtl_text.isolate("هنا"))
            self.assertEqual(canvas_rtl.elide_name("لا\u064b «abcdefgh»", len, 12), shown)
            self.assertEqual(next(reversed(rtl_isolate._ISOLATED.items())), (shown, (original, ())))

    def test_a_draw_only_menu_join_keeps_the_registered_source(self):
        from angelo_agent import chat_add_layout

        last = rtl_text.isolate("اسم")
        original = rtl_isolate._explicit(rtl_text.isolate("ل\u064bا") + " · " + last)
        with patch.object(rtl_isolate, "_ISOLATED", {}):
            shown = rtl_text.to_visual(original)
            first = rtl_text.to_visual(rtl_text.isolate("لا\u064b"))
            second = rtl_text.to_visual(last)
            self.assertEqual(chat_add_layout.joined(first, second), shown)
            self.assertEqual(next(reversed(rtl_isolate._ISOLATED.items())), (shown, (original, ())))

    def test_a_two_line_display_refreshes_the_original_reading_order(self):
        logical = "ل\u064bا " + rtl_text.isolate_left_to_right("«one")
        with patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 3):
            source = rtl_text.to_visual(logical)
            for label in ("alpha", "beta"):
                rtl_text.to_visual("هنا " + rtl_text.isolate(label))
            rows = text_layout.two_lines("لا\u064b «one twoword»", len, 8)
            self.assertEqual(rows[0], source)
            self.assertEqual(rtl_isolate._ISOLATED[source][0], rtl_isolate._explicit(logical))
            rtl_text.to_visual("هنا " + rtl_text.isolate("gamma"))
            self.assertEqual(rtl_isolate._recall(source)[0], rtl_isolate._explicit(logical))
            self.assertEqual(len(rtl_isolate._ISOLATED), 3)

    def test_a_line_read_back_while_many_others_are_laid_out_stays_exact(self):
        template = CATALOGUE["Angelo can use the folder “{name}” in this chat."]
        for value in ("\\\\nas\\media\\renders", "/Users/a/b.blend", "(beta)"):
            shown = ui_text._fill_visual(template, {"name": value})
            logical = rtl_text.to_logical(template).format(name=value)
            rows = rtl_text.rows_to_visual(shown, len, 30)
            for index in range(rtl_isolate._ISOLATED_LIMIT + 300):   # Other values laid out meanwhile, past the bound.
                ui_text._fill_visual(template, {"name": "folder %d" % index})
                if index % 64 == 0:   # The line still drawn reads itself back now and then (a draw, a wrap).
                    self.assertEqual(rtl_text.to_logical(shown), logical)
            self.assertLessEqual(len(rtl_isolate._ISOLATED), rtl_isolate._ISOLATED_LIMIT)
            self.assertEqual(rtl_text.to_logical(shown), logical)
            self.assertEqual(rtl_text.rows_to_visual(shown, len, 30), rows)

    def test_measured_forms_are_not_remembered(self):
        template = CATALOGUE["Angelo can use the folder “{name}” in this chat."]
        for value in LATIN_VALUES:
            shown = ui_text._fill_visual(template, {"name": value})
            for width in (12, 25, 40, len(shown) // 2 + 6):
                before = set(rtl_isolate._ISOLATED)
                drawn = [canvas_rtl.elide(shown, len, width)]
                drawn += text_layout.two_lines(shown, len, width) or []
                drawn += rtl_text.rows_to_visual(shown, len, width)
                self.assertLessEqual(set(rtl_isolate._ISOLATED) - before, set(drawn), (value, width))


class ComposerHintTests(unittest.TestCase):
    """The composer's hint cut short with "…" (``chat_composer.hint_rows``) keeps a filled-in value whole."""

    def test_a_hint_cut_short_keeps_the_start_of_its_value(self):
        """A hint keeps whole sentences that fit, so a value is cut with "…" when it is in the first sentence and
        that sentence does not fit: such templates, at several widths. Wherever the value's first letter is drawn,
        the neutrals before it (a share's "\\\\", a path's "/", a bracket, a quote) are drawn just before it."""
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from angelo_agent import chat_composer
        from test_native_composer_hint import chat, measured_wrap
        cases = 0
        for message, name in single_field_templates():
            logical = rtl_text.to_logical(CATALOGUE[message])
            other = logical.replace("{" + name + "}", "")
            first_end = logical.find(". ")
            if any(ch.isascii() and ch.isalpha() for ch in other) or not 0 < logical.index("{") < first_end:
                continue   # Latin elsewhere in the sentence would hide a misplaced letter; values in a later sentence.
            for value in LATIN_VALUES:
                lead = next(index for index, ch in enumerate(value) if unicodedata.bidirectional(ch) == "L") + 1
                shown = fill(message, **{name: value})
                for width in (20, 35, 50, 80, 400):
                    rows = chat_composer.hint_rows(shown, chat(width), 12, measured_wrap, None)
                    cases += 1
                    self.assertFalse(MARKS & set("".join(rows)))
                    if value[lead - 1] in "".join(rows):
                        self.assertTrue(any(value[:lead] in row for row in rows), (message, value, width, rows))
        self.assertGreater(cases, 100)


class PresentationFormTests(unittest.TestCase):
    """Only Arabic presentation forms mark pre-shaped text: an emoji's variation selector or a byte order mark don't."""

    def test_a_value_with_a_variation_selector_or_bom_is_still_isolated(self):
        template = "Angelo can use the folder “{name}” in this chat."
        for value in ("\\\\server\\share \u2764\ufe0f", "\ufeff/Users/a", "/Users/a\ufe31", "(x)\ufe50"):
            self.assertFalse(rtl_text.is_visual(value) or ui_text._visual_rtl(value), value)
            shown = fill(template, name=value)
            self.assertIn(value, shown)
            self.assertEqual(rtl_text.to_logical(shown), rtl_text.to_logical(CATALOGUE[template]).format(name=value))

    def test_every_presentation_form_is_still_pre_shaped(self):
        for code in list(range(0xFB50, 0xFE00)) + list(range(0xFE70, 0xFEFD)):
            self.assertTrue(rtl_text.is_visual(chr(code)) and ui_text._visual_rtl(chr(code)), hex(code))


if __name__ == "__main__":
    unittest.main()
