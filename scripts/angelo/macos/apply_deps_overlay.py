#!/usr/bin/env python3
"""Apply or revert Angelo's Wave 5 optimized lib53 dylib overlay on an Angelo.app bundle.

Pristine `lib53.noindex/macos_arm64` is NEVER modified.
  --apply  : copies rebuilt optimized dylibs from OVERLAY/lib into Angelo.app/Contents/Resources/lib
  --revert : restores exact pristine dylibs from lib53.noindex/macos_arm64 into Angelo.app/Contents/Resources/lib
  --status : inspects SHA-256 hashes in Angelo.app/Contents/Resources/lib against pristine vs overlay
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys

# Map dylib filename -> relative path inside lib53.noindex/macos_arm64
OVERLAY_MAP: dict[str, str] = {
    "libOpenImageIO_Util.dylib": "openimageio/lib/libOpenImageIO_Util.dylib",
    "liboslexec.dylib": "osl/lib/liboslexec.dylib",
    "liboslcomp.dylib": "osl/lib/liboslcomp.dylib",
    "libOpenImageDenoise_core.dylib": "openimagedenoise/lib/libOpenImageDenoise_core.dylib",
}


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def size_mib(path: str) -> float:
    return os.path.getsize(path) / (1024 * 1024)


def copy_clean(src: str, dst: str) -> None:
    if os.path.exists(dst) or os.path.islink(dst):
        os.unlink(dst)
    shutil.copy2(src, dst)
    os.chmod(dst, 0o755)


def main() -> int:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.abspath(os.path.join(script_dir, "..", "..", ".."))
    default_workspace = os.path.abspath(os.path.join(repo_root, "..", ".."))

    ap = argparse.ArgumentParser(description="Apply or revert Wave 5 optimized lib53 dylibs.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--apply", action="store_true", help="Install optimized overlay dylibs into Angelo.app")
    mode.add_argument("--revert", action="store_true", help="Restore pristine lib53 dylibs into Angelo.app")
    mode.add_argument("--status", action="store_true", help="Check whether overlay or pristine dylibs are active")
    ap.add_argument(
        "--app",
        default=os.path.join(default_workspace, "build-v300-release.noindex", "bin", "Angelo.app"),
        help="Path to Angelo.app",
    )
    ap.add_argument(
        "--overlay-lib",
        default=os.path.join(default_workspace, "build-v300-deps-opt.noindex", "overlay", "lib"),
        help="Directory containing optimized Wave 5 dylibs",
    )
    ap.add_argument(
        "--lib53",
        default=os.path.join(default_workspace, "lib53.noindex", "macos_arm64"),
        help="Path to pristine lib53.noindex/macos_arm64",
    )
    args = ap.parse_args()

    app_lib = os.path.join(args.app, "Contents", "Resources", "lib")
    if not os.path.isdir(app_lib):
        print(f"ERROR: {app_lib} not found", file=sys.stderr)
        return 2

    if args.status:
        for name, rel in OVERLAY_MAP.items():
            dst = os.path.join(app_lib, name)
            ov = os.path.join(args.overlay_lib, name)
            pr = os.path.join(args.lib53, rel)
            if not os.path.exists(dst):
                state = "MISSING"
            else:
                h_dst = sha256_file(dst)
                h_ov = sha256_file(ov) if os.path.exists(ov) else ""
                h_pr = sha256_file(pr) if os.path.exists(pr) else ""
                if h_dst == h_ov:
                    state = f"OVERLAY ({size_mib(dst):.2f} MiB)"
                elif h_dst == h_pr:
                    state = f"PRISTINE ({size_mib(dst):.2f} MiB)"
                else:
                    state = f"CUSTOM ({size_mib(dst):.2f} MiB)"
            print(f"  {name:34s} {state}")
        return 0

    total_before = 0
    total_after = 0
    for name, rel in OVERLAY_MAP.items():
        dst = os.path.join(app_lib, name)
        src = os.path.join(args.overlay_lib, name) if args.apply else os.path.join(args.lib53, rel)
        if not os.path.exists(src):
            print(f"ERROR: source dylib missing: {src}", file=sys.stderr)
            return 1
        before = os.path.getsize(dst) if os.path.exists(dst) else 0
        copy_clean(src, dst)
        after = os.path.getsize(dst)
        total_before += before
        total_after += after
        verb = "OVERLAY" if args.apply else "REVERTED"
        print(f"  [{verb}] {name:34s} {before/1048576:6.2f} -> {after/1048576:6.2f} MiB")

    delta = (total_after - total_before) / 1048576
    print(f"Total across {len(OVERLAY_MAP)} dylibs: {total_before/1048576:.2f} -> {total_after/1048576:.2f} MiB ({delta:+.2f} MiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
