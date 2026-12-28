#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform (macOS, Windows, Linux) Angelo v4.0.0 full-feature & crash regression runner.

Runs every stability layer in isolated subprocesses so native crashes (SIGSEGV/SIGABRT/SIGBUS or
Windows NTSTATUS access violations) and process-global lazy-init bugs (like OpenVDB Issue #14)
are caught cleanly and summarized into both JSON and Markdown reports.

Phases:
  1. native        - Host-Python discovery, prompt-budget, colour-audit, OptiX/web_export/vision/crash unit tests
  2. crash_fixes   - Live Blender crash regression matrix (Issue #14 OpenVDB, OIIO, Cycles, null ctx, confinement)
  3. full_feature  - Live Blender full-feature stability suite (all 49 studios, modifiers, engines, I/O, APVM-Lite)
  4. e2e_v400      - All live headless `test_blender_v400_*.py` E2E test suites
  5. e2e_v3        - All live headless `test_blender_v3*.py` E2E regression suites

Usage::

    python3 scripts/angelo/run_v400_regression_suite.py --angelo /path/to/Angelo
    python3 scripts/angelo/run_v400_regression_suite.py --quick
    python3 scripts/angelo/run_v400_regression_suite.py --phases crash_fixes,full_feature --report-dir ./qa-out
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = ROOT / "tests/python/angelo_agent"

ALL_PHASES = ("native", "crash_fixes", "full_feature", "e2e_v400", "e2e_v3")
QUICK_PHASES = ("native", "crash_fixes", "full_feature")

# Curated high-signal host-Python unit & contract tests (fast, cross-platform, zero network/GPU).
NATIVE_TESTS = (
    "test_native_v400_release_fixes.py",
    "test_native_colour_audit.py",
    "test_native_crash_symbolicate.py",
    "test_native_web_export_wait.py",
    "test_native_endpoint_vision.py",
    "test_native_v400_agent_discovery.py",
    "test_native_v400_unified_headless_mcp.py",
    "test_native_external_mcp.py",
    "test_native_feature_guide.py",
    "test_native_release_notes.py",
)

CRASH_FIX_BLENDER_TESTS = (
    "test_blender_v400_crash_fixes.py",
    "test_blender_confinement_pipeline.py",
)

FULL_FEATURE_BLENDER_TESTS = (
    "test_blender_v400_full_feature_stability.py",
)

# Windows fatal crash exit codes (unsigned 32-bit or signed 32-bit equivalents).
_WIN_CRASH_CODES = {
    0xC0000005: "STATUS_ACCESS_VIOLATION",
    0xC000001D: "STATUS_ILLEGAL_INSTRUCTION",
    0xC00000FD: "STATUS_STACK_OVERFLOW",
    0xC0000409: "STATUS_STACK_BUFFER_OVERRUN",
    0xC0000374: "STATUS_HEAP_CORRUPTION",
    0xC0000094: "STATUS_INTEGER_DIVIDE_BY_ZERO",
    0x80000003: "STATUS_BREAKPOINT",
    0x40000015: "STATUS_FATAL_APP_EXIT",
}


@dataclass
class CaseResult:
    phase: str
    name: str
    kind: str  # "native" | "blender" | "script"
    status: str  # "PASS" | "FAIL" | "CRASH" | "TIMEOUT" | "SKIP"
    returncode: int
    duration_s: float
    crash_reason: str = ""
    tail: str = ""


def _describe_crash(rc: int) -> str:
    if rc == 0:
        return ""
    if sys.platform != "win32":
        if rc < 0:
            sig = -rc
            try:
                sig_name = signal.Signals(sig).name
            except ValueError:
                sig_name = f"SIG{sig}"
            return f"killed by signal {sig_name} ({sig})"
        if rc >= 128:
            sig = rc - 128
            try:
                sig_name = signal.Signals(sig).name
            except ValueError:
                sig_name = f"SIG{sig}"
            return f"exit {rc} (signal {sig_name})"
        return ""
    u32 = rc & 0xFFFFFFFF
    if u32 in _WIN_CRASH_CODES:
        return f"{_WIN_CRASH_CODES[u32]} (0x{u32:08X})"
    if u32 >= 0xC0000000:
        return f"NTSTATUS 0x{u32:08X}"
    return ""


def _find_angelo_binary(explicit: Optional[str]) -> Optional[Path]:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if p.is_dir() and sys.platform == "darwin" and p.name.endswith(".app"):
            cand = p / "Contents/MacOS/Angelo"
            if cand.is_file():
                return cand
        return p if p.is_file() else None

    env_bin = os.environ.get("ANGELO_BIN")
    if env_bin:
        p = Path(env_bin).expanduser().resolve()
        if p.is_file():
            return p

    # Cross-platform build folder search around the repository / worktree root.
    search_roots = [ROOT, ROOT.parent, ROOT.parent.parent]
    rel_candidates = (
        ["bin/Angelo.app/Contents/MacOS/Angelo", "bin/Blender.app/Contents/MacOS/Blender"]
        if sys.platform == "darwin"
        else ["bin/Release/angelo.exe", "bin/angelo.exe", "bin/Release/blender.exe", "bin/blender.exe"]
        if sys.platform == "win32"
        else ["bin/angelo", "bin/blender"]
    )

    preferred_dirs = (
        "build-v400-stability.noindex",
        "build-v400-release.noindex",
        "build_darwin",
        "build_windows_x64_vc17_Release",
        "build_linux",
        "build",
    )
    for base in search_roots:
        for dname in preferred_dirs:
            bdir = base / dname
            if not bdir.is_dir():
                continue
            for rel in rel_candidates:
                cand = bdir / rel
                if cand.is_file():
                    return cand
    return None


def _find_bundled_python(angelo_bin: Optional[Path]) -> str:
    """Prefer Angelo's bundled Python (which includes numpy, etc.) for native tests when available."""
    if angelo_bin is not None:
        if sys.platform == "darwin":
            # .../Angelo.app/Contents/MacOS/Angelo -> .../Contents/Resources/5.3/python/bin/python3.13
            res_root = angelo_bin.parent.parent / "Resources"
            for cand in sorted(res_root.glob("*/python/bin/python3*"), reverse=True):
                if cand.is_file() and os.access(cand, os.X_OK):
                    return str(cand)
        elif sys.platform == "win32":
            for cand in sorted(angelo_bin.parent.glob("*/python/bin/python.exe"), reverse=True):
                if cand.is_file():
                    return str(cand)
        else:
            for cand in sorted(angelo_bin.parent.glob("*/python/bin/python3*"), reverse=True):
                if cand.is_file() and os.access(cand, os.X_OK):
                    return str(cand)
    return sys.executable


def _discover_blender_tests(pattern: str, *, include_gui: bool, exclude: set[str]) -> List[Path]:
    out = []
    for p in sorted(TESTS_DIR.glob(pattern)):
        if p.name in exclude:
            continue
        if not include_gui and ("_gui" in p.stem or p.stem.endswith("_ui_live")):
            continue
        out.append(p)
    return out


def _run_subprocess(
    cmd: List[str],
    *,
    phase: str,
    name: str,
    kind: str,
    timeout: int,
    env: dict,
    cwd: Path,
) -> CaseResult:
    t0 = time.monotonic()
    tmp_dir = Path(tempfile.gettempdir())
    crash_mtimes_before = {
        p: p.stat().st_mtime for p in tmp_dir.glob("*.crash.txt") if p.is_file()
    }

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        dt = round(time.monotonic() - t0, 2)
        combined = (proc.stdout or "") + ("\n--- STDERR ---\n" + proc.stderr if proc.stderr else "")
        crash_reason = _describe_crash(proc.returncode)

        # Also detect any *.crash.txt written during this run (angelo.crash.txt or <scene>.crash.txt).
        for crash_log in sorted(tmp_dir.glob("*.crash.txt")):
            if crash_log.is_file() and crash_log.stat().st_mtime > crash_mtimes_before.get(crash_log, 0.0):
                crash_snippet = crash_log.read_text(encoding="utf-8", errors="replace")[:800]
                if not crash_reason:
                    crash_reason = f"{crash_log.name} written during test"
                combined += f"\n--- {crash_log.name} ---\n" + crash_snippet
                break

        if proc.returncode == 0 and not crash_reason:
            # Guard against Blender tests that print JSON {"success": false} with exit 0.
            if '"success": false' in combined and "test_blender_confinement" in name:
                return CaseResult(phase, name, kind, "FAIL", 1, dt, "", combined[-1600:])
            return CaseResult(phase, name, kind, "PASS", 0, dt)
        status = "CRASH" if crash_reason else "FAIL"
        # Strip trailing nanobind leak chatter if present so unittest tracebacks remain visible in tail.
        cleaned = combined.split("nanobind: leaked ", 1)[0].rstrip() or combined
        return CaseResult(phase, name, kind, status, proc.returncode, dt, crash_reason, cleaned[-2500:])
    except subprocess.TimeoutExpired as exc:
        dt = round(time.monotonic() - t0, 2)
        out = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CaseResult(phase, name, kind, "TIMEOUT", -1, dt, f"timed out after {timeout}s", (out + "\n" + err)[-1600:])


def _write_reports(report_dir: Path, angelo_bin: Optional[Path], results: List[CaseResult], total_s: float) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    counts = {k: sum(1 for r in results if r.status == k) for k in ("PASS", "FAIL", "CRASH", "TIMEOUT", "SKIP")}
    payload = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "angelo_bin": str(angelo_bin) if angelo_bin else None,
        "total_duration_s": round(total_s, 2),
        "counts": counts,
        "success": counts["FAIL"] == 0 and counts["CRASH"] == 0 and counts["TIMEOUT"] == 0,
        "results": [asdict(r) for r in results],
    }
    (report_dir / "regression_report.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        "# Angelo v4.0.0 Stability & Regression Report",
        "",
        f"- **Platform**: `{platform.platform()}` (`{platform.machine()}`)",
        f"- **Binary**: `{angelo_bin or 'N/A'}`",
        f"- **Duration**: `{total_s:.1f}s`",
        f"- **Summary**: PASS={counts['PASS']} | FAIL={counts['FAIL']} | CRASH={counts['CRASH']} | TIMEOUT={counts['TIMEOUT']} | SKIP={counts['SKIP']}",
        "",
        "| Phase | Test | Status | Time (s) | Notes |",
        "| :--- | :--- | :---: | ---: | :--- |",
    ]
    for r in results:
        note = r.crash_reason or (f"rc={r.returncode}" if r.status != "PASS" else "")
        lines.append(f"| `{r.phase}` | `{r.name}` | **{r.status}** | {r.duration_s:.2f} | {note} |")

    bad = [r for r in results if r.status in ("FAIL", "CRASH", "TIMEOUT")]
    if bad:
        lines.extend(["", "## Failure & Crash Details", ""])
        for r in bad:
            lines.extend([
                f"### {r.phase} / {r.name} ({r.status}, rc={r.returncode})",
                "",
                "```text",
                r.tail.strip() or "(no output captured)",
                "```",
                "",
            ])
    (report_dir / "regression_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Angelo v4.0.0 cross-platform full-feature & crash regression runner.")
    parser.add_argument("--angelo", help="Path to Angelo executable (or macOS .app bundle). Auto-detected if omitted.")
    parser.add_argument(
        "--phases",
        default=",".join(ALL_PHASES),
        help=f"Comma-separated phases to run (choices: {','.join(ALL_PHASES)}).",
    )
    parser.add_argument("--quick", action="store_true", help=f"Shortcut for --phases {','.join(QUICK_PHASES)}.")
    parser.add_argument("--filter", default="", help="Only run tests whose name contains this substring.")
    parser.add_argument("--timeout", type=int, default=180, help="Per-test timeout in seconds (default: 180).")
    parser.add_argument("--include-gui", action="store_true", help="Include GUI tests (*_gui.py).")
    parser.add_argument(
        "--addon-source",
        choices=("checkout", "app"),
        default="checkout",
        help="Which angelo_agent copy Blender suites import via ANGELO_EVAL_ADDON (default: checkout).",
    )
    parser.add_argument("--report-dir", help="Directory for regression_report.json and regression_report.md.")
    args = parser.parse_args(argv)

    phases = list(QUICK_PHASES) if args.quick else [p.strip() for p in args.phases.split(",") if p.strip()]
    unknown = [p for p in phases if p not in ALL_PHASES]
    if unknown:
        print(f"ERROR: Unknown phase(s): {unknown}. Valid: {ALL_PHASES}", file=sys.stderr)
        return 2

    needs_blender = any(p != "native" for p in phases)
    angelo_bin = _find_angelo_binary(args.angelo)
    if needs_blender and angelo_bin is None:
        print("ERROR: Could not locate Angelo binary. Pass --angelo /path/to/Angelo or set ANGELO_BIN.", file=sys.stderr)
        return 2

    report_dir = Path(args.report_dir).expanduser().resolve() if args.report_dir else (
        Path(tempfile.gettempdir()) / "angelo-v400-regression-report"
    )
    env = os.environ.copy()
    env["ANGELO_DISABLE_KEYCHAIN"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    if str(TESTS_DIR) not in sys.path:
        sys.path.insert(0, str(TESTS_DIR))
    import eval_addon_source as addon_source
    env.setdefault(addon_source.ENV, args.addon_source)

    def _matches(name: str) -> bool:
        return not args.filter or args.filter.lower() in name.lower()

    results: List[CaseResult] = []
    t_start = time.monotonic()

    print(f"=== Angelo v4.0.0 Regression Suite ({platform.system()} {platform.machine()}) ===", flush=True)
    if angelo_bin:
        print(f"Binary: {angelo_bin}", flush=True)
    print(f"Phases: {', '.join(phases)}", flush=True)

    # Phase 1: Native host unit & contract suites + prompt_audit.py
    if "native" in phases:
        py_exe = _find_bundled_python(angelo_bin)
        print(f"\n--- Phase 1: native (python={py_exe}) ---", flush=True)
        for fname in NATIVE_TESTS:
            if not _matches(fname):
                continue
            test_path = TESTS_DIR / fname
            if not test_path.is_file():
                results.append(CaseResult("native", fname, "native", "SKIP", 0, 0.0, "file not present"))
                continue
            res = _run_subprocess(
                [py_exe, "-B", str(test_path)],
                phase="native",
                name=fname,
                kind="native",
                timeout=args.timeout,
                env=env,
                cwd=ROOT,
            )
            results.append(res)
            print(f"  [{res.status:7s}] {res.name} ({res.duration_s:.2f}s) {res.crash_reason}", flush=True)

        prompt_audit = ROOT / "scripts/angelo/prompt_audit.py"
        if prompt_audit.is_file() and _matches("prompt_audit.py"):
            res = _run_subprocess(
                [py_exe, "-B", str(prompt_audit), "sources"],
                phase="native",
                name="prompt_audit.py",
                kind="script",
                timeout=args.timeout,
                env=env,
                cwd=ROOT,
            )
            results.append(res)
            print(f"  [{res.status:7s}] {res.name} ({res.duration_s:.2f}s) {res.crash_reason}", flush=True)

    def _run_blender_phase(phase: str, test_paths: List[Path], *, eager_register: bool = False) -> None:
        print(f"\n--- Phase: {phase} ({len(test_paths)} suites) ---", flush=True)
        assert angelo_bin is not None
        for tp in test_paths:
            if not _matches(tp.name):
                continue
            if not tp.is_file():
                results.append(CaseResult(phase, tp.name, "blender", "SKIP", 0, 0.0, "file not present"))
                continue
            sub_env = env.copy()
            # Keep scratch QA dirs clean and under system temp (never inside dot-directories like ~/.gemini
            # which script confinement treats as private folders).
            qa_tmp = Path(tempfile.gettempdir()) / "angelo-v400-qa-tmp" / tp.stem
            shutil.rmtree(qa_tmp, ignore_errors=True)
            sub_env["ANGELO_QA_DIR"] = str(qa_tmp)
            if eager_register:
                sub_env["ANGELO_EAGER_REGISTER"] = "1"
            cmd = [
                str(angelo_bin),
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                str(tp),
            ]
            res = _run_subprocess(
                cmd,
                phase=phase,
                name=tp.name,
                kind="blender",
                timeout=args.timeout,
                env=sub_env,
                cwd=ROOT,
            )
            results.append(res)
            print(f"  [{res.status:7s}] {res.name} ({res.duration_s:.2f}s) {res.crash_reason}", flush=True)

    if "crash_fixes" in phases:
        _run_blender_phase("crash_fixes", [TESTS_DIR / f for f in CRASH_FIX_BLENDER_TESTS], eager_register=False)

    if "full_feature" in phases:
        _run_blender_phase("full_feature", [TESTS_DIR / f for f in FULL_FEATURE_BLENDER_TESTS], eager_register=False)

    if "e2e_v400" in phases:
        already = set(CRASH_FIX_BLENDER_TESTS) | set(FULL_FEATURE_BLENDER_TESTS)
        v400_tests = _discover_blender_tests("test_blender_v400_*.py", include_gui=args.include_gui, exclude=already)
        _run_blender_phase("e2e_v400", v400_tests, eager_register=True)

    if "e2e_v3" in phases:
        v3_tests = _discover_blender_tests("test_blender_v3*.py", include_gui=args.include_gui, exclude=set())
        _run_blender_phase("e2e_v3", v3_tests, eager_register=True)

    total_s = time.monotonic() - t_start
    _write_reports(report_dir, angelo_bin, results, total_s)

    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")
    crashed = sum(1 for r in results if r.status == "CRASH")
    timed_out = sum(1 for r in results if r.status == "TIMEOUT")
    skipped = sum(1 for r in results if r.status == "SKIP")

    print(
        f"\n=== DONE in {total_s:.1f}s: PASS={passed} FAIL={failed} CRASH={crashed} TIMEOUT={timed_out} SKIP={skipped} ===",
        flush=True,
    )
    print(f"Report: {report_dir / 'regression_report.md'}", flush=True)
    return 0 if (failed == 0 and crashed == 0 and timed_out == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
