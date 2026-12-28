# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extract Angelo's interface text into ``locale/angelo/angelo.pot`` (run INSIDE Angelo).

    Angelo --background --factory-startup --python scripts/angelo/i18n/extract_pot.py -- [--out PATH]

Uses Blender's own extractor (``_bl_i18n_utils``) so contexts are exactly what
the runtime looks up: the RNA dump (operator, panel and property names, enum
items), the Python UI scan (``text=``, ``iface_`` and friends), and the C/C++
scan (``IFACE_``, ``TIP_``, ``BKE_report``). The result is filtered to what
Angelo owns: the add-on, the startup scripts, the changed C++ files, a short
list of strings Angelo adds to Blender's own RNA (``sources.EXTRA_MSGIDS``), and,
by rule (``blender_text``), every C/C++ or RNA message that Blender's catalogues
do not know and Blender's own sources (its release branch and main, read with
git) do not write. The upstream text that rule finds is written beside the
template (``blender_text.json``) for the host guard, which runs without git.
A Python class's tooltip is read from the sources (``class_text``): the RNA
dump finds none on the struct and takes the class docstring instead, which is
dropped here.
Counted phrases (``plural_``) and chat notices (``notice``) are not Blender
spellings, so a small AST pass adds them. The output is deterministic (sorted,
source files without line numbers) so a catalogue diff shows only real changes.
"""

import argparse
import ast
import os
import re
import sys
import time
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent))

from _bl_i18n_utils import bl_extract_messages as extractor, settings as settings_i18n, utils  # noqa: E402
from i18n import blender_text, class_text, po, scan, sources  # noqa: E402

SOURCE_PREFIX = ":src: "
ANGELO_RNA = re.compile(r"(?i)angelo")
PLURAL_CONTEXTS = ("zero", "one", "two", "few", "many", "other")


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(sources.POT))
    parser.add_argument("--source-dir", default=str(sources.ROOT))
    return parser.parse_args(argv)


def angelo_c_files():
    """C++ files that differ from Blender's own: the list lives in ``sources.CPP_FILES``."""
    return {path.relative_to(sources.ROOT).as_posix() for path in sources.CPP_FILES}


def owned(source_comment):
    """Does this ``#. :src:`` comment point at Angelo-owned code?"""
    location = source_comment.split(SOURCE_PREFIX, 1)[-1]
    path = normalize_source(location)
    path = "angelo_agent/" + path.split("angelo_agent/", 1)[1] if "angelo_agent/" in path else path
    if "angelo_agent/" in path or "angelo_default_layout" in path or "_console_angelo" in path:
        return True
    if path in angelo_c_files() or path in sources.SHARED_PYTHON_FILES:
        return True
    return bool(ANGELO_RNA.search(location)) and ("bpy.types" in location or "Angelo" in location)


def normalize_source(location):
    """A source location without line numbers or machine paths: ``angelo_agent/ui.py``, ``scripts/startup/...``."""
    location = re.sub(r":\d+$", "", location)
    for marker in ("scripts/addons_core/", "scripts/"):
        if marker in location:
            tail = location.split(marker, 1)[1]
            return tail if marker.endswith("addons_core/") else marker + tail
    return location


def blender_reference(root):
    """Every msgid Blender's own catalogues translate, from the two most complete ones."""
    return blender_text.catalogue_ids(root)


def startup_docstrings(root):
    """The class docstrings of Blender's startup UI scripts, whitespace aside: developer text the RNA dump takes for
    a panel's tooltip, never interface text (review 62c0e1f1ac2)."""
    found = set()
    for path in (root / "scripts/startup").rglob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError, UnicodeDecodeError):
            continue
        found.update(blender_text._spaced(doc) for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
                     for doc in [ast.get_docstring(node, clean=False)] if doc)
    return found


def rule_source(location):
    """A message source the ownership rule reads (``blender_text``): a shipping C/C++ file, or an RNA definition."""
    path = normalize_source(location)
    if path.startswith("bpy.types") or location.startswith("bpy.types"):
        return True
    return path.endswith(blender_text.C_SUFFIXES) and not blender_text.is_test(path)


def operator_property_messages():
    """(ctxt, msgid, source) for the properties of Angelo's operators: names, descriptions and enum items.

    Blender's RNA dump does not reach a Python operator's properties (they live on its OperatorProperties
    struct, which it walks only for C operators), yet a dialog draws them and Blender translates them there.
    """
    found = []
    for name in dir(bpy.types):
        if not name.startswith("ANGELO_OT_"):
            continue
        try:
            properties = getattr(bpy.ops.angelo, name[len("ANGELO_OT_"):]).get_rna_type().properties
        except (AttributeError, KeyError, RuntimeError):
            continue
        for prop in properties:
            if prop.identifier == "rna_type":
                continue
            origin = f"bpy.types.{name}.{prop.identifier}"
            ctxt = "" if prop.translation_context in ("", "*") else prop.translation_context
            if prop.name and prop.name != prop.identifier:
                found.append((ctxt, prop.name, origin))
            if prop.description:
                found.append(("", prop.description, origin))
            for item in (prop.enum_items if prop.type == 'ENUM' else ()):
                if item.name and item.name != item.identifier:
                    found.append((ctxt, item.name, f"{origin}:'{item.identifier}'"))
                if item.description:
                    found.append(("", item.description, f"{origin}:'{item.identifier}'"))
    return found


def _addon_py_files(addon_dir):
    return sorted(p for p in addon_dir.rglob("*.py") if "__pycache__" not in p.parts)


def _mod_key(path, addon_dir):
    rel = path.relative_to(addon_dir)
    return path.stem if len(rel.parts) == 1 else rel.with_suffix("").as_posix()


def python_literals(root):
    """``(lookup_only, literals)``, each {normalized source: {string}}: literals a Python source uses only as lookup
    keys (``scan.literal_roles``), and every string literal it contains."""
    lookup_only, literals = {}, {}
    files = _addon_py_files(root / "scripts/addons_core/angelo_agent")
    files += [root / name for name in sources.STARTUP_FILES + sources.SHARED_PYTHON_FILES]
    for path in files:
        if path.exists():
            source, name = path.read_text(encoding="utf-8"), normalize_source(str(path))
            lookups, others = scan.literal_roles(source)
            lookup_only[name], literals[name] = lookups, lookups | others
    return lookup_only, literals


def blender_extractor_artifact(msgid, origins, lookup_only, literals):
    """True for a message Blender's Python extractor made up rather than found.

    It walks every literal inside a translated argument, so ``text=record["name"]`` gives it "name", and it joins
    the literals of one argument, so ``report(..., result.get("error") or rpt_("Nothing"))`` gives "errorNothing".
    A message from Python sources only is real when one of them contains it as a literal that is not only a key.
    """
    python = [origin for origin in origins if origin in literals]
    if not python or len(python) != len(origins):
        return False
    return not any(msgid in literals[origin] and msgid not in lookup_only[origin] for origin in python)


def literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def plural_and_notice_messages(paths):
    """(ctxt, msgid, source) for ``plural_`` families, ``notice`` templates and the wrappers only Angelo knows
    (``scan.ANGELO_ONLY_WRAPPERS``): text the Blender extractor cannot see, in every module."""
    found = []
    for path in paths:
        relative = normalize_source(path.relative_to(sources.ROOT).as_posix())
        source = path.read_text(encoding="utf-8")
        found += [(ctxt, msgid, relative) for ctxt, msgid in scan.angelo_only_messages(source)]
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name == "notice" and node.args and literal(node.args[0]):
                found.append(("", literal(node.args[0]), relative))
            elif name == "plural_" and len(node.args) >= 3 and literal(node.args[1]) and literal(node.args[2]):
                one, other = literal(node.args[1]), literal(node.args[2])
                found.append(("plural:one", one, relative))
                found += [("plural:" + category, other, relative) for category in PLURAL_CONTEXTS if category != "one"]
    return found


def main():
    args = parse_args()
    root = Path(args.source_dir)
    settings = settings_i18n.I18nSettings()
    settings.load(None)
    settings.SOURCE_DIR = str(root)
    pot = utils.I18nMessages.gen_empty_messages(settings.PARSER_TEMPLATE_ID, "Angelo 1.0", "", time.gmtime(),
                                                settings=settings)
    msgs = pot.msgs
    reports = extractor._gen_reports(None)

    import addon_utils
    # Register every UI/deferred operator even under --background so the RNA dump and operator_property_messages()
    # see every add-on class (otherwise BG_SKIP_DEFERRED drops ~1,000 operator properties).
    os.environ["ANGELO_EAGER_REGISTER"] = "1"
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    bundled = Path(os.path.realpath(Path(bpy.utils.system_resource('SCRIPTS')) / "addons_core/angelo_agent"))
    if bundled != (root / "scripts/addons_core/angelo_agent").resolve():
        print(f"warning: the app's add-on is {bundled}, not this checkout's; operator and property text comes from it")
    extractor.dump_rna_messages(msgs, reports, settings)
    operator_properties = operator_property_messages()
    # Python text comes from this checkout (``--source-dir``), not from whatever the app bundled, so the
    # template always matches the sources it is committed with; the RNA dump above needs the app's add-on,
    # which must therefore be this checkout's (a development app links it).
    # Blender's extractor reads the UI modules (it also takes literals of UI-looking calls, which elsewhere are
    # data: ``label(record["name"])``); every other module contributes only what it explicitly marks.
    addon_dir = root / "scripts/addons_core/angelo_agent"
    addon = _addon_py_files(addon_dir)
    files = [path for path in addon if _mod_key(path, addon_dir) in sources.UI_MODULES]
    files += [root / name for name in sources.STARTUP_FILES + sources.SHARED_PYTHON_FILES]
    extractor.dump_py_messages_from_files(msgs, reports, [str(f) for f in files if f.exists()], settings)
    extractor.dump_src_messages(msgs, reports, settings)

    artifacts = []
    entries = {}
    known = blender_text.catalogue_keys(root)   # Blender's catalogues by (context, msgid), the default as "".
    blender_msgids = {msgid for _, msgid in known}
    cpp_files = angelo_c_files() | set(sources.SHARED_PYTHON_FILES)
    lookup_only, literals = python_literals(root)
    addon_sources = {"angelo_agent/" + path.relative_to(addon_dir).as_posix(): path.read_text(encoding="utf-8") for path in addon}
    class_tooltips = class_text.tooltips(addon_sources)
    class_docstrings = set().union(*(class_text.docstrings(source) for source in addon_sources.values()))
    # Each message as the catalogues key it: one spelling of the default context (""), and a C/C++ source's escape
    # text as the string it passes at run time ("\\n" a newline, review 62c0e1f1ac2).
    found = []
    for (ctxt, msgid), message in msgs.items():
        if not msgid:
            continue
        locations = [c.split(SOURCE_PREFIX, 1)[1] for c in message.comment_lines if SOURCE_PREFIX in c]
        ctxt = "" if ctxt in (settings.DEFAULT_CONTEXT, "*", None) else ctxt
        if locations and all(normalize_source(c).endswith(blender_text.C_SUFFIXES) for c in locations):
            try:   # A marked message: an escape that cannot be decoded is reported where it is written.
                msgid = blender_text.runtime(msgid, strict=True)
            except blender_text.UndecodableEscape as error:
                raise SystemExit(f"extract_pot: {', '.join(locations[:3])}: a marked message has an escape that "
                                 f"cannot be decoded ({error.args[0]!r}): {msgid[:80]!r}") from None
        found.append((ctxt, msgid, message, locations))
    # The ownership rule (blender_text.angelos): no Blender catalogue holds (context, msgid), and Blender's catalogues
    # hold the text only in another context or Blender's own sources do not write it. The candidates are the dump's
    # and the host scan's (the guard's), so the upstream list covers both and the guard and this template agree.
    host = blender_text.angelo_c_text(root, known, set())
    candidates = {(ctxt, msgid): locations for ctxt, msgid, _, locations in found
                  if (ctxt, msgid) not in known and locations and all(rule_source(c) for c in locations)}
    upstream, refs = blender_text.upstream_text({msgid for _, msgid in candidates} | {m for _, m in host}, root)
    sidecar = blender_text.BLENDER_TEXT if Path(args.out).resolve() == sources.POT.resolve() else Path(
        args.out + ".blender_text.json")   # A scratch extraction never rewrites the tracked pair (review 62c0e1f1ac2).
    # Only text no Blender catalogue holds in any context: text a catalogue holds elsewhere is already decided by
    # its catalogue (Angelo's in a new context), and the guard reads this list as "Blender's, untranslated"
    # (review 78600c40ab4: Voxel Remesh, Load Factory Preferences).
    blender_text.write_blender_text(upstream - blender_msgids, refs, sidecar)
    # C/C++ text only where the host scan reads it too (test-only WITH_GTESTS blocks left out); RNA text only where a
    # source writes it (text generated from data, "Locale code: az. ...", is no message) and never a startup
    # panel's docstring (developer text the dump takes for a tooltip).
    host_ids = {msgid for _, msgid in host} | {msgid for ctxt, msgid in host if ctxt is None}
    rna_only = {key[1] for key, locations in candidates.items()
                if all(location.startswith("bpy.types") for location in locations)}
    written = blender_text.written_text(rna_only, root)
    panel_docs = startup_docstrings(root)
    rule = {key for key, locations in candidates.items()
            if blender_text.angelos(key[0], key[1], known, blender_msgids, upstream)
            and (key[1] in written and blender_text._spaced(key[1]) not in panel_docs
                 if key[1] in rna_only else key[1] in host_ids)}
    for ctxt, msgid, message, locations in found:
        keep = [c for c in locations if owned(SOURCE_PREFIX + c) or (ctxt, msgid) in rule]
        # Blender's C++ files are mostly Blender's own text: keep only what Blender's catalogues do not hold in
        # this context (a dialog title Blender has only as an operator name is Angelo's to translate).
        if keep and all(normalize_source(s) in cpp_files for s in keep) and (ctxt, msgid) in known:
            continue
        origins = {normalize_source(s) for s in keep}
        if keep and blender_extractor_artifact(msgid, origins, lookup_only, literals):
            artifacts.append(msgid)
            continue
        if class_text.dump_artifact(msgid, origins, class_docstrings, class_tooltips):
            continue   # A class docstring the dump took for a tooltip: never interface text.
        if keep:
            entries[(ctxt, msgid)] = origins
    for path in addon:
        mkey = _mod_key(path, addon_dir)
        if mkey not in sources.UI_MODULES and mkey not in sources.MODEL_FACING:
            source = path.read_text(encoding="utf-8")
            rel_origin = "angelo_agent/" + path.relative_to(addon_dir).as_posix()
            contexts = scan.explicit_contexts(source)
            for msgid, line, wrapper in scan.scan(source, rel_origin, net=False)[1]:
                if wrapper not in ("plural_", "notice"):  # Those two carry their own contexts (below).
                    ctxt = "Operator" if wrapper == "operator" else contexts.get((line, msgid), "")
                    entries.setdefault((ctxt, msgid), set()).add(rel_origin)
    for ctxt, msgid, origin in operator_properties:
        entries.setdefault((ctxt, msgid), set()).add(origin)
    for msgid, origins in class_tooltips.items():   # What the RNA dump cannot see on a Python class.
        if msgid not in blender_msgids:
            entries.setdefault(("", msgid), set()).update(origins)
    for ctxt, msgid, origin in sources.extra_msgids(root):
        entries.setdefault((ctxt, msgid), set()).add(origin)
    present = {msgid for _, msgid in entries}
    for (ctxt, msgid), files in host.items():   # Angelo's C/C++ text the dump did not reach (a build left it out).
        if not blender_text.angelos(ctxt, msgid, known, blender_msgids, upstream):
            continue
        if (ctxt is None and msgid not in present) or (ctxt is not None and (ctxt, msgid) not in entries):
            entries[(ctxt or "", msgid)] = set(files)
    repo_files = _addon_py_files(sources.ADDON) + [sources.ROOT / f for f in sources.STARTUP_FILES]
    for ctxt, msgid, origin in plural_and_notice_messages(repo_files):
        entries.setdefault((ctxt, msgid), set()).add(origin)

    header = "\n".join([
        "Project-Id-Version: Angelo 1.0",
        "Report-Msgid-Bugs-To: ",
        "Language: \n",
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=UTF-8",
        "Content-Transfer-Encoding: 8bit",
        "X-Generator: scripts/angelo/i18n/extract_pot.py",
    ])
    result = [po.Entry(msgid, "", ctxt, extracted=[f"src: {s}" for s in sorted(origins)])
              for (ctxt, msgid), origins in sorted(entries.items(), key=lambda kv: (kv[0][1].lower(), kv[0][0]))]
    po.write(args.out, header, result)
    for msgid in sorted(set(artifacts)):
        print(f"skipped (not a literal in its sources): {msgid[:100]!r}")
    print(f"Angelo POT: {len(result)} messages -> {args.out}")


if __name__ == "__main__":
    main()
