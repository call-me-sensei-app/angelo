# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Translatable interface text for Angelo's own UI, following Blender's conventions.

Source strings are English and written whole: a sentence or a template with
named placeholders (``"Usage limit reached · resets {time}"``), never a
sentence assembled from fragments, so a translator can reorder every part.

* ``n_("...")`` marks a constant for extraction and returns it unchanged.
* A message that Blender's own catalogue also translates, with another meaning
  ("Keys" as keyframes, "Manual" as the handbook, "Prompt" as the cursor), takes
  the message context ``"Angelo"`` as a second, literal argument where it is
  marked: ``n_("Keys", "Angelo")``, ``iface_("Close", "Angelo")``. Blender's
  catalogue is asked first for every lookup, so only a context it does not know
  reaches Angelo's wording; ``iface_``/``tip_``/``rpt_`` therefore try the
  ``"Angelo"`` context first, and a value marked that way is translated with
  Angelo's meaning wherever it is drawn (one extra dictionary lookup).
  Translate it where it is shown, with ``iface_`` (or a native ``text=``,
  ``bl_label`` or enum item, which Blender translates itself).
* ``iface_("...", **fields)`` translates button, label and card text at display
  time through ``bpy.app.translations.pgettext_iface`` and then fills named
  placeholders. ``tip_`` and ``rpt_`` do the same for tooltips and reports.
* ``plural_(count, one, other, **fields)`` picks the grammatical number form of
  the active language (Blender's catalogues have no plural forms, so each form
  is its own entry under the message context ``plural:<category>``).
* ``notice(template, **fields)`` builds a chat message whose stored ``text`` stays
  English, because chat history is persisted and parts of it are model-visible,
  and records the template so the canvas can translate it when it draws.
* ``model_notice(model, template, **fields)`` is a notice whose model reads
  other words than the person: ``model`` (English, never translated) is kept
  as ``model_text``, which every reader that hands rows to a model takes
  (``model_text(message)``), while the person's row shows the template.

Blender's message extractor (``_bl_i18n_utils``) recognises these names, so the
literals reach the translation catalogue (``locale/angelo``, see its README).
Translate only at display time: never chat history, provider text, stored state
or anything a model sees. No ``bpy`` at import, so the rules stay host-testable
(text is returned as-is).
"""

import json
import math
import re
from string import Formatter
from typing import NamedTuple

DOMAIN_CONTEXT = None
RTL_LANGUAGES = frozenset({"ar", "fa", "he", "ur"})

_pgettext = {}


def _gettext(kind, message, context=None):
    function = _pgettext.get(kind)
    if function is None:
        try:
            from bpy.app import translations
            function = getattr(translations, "pgettext_" + kind)   # Only the one asked for.
        except ImportError:  # Host tests: no Blender, English text.
            function = _identity
        _pgettext[kind] = function
    if context is None:
        # Implicit lookup treats translated == message as a miss; callers whose valid "Angelo" translation may
        # equal the English source (e.g. key names like "Option") must pass ANGELO explicitly.
        translated = function(message, ANGELO)  # A message whose Blender meaning differs (see the module notes).
        return translated if translated != message else function(message)
    return function(message, context)


def _identity(message, context=None):
    return message


ANGELO = "Angelo"  # The context of messages whose Blender meaning differs (documented above).


def n_(message, msgctxt=None):
    return message


UNTITLED = n_("New chat")  # The title of a conversation with no request yet; stored in English and translated where it is shown.


def _fill(translated, message, fields):
    if not fields:
        return translated
    visual = _visual_rtl(translated)
    try:
        if visual:
            return _fill_visual(translated, fields)
        return _fill_plain(translated, fields)
    except (KeyError, IndexError, ValueError):
        if not visual and translated == message:
            raise
        # A catalogue entry with a wrong placeholder must never break a draw callback:
        # show the English template instead (the catalogue validator rejects such entries).
        return _fill_plain(message, fields)


_PRESENTATION = re.compile("[\ufb50-\ufdff\ufe70-\ufefc]")   # Arabic Presentation Forms-A and -B (``rtl_text``).


def _visual_rtl(text):
    return _PRESENTATION.search(text) is not None   # Arabic presentation forms: a pre-shaped catalogue entry.


def _fill_visual(translated, fields):
    from .rtl_format import fill
    return fill(translated, fields, arabic=True)


def _fill_plain(template, fields):
    from .rtl_format import fill
    return fill(template, fields)


def join(parts, separator=" · "):
    """Translated pieces joined into one line in reading order (``" · ".join`` reverses them in Arabic).

    Arabic catalogue text is in visual order, so pieces concatenated left to right read last-first and
    their numbers merge across the separator. Pieces are joined in reading order and the line is put in
    visual order as a whole; a piece that is not translated Arabic (a name, a shortcut, a person's text) is one
    unit, as a filled-in field is (``_fill_visual``). Other languages get the plain join.
    """
    from . import rtl_text
    parts = [part if isinstance(part, str) else str(part) for part in parts]
    if not any(_visual_rtl(part) or rtl_text.source_record(part) is not None for part in parts):
        return separator.join(parts)
    from .rtl_format import unit
    source = rtl_text.join_sources(map(unit, parts), separator)
    return (rtl_text.display_visual(*source, own=True) if source.fragments or source.controls
            else rtl_text.to_visual(source.text))


LIST_SEPARATORS = {"ar": "، ", "ja": "、", "zh": "、", "zh_HANS": "、", "zh_HANT": "、"}


def list_join(parts):
    """Names in a sentence ("Left brow, Right brow, Jaw hinge") in reading order with the language's own list
    separator (Arabic "، ", Chinese and Japanese "、", else ", "). ``", ".join`` laid an Arabic list out
    last-first with the comma on the wrong side (2.2.0 UI audit, FR-13): ``join`` puts it in visual order whole."""
    return join(parts, LIST_SEPARATORS.get(language(), ", "))


def iface_(message, msgctxt=None, /, **fields):
    return _fill(_gettext("iface", message, msgctxt), message, fields)


QUOTE_PAIRS = (("“", "”"), ("„", "“"), ("„", "”"), ("”", "”"), ("«", "»"), ("»", "«"), ("‹", "›"), ("「", "」"),
               ("『", "』"), ("‘", "’"), ('"', '"'))
_FILENAME_ISOLATES = re.compile(r"\\+(?=u206[6-9])|[\u2066-\u2069]")


class FilenameSpan(NamedTuple):
    """Logical source offsets, including the template affixes and the field's own text."""
    opening: int
    start: int
    end: int
    closing: int

    def contains_cut(self, position):
        return self.opening < position < self.closing


def filename_title(message, name, *, path=False):
    """Translate a single {name} title and give its review the interpolation's boundaries."""
    from . import rtl_isolate, rtl_text

    translated = _gettext("iface", message)
    rtl = _visual_rtl(translated)
    template = rtl_text.to_logical(translated) if rtl else translated
    try:
        parts = list(Formatter().parse(template))
        [slot] = [index for index, (_, field, _, _) in enumerate(parts) if field is not None]
        if parts[slot][1:] != ("name", "", None):
            raise ValueError("Expected one filename field")
        lead = "".join(part[0] for part in parts[:slot + 1])
        tail = "".join(part[0] for part in parts[slot + 1:])
    except ValueError:
        lead, _, tail = message.partition("{name}")
        rtl = False

    # Read affixes only from the catalogue literals adjoining the field. The name can contain any of these quotes.
    left, right = lead.rstrip(), tail.lstrip()
    edges = (left[-1:], right[:1])
    quoted = edges in QUOTE_PAIRS or edges == ("'", "'")
    before = lead[len(left) - 1:] if quoted else ""
    after = tail[:len(tail) - len(right) + 1] if quoted else ""
    lead, tail = lead[:len(lead) - len(before)], tail[len(after):]
    # A literal isolate is file data. Spell it visibly and disambiguate that spelling from a literal backslash.
    name = _FILENAME_ISOLATES.sub(lambda match: "\\" + match[0] if match[0].startswith("\\")
                                  else "\\u%04x" % ord(match[0]), name)
    if rtl or rtl_text.has_rtl(name):
        # Outer LTR unit keeps the template affixes around the independently directed filename.
        # Explicit isolates keep the offsets stable even when only punctuation survives an elision.
        direction = rtl_isolate._first_strong(name)
        before = rtl_text._LRI + before + (rtl_text._RLI if direction == "R" and not path else rtl_text._LRI)
        after = rtl_text._PDI + after + rtl_text._PDI
        if not rtl:
            lead, tail = rtl_text._LRI + lead, tail + rtl_text._PDI
    start = len(lead) + len(before)
    end = start + len(name)
    span = FilenameSpan(len(lead), start, end, end + len(after))
    logical = lead + before + name + after + tail
    return rtl_isolate._capture(rtl_text._to_visual(logical, True), logical, span)


def file_text(message, msgctxt=None, /, **fields):
    """``iface_`` for text that leaves the interface (a file's name or contents): in the person's language, filled in
    reading order and never in Blender's visual form (Arabic's shipped catalogue is pre-shaped and reversed for
    drawing, which a file system or a text editor would show backwards)."""
    translated = _gettext("iface", message, msgctxt)
    if _visual_rtl(translated):
        from . import rtl_text
        translated = rtl_text.to_logical(translated)
    try:
        return translated.format(**fields) if fields else translated
    except (KeyError, IndexError, ValueError):
        return message.format(**fields) if fields else message


def tip_(message, **fields):
    return _fill(_gettext("tip", message), message, fields)


def rpt_(message, **fields):
    return _fill(_gettext("rpt", message), message, fields)


def language():
    """The active interface language: ``"ja"``, ``"de"``, ``"pt_BR"``, ``"zh_HANT"``..., ``"en"`` when unknown."""
    try:
        from bpy.app import translations
        locale = translations.locale
    except ImportError:
        return "en"
    if not locale:
        return "en"
    for tagged in ("zh_HANS", "zh_HANT", "pt_BR"):
        if locale.startswith(tagged):
            return tagged
    return locale.split("_")[0]


# The digit-group separator of each interface language that doesn't use a comma (CLDR's, for whole numbers).
_GROUP = {"de": ".", "es": ".", "it": ".", "nl": ".", "pt": ".", "pt_BR": ".", "id": ".", "tr": ".", "vi": ".",
          "fr": "\u202f", "sv": "\u00a0", "ru": "\u00a0", "pl": "\u00a0"}


def grouped(count, code=None):
    """A whole number with the interface language's digit groups: 65,536 / 65.536 / 65 536; Hindi groups in
    lakhs (1,31,072). Spanish and Polish leave four digits ungrouped, as CLDR does."""
    code = code or language()
    digits, sign = str(abs(int(count))), "-" if count < 0 else ""
    if len(digits) <= 3 or (len(digits) == 4 and code in ("es", "pl")):
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    size = 2 if code == "hi" else 3
    parts = []
    while len(head) > size:
        parts.insert(0, head[-size:])
        head = head[:-size]
    separator = _GROUP.get(code, ",")
    return sign + separator.join([head] + parts + [tail])


def is_rtl():
    """True when the interface language is written right to left (Arabic here; Persian, Hebrew, Urdu for Blender)."""
    return language() in RTL_LANGUAGES


def plural_category(code, count):
    """CLDR plural category of an integer ``count`` for the language ``code``."""
    n = abs(int(count))
    if code in {"ja", "ko", "zh", "zh_HANS", "zh_HANT", "th", "vi", "id"}:
        return "other"
    if code == "ar":
        if n == 0:
            return "zero"
        if n == 1:
            return "one"
        if n == 2:
            return "two"
        if 3 <= n % 100 <= 10:
            return "few"
        return "many" if 11 <= n % 100 <= 99 else "other"
    if code == "ru":
        if n % 10 == 1 and n % 100 != 11:
            return "one"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        return "many"
    if code == "pl":
        if n == 1:
            return "one"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        return "many"
    if code in {"fr", "pt_BR", "hi"}:
        return "one" if n in (0, 1) else "other"
    return "one" if n == 1 else "other"


def plural_(count, one, other, **fields):
    """Translate a counted phrase: ``plural_(n, "{count} file", "{count} files")``.

    ``one`` and ``other`` are the English singular and plural templates. Each
    grammatical form of the active language is a catalogue entry whose message
    context is ``plural:<category>``; a missing entry falls back to English
    (singular for one, plural otherwise) so a gap never shows a wrong form.
    """
    category = plural_category(language(), count)
    english = one if count == 1 else other
    message = one if category == "one" else other
    translated = _gettext("iface", message, "plural:" + category)
    if translated == message and category not in ("one", "other"):
        message = other
        translated = _gettext("iface", other, "plural:other")
    if translated == message:
        translated = english
    return _fill(translated, english, dict(fields, count=count))


def notice(template, **fields):
    """A chat message body: ``text`` is the English sentence, ``i18n`` the template for display.

    The stored ``text`` is what history, restore and any model-visible summary
    keep; ``display_notice`` re-renders the template in the active language.
    Field values the recipe cannot hold as JSON (paths, errors, NaN) become
    their ``str``; a recipe past the size bounds is left out (English only).
    A field that is itself a translatable sentence (a ``display_text.Text``,
    such as a refusal's reason) is kept as a nested ``[template, fields]``
    recipe, one level deep, so the row is translated whole.
    """
    message = {"text": template.format(**fields) if fields else template}
    recipe = clean_recipe([template, {key: _field(value) for key, value in fields.items()}])
    if recipe is not None:
        message["i18n"] = recipe
    return message


def model_notice(model, template, **fields):
    """A notice whose model and person read different words: ``notice(template)`` for the person's row, ``model``
    (English, instructions written for a model) as its ``model_text``. Text written for a model is never what a
    person's row shows: it names native contexts, observations and what not to repeat, which a person cannot act on.
    """
    return dict(notice(template, **fields), model_text=model)


def model_text(message):
    """What a model reads of a stored row: its ``model_text`` when it has one, else its ``text``."""
    value = message.get("model_text")
    return value if type(value) is str else str(message.get("text", "") or "")


_SCALARS = (str, int, float, bool, type(None))
RECIPE_MAX_FIELDS, RECIPE_MAX_CHARS = 16, 16000


def _field(value):
    """A notice field for its recipe: a ``Text`` (template and fields) nested, anything else a scalar."""
    template, fields = getattr(value, "template", None), getattr(value, "fields", None)
    if isinstance(value, str) and isinstance(template, str) and isinstance(fields, dict):
        return [template, {key: _scalar(item) for key, item in fields.items()}]
    return _scalar(value)


def _scalar(value):
    if type(value) is float:
        return value if math.isfinite(value) else str(value)
    return value if type(value) in _SCALARS else str(value)


def clean_recipe(recipe, redact=None):
    """``recipe`` as a validated ``[template, fields]``, else ``None``: the single gate for a stored ``i18n``.

    The template is a string, the fields a small dict of identifier names to
    JSON scalars (finite numbers, strings, booleans, null), all within a size
    bound, so a recipe can never break a transcript save. A field may also be
    one nested recipe of scalars (a translatable sentence, ``notice``), never
    deeper. ``redact`` filters every string field, nested ones included, as
    the message text is filtered.
    """
    return _clean(recipe, redact, nested=True)


def _clean(recipe, redact, nested):
    if not (isinstance(recipe, (list, tuple)) and len(recipe) == 2 and isinstance(recipe[0], str)
            and isinstance(recipe[1], dict)) or len(recipe[1]) > RECIPE_MAX_FIELDS:
        return None
    size, fields = len(recipe[0]), {}
    for key, value in recipe[1].items():
        if type(key) is not str or not key.isidentifier() or len(key) > 48:
            return None
        if nested and isinstance(value, (list, tuple)):
            inner = _clean(value, redact, nested=False)
            if inner is None:
                return None
            fields[key] = inner
            size += len(key) + len(json.dumps(inner, ensure_ascii=False))
            continue
        if type(value) not in _SCALARS or type(value) is float and not math.isfinite(value):
            return None
        fields[key] = redact(value) if redact is not None and type(value) is str else value
        size += len(key) + (len(fields[key]) if type(value) is str else 24)
    return [recipe[0], fields] if size <= RECIPE_MAX_CHARS else None


def _filled(recipe, render):
    """``recipe``'s fields with each nested recipe rendered by ``render(template, **fields)``."""
    return {key: render(value[0], **value[1]) if isinstance(value, list) else value for key, value in recipe[1].items()}


def _english(template, **fields):
    return template.format(**fields) if fields else template


def attach_recipe(message, data, redact=None):
    """Carry ``data["i18n"]`` onto a stored system or error ``message`` when it is a valid recipe; no other role keeps one.

    Its ``model_text`` (``model_notice``) comes with it, filtered by ``redact`` as the text is.
    """
    recipe = clean_recipe(data.get("i18n"), redact) if message.get("role") in ("system", "error") else None
    if recipe is not None:
        message["i18n"] = recipe
    if message.get("role") in ("system", "error") and type(data.get("model_text")) is str:
        message["model_text"] = redact(data["model_text"]) if redact else data["model_text"]
    return message


def stored_recipe(message):
    """A message's valid ``i18n`` recipe if it still renders, in English, to exactly the stored ``text``, else ``None``.

    The recipe is only a view of the text: a row that was rewritten after it
    was built, or redacted differently, keeps its stored text as it is.
    """
    recipe = clean_recipe(message.get("i18n")) if isinstance(message, dict) else None
    if recipe is not None:
        try:
            if _english(recipe[0], **_filled(recipe, _english)) == message.get("text"):
                return recipe
        except (KeyError, IndexError, ValueError, AttributeError, TypeError):
            pass
    return None


def display_notice(message):
    """The text to draw for a chat message: its template in the active language, else its stored text."""
    recipe = stored_recipe(message)
    return message["text"] if recipe is None else iface_(recipe[0], **_filled(recipe, iface_))


# Write-root refusal card wording (``write_refusal_notice``; person-only, never sent to a model).
WRITE_REFUSED = n_("An agent script was refused writing in “{folder}”.")
WRITE_ALLOW_BUTTON = n_("Allow writing in {folder} for this chat")
WRITE_NON_GRANTABLE = n_("An agent script was refused writing in {folder}. Angelo never lets scripts change "
                         "hidden, startup or program files.")
WRITE_ALLOWED = n_("Agent scripts can now write in “{folder}” for this chat.")
WRITE_FOLDER_CHANGED = n_("“{folder}” moved or is no longer there, so writing wasn't allowed.")
