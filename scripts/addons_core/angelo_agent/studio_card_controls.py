# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared numeric slider step/clamp helper for Angelo v3.0 studio corner cards (NO_NUMPY_OK)."""


def step_slider(card, action, key, specs):
    """Handle slider track click-X scrubbing (slider_set), _dec, _inc, and legacy slider hits uniformly.

    ``specs = {key: (attr, lo, hi, step)}``. Returns True if the action was consumed.
    """
    frac = None
    if action == "slider_set" and isinstance(key, tuple) and len(key) == 2:
        key, frac = key[0], float(key[1])
    if key not in specs:
        return False
    attr, lo, hi, step = specs[key]
    cur = float(getattr(card, attr, lo))
    if action == "slider_set" and frac is not None:
        raw = lo + max(0.0, min(1.0, frac)) * (hi - lo)
        nxt = lo + round((raw - lo) / max(1e-9, step)) * step
        nxt = max(lo, min(hi, nxt))
    elif action == "slider_dec":
        nxt = max(lo, cur - step)
    elif action == "slider_inc":
        nxt = min(hi, cur + step)
    elif action == "slider":
        nxt = cur + step if cur + 1e-6 < hi else lo
    else:
        return False
    if isinstance(getattr(card, attr, None), int) and float(step).is_integer():
        setattr(card, attr, int(round(nxt)))
    else:
        setattr(card, attr, round(nxt, 3))
    return True
