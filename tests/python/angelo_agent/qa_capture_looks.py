# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A run in German proves German only if its pictures were drawn in German: the runner's capture-look check.

2.2.0 (orchestrator, from ref-attach's audit): about 70 GUI suites set ``view.language = "en_US"`` themselves, so their
German and Arabic runs drew English and passed. ``test_native_gui_look_pin`` stops new direct assignments (``qa_look``
is the way); this check proves each language run's pictures.

Which runs: a window suite whose run names a language. The caller names it for every window suite with
``run_native_suites.py --language ID`` (or ``ANGELO_QA_LANGUAGE``); a variant names it for its own runs
(``Variant.language``, else an env value that is a language id). Ids are the app's own (``KNOWN``: the shipped
catalogue's ``locale/angelo/po`` stems plus ``en_US``, such as ``ar``, ``de``, ``zh_HANS``, ``pt_BR``); a region form
such as ``de_DE`` or ``ar_EG`` is read as its language. Runs that name none are not checked.

How: ``run_native_suites`` starts ``install`` in the suite's process before its script (``start_line``, its own
``--python-expr`` after the stale-frame watch's). With the caller's language it first turns that language on, as the
person's preference would; then it records every ``bpy.ops.screen.screenshot`` / ``screenshot_area`` call with the
language it was drawn in (translation off is English) and the UI scale, to ``capture-looks.jsonl`` in the suite's QA
folder. After the run, ``reasons`` fails the suite for each capture drawn in another language than expected: the one
its file name names (``-de``, ``_ar_EG``, ``-zh_HANS``, ``-arabic``), else the run's. A suite that captures several
languages in one run names each in its file names. Pictures saved another way (a GPU read-back) are not recorded and
not judged. A record line that cannot be read (a process killed mid-write) is a reason, never a crash of the runner.
"""

import json
import os
import re
import time
from pathlib import Path

ENV = "ANGELO_QA_EXPECT_LANGUAGE"   # Set by the runner in the suite's process: the language its pictures must be in.
CALLER_ENV = "ANGELO_QA_LANGUAGE"   # The caller's language for every window suite (``--language``).
LOG = "capture-looks.jsonl"
RECORDED = ("screenshot", "screenshot_area")
CATALOGUE = Path(__file__).resolve().parents[3] / "locale/angelo/po"
ENGLISH = {"en", "en_US", "en_GB"}
REGION = re.compile(r"(?<![A-Za-z])([a-z]{2,3})_([A-Z]{2}|HAN[ST]|Han[st])(?![A-Za-z])")
# File-name tags beyond the app's ids: bare codes that are no English word (it, id, hi … are words: "make-it" names
# no language), and language names.
NAMES = {"english": "en", "german": "de", "arabic": "ar", "japanese": "ja", "french": "fr", "spanish": "es",
         "russian": "ru", "korean": "ko", "swedish": "sv", "dutch": "nl", "polish": "pl", "turkish": "tr",
         "portuguese": "pt", "italian": "it", "thai": "th", "vietnamese": "vi", "hindi": "hi", "indonesian": "id"}
WORDS = {"it", "id", "hi"}


def known():
    """The app's own language ids: the shipped catalogue's stems and English."""
    return {path.stem for path in CATALOGUE.glob("*.po")} | {"en_US"}


def normalize(value, ids=None):
    """The id a language value means, in one spelling ("en", "de", "zh_HANS", "pt_BR"), or "" for no language."""
    ids = known() if ids is None else ids
    value = str(value or "").strip()
    if value in ENGLISH:
        return "en"
    if value in ids:
        return value
    found = REGION.fullmatch(value)
    if found:
        whole = "%s_%s" % (found.group(1), found.group(2).upper())
        return whole if whole in ids else ("en" if found.group(1) == "en" else found.group(1))
    return ""


def variant_language(variant, ids=None):
    """The language id a variant runs in, or "" when it names none."""
    if variant is None:
        return ""
    ids = known() if ids is None else ids
    for value in [getattr(variant, "language", "")] + [value for _, value in variant.env]:
        if (language := normalize(value, ids)):
            return language
    return ""


def named_language(filename, ids=None):
    """The language a capture's file name names, normalized, or None."""
    ids = known() if ids is None else ids
    stem = Path(str(filename)).name.rsplit(".", 1)[0]
    found = REGION.search(stem)
    if found:
        return normalize(found.group(0), ids)
    tags = []
    for part in re.split(r"[-.@ ]+|_(?![A-Z])", stem):
        if part.lower() in NAMES:
            tags.append(NAMES[part.lower()])
        elif part in ids and part not in WORDS or part == "en":
            tags.append(normalize(part, ids))
    return tags[-1] if tags else None


def drawn_language(entry, ids=None):
    if not entry.get("translate"):
        return "en"
    return normalize(entry.get("language"), ids) or "?"


def reasons(qa_dir, expected):
    """The suite's failure reasons: one per capture drawn in another language than expected, one per unreadable line."""
    path = Path(qa_dir) / LOG
    if not expected or not path.is_file():
        return []
    ids, found = known(), []
    expected = normalize(expected, ids) or expected
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            found.append("%s line %d unreadable (the process ended mid-write?): its capture is unjudged"
                         % (LOG, number))
            continue
        name = Path(entry.get("filepath") or "").name or "(a capture with no file path)"
        want = named_language(name, ids) or expected
        drawn = drawn_language(entry, ids)
        if drawn != want:
            found.append("capture %s drawn in %s (%s), expected %s: set the look through qa_look, never a fixed "
                         "language, or name the capture's language in its file name"
                         % (name, drawn, entry.get("language"), want))
    return found


def start_line(folder, apply=""):
    """One line of Python that installs the recorder in a suite's process (``run_native_suites.build_command``);
    ``apply``: the caller's language, turned on first."""
    return ("import sys; sys.path.insert(0, %r); import qa_capture_looks; qa_capture_looks.install(%r)"
            % (str(folder), apply))


# -- in the app ----------------------------------------------------------------------------------------------------
def _record(name, kwargs):
    out = os.environ.get("ANGELO_QA_DIR")
    if not out:
        return
    try:
        import bpy
        view = bpy.context.preferences.view
        entry = {"op": name, "filepath": str(kwargs.get("filepath", "")), "language": view.language,
                 "translate": bool(view.use_translate_interface), "ui_scale": round(float(view.ui_scale), 3),
                 "time": time.time()}
        with open(Path(out) / LOG, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")
    except Exception as error:  # noqa: BLE001  Evidence only: never a reason for the suite's own step to fail.
        print("qa_capture_looks: capture look not recorded: %s" % error)


class _RecordedOp:
    """The operator, recording the look first; everything else (poll, idname …) forwards unchanged."""

    def __init__(self, name, op):
        self._name, self._op = name, op

    def __call__(self, *args, **kwargs):
        _record(self._name, kwargs)
        return self._op(*args, **kwargs)

    def __getattr__(self, attribute):
        return getattr(self._op, attribute)


class _Screen:
    def __init__(self, sub):
        self._sub = sub

    def __getattr__(self, name):
        op = getattr(self._sub, name)
        return _RecordedOp(name, op) if name in RECORDED else op

    def __dir__(self):
        return dir(self._sub)


def interface_language(value, offered, ids=None):
    """The interface language Blender offers for a caller's language value (``offered``: the ids of
    ``PreferencesView.language``): the value itself when offered, else the offered id of the same language (the app's
    ``de`` is Blender's ``de_DE``, ``ar`` its ``ar_EG``); English is ``en_US``; "" when Blender offers none.
    2.2.0: ``--language de`` set ``view.language = "de"`` and every suite of the run stopped at its first line."""
    ids = known() if ids is None else ids
    if value in offered:
        return value
    want = normalize(value, ids)
    if want == "en":
        return "en_US"
    return next((item for item in offered if item != "DEFAULT" and normalize(item, ids) == want), "") if want else ""


def install(apply=""):
    import bpy
    if apply:   # The caller's language, as the person's own preference: on before the suite's script starts.
        import qa_look
        offered = [item.identifier for item in bpy.types.PreferencesView.bl_rna.properties["language"].enum_items]
        language = interface_language(apply, offered)
        if not language:
            raise RuntimeError("Blender offers no interface language for %r" % apply)
        qa_look.apply(language=language)
    if not isinstance(bpy.ops.screen, _Screen):
        bpy.ops.screen = _Screen(bpy.ops.screen)
