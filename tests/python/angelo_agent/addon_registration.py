# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether the add-on's ``__init__.py`` registers and unregisters a module, for source pins.

A module is registered at once (``markup_ui.register()`` and ``markup_ui.unregister()`` in ``register`` and
``unregister``), or in a deferred stage after the first frame (Wave 4 start-up): ``_mod_pair("markup_ui")`` loads it
and calls its ``register``, and ``_deferred_registered`` unwinds it with its ``unregister`` (``_mod_pair``'s third
argument, ``None`` when the module has none). A pin that looks for the literal call alone fails on a module moved into
a stage although the add-on still registers it (W-25 Linux reds: markup_ui, photo_drop, uv_checker, ai_render_card).
"""

import ast


def registration(init_source, module):
    """``(registers, unregisters)``: the add-on registers ``module`` (at once or in a deferred stage), and unregisters
    it again."""
    registers = "%s.register()" % module in init_source
    unregisters = "%s.unregister()" % module in init_source
    tree = ast.parse(init_source)
    register = next((node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "register"), None)
    # Only a pair in the stage table register() runs (``_deferred_stages = (...)``), never a stray call elsewhere.
    stages = [node.value for node in ast.walk(register) if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == "_deferred_stages" for target in node.targets)
              ] if register is not None else []
    for node in (item for table in stages for item in ast.walk(table)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_mod_pair"
                and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == module):
            continue
        names = [arg.value if isinstance(arg, ast.Constant) else None for arg in node.args[1:3]]
        register_name = names[0] if names else "register"
        unregister_name = names[1] if len(names) > 1 else "unregister"
        registers = registers or register_name == "register"
        unregisters = unregisters or unregister_name == "unregister"
    return registers, unregisters
