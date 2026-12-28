# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless batch MoCap folder pipeline (C3D/AMCAP/BVH/FBX/JSON/MP4 -> Clean -> Export).

Safety invariants:
- Strictly refuses overwriting input source files (writes cleanly to ``output_dir`` with suffixed names).
- Respects workspace path confinement (``v300_path_guard``).
"""

from __future__ import annotations

from pathlib import Path

SUPPORTED_EXTS = frozenset({".c3d", ".amcap", ".bvh", ".fbx", ".json", ".mp4", ".mov"})


def run_batch_folder(
    context,
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    target_name: str,
    clean: bool = True,
    pin_contacts: bool = True,
    make_loop: bool = False,
    export_format: str = "GLB",
    max_files: int = 128,
) -> dict:
    """Process every supported MoCap file in ``input_dir`` and export cleaned clips to ``output_dir``."""
    import bpy
    from ....v300_path_guard import require_read_path, require_write_path

    in_path = Path(require_read_path(input_dir)).resolve()
    out_path = Path(require_write_path(output_dir)).resolve()
    if not in_path.is_dir():
        raise FileNotFoundError(f"Input directory not found: {in_path}")
    out_path.mkdir(parents=True, exist_ok=True)

    files = sorted(p for p in in_path.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)[:int(max_files)]
    fmt = str(export_format or "GLB").upper()
    ext_map = {"BLEND": ".blend", "GLB": ".glb", "FBX": ".fbx", "BVH": ".bvh"}
    out_ext = ext_map.get(fmt, ".glb")

    from .ops import apply_mocap_studio_ops

    results = []
    succeeded = 0
    failed = 0

    for src in files:
        stem = src.stem
        dst = out_path / f"{stem}_mocap_clean{out_ext}"
        # Never overwrite source file under any circumstance
        if dst.resolve() == src.resolve():
            dst = out_path / f"{stem}_processed{out_ext}"

        try:
            imp_op = "VIDEO" if src.suffix.lower() in (".mp4", ".mov") else "IMPORT"
            r_imp = apply_mocap_studio_ops(context, {
                "kind": "mocap_studio_ops",
                "target": target_name,
                "parameters": {"operation": imp_op, "target": target_name, "args": {"filepath": str(src)}},
            })
            if not r_imp.get("ok"):
                failed += 1
                results.append({"file": src.name, "ok": False, "stage": imp_op, "error": r_imp.get("message", "failed")})
                continue

            if clean:
                apply_mocap_studio_ops(context, {
                    "kind": "mocap_studio_ops",
                    "target": target_name,
                    "parameters": {"operation": "CLEAN", "target": target_name, "args": {"mode": "FIX"}},
                })
            if pin_contacts:
                apply_mocap_studio_ops(context, {
                    "kind": "mocap_studio_ops",
                    "target": target_name,
                    "parameters": {"operation": "CONTACTS", "target": target_name, "args": {"mode": "PIN"}},
                })
            if make_loop:
                apply_mocap_studio_ops(context, {
                    "kind": "mocap_studio_ops",
                    "target": target_name,
                    "parameters": {"operation": "LOOP", "target": target_name, "args": {}},
                })

            if fmt == "BLEND":
                bpy.ops.wm.save_as_mainfile(filepath=str(dst), copy=True)
            elif fmt == "GLB":
                bpy.ops.export_scene.gltf(filepath=str(dst), export_format="GLB")
            elif fmt == "FBX":
                bpy.ops.export_scene.fbx(filepath=str(dst))
            elif fmt == "BVH":
                bpy.ops.export_anim.bvh(filepath=str(dst))

            succeeded += 1
            results.append({"file": src.name, "ok": True, "output": str(dst)})
        except Exception as exc:
            failed += 1
            results.append({"file": src.name, "ok": False, "error": str(exc)})

    return {
        "input_dir": str(in_path),
        "output_dir": str(out_path),
        "total": len(files),
        "succeeded": succeeded,
        "failed": failed,
        "items": results[:16],
    }
