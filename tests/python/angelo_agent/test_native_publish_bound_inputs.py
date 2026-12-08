# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline fixtures for the tagged publisher CLI, descriptor custody and installer PUTs."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import hashlib
import io
import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from host_test_policy import environment_skip

if os.name != "posix":
    raise unittest.SkipTest(environment_skip("publisher custody fixtures need POSIX no-follow directory descriptors"))

from test_native_publish_installers import ROOT, compound_file

import builder_paths
import msi_signing
import publish_installers as publisher
import publisher_darwin_custody as darwin
import publisher_darwin_launch as darwin_launch
import publisher_inputs as inputs
import r2_client
import release_checks
import release_downloads as layout


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return json.dumps(value).encode("utf-8")


def input_payloads(dmg, msi, cut):
    msi_bytes = compound_file([publisher.MSI_SIGNATURE_STREAM, "\x05SummaryInformation"]) + b"payload" * 4000
    msi_hash = digest(msi_bytes)
    certificates = json.loads(release_checks.IDENTITY.read_text(encoding="utf-8"))["windows"][
        "authenticode_certificates"]
    return {
        dmg: b"disk image bytes" * 1500,
        msi: msi_bytes,
        msi + ".signing.json": json_bytes({"kind": msi_signing.KIND, "installer": msi,
                                          "sha256": msi_hash, "signing": "signed"}),
        msi + ".builder-paths.json": json_bytes({"kind": builder_paths.RECEIPT_KIND, "installer": msi,
                                                "sha256": msi_hash, "hits": 0, "files": 300,
                                                "allow_sha256": digest(b"allow rules")}),
        "verify.json": json_bytes({"commit": cut, "unsigned_msi_sha256": digest(b"unsigned"),
                                   "signed_msi_sha256": msi_hash, "certificate": certificates[0],
                                   "files": {"total": 300}, "tables": {"file_rows": 300},
                                   "summary": "summary identical", "streams": "streams passed"}),
    }


class NativeDmgTools:
    """Models tool results without creating a disk device or mounting a filesystem."""

    device = "/dev/disk41"

    def __init__(self, consume=lambda _argv: None):
        self.log, self.image, self.mount, self.entities = [], None, None, None
        self.consume = consume

    def __call__(self, argv, **_kwargs):
        name = Path(argv[0]).name
        if name == "arch":
            if argv[:3] != ["/usr/bin/arch", "-arm64", "/fixture/Xcode/usr/bin/stapler"]:
                raise AssertionError("stapler did not use the pinned arm64 tool")
            name, argv = "stapler", argv[2:]
        self.log.append([name, *argv[1:]])
        answer = SimpleNamespace(returncode=0, stdout="", stderr="")
        if name in {"codesign", "stapler", "spctl"} or argv[1] == "attach":
            self.consume(argv)
        if name == "spctl":
            answer.stderr = "source=Notarized Developer ID"
        elif name == "hdiutil":
            if argv[1] == "info":
                images = [] if self.entities is None else [{"image-path": self.image,
                                                            "system-entities": self.entities}]
                answer.stdout = plistlib.dumps({"images": images}).decode("utf-8")
            elif argv[1] == "attach":
                self.image = argv[-1]
                self.mount = Path(argv[argv.index("-mountpoint") + 1])
                (self.mount / "payload.bin").write_bytes(b"\xcf\xfa\xed\xfe clean executable")
                self.entities = [{"dev-entry": self.device},
                                 {"dev-entry": self.device + "s1", "mount-point": str(self.mount)}]
                answer.stdout = plistlib.dumps({"system-entities": self.entities}).decode("utf-8")
            elif argv[1] == "detach":
                if argv[2:] != [self.device]:
                    raise AssertionError("detach requested an unowned device")
                for path in self.mount.iterdir():
                    if path.is_symlink() or not path.is_dir():
                        path.unlink()
                    else:
                        shutil.rmtree(path)
                self.entities = None
            else:
                raise AssertionError("unexpected hdiutil request")
        return answer


def run_cli(argv, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = publisher.main(argv, **kwargs)
    return status, out.getvalue(), err.getvalue()


def run_wrapper(argv, directory, **kwargs):
    log = directory / "keychain"
    security = directory / "security"
    security.write_text("#!/bin/bash\ntouch %s\nexit 90\n" % shlex.quote(str(log)), encoding="utf-8")
    python = directory / "python3"
    python.write_text("#!/bin/bash\nexec %s \"$@\"\n" % shlex.quote(sys.executable), encoding="utf-8")
    for stand_in in (security, python):
        stand_in.chmod(0o700)
    environ = {"PATH": os.pathsep.join((str(directory), os.defpath)), "ANGELO_KEYCHAIN_SERVICE": "offline-stand-in"}
    result = subprocess.run(["bash", str(ROOT / "scripts/angelo/publish_installers.sh"), *argv],
                            env=environ, capture_output=True, text=True, timeout=15, **kwargs)
    return result, log.exists()


class CLITests(unittest.TestCase):
    def test_mixed_duplicate_and_unknown_options_stop_before_local_checks_or_credentials(self):
        version = layout.checkout_version()
        standard = [inputs.OPTION, "3", "--cut", "a" * 40, "--version", version, "--verified-sha256", "b" * 64]
        variants = [("--dmg", "/alternate.dmg"), ("--msi", "/alternate.msi"),
                    ("--tarball", "/alternate.tar.xz"), ("--delta", "/alternate.delta.tar.xz"),
                    ("--msi-signing", "signed"), ("--verify-only",), ("--allow-unsigned-msi",),
                    ("--dry-run",), ("--check",), ("--version", version), ("--foreign", "argument"),
                    (inputs.DARWIN_OPTION, "4")]
        with mock.patch.object(inputs, "capture", side_effect=AssertionError("opened input")), \
                mock.patch.object(publisher, "bound_environ", side_effect=AssertionError("loaded credentials")), \
                mock.patch.object(r2_client, "connection", side_effect=AssertionError("network")):
            for extra in variants:
                with self.subTest(extra=extra):
                    status, out, err = run_cli(standard + list(extra))
                    self.assertEqual((status, out), (1, ""))
                    self.assertIn("expected exactly", err)
            for marker in ("--bound-inputs-v3", "--bound-inputs", "--bound", inputs.OPTION + "=3"):
                with self.subTest(marker=marker):
                    self.assertEqual(run_cli([marker, *standard[1:]])[:2], (1, ""))

    @unittest.skipIf(os.name == "nt", environment_skip("the publisher shell requires a POSIX host"))
    def test_shell_dispatches_invalid_bound_operands_before_keychain(self):
        with tempfile.TemporaryDirectory() as folder:
            result, keychain_called = run_wrapper(["--msi", "/alternate.msi", inputs.OPTION, "3"], Path(folder))
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("expected exactly", result.stderr)
        self.assertFalse(keychain_called)

    def test_legacy_installer_operands_keep_their_shape(self):
        version = "3.12.101"
        dmg, msi, tar = ("/release/" + layout.installer_name(version, platform) for platform in layout.INSTALLERS)
        with mock.patch.object(publisher, "publish", return_value={"legacy": True}) as publish:
            status, out, _ = run_cli(["--version", version, "--dmg", dmg, "--msi", msi, "--tarball", tar,
                                      "--msi-signing", "signed"], environ={})
        self.assertEqual((status, json.loads(out)), (0, {"legacy": True}))
        arguments = publish.call_args.args[0]
        self.assertEqual((arguments.version, arguments.dmg, arguments.msi, arguments.tarball, arguments.msi_signing),
                         (version, dmg, msi, tar, "signed"))

    @unittest.skipUnless(sys.platform == "darwin", environment_skip("the protected path refusal is specific to macOS"))
    def test_macos_refuses_an_inherited_manifest_before_credentials_or_native_tools(self):
        with tempfile.NamedTemporaryFile() as manifest, open(manifest.name, "rb") as stream:
            os.set_inheritable(stream.fileno(), True)
            argv = [inputs.OPTION, str(stream.fileno()), "--cut", "a" * 40,
                    "--version", layout.checkout_version(), "--verified-sha256", "b" * 64]
            with mock.patch.object(publisher, "bound_environ", side_effect=AssertionError("loaded credentials")), \
                    mock.patch.object(r2_client, "connection", side_effect=AssertionError("network")):
                status, out, err = run_cli(argv, runner=mock.Mock(side_effect=AssertionError("native tool")))
        self.assertEqual((status, out), (1, ""))
        self.assertIn("no qualified immutable descriptor and canonical DMG path", err)

    def test_v2_production_refuses_before_capture_or_credentials(self):
        argv = [inputs.DARWIN_OPTION, "3", "--cut", "a" * 40,
                "--version", layout.checkout_version(), "--verified-sha256", "b" * 64]
        with mock.patch.object(inputs.sys, "platform", "darwin"), \
                mock.patch.object(inputs, "BoundFile", side_effect=AssertionError("opened input")), \
                mock.patch.object(publisher, "bound_environ", side_effect=AssertionError("loaded credentials")):
            status, out, err = run_cli(argv, runner=mock.Mock(side_effect=AssertionError("native tool")))
        self.assertEqual((status, out), (1, ""))
        self.assertIn("disabled pending native custody and recovery qualification", err)

    def test_non_darwin_v2_refuses_before_capture(self):
        argv = [inputs.DARWIN_OPTION, "3", "--cut", "a" * 40,
                "--version", layout.checkout_version(), "--verified-sha256", "b" * 64]
        with mock.patch.object(inputs.sys, "platform", "linux"), \
                mock.patch.object(inputs, "BoundFile", side_effect=AssertionError("opened input")), \
                mock.patch.object(publisher, "bound_environ", side_effect=AssertionError("loaded credentials")):
            status, out, err = run_cli(argv, runner=mock.Mock(side_effect=AssertionError("native tool")))
        self.assertEqual((status, out), (1, ""))
        self.assertIn("bound v2 requires Darwin native custody", err)

    @unittest.skipIf(os.name == "nt", environment_skip("the publisher shell requires a POSIX host"))
    def test_shell_refuses_v2_without_the_unpinned_python_or_keychain(self):
        with tempfile.TemporaryDirectory() as folder:
            result, keychain_called = run_wrapper([inputs.DARWIN_OPTION, "3"], Path(folder))
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("requires the pinned direct launcher", result.stderr)
        self.assertFalse(keychain_called)


@unittest.skipUnless(os.name == "posix", environment_skip("Darwin launcher fixtures need POSIX account APIs"))
class DarwinLaunchTests(unittest.TestCase):
    def test_x86_process_refuses_before_loading_libsystem(self):
        with mock.patch.object(darwin.sys, "platform", "darwin"), \
                mock.patch.object(darwin.os, "uname", return_value=SimpleNamespace(machine="x86_64")), \
                mock.patch.object(darwin.ctypes, "CDLL") as load:
            with self.assertRaisesRegex(publisher.PublishError, "require native arm64 CPython"):
                darwin._libc.__wrapped__()
        load.assert_not_called()

    def test_wrong_mach_o_header_cannot_reach_fstatfs(self):
        library = SimpleNamespace(_NSGetMachExecuteHeader=mock.Mock(return_value=(0xFEEDFACF, 0x01000007)))
        with mock.patch.object(darwin, "require_native_arm64"), \
                mock.patch.object(darwin.ctypes, "CDLL", return_value=library):
            with self.assertRaisesRegex(publisher.PublishError, "native arm64 Mach-O slice"):
                darwin._libc.__wrapped__()

    def test_executable_path_must_match_the_running_dyld_path(self):
        import pwd

        account = SimpleNamespace(pw_dir="/fixture/home", pw_name="fixture")
        flags = SimpleNamespace(isolated=True, dont_write_bytecode=True, no_site=True)
        interpreter = SimpleNamespace(flags=flags, executable="/fixture/python", _base_executable="/fixture/python")
        environment = {"PATH": darwin_launch.SYSTEM_PATH, "HOME": account.pw_dir, "LC_ALL": "C",
                       "ANGELO_PUBLISH_PYTHON": "/fixture/python"}
        with mock.patch.object(darwin, "require_native_arm64"), \
                mock.patch.object(darwin, "publisher_uid", return_value=731), \
                mock.patch.object(pwd, "getpwuid", return_value=account), \
                mock.patch.object(darwin_launch, "os", mock.Mock(wraps=os, environ=environment)), \
                mock.patch.object(darwin_launch, "sys", interpreter), \
                mock.patch.object(Path, "cwd", return_value=Path(darwin_launch.__file__).resolve().parent), \
                mock.patch.object(darwin_launch, "_executing_path", return_value="/fixture/other-python"), \
                mock.patch.object(darwin_launch, "_tool_binding") as bind:
            with self.assertRaisesRegex(publisher.PublishError, "not running the pinned absolute Python executable"):
                darwin_launch.Launch()
        bind.assert_not_called()


@unittest.skipUnless(sys.platform == "linux" and hasattr(os, "memfd_create") and Path("/proc/self/fd").is_dir(),
                     environment_skip("the custody fixtures require Linux memfd seals and procfs"))
class SealedInputsTests(unittest.TestCase):
    def setUp(self):
        import fcntl

        self.fcntl = fcntl
        self.seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.version, self.cut, self.verified = layout.checkout_version(), "4" * 40, digest(b"VERIFIED fixture bytes")
        self.dmg = layout.installer_name(self.version, "macos-arm64")
        self.msi = layout.installer_name(self.version, "windows-x64")
        self.signing = self.msi + ".signing.json"
        self.receipt = self.msi + ".builder-paths.json"
        self.payloads = input_payloads(self.dmg, self.msi, self.cut)
        self.writers = {}
        self.manifest = {"kind": inputs.KIND, "version": self.version, "cut": self.cut,
                         "verified_sha256": self.verified, "files": {}}
        for name, data in self.payloads.items():
            (self.directory / name).write_bytes(data)
            self.set_input(name, data)

    def sealed(self, data, *, seals=True):
        writer = os.memfd_create("publisher-fixture", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        self.addCleanup(os.close, writer)
        with os.fdopen(os.dup(writer), "wb") as stream:
            stream.write(data)
        if seals:
            self.fcntl.fcntl(writer, self.fcntl.F_ADD_SEALS, self.seals)
        reader = os.open("/proc/self/fd/%d" % writer, os.O_RDONLY)
        self.addCleanup(os.close, reader)
        os.set_inheritable(reader, True)
        return writer, reader

    def set_input(self, name, data):
        writer, fd = self.sealed(data)
        entry = os.fstat(fd)
        self.writers[name] = writer
        self.manifest["files"][name] = {"fd": fd, "device": entry.st_dev, "inode": entry.st_ino,
                                        "size": len(data), "sha256": digest(data)}

    def argv(self, raw=None):
        _, manifest_fd = self.sealed(json_bytes(self.manifest) if raw is None else raw)
        return [inputs.OPTION, str(manifest_fd), "--cut", self.cut, "--version", self.version,
                "--verified-sha256", self.verified]

    def refused(self, expected, raw=None):
        with mock.patch.object(publisher, "bound_environ", side_effect=AssertionError("loaded credentials")), \
                mock.patch.object(r2_client, "connection", side_effect=AssertionError("network")):
            status, out, err = run_cli(self.argv(raw), environ={"ANGELO_KEYCHAIN_SERVICE": "offline-stand-in"})
        self.assertEqual((status, out), (1, ""))
        self.assertIn(expected, err)

    def test_manifest_exact_subject_and_fields(self):
        self.refused("without a protected canonical macOS path")
        for field, value in (("kind", "future-schema"), ("cut", "5" * 40), ("version", "7.1.2"),
                             ("verified_sha256", "e" * 64), ("installer_path", "/alternate.msi")):
            with self.subTest(field=field):
                self.refused("does not match v1", json_bytes(dict(self.manifest, **{field: value})))
        raw = json_bytes(self.manifest)
        self.refused("valid JSON with unique fields", b'{"kind":"shadowed",' + raw[1:])
        self.refused("valid JSON with unique fields", raw.replace(b'"size": ', b'"size": 1, "size": ', 1))
        files = self.manifest["files"]
        missing = {name: entry for name, entry in files.items() if name != "verify.json"}
        self.refused("exactly the five canonical", json_bytes(dict(self.manifest, files=missing)))
        extra = dict(files, **{"/alternate.msi": files[self.msi]})
        self.refused("exactly the five canonical", json_bytes(dict(self.manifest, files=extra)))

    def test_shell_passes_all_six_descriptors_to_the_real_child(self):
        argv = self.argv()
        fds = (int(argv[1]), *(entry["fd"] for entry in self.manifest["files"].values()))
        result, keychain_called = run_wrapper(argv, self.directory, pass_fds=fds)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("without a protected canonical macOS path", result.stderr)
        self.assertFalse(keychain_called)

    def test_wrong_size_digest_unknown_entry_field_and_duplicate_descriptor_are_refused(self):
        files = self.manifest["files"]
        original = files[self.msi].copy()
        for field, value, error in (("size", original["size"] + 1, "byte count differs"),
                                    ("sha256", "0" * 64, "bytes differ"),
                                    ("path", "/alternate.msi", "invalid descriptor record"),
                                    ("fd", files[self.dmg]["fd"], "descriptor more than once")):
            with self.subTest(field=field):
                files[self.msi] = dict(original, **{field: value})
                self.refused(error)
        duplicate = os.dup(original["fd"])
        self.addCleanup(os.close, duplicate)
        os.set_inheritable(duplicate, True)
        files[self.signing] = dict(original, fd=duplicate)
        files[self.msi] = original
        self.refused("file object more than once")

    def test_regular_read_only_and_immutable_descriptors_are_all_required(self):
        entry = self.manifest["files"][self.msi]
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        self.addCleanup(os.close, write_end)
        os.set_inheritable(read_end, True)
        entry["fd"] = read_end
        self.refused("regular file descriptor")
        writer = self.writers[self.msi]
        os.set_inheritable(writer, True)
        entry["fd"] = writer
        self.refused("read-only descriptor")
        _, entry["fd"] = self.sealed(self.payloads[self.msi], seals=False)
        self.refused("immutable backing")
        regular = os.open(self.directory / self.msi, os.O_RDONLY)
        self.addCleanup(os.close, regular)
        os.set_inheritable(regular, True)
        entry["fd"] = regular
        self.refused("immutable backing")

    def test_same_byte_inode_swap_before_capture_is_refused(self):
        for name in (self.msi, self.signing):
            with self.subTest(name=name):
                entry = self.manifest["files"][name]
                original = entry["fd"]
                _, entry["fd"] = self.sealed(self.payloads[name])
                self.refused("descriptor identity differs")
                entry["fd"] = original

    def test_checks_enforce_installer_and_witness_agreement_after_all_hashes_match(self):
        for name, data, expected in (
            (self.dmg, b"version https://git-lfs.github.com/spec/v1\noid sha256:123\nsize 123", "Git LFS pointer"),
            (self.msi, b"invalid compound file", "no Compound File header"),
            (self.msi, compound_file(["\x05SummaryInformation"]), "lacks an Authenticode signature"),
            (self.signing, json_bytes({"kind": "wrong"}), "unexpected signing record fields"),
            (self.receipt, json_bytes(dict(json.loads(self.payloads[self.receipt]), hits=1)), "clean builder-path"),
            ("verify.json", json_bytes(dict(json.loads(self.payloads["verify.json"]), commit="6" * 40)),
             "completed verification"),
        ):
            with self.subTest(name=name, expected=expected):
                self.set_input(name, data)
                if name == self.msi:
                    for witness in (self.signing, self.receipt):
                        self.set_input(witness, json_bytes(dict(json.loads(self.payloads[witness]), sha256=digest(data))))
                self.refused(expected)
                for reset in {name, self.signing, self.receipt}:
                    self.set_input(reset, self.payloads[reset])

if __name__ == "__main__":
    unittest.main()
