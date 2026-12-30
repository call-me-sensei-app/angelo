# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The installers and their hand-over: update_install.py, and the macOS script run for real on stand-in bundles.

The macOS script (update_helpers/install_update_macos.sh) runs here exactly as Angelo starts it, with
RELAUNCH off: it waits for a process to end, swaps two stand-in bundles, records the result, and puts the old
bundle back when the second rename fails. It uses explicit Bash with absolute tool paths, so it runs on the Linux CI
too. The Windows script is checked by its contract here and run for real on Windows (releasing.rst).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from host_test_policy import environment_skip
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import update_install  # noqa: E402
from angelo_agent.update_install import Request  # noqa: E402

HELPERS = update_install.HELPER_FOLDER
INVOCATION = "a" * 32


def bundle(path, marker):
    (path / "Contents/MacOS").mkdir(parents=True)
    (path / "Contents/marker.txt").write_text(marker)
    return path


TEST_ID = "org.example.angelo-update-test"   # Never Angelo's own: Launch Services must not route Angelo to a stand-in.
LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"


def adhoc(path, marker):
    """Make the stand-in a real bundle (Info.plist, a Mach-O executable) and seal it with an ad hoc signature."""
    import plistlib
    (path / "Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": TEST_ID, "CFBundleExecutable": "Angelo",
        "CFBundleShortVersionString": "1.0.1" if marker == "new" else "1.0.0", "CFBundlePackageType": "APPL"}))
    (path / "Contents/Resources").mkdir()
    (path / "Contents/marker.txt").rename(path / "Contents/Resources/marker.txt")   # A loose file is never sealed.
    shutil.copyfile("/usr/bin/true", path / "Contents/MacOS/Angelo")   # Never run: only signed.
    os.chmod(path / "Contents/MacOS/Angelo", 0o755)
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--identifier", TEST_ID, str(path)], check=True,
                   capture_output=True)


class EnvironmentTests(unittest.TestCase):
    def test_the_relaunched_app_keeps_how_angelo_was_started_but_not_what_it_set_for_itself(self):
        environ = {"ANGELO_STATE_DIR": "/s", "BLENDER_USER_CONFIG": "/c", "CFFIXED_USER_HOME": "/h", "PATH": "/bin",
                   "ANGELO_PYCACHE_PREFIX": "/cache/pycache/abc", "ANGELO_UPDATE_PID": "1",
                   "OCIO": "/Apps/Angelo.app/Contents/Resources/5.2/datafiles/colormanagement/config.ocio",
                   "ANGELO_BAD": "two\nlines"}
        carried = update_install.carried_environment(environ, "/Apps/Angelo.app")
        self.assertEqual(carried, {"ANGELO_STATE_DIR": "/s", "BLENDER_USER_CONFIG": "/c", "CFFIXED_USER_HOME": "/h"})
        secrets = {"ANGELO_XAI_API_KEY": "x", "ANGELO_TEAM_GRANT_KEY": "g", "ANGELO_CACHE_KEY_SECRET": "s", "ANGELO_TEAM_CACHE_KEY_SECRET": "s",
                   "BLENDER_AUTH_TOKEN": "t", "ANGELO_PROXY_PASSWORD": "p", "ANGELO_GITHUB_PAT": "h",
                   "ANGELO_OPENAI_APIKEY": "o", "SENSEI_XAI_API_KEY": "l", "ANGELO_SIGNING_PASSPHRASE": "p",
                   "ANGELO_APIKEY2": "k", "ANGELO_BEARER": "b", "ANGELO_PROXY": "https://user:pass@proxy.example:8080/"}
        self.assertEqual(update_install.carried_environment(dict(environ, **secrets), "/Apps/Angelo.app"), carried,
                         "nothing named like a secret reaches open's command line")
        self.assertIn("ANGELO_DISABLE_KEYCHAIN", update_install.carried_environment(
            {"ANGELO_DISABLE_KEYCHAIN": "1"}, "/A"), "a whole-word match: KEYCHAIN is not KEY")
        self.assertIn("SENSEI_STATE_DIR", update_install.carried_environment({"SENSEI_STATE_DIR": "/s"}, "/A"),
                      "the deprecated spellings Angelo still reads are carried too")
        own = dict(environ, OCIO="/studio/config.ocio")
        self.assertEqual(update_install.carried_environment(own, "/Apps/Angelo.app")["OCIO"], "/studio/config.ocio")

    def test_inputs_for_each_platform(self):
        mac = Request("macos", Path("/w"), 42, "1.0.1", "Angelo", open_file="/f/a b.blend", app="/A/Angelo.app",
                      new="/w/staged/Angelo.app")
        inputs = update_install.inputs(mac, {"ANGELO_STATE_DIR": "/s"})
        self.assertEqual((inputs["ANGELO_UPDATE_PID"], inputs["ANGELO_UPDATE_RELAUNCH"], inputs["ANGELO_UPDATE_OPEN"],
                          inputs["ANGELO_UPDATE_ENV"], inputs["ANGELO_UPDATE_GATEKEEPER"]),
                         ("42", "1", "/f/a b.blend", "ANGELO_STATE_DIR=/s", "0"))
        notarized = Request("macos", Path("/w"), 42, "1.0.1", "Angelo", app="/A/Angelo.app", new="/n", gatekeeper=True)
        self.assertEqual(update_install.inputs(notarized, {})["ANGELO_UPDATE_GATEKEEPER"], "1")
        windows = Request("windows", Path("C:/w"), 7, "1.0.1", "Angelo.exe", relaunch=False, msi="C:/w/a.msi",
                          root="C:/P/Angelo", launcher="C:/P/Angelo/Angelo-launcher.exe")
        inputs = update_install.inputs(windows, {})
        self.assertEqual((inputs["ANGELO_UPDATE_MSI"], inputs["ANGELO_UPDATE_ROOT"], inputs["ANGELO_UPDATE_RELAUNCH"]),
                         ("C:/w/a.msi", "C:/P/Angelo", ""))

    def test_the_script_environment(self):
        mac = Request("macos", Path("/w"), 1, "1.0.1", "Angelo", app="/A/Angelo.app", new="/n")
        env = update_install.helper_environment(mac, {"HOME": "/h", "SECRET_TOKEN": "x", "PATH": "/opt/bin"})
        self.assertEqual(env["PATH"], update_install.MAC_TOOL_PATH)
        self.assertNotIn("SECRET_TOKEN", env, "the macOS script gets only what it needs")
        windows = Request("windows", Path("C:/w"), 1, "1.0.1", "Angelo.exe", msi="m", root="C:/P/Angelo")
        env = update_install.helper_environment(windows, {"PATH": "C:/Windows", "ANGELO_PYCACHE_PREFIX": "x",
                                                          "PYTHONPYCACHEPREFIX": "C:/U/Cache/pycache/old-build",
                                                          "PYTHONDONTWRITEBYTECODE": "1",
                                                          "VK_LOADER_LAYERS_ALLOW": "y", "ANGELO_UPDATE_OPEN": "old"})
        self.assertEqual(env["PATH"], "C:/Windows")
        # The running build's bytecode decision (sitecustomize.py exports it): the new build makes its own.
        for name in ("ANGELO_PYCACHE_PREFIX", "PYTHONPYCACHEPREFIX", "PYTHONDONTWRITEBYTECODE"):
            self.assertNotIn(name, env)
        self.assertNotIn("VK_LOADER_LAYERS_ALLOW", env)
        self.assertEqual(env["ANGELO_UPDATE_OPEN"], "", "an earlier run's inputs never leak in")


class StartTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)

    def test_the_script_is_copied_out_and_started_detached(self):
        (self.work / update_install.READY_FILE).write_text("old")
        (self.work / update_install.RESULT_FILE).write_text("status=failed\n")
        calls = []
        update_install.start(Request("macos", self.work, 1, "1.0.1", "Angelo", app="/A", new="/N", invocation=INVOCATION),
                             environ={"HOME": "/h"}, popen=lambda args, **kw: calls.append((args, kw)))
        args, options = calls[0]
        self.assertEqual(args, ["/bin/bash", "--noprofile", "--norc", str(self.work / "install_update_macos.sh")])
        self.assertTrue(options["start_new_session"])
        self.assertEqual((self.work / "install_update_macos.sh").read_bytes(),
                         (HELPERS / "install_update_macos.sh").read_bytes())
        self.assertFalse((self.work / update_install.READY_FILE).exists(), "an earlier marker never counts")
        self.assertIsNone(update_install.read_result(self.work))

    def test_windows_leaves_any_job_and_falls_back_when_a_job_forbids_it(self):
        calls = []

        def popen(args, **kw):
            calls.append(kw["creationflags"])
            if kw["creationflags"] & update_install.CREATE_BREAKAWAY_FROM_JOB:
                raise PermissionError("job forbids breakaway")
        update_install.start(Request("windows", self.work, 1, "1.0.1", "Angelo.exe", msi="m", root="r", invocation=INVOCATION),
                             environ={"SystemRoot": r"C:\Windows"}, popen=popen)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0] & update_install.CREATE_NO_WINDOW and not calls[1] & update_install.CREATE_BREAKAWAY_FROM_JOB)

    def test_results_are_read_strictly(self):
        (self.work / "result.txt").write_text("status=installed\nstep=swap\nversion=1.0.1\nnoise=x\n")
        self.assertEqual(update_install.read_result(self.work), {"status": "installed", "step": "swap", "version": "1.0.1"})
        (self.work / "result.txt").write_text("status=maybe\n")
        self.assertIsNone(update_install.read_result(self.work))

    def test_platform_families(self):
        self.assertEqual([update_install.family(k) for k in ("macos-arm64", "darwin", "windows-x64", "win32", "linux-x64")],
                         ["macos", "macos", "windows", "windows", "linux"])


class WindowsScriptContractTests(unittest.TestCase):
    def test_the_windows_script_reads_only_its_variables_and_installs_per_user(self):
        raw = (HELPERS / "install_update_windows.cmd").read_bytes()
        self.assertIn(b"\r\n", raw, "cmd.exe scripts keep Windows line endings")
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "no bare line feeds")
        raw.decode("ascii")   # An ASCII script: every path arrives through the environment instead.
        text = raw.decode("ascii")
        for name in ("PID", "EXECUTABLE", "MSI", "SHA256", "ROOT", "DIR", "VERSION", "RELAUNCH", "OPEN", "INVOCATION"):
            self.assertIn("ANGELO_UPDATE_" + name, text)
        for flag in ("/qb ", "/norestart", "ALLUSERS=2", "MSIINSTALLPERUSER=1", "MSIRESTARTMANAGERCONTROL=Disable",
                     "REBOOT=ReallySuppress", 'INSTALL_ROOT="%ANGELO_UPDATE_ROOT%"'):
            self.assertIn(flag, text)
        self.assertNotIn("/qb!-", text, "/qb!- suppresses modal Retry/Cancel prompts from CheckAngeloLocks")
        install = text.index('start "" /wait msiexec.exe')
        self.assertLess(text.index('mkdir "%dir%\\helper.lock"'), text.index("[IO.File]::WriteAllText"),
                        "one installer at a time, and it says it runs before it waits")
        self.assertLess(text.index(":wait"), install, "nothing is installed before Angelo quits")
        self.assertLess(text.index("ANGELO_UPDATE_COMMIT:"), text.index(":wait"),
                        "complete invocation frame and EOF precede any parent-exit/install path")
        self.assertLess(text.index("certutil -hashfile"), install, "the installer's digest is checked again first")
        self.assertIn('findstr /i /x /c:"%ANGELO_UPDATE_SHA256%"', text,
                      "matched as a whole line, whatever else the command processor prints")
        self.assertIn('/FI "USERNAME eq %USERDOMAIN%\\%USERNAME%"', text, "only this user's copies count")
        self.assertLess(text.index("set /a tries=0"), text.index(":wait"), "retry counter initialized before :install")
        self.assertIn("goto install", text[text.index('if "%code%"=="1618"'):],
                      "1618 retry re-checks other running copies before invoking msiexec again")
        relaunches = [line.strip() for line in text.splitlines() if line.strip().startswith('start "" ') and
                      "%relaunch%" in line]
        self.assertTrue(relaunches)
        for line in relaunches:
            self.assertIn('/D "%home%"', line, "the new version never starts in the update folder it deletes")
        self.assertIn('set "home=%%~dpr."', text, "its own folder: the launcher's")

    def test_windows_msi_template_checks_locks_natively_and_remembers_per_user_folder(self):
        import xml.etree.ElementTree as ET
        root = Path(__file__).resolve().parents[3]
        packaging = (root / "build_files/cmake/packaging.cmake").read_text(encoding="utf-8")
        self.assertIn("-dANGELO_MSI_CA_DLL=", packaging)
        self.assertNotIn("WixUtilExtension", packaging, "no fragile PowerShell QuietExec action")

        ca_src = (root / "release/windows/installer_wix/angelo_msi_ca.cc").read_text(encoding="utf-8")
        ca_def = (root / "release/windows/installer_wix/angelo_msi_ca.def").read_text(encoding="utf-8")
        ca_cmake = (root / "release/windows/installer_wix/CMakeLists.txt").read_text(encoding="utf-8")
        for needle in ("CheckAngeloLocks", "RmStartSession", "RmRegisterResources", "RmGetList",
                       "MsiGetProductInfoExW", "INSTALLPROPERTY_INSTALLLOCATION", "MB_RETRYCANCEL",
                       "if (choice == IDCANCEL)", "ERROR_INSTALL_USEREXIT", "ERROR_ACCESS_DENIED",
                       "agent-runtime\\\\codex.exe", "probe[1]", ".angelo_bytecode.pak",
                       "struct RootTarget", "check_dest_create && target.is_dest", "is_version_dir_name",
                       "ERROR_NO_MORE_FILES", "Directory enumeration failed", "Directory enumeration ended early",
                       "enum class PathPresence", "probe_path_attr", "ERROR_PATH_NOT_FOUND",
                       "root_errors", "state == PathPresence::File || !per_machine",
                       "unexpected directory at archive path", "run_preflight_pass"):
            self.assertIn(needle, ca_src)
        retry_loop = ca_src.index("for (;;)")
        self.assertIn("run_preflight_pass(", ca_src[retry_loop:], "IDRETRY must re-collect roots and recheck destination")
        self.assertNotIn("TerminateProcess", ca_src, "MSI custom action must never force-kill user work")
        self.assertNotIn('MsiGetPropertyW(hInstall, name, L""', ca_src, "must pass writable buffer under /permissive-")
        self.assertNotIn('get_msi_property(hInstall, L"REMOVE")', ca_src,
                         "must not rely on REMOVE=ALL before InstallValidate")
        self.assertIn("CheckAngeloLocks", ca_def)
        self.assertIn("Rstrtmgr.lib", ca_cmake)
        self.assertIn("Msi.lib", ca_cmake)
        self.assertIn("MSVC_RUNTIME_LIBRARY", ca_cmake)
        for cfg in ("RELEASE", "RELWITHDEBINFO", "MINSIZEREL", "DEBUG"):
            self.assertIn(f'RUNTIME_OUTPUT_DIRECTORY_{cfg} "${{CMAKE_BINARY_DIR}}/release/windows/installer_wix"',
                          ca_cmake)
        cmd_text = (HELPERS / "install_update_windows.cmd").read_text(encoding="ascii")
        self.assertIn('if "%code%"=="1602" set "status=aborted"', cmd_text)

        raw = (root / "release/windows/installer_wix/WIX.template.in").read_bytes()
        self.assertIn(b"\r\n", raw, "WiX template keeps Windows line endings")
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "no bare line feeds")
        xml_text = raw.decode("utf-8")
        doc = ET.fromstring(xml_text.encode("utf-8"))
        ns = {"w": "http://schemas.microsoft.com/wix/2006/wi"}

        # 1. Per-user custom install folder lookup (HKCU) uses an UPPERCASE public property (WiX 3 CNDL0012).
        for prop in doc.findall(".//w:Property[w:RegistrySearch]", ns):
            pid = prop.attrib["Id"]
            self.assertEqual(pid, pid.upper(), f"AppSearch Property {pid!r} must be uppercase (WiX 3 CNDL0012)")
        user_prop = doc.find(".//w:Property[@Id='ANGELO_INSTALL_ROOT_USER']", ns)
        self.assertIsNotNone(user_prop)
        self.assertEqual(user_prop.attrib.get("Secure"), "yes")
        search = user_prop.find("w:RegistrySearch[@Id='FindInstallLocationUser']", ns)
        self.assertIsNotNone(search)
        self.assertEqual((search.attrib["Root"], search.attrib["Name"], search.attrib["Type"], search.attrib["Win64"]),
                         ("HKCU", "InstallLocation", "raw", "yes"))
        set_root = doc.find(".//w:SetProperty[@Id='INSTALL_ROOT']", ns)
        self.assertIsNotNone(set_root)
        self.assertEqual((set_root.attrib["Value"], set_root.attrib["After"], set_root.attrib["Sequence"]),
                         ("[ANGELO_INSTALL_ROOT_USER]", "AppSearch", "first"))
        self.assertEqual((set_root.text or "").strip(), "NOT INSTALL_ROOT AND ANGELO_INSTALL_ROOT_USER")

        # 2. Native Win32 lock/permission pre-check runs before InstallValidate (no WixQuietExec64 / PowerShell).
        self.assertNotIn("WixQuietExec64", xml_text)
        self.assertNotIn("Stop-Process", xml_text)
        binary = doc.find(".//w:Binary[@Id='AngeloMsiCA']", ns)
        self.assertIsNotNone(binary)
        self.assertEqual(binary.attrib["SourceFile"], "$(var.ANGELO_MSI_CA_DLL)")
        ca = doc.find(".//w:CustomAction[@Id='CheckAngeloLocks']", ns)
        self.assertIsNotNone(ca)
        self.assertEqual((ca.attrib["BinaryKey"], ca.attrib["DllEntry"], ca.attrib["Execute"], ca.attrib["Return"]),
                         ("AngeloMsiCA", "CheckAngeloLocks", "immediate", "check"))
        seq = doc.find(".//w:InstallExecuteSequence/w:Custom[@Action='CheckAngeloLocks']", ns)
        self.assertIsNotNone(seq)
        self.assertEqual(seq.attrib["Before"], "InstallValidate")
        self.assertEqual((seq.text or "").strip(),
                         "(WIX_UPGRADE_DETECTED OR Installed OR INSTALL_ROOT) AND NOT UPGRADINGPRODUCTCODE")


class MacScriptContractTests(unittest.TestCase):
    def test_nothing_is_registered_or_opened_before_its_signature_check(self):
        text = (HELPERS / "install_update_macos.sh").read_text(encoding="utf-8")
        relaunch = text[text.index("relaunch() {"):text.index("finish() {")]
        self.assertLess(relaunch.index('launchable "$app" ||'), relaunch.index("/usr/bin/open"))
        self.assertEqual(text.count("/usr/bin/open"), 1, "relaunch() is the only way the script opens anything")
        self.assertIn('if [ -x "$lsregister" ] && launchable "$app"; then', text)
        self.assertEqual(text.count('"$lsregister" -f'), 1)
        self.assertLess(text.index('"$lsregister" -f "$app"'), text.index('"$lsregister" -u "$previous"'),
                        "the moved-away previous app is unregistered once the new one is in place")
        self.assertLess(text.index("finish failed installed_check"), text.index('"$lsregister" -u "$previous"'))
        launchable = text[text.index("launchable() {"):text.index("relaunch() {")]
        self.assertIn("/usr/bin/codesign --verify --deep --strict", launchable)
        self.assertIn("/usr/sbin/spctl --assess --type execute", launchable)
        swap = text.index('/bin/mv "$new" "$app"')
        self.assertLess(text.index('/usr/sbin/spctl --assess --type execute "$new"'), swap, "Gatekeeper before the swap")
        self.assertLess(swap, text.index("finish failed installed_check"), "and the installed bundle once in place")


@unittest.skipIf(os.name == "nt", environment_skip("the macOS script runs on POSIX systems"))
class MacScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(self._cleanup)
        self.app = bundle(self.root / "Applications" / "Angelo.app", "old")
        self.work = self.root / "updates" / "1.0.1"
        self.new = bundle(self.work / "staged" / "Angelo.app", "new")

    def _cleanup(self):
        for folder, _, _ in os.walk(self.root):
            try:
                os.chmod(folder, 0o755)
            except OSError:
                pass
        shutil.rmtree(self.root, ignore_errors=True)

    def run_script(self, pid, new=None, executable="Angelo", requirement="", locked=False, gatekeeper=False):
        request = Request("macos", self.work, pid, "1.0.1", executable, relaunch=False, app=str(self.app),
                          new=str(new or self.new), requirement=requirement, gatekeeper=gatekeeper, invocation=INVOCATION)
        script = update_install.prepare_folder(request)
        if locked:
            (self.work / update_install.LOCK_DIR).mkdir()
        env = update_install.helper_environment(request, {"HOME": str(self.root)})
        done = subprocess.run(["/bin/bash", "--noprofile", "--norc", str(script)], env=env, timeout=60,
                              input="ANGELO_UPDATE_COMMIT:" + INVOCATION + "\n", capture_output=True, text=True)
        if locked:
            return done
        self.assertTrue(update_install.ready(self.work, INVOCATION), done.stderr)
        return update_install.read_result(self.work)

    def test_a_second_installer_for_the_same_update_does_nothing(self):
        done = self.run_script(999999, locked=True)
        self.assertEqual(done.returncode, 0)
        self.assertFalse(update_install.ready(self.work, INVOCATION))
        self.assertIsNone(update_install.read_result(self.work))
        self.assertEqual((self.app / "Contents/marker.txt").read_text(), "old")

    def test_a_stage_that_fails_its_signature_check_at_swap_time_is_never_installed(self):
        result = self.run_script(999999, requirement='identifier "studio.hyperbond.angelo"')   # The stand-in is unsigned.
        self.assertEqual((result["status"], result["step"]), ("failed", "signature"))
        self.assertEqual((self.app / "Contents/marker.txt").read_text(), "old")
        self.assertTrue(self.new.exists())

    @unittest.skipUnless(sys.platform == "darwin", environment_skip("codesign and spctl are macOS tools"))
    def test_a_stage_gatekeeper_refuses_is_never_installed_when_the_running_app_is_approved(self):
        for path, marker in ((self.app, "old"), (self.new, "new")):
            adhoc(path, marker)   # Sealed, but ad hoc: Gatekeeper refuses it.
        # The installed stand-in is registered with Launch Services like a real update: unregistered again here.
        self.addCleanup(subprocess.run, [LSREGISTER, "-u", str(self.app)], capture_output=True)
        requirement = 'identifier "%s"' % TEST_ID
        result = self.run_script(999999, requirement=requirement, gatekeeper=True)
        self.assertEqual((result["status"], result["step"]), ("failed", "gatekeeper"))
        self.assertEqual((self.app / "Contents/Resources/marker.txt").read_text(), "old")
        result = self.run_script(999999, requirement=requirement)   # A development build: the signature alone.
        self.assertEqual((result["status"], result["step"]), ("installed", "swap"))
        self.assertEqual((self.app / "Contents/Resources/marker.txt").read_text(), "new")

    def test_it_waits_for_angelo_then_swaps_the_bundles(self):
        # Never reaped while the script runs (a zombie once it ends), as when Angelo's parent does not wait for it.
        angelo = subprocess.Popen(["/bin/sleep", "1"])
        self.addCleanup(angelo.wait)
        started = time.monotonic()
        result = self.run_script(angelo.pid)
        self.assertGreaterEqual(time.monotonic() - started, 0.9, "nothing moved while Angelo ran")
        self.assertEqual((result["status"], result["step"], result["version"]), ("installed", "swap", "1.0.1"))
        self.assertEqual((self.app / "Contents/marker.txt").read_text(), "new")
        previous = Path((self.work / "previous.txt").read_text().strip())
        self.assertEqual((previous / "Contents/marker.txt").read_text(), "old")
        self.assertFalse(self.new.exists())

    def test_a_failed_second_rename_puts_the_old_app_back(self):
        os.chmod(self.new.parent, stat.S_IRUSR | stat.S_IXUSR)   # The staged bundle can't be moved out.
        result = self.run_script(999999)
        self.assertEqual((result["status"], result["step"]), ("failed", "move_new"))
        self.assertEqual((self.app / "Contents/marker.txt").read_text(), "old")

    def test_a_missing_update_changes_nothing(self):
        result = self.run_script(999999, new=self.work / "nothing" / "Angelo.app")
        self.assertEqual((result["status"], result["step"]), ("failed", "missing_update"))
        self.assertEqual((self.app / "Contents/marker.txt").read_text(), "old")

    def test_another_copy_of_the_app_running_stops_the_swap(self):
        executable = self.app / "Contents/MacOS/Angelo"
        if sys.platform == "darwin":
            # macOS refuses to run a copied system binary: the stand-in executable is a link to sleep, so the
            # kernel runs that same file however the copy is started.
            executable.symlink_to(shutil.which("sleep"))
            wait = ["3600"]
        else:
            # Not a copy of coreutils: the multi-call uutils on Ubuntu 26.04 runners picks its tool by the file's own
            # name and exits 1 as "coreutils: unknown program 'Angelo'" (CI runs 40880625304, 40895325478). A copied
            # shell does not care what it is called, and waits in its read builtin, so no child replaces it in /proc.
            shutil.copyfile(shutil.which("sh"), executable)
            os.chmod(executable, 0o755)
            wait = ["-c", "read _"]
        (self.root / "angelo").symlink_to(executable)   # A link of another name, as a person might make.
        (self.root / "Linked.app").symlink_to(self.app)
        # ps reports a process by the path it was started as; the script must still see the file it runs.
        starts = {"its own path": ([str(executable)], None), "a link to it": ([str(self.root / "angelo")], None),
                  "a link to the bundle": ([str(self.root / "Linked.app/Contents/MacOS/Angelo")], None),
                  "a relative path": (["./MacOS/Angelo"], self.app / "Contents")}
        for how, (command, cwd) in starts.items():
            with self.subTest(started_through=how):
                # The stand-in runs until it is killed, and must be alive when the script looks (checked below).
                other = subprocess.Popen(command + wait, cwd=cwd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    time.sleep(0.2)
                    result = self.run_script(999999)
                    if other.poll() is not None:
                        self.fail("the stand-in copy exited (code %s) before the script looked for it: %s" % (
                            other.returncode, other.stderr.read().decode(errors="replace").strip()))
                finally:
                    other.kill()
                    other.communicate()
                self.assertEqual((result["status"], result["step"]), ("aborted", "another_instance"))
                self.assertEqual((self.app / "Contents/marker.txt").read_text(), "old")
                for name in (update_install.READY_FILE, update_install.RESULT_FILE, update_install.LOCK_DIR):
                    path = self.work / name
                    shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)

    def test_a_copy_of_the_app_elsewhere_does_not_stop_the_swap(self):
        (self.app / "Contents/MacOS/Angelo").write_bytes(b"installed")
        executable = bundle(self.root / "Elsewhere" / "Angelo.app", "other") / "Contents/MacOS/Angelo"
        if sys.platform == "darwin":
            executable.symlink_to(shutil.which("sleep"))
            wait = ["3600"]
        else:
            shutil.copyfile(shutil.which("sh"), executable)
            os.chmod(executable, 0o755)
            wait = ["-c", "read _"]
        other = subprocess.Popen([str(executable)] + wait, stdin=subprocess.PIPE)
        self.addCleanup(other.communicate)
        self.addCleanup(other.kill)
        time.sleep(0.2)
        result = self.run_script(999999)
        self.assertEqual((result["status"], result["step"]), ("installed", "swap"), "another file is another app")


class WindowsUpdateEvidenceTests(unittest.TestCase):
    """The Windows end-to-end update proves what the download page says: the app's own download carries no Mark of
    the Web, so SmartScreen does not ask again for an update (the e2e runs on the VM; its parts are pinned here)."""

    def test_the_driver_checks_the_staged_installer_for_the_mark_of_the_web(self):
        here = Path(__file__).resolve().parent
        driver = (here / "update_e2e_driver.py").read_text(encoding="utf-8")
        self.assertIn('open(str(path) + ":Zone.Identifier", "rb")', driver)
        self.assertIn('check("staged_installer_has_no_mark_of_the_web"', driver)
        ready = driver.index('state["wait_reason"] = update_ready.wait_reason()')
        self.assertLess(ready, driver.index("staged_installer_has_no_mark_of_the_web"), "checked once the update is ready")
        e2e = (here / "update_e2e_windows.py").read_text(encoding="utf-8")
        self.assertIn('report.data["smartscreen"] = smartscreen_settings()', e2e)
        self.assertIn("driver_checks_passed", e2e, "the driver's checks, this one included, decide the run")


if __name__ == "__main__":
    unittest.main()
