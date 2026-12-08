# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The interface text a registered class carries, read from the Python sources (standard library only, no ``bpy``).

Blender translates a class's label, tooltip and property text by itself, from RNA, so nothing marks them and the
bypass scanner rightly accepts them (``scan.NATIVE_CLASS_ATTRIBUTES``). They still need an entry in the template,
or they show in English in every language. Two things made that entry depend on luck:

* **The app's RNA dump never sees a Python class's tooltip.** The struct Blender registers for a Python operator,
  menu, panel or node carries no description, so ``_bl_i18n_utils`` finds none for ``bl_description``. On 2026-11-12
  103 add-on classes set one; a full extraction on the 1.1 build emitted 4 of them.
* **Where a class sets no ``bl_description``, Blender registers its docstring in its place** (``bpy_rna.cc``,
  ``bpy_property_substitutions``), and the dump takes the docstring as interface text. 41 add-on classes relied on
  that; 9 of those docstrings were notes for developers, shown as tooltips and translated into 20 languages.

So the class text is read here, from the sources, for the extraction (``extract_pot``) and for the host suite
(``test_native_translation_class_text``): every such text is in the template, and no registered class leaves its
tooltip to its docstring (a real ``bl_description``, or ``""`` for none).
"""

import ast

LABEL, DESCRIPTION, CATEGORY = "bl_label", "bl_description", "bl_category"
ATTRIBUTES = (LABEL, DESCRIPTION, CATEGORY)
PROPERTY_NAME, PROPERTY_DESCRIPTION, ITEM_NAME, ITEM_DESCRIPTION = (
    "property name", "property description", "enum item name", "enum item description")
_REGISTERS = ("bl_idname", LABEL)   # A class Blender registers assigns one of these in its body.


def _literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _assigned(node):
    """``(name, value node)`` of a plain ``name = value`` statement, else ``(None, None)``."""
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id, node.value
    return None, None


def registered(node):
    """Whether ``node`` is a class Blender registers (an operator, menu, panel, node, node tree...)."""
    return isinstance(node, ast.ClassDef) and any(_assigned(statement)[0] in _REGISTERS for statement in node.body)


def _property_text(call):
    """``[(kind, text, line)]`` of a ``...Property(...)`` call: its name, its description and its enum items'."""
    found = []
    for keyword in call.keywords:
        if keyword.arg == "name" and _literal(keyword.value):
            found.append((PROPERTY_NAME, _literal(keyword.value), keyword.value.lineno))
        elif keyword.arg == "description" and _literal(keyword.value):
            found.append((PROPERTY_DESCRIPTION, _literal(keyword.value), keyword.value.lineno))
        elif keyword.arg == "items" and isinstance(keyword.value, (ast.List, ast.Tuple)):
            for item in keyword.value.elts:
                if isinstance(item, (ast.Tuple, ast.List)) and len(item.elts) >= 3:
                    for part, kind in ((item.elts[1], ITEM_NAME), (item.elts[2], ITEM_DESCRIPTION)):
                        if _literal(part):
                            found.append((kind, _literal(part), part.lineno))
    return found


def messages(source):
    """``[(kind, text, owner, line)]``: the label, tooltip and tab of every registered class in ``source`` and the
    names, descriptions and enum items of every property it defines (``owner``: the class, or ``""`` for a property
    defined outside one). Literals only: text built at runtime goes through ``ui_text`` and is the scanner's."""
    found = []
    tree = ast.parse(source)
    owners = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for inner in ast.walk(node):
                owners.setdefault(id(inner), node.name)
            if registered(node):
                for statement in node.body:
                    name, value = _assigned(statement)
                    if name in ATTRIBUTES and _literal(value):
                        found.append((name, _literal(value), node.name, value.lineno))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            if name.endswith("Property"):
                found += [(kind, text, owners.get(id(node), ""), line) for kind, text, line in _property_text(node)]
    return found


def docstring_tooltips(source):
    """``[(class, line)]`` of the registered classes in ``source`` that set no ``bl_description`` and have a
    docstring: Blender registers that docstring as the class's tooltip."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if registered(node) and ast.get_docstring(node, clean=False) and not any(
                _assigned(statement)[0] == DESCRIPTION for statement in node.body):
            found.append((node.name, node.lineno))
    return found


def docstrings(source):
    """Every class docstring in ``source``, as written and with its indentation removed (the form the app's RNA dump
    writes for a docstring over several lines): what the dump may have taken for interface text."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ClassDef) and ast.get_docstring(node, clean=False):
            found |= {ast.get_docstring(node, clean=False), ast.get_docstring(node, clean=True)}
    return found


def tooltips(sources):
    """``{text: {origin}}`` of every ``bl_description`` in ``sources`` (``{origin: source text}``): the class text
    the app's RNA dump cannot see, which the extraction therefore takes from here."""
    found = {}
    for origin, source in sources.items():
        for kind, text, _owner, _line in messages(source):
            if kind == DESCRIPTION:
                found.setdefault(text, set()).add(origin)
    return found


def dump_artifact(msgid, origins, class_docstrings, class_tooltips):
    """Whether the app's RNA dump made ``msgid`` up from a class docstring: every origin is a class
    (``bpy.types...``), the text is a docstring of the add-on and no class states it as its tooltip."""
    return (bool(origins) and all(origin.startswith("bpy.types.") for origin in origins)
            and msgid in class_docstrings and msgid not in class_tooltips)


def _unwrapped_literal(node):
    """String value of a literal or a literal wrapped in ``n_(...)`` / ``Text(...)``."""
    if _literal(node) is not None:
        return _literal(node)
    if isinstance(node, ast.Call) and node.args:
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
        if name in ("n_", "Text"):
            return _unwrapped_literal(node.args[0])
    return None


def table_records(source, constructor):
    """``[{field: text}, ...]`` for every ``constructor(field=..., ...)`` record in ``source``.

    Pure AST: reads every platform variant of a table such as ``key_store.StoreText`` regardless of the OS
    running the extractor or tests, in source order.
    """
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
        if name != constructor:
            continue
        fields = {}
        for keyword in node.keywords:
            if keyword.arg:
                text = _unwrapped_literal(keyword.value)
                if text is not None:
                    fields[keyword.arg] = text
        if fields:
            found.append((node.lineno, node.col_offset, fields))
    found.sort(key=lambda item: (item[0], item[1]))
    return [fields for _line, _col, fields in found]


def _is_operator(node):
    """Whether ``node`` is a Blender Operator class (whose ``bl_label`` lives in the ``Operator`` context)."""
    if node.name.startswith("ANGELO_OT_"):
        return True
    for base in node.bases:
        name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
        if name == "Operator":
            return True
    return False


def _class_context(node):
    """RNA translation context of a registered class's ``bl_label``."""
    for statement in node.body:
        name, value = _assigned(statement)
        if name == "bl_translation_context" and _literal(value):
            return "" if _literal(value) == "*" else _literal(value)
    return "Operator" if _is_operator(node) else ""


def _property_call(statement):
    """``(prop_name, call)`` for an annotated or plain ``...Property(...)`` class attribute, else ``(None, None)``."""
    if (isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
            and isinstance(statement.annotation, ast.Call)):
        call, prop_name = statement.annotation, statement.target.id
    elif (isinstance(statement, ast.Assign) and len(statement.targets) == 1
          and isinstance(statement.targets[0], ast.Name) and isinstance(statement.value, ast.Call)):
        call, prop_name = statement.value, statement.targets[0].id
    else:
        return None, None
    fn = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", "")
    return (prop_name, call) if fn.endswith("Property") else (None, None)


def _resolve_variants(value, aliases, tables, seen=frozenset()):
    """Every string variant a platform-switched expression can take, or ``[]`` when not platform-switched.

    Handles references to registered platform text tables (e.g. ``saved_keys_ui.TEXT.load_label``),
    module-level aliases of them, and inline ``IfExp`` conditionals whose branches are literals/variants.
    """
    if isinstance(value, ast.Name) and value.id in aliases and value.id not in seen:
        return _resolve_variants(aliases[value.id], aliases, tables, seen | {value.id})
    if isinstance(value, ast.Attribute):
        receiver = ast.unparse(value.value)
        if receiver in tables:
            return list(dict.fromkeys(record[value.attr] for record in tables[receiver] if record.get(value.attr)))
        return []
    if isinstance(value, ast.IfExp):
        def branch(node):
            text = _unwrapped_literal(node)
            return [text] if text else _resolve_variants(node, aliases, tables, seen)
        left, right = branch(value.body), branch(value.orelse)
        return list(dict.fromkeys(left + right)) if left and right else []
    return []


def _platform_entries(addon_sources, tables):
    """``[(origin_file, owner, attr, ctxt, msgid, msg_origin)]`` for every platform-switched RNA attribute/property."""
    found = []
    receivers = tuple(tables)
    for origin, source in sorted(addon_sources.items()):
        if "bl_idname" not in source and "bl_label" not in source:
            continue
        if "else" not in source and not any(receiver in source for receiver in receivers):
            continue
        tree = ast.parse(source)
        aliases = {name: val for stmt in tree.body for name, val in (_assigned(stmt),) if name}
        for node in ast.walk(tree):
            if not registered(node):
                continue
            label_ctxt = _class_context(node)
            for statement in node.body:
                name, value = _assigned(statement)
                if name in ATTRIBUTES:
                    ctxt = label_ctxt if name == LABEL else ""
                    msg_origin = origin if name == DESCRIPTION else f"bpy.types.{node.name}"
                    for text in _resolve_variants(value, aliases, tables):
                        found.append((origin, node.name, name, ctxt, text, msg_origin))
                prop_name, call = _property_call(statement)
                if prop_name is not None:
                    prop_ctxt = ""
                    for keyword in call.keywords:
                        if keyword.arg == "translation_context" and _literal(keyword.value) is not None:
                            prop_ctxt = "" if _literal(keyword.value) in ("", "*") else _literal(keyword.value)
                    prop_owner = f"{node.name}.{prop_name}"
                    prop_origin = f"bpy.types.{prop_owner}"
                    for keyword in call.keywords:
                        if keyword.arg in ("name", "description"):
                            ctxt = prop_ctxt if keyword.arg == "name" else ""
                            for text in _resolve_variants(keyword.value, aliases, tables):
                                found.append((origin, prop_owner, keyword.arg, ctxt, text, prop_origin))
    return found


def platform_messages(addon_sources, tables):
    """``[(ctxt, msgid, origin)]`` for every platform variant of every platform-chosen RNA label, tooltip or property.

    Single-platform RNA dumps emit only the running OS's variant (so a Linux extraction drops macOS's
    ``("Operator", "Load Saved Key from Keychain")`` and never emits Windows's). Reading the registered classes
    from the sources and expanding each platform-switched expression emits every platform's variant under its
    exact RNA context and origin regardless of which OS runs ``extract_pot``.
    """
    return list(dict.fromkeys((ctxt, text, msg_origin)
                              for _file, _owner, _attr, ctxt, text, msg_origin
                              in _platform_entries(addon_sources, tables)))


def covered_attributes(addon_sources, tables):
    """``{(origin_file, owner, attr)}`` of registered class/property attributes expanded by ``platform_messages``."""
    return {(origin_file, owner, attr)
            for origin_file, owner, attr, _ctxt, _text, _msg_origin in _platform_entries(addon_sources, tables)}


def dynamic_attributes(source):
    """``[(owner, attr, expr, line)]`` of registered class attributes and property names/descriptions whose value is
    not a static literal, ``n_(...)`` call or module-level constant name (e.g. table lookups or conditionals)."""
    if "bl_idname" not in source and "bl_label" not in source:
        return []
    found = []
    tree = ast.parse(source)

    def is_static(value):
        return _unwrapped_literal(value) is not None or isinstance(value, ast.Name)

    for node in ast.walk(tree):
        if not registered(node):
            continue
        for statement in node.body:
            name, value = _assigned(statement)
            if name in ATTRIBUTES and not is_static(value):
                found.append((node.name, name, ast.unparse(value), statement.lineno))
            prop_name, call = _property_call(statement)
            if prop_name is not None:
                for keyword in call.keywords:
                    if keyword.arg in ("name", "description") and not is_static(keyword.value):
                        found.append((f"{node.name}.{prop_name}", keyword.arg,
                                      ast.unparse(keyword.value), keyword.value.lineno))
    return found
