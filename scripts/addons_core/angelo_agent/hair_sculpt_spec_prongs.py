# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional split-to-tip width profiles for the free ends of a sculpted hair sheet."""

from . import hair_sculpt_math as hmath, hair_sculpt_spec_smooth as ssmooth
from .refusal_codes import RefusalError

_KEY = 'prong_widths_mm'


def _profile(obj, path, default=None):
    if _KEY not in obj:
        return default
    values = obj[_KEY]
    if values is False:
        return None
    if (not isinstance(values, list) or not 2 <= len(values) <= 32
            or any(type(w) not in (int, float) or not 0.1 <= w <= 250 for w in values[:-1])
            or type(values[-1]) not in (int, float) or values[-1] != 0):
        raise RefusalError(
            f'{path}.{_KEY} requires 2-32 full widths (0.1-250 mm ending in 0) or false',
            code='VALIDATION',
        )
    return values


def profiles(lock):
    """Resolve the sheet default plus individual overrides. An explicit false restores seam taper."""
    lid = lock.get('id')
    strands = lock.get('strands')
    if not isinstance(strands, (tuple, list)) or len(strands) < 2 or any(
            not isinstance(st, dict) or not isinstance(st.get('points_xyz'), (list, tuple))
            or len(st['points_xyz']) < 2 for st in strands):
        raise RefusalError(f'sculpted_sheet {lid!r} requires >=2 strands with >=2 points_xyz each', code='VALIDATION')
    default = _profile(lock, repr(lid))
    return [_profile(st, f'{lid!r}.strands[{i}]', default) for i, st in enumerate(strands)]


def validate_lock(lock, mode):
    if mode == 'sculpted_sheet':
        profiles(lock)
    elif _KEY in lock:
        raise RefusalError(f'{_KEY} requires a sculpted_sheet lock, got {mode!r}', code='VALIDATION')


def edge_rows(spine, sides, left, right, split, profile):
    """Keep the welded split and tip. Ease into the strand's own transported frame by 1/4 arc."""
    last = len(spine) - 1
    if profile is not None:
        arc = ssmooth.arc_fractions_nd(spine[split:])
        widths = ssmooth.pchip_scalar_profile(profile, len(arc), sample_us=arc)
        across = hmath.v_sub(right[split], left[split])
        sign = -1.0 if hmath.v_dot(across, sides[split]) < 0 else 1.0

    for r in range(split + 1, last):
        tau = (r - split) / float(last - split)
        scale = max(0.06, (1.0 - tau) ** 0.78)
        mid = spine[r]
        a = hmath.v_lerp(mid, left[r], scale)
        b = hmath.v_lerp(mid, right[r], scale)
        if profile is not None:
            i = r - split
            offset = hmath.v_scale(sides[r], sign * 0.0005 * widths[i])
            u = min(1.0, 4.0 * arc[i])
            mix = u * u * (3.0 - 2.0 * u)
            a = hmath.v_lerp(a, hmath.v_sub(mid, offset), mix)
            b = hmath.v_lerp(b, hmath.v_add(mid, offset), mix)
        yield r, tau, a, mid, b
