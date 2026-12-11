# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every conversion of a Python number into a native pointer is classified (doc/angelo/script_confinement.rst,
"Native code").

Entries that read Blender data take the objects themselves, checked by RNA. This inventory records each
number-to-pointer conversion in Blender's and Cycles' C and C++, with the reason it can accept a number.
A new or removed site requires review. No bundled caller passes `as_pointer()` to the RNA entries.
The native ctypes checks are covered by test_blender_native_access. Reads sources and needs no dependencies.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import unittest
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCES = ("source", "intern")
SUFFIXES = {".c", ".C", ".cc", ".cpp", ".cxx", ".h", ".H", ".hh", ".hpp", ".hxx", ".mm"}

PYTHON_INTERNAL = "source/blender/python/intern/"
# (File, enclosing function, conversion) -> reason. Expressions distinguish sites in the same function.
CLASSIFIED = {
    ("source/blender/python/generic/py_capi_utils.cc",
     "PyC_RunString_AsIntPtr", "PyLong_AsVoidPtr(retval)"):
        "Value of an expression C itself runs, outside the Python argument boundary.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_made.cc", "held_by", "PyLong_AsVoidPtr(fileno)"):
        "Compares a descriptor number with the holder's current descriptor.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_made.cc", "note_made", "PyLong_AsVoidPtr(value)"):
        "Records a Windows kernel handle returned by an approved maker.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_made.cc", "maker_call", "PyLong_AsVoidPtr(first)"):
        "Transfers ownership of the Windows kernel handle to the descriptor.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_made.cc", "note_made_socket_pair", "PyLong_AsVoidPtr(number)"):
        "Tracks the Windows socket handle returned by the maker while the socket holds it.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_made.cc", "socket_detach", "PyLong_AsVoidPtr(number)"):
        "Keeps track of the Windows socket handle when its Python holder detaches.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_wrap_handles.cc", "judge_handle", "PyLong_AsVoidPtr(indexed)"):
        "Judges which file a Windows kernel handle has open.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_wrap_handles.cc", "handle_call", "PyLong_AsVoidPtr(closed)"):
        "Forgets the Windows kernel handle on successful close.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_pointers.cc", "BPY_angelo_guard_data_arg", "PyLong_AsVoidPtr(value)"):
        "Legacy numeric input is accepted only outside a confined script.",
    (PYTHON_INTERNAL + "bpy_angelo_guard_confine_wrap_address.cc", "number_of", "PyLong_AsVoidPtr(value)"):
        "A confined script must have been handed the view or wait and it must still be live.",
}

NUMERIC_CALL = re.compile(r"\b(?:PyArg_Parse\w*|PyLong_As(?:VoidPtr|UnsignedLongLong|Ssize_t|LongLong))\b")
WORD = re.compile(r"[A-Za-z_]\w*")
LOCATION = re.compile(r"[A-Za-z_]\w*(?:(?:\.|->)[A-Za-z_]\w*|\[\w+\])*")
CPP_TOKEN = re.compile(
    r'(?P<comment>/\*.*?\*/|//[^\n]*)|R"(?P<delimiter>[^ ()\\\t\r\n]{0,16})\(.*?\)(?P=delimiter)"'
    r'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\\n])+'|[A-Za-z_]\w*|::|->|==|!=|<=|>=|&&|\S''',
    re.S,
)
FORMAT_UNIT = re.compile(r"e[st]#?|[szyuZw][#*]?|O[!&]?|[A-Za-z]")
INT_CASTS = {"uintptr_t", "intptr_t"}
GROUP_ENDS = {"(": ")", "[": "]", "{": "}"}
CONTROL_WORDS = {"if", "else", "for", "while", "switch", "catch", "requires", "constexpr", "consteval"}
FUNCTION_QUALIFIERS = {"const", "volatile", "noexcept", "override", "final", "&", "&&"}


def code_lines(text):
    """The text without comments (block and line), keeping line breaks."""
    text = re.sub(r"/\*.*?\*/", lambda match: "\n" * match.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def matching_groups(tokens):
    openings = {end: [] for end in GROUP_ENDS.values()}
    ends = {}
    for i, token in enumerate(tokens):
        if token in GROUP_ENDS:
            openings[GROUP_ENDS[token]].append(i)
        elif token in openings and openings[token]:
            start = openings[token].pop()
            ends[start] = i
            ends[i] = start
    return ends


def function_name(tokens, groups, brace):
    """Recognize a named C/C++ function before an opening brace."""
    i = brace - 1
    while i >= 0 and tokens[i] in FUNCTION_QUALIFIERS:
        i -= 1
    if i not in groups or tokens[i] != ")" or groups[i] == 0:
        return None
    end = groups[i]
    start = end - 1
    if not WORD.fullmatch(tokens[start]) or tokens[start] in CONTROL_WORDS:
        return None
    while start >= 2 and tokens[start - 1] == "::" and WORD.fullmatch(tokens[start - 2]):
        start -= 2
    return "".join(tokens[start:end])


def arguments(tokens, groups, opening):
    """Split a call's arguments, skipping nested expressions."""
    end = groups[opening]
    start = opening + 1
    i = start
    while i < end:
        token = tokens[i]
        if token in GROUP_ENDS and i in groups:
            i = groups[i]
        elif token == ",":
            yield tokens[start:i]
            start = i + 1
        i += 1
    yield tokens[start:end]


def parsed_numbers(tokens, groups, call):
    args = list(arguments(tokens, groups, call + 1))
    fmt_index = 2 if "AndKeywords" in tokens[call] else 1
    if len(args) <= fmt_index:
        return
    literals = args[fmt_index]
    if not literals or not all(part.startswith('"') for part in literals):
        return
    fmt = re.split(r"[:;]", "".join(part[1:-1] for part in literals), maxsplit=1)[0]
    output = 4 if fmt_index == 2 else 2
    for unit in FORMAT_UNIT.findall(fmt):
        if output >= len(args):
            break
        arg = args[output]
        if unit in {"K", "k", "n"} and arg and arg[0] == "&" and LOCATION.fullmatch("".join(arg[1:])):
            yield f'{tokens[call]}("{fmt}") {"".join(arg)}', tuple(arg[1:])
        if unit in {"es#", "et#"}:
            output += 3
        elif unit in {"es", "et", "O!", "O&"} or unit.endswith("#"):
            output += 2
        else:
            output += 1


def pointer_type(tokens):
    """Recognize a type spelled with '*', including qualified names and template arguments."""
    while tokens and tokens[-1] in {"const", "volatile"}:
        tokens = tokens[:-1]
    return (len(tokens) > 1 and tokens[-1] == "*" and
            all(WORD.fullmatch(token) or token in {"::", "<", ">", ",", "*"}
                or token.isdecimal() for token in tokens))


def operand_end(tokens, groups, start):
    if tokens[start] == "(":
        close = groups.get(start, start)
        if close == start + 2 and tokens[start + 1] in INT_CASTS and close + 1 < len(tokens):
            return operand_end(tokens, groups, close + 1)
        return close + 1
    end = start + 1
    while end + 1 < len(tokens):
        if tokens[end] in {".", "->", "::"}:
            end += 2
        elif tokens[end] == "[" and end in groups:
            end = groups[end] + 1
        else:
            break
    return groups[end] + 1 if end in groups and tokens[end] == "(" else end


def pointer_casts(tokens, groups, start, end):
    """Yield a pointer cast and the span of its operand."""
    for i in range(start, end - 1):
        if tokens[i] == "reinterpret_cast" and tokens[i + 1] == "<":
            depth = 1
            for close in range(i + 2, end):
                depth += (tokens[close] == "<") - (tokens[close] == ">")
                if depth == 0:
                    break
            else:
                continue
            opening = close + 1
            if (opening in groups and tokens[opening] == "(" and
                    pointer_type(tokens[i + 2:close])):
                yield i, opening + 1, groups[opening] + 1
        elif tokens[i] == "(" and i in groups:
            close = groups[i]
            operand = close + 1
            if operand < end and pointer_type(tokens[i + 1:close]):
                yield i, operand, operand_end(tokens, groups, operand)


def assigned_name(tokens, start, position):
    """A local assignment receiving a conversion, including a conversion wrapped in an integer cast."""
    for i in range(position - 1, start, -1):
        if tokens[i] == "=":
            name = tokens[i - 1]
            return (name,) if WORD.fullmatch(name) else None
        if tokens[i] in {";", "{", "}", "return"}:
            break
    return None


def token_text(tokens):
    joined = tokens[:1]
    for left, right in pairwise(tokens):
        if WORD.fullmatch(left) and WORD.fullmatch(right):
            joined.append(" ")
        joined.append(right)
    return "".join(joined)


def cast_sources(tokens, groups, start, call, name, casts):
    """Find casts that use the conversion directly or through a local integer or integer cast."""
    names = {name} if name else set()
    alias = call + 1
    for cast, operand, stop in casts:
        while alias < cast:
            opening = alias + 1
            if tokens[alias] in INT_CASTS and opening in groups and tokens[opening] == "(":
                value = tuple(tokens[opening + 1:groups[opening]])
                target = assigned_name(tokens, start, alias)
                if value in names and target:
                    names.add(target)
            alias += 1
        if operand <= call < stop or (call < cast and any(
                tuple(tokens[i:i + len(name)]) == name
                for i in range(operand, stop) for name in names if i + len(name) <= stop)):
            yield token_text(tokens[cast:stop])


def conversion_sites(text):
    """Heuristic scan of literal parse formats and casts in the same function as their number source."""
    if not NUMERIC_CALL.search(text):
        return
    tokens = [match[0] for match in CPP_TOKEN.finditer(text) if match.lastgroup != "comment"]
    groups = matching_groups(tokens)
    scope = []
    calls = defaultdict(list)
    for i, token in enumerate(tokens):
        while scope and scope[-1][2] < i:
            scope.pop()
        if token == "{" and i in groups and (name := function_name(tokens, groups, i)):
            scope.append((name, i + 1, groups[i]))
        elif NUMERIC_CALL.fullmatch(token):
            calls[scope[-1] if scope else ("<outside a named function>", 0, len(tokens))].append(i)

    for (function, start, end), indexes in calls.items():
        casts = None
        for call in indexes:
            is_call = call + 1 in groups and tokens[call + 1] == "("
            stop = groups[call + 1] + 1 if is_call else call + 1
            expression = token_text(tokens[call:stop])
            if tokens[call] == "PyLong_AsVoidPtr":
                yield function, expression
                continue
            if not is_call:
                continue
            if tokens[call].startswith("PyArg_Parse"):
                sources = list(parsed_numbers(tokens, groups, call))
            else:
                sources = [(expression, assigned_name(tokens, start, call))]
            if sources and casts is None:
                casts = list(pointer_casts(tokens, groups, start, end))
            for source, name in sources:
                for cast in cast_sources(tokens, groups, start, call, name, casts):
                    yield function, f"{source} -> {cast}"


def conversions():
    found = Counter()
    for top in SOURCES:
        for path in (ROOT / top).rglob("*"):
            if path.suffix not in SUFFIXES or not path.is_file():
                continue
            relative = path.relative_to(ROOT).as_posix()
            if {"test", "tests"}.intersection(path.parent.relative_to(ROOT).parts) or path.stem.endswith("_test"):
                continue
            source = path.read_text(encoding="utf-8", errors="replace")
            found.update((relative, function, site) for function, site in conversion_sites(source))
    return found


# Python entries that take Blender data. Guard functions can also be referenced through owned_paths or getattr.
ENTRY_MODULES = {"_cycles", "_bpy_hydra"}
ENTRY_FUNCTIONS = {("aud", "_sound_from_pointer")}
GUARD_ENTRIES = {"script_set", "script_originated", "output_allowed_for", "folder_allowed_for",
                 "window_activate_simulate", "window_guard", "pointer_region"}
CALLERS = ("scripts", "intern/cycles/blender/addon", "tests")


def entry_name(reference, aliases):
    if isinstance(reference, ast.Name):
        return aliases.get(reference.id) or (reference.id if reference.id in GUARD_ENTRIES else None)
    if isinstance(reference, ast.Attribute):
        owner, name = reference.value, reference.attr
        if name in GUARD_ENTRIES or (isinstance(owner, ast.Name) and (
                owner.id in ENTRY_MODULES or (owner.id, name) in ENTRY_FUNCTIONS)):
            return name
    if isinstance(reference, ast.Call) and isinstance(reference.func, ast.Name) and reference.func.id == "getattr":
        if len(reference.args) >= 2 and isinstance(reference.args[1], ast.Constant):
            name = reference.args[1].value
            if isinstance(name, str) and name in GUARD_ENTRIES:
                return name
    return None


def as_pointer_call(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "as_pointer"


def assignments(nodes):
    for node in nodes:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    yield target.id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            yield node.target.id, node.value
        elif isinstance(node, ast.ImportFrom):
            for name in node.names:
                if name.name in GUARD_ENTRIES:
                    yield name.asname or name.name, ast.Name(id=name.name)


def scope_nodes(scope):
    for node in ast.iter_child_nodes(scope):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        yield node
        yield from scope_nodes(node)


def pointer_arguments(tree):
    aliases = {name: entry for name, value in assignments(scope_nodes(tree)) if (entry := entry_name(value, {}))}
    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nodes = list(scope_nodes(scope))
        local_aliases = aliases.copy()
        pointer_names = set()
        for name, value in assignments(nodes):
            if entry := entry_name(value, local_aliases):
                local_aliases[name] = entry
            if any(as_pointer_call(node) for node in ast.walk(value)):
                pointer_names.add(name)
        for call in nodes:
            if not isinstance(call, ast.Call) or not (name := entry_name(call.func, local_aliases)):
                continue
            args = call.args + [keyword.value for keyword in call.keywords]
            if any(as_pointer_call(node) or isinstance(node, ast.Name) and node.id in pointer_names
                   for arg in args for node in ast.walk(arg)):
                yield call.lineno, name


class NumberPointers(unittest.TestCase):

    def test_every_conversion_is_classified(self):
        found = conversions()
        classified = Counter(CLASSIFIED.keys())
        unclassified = found - classified
        stale = classified - found
        self.assertFalse(unclassified or stale, f"Unclassified number-to-pointer conversions: {dict(unclassified)}\n"
                         f"Classified conversions missing from the source: {dict(stale)}")

    def test_scan_parse_formats_and_casts(self):
        source = """
void read(PyObject *args, PyObject *kwargs)
{
  if (PyArg_ParseTupleAndKeywords(args, kwargs, "O!s#" "(Kk)|n:read", names,
                                  &type, &value, &buffer, &size, &first, &second, &third))
  {
    const uintptr_t address = uintptr_t(third);
    reinterpret_cast<const Item *>(first);
    (Item *)second;
    reinterpret_cast<Item *>(address);
  }
}
void convert(PyObject *value)
{
  reinterpret_cast<Item *>(uintptr_t(PyLong_AsUnsignedLongLong(value)));
  (void *)PyLong_AsSsize_t(value);
  const long long number = PyLong_AsLongLong(value);
  (Item *)intptr_t(number);
  auto handle = PyLong_AsVoidPtr(value);
  // PyLong_AsVoidPtr(value);
  const char *message = "PyLong_AsVoidPtr(value)";
}
void count(PyObject *args)
{
  PyArg_ParseTuple(args, "Kk|n:count", &key, &unused, &length);
  use_key(uintptr_t(key));
  (Item *)use_other_pointer();
}
void from_member(PyObject *args)
{
  PyArg_Parse(args, "n", &values.raw[0]);
  (Item *)(uintptr_t)values.raw[0];
}
"""
        self.assertEqual(list(conversion_sites(source)), [
            ("read", 'PyArg_ParseTupleAndKeywords("O!s#(Kk)|n") &first -> reinterpret_cast<const Item*>(first)'),
            ("read", 'PyArg_ParseTupleAndKeywords("O!s#(Kk)|n") &second -> (Item*)second'),
            ("read", 'PyArg_ParseTupleAndKeywords("O!s#(Kk)|n") &third -> reinterpret_cast<Item*>(address)'),
            ("convert", "PyLong_AsUnsignedLongLong(value) -> reinterpret_cast<Item*>(uintptr_t(PyLong_AsUnsignedLongLong(value)))"),
            ("convert", "PyLong_AsSsize_t(value) -> (void*)PyLong_AsSsize_t(value)"),
            ("convert", "PyLong_AsLongLong(value) -> (Item*)intptr_t(number)"),
            ("convert", "PyLong_AsVoidPtr(value)"),
            ("from_member", 'PyArg_Parse("n") &values.raw[0] -> (Item*)(uintptr_t)values.raw[0]'),
        ])

    def test_guard_aliases_and_pointer_arguments(self):
        tree = ast.parse("""
writer = getattr(guard, "output_allowed_for", None)
def call(path, owner, data):
    address = owner.as_pointer()
    writer(path, address, data, "filepath")
    guard.script_set(owner, "Scene", "name")
    other_method(address)
""")
        self.assertEqual(list(pointer_arguments(tree)), [(5, "output_allowed_for")])

    def test_bundled_callers_pass_objects(self):
        offending = []
        for top in CALLERS:
            for path in (ROOT / top).rglob("*.py"):
                try:
                    source = path.read_text(encoding="utf-8")
                    if not any(name in source for name in ENTRY_MODULES | GUARD_ENTRIES | {"_sound_from_pointer"}):
                        continue
                    tree = ast.parse(source)
                except (SyntaxError, UnicodeDecodeError):
                    continue
                relative = path.relative_to(ROOT).as_posix()
                offending.extend(f"{relative}:{line} ({name})" for line, name in pointer_arguments(tree))
        self.assertEqual(sorted(offending), [], "Blender data passed as a number to a native entry")

    def test_rna_as_pointer_is_checked_by_rna(self):
        text = code_lines((ROOT / "source/blender/python/generic/py_capi_utils.cc").read_text(encoding="utf-8"))
        body = text[text.index("void *PyC_RNA_AsPointer(PyObject *value"):]
        body = body[:body.index("\n}\n")]
        self.assertNotIn('"as_pointer"', body, "PyC_RNA_AsPointer must not trust an object's own as_pointer()")
        self.assertIn("rna_as_pointer_resolver", body)
        rna = (ROOT / "source/blender/python/intern/bpy_rna.cc").read_text(encoding="utf-8")
        self.assertIn("PyC_RNA_AsPointer_set_resolver(pyrna_as_pointer_resolve)", rna)


if __name__ == "__main__":
    unittest.main()
