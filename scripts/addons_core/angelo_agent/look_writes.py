# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The settings Camera Look writes and puts back: each write's earlier value and the exact value read back, a copy of
the ledger on the camera data that corroborates the scene's record, and the checks a restore passes before anything
changes (doc/angelo/camera_look.rst, "What the look owns")."""

import json

from . import look_owned
from .rna_fields import property_declarations


# -- settings it wrote --------------------------------------------------------------------------------------------
def _value(value):
    return value if isinstance(value, (bool, int, float, str)) else float(value)


def write(writes, key, owner, attr, value):
    """Set ``owner.attr`` and record it under ``key``: the value before (the first time only) and the exact value
    Blender reads back."""
    item = writes.setdefault(key, {"was": _value(getattr(owner, attr))})
    setattr(owner, attr, value)
    item["wrote"] = _value(getattr(owner, attr))


def writes_text(writes, camera_token):
    """The ledger copy the look leaves on the camera: the writes and the camera application's token."""
    return json.dumps({"camera": camera_token, "writes": writes}, sort_keys=True)


def corroborated(data, writes, camera_token):
    """Whether camera data ``data`` still carries the exact copy of the ``writes`` ledger the look kept there (an
    edited ledger, or copy, is not the look's evidence of what it wrote: nothing is put back)."""
    return data is not None and look_owned.WRITES in data and look_owned.pristine(data, look_owned.WRITES) \
        and data[look_owned.WRITES] == writes_text(writes, camera_token)


def drop_writes(data, writes, camera_token):
    if corroborated(data, writes, camera_token) and not look_owned.reads_marks(data):
        del data[look_owned.WRITES]


def valid_writes(writes, owners):
    """The ledger entries whose values Blender would take as they are (the setting's own type, within its hard
    range), checked before anything is changed: one that is not is left out, and white balance only goes whole."""
    good = {}
    for key, item in writes.items():
        where, attr = key.split(".", 1)
        owner = owners.get(where)
        prop = property_declarations(owner.bl_rna).get(attr) if owner is not None else None
        if prop is None or not isinstance(item, dict):
            continue
        was = item.get("was")
        kind = {"BOOLEAN": bool, "INT": int, "FLOAT": float}.get(prop.type)
        if kind is None or type(was) not in ({kind} if kind is not float else {float, int}) or isinstance(was, bool) \
                and kind is not bool:
            continue
        if kind is not bool and not prop.hard_min <= was <= prop.hard_max:
            continue
        good[key] = item
    view = [key for key in writes if key.startswith("view.")]
    if view and not all(key in good for key in view):
        good = {key: item for key, item in good.items() if not key.startswith("view.")}
    return good


RESTORABLE = {"dof.aperture_blades", "dof.aperture_rotation", "dof.aperture_ratio", "view.use_white_balance",
              "view.white_balance_temperature", "view.white_balance_tint"}   # What Camera Look writes, and nothing else.


def restore(writes, owners, exact=True):
    """Put back each recorded setting that still reads exactly the value the look wrote (``exact`` False: a legacy
    record, which kept the preset's value rather than Blender's read-back, compared at single precision). ``owners``
    maps a key's first part (``dof``, ``view``) to the data holding it (None: not found, left)."""
    writes = {key: item for key, item in writes.items() if key in RESTORABLE and isinstance(item, dict)
              and "was" in item and "wrote" in item}   # Only settings Camera Look writes, in its own record form.

    def holds(key, item):
        where, attr = key.split(".", 1)
        owner = owners.get(where)
        if owner is None or "wrote" not in item:
            return False
        now, wrote = getattr(owner, attr), item["wrote"]
        if exact or not isinstance(now, float):
            return now == wrote
        return abs(now - wrote) <= 6e-8 * max(1.0, abs(wrote))   # float32 storage of the preset's value.
    # White balance is one correction (the switch, temperature and tint): it goes back whole or not at all.
    view = {key: item for key, item in writes.items() if key.startswith("view.")}
    whole = len(view) == 3 and all(holds(key, item) for key, item in view.items())   # All three, as the look wrote.
    for key, item in writes.items():
        where, attr = key.split(".", 1)
        owner = owners.get(where)
        if owner is None or "wrote" not in item or (where == "view" and not whole):
            continue
        now, wrote = getattr(owner, attr), item["wrote"]
        if exact or not isinstance(now, float):
            same = now == wrote
        else:
            same = abs(now - wrote) <= 6e-8 * max(1.0, abs(wrote))   # float32 storage of the preset's value.
        if same:
            setattr(owner, attr, item["was"])
