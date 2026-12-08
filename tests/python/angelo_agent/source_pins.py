# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""A pinned definition's digest from its normalized source text: the same on every Python version.

Pins that hashed ``ast.dump`` changed with the interpreter: ``ast.dump``'s text gains fields between versions
(3.12's ``type_params``, for one), so every pinned body read differently on Python 3.11 than on 3.13, and a host run
on another Python failed the pins on unchanged code (the Fab lane's Debian probe, 2026-11-26). ``digest`` reads the
definition's own source lines (its decorators included), drops comments, blank lines and trailing spaces, keeps the
indentation relative to the definition, and hashes that. A change a reviewer would read (code, a name, a string, a
docstring) re-pins; a comment or a blank line does not. Comments are found with ``tokenize``, whose COMMENT tokens are
the same on every version.
"""
import ast
import hashlib
import io
import textwrap
import tokenize


def normalized(source, node):
    """The definition ``node`` of ``source`` as its pinned text (module docstring)."""
    start = min([node.lineno] + [decorator.lineno for decorator in getattr(node, 'decorator_list', [])])
    text = textwrap.dedent('\n'.join(source.splitlines()[start - 1:node.end_lineno])) + '\n'
    rows = text.split('\n')
    comments = [token.start for token in tokenize.generate_tokens(io.StringIO(text).readline)
                if token.type == tokenize.COMMENT]
    for row, column in reversed(comments):
        rows[row - 1] = rows[row - 1][:column]
    return '\n'.join(row.rstrip() for row in rows if row.strip())


def digest(source, node):
    return hashlib.sha256(normalized(source, node).encode('utf-8')).hexdigest()


def find(source, dotted):
    """The definition named ``dotted`` (``Class.method`` or ``function``) at the top of ``source``'s module."""
    node = ast.parse(source)
    for component in dotted.split('.'):
        found = [child for child in node.body
                 if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child.name == component]
        if len(found) != 1:
            return None
        node = found[0]
    return node
