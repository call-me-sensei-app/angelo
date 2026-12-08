# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The values an entry states, for ``eval_leaks``: every number and every vector, written as a literal or as a simple
constant expression (``0.5*2``, ``sqrt(3)/2``, ``math.pi/4``, ``6/2``), so a case's graded measure is found however a
guide spells it (coordinator ruling on the review of b84e839c987, MUST-1: match values, not spellings).

An answer part may be a value or a vector:

- ``{"value": x, "tol": t}``: some number the entry states is within ``t`` of ``x``;
- ``{"vector": (a, b, ...), "tol": t, "any_order": bool}``: some vector the entry states, of the same length, matches
  it within ``t`` (one tolerance, or one per component), in any order when ``any_order`` (a box's dimensions);
- with ``"axes": ("x", "y", ...)`` (and ``"required"``, the axes that must be given): the same position assigned one
  coordinate at a time (``obj.location.x = 2.9``).

A vector is a bracketed, comma-separated run of such numbers: ``(1.0, 0.866, 0.3)``, ``[3, 0, 1]``,
``Vector((0.5, 0.5, 1))``. Standard library only.
"""

import ast
import itertools
import math
import re
import struct
import textwrap

_NUM = r"(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?"   # 1, 1.5, .866, 1e-2: one number each.
_BASIC = r"[-+−]?\s*%s(?:\s*[*/+\-]\s*%s)*" % (_NUM, _NUM)
_ATOM = r"(?:math\.)?(?:sqrt\(\s*%s\s*\)|pi|tau)|\(\s*[-+]?%s\s*\)|%s" % (_BASIC, _NUM, _NUM)   # (-2.0): a reduced sum.
_EXPR = r"[-+−]?\s*(?:%s)(?:\s*[*/+\-]\s*(?:%s))*" % (_ATOM, _ATOM)
_SCALAR = re.compile(r"(?<![\w.])%s(?![\w.])" % _EXPR)
_VECTOR = re.compile(r"[(\[]\s*(%s(?:\s*,\s*%s)+)\s*,?\s*[)\]]" % (_EXPR, _EXPR))
_BARE = re.compile(r"(?<![\w.])%s" % _NUM)
# A coordinate assigned on its own, with what it is assigned on (``tank.location.x = 3``: ``tank.location``, ``x``).
_TARGET = r"""[A-Za-z_]\w*(?:\.\w+|\[(?:'[^'\n]*'|"[^"\n]*"|[^\[\]'"\n])*\])*"""   # objects['Tank Body'], [0x1]
_ASSIGN = re.compile(r"(?:(%s)\.|\b)(x|y|z|location\[[012]\])\s*=\s*(%s)" % (_TARGET, _EXPR))
_NAMES = {"pi": math.pi, "tau": math.tau}


# Every way Python's parser refuses text: a syntax error, a null byte, a lone surrogate, nesting or a number too deep or
# too big. The scan reads that text as no code, and never stops (a scan crash would hide every leak after it).
PARSE_ERRORS = (SyntaxError, ValueError, TypeError, UnicodeError, RecursionError, MemoryError, OverflowError)


def evaluate(text):
    """A constant expression's value (numbers, + - * /, unary minus, sqrt, pi, tau), or None."""
    try:
        tree = ast.parse(text.strip().replace("−", "-").replace("math.", ""), mode="eval").body
    except PARSE_ERRORS:
        return None

    def value(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value,
                                                                                                      bool):
            try:
                return float(node.value)
            except OverflowError:   # An int too big for a float states no measure (and never stops the scan).
                return None
        if isinstance(node, ast.Name) and node.id in _NAMES:
            return _NAMES[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            inner = value(node.operand)
            return None if inner is None else (-inner if isinstance(node.op, ast.USub) else inner)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left, right = value(node.left), value(node.right)
            if left is None or right is None or (isinstance(node.op, ast.Div) and right == 0):
                return None
            return {ast.Add: left + right, ast.Sub: left - right, ast.Mult: left * right,
                    ast.Div: left / right if right else None}[type(node.op)]
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "sqrt"
                and len(node.args) == 1):
            inner = value(node.args[0])
            return math.sqrt(inner) if inner is not None and inner >= 0 else None
        return None
    return value(tree)


def reduced(entry):
    """``entry`` with each bracketed constant expression replaced by its value, outermost first, nested brackets
    included: ``2*((1-3)+5)`` reads as ``2*3.0``. A call's brackets (``sqrt(3)``, ``f(2)``) and a vector's stay."""
    changed = True
    while changed:
        changed, out, i = False, [], 0
        while i < len(entry):
            if entry[i] == "(" and not (i and (entry[i - 1].isalnum() or entry[i - 1] in "_.")):
                depth, j = 0, i
                while j < len(entry):
                    depth += {"(": 1, ")": -1}.get(entry[j], 0)
                    if depth == 0:
                        break
                    j += 1
                inner = entry[i + 1:j] if j < len(entry) else None
                value = evaluate(inner) if inner and "," not in inner else None
                if value is not None and inner.strip() != repr(value).strip("()") and not (
                        value < 0 and inner.strip() == repr(value)):
                    out.append(repr(value) if value >= 0 else "(%r)" % value)
                    i, changed = j + 1, True
                    continue
            out.append(entry[i])
            i += 1
        entry = "".join(out)
    return entry


def numbers(entry):
    """Every number ``entry`` states outside a vector or a coordinate assigned on its own: each constant expression's
    value, and each number in it (a vector's or a coordinate's own numbers are a position's, never a size on their
    own: a location's 1 is no 1 m width)."""
    outside = _ASSIGN.sub(" ", _VECTOR.sub(" ", reduced(entry)))
    found = set()
    for match in _SCALAR.finditer(outside):
        text = match.group(0)
        for candidate in (text,) + tuple(m.group(0) for m in _BARE.finditer(text)):
            result = evaluate(candidate)
            if result is not None:
                found.add(result)
    return found


def _elements(node):
    """A literal list's or tuple's elements, a starred literal one spread in (``[*('A', 'B'), 'C']``), or None."""
    out = []
    for element in node.elts:
        if isinstance(element, ast.Starred):
            if not isinstance(element.value, (ast.List, ast.Tuple)):
                return None
            inner = _elements(element.value)
            if inner is None:
                return None
            out.extend(inner)
        else:
            out.append(element)
    return out


def _index(node):
    """A subscript that is a constant whole number as Python indexes with it (``1``, ``-1``, ``0x1``, ``True``), or
    None."""
    try:
        value = ast.literal_eval(node)
    except PARSE_ERRORS:
        return None
    return int(value) if isinstance(value, int) else None


class _Fold(ast.NodeTransformer):
    """A constant subscript of a literal list or tuple replaced by its element (``['A', 'B'][0]``: ``'A'``;
    ``('A', 'B')[-1]``: ``'B'``; a starred literal spread in first); a constant index written as its value
    (``objects[0x0]``: ``objects[0]``)."""

    def visit_Subscript(self, node):
        self.generic_visit(node)
        index = _index(node.slice)
        if index is None:
            return node
        elements = _elements(node.value) if isinstance(node.value, (ast.List, ast.Tuple)) else None
        if elements is not None:
            return elements[index] if -len(elements) <= index < len(elements) else node
        node.slice = ast.Constant(index)
        return node


_SPAN = 30   # Lines one statement may span (an assignment's bracket left open across lines).


def _unfinished(error):
    """Whether a parse failed only because the text stops mid-statement (a bracket, a block, a string open)."""
    text = str(error)
    return any(sign in text for sign in ("never closed", "unexpected EOF", "expected an indented block",
                                         "unterminated triple-quoted"))


def _statements(entry):
    """``(statements, rest)``: the Python statements ``entry`` states (the whole entry, else each run of lines that
    parses, a statement spanning lines read whole) and the text of the lines that do not parse (prose)."""
    try:
        return ast.parse(entry).body, ""
    except PARSE_ERRORS:
        pass
    statements, rest, lines, start = [], [], entry.splitlines(), 0
    while start < len(lines):
        parsed, end = None, start + 1
        for end in range(start + 1, min(len(lines), start + _SPAN) + 1):
            try:
                parsed = ast.parse(textwrap.dedent("\n".join(lines[start:end]))).body
                break
            except PARSE_ERRORS as error:
                if not (isinstance(error, SyntaxError) and _unfinished(error)):
                    break
        if parsed is None:
            rest.append(lines[start])
            start += 1
        else:
            statements.extend(parsed)
            start = end
    return statements, "\n".join(rest)


def _coordinate(target):
    """``(object, axis)`` of an assignment target that is one coordinate (``tank.location.x``,
    ``objects['Tank'].location[0]``, a bare ``x``), the object as Python spells it once constants are folded (so
    ``objects[0x0]`` and ``objects[0]`` are one object), or None."""
    if isinstance(target, ast.Name) and target.id in "xyz" and len(target.id) == 1:
        return "", target.id
    if isinstance(target, ast.Attribute) and target.attr in ("x", "y", "z"):
        base, axis = target.value, target.attr
    elif (isinstance(target, ast.Subscript) and _index(target.slice) in (-3, -2, -1, 0, 1, 2)
          and isinstance(target.value, ast.Attribute) and target.value.attr == "location"):
        base, axis = target.value, "xyz"[_index(target.slice)]   # A vector's index, from either end.
    else:
        return None
    if isinstance(base, ast.Attribute) and base.attr == "location":
        base = base.value
    try:
        return ast.unparse(_Fold().visit(base)), axis
    except PARSE_ERRORS:   # A literal Python cannot write back (an int past its digit limit): no object named.
        return None


def assigned(entry, depth=0):
    """``{object: {axis: [values]}}`` of each coordinate assigned on its own (``obj.location.x = 2.9``,
    ``obj.location[0] = 3``), by what it is assigned on (a bare ``x = 3``: ``""``), so one object's coordinates are
    never read as another's, and one object spelt two ways is one. Code is read as Python; a line of prose by its
    ``x = 3``. Code a string literal quotes (an example kept as text) is read too."""
    out = {}
    statements, rest = _statements(entry)
    for statement in statements:
        for node in ast.walk(statement):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and depth < 2
                    and ("=" in node.value)):
                for target, axes in assigned(node.value, depth + 1).items():
                    for axis, found in axes.items():
                        out.setdefault(target, {}).setdefault(axis, []).extend(found)
            if isinstance(node, ast.Assign):
                try:
                    value = evaluate(reduced(ast.unparse(node.value)))
                except PARSE_ERRORS:   # An int past Python's digit limit: no measure.
                    value = None
                for target in node.targets:
                    found = _coordinate(target)
                    if found is not None and value is not None:
                        out.setdefault(found[0], {}).setdefault(found[1], []).append(value)
    for target, name, text in _ASSIGN.findall(reduced(rest)):
        if name.startswith("location["):
            target, name = (target + ".location").lstrip("."), "xyz"[int(name[9])]
        target = target[:-len("location")].rstrip(".") if target.endswith("location") else target
        value = evaluate(text)
        if value is not None:
            out.setdefault(target, {}).setdefault(name, []).append(value)
    return out


def vectors(entry):
    """Every vector ``entry`` states, as tuples of floats (an element that is no constant expression: none)."""
    out = []
    for match in _VECTOR.finditer(reduced(entry)):
        parts = [evaluate(part) for part in match.group(1).split(",")]
        if all(part is not None for part in parts):
            out.append(tuple(parts))
    return out


def _close(have, want, tol):
    tols = tol if isinstance(tol, (tuple, list)) else (tol,) * len(want)
    return all(abs(a - b) <= t for a, b, t in zip(have, want, tols))


def stated(part, entry):
    """Whether ``entry`` states the value or vector ``part`` (module docstring). Text Python refuses to read or write
    back anywhere on the way is no statement, never a stopped scan."""
    try:
        return _stated(part, entry)
    except Exception:   # noqa: BLE001  The scan's continuity is the contract (eval_leaks_calls.calls).
        return False


def _stated(part, entry):
    if "value" in part:
        return any(abs(number - part["value"]) <= part.get("tol", 1e-6) for number in numbers(entry))
    if part.get("axes"):   # A position given one coordinate at a time, on one object: each axis it gives within its
        want, tol = part["vector"], part.get("tol", 1e-6)   # tolerance, the required ones all given.
        tols = tol if isinstance(tol, (tuple, list)) else (tol,) * len(want)
        required = part.get("required", part["axes"])
        return any(all(axis in given for axis in required) and all(
            any(abs(v - w) <= t for v in given[axis]) for axis, w, t in zip(part["axes"], want, tols) if axis in given)
            for given in assigned(entry).values())
    want, tol = tuple(part["vector"]), part.get("tol", 1e-6)
    for have in vectors(entry):
        if len(have) != len(want):
            continue
        if _close(have, want, tol) or (part.get("any_order") and any(
                _close(order, want, tol) for order in itertools.permutations(have))):
            return True
    return False


def in_range(have, want):
    """Whether the number ``have`` is in ``want``'s ``{"min", "max"}``: as given (what a resolver checks) and, with
    ``"stored": "float32"``, as Blender's float keeps it; with ``"clamp": (low, high)``, as an RNA property holds it
    (Python's float, an int too big for one refused, clamped, kept as a float) alone."""
    if not isinstance(have, (int, float)) or isinstance(have, bool):
        return False
    try:
        stored = struct.unpack("f", struct.pack("f", have))[0]
    except (OverflowError, struct.error):
        stored = None
    if "clamp" in want:
        try:
            given = float(have)
        except OverflowError:
            return False
        clamped = min(max(given, want["clamp"][0]), want["clamp"][1])
        kept = [struct.unpack("f", struct.pack("f", clamped))[0]]
    elif want.get("stored") == "float32":
        if stored is None:
            return False
        kept = [have, stored]
    else:
        kept = [have]
    return all(want.get("min", value) <= value <= want.get("max", value) for value in kept)
