# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``bpy.ops.angelo.*(...)`` calls an entry states, with their keyword arguments, for ``eval_leaks`` (split from it
by the 500-line rule): a literal, ``json.dumps(<literal>)`` or a JSON object written as a string; an object argument
(a JSON ``request``) read by its keys alone, at any depth, as Sky uses it (wholesale, its fields ignored); an
argument stated as no literal (``roles=role_set``) is ``UNKNOWN``, stated but never a default. A call stating a
keyword its operator lacks raises in Blender and answers nothing (``runs``). Standard library only.
"""

import ast
import functools
import io
import json
import re
import tokenize
from pathlib import Path

from eval_leaks_values import PARSE_ERRORS

_CALL = re.compile(r"bpy\.ops\.angelo\.(\w+)\s*\(")
_KWARG = re.compile(r"(\w+)\s*=\s*(json\.dumps\(\s*(?:\[[^\]]*\]|\{[^}]*\})\s*\)|'[^']*'|\"[^\"]*\"|\{[^}]*\}|"
                    r"\[[^\]]*\]|[-+]?\d+(?:\.\d+)?|True|False)")


def _literal(node):
    """A keyword argument's value: a literal, ``json.dumps(<literal>)``, or a JSON object written as a string."""
    if (isinstance(node, ast.Call) and len(node.args) == 1 and isinstance(node.func, ast.Attribute)
            and node.func.attr == "dumps"):
        node = node.args[0]
    value = ast.literal_eval(node)
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            pass
    return value


OBJECT_VIEW = "__object__"   # Set on a call read through its object argument (a JSON request) alone.
KEYWORDS = "__keywords__"   # The keywords a call states, in either view.
OBJECTS = "__objects__"   # The keywords a call gives a JSON object (a string or json.dumps of one).
UNKNOWN = object()   # A stated argument whose value is no literal (``roles=role_set``): stated, never a default.


def _flat(arguments, objects_only=False):
    """Every argument, and each key of an object argument (a JSON ``request``, its ``place``) at any depth: an
    operator that takes the whole request as one argument states the same values. A stated argument wins; with
    ``objects_only`` the object's keys alone (Sky's ``request`` JSON replaces its fields wholesale:
    sky_ui.request_from)."""
    objects = [value for value in arguments.values() if isinstance(value, dict)]
    out = {} if objects_only else dict(arguments)
    while objects:
        for key, value in objects.pop(0).items():
            if isinstance(value, dict):
                objects.append(value)
            else:
                out.setdefault(key, value)
    return out


def calls(entry):
    """``_calls(entry)``; text read no way along the way states no call, never a stopped scan (every error: one
    entry's odd text must never hide the leaks in every entry after it; the tests pin what each form reads as)."""
    try:
        return _calls(entry)
    except Exception:   # noqa: BLE001  The scan's continuity is the contract.
        return []


def _calls(entry):
    """``[(operator, {argument: value})]`` of each ``bpy.ops.angelo.*(...)`` in ``entry``, an object argument's keys
    included (``_flat``); a call Python can't read (a prose signature) by each ``name=literal`` that reads as a
    value. A call read as Python also carries the keywords it states (``KEYWORDS``, for ``runs``)."""
    out = []
    for found in _CALL.finditer(entry):
        keywords, stated = None, []
        for end in (_close_tokens(entry, found.end()), _close(entry, found.end())):   # Python's reading first.
            if end is None:
                continue
            text = entry[found.end():end - 1]
            try:
                body = ast.parse("f(%s)" % text, mode="eval").body
            except PARSE_ERRORS:
                continue
            if isinstance(body, ast.Call):   # Anything else (a cut that parses as an expression) is no call text.
                keywords = body.keywords
                break
        arguments = {}
        if keywords is not None:
            for keyword in keywords:
                # **{...}: a literal dict's items are keywords, read as written ones are (a key it repeats keeps
                # its last value, as Python's dict does).
                pairs = _items(keyword.value) if keyword.arg is None else {keyword.arg: keyword.value}
                for name, node in pairs.items():
                    stated.append(name)
                    if name is None:
                        continue
                    try:
                        arguments[name] = _literal(node)
                    except PARSE_ERRORS:
                        arguments[name] = UNKNOWN
            if len(stated) != len(set(stated)):
                stated.append(None)   # A keyword given twice (named and unpacked): Python raises before the call.
            if any(_too_big(arguments.get(name)) for name in stated):
                stated.append(None)   # An int no float holds: RNA refuses it for any property, so the call raises.
        else:
            text = entry[found.end():_close(entry, found.end()) - 1]
            for name, raw in _KWARG.findall(text):
                raw = re.sub(r"^json\.dumps\(\s*|\s*\)$", "", raw)
                try:
                    arguments[name] = ast.literal_eval(raw)
                except PARSE_ERRORS:
                    continue
            for name in re.findall(r"(\w+)\s*=\s*[A-Za-z_]", text):   # Stated as a name (roles=role_set).
                arguments.setdefault(name, UNKNOWN)
        extra = {KEYWORDS: frozenset(stated)} if keywords is not None else {}
        extra[OBJECTS] = frozenset(name for name, value in arguments.items() if isinstance(value, dict))
        if any(isinstance(value, dict) for value in arguments.values()):
            # An object argument is the whole request (Sky uses its JSON wholesale and ignores the fields).
            out.append((found.group(1), dict(_flat(arguments, objects_only=True), **{OBJECT_VIEW: True}, **extra)))
        else:
            out.append((found.group(1), dict(_flat(arguments), **extra)))
    return out


def _too_big(value):
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    try:
        float(value)
        return False
    except OverflowError:
        return True


def _items(node):
    """``{key: value node}`` a ``**`` argument states: a literal dict's items in order (a repeated key's last value,
    a nested literal ``**{...}`` spread in); an unpacking of no literal states none it can name."""
    out = {}
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values):
            if key is None:
                out.update(_items(value))
            elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                out.pop(key.value, None)
                out[key.value] = value
            else:   # A key that is no string (or no literal): Python raises "keywords must be strings".
                out[None] = value
    return out


def _close_tokens(entry, start):
    """The index after the bracket closing a call whose arguments start at ``start``, read by Python's tokenizer (a
    bracket in any string literal, triple-quoted included, is the string's), or None where it cannot read on."""
    text = "(" + entry[start:]   # From the call's own bracket: inside it, line starts are no indentation.
    offsets = [0]
    for line in io.StringIO(text).readlines():   # The lines the tokenizer counts (at "\n" alone, never "\v").
        offsets.append(offsets[-1] + len(line))
    depth = 0
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.OP and token.string in "([{":
                depth += 1
            elif token.type == tokenize.OP and token.string in ")]}":
                depth -= 1
                if depth == 0:
                    row, column = token.end
                    return start + offsets[row - 1] + column - 1
    except (tokenize.TokenError,) + PARSE_ERRORS:
        return None
    return None


def _close(entry, start):
    """The index after the bracket closing a call whose arguments start at ``start``, by bracket depth alone (prose
    the tokenizer cannot read)."""
    depth, end = 1, start
    while end < len(entry) and depth:
        depth += {"(": 1, ")": -1}.get(entry[end], 0)
        end += 1
    return end


def operator_keywords(addon):
    """``{name: keywords}`` of each ``angelo.<name>`` operator in the add-on source at ``addon`` whose properties
    the source states (class annotations, its bases' found by name included); an operator any of whose bases is not
    found, or with no stated property, is left out (its keywords unknown)."""
    return _operators(addon)[0]


def operator_json(addon):
    """``{name: keywords}``: of the operators ``operator_keywords`` knows, the properties whose description says they
    take JSON (Sky's ``request``, Light Rig's ``subjects``)."""
    return _operators(addon)[1]


def _json_property(annotation):
    for keyword in getattr(annotation, "keywords", ()):
        if (keyword.arg == "description" and isinstance(keyword.value, ast.Constant)
                and "JSON" in str(keyword.value.value)):
            return True
    return False


@functools.lru_cache(maxsize=None)
def _operators(addon):
    classes, operators = {}, {}
    for path in sorted(Path(addon).glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            annotated = [item for item in node.body
                         if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)]
            names = {item.target.id for item in annotated}
            json_names = {item.target.id for item in annotated if _json_property(item.annotation)}
            # A base by name is looked up; one reached through a module (``shared.Fields``) is unknown, unless it is
            # Blender's own (``bpy.types.Operator``), which states no keyword.
            bases = [base.id if isinstance(base, ast.Name) else None for base in node.bases
                     if not (isinstance(base, ast.Attribute) and ast.unparse(base).startswith("bpy."))]
            classes.setdefault(node.name, (names, bases, json_names))
            for item in node.body:
                if (isinstance(item, ast.Assign) and any(getattr(t, "id", None) == "bl_idname" for t in item.targets)
                        and isinstance(item.value, ast.Constant) and str(item.value.value).startswith("angelo.")):
                    operators.setdefault(item.value.value[len("angelo."):], []).append(node.name)

    def gather(name, seen):
        if name in seen:
            return set(), set()
        if name not in classes:
            return None
        seen.add(name)
        names, bases, json_names = classes[name]
        out = (set(names), set(json_names))
        for base in bases:
            more = gather(base, seen) if base is not None else None
            if more is None:
                return None
            out[0].update(more[0])
            out[1].update(more[1])
        return out

    known, json_known = {}, {}
    for name, found in operators.items():
        gathered = gather(found[0], set()) if len(found) == 1 else None
        if gathered and gathered[0]:
            known[name], json_known[name] = frozenset(gathered[0]), frozenset(gathered[1])
    return known, json_known


def reads_objects(operator, arguments, json_keywords):
    """Whether ``operator`` reads each JSON object a call gives it as one (``OBJECTS``): only a property that takes
    JSON does; any other gets the text (Sky's city lookup refuses it)."""
    known = json_keywords.get(operator)
    return known is None or arguments.get(OBJECTS, frozenset()) <= known


def runs(operator, arguments, keywords):
    """Whether a call to ``operator`` with ``arguments`` (``calls``) runs: no keyword given twice, none its operator
    lacks (keywords unpacked from no literal are unknown and never refused); a call not read as Python, always."""
    known, stated = keywords.get(operator), arguments.get(KEYWORDS)
    if stated is not None and None in stated:   # A keyword given twice.
        return False
    return known is None or stated is None or stated <= known
