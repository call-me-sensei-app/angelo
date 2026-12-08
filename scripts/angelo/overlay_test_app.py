# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A test app on macOS: a built Angelo.app cloned and given this checkout's scripts and catalogues (never shipped).

    python3 scripts/angelo/overlay_test_app.py --app BUILT.app --base COMMIT --out NEW.app

The commit the built app was made from is ``--base``; it must be a build tree's app (ad-hoc or linker-signed): a
signed release seals its files, and a changed copy is killed by macOS. The clone (APFS, ``cp -c``: it shares the
app's blocks) gets what HEAD changed since then under ``scripts/`` that the app installs (``install_rule.py``, read
from CMake's install rule), files it deleted removed, as the Windows live overlay does (gcp_windows_mcp_live.sh). When ``locale/angelo/po`` changed, every catalogue is compiled into its
``datafiles/locale`` (``i18n/mo.py``): an overlay that left the build's ``angelo.mo`` showed every new string in
English, so captures of new UI read as untranslated (2026-11-27). Native code is the build's: a branch that changes
C or C++ needs a build, and this refuses unless ``--native-ok`` says that change doesn't matter to the test.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ("source", "intern", "extern", "CMakeLists.txt", "build_files")


def changed(base, kind, paths):
    """Paths HEAD changed since ``base`` (``kind``: ``d`` added or changed, ``D`` deleted)."""
    # --no-renames: a renamed file is its old path deleted and its new one added, so the old copy goes too.
    listed = subprocess.run(["git", "-C", str(ROOT), "diff", "--name-only", "--no-renames", "--diff-filter=" + kind,
                             base, "HEAD", "--", *paths], capture_output=True, text=True, check=True).stdout
    return [line for line in listed.splitlines() if line]


def inside(root, relative):
    """``root / relative``, refused when it would leave ``root``."""
    target = (root / relative).resolve()
    if not str(target).startswith(str(root.resolve()) + os.sep):
        raise SystemExit("refused: %s is outside %s" % (relative, root))
    return target


def writable(tree):
    """The owner may write every folder and file under ``tree`` (inside the clone only)."""
    for folder, _names, files in os.walk(tree):
        for path in [Path(folder)] + [Path(folder) / name for name in files]:
            if not path.is_symlink():
                path.chmod(path.stat().st_mode | 0o200)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app", required=True, type=Path)
    parser.add_argument("--base", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--native-ok", action="store_true", help="the native changes since --base don't matter here")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        raise SystemExit("macOS only (Windows: gcp_windows_mcp_live.sh overlays an installed MSI)")
    if args.out.exists():
        raise SystemExit("refused: %s exists; choose a new name" % args.out)
    if (args.app / "Contents/_CodeSignature/CodeResources").is_file():   # A notarized app seals its files:
        raise SystemExit("refused: %s seals its resources (a signed release); a changed copy fails its signature "
                         "and macOS kills what it starts (SIGKILL, exit 137, 2026-11-27). Clone a build tree's app "
                         "(ad-hoc or linker-signed: no resource seal) instead" % args.app)
    native = changed(args.base, "d", NATIVE) + changed(args.base, "D", NATIVE)
    if native and not args.native_ok:
        raise SystemExit("refused: native code changed since %s (%d files); build instead, or --native-ok" % (
            args.base, len(native)))
    subprocess.run(["cp", "-c", "-R", str(args.app), str(args.out)], check=True)
    series = next(path for path in (args.out / "Contents/Resources").iterdir() if (path / "scripts").is_dir())
    scripts = series / "scripts"
    for tree in (scripts, series / "datafiles/locale"):   # A build tree installs its files read-only: the clone's own.
        writable(tree)
    copied = removed = 0
    sys.path.insert(0, str(ROOT / "scripts/angelo"))
    from install_rule import Rule
    rule = Rule()   # Only what a person's install holds (CMake's install rule): release tooling never enters it.
    for path in changed(args.base, "d", ["scripts"]):
        if not rule.ships(path):
            continue
        target = inside(scripts, path[len("scripts/"):])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / path, target)
        copied += 1
    for path in [each for each in changed(args.base, "D", ["scripts"]) if rule.ships(each)]:
        target = inside(scripts, path[len("scripts/"):])
        if target.is_file():
            target.unlink()
            removed += 1
    languages = 0
    if changed(args.base, "d", ["locale/angelo/po"]):
        from i18n import mo
        languages = len(mo.install(ROOT / "locale/angelo/po", series / "datafiles/locale"))
    print("%s: %d copied, %d removed, catalogues %d" % (args.out.name, copied, removed, languages))
    return 0


if __name__ == "__main__":
    sys.exit(main())
