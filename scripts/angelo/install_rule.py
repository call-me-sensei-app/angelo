# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which files under ``scripts/`` the app installs, read from the install rule itself (``source/creator/CMakeLists.txt``).

    git diff --name-only BASE HEAD -- scripts | python3 scripts/angelo/install_rule.py ships

A test app overlays only these (gcp_windows_mcp_live.sh on Windows, overlay_test_app.py on macOS), so the app under
test holds what a person's install holds and nothing else. The rule had been a guess from the install's folders:
``scripts\\angelo`` exists in an install (it holds the runtime commands), so release tooling there (``i18n``, the
PowerShell and shell kits) was copied into the app under test (break-it delta3 SHOULD-3). Here: ``scripts/`` is
installed with the ``PATTERN``/``REGEX`` excludes of its ``install(DIRECTORY ...)``, and of ``scripts/angelo`` only
the files in ``ANGELO_RUNTIME_SCRIPTS``. Development tooling: never installed.
"""

import fnmatch
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CMAKE = ROOT / "source/creator/CMakeLists.txt"


def _uncommented(text):
    """``text`` without CMake line comments (a ``#`` outside a quoted string to the end of its line): a commented-out
    exclude must never count (break-it delta4 NIT-F)."""
    lines = []
    for line in text.splitlines():
        quoted, kept = False, []
        for char in line:
            if char == '"':
                quoted = not quoted
            elif char == "#" and not quoted:
                break
            kept.append(char)
        lines.append("".join(kept).rstrip())
    return "\n".join(lines)


class Rule:
    def __init__(self, text=None):
        text = _uncommented(CMAKE.read_text(encoding="utf-8") if text is None else text)
        start = text.index("    DIRECTORY ${CMAKE_SOURCE_DIR}/scripts\n")
        block = text[start:text.index("\n  )", start)]
        patterns = re.findall(r'PATTERN "([^"]*)" EXCLUDE', block)
        regexes = re.findall(r'REGEX "([^"]*)" EXCLUDE', block)
        # ${FREESTYLE_EXCLUDE_CONDITIONAL} is a build option's: the freestyle scripts are installed (WITH_FREESTYLE).
        known = '${FREESTYLE_EXCLUDE_CONDITIONAL}'
        unread = [p for p in patterns + regexes if "${" in p and p != known]
        unread += [p for p in patterns if "/" in p and any(ch in p for ch in "*?[")]   # CMake's own glob, not ours.
        if unread:
            raise ValueError("install_rule can't read these excludes faithfully: %s" % ", ".join(unread))
        self.patterns = [p.casefold() for p in patterns if p != known]
        # CMake matches case-insensitively on Windows and macOS, the platforms a test app runs on.
        self.regexes = [re.compile(r, re.IGNORECASE) for r in regexes]
        runtime = re.search(r"set\(ANGELO_RUNTIME_SCRIPTS\s(.*?)\)", text, re.S)
        if not self.patterns or not self.regexes or runtime is None:
            raise ValueError("the scripts install rule is not where install_rule reads it: update install_rule.py")
        self.runtime = set(runtime.group(1).split())
        if not self.runtime or not all(re.fullmatch(r"[\w.-]+\.py", name) for name in self.runtime):
            raise ValueError("ANGELO_RUNTIME_SCRIPTS holds something other than file names: %s" % sorted(self.runtime))

    def ships(self, path):
        """Whether ``path`` (repository-relative, ``scripts/...``) is in a person's install."""
        parts = Path(path).as_posix().split("/")
        if parts[0] != "scripts" or len(parts) < 2:
            return False
        if parts[1].casefold() == "angelo" and len(parts) == 3 and parts[2] in self.runtime:
            return True   # install(FILES ${ANGELO_RUNTIME_SCRIPTS} ...): those files by name, nothing else there.
        for index in range(1, len(parts)):   # CMake matches a pattern against the path of each entry it walks.
            entry = "/" + "/".join(parts[:index + 1])
            name = parts[index].casefold()
            if any(regex.search(entry) for regex in self.regexes):
                return False
            for pattern in self.patterns:
                if "/" in pattern:
                    if ("/" + "/".join(parts[1:index + 1])).casefold().endswith("/" + pattern):
                        return False
                elif fnmatch.fnmatchcase(name, pattern):
                    return False
        return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["ships"]:
        raise SystemExit("usage: install_rule.py ships < paths")
    rule = Rule()
    for line in sys.stdin:
        if line.strip() and rule.ships(line.strip()):
            print(line.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
