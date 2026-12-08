# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the program reads about a kind, a wrapped kind's from its sealed declaration (break-it S2-R3).

``action_schemas`` registers the wrapped kinds into its plain tables (``OPERATION_SCHEMAS``, ``_mutations``) for the
model's lookup. A script can edit a plain table in place, so what decides a run (validation, the program's open
positions, the families a call writes) reads a wrapped kind here instead: built afresh from
``wrapped_op_kinds.declaration``, which hands out a seal-checked copy every time.
"""


def operation_schema(kind):
    """A wrapped kind's operation schema, as ``wrapped_op_kinds.extend`` registered it."""
    from . import wrapped_op_kinds, wrapped_op_params
    from .action_schemas import HANDLE, obj
    return obj({"kind": {"const": kind}, "target": HANDLE,
                "parameters": wrapped_op_params.agent_schema(wrapped_op_kinds.declaration(kind))},
               ["kind", "target", "parameters"])


def mutations(kind):
    """The families a kind writes: a wrapped kind's from its declaration, a native kind's from ``_mutations``."""
    from . import wrapped_op_kinds
    from .action_schemas import WRAPPED_KINDS, _mutations
    if kind in WRAPPED_KINDS:
        families = wrapped_op_kinds.declaration(kind)["mutates"]
        return (("object",) + tuple(sorted(families))) if families else ()
    return _mutations[kind]
