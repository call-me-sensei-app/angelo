# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Your organization's file rules in real compiled Blender 5.3 (C++ ``_bpy._angelo_guard``).

Proves end-to-end native enforcement across Angelo ``DeniedReadFolders``, Codex ``requirements.toml``, and Claude Code
``managed-settings.json``:
- ``_bpy._angelo_guard.add_policy`` registers literal roots and glob patterns (add-only, refused while confined);
- confined agent scripts are refused with ``script_confinement.POLICY`` on ``open()``, ``os.listdir()``, symlinks into
  denied folders, hard links to denied files, glob-matched files, parent-folder ``os.rename()``, and
  ``bpy.data.texts.load()``;
- unconfined human code can still open the same files normally, and confined scripts can still read allowed files;
- ``FileWorkspace``, ``context_folder_roots.vet_root``, ``context_folder.ReadOnlyFolder``, and
  ``references.ReferenceStore`` all enforce the active rules in-app.

Run in a disposable background instance: ``--background --factory-startup --disable-autoexec``. No provider or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import plistlib
import tempfile
import traceback
from pathlib import Path
from unittest import mock

import _bpy
import bpy

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts/addons_core") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (context_folder, context_folder_roots, files, managed_policy, policy_claude,  # noqa: E402
                          policy_deny_read, policy_sources, policy_windows, references, script_confinement)
from confinement_attacks_admit import admit, chat_work_folders  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-org-file-rules-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"success": False, "checks": {}}
_CALL = [0]


def _run_confined(code, namespace=None, chat_id="org-rules-chat"):
    _CALL[0] += 1
    call_id = "%s/%d" % (chat_id, _CALL[0])
    admit(call_id, code)
    ns = dict(namespace or {})
    return script_confinement.run_confined(code, ns, call_id=call_id)


def _expect_policy_refusal(code, namespace=None):
    try:
        _run_confined(code, namespace)
    except script_confinement.ScriptConfined as error:
        reason = str(error)
        assert script_confinement.POLICY in reason or "organization" in reason.lower() or "policy" in reason.lower(), (
            "Expected POLICY refusal, got: %r" % (reason,)
        )
        return reason
    raise AssertionError("Confined script unexpectedly succeeded:\n%s" % code)


def main():
    assert bpy.app.background, "Run this suite with --background"
    script_confinement.install()
    assert script_confinement.native(), "Expected compiled C++ _bpy._angelo_guard confinement"
    REPORT["checks"]["native_c_guard_active"] = True

    with tempfile.TemporaryDirectory(prefix="angelo-blender-org-rules-") as tmp_dir:
        tmp = Path(tmp_dir).resolve()
        sys_codex = tmp / "etc-codex"
        sys_claude = tmp / "sys-claude"
        mdm_dir = tmp / "mdm"
        prog_data = tmp / "ProgramData"
        home_dir = tmp / "home"
        for folder in (sys_codex, sys_claude, mdm_dir, prog_data, home_dir):
            folder.mkdir(parents=True, exist_ok=True)

        ws = tmp / "workspace"
        allowed_dir = ws / "allowed"
        angelo_denied = ws / "angelo_secret"
        codex_denied = ws / "codex_secret"
        claude_denied = ws / "claude_secret"
        move_parent = tmp / "move_parent"
        move_denied = move_parent / "vault"
        for folder in (allowed_dir, angelo_denied, codex_denied, claude_denied, move_denied):
            folder.mkdir(parents=True, exist_ok=True)

        allowed_file = allowed_dir / "ok.txt"
        allowed_file.write_text("public-data", encoding="utf-8")
        angelo_file = angelo_denied / "payroll.txt"
        angelo_file.write_text("angelo-classified", encoding="utf-8")
        denied_single_file = tmp / "id_rsa_single"
        denied_single_file.write_text("private-key-material", encoding="utf-8")
        codex_file = codex_denied / "keys.txt"
        codex_file.write_text("codex-classified", encoding="utf-8")
        claude_file = claude_denied / "notes.txt"
        claude_file.write_text("claude-classified", encoding="utf-8")
        glob_file = allowed_dir / "token.secret"
        glob_file.write_text("glob-classified", encoding="utf-8")
        (move_denied / "locked.txt").write_text("vault-data", encoding="utf-8")

        # Symlink to a file inside a denied folder, and hard link to a denied file rule.
        sym_link = allowed_dir / "link_to_secret.txt"
        sym_link.symlink_to(angelo_file)
        hard_link = allowed_dir / "hard_to_denied_file.txt"
        os.link(denied_single_file, hard_link)

        # Fake PNG in denied folder for reference attachment test.
        denied_png = angelo_denied / "ref.png"
        denied_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

        # Save a real .blend in ws BEFORE any confined script runs so ws is the open document folder, and register a
        # real C context-folder grant for ReadOnlyFolder.
        bpy.ops.wm.save_as_mainfile(filepath=str(ws / "project.blend"))
        grant_key = "org-rules-chat/f1"
        _bpy._angelo_guard.automatic(_bpy._angelo_guard.set, "context_folders", grant_key,
                                     context_folder.folder_digest(ws))

        # Write real Angelo managed policy (macOS MDM plist & Linux JSON), Codex requirements.toml, and Claude managed-settings.json.
        angelo_denied_list = [str(angelo_denied), str(move_denied), str(denied_single_file)]
        (mdm_dir / (managed_policy.DOMAIN + ".plist")).write_bytes(
            plistlib.dumps({"DeniedReadFolders": angelo_denied_list})
        )
        angelo_linux_policy = tmp / "etc-angelo-policy.json"
        angelo_linux_policy.write_text(json.dumps({"DeniedReadFolders": angelo_denied_list}), encoding="utf-8")
        codex_req_text = (
            '[permissions.filesystem]\ndeny_read = ["%s", "%s"]\n'
            % (str(codex_denied).replace("\\", "\\\\"), str(ws / "**/*.secret").replace("\\", "\\\\"))
        )
        (sys_codex / "requirements.toml").write_text(codex_req_text, encoding="utf-8")
        win_codex = prog_data / "OpenAI" / "Codex"
        win_codex.mkdir(parents=True, exist_ok=True)
        (win_codex / "requirements.toml").write_text(codex_req_text, encoding="utf-8")
        (sys_claude / "managed-settings.json").write_text(
            json.dumps({"sandbox": {"filesystem": {"denyRead": [str(claude_denied)]}}}),
            encoding="utf-8",
        )

        claude_sys_map = {"darwin": str(sys_claude), "linux": str(sys_claude), "win32": str(sys_claude)}
        angelo_win_sources = [("HKLM\\" + managed_policy.WINDOWS_KEY, {"DeniedReadFolders": angelo_denied_list})]
        with mock.patch.object(managed_policy, "MAC_DIRECTORY", str(mdm_dir)), \
                mock.patch.object(managed_policy, "LINUX_FILE", str(angelo_linux_policy)), \
                mock.patch.object(policy_windows, "sources", return_value=angelo_win_sources), \
                mock.patch.object(policy_sources, "UNIX_SYSTEM", str(sys_codex)), \
                mock.patch.object(policy_sources, "_windows_program_data", return_value=str(prog_data)), \
                mock.patch.object(policy_sources, "registry_text", return_value=(None, None)), \
                mock.patch.object(policy_sources, "mdm_value", return_value=(None, None)), \
                mock.patch.object(policy_sources, "_HOME", str(home_dir)), \
                mock.patch.object(policy_claude, "SYSTEM", claude_sys_map), \
                mock.patch.object(policy_claude, "MDM_FOLDER", str(mdm_dir)), \
                mock.patch.object(policy_claude, "WSL_SYSTEM", str(tmp / "wsl-claude")), \
                mock.patch.object(policy_claude, "wsl", return_value=False), \
                mock.patch.object(policy_claude, "_registry", return_value=None):
            managed_policy.reset()
            policy_deny_read.reset()
            policy = policy_deny_read.require("codex", workspace=str(ws), environ={})
            assert not policy.problems, "Expected clean policy, got problems: %r" % (policy.problems,)
            REPORT["checks"]["policy_loaded_and_applied_to_c"] = True

            # 1. Confined script blocked on Angelo, Codex, and Claude literal denied folders (open + listdir).
            for label, target in (("angelo_open", angelo_file), ("codex_open", codex_file),
                                  ("claude_open", claude_file)):
                _expect_policy_refusal("open(TARGET, 'r', encoding='utf-8').read()", {"TARGET": str(target)})
                REPORT["checks"][label + "_blocked"] = True
            _expect_policy_refusal("import os; os.listdir(TARGET)", {"TARGET": str(angelo_denied)})
            REPORT["checks"]["listdir_blocked"] = True

            # 2. Confined script blocked on symlink into denied folder (with zero path-leak oracle), hard link to
            #    denied file, and creating hard link.
            sym_reason = _expect_policy_refusal("open(TARGET, 'r', encoding='utf-8').read()", {"TARGET": str(sym_link)})
            assert str(angelo_file) not in sym_reason and str(angelo_denied) not in sym_reason, (
                "POLICY symlink refusal leaked resolved denied path: %r" % (sym_reason,)
            )
            REPORT["checks"]["symlink_blocked"] = True
            REPORT["checks"]["symlink_no_path_leak"] = True
            _expect_policy_refusal("open(TARGET, 'r', encoding='utf-8').read()", {"TARGET": str(hard_link)})
            REPORT["checks"]["hardlink_file_inode_blocked"] = True
            with chat_work_folders("org-rules-chat", allowed_dir):
                _expect_policy_refusal("import os; os.link(SRC, DST)",
                                       {"SRC": str(angelo_file), "DST": str(allowed_dir / "escape_link.txt")})
            REPORT["checks"]["hardlink_creation_blocked"] = True

            # 3. Confined script blocked on glob-matched file (**/*.secret).
            _expect_policy_refusal("open(TARGET, 'r', encoding='utf-8').read()", {"TARGET": str(glob_file)})
            REPORT["checks"]["glob_blocked"] = True

            # 4. Confined script blocked on moving parent folder containing a denied folder (even inside a writable root).
            moved_dest = tmp / "moved_parent"
            with chat_work_folders("org-rules-chat", tmp):
                try:
                    _run_confined("import os; os.rename(SRC, DST)",
                                  {"SRC": str(move_parent), "DST": str(moved_dest)})
                except script_confinement.ScriptConfined as error:
                    assert "protects" in str(error).lower() or script_confinement.POLICY in str(error), (
                        "Unexpected refusal for parent move: %r" % (str(error),)
                    )
                else:
                    raise AssertionError("Parent folder holding a denied folder was moved")
            assert move_parent.is_dir() and not moved_dest.exists()
            REPORT["checks"]["move_above_blocked"] = True

            # 5. Confined script blocked on Blender C file loader (bpy.data.texts.load).
            _expect_policy_refusal("import bpy; bpy.data.texts.load(TARGET)", {"TARGET": str(angelo_file)})
            REPORT["checks"]["bpy_texts_load_blocked"] = True

            # 6. Confined script cannot call _bpy._angelo_guard.add_policy.
            try:
                _run_confined("import _bpy; _bpy._angelo_guard.add_policy(['/tmp/x'], [])")
            except script_confinement.ScriptConfined:
                REPORT["checks"]["add_policy_refused_while_confined"] = True
            else:
                raise AssertionError("_bpy._angelo_guard.add_policy succeeded while confined")

            # 7. Confined script CAN still read allowed file.
            box = {}
            _run_confined("box['val'] = open(TARGET, 'r', encoding='utf-8').read()",
                          {"TARGET": str(allowed_file), "box": box})
            assert box["val"] == "public-data"
            REPORT["checks"]["confined_allowed_file_readable"] = True

            # 8. Unconfined human code CAN still read denied files normally (open + bpy.data.texts.load).
            assert angelo_file.read_text(encoding="utf-8") == "angelo-classified"
            loaded_tb = bpy.data.texts.load(str(angelo_file))
            assert "angelo-classified" in loaded_tb.as_string()
            bpy.data.texts.remove(loaded_tb)
            REPORT["checks"]["unconfined_human_reads_normally"] = True

            # 9. FileWorkspace, vet_root, ReadOnlyFolder (with real C grant), and ReferenceStore enforce in-app too.
            fw = files.FileWorkspace(str(ws))
            listed_top = fw.execute("angelo_list_files", {"path": "."})
            top = [e["name"] for e in listed_top["entries"]]
            assert "allowed" in top
            assert listed_top.get("limits") == ["deny_read"], "FileWorkspace LIST must report deny_read limit"
            for hidden in ("angelo_secret", "codex_secret", "claude_secret"):
                assert hidden not in top, "%s leaked into FileWorkspace LIST" % hidden
            try:
                fw.execute("angelo_read_file", {"path": "codex_secret/keys.txt", "start": 0, "length": 64})
            except policy_deny_read.Denied:
                pass
            else:
                raise AssertionError("FileWorkspace read a Codex-denied file")
            REPORT["checks"]["file_workspace_enforced"] = True

            try:
                context_folder_roots.vet_root(str(claude_denied))
            except context_folder_roots.FolderRefused as exc:
                assert str(exc) == context_folder_roots.ORG_DENIED
            else:
                raise AssertionError("vet_root allowed a Claude-denied folder")
            REPORT["checks"]["context_folder_vet_root_enforced"] = True

            ro = context_folder.ReadOnlyFolder(str(ws), grant=grant_key)
            man = context_folder.manifest(ro, label="Project")
            assert "deny_read" in man.get("limits", ())
            srch = context_folder._search(ro, "classified")
            assert srch["hits"] == [] and "deny_read" in srch["limits"]
            REPORT["checks"]["context_folder_manifest_and_search_enforced"] = True

            ref_store = references.ReferenceStore(str(OUT / "refs"), "6f9d1e0c-8f4b-4b1e-9a55-3c1f0f2b6d11")
            try:
                ref_store.import_images([str(denied_png)])
            except ValueError as exc:
                assert "file access rule" in str(exc) and "ref.png" in str(exc) and str(angelo_denied) not in str(exc)
            else:
                raise AssertionError("ReferenceStore imported a denied image")
            REPORT["checks"]["reference_attachment_enforced"] = True

    REPORT["success"] = all(REPORT["checks"].values()) and len(REPORT["checks"]) >= 15


try:
    main()
except Exception:
    REPORT["error"] = traceback.format_exc()
    raise
finally:
    (OUT / "org-file-rules.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")

if REPORT["success"]:
    print("ANGELO_ORG_FILE_RULES_TEST_OK", flush=True)
