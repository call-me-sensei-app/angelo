# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Maintain ``locale/angelo/po/<language>.po`` from ``locale/angelo/angelo.pot``.

* ``update`` adds new template entries (empty, to be translated), keeps existing
  translations of unchanged entries and retires removed ones as obsolete ``#~``
  entries, so a refresh after the strings moved never loses work.
* ``build_arabic`` writes the build file ``po/ar.po`` (shaped, visual order)
  from the reading-order source ``src/ar.po`` that translators edit.
* ``compile_catalog`` runs the repository's own ``msgfmt`` (or gettext's) so the
  .mo the app loads can be inspected without a full build.
"""

import json
import subprocess
import sys
from pathlib import Path

from i18n import languages, po, positional, sources, validate

sys.path.insert(0, str(sources.ADDON.parent))
from angelo_agent import rtl_text  # noqa: E402

PO_DIR = sources.LOCALE_DIR / "po"
SRC_DIR = sources.LOCALE_DIR / "src"  # Reading-order source of right-to-left languages.
GLOSSARY = sources.LOCALE_DIR / "glossary.json"


def header(language, template_header, status=validate.STATUS_VALUE):
    """A catalogue header; ``status`` is the review status the catalogue already had (kept across updates)."""
    lines = [line for line in template_header.split("\n") if line and not line.startswith(("Language", "X-Angelo"))]
    lines.append(f"Language: {language.po}")
    lines.append(f"{validate.STATUS_FIELD}: {status if validate.status_ok(status) else validate.STATUS_VALUE}")
    lines.append(f"Language-Team: {language.english} ({language.native})")
    return "\n".join(lines)


def load_template():
    return po.read(str(sources.POT))


def load_glossary():
    return json.loads(GLOSSARY.read_text(encoding="utf-8")) if GLOSSARY.exists() else {}


def catalog_path(language):
    return (SRC_DIR if language.rtl else PO_DIR) / f"{language.po}.po"


def update(language, template_entries, template_header):
    """Merge the template into one language's catalogue; returns (added, retired)."""
    path = catalog_path(language)
    previous, status = {}, validate.STATUS_VALUE
    if path.exists():
        old_header, old = po.read(str(path))
        previous = {entry.key: entry for entry in old}
        status = po.header_fields(old_header).get(validate.STATUS_FIELD, status)
    merged, added = [], 0
    current = {entry.key for entry in template_entries}
    for source in template_entries:
        old = previous.get(source.key)
        translation = old.str if old else ""  # A message that comes back reuses its retired translation.
        if not translation:
            added += 1
        merged.append(po.Entry(source.id, translation, source.ctxt, comments=old.comments if old else (),
                               extracted=source.extracted))
    retired = [entry for key, entry in previous.items() if key not in current and entry.str]
    for entry in retired:
        entry.obsolete, entry.refs, entry.extracted = True, [], []
        merged.append(entry)
    path.parent.mkdir(parents=True, exist_ok=True)
    po.write(str(path), header(language, template_header, status), merged)
    return added, len(retired)


def visual(entry):
    """The Arabic build entry: placeholders survive because the shaper keeps them as left-to-right runs, and printf
    directives are numbered where the visual order reorders them (``visual_text``)."""
    return po.Entry(entry.id, visual_text(entry.str) if entry.str else "", entry.ctxt, extracted=entry.extracted)


def visual_text(logical):
    """``rtl_text.to_visual(logical)`` with its printf arguments kept: C reads unnumbered directives left to right,
    the visual order, where an Arabic sentence has them last-first ("%d faces, %.0f%% quads" is drawn "quads %.0f%%
    ،faces %d"; 2.2.0 review: the retopology report read its int as a double). Each directive is numbered in reading
    order first (``%2$d``), laid out with the line (a numbered directive is one unit as before), and the numbers are
    dropped again only when the visual order reads the arguments in order anyway. Brace fields are never numbered here:
    an Angelo message has at most one unnamed field (``validate.unnamed_fields_problem``), named and numbered fields
    are read by name or number in any order, and ``check_all`` reads each built line back (``brace_reads``)."""
    tokens = validate._format_tokens()
    order = tokens.printf_order(logical)
    if len(order) < 2:
        return rtl_text.to_visual(logical)
    laid_out = rtl_text.to_visual(tokens.number(logical, order))
    if tokens.printf_order(laid_out) == list(range(1, len(order) + 1)) and order == sorted(order):
        return tokens.number(laid_out, [None] * len(order))
    return laid_out


def printf_reads(visual):
    """The argument each printf directive of the visual line ``visual`` reads, in reading order: what a C formatter
    gives the sentence's first directive, second, … (unnumbered directives read in visual order). Independent of the
    build (``visual_text``): each directive is tagged with its visual place and the line read back with ``to_logical``."""
    tokens = validate._format_tokens()
    reads = tokens.printf_order(visual)
    if len(reads) < 2:
        return reads
    places = tokens.printf_order(rtl_text.to_logical(tokens.number(visual, list(range(1, len(reads) + 1)))))
    return [reads[place - 1] for place in places]


def brace_reads(visual):
    """The argument each positional brace field of the visual line ``visual`` reads, in reading order, as
    ``printf_reads`` does for printf: independent of the build. None when its fields can't be ordered."""
    tokens = validate._format_tokens()
    reads = tokens.brace_order(visual)
    if reads is None or len(reads) < 2:
        return reads
    places = tokens.brace_order(rtl_text.to_logical(tokens.number_braces(visual, list(range(len(reads))))))
    return None if places is None else [reads[place] for place in places]


def build_arabic():
    language = languages.BY_CODE["ar"]
    head, entries = po.read(catalog_path(language))
    out = [visual(entry) for entry in entries if not entry.obsolete]
    PO_DIR.mkdir(parents=True, exist_ok=True)
    po.write(PO_DIR / "ar.po", head + "\nX-Angelo-Form: visual order, shaped; generated from src/ar.po", out)
    return len(out)


def build_catalog_path(language):
    return PO_DIR / f"{language.po}.po"


def compile_catalog(po_path, mo_path):
    """Compile with the in-tree msgfmt when ``MSGFMT`` is given by the build, else gettext's."""
    command = [sources.MSGFMT or "msgfmt", str(po_path), str(mo_path)]
    if not sources.MSGFMT:
        command = ["msgfmt", "-o", str(mo_path), str(po_path)]
    subprocess.run(command, check=True, capture_output=True)


def stale_consumers(only=None):
    """Errors for the audited positional consumers (``positional_consumers.json``) that the shipped right-to-left build
    no longer numbers, as when a regeneration leaves the message out of the template (2.3.0 R11: three upstream reports
    became Blender's own text under the ownership rule, ``blender_text``). The other direction, a numbered entry with
    no traced formatter, is ``validate.format_problem``'s. Only active entries count, in both files: one surviving as
    ``#~`` ships nothing (msgfmt skips it). ``only``: the language codes being checked (``check de`` reads no Arabic).
    Read from the shipped tree by ``cli.py check``, not by ``check_all``, whose callers include tests on a stand-in
    template: run ``build-arabic`` first, as the check of the build itself requires."""
    issues = []
    for language in (language for language in languages.LANGUAGES if language.rtl):
        if only and language.code not in only:
            continue
        path, source = build_catalog_path(language), catalog_path(language)
        built = po.read(str(path))[1] if path.exists() else []
        active = {entry.key for entry in po.read(str(source))[1] if entry.str and not entry.obsolete} if (
            source.exists()) else set()
        numbered = {entry.key for entry in built if entry.str and not entry.obsolete and entry.key in active
                    and positional.numbered(entry.str)}
        issues += [validate.Issue("error", language.code, key, "positional_consumers.json audits a message po/ar.po "
                                  "does not number (not in the template, or no longer reordered): remove its entry, or "
                                  "restore the message")
                   for key in sorted(positional.consumers().get("angelo", set()) - numbered)]
    return issues


def check_all(only=None):
    """Validate every catalogue; returns {code: (issues, missing, translated, required)}."""
    template_header, template = load_template()
    glossary = load_glossary()
    results = {}
    for language in languages.LANGUAGES:
        if only and language.code not in only:
            continue
        path = catalog_path(language)
        if not path.exists():
            results[language.code] = ([validate.Issue("error", language.code, ("", ""), "catalogue missing")], len(template), 0, len(template))
            continue
        head, entries = po.read(str(path))
        issues, missing = validate.check_catalog(language, head, entries, template, glossary.get("terms"))
        if language.rtl:
            built_path = build_catalog_path(language)
            _, built = po.read(built_path) if built_path.exists() else ("", [])
            sources_by_key = {entry.key: entry for entry in entries if entry.str and not entry.obsolete}
            expected = {key: visual_text(entry.str) for key, entry in sources_by_key.items()}
            actual = {entry.key: entry.str for entry in built}
            for key, text in expected.items():
                if actual.get(key) != text:
                    issues.append(validate.Issue("error", language.code, key, "po/ar.po is not the visual form of src/ar.po (run build-arabic)"))
            # What ships is the visual file: its placeholders must still be the source's ("{count:,}", never "{,:count}").
            # Its printf arguments too: each directive must read, in the sentence, the argument the reading-order source
            # gives it, and as the msgid's type (a regeneration matching the build proves neither).
            for entry in built:
                if not entry.str:
                    continue
                problem = validate.format_problem(entry.id, entry.str, entry.extracted, language.code, entry.key,
                                                  generated=True)
                if problem:
                    issues.append(validate.Issue("error", language.code, entry.key, "po/ar.po: " + problem))
                elif entry.key in sources_by_key:
                    logical = sources_by_key[entry.key].str
                    wanted = validate._format_tokens().printf_order(logical)
                    read = printf_reads(entry.str)
                    if wanted != read:
                        issues.append(validate.Issue("error", language.code, entry.key, "po/ar.po printf arguments "
                                                     f"are read in the order {read}, the sentence gives them {wanted}"))
                    wanted, read = validate._format_tokens().brace_order(logical), brace_reads(entry.str)
                    if wanted != read:
                        issues.append(validate.Issue("error", language.code, entry.key, "po/ar.po brace fields "
                                                     f"are read in the order {read}, the sentence gives them {wanted}"))
        translated, required = validate.coverage(language, entries, template)
        results[language.code] = (issues, missing, translated, required)
    return results
