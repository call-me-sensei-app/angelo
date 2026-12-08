# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which C/C++ interface text is Angelo's, decided by rule rather than by a hand-kept list of files.

A message marked for translation in a C/C++ source (Blender's own extractor keywords: ``IFACE_``, ``TIP_``,
``RPT_``, ``BKE_report``...) or written as RNA interface text (``RNA_def_property_ui_text``, a struct's or
function's description, an enum item's name and description) is **Angelo's** when Blender's own catalogues do not
know it (``locale/po``: what Blender translates keeps Blender's wording) and Blender's own sources do not write it
(``BLENDER_TEXT``: the upstream text Blender's catalogues lack, generated from the upstream release branch with git
by ``extract_pot.py``). Test sources never count. Text Blender's catalogues hold only without its surrounding
whitespace (a report's trailing newline) is Angelo's under its exact runtime key (``trimmed_only``). A marked message
whose escape cannot be decoded is reported with its file and line; only the broad literal scan keeps it raw.

Why a rule: 5603da2fb20 re-extracted the template while the extractor kept C/C++ text only from the files listed in
``sources.CPP_FILES`` (and RNA text only under names containing "angelo"), so the text of every file and RNA struct
nobody had listed (editmesh_bevel_edit_facts.cc, MOD_tension.cc, the Tension and Swing Twist RNA, ...) left the
template and showed in English in all 20 languages, and about 90 more messages had never been in it. The host guard
(``test_native_translation_sources``) applies the same rule to the sources, so text a file adds is in the template
before it ships. Standard library and Blender's own extractor settings (``_bl_i18n_utils``, which import without
``bpy``).
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import po, sources

sys.path.insert(0, str(sources.ROOT / "scripts/modules"))
from _bl_i18n_utils import settings as _settings  # noqa: E402

BLENDER_TEXT = sources.LOCALE_DIR / "blender_text.json"
UPSTREAM_BRANCH = "upstream/blender-v5.3-release"   # The Blender release branch Angelo is built on.
UPSTREAM_MAIN = "upstream/main"   # Where Angelo's upstream picks come from: their text is Blender's too.
C_SUFFIXES = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".m", ".mm")
C_ROOTS = ("source", "intern")

_CLEAN = re.compile(_settings.str_clean_re).finditer
_STRINGS = r'(?:"(?:[^"\\\n]|\\.)*"\s*)+'   # One C string, or adjacent pieces joined by the compiler.
_STR = r"(%s|nullptr|NULL)" % _STRINGS
# RNA interface text, as the RNA dump finds it in the running app; a host scan of the definitions. Its context is
# the definition's (a property can carry one of its own), so the guard matches it by msgid alone.
_RNA = (
    re.compile(r"\bRNA_def_(?:property|struct)_ui_text\(\s*[^,()]+,\s*%s\s*,\s*%s\s*\)" % (_STR, _STR)),
    re.compile(r"\bRNA_def_function_ui_description\(\s*[^,()]+,\s*%s\s*\)" % _STR),
    re.compile(r"\{\s*[\w:]+(?:\s*\|\s*[\w:]+)*\s*,\s*\"[^\"\n]*\"\s*,\s*[\w:]+\s*,\s*%s\s*,\s*%s\s*\}" % (_STR, _STR)),
)
# The constructors that take a UI name and description as their last two strings (RNA_def_int(func, "x", 0, ...,
# "Window X", "Window x in pixels", ...)): the identifier, and a string default, come first (review 62c0e1f1ac2).
_CONSTRUCTOR = re.compile(r"\bRNA_def_(?:boolean|int|float|string|enum|pointer|collection)\w*\(")
# Test-only code inside a shipping file (a WITH_GTESTS block) never reaches a person (review 62c0e1f1ac2).
# The word boundary sits on the name, not after "defined(...)": ")" then a space is no boundary (review 78600c40ab4).
_TEST_BLOCK = re.compile(r"^[ \t]*#[ \t]*if(?:def[ \t]+WITH_GTESTS\b|[ \t]+defined\(WITH_GTESTS\)|[ \t]+WITH_GTESTS\b).*?^[ \t]*#[ \t]*endif",
                         re.M | re.S)
# A file is scanned with the keywords only when it names one (the keywords' leading identifiers), for speed.
_KEYWORD_NAMES = tuple(sorted({match.group(0) for keyword in _settings.PYGETTEXT_KEYWORDS
                               for match in [re.search(r"[A-Za-z_]\w*", keyword.re_expr)] if match}))
ANY = None   # The context of RNA text read from its definition: matched by msgid alone.


_ESCAPE = re.compile(r"\\(?:U[0-9A-Fa-f]{8}|u[0-9A-Fa-f]{4}|x[0-9A-Fa-f]{1,2}|[0-7]{1,3}|N\{[^}]*\}|.)", re.S)


class UndecodableEscape(ValueError):
    """A marked message's escape that cannot be decoded (``runtime(..., strict=True)``): the raw escape."""


def runtime(text, strict=False):
    """C escape text (what a literal holds between its quotes) as the string the program passes at run time:
    ``\\n`` a newline, ``\\\\n`` a backslash and an n, ``\\"`` a quote; the source's own characters kept. An escape
    that can't be decoded (a comment's ``"\\\\?\\UNC\\"``: a bare ``\\U`` with no hex digits) keeps its raw
    characters, each escape decoded on its own, so one bad escape never stops the broad scan (``_literals``).
    ``strict`` (a marked message, which the catalogues key): such an escape raises ``UndecodableEscape`` instead."""
    try:
        return text.encode("raw_unicode_escape").decode("unicode_escape")
    except (UnicodeError, ValueError):
        if strict:
            bad = next((m.group(0) for m in _ESCAPE.finditer(text) if _one_escape(m) == m.group(0)
                        and m.group(0)[1:2] in "UuxN"), text)
            raise UndecodableEscape(bad) from None
        return _ESCAPE.sub(_one_escape, text)


def _one_escape(match):
    """One escape as it decodes, or its raw characters when it can't."""
    import warnings
    raw = match.group(0)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")   # An unknown escape (``\\?``) stays as written, without a warning.
            return raw.encode("raw_unicode_escape").decode("unicode_escape")
    except (UnicodeError, ValueError):
        return raw


def clean(raw, strict=False):
    """A C string literal (or adjacent pieces) as the string it holds at run time, as the catalogues key it
    (``strict``: see ``runtime``)."""
    raw = raw.strip()
    if raw in ("nullptr", "NULL"):
        return ""
    pieces = re.findall(r'"(?:[^"\\\n]|\\.)*"', raw) or [raw]
    return runtime("".join("".join((m.group("clean") or "") for m in _CLEAN(piece)) for piece in pieces), strict)


def context(name, table):
    """A translation context as the catalogues key it: Blender's default ("", "*", NULL) is ""; a C macro through
    ``table`` (BLT_translation.hh); an unknown macro is ``ANY``."""
    if name is None:
        return ""
    name = name.strip()
    if name.startswith(('"', "'")):
        value = clean(name)
    elif name in table:
        value = table[name]
    else:
        return ANY
    return "" if value in ("", "*") else value


def contexts(root=sources.ROOT):
    """{C macro: context} of Blender's translation contexts (BLT_translation.hh); NULL is the default."""
    text = (root / "source/blender/blentranslation/BLT_translation.hh").read_text(encoding="utf-8")
    table = {name: ("" if value == "NULL" else clean(value))
             for name, value in re.findall(r"#define\s+(BLT_I18NCONTEXT_\w+)\s+(NULL|\"[^\"\n]*\")", text)}
    return table


def _constructor_texts(text, decode=None):
    """An RNA constructor's name and description (its last two strings), each through ``decode(raw, offset)``."""
    decode = decode or (lambda raw, _at: clean(raw))
    found = set()
    for match in _CONSTRUCTOR.finditer(text):
        depth, i = 1, match.end()
        while i < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
        pieces = list(re.finditer(_STRINGS, text[match.end():i - 1]))
        if len(pieces) >= 3:
            found.update(decode(piece.group(0), match.end() + piece.start()) for piece in pieces[-2:])
    return found


def messages(text, table=None, path=None, strict=True):
    """Every ``(context, msgid)`` ``text`` (one C/C++ source) marks for translation: Blender's extractor keywords with
    their contexts (``table``: ``contexts()``), and RNA text (context ``ANY``); test-only blocks left out. A marked
    message whose escape cannot be decoded raises ``ValueError`` naming ``path`` and its line (``strict``; only the
    broad scan, ``_literals``, and Blender's own upstream text keep such an escape raw)."""
    table = contexts() if table is None else table
    text = _TEST_BLOCK.sub(lambda block: "\n" * block.group(0).count("\n"), text)   # Line numbers kept.

    def marked(raw, at):
        try:
            return clean(raw, strict)
        except UndecodableEscape as error:
            raise ValueError(f"{path or '<source>'}:{text.count(chr(10), 0, at) + 1}: a marked message has an escape "
                             f"that cannot be decoded ({error.args[0]!r}); write it as the C escape it means") from None
    found = set()
    if any(name in text for name in _KEYWORD_NAMES):
        for keyword in _settings.PYGETTEXT_KEYWORDS:
            for match in keyword.re.finditer(text):
                groups = match.groupdict()
                raw = groups.get("msg_raw")
                if raw and raw not in ('""', "''") and '"' in raw:
                    ctxts = [groups[key] for key in sorted(groups) if key.startswith("ctxt_raw") and groups[key]]
                    for ctxt in ctxts or [keyword.context_override]:
                        found.add((context(ctxt, table), marked(raw, match.start())))
    if "RNA_def_" in text or "EnumPropertyItem" in text:
        texts = _constructor_texts(text, marked)
        for pattern in _RNA:
            for match in pattern.finditer(text):
                texts.update(marked(group, match.start()) for group in match.groups() if group)
        found.update((ANY, msgid) for msgid in texts)
    return {(ctxt, msgid) for ctxt, msgid in found if msgid.strip()}


def is_test(path):
    """A test source: its text never ships to a person."""
    parts = path.replace("\\", "/").split("/")
    name = parts[-1].rsplit(".", 1)[0]
    return "tests" in parts or "test" in parts or name.endswith(("_test", "_tests")) or name.startswith("test_")


def c_sources(root=sources.ROOT):
    """Repo-relative paths of every C/C++ source that ships, in a stable order."""
    out = []
    for top in C_ROOTS:
        for folder, names, files in os.walk(root / top):
            names[:] = sorted(name for name in names if not name.startswith("."))
            for name in sorted(files):
                if name.endswith(C_SUFFIXES):
                    path = os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
                    if not is_test(path):
                        out.append(path)
    return out


def catalogue_keys(root=sources.ROOT):
    """Every ``(context, msgid)`` Blender's own catalogues hold, from the two most complete (as the extractor reads
    them), the default context as ""."""
    known = set()
    for name in ("zh_HANS", "ja"):
        known.update(("" if entry.ctxt in ("", "*") else entry.ctxt, entry.id)
                     for entry in po.read(str(root / "locale/po" / f"{name}.po"))[1] if not entry.obsolete)
    return known


def catalogue_ids(root=sources.ROOT):
    """Every msgid Blender's own catalogues hold, in any context."""
    return {msgid for _, msgid in catalogue_keys(root)}


def angelos(ctxt, msgid, known, known_ids, upstream):
    """Whether ``(ctxt, msgid)`` is Angelo's: no Blender catalogue holds it in that context, and either Blender's
    catalogues hold the text only in another context (Angelo uses it in a new one: Voxel Remesh as a dialog title,
    review 62c0e1f1ac2), or only without its leading or trailing whitespace (``trimmed_only``), or Blender's own
    sources do not write it. ``ANY`` (RNA text): by msgid alone."""
    if ctxt is ANY:
        return msgid not in known_ids and (msgid not in upstream or trimmed_only(ANY, msgid, known, known_ids))
    return (ctxt, msgid) not in known and (msgid in known_ids or msgid not in upstream
                                           or trimmed_only(ctxt, msgid, known, known_ids))


def trimmed_only(ctxt, msgid, known, known_ids):
    """Whether Blender's catalogues hold the message only with its surrounding whitespace removed: its runtime key
    (``"...instead.\\n"``: a report's trailing newline) then finds no translation there, so the exact key is Angelo's to
    carry (2.3.0: ten upstream reports 2.2.0 translated, the Action slot prefix warning and "Graphics card:\\n" among
    them, fell back to English when the ownership rule read them as Blender's). Limit: RNA text is read without its
    context (``ANY``), so an upstream RNA description can qualify through a trimmed key Blender holds in another
    context; the dump's own entry then decides where it ships (the ten restored keys have no such conflict). When
    the dump omits the key, the host scan's fallback (extract_pot) writes it in the default context, where no caller
    may look it up: an inert entry, never a wrong translation."""
    bare = msgid.strip()
    if bare == msgid or not bare:
        return False
    return bare in known_ids if ctxt is ANY else (ctxt, bare) in known


def load_blender_text(path=BLENDER_TEXT):
    """The upstream text Blender's catalogues lack (``BLENDER_TEXT``), or an empty set before it is generated."""
    try:
        return set(json.loads(path.read_text(encoding="utf-8"))["msgids"])
    except FileNotFoundError:
        return set()


def angelo_c_text(root=sources.ROOT, known=None, upstream=None):
    """``{(context, msgid): [files]}`` of the C/C++ interface text that is Angelo's (``angelos``)."""
    known = catalogue_keys(root) if known is None else known
    known_ids = {msgid for _, msgid in known}
    upstream = load_blender_text() if upstream is None else upstream
    table = contexts(root)
    found = {}
    for path in c_sources(root):
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for ctxt, msgid in messages(text, table, path):
            if angelos(ctxt, msgid, known, known_ids, upstream):
                found.setdefault((ctxt, msgid), []).append(path)
    return found


# -- Generation (extract_pot.py, with git): which candidates are upstream Blender's own text.

def upstream_refs(root=sources.ROOT):
    """The upstream commits whose text is Blender's: the merge base with Blender's release branch (what Angelo is
    built on) and Blender's main (where Angelo's upstream picks come from)."""
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()
    try:
        return [git("merge-base", "HEAD", UPSTREAM_BRANCH), git("rev-parse", UPSTREAM_MAIN)]
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"blender_text: no {UPSTREAM_BRANCH} / {UPSTREAM_MAIN} to tell Blender's text from "
                         f"Angelo's (git fetch upstream): {error}") from None


def _upstream_files(root, ref):
    listing = subprocess.run(["git", "-C", str(root), "ls-tree", "-r", "--name-only", ref, "--", *C_ROOTS, "scripts"],
                             check=True, capture_output=True, text=True).stdout.split("\n")
    return [path for path in listing if path.endswith(C_SUFFIXES + (".py",))]


def upstream_text(candidates, root=sources.ROOT, refs=None):
    """``(found, refs)``: the ``candidates`` Blender's own sources at ``refs`` write, marked for translation in a C/C++
    source (the same scan) or as a whole string literal in one of its sources (RNA text a Python script defines, a
    literal the scan reads in another form)."""
    refs = refs or upstream_refs(root)
    found = set()
    for ref in refs:
        found |= _upstream_text(set(candidates) - found, root, ref)
    return found, refs


def _upstream_text(candidates, root, ref):
    found, table = set(), contexts(root)
    files = _upstream_files(root, ref)
    batch = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"], input="".join(
        f"{ref}:{path}\n" for path in files).encode(), capture_output=True, check=True).stdout
    position, spaced_candidates = 0, {}
    for msgid in candidates:
        spaced_candidates.setdefault(_spaced(msgid), set()).add(msgid)
    for path in files:   # cat-file --batch answers in the order asked.
        header_end = batch.index(b"\n", position)
        size = int(batch[position:header_end].split()[2])
        body = batch[header_end + 1:header_end + 1 + size].decode("utf-8", "replace")
        position = header_end + 1 + size + 1
        found.update(candidates & {msgid for _, msgid in messages(body, table, path, strict=False)})   # Blender's.
        literals = _literals(body, path.endswith(".py"))
        found.update(candidates & literals)
        for text in literals:   # A docstring as the RNA dump gives it and as the file writes it.
            found.update(spaced_candidates.get(_spaced(text), ()))
    return found


def written_text(candidates, root=sources.ROOT):
    """The ``candidates`` this tree's own sources write as a literal (whitespace aside): RNA text a C or Python
    definition holds. Text no source writes is generated at run time from data (a language's "Locale code: az.
    Translation progress: 100%"), never a message a person translates."""
    candidates, found, spaced = set(candidates), set(), {}
    for msgid in candidates:
        spaced.setdefault(_spaced(msgid), set()).add(msgid)
    for top in C_ROOTS + ("scripts",):
        for folder, names, files in os.walk(root / top):
            names[:] = [name for name in names if not name.startswith(".") and name != "__pycache__"]
            for name in files:
                if not name.endswith(C_SUFFIXES + (".py",)):
                    continue
                try:
                    body = (Path(folder) / name).read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                literals = _literals(body, name.endswith(".py"))
                found.update(candidates & literals)
                for text in literals:
                    found.update(spaced.get(_spaced(text), ()))
    return found


def _literals(body, python):
    """Every string a source writes: C's literals, adjacent pieces joined as the compiler joins them ("abc "
    "def" across lines); a Python file's string constants, docstrings included (a class's RNA description), and its
    quoted literals when it does not parse."""
    found = {clean(match.group(0)) for match in re.finditer(_STRINGS, body)}
    if python:
        found.update(_python_strings(body))
        found.update(re.findall(r"'((?:[^'\\\n]|\\.)*)'", body))
    return found


def _spaced(text):
    """Text with its whitespace runs as single spaces: a docstring as the RNA dump gives it and as the file writes it."""
    return " ".join(text.split())


def _python_strings(body):
    import ast
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return set()
    return {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}


def write_blender_text(msgids, refs, path=BLENDER_TEXT):
    data = {"generated_by": "scripts/angelo/i18n/extract_pot.py", "upstream": dict(zip((UPSTREAM_BRANCH, UPSTREAM_MAIN),
                                                                                         refs)),
            "note": "Text Blender's own sources write that Blender's catalogues lack: never Angelo's to translate.",
            "msgids": sorted(msgids)}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
