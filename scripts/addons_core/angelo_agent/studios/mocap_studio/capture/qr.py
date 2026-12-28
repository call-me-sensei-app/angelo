# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python ISO/IEC 18004 QR Code encoder (Byte mode, ECC-L, Versions 1–6) with SVG & ASCII output.

Zero external dependencies across macOS, Windows, and Linux. Handles LAN pairing URLs up to 134 bytes
(e.g. ``https://192.168.1.25:8765/#mode=vcam&token=<22-char-128bit>`` ~65 bytes fits cleanly in V4).
"""

from __future__ import annotations

# (version, size, data_codewords_L, ec_codewords_per_block_L, alignment_centers)
_VERSIONS = (
    (1, 21, 19, 7, ()),
    (2, 25, 34, 10, (6, 18)),
    (3, 29, 55, 15, (6, 22)),
    (4, 33, 80, 20, (6, 26)),
    (5, 37, 108, 26, (6, 30)),
    (6, 41, 136, 18, (6, 34)),  # V6-L uses 2 blocks of (68 data, 18 EC)
)

# Precomputed GF(256) exp/log tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator(ec_count)
    rem = [0] * ec_count
    for b in data:
        factor = b ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for i in range(ec_count):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _format_bits_ecc_l(mask_id: int) -> int:
    # ECC Level L = 01 (2 bits), mask_id (3 bits)
    data = (0b01 << 3) | (mask_id & 0b111)
    rem = data << 10
    for i in range(4, -1, -1):
        if rem & (1 << (i + 10)):
            rem ^= 0x537 << i
    return ((data << 10) | rem) ^ 0x5412


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 ``text`` (up to 134 bytes) into a scannable QR code boolean matrix."""
    payload = text.encode("utf-8")
    chosen = None
    for ver, size, data_cw, ec_cw, aligns in _VERSIONS:
        # Byte mode header = 4 bits mode + 8 bits len + 8*N bits + 4 bits terminator
        if len(payload) + 2 <= data_cw:
            chosen = (ver, size, data_cw, ec_cw, aligns)
            break
    if chosen is None:
        raise ValueError(f"QR payload too long ({len(payload)} bytes > 134 max)")
    ver, size, data_cw, ec_cw, aligns = chosen

    # Bit stream: 0100 (Byte) + 8-bit length + bytes + terminator + pad bytes
    bits: list[int] = [0, 1, 0, 0]
    for sh in range(7, -1, -1):
        bits.append((len(payload) >> sh) & 1)
    for b in payload:
        for sh in range(7, -1, -1):
            bits.append((b >> sh) & 1)
    bits.extend([0] * min(4, data_cw * 8 - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = [
        int("".join(str(b) for b in bits[i:i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]
    pad_bytes = (0xEC, 0x11)
    pi = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[pi & 1])
        pi += 1

    # Interleave blocks (V1–V5: 1 block, V6-L: 2 blocks of 68 data + 18 EC)
    if ver == 6:
        b1, b2 = codewords[:68], codewords[68:]
        e1, e2 = _rs_remainder(b1, ec_cw), _rs_remainder(b2, ec_cw)
        all_cw = []
        for i in range(68):
            all_cw.append(b1[i])
            all_cw.append(b2[i])
        for i in range(ec_cw):
            all_cw.append(e1[i])
            all_cw.append(e2[i])
    else:
        all_cw = codewords + _rs_remainder(codewords, ec_cw)

    # Build module grid + function mask
    grid = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            func[r][c] = True

    def _draw_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    _set_func(r, c, in_outer and (on_border or in_core))

    _draw_finder(0, 0)
    _draw_finder(0, size - 7)
    _draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        _set_func(6, i, (i % 2) == 0)
        _set_func(i, 6, (i % 2) == 0)

    # Alignment patterns
    for ar in aligns:
        for ac in aligns:
            if func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    _set_func(ar + dr, ac + dc, max(abs(dr), abs(dc)) != 1)

    # Reserve format info modules + dark module
    for i in range(9):
        if not func[8][i]:
            _set_func(8, i, False)
        if not func[i][8]:
            _set_func(i, 8, False)
    for i in range(size - 8, size):
        _set_func(8, i, False)
        _set_func(i, 8, False)
    _set_func(size - 8, 8, True)

    # Place data bits in upward/downward 2-column zig-zag
    bit_stream = []
    for cw in all_cw:
        for sh in range(7, -1, -1):
            bit_stream.append(bool((cw >> sh) & 1))

    bi = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    grid[r][c] = bit_stream[bi] if bi < len(bit_stream) else False
                    bi += 1
        upward = not upward
        col -= 2

    # Apply mask 0 ((r + c) % 2 == 0) cleanly & write format bits
    mask_id = 0
    for r in range(size):
        for c in range(size):
            if not func[r][c] and ((r + c) % 2 == 0):
                grid[r][c] = not grid[r][c]

    fmt = _format_bits_ecc_l(mask_id)
    # Place 15 format bits in both standard copies
    coords_a = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords_b = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]
    for i in range(15):
        bit = bool((fmt >> (14 - i)) & 1)
        ra, ca = coords_a[i]
        rb, cb = coords_b[i]
        grid[ra][ca] = bit
        grid[rb][cb] = bit

    return grid


def qr_to_svg(text: str, *, scale: int = 6, border: int = 4) -> str:
    """Render ``text`` as a crisp self-contained SVG QR code string."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    total = (n + 2 * border) * scale
    rects = []
    for r, row in enumerate(mat):
        for c, val in enumerate(row):
            if val:
                rects.append(f'<rect x="{(c + border) * scale}" y="{(r + border) * scale}" width="{scale}" height="{scale}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" width="{total}" height="{total}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#fff"/><g fill="#111">{"".join(rects)}</g></svg>'
    )


def qr_to_ascii(text: str, *, border: int = 2) -> str:
    """Render compact UTF-8 half-block QR code for terminal/card previews."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    padded = [[False] * (n + 2 * border) for _ in range(border)]
    for row in mat:
        padded.append([False] * border + row + [False] * border)
    padded.extend([[False] * (n + 2 * border) for _ in range(border)])
    lines = []
    for r in range(0, len(padded), 2):
        top = padded[r]
        bot = padded[r + 1] if r + 1 < len(padded) else [False] * len(top)
        line = []
        for a, b in zip(top, bot):
            line.append("█" if (a and b) else ("▀" if a else ("▄" if b else " ")))
        lines.append("".join(line))
    return "\n".join(lines)
