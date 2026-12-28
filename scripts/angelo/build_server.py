#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform build helper for ``angelo-server`` across macOS, Windows, and Linux.

Replaces Linux-only build assumptions with a single standard Python CLI that resolves the host OS,
CMake preset, generator flags, parallel job count, and bundled agent runtime directory consistently
across macOS (Metal/CPU), Windows (CUDA/HIP/CPU), and Linux (CUDA/EGL/CPU).
"""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

VARIANTS = ("cpu", "gpu")
PLATFORM_KEYS = {
    "darwin": "macos",
    "win32": "windows",
    "linux": "linux",
}


def detect_platform(platform=None):
    raw = str(platform or sys.platform).lower()
    if raw.startswith("linux"):
        return "linux"
    if raw in ("darwin", "macos"):
        return "macos"
    if raw in ("win32", "windows"):
        return "windows"
    raise ValueError(f"Unsupported host platform for angelo-server build: {raw!r}")


def resolve_build_plan(variant="cpu", *, root_dir=None, platform=None, environ=None,
                       build_dir=None, install_dir=None, jobs=None, agent_runtime_dir=None,
                       require_agent_runtime=None):
    """Compute a deterministic cross-platform CMake configure/build/install plan (pure, testable)."""
    var = str(variant or "cpu").strip().lower()
    if var not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")
    env = os.environ if environ is None else environ
    plat = detect_platform(platform)
    root = Path(root_dir).resolve() if root_dir else Path(__file__).resolve().parents[2]
    parent = root.parent

    preset = root / "build_files" / "cmake" / "config" / f"angelo_server_{var}.cmake"
    if not preset.is_file():
        raise FileNotFoundError(f"Missing CMake preset: {preset}")

    bdir = Path(build_dir or env.get("ANGELO_SERVER_BUILD_DIR") or (parent / f"build-angelo-server-{plat}-{var}")).resolve()
    idir = Path(install_dir or env.get("ANGELO_SERVER_INSTALL_DIR") or (bdir / "install")).resolve()
    njobs = int(jobs or env.get("ANGELO_BUILD_JOBS") or os.cpu_count() or 8)

    rt_raw = agent_runtime_dir if agent_runtime_dir is not None else env.get("ANGELO_AGENT_RUNTIME_DIR", "")
    rt_dir = Path(rt_raw).resolve() if str(rt_raw or "").strip() else None
    if rt_dir is None:
        default_rt = root / "release" / f"agent-runtime-{plat}"
        if default_rt.is_dir():
            rt_dir = default_rt

    req_rt = (
        str(env.get("ANGELO_REQUIRE_AGENT_RUNTIME", "ON")).strip().upper()
        if require_agent_runtime is None
        else ("ON" if require_agent_runtime else "OFF")
    )

    configure = [
        "cmake", "-S", str(root), "-B", str(bdir),
        "-C", str(preset),
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DCMAKE_INSTALL_PREFIX={idir}",
    ]
    # Per-OS GPU/CPU flags live in build_files/cmake/config/angelo_server_{cpu,gpu}.cmake (single source of truth).

    if rt_dir is not None:
        configure.extend([
            f"-DANGELO_AGENT_RUNTIME_DIR={rt_dir}",
            f"-DANGELO_REQUIRE_AGENT_RUNTIME={req_rt}",
        ])

    build = ["cmake", "--build", str(bdir), "--parallel", str(max(1, njobs))]
    install = ["cmake", "--install", str(bdir)]
    if plat == "windows":
        build.extend(["--config", "Release"])
        install.extend(["--config", "Release"])

    return {
        "platform": plat,
        "variant": var,
        "preset": preset,
        "build_dir": bdir,
        "install_dir": idir,
        "jobs": max(1, njobs),
        "agent_runtime_dir": rt_dir,
        "require_agent_runtime": req_rt,
        "configure_cmd": configure,
        "build_cmd": build,
        "install_cmd": install,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Cross-platform builder for angelo-server (macOS, Windows, Linux).")
    ap.add_argument("variant", nargs="?", default="cpu", choices=VARIANTS, help="Server variant: cpu or gpu.")
    ap.add_argument("--platform", choices=("macos", "windows", "linux"), default=None,
                    help="Override detected host platform (mainly for --dry-run inspection).")
    ap.add_argument("--build-dir", default=None)
    ap.add_argument("--install-dir", default=None)
    ap.add_argument("--jobs", type=int, default=None)
    ap.add_argument("--agent-runtime-dir", default=None)
    ap.add_argument("--dry-run", action="store_true", help="Print commands without executing cmake.")
    args = ap.parse_args(argv)

    plan = resolve_build_plan(
        args.variant, platform=args.platform, build_dir=args.build_dir,
        install_dir=args.install_dir, jobs=args.jobs, agent_runtime_dir=args.agent_runtime_dir,
    )
    if plan["agent_runtime_dir"] is None and plan["require_agent_runtime"] == "ON":
        print(
            f"WARNING: ANGELO_AGENT_RUNTIME_DIR not set for {plan['platform']}; set ANGELO_AGENT_RUNTIME_DIR "
            "to bundle Codex (or ANGELO_REQUIRE_AGENT_RUNTIME=OFF for stateless-only).",
            file=sys.stderr,
        )
    if args.dry_run:
        for key in ("configure_cmd", "build_cmd", "install_cmd"):
            print(" ".join(plan[key]))
        return 0
    if not shutil.which("cmake"):
        print("ERROR: cmake not found on PATH", file=sys.stderr)
        return 1
    for cmd in (plan["configure_cmd"], plan["build_cmd"], plan["install_cmd"]):
        subprocess.run(cmd, check=True)
    print(f"Built angelo-server ({plan['platform']}/{plan['variant']}) -> {plan['install_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
