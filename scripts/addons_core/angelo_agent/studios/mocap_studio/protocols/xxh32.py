# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python XXH32 implementation (Yann Collet xxHash32 spec) for LZ4 frame verification."""

from __future__ import annotations

import struct

_P1 = 0x9E3779B1
_P2 = 0x85EBCA77
_P3 = 0xC2B2AE3D
_P4 = 0x27D4EB2F
_P5 = 0x165667B1
_M32 = 0xFFFFFFFF


def _rotl32(val: int, bits: int) -> int:
    return ((val << bits) | (val >> (32 - bits))) & _M32


def xxh32(data: bytes | bytearray | memoryview, seed: int = 0) -> int:
    """Compute unsigned 32-bit XXH32 digest of ``data`` with ``seed``."""
    mv = memoryview(data)
    n = len(mv)
    seed &= _M32
    pos = 0

    if n >= 16:
        v1 = (seed + _P1 + _P2) & _M32
        v2 = (seed + _P2) & _M32
        v3 = seed
        v4 = (seed - _P1) & _M32
        limit = n - 16
        while pos <= limit:
            k1, k2, k3, k4 = struct.unpack_from("<4I", mv, pos)
            v1 = (_rotl32((v1 + k1 * _P2) & _M32, 13) * _P1) & _M32
            v2 = (_rotl32((v2 + k2 * _P2) & _M32, 13) * _P1) & _M32
            v3 = (_rotl32((v3 + k3 * _P2) & _M32, 13) * _P1) & _M32
            v4 = (_rotl32((v4 + k4 * _P2) & _M32, 13) * _P1) & _M32
            pos += 16
        h32 = (_rotl32(v1, 1) + _rotl32(v2, 7) + _rotl32(v3, 12) + _rotl32(v4, 18)) & _M32
    else:
        h32 = (seed + _P5) & _M32

    h32 = (h32 + n) & _M32

    while pos + 4 <= n:
        (k1,) = struct.unpack_from("<I", mv, pos)
        h32 = (_rotl32((h32 + k1 * _P3) & _M32, 17) * _P4) & _M32
        pos += 4

    while pos < n:
        h32 = (_rotl32((h32 + mv[pos] * _P5) & _M32, 11) * _P1) & _M32
        pos += 1

    h32 ^= h32 >> 15
    h32 = (h32 * _P2) & _M32
    h32 ^= h32 >> 13
    h32 = (h32 * _P3) & _M32
    h32 ^= h32 >> 16
    return h32
