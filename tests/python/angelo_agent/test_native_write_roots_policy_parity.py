# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host parity tests between C confinement tables and Python ``write_roots_policy``.

Parses ``source/blender/python/intern/bpy_angelo_guard_confine_startup_names.cc`` (``code[]``,
``windows_command_suffix``, ``native_loader_suffix``) and
``source/blender/python/intern/bpy_angelo_guard_confine_startup.hh`` (``git_hook_names``) so
``CODE_SUFFIXES | _BUNDLE_SUFFIXES`` and ``GIT_HOOK_NAMES`` can never drift from C.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
INTERN = ROOT / "source/blender/python/intern"
STARTUP_NAMES_CC = INTERN / "bpy_angelo_guard_confine_startup_names.cc"
STARTUP_HH = INTERN / "bpy_angelo_guard_confine_startup.hh"
WRITE_POLICY_CC = INTERN / "bpy_angelo_guard_confine_write_policy.cc"
WRITE_BASES_CC = INTERN / "bpy_angelo_guard_confine_write_bases.cc"
COMMAND_ROOTS_CC = INTERN / "bpy_angelo_guard_confine_command_roots.cc"
GIT_POLICY_CC = INTERN / "bpy_angelo_guard_confine_git_policy.cc"

sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import write_roots_policy as policy  # noqa: E402

_STRING_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _strip_cpp_comments(source):
    """Remove C/C++ line and block comments while preserving string literals."""
    out = []
    i, n = 0, len(source)
    while i < n:
        ch = source[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if source[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if source[j] == '"':
                    j += 1
                    break
                j += 1
            out.append(source[i:j])
            i = j
        elif ch == "/" and i + 1 < n and source[i + 1] == "/":
            nl = source.find("\n", i + 2)
            i = n if nl < 0 else nl
        elif ch == "/" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _balanced_braces(text, open_index):
    """Return substring inside ``{ ... }`` starting at ``open_index`` (inclusive), or None."""
    if open_index < 0 or open_index >= len(text) or text[open_index] != "{":
        return None
    depth, i, n = 0, open_index, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[open_index:i + 1]
        i += 1
    return None


def extract_array_strings(source, symbol):
    """Extract double-quoted string literals from a C++ array/initializer named ``symbol``."""
    clean = _strip_cpp_comments(source)
    pattern = re.compile(r"\b%s\s*(?:\[[^\]]*\])?\s*=\s*\{" % re.escape(symbol))
    found = set()
    for match in pattern.finditer(clean):
        block = _balanced_braces(clean, match.end() - 1)
        if block is not None:
            found.update(_STRING_RE.findall(block))
    return found


def extract_function_strings(source, symbol):
    """Extract double-quoted string literals from a C++ function definition named ``symbol``."""
    clean = _strip_cpp_comments(source)
    pattern = re.compile(r"\b%s\s*\(" % re.escape(symbol))
    found = set()
    for match in pattern.finditer(clean):
        # Walk to matching ')' of the parameter list.
        depth, i, n = 1, match.end(), len(clean)
        while i < n and depth > 0:
            if clean[i] == "(":
                depth += 1
            elif clean[i] == ")":
                depth -= 1
            i += 1
        if depth != 0:
            continue
        # Skip optional qualifiers (const, noexcept) before '{' or ';'.
        tail = clean[i:]
        brace = re.match(r"[\s\w:<>(),&*]*\{", tail)
        if not brace:
            continue
        block = _balanced_braces(clean, i + brace.end() - 1)
        if block is not None:
            found.update(_STRING_RE.findall(block))
    return found


def extract_symbol_strings(source, symbol):
    """Extract string literals from either a C++ array initializer or function named ``symbol``."""
    return extract_array_strings(source, symbol) | extract_function_strings(source, symbol)


def _suffix_set(strings):
    return {item.lower() for item in strings if item.startswith(".") and len(item) > 1}


class PolicyParityTests(unittest.TestCase):
    def test_required_alignment_suffixes_and_normalization(self):
        required = {".nu", ".xsh", ".elv", ".el", ".elc", ".vim", ".pyd"}
        self.assertTrue(required.issubset(policy.CODE_SUFFIXES),
                        "missing alignment suffixes: %s" % sorted(required - policy.CODE_SUFFIXES))
        for suffix in required:
            self.assertTrue(policy.is_code_suffix("script" + suffix), suffix)
            self.assertTrue(policy.is_code_suffix("SCRIPT" + suffix.upper() + " "), suffix)
            self.assertTrue(policy.is_code_suffix("file" + suffix + ":ads"), suffix)
        for item in policy.CODE_SUFFIXES | policy._BUNDLE_SUFFIXES:
            self.assertEqual(item, item.lower())
            self.assertTrue(item.startswith(".") and len(item) > 1, item)
        for name in policy.GIT_HOOK_NAMES:
            self.assertEqual(name, name.lower())
            self.assertTrue(name)

    def test_cpp_extractors_handle_arrays_functions_and_comments(self):
        sample = """
        // ".ignored_comment"
        /* ".ignored_block" */
        bool windows_command_suffix(std::string_view suffix);
        constexpr std::string_view code[] = {
            ".nu", ".xsh", ".elv", ".el", ".elc", ".vim", /* ".fake" */ ".app",
        };
        bool windows_command_suffix(const std::string_view suffix)
        {
          return suffix == ".exe" || suffix == ".cmd";
        }
        bool native_loader_suffix(const std::string_view suffix)
        {
          constexpr std::string_view loaders[] = {".dll", ".so", ".dylib", ".pyd"};
          return suffix == ".dll";
        }
        constexpr std::string_view git_hook_names[] = {"pre-commit", "post-checkout"};
        """
        self.assertEqual(_suffix_set(extract_symbol_strings(sample, "code")),
                         {".nu", ".xsh", ".elv", ".el", ".elc", ".vim", ".app"})
        self.assertEqual(_suffix_set(extract_symbol_strings(sample, "windows_command_suffix")),
                         {".exe", ".cmd"})
        self.assertEqual(_suffix_set(extract_symbol_strings(sample, "native_loader_suffix")),
                         {".dll", ".so", ".dylib", ".pyd"})
        self.assertEqual(extract_symbol_strings(sample, "git_hook_names"),
                         {"pre-commit", "post-checkout"})

    def test_c_code_suffixes_match_python_policy(self):
        names_src = STARTUP_NAMES_CC.read_text(encoding="utf-8")
        has_native_tables = (
            re.search(r"\bcode\s*\[", names_src) is not None
            or "windows_command_suffix" in names_src
            or "native_loader_suffix" in names_src
        )
        python_all = policy.CODE_SUFFIXES | policy._BUNDLE_SUFFIXES
        if has_native_tables:
            c_code = _suffix_set(extract_symbol_strings(names_src, "code"))
            c_win = _suffix_set(extract_symbol_strings(names_src, "windows_command_suffix"))
            c_native = _suffix_set(extract_symbol_strings(names_src, "native_loader_suffix"))
            self.assertTrue(c_code, "expected non-empty code[] in %s" % STARTUP_NAMES_CC.name)
            self.assertTrue(c_win, "expected non-empty windows_command_suffix in %s" % STARTUP_NAMES_CC.name)
            self.assertTrue(c_native, "expected non-empty native_loader_suffix in %s" % STARTUP_NAMES_CC.name)
            c_all = c_code | c_win | c_native
            self.assertEqual(c_all, python_all,
                             "C vs Python suffix drift: only in C=%s, only in Python=%s"
                             % (sorted(c_all - python_all), sorted(python_all - c_all)))
        else:
            # Pre-merge base before native suffix tables moved to startup_names.cc: verify command_roots subset.
            cmd_src = COMMAND_ROOTS_CC.read_text(encoding="utf-8")
            c_cmd = _suffix_set(extract_symbol_strings(cmd_src, "command_suffix"))
            self.assertTrue(c_cmd, "expected command_suffix literals in %s" % COMMAND_ROOTS_CC.name)
            self.assertTrue(c_cmd.issubset(python_all),
                            "C command_suffix not covered by Python: %s" % sorted(c_cmd - python_all))

    def test_c_git_hook_names_match_python_policy(self):
        header_src = STARTUP_HH.read_text(encoding="utf-8")
        c_hooks = extract_symbol_strings(header_src, "git_hook_names")
        if not c_hooks and GIT_POLICY_CC.is_file():
            # Pre-merge base before git_hook_names moved into startup.hh.
            c_hooks = extract_symbol_strings(GIT_POLICY_CC.read_text(encoding="utf-8"), "hook_names")
        self.assertTrue(c_hooks, "expected C git hook names table")
        self.assertEqual(c_hooks, policy.GIT_HOOK_NAMES,
                         "C vs Python Git hook drift: only in C=%s, only in Python=%s"
                         % (sorted(c_hooks - policy.GIT_HOOK_NAMES), sorted(policy.GIT_HOOK_NAMES - c_hooks)))

    def test_hidden_file_removal_verdict_parity_between_c_and_python(self):
        """Both C++ ``removable_hidden`` and Python ``inner_rule_refusal`` keep hidden code/git files protected."""
        import os
        import stat
        import tempfile
        from types import SimpleNamespace

        # 1. Verify C++ removable_hidden delegates to protected_code_or_git_name (not just .git) and
        #    protected_code_or_git_name checks .git, git_hook_names, native_loader_suffix, windows_command_suffix & code[].
        wp_src = _strip_cpp_comments(WRITE_POLICY_CC.read_text(encoding="utf-8"))
        sn_src = _strip_cpp_comments(STARTUP_NAMES_CC.read_text(encoding="utf-8"))
        rem_match = re.search(r"\bbool\s+removable_hidden\s*\([^)]*\)\s*\{", wp_src)
        self.assertIsNotNone(rem_match, "expected removable_hidden in write_policy.cc")
        rem_body = _balanced_braces(wp_src, rem_match.end() - 1)
        self.assertIsNotNone(rem_body)
        self.assertIn("protected_code_or_git_name", rem_body,
                      "C++ removable_hidden must keep hidden code-suffix and git-hook files protected")
        prot_match = re.search(r"\bbool\s+protected_code_or_git_name\s*\([^)]*\)\s*\{", sn_src)
        self.assertIsNotNone(prot_match, "expected protected_code_or_git_name in startup_names.cc")
        prot_body = _balanced_braces(sn_src, prot_match.end() - 1)
        for token in ("is_git_dir_name(", "git_hook_names", "native_loader_suffix", "windows_command_suffix"):
            self.assertIn(token, prot_body)
        git_match = re.search(r"\bbool\s+is_git_dir_name\s*\([^)]*\)\s*\{", sn_src)
        self.assertIsNotNone(git_match, "expected is_git_dir_name in startup_names.cc")
        self.assertIn(".git", _balanced_braces(sn_src, git_match.end() - 1))

        # 2. Exercise Python inner_rule_refusal verdicts directly on real temp files & simulated Windows hidden attrs.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(os.path.realpath(tmp))
            root_id = policy.stat_dir_identity(str(root))
            # Plain hidden data files ARE removable, never writable.
            for name in (".DS_Store", ".keep"):
                p = root / name
                p.write_bytes(b"data")
                self.assertIsNone(policy.inner_rule_refusal(
                    (name,), str(p), root_path=str(root), root_id=root_id, raw_path=str(p), is_remove=True), name)
                self.assertEqual(policy.inner_rule_refusal(
                    (name,), str(p), root_path=str(root), root_id=root_id, raw_path=str(p), is_remove=False), "hidden", name)
            # Hidden code-suffix & .git files stay protected even on removal!
            for name, expected in (
                (".env", "code_suffix"),
                (".hidden.py", "code_suffix"),
                (".hidden.sh", "code_suffix"),
                (".hidden.nu", "code_suffix"),
                (".hidden.ps1", "code_suffix"),
                (".git", "git"),
            ):
                p = root / name
                p.write_bytes(b"code")
                self.assertEqual(policy.inner_rule_refusal(
                    (name,), str(p), root_path=str(root), root_id=root_id, raw_path=str(p), is_remove=True),
                    expected, name)
                self.assertEqual(policy.inner_rule_refusal(
                    (name,), str(p), root_path=str(root), root_id=root_id, raw_path=str(p), is_remove=False),
                    expected, name)

        # Simulated Windows hidden-attribute files: Thumbs.db removable, hidden evil.py & pre-commit refused.
        win_dir_st = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_nlink=1, st_dev=1, st_ino=10,
                                     st_file_attributes=0x10)
        win_file_st = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_nlink=1, st_dev=1, st_ino=12,
                                      st_file_attributes=0x2)
        fake_stats = {
            r"C:\work": win_dir_st,
            r"C:\work\Thumbs.db": win_file_st,
            r"C:\work\evil.py": win_file_st,
            r"C:\work\pre-commit": win_file_st,
        }
        self.assertIsNone(policy.inner_rule_refusal(
            ("Thumbs.db",), r"C:\work\Thumbs.db", root_path=r"C:\work", root_id=(1, 10),
            raw_path=r"C:\work\Thumbs.db", is_remove=True, windows=True,
            hidden_attr_fn=lambda p: p.lower() != r"c:\work", lstat_fn=lambda p: fake_stats[p]))
        self.assertEqual(policy.inner_rule_refusal(
            ("evil.py",), r"C:\work\evil.py", root_path=r"C:\work", root_id=(1, 10),
            raw_path=r"C:\work\evil.py", is_remove=True, windows=True,
            hidden_attr_fn=lambda p: p.lower() != r"c:\work", lstat_fn=lambda p: fake_stats[p]), "code_suffix")
        self.assertEqual(policy.inner_rule_refusal(
            ("pre-commit",), r"C:\work\pre-commit", root_path=r"C:\work", root_id=(1, 10),
            raw_path=r"C:\work\pre-commit", is_remove=True, windows=True,
            hidden_attr_fn=lambda p: p.lower() != r"c:\work", lstat_fn=lambda p: fake_stats[p]), "git")

    def test_redirected_macos_sync_container_parity_between_c_and_python(self):
        """SHOULD-2: both C++ write_bases.cc and Python write_roots_policy reject redirected sync containers."""
        import posixpath
        from unittest import mock

        wb_src = _strip_cpp_comments(WRITE_BASES_CC.read_text(encoding="utf-8"))
        fn_match = re.search(r"\bvoid\s+add_sync_container_base\s*\([^)]*\)\s*\{", wb_src)
        self.assertIsNotNone(fn_match, "expected add_sync_container_base in write_bases.cc")
        fn_body = _balanced_braces(wb_src, fn_match.end() - 1)
        self.assertIsNotNone(fn_body)
        self.assertIn("trimmed_key(*resolved) != expected", fn_body,
                      "C++ write_bases.cc must reject redirected CloudStorage/Mobile Documents symlinks")

        links = {
            "/Users/a/Library/CloudStorage": "/Users/a/Library/Application Support/Vendor",
            "/Users/a/Library/Mobile Documents": "/Users/a/Library/LaunchAgents",
        }

        def fake_real(path_str, _plat=None):
            norm = posixpath.normpath(str(path_str))
            for src, dst in links.items():
                if norm == src:
                    return dst
                if norm.startswith(src + "/"):
                    return posixpath.normpath(dst + norm[len(src):])
            return norm

        with mock.patch.object(policy, "_real_path", side_effect=fake_real):
            for path in (
                "/Users/a/Library/CloudStorage/Sub",
                "/Users/a/Library/Application Support/Vendor/Sub",
                "/Users/a/Library/Mobile Documents/Sub",
                "/Users/a/Library/LaunchAgents/Sub",
            ):
                self.assertEqual(policy.base_classification(path, home="/Users/a", environ={}, platform="darwin"),
                                 "config", path)


if __name__ == "__main__":
    unittest.main()
