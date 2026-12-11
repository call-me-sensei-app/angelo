# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Model-facing short-identifier schema projection for tool declarations."""

def _model_facing(schema, inferred, scene_handle, short_handle, short_revision):
    if isinstance(schema, list):
        return [_model_facing(item, inferred, scene_handle, short_handle, short_revision) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if schema == scene_handle:
        return dict(short_handle)
    output = {}
    for key, value in schema.items():
        if key == "properties" and isinstance(value, dict):
            output[key] = {name: (dict(short_revision) if name == "revision" and isinstance(child, dict)
                                  and child.get("pattern") == "^[a-f0-9]{64}$" else _model_facing(child, inferred, scene_handle, short_handle, short_revision))
                           for name, child in value.items()}
        elif key == "required" and isinstance(value, list):
            output[key] = [name for name in value if name not in inferred]
        elif key in ("enum", "const", "default"):
            output[key] = value
        else:
            output[key] = _model_facing(value, inferred, scene_handle, short_handle, short_revision)
    return output


def model_facing(schema, inferred=()):
    """A copy of a tool schema whose strict identifier fields show only the short forms.

    Fields whose owners pin the long patterns (scene handles, 64-hex revisions)
    accept ``o<n>`` and revision prefixes in Claude's plan schema; generic
    reference fields already accept both. ``inferred`` names fields the host
    can infer (``INFERRED_FIELDS``); they are dropped from ``required``.
    Runtime validators keep the original schemas and see only expanded long
    forms with every binding filled in.
    """
    from .scene_spec import HANDLE as SCENE_HANDLE
    from .identifiers import SHORT_HANDLE_SCHEMA, SHORT_REVISION_SCHEMA
    return _model_facing(schema, inferred, SCENE_HANDLE, SHORT_HANDLE_SCHEMA, SHORT_REVISION_SCHEMA)
