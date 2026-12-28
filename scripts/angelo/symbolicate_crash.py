#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline crash symbolicator for Angelo crash reports (macOS .dSYM, Windows .pdb, Linux .debug).

Accepts either:
  * an uploaded ``angelo.crash-report.v1`` JSON file, or
  * a local ``angelo.crash.txt`` text crash log.

Extracts image-relative RVAs for Angelo frames across all three platforms:
  * macOS: ``0x<base> + <rva_dec>`` (or ``address - base`` from ``# Binary: ... base=0x...``)
  * Windows: ``(+0x<rva_hex>)`` in ``symbol`` (or ``address - base`` from ``Loaded Modules :``)
  * Linux: ``angelo(+0x<rva_hex>) [0x<pc>]`` (``offset`` in ``crash_log.parse``)

Resolves RVAs via the platform's available symbolizer:
  * macOS: ``atos`` (preferred for ``.dSYM``) or ``llvm-symbolizer``
  * Linux: ``llvm-symbolizer`` or ``addr2line``
  * Windows: ``llvm-symbolizer`` (works with ``.pdb`` on macOS, Linux, and Windows!)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

_WIN_RVA = re.compile(r"\(\+0x([0-9a-fA-F]{1,16})\)")
_HEX_BASE = re.compile(r"^0x[0-9a-fA-F]{4,16}$")
_BINARY_HEADER = re.compile(r"^#\s*Binary:\s*(?P<name>\S+)\s+base=(?P<base>0x[0-9a-fA-F]+)(?:\s+uuid=(?P<uuid>[0-9A-Fa-f-]+))?")
_ANGELO_IMAGE = re.compile(r"^(?:angelo|angelo-launcher)(?:\.exe)?$", re.IGNORECASE)
_MAC_DEFAULT_TEXT_BASE = 0x100000000


def _import_crash_log():
    root = Path(__file__).resolve().parents[2]
    addons_core = str(root / "scripts" / "addons_core")
    if addons_core not in sys.path:
        sys.path.insert(0, addons_core)
    from angelo_agent import crash_log
    return crash_log


def extract_frame_rva(frame: dict, *, os_name: str = "", image_base: int | None = None) -> int | None:
    """Return the image-relative RVA (int) for a parsed frame, or None if unavailable."""
    sym = str(frame.get("symbol") or "")
    # Windows explicit (+0xRVA) suffix emitted by system_win32.cc.
    win_match = _WIN_RVA.search(sym)
    if win_match:
        return int(win_match.group(1), 16)

    offset = frame.get("offset")
    # macOS stripped format: symbol is image base hex (e.g. "0x100000000"), offset is decimal RVA.
    if _HEX_BASE.fullmatch(sym) and isinstance(offset, int) and offset > 0:
        return offset

    # Linux stripped format: symbol is "", offset is RVA parsed from (+0xRVA).
    if sym == "" and isinstance(offset, int) and offset > 0:
        return offset

    # Fallback: address - known image load base.
    addr_str = str(frame.get("address") or "")
    if image_base is not None and _HEX_BASE.fullmatch(addr_str):
        pc = int(addr_str, 16)
        if pc >= image_base:
            return pc - image_base
    return None


def parse_input(path: Path) -> dict:
    """Load either an ``angelo.crash-report.v1`` JSON file or a raw ``*.crash.txt`` file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    stripped = text.lstrip()
    if stripped.startswith("{"):
        doc = json.loads(text)
        system = doc.get("system") or {}
        crash = doc.get("crash") or {}
        return {
            "os": system.get("os") or "",
            "arch": system.get("arch") or "",
            "native_stack": list(crash.get("native_stack") or []),
            "binary_base": None,
            "binary_uuid": "",
        }

    crash_log = _import_crash_log()
    parsed = crash_log.parse(text)
    binary_base = None
    binary_uuid = ""
    for line in text.splitlines():
        m = _BINARY_HEADER.match(line.strip())
        if m:
            binary_base = int(m.group("base"), 16)
            binary_uuid = m.group("uuid") or ""
            break
    if binary_base is None:
        # Windows local crash log: check Loaded Modules for Angelo.exe base address.
        for line in text.splitlines():
            m = re.match(r"^(0x[0-9A-Fa-f]{8,16})\s+\S*\s+(Angelo(?:-launcher)?\.exe)\b", line.strip(), re.I)
            if m:
                binary_base = int(m.group(1), 16)
                break

    os_guess = ""
    if parsed.exception or any(str(f.get("image", "")).lower().endswith(".exe") for f in parsed.native):
        os_guess = "Windows"
    elif any("dylib" in str(f.get("image", "")) for f in parsed.native):
        os_guess = "macOS"
    elif any(".so" in str(f.get("image", "")) for f in parsed.native):
        os_guess = "Linux"

    return {
        "os": os_guess,
        "arch": "",
        "native_stack": list(parsed.native),
        "binary_base": binary_base,
        "binary_uuid": binary_uuid,
    }


def _resolve_symbol_binary(symbols: Path) -> tuple[str, Path]:
    """Return ``(kind, target_path)`` where kind is one of ``dsym``, ``pdb``, ``elf``."""
    suffix = symbols.suffix.lower()
    if suffix == ".dsym" or symbols.is_dir():
        dwarf_dir = symbols / "Contents" / "Resources" / "DWARF"
        if dwarf_dir.is_dir():
            candidates = sorted(p for p in dwarf_dir.iterdir() if p.is_file())
            if candidates:
                return "dsym", candidates[0]
        return "dsym", symbols
    if suffix == ".pdb":
        return "pdb", symbols
    return "elf", symbols


def symbolicate_rvas(
    symbols: Path,
    rvas: list[int],
    *,
    arch: str = "",
    image_base: int | None = None,
    runner=subprocess.run,
) -> dict[int, str]:
    """Resolve a list of unique RVAs against ``symbols`` (``.dSYM``, ``.pdb``, or ELF/``.debug``)."""
    unique = sorted({r for r in rvas if r >= 0})
    if not unique:
        return {}
    kind, target = _resolve_symbol_binary(symbols)

    if kind == "dsym" and shutil.which("atos"):
        load_addr = _MAC_DEFAULT_TEXT_BASE if image_base is None else image_base
        cmd = ["atos", "-o", str(target), "-l", hex(load_addr)]
        if arch:
            cmd += ["-arch", arch]
        cmd += [hex(load_addr + rva) for rva in unique]
        proc = runner(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            lines = [ln.strip() for ln in proc.stdout.splitlines()]
            if len(lines) == len(unique):
                return dict(zip(unique, lines))

    llvm_sym = shutil.which("llvm-symbolizer")
    if llvm_sym:
        if kind == "pdb":
            # llvm-symbolizer --obj=foo.pdb accepts image-relative RVAs with --relative-address.
            cmd = [llvm_sym, "--relative-address", "--output-style=GNU", "--inlining=false", "-e", str(target)]
            addr_lines = "\n".join(hex(rva) for rva in unique) + "\n"
        elif kind == "dsym":
            base = _MAC_DEFAULT_TEXT_BASE
            cmd = [llvm_sym, "--output-style=GNU", "--inlining=false", "-e", str(target)]
            addr_lines = "\n".join(hex(base + rva) for rva in unique) + "\n"
        else:
            cmd = [llvm_sym, "--relative-address", "--output-style=GNU", "--inlining=false", "-e", str(target)]
            addr_lines = "\n".join(hex(rva) for rva in unique) + "\n"
        proc = runner(cmd, input=addr_lines, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            out_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            # GNU style prints 2 lines per address: function name, then file:line.
            if len(out_lines) >= 2 * len(unique):
                resolved = {}
                for i, rva in enumerate(unique):
                    fn, loc = out_lines[2 * i], out_lines[2 * i + 1]
                    resolved[rva] = f"{fn} ({loc})"
                return resolved

    addr2line = shutil.which("addr2line")
    if kind == "elf" and addr2line:
        cmd = [addr2line, "-Cfie", str(target)] + [hex(rva) for rva in unique]
        proc = runner(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            out_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            if len(out_lines) >= 2 * len(unique):
                return {rva: f"{out_lines[2 * i]} ({out_lines[2 * i + 1]})" for i, rva in enumerate(unique)}

    return {}


def symbolicate_report(report: dict, symbols: Path | None = None, *, runner=subprocess.run) -> list[dict]:
    """Annotate Angelo frames in ``report['native_stack']`` with ``rva`` and optional ``resolved``."""
    os_name = report.get("os") or ""
    binary_base = report.get("binary_base")
    frames = report.get("native_stack") or []
    annotated = []
    rvas = []
    for frame in frames:
        item = dict(frame)
        is_angelo = bool(_ANGELO_IMAGE.fullmatch(str(frame.get("image") or "")))
        rva = extract_frame_rva(frame, os_name=os_name, image_base=binary_base if is_angelo else None)
        if rva is not None:
            item["rva"] = hex(rva)
            if is_angelo:
                rvas.append(rva)
        annotated.append(item)

    if symbols is not None and rvas:
        lookup = symbolicate_rvas(symbols, rvas, arch=report.get("arch") or "", runner=runner)
        for item in annotated:
            rva_hex = item.get("rva")
            if rva_hex and _ANGELO_IMAGE.fullmatch(str(item.get("image") or "")):
                resolved = lookup.get(int(rva_hex, 16))
                if resolved:
                    item["resolved"] = resolved
    return annotated


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Symbolicate an Angelo crash report (.json or .crash.txt).")
    parser.add_argument("crash_file", type=Path, help="Path to crash report JSON or *.crash.txt log")
    parser.add_argument("--symbols", type=Path, default=None, help="Path to .dSYM, .pdb, or ELF/.debug symbols")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    report = parse_input(args.crash_file)
    frames = symbolicate_report(report, args.symbols)
    if args.json:
        print(json.dumps({"os": report["os"], "uuid": report["binary_uuid"], "frames": frames}, indent=2))
        return 0

    if report["binary_uuid"]:
        print(f"Binary UUID: {report['binary_uuid']}")
    for idx, frame in enumerate(frames):
        rva = frame.get("rva", "")
        resolved = frame.get("resolved") or frame.get("symbol") or "?"
        print(f"{idx:2d}  {frame.get('image', '?'):<24s} {frame.get('address', ''):<18s} {rva:<12s} {resolved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
