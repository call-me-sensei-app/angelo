# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A created object's alias is declared bare ("lamp") and referenced as "$lamp"; either spelling declares it.

Models read "$lamp" in every reference and wrote it in the declaration too. The schema refused it, so a whole program
came back and the next round rewrote it (recorded in the 2026-11-26 build-accuracy runs, develop set: Gemini 4 Carbon
counter, planter and shelf, each a schema round before any edit). The spec already reads a declaration either way
(``program_spec``); this makes every kind's declaration agree: one leading '$' is dropped before validation, so kernels
see the bare name as before. The published schema keeps the bare pattern: it costs a model no bytes, and a model that
follows it is right too.
"""


def bare_alias(operation):
    """``operation`` with a declared ``parameters.alias`` written as "$name" given as "name" (a copy when changed)."""
    params = operation.get('parameters') if isinstance(operation, dict) else None
    alias = params.get('alias') if isinstance(params, dict) else None
    if not (isinstance(alias, str) and alias.startswith('$') and alias[1:2].isalpha()):
        return operation
    return dict(operation, parameters=dict(params, alias=alias[1:]))
