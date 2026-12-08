# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Catalogue checks: what a translation must keep, and what is likely to break the layout.

Errors fail the host test; warnings go to the reviewer's checklist.

* header: UTF-8, the language, the machine-translation status field;
* no ``fuzzy`` flag (the build's ``msgfmt`` silently drops fuzzy entries);
* placeholders ``{name}``, ``%s`` ... identical to the source, as a multiset, and the
  translation formats with the source's fields;
* product names, shortcuts and newlines preserved;
* one form of address per language (see ``register``);
* plural entries exist for every category the language needs;
* length: an estimate of drawn width against the source, with a tighter budget for
  short control labels (the canvas wraps sentences but not buttons);
* glossary: approved renderings of the fixed terms;
* Arabic: the build file is exactly the shaped, visual-order form of the reading-order source.
"""

import re
import string
import unicodedata

from i18n import languages, positional, register


def _format_tokens():
    import sys
    from i18n import sources
    if str(sources.ADDON.parent) not in sys.path:
        sys.path.insert(0, str(sources.ADDON.parent))
    from angelo_agent import format_tokens
    return format_tokens


# Every format field by its own grammar (``angelo_agent.format_tokens``, the one ``rtl_text`` lays out whole): braced
# fields with their name, conversion and spec, compared byte for byte ("{count:,}" and "{,:count}" differ), and printf
# directives, whose arguments are also compared by position and type (``printf_problem``).
_NUMBERED = re.compile(r"^%[0-9]+\$")
_PYTHON_SOURCE = re.compile(r"^src: .*\.py$")

# Key combinations, the macOS modifier symbols, function keys and Esc. Enter, Return, Tab, Space and Delete alone
# are also ordinary words ("Enter a message", "Return to Angelo", "Delete {path}"), so only a combination pins them.
SHORTCUT = re.compile(r"\b(?:Ctrl|Cmd|Alt|Option|Shift)(?:\+[A-Za-z0-9]+)+\b|[⌃⌥⌘⇧]+[A-Za-z]?|\bF\d{1,2}\b|\bEsc\b")
# A key a hint names as a key, which the person presses as printed: a legend's entries ("F Frame Hand  ·  Enter Build
# Rig  ·  Esc Cancel": a key, then its action, between middle dots) and a list of keys in brackets ("(Enter, Esc, F,
# M, R)"). There Enter, Tab or a single letter is the key's own name, never a word to translate.
KEY = (r"(?:Enter|Return|Esc|Tab|Space|Delete|Backspace|Home|End|Page Up|Page Down|[A-Z0-9]"
       r"|(?:Ctrl|Cmd|Alt|Option|Shift)(?:\+[A-Za-z0-9]+)+)")
LEGEND_ENTRY = re.compile(r"^(" + KEY + r") [A-Z]")   # a Title Case action after the key
KEY_LIST = re.compile(r"\((" + KEY + r"(?:, " + KEY + r")+)\)")
STATUS_FIELD = "X-Angelo-Translation"
STATUS_VALUE = "machine-produced; pending native review"
REVIEWED = re.compile(r"^reviewed by \S.* on \d{4}-\d{2}-\d{2}$")  # Set by hand when a native reviewer signs off.
# Languages that share many words with English, so an identical translation is often right.
LATIN_COGNATES = ("pt", "pt-BR", "es", "it", "fr", "id", "tr", "nl", "de", "sv", "pl", "vi")
BREAK = "\u200b"  # ZERO WIDTH SPACE: Thai, Chinese and Japanese word boundaries, where canvases wrap.
# Characters of scripts written without spaces (CJK symbols and punctuation, kana, ideographs, full-width forms):
# the ranges ``text_layout._tight`` breaks between, and the line-start and line-end rules it keeps.
CJK = ((0x3000, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0xFF00, 0xFFEF), (0x20000, 0x2FA1F))
CJK_NO_START = set("、。，．・：；？！）〕］｝〉》」』】〙〗ー…‥々ゝゞヽヾぁぃぅぇぉっゃゅょァィゥェォッャュョ")
CJK_NO_END = set("（〔［｛〈《「『【〘〖")
WIDE = re.compile(r"[ᄀ-ᇿ⺀-鿿가-힯豈-﫿＀-￯぀-ヿ]")


class Issue:
    def __init__(self, severity, language, key, message):
        self.severity, self.language, self.key, self.message = severity, language, key, message

    def __repr__(self):
        ctxt, msgid = self.key
        context = f" ({ctxt})" if ctxt else ""
        return f"{self.severity.upper()} [{self.language}] {msgid[:70]!r}{context}: {self.message}"


def hint_keys(english):
    """The keys ``english`` names as keys: each entry of a key legend (two or more middle-dot entries that start with
    a key and its action) and each key of a bracketed key list."""
    keys = [m.group(1) for m in (LEGEND_ENTRY.match(part.strip()) for part in english.split("·")) if m]
    keys = keys if len(keys) >= 2 else []
    for listed in KEY_LIST.findall(english):
        named = listed.split(", ")
        if any(len(key) > 1 for key in named):   # Letters alone ("(X, Y, Z)") are axes or options as often as keys.
            keys += named
    return list(dict.fromkeys(keys))


def status_ok(value):
    """A catalogue's review status: machine-produced and pending review, or signed off by a named reviewer."""
    return value == STATUS_VALUE or bool(REVIEWED.match(value))


def placeholders(text):
    """The format fields of ``text`` as a sorted list; a printf directive's or positional brace field's argument
    number is left out ("%2$s" is "%s", "{1:s}" is "{:s}"): the Arabic build numbers printf directives where it
    reorders them, and a translation may reorder numbered brace fields (``printf_problem`` and ``brace_problem``
    check which argument each reads)."""
    tokens = _format_tokens()
    return sorted(_NUMBERED.sub("%", tokens.number_braces(token, [None]) if tokens.brace_order(token) else token)
                  for token in tokens.tokens(text))


def unnamed_fields_problem(english):
    """Why the msgid ``english`` can't be translated safely, or None: two or more unnamed positional brace fields
    ("{} … {}", "{:s} {:s}"). ``str.format`` and fmt fill them left to right in the stored text, so a translation can't
    put them in another order, and a catalogue stored in visual order (Arabic) gave each value the other's place
    (2.3.0 review: the bake message). Name them ("{frame}") or number them ("{0}"). Also refused: fields whose reading
    order can't be checked, automatic and numbered mixed ("{} {0}", which the formatters refuse) or a positional field
    nested in a spec ("{:{}}", which takes a value and the spec's argument in turn)."""
    tokens = _format_tokens()
    order = tokens.brace_order(english)
    automatic, nested, numbered = _positional_grammar(english)
    if order is None or nested or automatic and numbered:
        return "positional brace fields mix automatic and numbered forms or nest in a spec: name them ({width})"
    if _hidden_fields(english) and not _printf_message(english):   # A printf message's braces are prose (r9).
        return ("a brace field the layout can't keep as one field (a right-to-left character, a line break or "
                "punctuation in its name or spec): name it plainly and write its spec without them")
    if automatic >= 2 or len(order) >= 2 and tokens.number_braces(english, [None] * len(order)) == english:
        return "two or more unnamed {} fields fill left to right: name them ({frame}) or number them ({0})"
    return None


def _positional_grammar(text):
    """``(automatic fields, whether a spec nests a positional field, numbered fields)`` by ``str.format``'s own
    grammar, which reads every field the layout tokenizer may treat as prose ("{value:ا>{}}": a right-to-left fill
    character before a nested width; "{0:ا>5} … {}": a hidden numbered field beside an automatic one). ``(0, False,
    0)`` for a string that grammar refuses (a printf message, a stray brace)."""
    def walk(text, in_spec):
        automatic, nested, numbered = 0, False, 0
        for _literal, name, spec, _conversion in string.Formatter().parse(text):
            if name is None:
                continue
            argument = re.split(r"[.\[]", name)[0]
            positional = argument == "" or argument.isdigit()
            automatic += argument == ""
            numbered += argument.isdigit()
            nested = nested or in_spec and positional
            if spec and "{" in spec:
                inner = walk(spec, True)
                automatic, nested, numbered = automatic + inner[0], nested or inner[1], numbered + inner[2]
        return automatic, nested, numbered
    try:
        return walk(text, False)
    except ValueError:
        return 0, False, 0


def grammar_fields(text):
    """Every brace field of ``text`` as ``str.format`` reads it, nested ones included: a sorted list of ``(argument,
    conversion, spec, depth)``, automatic fields numbered in reading order as the formatter fills them. None when
    that grammar refuses the text (a printf message, a stray brace) or mixes automatic and numbered fields.
    Stated limit (Urdu review r4): a field whose name is no plain name or number (``{file-name}``, filled by
    ``**{"file-name": value}``) is read as prose like ``{+-}``, so a translation dropping it is not caught here; no
    Angelo message names a field that way (doc/angelo/localization.rst)."""
    counter, mixed, out = [0], [False, False], []

    def walk(text, depth):
        for _literal, name, spec, conversion in string.Formatter().parse(text):
            if name is None:
                continue
            head = re.split(r"[.\[]", name)[0]
            if not re.fullmatch(r"\w*", head):
                continue   # Not a name or number ("{%s}", "{+-}"): braces in prose, never a field it fills.
            if head == "":
                mixed[0] = True
                name, counter[0] = str(counter[0]) + name, counter[0] + 1
            elif head.isdigit():
                mixed[1] = True
            out.append((name, conversion or "", spec or "", depth))
            if spec and "{" in spec:
                walk(spec, depth + 1)
    try:
        walk(text, 0)
    except ValueError:
        return None
    return None if all(mixed) else sorted(out)


def _hidden_fields(text):
    """Whether a brace template ``text`` has a field the layout tokenizer reads as prose (a right-to-left character,
    a line break or punctuation the layout treats as part of a right-to-left run, ``{+-}``), which visual ordering
    could split or reverse; False when the formatter's grammar refuses the text or it has no brace field the
    tokenizer keeps (a printf or plain message, whose braces are prose)."""
    try:
        parsed = [(name, spec or "") for _literal, name, spec, _conversion in string.Formatter().parse(text)
                  if name is not None]
    except ValueError:
        return False
    tokens = _format_tokens()
    kept = [token for token in tokens.tokens(text) if token.startswith("{")]
    named = [name for name, _spec in parsed if re.fullmatch(r"\w*", re.split(r"[.\[!]", name)[0])]
    # A field whose name is no plain name ("{+-}", "{part-id}") reads as text the layout can reverse; a printf directive in
    # braces ("{%s}") is prose of a printf message.
    punctuation = any(name and not re.fullmatch(r"\w*(?:[.\[][^{}]*)?", name) and "%" not in name
                      for name, _spec in parsed)   # "{+-}", "{part-id}": no plain name (a printf "{%s}" is prose).
    if not kept and not named and not punctuation:
        return False   # No field the formatter reads by a name or number: a printf or plain message's braces.
    rtl = tokens._RTL
    return punctuation or len(parsed) != len(kept) or any(rtl.search(name + spec) or "\n" in name + spec
                                                         for name, spec in parsed)


def grammar_problem(english, text):
    """Why the translation ``text`` reads different brace fields than ``english`` by ``str.format``'s own grammar,
    or None: every field, nested ones included, with its argument, conversion and spec, so a field the layout
    tokenizer treats as prose ("{0:ا>5}", "{0:ا>{1}}") can't vanish, appear or turn a width into a value."""
    wanted = grammar_fields(english)
    if not wanted:
        # Not a str.format template (no brace field the formatter reads): a printf or plain message, whose braces
        # in a translation are literal text ("{%s}"); the placeholder comparison still finds a field added.
        return None
    found = grammar_fields(text)
    if found is None:
        return "brace fields the formatter can't read, or that mix automatic and numbered forms"
    if found != wanted:
        return f"brace fields differ as the formatter reads them: {wanted} vs {found}"
    return None


def brace_problem(english, text):
    """Why the positional brace fields ("{}", "{:s}", "{0}") of the translation ``text`` would read the arguments of
    ``english`` wrongly, or None: the arguments read, each occurrence's field and spec, and automatic fields kept
    automatic (no catalogue numbers them: a consumer that substitutes "{}" itself would break). Named fields are
    compared by ``placeholders``."""
    tokens = _format_tokens()
    wanted, read = tokens.brace_order(english), tokens.brace_order(text)
    if wanted is None:
        return None   # The English mixes or nests positional fields: compared byte for byte only.
    if read is None:
        return "brace fields mix automatic and numbered forms, or nest a positional field"
    if sorted(read) != sorted(wanted):
        return f"positional brace fields read different arguments: {sorted(wanted)} vs {sorted(read)}"

    def specs(message, order):   # Every occurrence: "{1:d}" reads argument 1 as "{:d}" (a repeated argument counts twice).
        fields = [token for token in tokens.tokens(message) if token.startswith("{") and tokens.brace_order(token)]
        return sorted((argument, tokens.number_braces(field, [None])) for argument, field in zip(order, fields))
    if specs(english, wanted) != specs(text, read):
        return f"positional brace fields format an argument differently: {specs(english, wanted)} vs {specs(text, read)}"
    numbered = tokens.number_braces(text, [None] * len(read)) != text
    if numbered and tokens.number_braces(english, [None] * len(wanted)) == english:
        return "numbered brace fields where the English has automatic ones: write them as the English does"
    return None


def printf_problem(english, text, extracted=(), code=None, key=None, catalogue="angelo", *, generated=False):
    """Why the printf directives of the translation ``text`` would read the arguments of ``english`` wrongly, or None.

    Each argument must be read at its position and as its C type, so "%d … %.2f" translated "%.2f … %d" (a multiset
    match) is an error: the call passes an int first. Only Arabic's built catalogue numbers them ("%2$s … %1$s"), in
    entries whose formatter was traced and in the native formatter's grammar (``positional.problem``: language
    ``code``, entry ``key``), and never in a message Python formats (an ``extracted`` "src: …py" comment)."""
    if positional.numbered(text):
        if not generated:
            return "numbered printf directives are added by the Arabic build; use unnumbered directives in source text"
        if any(_PYTHON_SOURCE.match(line) for line in extracted):
            return "numbered printf directives in a message Python formats (its % operator cannot read them)"
        return positional.problem(english, code, key, text, catalogue)
    tokens = _format_tokens()
    wanted, read = tokens.printf_arguments(english), tokens.printf_arguments(text)
    if read is None:
        return "printf directives mix numbered and unnumbered forms, skip a number or read one argument as two types"
    if wanted is not None and wanted != read:
        return f"printf arguments differ by position or type: {wanted} vs {read}"
    return None


def format_problem(english, text, extracted=(), code=None, key=None, catalogue="angelo", *, generated=False):
    """Check both field spelling and the arguments a translated format reads."""
    problem = printf_problem(english, text, extracted, code, key, catalogue, generated=generated) or brace_problem(
        english, text) or (None if generated else grammar_problem(english, text))
    if problem:
        return problem
    wanted, found = placeholders(english), placeholders(text)
    if positional.numbered(text):
        # The native parser already compared the printf tokens, including space flags in the English format.
        wanted = [token for token in wanted if token.startswith("{")]
        found = [token for token in found if token.startswith("{")]
    if wanted != found:
        return f"placeholders differ: {wanted} vs {found}"
    return None


def fields(text):
    """The field names of ``text``, nested ones in a spec included ("{value:{width}}": value, width)."""
    names = []
    for _, name, spec, _ in string.Formatter().parse(text):
        if name is not None:
            names.append(name)
            if spec and "{" in spec:
                names.extend(fields(spec))
    return names


class _Field:
    """A stand-in value for any field: every format spec (``{:s}``, ``{n:d}``) accepts it, and attribute or index
    lookups (``{row.name:s}``, ``{items[0]:d}``) yield another stand-in. Formatted plainly (as a width or precision
    nested in another field's spec is), it reads ``0``, so ``{value!s:.{precision}s}`` gets the valid spec ``.0s``
    (``{precision:d}`` too)."""

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return self

    def __getitem__(self, _key):
        return self

    def __format__(self, spec):
        for value in (0, ""):   # As a number where the spec takes one (a nested width or precision), else text.
            try:
                return format(value, spec)
            except (TypeError, ValueError):
                pass
        return ""


def format_arguments(text):
    """``(args, kwargs)`` that ``text.format`` accepts: named fields (Angelo's templates) and positional ones
    (``{:s}``, ``{0}``: Blender's own UI scripts, which Angelo edits for the Help menu, splash and About)."""
    names = [re.split(r"[.\[]", name)[0] for name in fields(text)]
    automatic = sum(1 for name in names if name == "")
    numbered = max((int(name) for name in names if name.isdigit()), default=-1) + 1
    return [_Field()] * max(automatic, numbered), {name: _Field() for name in names if name and not name.isdigit()}


def width(text, code):
    """Estimated drawn width in em units for the UI font with its CJK and Arabic fallbacks."""
    total = 0.0
    for ch in text.replace(BREAK, ""):
        if WIDE.match(ch):
            total += 1.0
        elif "฀" <= ch <= "๿":
            total += 0.5
        elif "ऀ" <= ch <= "ॿ":
            total += 0.62
        elif "؀" <= ch <= "ۿ" or "ﭐ" <= ch <= "﻿":
            total += 0.5
        elif ch in "iIl.,:;|!'’ ":
            total += 0.3
        elif ch.isupper() or ch in "mwMW@":
            total += 0.72
        else:
            total += 0.55
    return total


def break_problem(text):
    """Why a ZERO WIDTH SPACE in ``text`` is misplaced, or None (a line may break after one: see ``text_layout``).

    A mark belongs between two Thai words, or between two Chinese or Japanese characters where a line may break."""
    for match in re.finditer(BREAK, text):
        before, after = text[match.start() - 1:match.start()], text[match.end():match.end() + 1]
        if not before or not after or before.isspace() or after.isspace() or BREAK in (before, after):
            return "U+200B at an edge or next to a space"
        if unicodedata.category(after) in ("Mn", "Mc", "Me") or before in "เแโใไ":
            return "U+200B splits a Thai syllable (before a mark or after a leading vowel)"
        if cjk(before) and cjk(after):
            if after in CJK_NO_START or before in CJK_NO_END:
                return "U+200B where a CJK line may not break (inside brackets, before punctuation, ー or small kana)"
            continue
        if not ("\u0e00" <= before <= "\u0e7f" or "\u0e00" <= after <= "\u0e7f"):
            return "U+200B neither in Thai text nor between two Chinese or Japanese characters"
    return None


def cjk(character):
    code = ord(character)
    return any(low <= code <= high for low, high in CJK)


def budget(source, code):
    """Allowed width ratio of a translation to its source: tighter for short labels."""
    length = len(source)
    if code in ("ja", "ko", "zh", "zh-TW"):
        return 1.3 if length > 24 else 1.9 if length > 10 else 2.6
    if length > 60:
        return 1.45
    if length > 24:
        return 1.6
    return 1.9 if length > 10 else 2.4


def _printf_message(text):
    """Whether ``text`` has a printf directive (``%s``, ``%d``): its braces are literal text. A literal ``%%`` is no
    directive (brace review r9)."""
    return any(token.startswith("%") and token != "%%" for token in _format_tokens().tokens(text))


def _brace_template(english):
    """Whether ``english`` is formatted by ``str.format``: a field the formatter reads, or brace fields and no printf
    directive (a template with a stray brace, ``"Count {count}}"``, which the formatter refuses: its translation's
    probe then says so, as the source's would; Urdu review r5). A printf message's braces are prose (``"{%s}"``).
    Stated limit (brace review r9): an unclosed field (``"Count {count"``) has no field the tokenizer reads, so it is
    not probed; the release base's parser reported it."""
    if grammar_fields(english):
        return True
    return any(token.startswith("{") for token in _format_tokens().tokens(english)) and not _printf_message(english)


# A file extension or dotted name, whole: ".blend", ".angelo-cleanup", ".tar_v2" (a hyphen only inside the name).
_EXTENSION = re.compile(r"\.[A-Za-z](?:[A-Za-z0-9_]|-(?=[A-Za-z0-9_]))*")
_PROCLITICS = "وبلكف"   # One-letter Arabic words written onto the next ("و.blend": "and .blend").
_SPLIT = re.compile(r"«(\.[^»]*)»((?:[A-Za-z0-9_]|-(?=[A-Za-z0-9_]))+)")   # «.angelo»-cleanup: quotes cut the name.


def _rtl(text):
    """Whether ``text`` has a right-to-left letter: the shaper's own per-line test (``rtl_text.has_rtl``)."""
    return any(unicodedata.bidirectional(ch) in ("R", "AL") for ch in text)


def bare_extensions(text):
    """The file extensions in reading-order right-to-left ``text`` written with a bare leading dot (".blend" after
    a space, the start or a one-letter proclitic): the visual build shows it as "blend." (2.3.0 review tk-tr). Write
    them in visible quotes, «.blend» (doc/angelo/localization.rst, "Format fields and literal text"), the whole name
    («.angelo-cleanup», never «.angelo»-cleanup, which is also reported). Not bare: inside
    brackets that hold Latin text only, which keep it with its punctuation ("(.glsl, .frag)"; an Arabic word inside,
    "(.glsl أو .frag)", splits them), after a direction mark, after a word's last letter, which is a file name
    ("مشهد مستعاد.blend"), or on a line with no right-to-left letter, which the shaper leaves in its order."""
    return [found for _start, _end, found, _repair in bare_extension_problems(text)]


def bare_extension_problems(text):
    """``[(start, end, found, repair)]``: each bare or cut name in ``text`` and the whole quoted name that replaces
    it (".blend" -> "«.blend»", "«.angelo»-cleanup" -> "«.angelo-cleanup»"), in order."""
    found = [(m.start(), m.end(), m.group(0), "«" + m.group(0) + "»") for m in bare_extension_matches(text)]
    found += [(m.start(), m.end(), m.group(0), "«" + m.group(1) + m.group(2) + "»") for m in _SPLIT.finditer(text)
              if _rtl(_line_at(text, m.start()))]
    return sorted(found)


def quote_bare_extensions(text):
    """``text`` with every ``bare_extension_problems`` repair applied."""
    for start, end, _found, repair in reversed(bare_extension_problems(text)):
        text = text[:start] + repair + text[end:]
    return text


def _line_at(text, i):
    """The line of ``text`` that holds position ``i``."""
    return text[text.rfind("\n", 0, i) + 1:(text.find("\n", i) + 1 or len(text) + 1) - 1]


def bare_extension_matches(text):
    """The bare extensions ``bare_extensions`` names, as matches for a writer that quotes them. Each line is judged
    as the shaper lays it out: one with no right-to-left letter keeps its order, so nothing in it is bare."""
    found = []
    for match in _EXTENSION.finditer(text):
        i = match.start()
        if not _rtl(_line_at(text, i)) or _latin_brackets(text, i):
            continue
        before = text[i - 1] if i else ""
        if not before or before.isspace() or before == "(" or (
                before in _PROCLITICS and (i == 1 or text[i - 2].isspace() or text[i - 2] in "(«\"'")):
            found.append(match)
    return found


def _latin_brackets(text, i):
    """Whether position ``i`` is inside a matched "(...)" pair whose content has no right-to-left letter."""
    depth, start = 0, None
    for j in range(i - 1, -1, -1):   # The innermost "(" still open at i.
        depth += {")": 1, "(": -1}.get(text[j], 0)
        if depth < 0:
            start = j
            break
    if start is None:
        return False
    depth = 0
    for j in range(start, len(text)):
        depth += {"(": 1, ")": -1}.get(text[j], 0)
        if depth == 0:
            return not _rtl(text[start:j])
    return False


def check_entry(language, source, translation, glossary=None, *, generated=False):
    """Issues for one translated ``po.Entry``; numbered directives are admitted only at the generated stage."""
    issues, key = [], source.key
    text, english = translation.str, source.id

    def add(severity, message):
        issues.append(Issue(severity, language.code, key, message))

    if "fuzzy" in translation.flags:
        add("error", "marked fuzzy: msgfmt would drop it")
    if unnamed_fields_problem(english):
        add("error", unnamed_fields_problem(english))
    if not text.strip():
        return issues
    problem = format_problem(english, text, source.extracted, language.code, source.key, generated=generated)
    if problem:
        add("error", problem)
    else:
        try:
            if _brace_template(english):   # A brace template: a printf message's braces are prose ("{%s}").
                positional, named = format_arguments(english)
                text.format(*positional, **named)
        except (KeyError, IndexError, ValueError) as error:
            add("error", f"does not format with the source's fields ({error})")
    if language.rtl and not generated and bare_extension_problems(text):
        _start, _end, found, repair = bare_extension_problems(text)[0]
        add("error", f"file name {found!r} is cut or shows its dot on the wrong side in the visual build: write "
                     f"{repair!r} in its place (validate.quote_bare_extensions applies every such repair)")
    if english.count("\n") != text.count("\n"):
        add("error", "line breaks differ")
    elif english.startswith("\n") != text.startswith("\n") or english.endswith("\n") != text.endswith("\n"):
        # msgfmt -c refuses this as fatal, which stops the build's catalogue compile; a count alone misses a break
        # moved from inside the text to its end.
        add("error", "a line break at the start or end differs from the source's")
    if BREAK in text and break_problem(text):
        add("error", break_problem(text))
    words = register.offending(language.code, text, english)
    if words:
        add("error", f"addresses the person other than {register.chosen(language.code)!r} ({', '.join(words)}): "
                     "reword it in that form")
    for product in languages.PRODUCT_NAMES:
        if re.search(rf"\b{product}\b", english) and product not in text:
            add("error", f"product name {product} missing")
    for shortcut in SHORTCUT.findall(english):
        if shortcut not in text:
            add("error", f"shortcut {shortcut!r} missing")
    for name in hint_keys(english):
        if not re.search(r"(?<![\w+])" + re.escape(name) + r"(?![\w+])", text):
            add("error", f"key {name!r} missing: a hint's key names stay as printed on the key")
    if text == english and re.search(r"[A-Za-z]{4,}", english) and not re.fullmatch(r"[\W\d{}]*(?:%s )?", english):
        stripped = english
        for product in languages.PRODUCT_NAMES:
            stripped = stripped.replace(product, "")
        if re.search(r"[a-z]{4,}", stripped) and language.code not in LATIN_COGNATES:
            add("warning", "identical to the English source")
    ratio = width(text, language.code) / max(width(english, language.code), 0.1)
    if ratio > budget(english, language.code):
        add("warning", f"estimated {ratio:.1f}x as wide as the English (budget {budget(english, language.code):.1f}x)")
    if glossary:
        for term, forms in glossary.items():
            variants = forms.get(language.code)
            # German compounds ("Media-Studio-Bibliothek") and Thai word breaks do not hide a term.
            folded = text.replace(BREAK, "").casefold().replace("-", " ")
            if variants and re.search(rf"\b{re.escape(term)}\b", english, re.I) and not any(
                    v.casefold().replace("-", " ") in folded for v in variants):
                add("warning", f"glossary: {term!r} should read one of {variants}")
    return issues


def check_catalog(language, header, entries, template, glossary=None, logical=None):
    """Check a whole catalogue against the template; ``logical`` is the reading-order source (Arabic)."""
    issues = []
    fields_ = {}
    for line in header.split("\n"):
        if ":" in line:
            name, value = line.split(":", 1)
            fields_[name.strip()] = value.strip()
    if "charset=UTF-8" not in fields_.get("Content-Type", ""):
        issues.append(Issue("error", language.code, ("", ""), "header: Content-Type must declare charset=UTF-8"))
    if fields_.get("Language", "") != language.po:
        issues.append(Issue("error", language.code, ("", ""), f"header: Language must be {language.po!r}"))
    if not status_ok(fields_.get(STATUS_FIELD, "")):
        issues.append(Issue("error", language.code, ("", ""),
                            f"header: {STATUS_FIELD} must say '{STATUS_VALUE}' "
                            "or 'reviewed by <name> on <YYYY-MM-DD>'"))
    seen = set()
    for entry in entries:   # msgfmt refuses a second entry for one (context, message), a retired #~ one included.
        if entry.key in seen:
            issues.append(Issue("error", language.code, entry.key,
                                "held twice (a retired #~ copy beside its entry counts): msgfmt refuses the catalogue"))
        seen.add(entry.key)
    sources_ = {entry.key: entry for entry in template}
    translated = {entry.key: entry for entry in entries if not entry.obsolete}
    for key in translated:
        if key not in sources_:
            issues.append(Issue("warning", language.code, key, "not in the template (stale entry)"))
    missing = 0
    for key, source in sources_.items():
        translation = translated.get(key)
        needed = key[0] == "" or not key[0].startswith("plural:") or key[0][7:] in language.plurals
        if not needed:
            continue
        if translation is None or not translation.str.strip():
            missing += 1
            issues.append(Issue("error", language.code, key, "not translated"))
            continue
        issues += check_entry(language, source, translation, glossary)
    return issues, missing


def coverage(language, entries, template):
    """(translated, required) counting only the entries this language needs."""
    translated = {entry.key for entry in entries if entry.str.strip() and not entry.obsolete}
    required = [e for e in template if not e.ctxt.startswith("plural:") or e.ctxt[7:] in language.plurals]
    return sum(1 for e in required if e.key in translated), len(required)
