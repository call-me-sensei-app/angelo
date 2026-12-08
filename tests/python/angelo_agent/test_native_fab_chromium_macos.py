# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS Fab browser: Chromium is admitted only as it was when Angelo started (fab_browser_signature.chromium_refusal),
Google Chrome keeps priority, and every refusal names what happened. Real files in a temporary bundle; the Security
framework is a stand-in (its own checks run in the macOS slot proof)."""
import suite_isolation  # noqa: F401
import ctypes as C
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import fab_posix_facts  # noqa: E402  The POSIX owners: macOS and Linux; Windows has its own.
import file_times  # noqa: E402  A stamp put back exactly, or an error (file_times.py).
fab_posix_facts.require_posix()
import host_test_policy  # noqa: E402
from angelo_agent import fab_browser_launch as launch  # noqa: E402
from angelo_agent import fab_browser_process as process  # noqa: E402
from angelo_agent import fab_browser_signature as signature  # noqa: E402

HASH = 'ab' * 20


def settle(app):
    """Wait until every entry's times have left their clock step, as an installed bundle's long have: a snapshot then
    sees every later write (fab_browser_verdict; a 16 ms tick on Linux's disk file systems, none on APFS)."""
    from angelo_agent import change_clock
    with change_clock.awaited():
        change_clock.settle_all([os.lstat(os.path.join(folder, name)) for folder, folders, files in os.walk(app)
                                 for name in folders + files] + [os.lstat(app)])


class Bundle:
    """A Chromium-shaped bundle in a temporary folder, as chromium.org's snapshots ship: an executable, a framework
    and resources, no seal over the bundle. Recorded with stand-in code hashes."""

    def __init__(self, folder):
        # The resolved folder: macOS's temporary folders sit behind /var -> /private/var, and a program reached
        # through a link is never recorded (chromium_identity).
        self.app = Path(os.path.realpath(folder)) / 'Chromium.app'
        (self.app / 'Contents' / 'MacOS').mkdir(parents=True)
        (self.app / 'Contents' / 'Resources').mkdir()
        (self.app / 'Contents' / 'Frameworks' / 'Chromium Framework.framework').mkdir(parents=True)
        self.program = str(self.app / 'Contents' / 'MacOS' / 'Chromium')
        self.framework = self.app / 'Contents' / 'Frameworks' / 'Chromium Framework.framework' / 'Chromium Framework'
        self.resource = self.app / 'Contents' / 'Resources' / 'page.txt'
        self.write()
        self.hashes, self.may_run = (HASH,), True

    def write(self):
        Path(self.program).write_bytes(b'executable v1')
        self.framework.write_bytes(b'framework v1')
        self.resource.write_bytes(b'resource v1')
        settle(self.app)

    def patched(self):
        return [patch.object(signature.sys, 'platform', 'darwin'),
                patch.object(signature, 'MACOS_CHROMIUM', self.program),
                patch.object(signature, '_chromium', None),
                patch.object(signature, '_code_hashes', lambda app: self.hashes),
                patch.object(process.owned_paths, 'may_run', lambda path: self.may_run),
                patch.object(process.owned_paths, 'vouch_program', return_value=True)]


class ChromiumAdmissionTests(unittest.TestCase):
    """Break-it closing pass, part 2: Chromium as it was when Angelo started, sealed or not (chromium.org's snapshots
    carry only the linker's ad hoc signature): the whole bundle's snapshot, C's may_run, the executable's code hash."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.bundle = Bundle(self.folder.name)
        for patcher in self.bundle.patched():
            patcher.start()
            self.addCleanup(patcher.stop)

    def record(self):
        return signature.remember_chromium(self.bundle.program)

    def test_an_unchanged_unsealed_chromium_is_admitted(self):
        recorded = self.record()
        self.assertEqual(recorded['code_hashes'], (HASH,))
        self.assertTrue(any(entry[0].endswith('page.txt') for entry in recorded['snapshot']), 'every entry')
        process.owned_paths.vouch_program.assert_called_once_with(self.bundle.program)
        self.assertIsNone(signature.chromium_refusal(self.bundle.program))
        self.assertIsNone(launch.program_refusal(self.bundle.program))

    def test_chromium_missing_at_startup_is_refused_until_a_restart(self):
        self.assertEqual(signature.chromium_refusal(self.bundle.program), 'CHROMIUM_NOT_RECORDED')
        os.unlink(self.bundle.program)
        self.assertIsNone(self.record(), 'nothing is recorded without a Chromium')
        self.assertEqual(signature.chromium_refusal(self.bundle.program), 'CHROMIUM_NOT_RECORDED')
        process.owned_paths.vouch_program.assert_not_called()

    def test_any_change_to_any_file_after_startup_is_refused(self):
        bundle = self.bundle

        def rewrite_executable():
            Path(bundle.program).write_bytes(b'executable v2')

        def replace_executable():   # The same bytes in a new file (another inode), renamed over it.
            Path(bundle.program + '.new').write_bytes(b'executable v1')
            os.replace(bundle.program + '.new', bundle.program)

        def swap_framework():   # Nested code, which a seal-less bundle would otherwise not cover.
            bundle.framework.write_bytes(b'framework v2')

        def same_size_same_times():   # The same size, with its modification time put back: the change time moves.
            facts = os.stat(bundle.resource)
            bundle.resource.write_bytes(b'resource v2')
            file_times.set_path_times(bundle.resource, ns=(facts.st_atime_ns, facts.st_mtime_ns))   # Exact, or raises.

        def add_file():
            (bundle.app / 'Contents' / 'Resources' / 'extra.dylib').write_bytes(b'x')

        def remove_file():
            bundle.resource.unlink()

        def refused_by_c():
            bundle.may_run = False
        for change in (rewrite_executable, replace_executable, swap_framework, same_size_same_times, add_file,
                       remove_file, refused_by_c):
            with self.subTest(change=change.__name__):
                with patch.object(signature, '_chromium', None):
                    self.record()
                    self.assertIsNone(signature.chromium_refusal(bundle.program))
                    change()
                    self.assertEqual(signature.chromium_refusal(bundle.program), 'CHROMIUM_CHANGED')
                    self.assertEqual(launch.program_refusal(bundle.program), 'CHROMIUM_CHANGED')
                    self.record()   # Found again later in the process: never re-recorded.
                    self.assertEqual(signature.chromium_refusal(bundle.program), 'CHROMIUM_CHANGED')
                shutil.rmtree(bundle.app)
                Bundle.__init__(bundle, self.folder.name)

    def test_a_bundle_still_in_its_clock_step_is_never_recorded(self):
        from angelo_agent import change_clock
        with patch.object(change_clock, 'settled', return_value=False):
            self.assertIsNone(self.record(), 'a later write in the same step would not show')
        self.assertEqual(signature.chromium_refusal(self.bundle.program), 'CHROMIUM_NOT_RECORDED')

    def test_an_executable_with_no_code_signature_is_unverified(self):
        self.bundle.hashes = ()
        self.record()
        self.assertEqual(signature.chromium_refusal(self.bundle.program), 'CHROMIUM_UNVERIFIED')

    def test_a_program_reached_through_a_link_is_never_recorded(self):
        link = Path(self.folder.name) / 'Linked.app' / 'Contents' / 'MacOS'
        link.mkdir(parents=True)
        (link / 'Chromium').symlink_to(self.bundle.program)
        self.assertIsNone(signature.chromium_identity(str(link / 'Chromium')))

    def test_the_signature_fallback_never_admits_chromium(self):
        """Chrome's route (C's may_run or Google's signature) must not admit Chromium: only its own record does."""
        with patch.object(launch, 'program_admitted', return_value=True):
            self.assertEqual(launch.program_refusal(self.bundle.program), 'CHROMIUM_NOT_RECORDED')

    def test_the_running_leader_must_carry_the_recorded_code_hashes(self):
        self.assertIsNone(signature.running_requirement(self.bundle.program), 'no record: nothing passes')
        self.bundle.hashes = (HASH, 'cd' * 20)   # A universal binary: one hash per architecture.
        self.record()
        self.assertEqual(signature.running_requirement(self.bundle.program),
                         b'cdhash H"%s" or cdhash H"%s"' % (HASH.encode(), b'cd' * 20))
        self.assertEqual(signature.running_requirement('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
                         signature.REQUIREMENT)
        self.assertEqual(signature.running_refusal(self.bundle.program), 'CHROMIUM_CHANGED')
        self.assertEqual(signature.running_refusal(process.MACOS_CHROME), 'CHROME_UNVERIFIED')

    def test_startup_records_chromium_as_angelo_starts_but_not_in_a_worker(self):
        from angelo_agent import parallel_access
        for worker, calls in ((False, 1), (True, 0)):
            with self.subTest(worker=worker), patch.object(signature, 'remember_chromium') as remember, \
                    patch.object(signature, 'remember_installed', return_value=None), \
                    patch.object(parallel_access, 'in_worker', return_value=worker):
                signature.remember_at_startup()
            self.assertEqual(remember.call_count, calls)
            if calls:
                remember.assert_called_once_with(self.bundle.program)


class ChromePriorityTests(unittest.TestCase):
    def found(self, present):
        with patch.object(process.sys, 'platform', 'darwin'), \
                patch.object(process.Path, 'is_file', lambda path: str(path) in present), \
                patch.object(process.os, 'access', return_value=True):
            return process.chrome_program()

    def test_chrome_first_then_chromium_then_a_supported_browser_is_needed(self):
        chrome, chromium = process.MACOS_CHROME, signature.MACOS_CHROMIUM
        self.assertEqual(self.found({chrome, chromium}), chrome)
        self.assertEqual(self.found({chromium}), chromium)
        with self.assertRaises(process.BrowserUnavailable) as caught:
            self.found(set())
        self.assertEqual(caught.exception.code, 'CHROME_REQUIRED')

    def test_chrome_keeps_its_own_admission(self):
        with patch.object(launch.sys, 'platform', 'darwin'), \
                patch.object(launch, 'program_admitted', return_value=False):
            self.assertEqual(launch.program_refusal(process.MACOS_CHROME), 'CHROME_UNVERIFIED')
        with patch.object(launch.sys, 'platform', 'darwin'), \
                patch.object(launch, 'program_admitted', return_value=True):
            self.assertIsNone(launch.program_refusal(process.MACOS_CHROME))

    def test_the_start_checks_what_runs_against_the_program_it_started(self):
        text = Path(process.__file__).read_text(encoding='utf-8')
        self.assertIn('refuse_running(self._pid, program)', text)
        self.assertIn('program_refusal(program)', text)
        text = Path(launch.__file__).read_text(encoding='utf-8')
        self.assertIn('fab_browser_signature.running_signed(pid, program, hardened=kept)', text)
        self.assertIn('fab_browser_signature.running_refusal(program)', text)


class CodeHashTests(unittest.TestCase):
    """_code_hashes against a stand-in Security framework: one signature read per architecture, hex, every object
    released, and an architecture the bundle lacks skipped."""

    def test_each_architecture_hash_is_read_and_everything_released(self):
        released, unique = [], {b'arm64': bytes(range(20)), b'x86_64': None}
        buffers = {}

        class Function:
            def __init__(self, body):
                self.body = body

            def __call__(self, *args):
                return self.body(*args)

        class Foundation:
            def __init__(self):
                self.counter = 300
                self.CFDictionaryGetValue = Function(lambda info, key: info if info in buffers else 0)
                self.CFDataGetLength = Function(lambda data: len(buffers[data]))
                self.CFDataGetBytePtr = Function(lambda data: C.addressof(buffers[data]))

            def CFURLCreateFromFileSystemRepresentation(self, *_):
                self.counter += 1
                return self.counter

            def CFStringCreateWithCString(self, _allocator, text, _encoding):
                self.current = text
                self.counter += 1
                return self.counter

            def CFDictionaryCreate(self, *_):
                self.counter += 1
                return self.counter

            def CFRelease(self, item):
                released.append(item)

        foundation = Foundation()

        class Security:
            def SecStaticCodeCreateWithPathAndAttributes(self, url, flags, attributes, out):
                if unique[foundation.current] is None:
                    return -67061   # errSecCSUnsupportedFormat: no such architecture.
                out._obj.value = 400 + len(buffers)
                return 0

            def SecCodeCopySigningInformation(self, code, flags, out):
                buffers[code + 100] = (C.c_char * 20).from_buffer_copy(unique[foundation.current])
                out._obj.value = code + 100
                return 0
        with patch.object(signature, '_frameworks', return_value=(Security(), foundation)), \
                patch.object(signature.C.c_void_p, 'in_dll', return_value=C.c_void_p(206)), \
                patch.object(signature.C.c_char, 'in_dll', return_value=C.c_char(0)):
            found = signature._code_hashes('/Applications/Chromium.app')
        self.assertEqual(found, (bytes(range(20)).hex(),))
        self.assertEqual(sorted(set(released)), sorted(released), 'each object released once')
        self.assertIn(400, released)
        self.assertIn(500, released)


MAC_TOOLS = sys.platform == 'darwin' and all(shutil.which(tool) for tool in ('clang', 'codesign'))


@unittest.skipUnless(MAC_TOOLS, host_test_policy.environment_skip('macOS Security framework, clang and codesign'))
class RealSecurityTests(unittest.TestCase):
    """The real Security framework on a universal, ad hoc signed and sealed bundle built here: code hashes per
    architecture, the recorded bundle admitted, the running leader checked by PID, and any change refused."""
    SEALED = True

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Path(os.path.realpath(folder.name)) / 'Chromium.app'   # Never through /var's link.
        (self.app / 'Contents' / 'MacOS').mkdir(parents=True)
        (self.app / 'Contents' / 'Resources').mkdir()
        (self.app / 'Contents' / 'Resources' / 'page.txt').write_text('resource')
        (self.app / 'Contents' / 'Info.plist').write_text(
            '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
            '<key>CFBundleExecutable</key><string>Chromium</string>'
            '<key>CFBundleIdentifier</key><string>org.angelo.fab-chromium-test</string></dict></plist>')
        source = self.app.parent / 'main.c'
        source.write_text('#include <unistd.h>\nint main(void) { sleep(60); return 0; }\n')
        self.program = str(self.app / 'Contents' / 'MacOS' / 'Chromium')
        subprocess.run(['clang', '-arch', 'arm64', '-arch', 'x86_64', '-o', self.program, str(source)], check=True)
        if self.SEALED:   # Otherwise as chromium.org ships it: the linker's ad hoc signature, no seal.
            subprocess.run(['codesign', '--force', '--sign', '-', str(self.app)], check=True, capture_output=True)
        for patcher in (patch.object(signature, 'MACOS_CHROMIUM', self.program),
                        patch.object(signature, '_chromium', None),
                        patch.object(process.owned_paths, 'may_run', return_value=True),
                        patch.object(process.owned_paths, 'vouch_program', return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_recorded_bundle_is_admitted_and_runs_as_recorded(self):
        hashes = signature._code_hashes(self.app)
        if self.SEALED:
            self.assertEqual(len(hashes), 2, 'one code hash per architecture')
        else:
            self.assertGreaterEqual(len(hashes), 1, "the linker's signature: at least the arm64 slice")
        self.assertTrue(all(len(value) == 40 for value in hashes))
        self.assertEqual(signature.remember_chromium(self.program)['code_hashes'], hashes)
        self.assertIsNone(signature.chromium_refusal(self.program))
        leader = subprocess.Popen([self.program])
        try:
            self.assertTrue(signature.running_signed(leader.pid, self.program))
            self.assertFalse(signature.running_signed(leader.pid, process.MACOS_CHROME), "Google's requirement fails")
        finally:
            leader.kill()
            leader.wait()

    # The tampering tests never launch the bundle first: once a bundle has run, macOS refuses other programs' writes
    # into it (App Management), so a test could not change it afterwards.
    def test_a_changed_resource_is_changed(self):
        signature.remember_chromium(self.program)
        (self.app / 'Contents' / 'Resources' / 'page.txt').write_text('changed')
        self.assertEqual(signature.chromium_refusal(self.program), 'CHROMIUM_CHANGED')

    def test_a_replaced_executable_is_changed(self):
        """Replaced as an updater does."""
        signature.remember_chromium(self.program)
        Path(self.program + '.new').write_bytes(Path(self.program).read_bytes() + b'\0')
        os.replace(self.program + '.new', self.program)
        self.assertEqual(signature.chromium_refusal(self.program), 'CHROMIUM_CHANGED')

    def test_a_bundle_resigned_after_startup_is_changed(self):
        signature.remember_chromium(self.program)
        subprocess.run(['codesign', '--force', '--sign', '-', str(self.app)], check=True, capture_output=True)
        self.assertEqual(signature.chromium_refusal(self.program), 'CHROMIUM_CHANGED')


@unittest.skipUnless(MAC_TOOLS, host_test_policy.environment_skip('macOS Security framework, clang and codesign'))
class RealUnsealedTests(RealSecurityTests):
    """The same against a bundle with no seal, as chromium.org's snapshots ship (break-it closing pass, part 2)."""
    SEALED = False


CHROME_INSTALLED = sys.platform == 'darwin' and Path(process.MACOS_CHROME).is_file()


@unittest.skipUnless(CHROME_INSTALLED, host_test_policy.environment_skip('Google Chrome installed on macOS'))
class RealChromeTests(unittest.TestCase):
    """The installed Google Chrome against the real Security framework: its static signature and sealed version, and a
    running (headless, temporary profile) leader at and above the floor."""

    def test_installed_chrome_passes_statically_and_running_and_the_floor_holds_on_what_runs(self):
        installed = signature.version(signature.application(process.MACOS_CHROME))
        with patch.object(signature, '_floor', None):
            passed, sealed, flags = signature._static_facts(signature.application(process.MACOS_CHROME),
                                                            signature.REQUIREMENT)
            self.assertTrue(passed)
            self.assertEqual(sealed, installed, 'the sealed version is the installed one')
            self.assertEqual(flags & 0x12000, 0x12000, 'signed for the hardened runtime with library validation')
            self.assertTrue(signature.google_signed(process.MACOS_CHROME))
        with tempfile.TemporaryDirectory(dir='/private/tmp') as profile:
            leader = subprocess.Popen([process.MACOS_CHROME, '--headless=new', '--user-data-dir=' + profile,
                                       '--no-first-run', '--no-default-browser-check', 'about:blank'],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                with patch.object(signature, '_floor', installed):
                    self.assertTrue(signature.running_signed(leader.pid, process.MACOS_CHROME))
                    self.assertTrue(signature.running_signed(leader.pid, process.MACOS_CHROME, hardened=True),
                                    'runs with the hardened runtime and library validation')
                with patch.object(signature, '_floor', installed[:1] + (installed[1] + 1,) + installed[2:]):
                    self.assertFalse(signature.running_signed(leader.pid, process.MACOS_CHROME), 'below the floor')
            finally:
                try:
                    os.killpg(leader.pid, 9)
                except ProcessLookupError:
                    pass
                leader.wait()


class Anything:
    """A stand-in Security and CoreFoundation: every Sec* call succeeds (CheckValidity returns ``validity``) and fills
    its out-pointer with a fresh handle, every CF* call returns a fresh handle, and releases are recorded."""

    def __init__(self, validity=0):
        self.handle, self.validity, self.released = 500, validity, []

    def __getattr__(self, name):
        if name == 'CFRelease':
            return self.released.append

        def call(*args):
            self.handle += 1
            if name.startswith('Sec'):
                if hasattr(args[-1], '_obj'):
                    args[-1]._obj.value = self.handle
                return self.validity if name.endswith('CheckValidity') else 0
            return self.handle
        return call


class FloorOnWhatRunsTests(unittest.TestCase):
    """Break-it closing pass, part 1, item 2: the floor is compared with the version the validated signature seals,
    on the static code and on the running guest, never with an Info.plist read again by path."""

    def setUp(self):
        stand_in = Anything()
        for patcher in (patch.object(signature.sys, 'platform', 'darwin'),
                        patch.object(signature, '_frameworks', return_value=(stand_in, stand_in)),
                        patch.object(signature.C.c_void_p, 'in_dll', return_value=C.c_void_p(206)),
                        patch.object(signature.C.c_char, 'in_dll', return_value=C.c_char(0)),
                        patch.object(signature, '_floor', (132, 0, 1, 0))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_static_check_uses_the_signed_version_not_the_file(self):
        with patch.object(signature, 'version', return_value=(140, 0, 0, 0)), \
                patch.object(signature, '_signed_version', return_value=(131, 0, 1, 0)):
            self.assertFalse(signature.google_signed(process.MACOS_CHROME), 'an old signed Chrome under a new plist')
        with patch.object(signature, 'version', return_value=(100, 0, 0, 0)), \
                patch.object(signature, '_signed_version', return_value=(132, 0, 1, 0)):
            self.assertTrue(signature.google_signed(process.MACOS_CHROME))
        with patch.object(signature, '_signed_version', return_value=None):
            self.assertFalse(signature.google_signed(process.MACOS_CHROME), 'no sealed version: refused')

    def test_the_running_leader_must_be_at_or_above_the_floor(self):
        for found, expected in (((131, 9, 9, 9), False), ((132, 0, 1, 0), True), ((133, 0, 0, 0), True), (None, False)):
            with self.subTest(found=found), patch.object(signature, '_signed_version', return_value=found):
                self.assertIs(signature.running_signed(4321, process.MACOS_CHROME), expected)

    def test_hardened_asks_the_running_leader_for_the_runtime_and_library_validation(self):
        for flags, expected in ((0x12000, True), (0x10000, False), (0x2000, False), (0, False)):
            with self.subTest(flags=hex(flags)), patch.object(signature, '_signed_version', return_value=(133,)), \
                    patch.object(signature, '_code_flags', return_value=flags) as read:
                self.assertIs(signature.running_signed(4321, process.MACOS_CHROME, hardened=True), expected)
                self.assertTrue(read.call_args.kwargs['dynamic'], 'the running guest, its status included')
                self.assertTrue(signature.running_signed(4321, process.MACOS_CHROME), 'asked only when hardened')

    def test_chromium_running_is_pinned_by_code_hash_not_version(self):
        with patch.object(signature, '_chromium', {'program': signature.MACOS_CHROMIUM, 'code_hashes': (HASH,)}), \
                patch.object(signature, '_signed_version') as sealed:
            self.assertTrue(signature.running_signed(4321, signature.MACOS_CHROMIUM))
        sealed.assert_not_called()

    def test_the_signed_version_comes_from_the_signing_information_plist(self):
        released, strings = [], {}

        class Foundation:
            def CFStringCreateWithCString(self, _allocator, text, _encoding):
                strings[700] = text
                return 700

            def CFDictionaryGetValue(self, dictionary, key):
                return {(901, 206): 902, (902, 700): 903}.get((dictionary, key), 0)

            def CFGetTypeID(self, value):
                return 7 if value == 903 else 1

            def CFStringGetTypeID(self):
                return 7

            def CFStringGetCString(self, value, buffer, size, _encoding):
                buffer.value = b'131.0.6778.86'
                return True

            def CFRelease(self, item):
                released.append(item)

        class Security:
            def SecCodeCopySigningInformation(self, code, flags, out):
                self.call = (code, flags)
                out._obj.value = 901
                return 0
        security = Security()
        self.assertEqual(signature._signed_version(security, Foundation(), 404), (131, 0, 6778, 86))
        self.assertEqual(security.call, (404, signature.SIGNING_INFORMATION))
        self.assertEqual(strings[700], b'CFBundleShortVersionString')
        self.assertEqual(sorted(released), [700, 901])


class ReasonTests(unittest.TestCase):
    def test_each_chromium_refusal_is_shown_in_its_own_words(self):
        from angelo_agent import fab_host, fab_ui
        for code, words in (('CHROMIUM_CHANGED', 'changed after Angelo started'),
                            ('CHROMIUM_NOT_RECORDED', 'installed after Angelo started'),
                            ('CHROMIUM_UNVERIFIED', 'Use Google Chrome with Fab')):
            with self.subTest(code=code):
                self.assertEqual(fab_host._reason(process.BrowserUnavailable(code)), code)
                self.assertIn(words, fab_ui.REASONS[code])


if __name__ == '__main__':
    unittest.main()
