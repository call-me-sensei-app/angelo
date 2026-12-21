#!/usr/bin/env python3
"""Generate macOS exported-symbols list and archive undef response file for Angelo's lazy bridges.

Reads the base allowlist (source/creator/symbols_apple_exported.map), inspects undefined
symbols of all built lazy bridge dylibs (libangelo_usd_bridge.dylib, libangelo_osl_bridge.dylib),
intersects them with symbols defined by Angelo's static archives and creator objects, and emits:
  1. --out-map : combined -Wl,-exported_symbols_list file
  2. --out-rsp : response file of -Wl,-u,<sym> entries ensuring ld64 pulls any archive member
                 required by a bridge even if Angelo core doesn't reference it directly.
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor


def nm_undef(path: str) -> set[str]:
    out = subprocess.check_output(["nm", "-u", path], text=True, stderr=subprocess.DEVNULL)
    return {line.strip() for line in out.splitlines() if line.strip() and not line.endswith(":")}


def nm_weak_data(path: str) -> set[str]:
    """Return weak external data/const/bss symbols defined in a bridge dylib.

    These C++ inline/template singletons (e.g., blender::detail::cpp_type_impl<T>,
    blenlib_detail::info_for_inline<...>, _ustr static entries) MUST be exported by the main
    Angelo executable too so macOS dyld coalesces them to one address across Angelo and bridges.
    """
    out = subprocess.check_output(["nm", "-m", path], text=True, stderr=subprocess.DEVNULL)
    syms: set[str] = set()
    for line in out.splitlines():
        if "weak external " not in line:
            continue
        if "(__DATA," not in line and "(__DATA_CONST," not in line:
            continue
        sym = line.rsplit("weak external ", 1)[1].strip()
        if sym:
            syms.add(sym)
    return syms


def nm_defined(path: str) -> set[str]:
    out = subprocess.check_output(["nm", "-g", "-U", path], text=True, stderr=subprocess.DEVNULL)
    syms: set[str] = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] in ("T", "D", "B", "S", "C", "R"):
            syms.add(parts[2])
    return syms


def matches_base_allowlist(sym: str) -> bool:
    return (
        sym == "_main"
        or sym == "_PY_TIMEOUT_MAX"
        or sym.startswith("_Py")
        or sym.startswith("__Py")
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-map", required=True)
    ap.add_argument("--lib-dir", required=True)
    ap.add_argument("--extra-obj-dir", action="append", default=[])
    ap.add_argument("--bridge", action="append", default=[])
    ap.add_argument("--out-map", required=True)
    ap.add_argument("--out-rsp", required=True)
    args = ap.parse_args()

    with open(args.base_map, "r", encoding="utf-8") as f:
        base_lines = [line.rstrip("\n") for line in f]

    bridges = [b for b in args.bridge if b and os.path.exists(b)]
    if not bridges:
        with open(args.out_map, "w", encoding="utf-8") as f:
            f.write("\n".join(base_lines) + "\n")
        with open(args.out_rsp, "w", encoding="utf-8") as f:
            f.write("")
        return 0

    bridge_undefs: set[str] = set()
    bridge_weak_data: set[str] = set()
    for b in bridges:
        bridge_undefs |= nm_undef(b)
        bridge_weak_data |= nm_weak_data(b)

    # Filter out symbols already covered by the base allowlist.
    candidate_undefs = {s for s in bridge_undefs if not matches_base_allowlist(s)}
    candidate_weak = {s for s in bridge_weak_data if not matches_base_allowlist(s)}

    # Collect all archives and creator object files.
    scan_paths: list[str] = sorted(glob.glob(os.path.join(args.lib_dir, "lib*.a")))
    for obj_dir in args.extra_obj_dir:
        if os.path.isdir(obj_dir):
            for root, _dirs, files in os.walk(obj_dir):
                for fn in files:
                    if fn.endswith(".o"):
                        scan_paths.append(os.path.join(root, fn))

    blender_defs: set[str] = set()
    with ThreadPoolExecutor(max_workers=min(12, max(1, os.cpu_count() or 4))) as pool:
        for defined in pool.map(nm_defined, scan_paths):
            blender_defs |= defined

    needed_undef = sorted(candidate_undefs & blender_defs)
    needed_weak = sorted((candidate_weak & blender_defs) - set(needed_undef))
    needed = sorted(set(needed_undef) | set(needed_weak))

    map_content = (
        "\n".join(base_lines)
        + "\n# Auto-generated bridge exports ("
        + str(len(needed))
        + " symbols: "
        + str(len(needed_undef))
        + " undef + "
        + str(len(needed_weak))
        + " weak-coalesced)\n"
        + "\n".join(needed)
        + ("\n" if needed else "")
    )
    # Force archive pull for undefs AND shared weak singletons (e.g. CPPType::get<T>).
    rsp_content = "".join(f"-Wl,-u,{sym}\n" for sym in needed)

    # Only rewrite if changed so timestamps stay clean.
    for out_path, content in ((args.out_map, map_content), (args.out_rsp, rsp_content)):
        old = None
        if os.path.exists(out_path):
            with open(out_path, "r", encoding="utf-8") as f:
                old = f.read()
        if old != content:
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(content)

    print(
        f"[gen_bridge_exports] bridges={len(bridges)} undefs={len(bridge_undefs)} "
        f"weak_data={len(bridge_weak_data)} exported_for_bridges={len(needed)} "
        f"(undef={len(needed_undef)}, weak={len(needed_weak)})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
