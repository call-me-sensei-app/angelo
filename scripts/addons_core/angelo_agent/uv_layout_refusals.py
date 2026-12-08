# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout's refusals a person can meet by hand (doc/angelo/uv_layout.rst, "Refusals").

Each is a ``Refusal`` (a ``ValueError``): its English text, ``str(error)``, is what the agent and the job read; its
``template`` and ``fields`` are what the operator reports in the interface's language (``text``). A counted refusal
(``TOO_WIDE``) is a ``plural_`` family, never "island(s)" (localization.rst; "1 Decal(s)" read wrongly in German): its
template is a function of the plural picker, called with English forms for ``str(error)`` and with ``plural_`` for the
person. A spec the operator never builds wrongly (a bad key or value from a script) stays a plain English
``ValueError``: only scripts meet those.
"""

from .ui_text import n_, plural_, rpt_

CHANGED = n_("{name} changed while it was laid out (its faces or active UV map): the layout stopped")
NO_MESH = n_("UV Layout needs at least one mesh")
NO_FACES = n_("The meshes have no faces to lay out")
NOT_EDITING = n_("UV Layout could not enter Edit Mode for {name}")
NOTHING_PACKED = n_("UV Layout stopped: there were no UVs to pack; the meshes are as they were")
OTHER_EDITING = n_("UV Layout cannot run while another edit session is active here ({name})")


def TOO_WIDE(plural_, count, **fields):   # noqa: N802  (a template, like its neighbours). Named plural_ so the
    return plural_(count,                   # extractor sees it; plural_ fills {count} itself.
                   "{count} island is wider than a tile at {density} px/m (the widest spans {span} tiles): lower the "
                   "density or the texture size",
                   "{count} islands are wider than a tile at {density} px/m (the widest spans {span} tiles): lower the "
                   "density or the texture size", **fields)
TOO_MANY_TILES = n_("The layout needs more than {tiles} tiles: lower the density")


class Refusal(ValueError):
    def __init__(self, template, **fields):
        super().__init__(english(template, fields))
        self.template, self.fields = template, fields


def _english_plural(count, one, other, **fields):
    return (one if count == 1 else other).format(count=count, **fields)


def english(template, fields):
    """A template's English text: what the agent and the job read."""
    return template(_english_plural, **fields) if callable(template) else template.format(**fields)


def text(error):
    """What the person reads for ``error``: a refusal in the interface's language, anything else as it is."""
    if isinstance(error, Refusal):
        if callable(error.template):
            return error.template(plural_, **error.fields)
        return rpt_(error.template, **error.fields)
    return str(error) or type(error).__name__
