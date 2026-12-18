# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""AutoCAD DWG binary header version decoder (AC1006..AC1032) & ASCII-DXF-wrapped fallback extractor."""

import struct

# AutoCAD DWG version codes (first 6 ASCII bytes of binary DWG)
DWG_VERSION_MAP = {
    "AC1006": "AutoCAD R10",
    "AC1009": "AutoCAD R11/R12",
    "AC1012": "AutoCAD R13",
    "AC1014": "AutoCAD R14",
    "AC1015": "AutoCAD 2000/2000i/2002",
    "AC1018": "AutoCAD 2004/2005/2006",
    "AC1021": "AutoCAD 2007/2008/2009",
    "AC1024": "AutoCAD 2010/2011/2012",
    "AC1027": "AutoCAD 2013/2014/2015/2016/2017",
    "AC1032": "AutoCAD 2018",
}
_DWG_R13_R2000_SENTINEL = bytes.fromhex("95a04e2899821ae55e41e05f9d3a4d00")


def inspect_dwg_header(raw_bytes):
    """Inspect binary DWG header (AC1006..AC1032), R13-R2000 section table, and embedded DXF markers."""
    if not raw_bytes or len(raw_bytes) < 6:
        return None
    magic = raw_bytes[:6]
    if not (magic[:2] == b"AC" and magic[2:6].isdigit()):
        return None
    ver_code = magic.decode("ascii", errors="ignore")
    ver_label = DWG_VERSION_MAP.get(ver_code, f"AutoCAD DWG ({ver_code})")
    sections = []
    # R13 / R14 / R2000 (AC1012, AC1014, AC1015) header locator table at offset 0x15
    if ver_code in {"AC1012", "AC1014", "AC1015"} and len(raw_bytes) >= 0x19:
        rec_count = struct.unpack_from("<I", raw_bytes, 0x15)[0]
        if 0 < rec_count <= 16 and 0x19 + rec_count * 9 <= len(raw_bytes):
            for i in range(rec_count):
                rnum, seeker, rsize = struct.unpack_from("<BII", raw_bytes, 0x19 + i * 9)
                if seeker + rsize <= len(raw_bytes):
                    sections.append({"record": rnum, "offset": seeker, "size": rsize})
    has_sentinel = _DWG_R13_R2000_SENTINEL in raw_bytes[:512]
    has_dxf_fallback = (b"ENTITIES" in raw_bytes and b"SECTION" in raw_bytes)
    return {
        "version_code": ver_code,
        "version_label": ver_label,
        "version_display": f"{ver_code} / {ver_label}",
        "sections": sections,
        "has_r13_sentinel": has_sentinel,
        "has_ascii_dxf_fallback": has_dxf_fallback,
    }


def extract_dwg_dxf_fallback(raw_bytes):
    """Extract ASCII DXF payload when wrapped inside a .dwg container (R13/R14/R2000 or hybrid DXF-in-DWG)."""
    if not raw_bytes:
        return None
    text = raw_bytes.decode("utf-8", errors="ignore")
    sec_idx = text.find("SECTION")
    ent_idx = text.find("ENTITIES")
    if sec_idx != -1 and ent_idx != -1 and sec_idx < ent_idx:
        # Back up to the preceding '0' group code before SECTION if present
        start = text.rfind("0", max(0, sec_idx - 8), sec_idx)
        return text[start if start != -1 else sec_idx:]
    return None
