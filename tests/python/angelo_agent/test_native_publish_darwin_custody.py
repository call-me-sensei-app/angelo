# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline named-DMG custody and teardown tests. No platform trust changes or native commands."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import json
import os
import plistlib
import stat
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from host_test_policy import environment_skip
from test_native_publish_bound_inputs import NativeDmgTools, digest, input_payloads, json_bytes, run_cli

import builder_paths
import publish_installers as publisher
import publisher_darwin_custody as darwin
import publisher_darwin_launch as launch
import publisher_dmg_scan as dmg_scan
import publisher_inputs as inputs
import publisher_native_dmg as native
import release_downloads as layout

SCAN = dmg_scan.scan
CHECK_ROOT = dmg_scan._check_root
REQUIRE_CUSTODIAN = native._require_attachment_custodian


@unittest.skipUnless(os.name == "posix", environment_skip("Darwin custody fixtures need POSIX descriptors"))
class NamedInputsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.stage = self.root / "staging"
        self.workspace = self.root / "guard"
        self.stage.mkdir()
        self.workspace.mkdir(mode=0o700)
        self.pretend_uid = 731
        self.weak = {}
        self.stage_uuid = "19c6a04a-dbc7-4a11-91d8-e9852234b4a4"
        self.workspace_uuid = "1d93173b-0648-44c5-8097-7d23f78fe002"
        self.payload_uuid = "5e7e6a75-4d90-4225-aaff-eedbf1c9ad9a"
        self.mount = self.workspace / native.MOUNT
        self.slice = self.root / "slice-fixture"
        self.slice.write_bytes(b"local disk descriptor stand-in")
        self.slice_label = NativeDmgTools.device + "s1"
        self.walk_handles = set()
        self.mounted_entries = set()
        self.apfs = darwin.MountIdentity((12, 0), b"apfs", 0, b"/", b"/dev/disk1s2", 0, darwin.MNT_LOCAL, 0)
        self.hfs = darwin.MountIdentity((41, 0), b"hfs", 0, os.fsencode(self.mount),
                                       os.fsencode(self.slice_label), self.pretend_uid, dmg_scan.REQUIRED_FLAGS, 0)
        self.launch = SimpleNamespace(check=mock.Mock(), cwd=self.root, environment={"LC_ALL": "C"},
                                      stapler="/fixture/Xcode/usr/bin/stapler",
                                      launch_env={"ANGELO_KEYCHAIN_SERVICE": "fake local evidence"})
        self.version = layout.checkout_version()
        self.cut, self.pin = "7" * 40, digest(b"independent verification fixture")
        self.dmg = layout.installer_name(self.version, "macos-arm64")
        self.msi = layout.installer_name(self.version, "windows-x64")
        self.image = self.stage / self.dmg
        self.payloads = input_payloads(self.dmg, self.msi, self.cut)
        self.manifest = {"kind": inputs.DARWIN_KIND, "version": self.version, "cut": self.cut,
                         "verified_sha256": self.pin, "files": {},
                         "custody": {"staging_directory": str(self.stage), "recovery_workspace": str(self.workspace),
                                     "staging_volume_uuid": self.stage_uuid, "workspace_volume_uuid": self.workspace_uuid,
                                     "payload_volume_uuid": self.payload_uuid, "mount_owner": self.pretend_uid}}
        for name, data in self.payloads.items():
            path = self.stage / name
            path.write_bytes(data)
            fd = self.inherit(path)
            entry = os.fstat(fd)
            self.manifest["files"][name] = {"fd": fd, "device": entry.st_dev, "inode": entry.st_ino,
                                            "size": len(data), "sha256": digest(data)}

        # Stand in for kernel observations and the source qualification gate only.
        # Walks, opens, hashes, file replacement, inventory parsing and the journal use the real code.
        for module, name, options in (
            (inputs, "darwin_custody", {"return_value": darwin}),
            (launch, "Launch", {"return_value": self.launch}),
            (darwin, "publisher_uid", {"return_value": self.pretend_uid}),
            (darwin, "mount_identity", {"side_effect": self.platform_mount}),
            (darwin, "volume_uuid", {"side_effect": self.platform_uuid}),
            (darwin, "_no_acl", {"return_value": True}),
            (darwin, "fstat", {"side_effect": self.platform_stat}),
            (darwin, "sync_event", {"side_effect": os.fsync}),
            (dmg_scan, "_open_slice", {"side_effect": self.open_slice}),
            (dmg_scan, "_check_slice", {"side_effect": self.check_slice}),
            (dmg_scan, "_check_root", {"side_effect": self.track_root}),
        ):
            patch = mock.patch.object(module, name, **options)
            patch.start()
            self.addCleanup(patch.stop)

    def platform_mount(self, fd):
        return self.hfs if darwin.identity(os.fstat(fd)) in self.mounted_entries else self.apfs

    def platform_uuid(self, fd):
        if self.platform_mount(fd).filesystem == b"hfs":
            return self.payload_uuid
        if darwin.identity(os.fstat(fd)) == darwin.identity(self.workspace.stat()):
            return self.workspace_uuid
        return self.stage_uuid

    def open_slice(self, path):
        self.assertEqual(path, self.slice_label)
        fd = os.open(self.slice, os.O_RDONLY)
        self.walk_handles.add(fd)
        return fd

    def check_slice(self, fd, path):
        self.assertEqual(path, self.slice_label)
        entry = os.fstat(fd)
        self.assertEqual(darwin.identity(entry), darwin.identity(self.slice.stat()))
        return SimpleNamespace(st_rdev=self.mount.stat().st_dev, **{
            name: getattr(entry, name) for name in ("st_dev", "st_ino", "st_mode", "st_nlink",
                                                    "st_size", "st_mtime_ns", "st_ctime_ns")})

    def track_root(self, fd, *args):
        self.walk_handles.add(fd)
        return CHECK_ROOT(fd, *args)

    def scan_mount(self, custody, path, slice_path, original):
        self.mounted_entries = {darwin.identity(entry.lstat()) for entry in (path, *path.rglob("*"))}
        # Present separate device observations for the mount and its underlying directory.
        try:
            return SCAN(custody, path, slice_path, SimpleNamespace(st_dev=original.st_dev - 1))
        finally:
            # The backing temp filesystem can reuse a scanned inode after teardown.
            self.mounted_entries.clear()

    def dispatch(self, runner, *, custodian=True):
        self.walk_handles.clear()

        @contextmanager
        def reserve(_custody, _image):
            def detach(device, attached):
                self.assertEqual(attached[device + "s1"], str(self.mount))
                for fd in self.walk_handles:
                    with self.assertRaises(OSError):
                        os.fstat(fd)
                # In-process fixture. It consumes only this temporary directory.
                return runner(["fixture/hdiutil", "detach", device])

            yield SimpleNamespace(detach=detach)

        def command(argv, **kwargs):
            self.assertIn(argv[0], {*launch.SYSTEM_TOOLS.values(), "/usr/bin/arch"})
            self.assertEqual(kwargs["env"], self.launch.environment)
            self.assertEqual(kwargs["cwd"], self.launch.cwd)
            return runner(argv, **kwargs)

        with mock.patch.object(dmg_scan, "scan", side_effect=self.scan_mount), \
                mock.patch.object(native, "_require_attachment_custodian",
                                  side_effect=reserve if custodian else REQUIRE_CUSTODIAN):
            return run_cli(self.argv(), runner=command, host_platform="darwin", environ={})

    def inherit(self, path, mode=os.O_RDONLY):
        fd = os.open(path, mode)
        self.addCleanup(os.close, fd)
        os.set_inheritable(fd, True)
        return fd

    def platform_stat(self, fd):
        entry = os.fstat(fd)
        workspace = darwin.identity(entry) == darwin.identity(self.workspace.stat())
        protected = stat.S_ISREG(entry.st_mode) or darwin.identity(entry) == darwin.identity(self.stage.stat())
        values = dict(st_dev=entry.st_dev, st_ino=entry.st_ino, st_nlink=entry.st_nlink, st_size=entry.st_size,
                      st_mtime_ns=entry.st_mtime_ns, st_ctime_ns=entry.st_ctime_ns,
                      st_uid=self.pretend_uid if workspace else 0,
                      st_mode=entry.st_mode if workspace else entry.st_mode & ~0o022,
                      st_flags=darwin.SF_IMMUTABLE if protected else 0)
        values.update(self.weak.get(darwin.identity(entry), {}))
        return SimpleNamespace(**values)

    def argv(self):
        manifest = self.stage / darwin.MANIFEST_NAME
        manifest.write_bytes(json_bytes(self.manifest))
        return [inputs.DARWIN_OPTION, str(self.inherit(manifest)), "--cut", self.cut,
                "--version", self.version, "--verified-sha256", self.pin]

    def journal(self):
        return [json.loads(line) for line in (self.workspace / native.EVENTS).read_text().splitlines()]

    def refuse(self, message, runner=None, *, custodian=True):
        runner = runner or mock.Mock(side_effect=AssertionError("native consumer started"))
        with mock.patch.object(publisher, "bound_environ", side_effect=AssertionError("loaded credentials")), \
                mock.patch.object(publisher, "publish_checked", side_effect=AssertionError("reached publication")):
            status, out, error = self.dispatch(runner, custodian=custodian)
        self.assertEqual((status, out), (1, ""))
        self.assertIn(message, error)

    def test_named_identity_from_manifest_through_each_native_consumer_and_upload(self):
        record = self.manifest["files"][self.dmg]
        device, inode = record["device"], record["inode"]
        consumed = []

        def consume(argv):
            path = Path(argv[-1])
            self.assertEqual(path, self.image)
            self.assertEqual(darwin.identity(path.stat()), (device, inode))
            self.assertEqual(path.read_bytes(), self.payloads[self.dmg])
            consumed.append(Path(argv[0]).name)
            states = [entry["state"] for entry in self.journal()]
            self.assertIn("attaching" if consumed[-1] == "hdiutil" else "checking", states)

        def put_stream(key, handle, size, sha256, headers):
            name = Path(key).name
            # Replacing the inherited descriptor slot after capture must never change the PUT.
            original = self.manifest["files"][name]["fd"]
            os.dup2(alternate, original)
            payload = handle.read(19) + handle.read()
            self.assertEqual((len(payload), digest(payload)), (size, sha256))
            self.assertEqual(payload, self.payloads[name])
            self.assertEqual(headers["If-None-Match"], "*")
            uploaded[name] = payload
            return 200

        def publish(_version, items, _sums, _target, _environ):
            self.assertEqual(self.journal()[-1]["state"], "released")
            self.assertFalse((self.workspace / native.MOUNT).exists())
            for item in items:
                publisher.upload(SimpleNamespace(put_stream=put_stream), item)
            return {"feed_downloads": []}

        other = self.root / "replacement"
        other.write_bytes(b"foreign inherited descriptor")
        alternate = self.inherit(other)
        uploaded = {}
        tools = NativeDmgTools(consume)
        def security(argv, **kwargs):
            self.assertEqual(argv[:2], ["/usr/bin/security", "find-generic-password"])
            self.assertEqual(kwargs["env"], self.launch.environment)
            self.assertEqual(kwargs["cwd"], self.launch.cwd)
            self.assertEqual(self.journal()[-1]["state"], "released")
            return SimpleNamespace(stdout="fixture-value\n")

        with mock.patch.object(publisher, "publish_checked", side_effect=publish), \
                mock.patch.object(publisher.subprocess, "run", side_effect=security) as keychain:
            status, out, error = self.dispatch(tools)
        self.assertEqual(status, 0, error)
        self.assertEqual(keychain.call_count, len(publisher.ENVIRONMENT))
        self.assertEqual(consumed, ["codesign", "stapler", "spctl", "hdiutil"])
        self.assertEqual(list(uploaded), [self.dmg, self.msi])
        self.assertEqual(json.loads(out)["bound_inputs"]["files"][self.dmg]["sha256"], record["sha256"])
        attached = next(entry for entry in self.journal() if entry["state"] == "attached")
        self.assertEqual(attached["device"], tools.device)

    def test_missing_or_extra_custody_fields_are_refused(self):
        record = self.manifest.pop("custody")
        self.refuse("does not match v2")
        self.manifest["custody"] = dict(record, allow_weak=True)
        self.refuse("exact custody record")

    def test_apfs_volume_pins_are_independent_of_the_stage_and_workspace_inodes(self):
        record = self.manifest["custody"]
        for field in ("staging_volume_uuid", "workspace_volume_uuid"):
            with self.subTest(field=field):
                saved, record[field] = record[field], self.payload_uuid
                self.refuse("differs from its pinned APFS volume UUID")
                record[field] = saved

    def test_absent_host_reservation_keeps_recovery_pending_before_native_dispatch(self):
        tools = NativeDmgTools()
        self.refuse("retain pending recovery", tools, custodian=False)
        evidence = self.journal()
        self.assertEqual([entry["state"] for entry in evidence], ["dispatch_refused", "failed"])
        self.assertEqual(evidence[0]["sha256"], self.manifest["files"][self.dmg]["sha256"])
        self.assertEqual(tools.log, [])
        self.assertFalse(self.mount.exists())

    def test_root_must_match_the_slice_type_flags_owner_and_uuid(self):
        approved = self.hfs
        variants = ({"source": b"/dev/disk42s1"}, {"filesystem": b"apfs"},
                    {"point": b"/different-mount"}, {"owner": 517},
                    {"flags": approved.flags & ~darwin.MNT_RDONLY},
                    {"flags": approved.flags | darwin.MNT_IGNORE_OWNERSHIP})
        for change in variants:
            with self.subTest(change=change):
                self.hfs = approved._replace(**change)
                self.refuse("exact local read-only HFS mount", NativeDmgTools())
                self.assertEqual(self.journal()[-1]["state"], "released")
                (self.workspace / native.EVENTS).unlink()
        self.hfs = approved
        self.manifest["custody"]["payload_volume_uuid"] = self.stage_uuid
        self.refuse("pinned payload volume UUID", NativeDmgTools())

    def test_post_native_sweep_rechecks_manifest_installer_and_witness(self):
        for name in (darwin.MANIFEST_NAME, self.msi, "verify.json"):
            with self.subTest(name=name):
                tools = NativeDmgTools()
                subject = self.stage / name
                original = subject.read_bytes() if subject.exists() else None

                def drift(argv, **kwargs):
                    result = tools(argv, **kwargs)
                    if argv[1] == "detach":
                        entry = subject.stat()
                        self.weak[darwin.identity(entry)] = {"st_ctime_ns": entry.st_ctime_ns + 1}
                    return result

                self.refuse("metadata changed after capture", drift)
                self.assertEqual(self.journal()[-1]["state"], "released")
                self.weak.clear()
                if original is not None:
                    self.assertEqual(subject.read_bytes(), original)
                (self.workspace / native.EVENTS).unlink()

    def test_owner_immutable_flag_alone_is_refused_for_both_file_and_directory(self):
        for path, expected in ((self.image, "root-owned, single-link system-immutable"),
                               (self.stage, "staging directory must be system-immutable")):
            with self.subTest(path=path):
                self.weak[darwin.identity(path.stat())] = {"st_flags": 0x2}
                self.refuse(expected)
                self.weak.clear()

    def test_ancestral_write_or_unverifiable_acl_is_refused(self):
        self.weak[darwin.identity(self.root.stat())] = {"st_mode": stat.S_IFDIR | 0o775}
        self.refuse("ancestor grants discretionary mutation")
        self.weak.clear()
        with mock.patch.object(darwin, "_no_acl", return_value=False):
            self.refuse("ancestor grants discretionary mutation")

    def test_non_root_owner_and_writable_descriptor_are_refused(self):
        self.weak[darwin.identity(self.image.stat())] = {"st_uid": self.pretend_uid}
        self.refuse("root-owned, single-link system-immutable")
        self.weak.clear()
        self.manifest["files"][self.dmg]["fd"] = self.inherit(self.image, os.O_RDWR)
        self.refuse("requires an inherited read-only descriptor")

    def test_symlink_ancestry_is_refused(self):
        real = self.root / "renamed"
        self.stage.rename(real)
        self.stage.symlink_to(real, target_is_directory=True)
        self.refuse(str(self.stage.name))

    def test_same_bytes_at_a_different_named_inode_are_refused(self):
        self.image.unlink()
        self.image.write_bytes(self.payloads[self.dmg])
        # Stand in for the old immutable inode even after simulating a forbidden replacement.
        opened = self.manifest["files"][self.dmg]["fd"]
        self.weak[darwin.identity(os.fstat(opened))] = {"st_nlink": 1}
        self.refuse("differs from the captured identity")

    def test_subject_change_between_native_consumers_stops_before_attach(self):
        def consume(_argv):
            replacement = self.stage / "replacement"
            replacement.write_bytes(self.payloads[self.dmg])
            replacement.replace(self.image)

        tools = NativeDmgTools(consume)
        self.refuse("system-immutable object", tools)
        self.assertEqual([args[0] for args in tools.log], ["codesign"])
        self.assertEqual(self.journal()[-1]["state"], "failed")

    def test_named_subject_change_after_teardown_prevents_stream_open(self):
        def publish(_version, items, _sums, _target, _environ):
            self.assertEqual(self.journal()[-1]["state"], "released")
            self.assertFalse(self.mounted_entries)
            old = self.manifest["files"][self.dmg]["fd"]
            captured = os.fstat(old)
            replacement = self.stage / "replacement"
            replacement.write_bytes(self.payloads[self.dmg])
            replacement.replace(self.image)
            # Keep the kernel-policy observation strong to exercise identity comparison at PUT.
            self.weak[darwin.identity(captured)] = {"st_nlink": 1, "st_ctime_ns": captured.st_ctime_ns}
            bucket = mock.Mock()
            try:
                publisher.upload(bucket, items[0])
            finally:
                bucket.put_stream.assert_not_called()

        with mock.patch.object(publisher, "publish_checked", side_effect=publish), \
                mock.patch.object(publisher, "bound_environ", return_value={}):
            status, out, error = self.dispatch(NativeDmgTools())
        self.assertEqual((status, out), (1, ""))
        self.assertIn("differs from the captured identity", error)

    def test_failure_to_sync_initial_evidence_stops_all_native_commands(self):
        with mock.patch.object(darwin, "sync_event", side_effect=OSError("journal sync failed")):
            self.refuse("journal sync failed")

    def test_failed_attach_with_live_device_keeps_evidence_without_detaching(self):
        tools = NativeDmgTools()

        def incomplete(argv, **kwargs):
            answer = tools(argv, **kwargs)
            if argv[1] == "attach":
                answer.returncode, answer.stderr = 9, "helper returned after partial attach"
            return answer

        self.refuse("helper returned after partial attach", incomplete)
        self.assertIsNotNone(tools.entities)
        self.assertFalse(any(args[1] == "detach" for args in tools.log))
        self.assertEqual([event["state"] for event in self.journal()],
                         ["checking", "attaching", "attach_result", "failed"])

    def test_preexisting_device_is_never_detached(self):
        tools = NativeDmgTools()
        tools.image = str(self.image)
        tools.entities = [{"dev-entry": tools.device}]
        self.refuse("already uses the bound DMG", tools)
        self.assertFalse(any(args[1] in {"attach", "detach"} for args in tools.log))

    def test_unknown_device_after_attach_is_never_detached(self):
        tools = NativeDmgTools()

        def conflict(argv, **kwargs):
            answer = tools(argv, **kwargs)
            if argv[1] == "attach":
                tools.entities[0]["dev-entry"] = "/dev/disk95"
            return answer

        self.refuse("does not confirm the exact owned", conflict)
        self.assertFalse(any(args[1] == "detach" for args in tools.log))
        self.assertTrue((self.workspace / native.MOUNT).exists())

    def test_ownership_must_still_match_after_scanning(self):
        tools = NativeDmgTools()

        def scan(*_args):
            tools.entities[0]["dev-entry"] = "/dev/disk22"
            return {"hits": {}}

        with mock.patch.object(self, "scan_mount", side_effect=scan):
            self.refuse("does not confirm the exact owned", tools)
        self.assertFalse(any(args[1] == "detach" for args in tools.log))
        self.assertIn("attached", [record["state"] for record in self.journal()])

    def test_nonzero_detach_preserves_owned_device_and_mount(self):
        tools = NativeDmgTools()

        def busy(argv, **kwargs):
            if argv[1] == "detach":
                self.assertEqual(argv[2:], [tools.device])
                return SimpleNamespace(returncode=16, stdout="", stderr="device busy")
            return tools(argv, **kwargs)

        self.refuse("device busy", busy)
        journal = self.journal()
        self.assertEqual(journal[-3]["device"], tools.device)
        self.assertEqual(journal[-2]["returncode"], 16)
        self.assertEqual(journal[-1]["state"], "failed")
        self.assertTrue((self.workspace / native.MOUNT).exists())

    def test_zero_detach_with_lingering_image_prevents_cleanup_and_release(self):
        tools = NativeDmgTools()

        def linger(argv, **kwargs):
            if argv[1] == "detach":
                self.assertEqual(argv[2:], [tools.device])
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return tools(argv, **kwargs)

        self.refuse("still appears in hdiutil info", linger)
        self.assertTrue((self.workspace / native.MOUNT).exists())
        self.assertNotIn("released", [event["state"] for event in self.journal()])

    def test_checked_detach_does_not_mask_cleanup_failure(self):
        tools = NativeDmgTools()

        def dirty(argv, **kwargs):
            answer = tools(argv, **kwargs)
            if argv[1] == "detach":
                (tools.mount / "unrecognized file").write_bytes(b"preserve this evidence")
            return answer

        self.refuse("could not remove the owned mount directory", dirty)
        self.assertIsNone(tools.entities)
        self.assertTrue((tools.mount / "unrecognized file").exists())
        self.assertNotIn("released", [event["state"] for event in self.journal()])

    def test_failed_scan_still_completes_teardown_with_a_durable_result(self):
        tools = NativeDmgTools()
        with mock.patch.object(builder_paths, "scan_payload", side_effect=builder_paths.ScanError("cannot scan image")):
            self.refuse("cannot scan image", tools)
        self.assertEqual([event["state"] for event in self.journal()][-3:],
                         ["scan_failed", "detach_result", "released"])
        self.assertFalse(tools.mount.exists())

    def test_invalid_attach_plist_is_ambiguous_and_preserved(self):
        tools = NativeDmgTools()

        def malformed(argv, **kwargs):
            answer = tools(argv, **kwargs)
            if argv[1] == "attach":
                answer.stdout = plistlib.dumps({"system-entities": [{"dev-entry": "disk-any"}]}).decode()
            return answer

        self.refuse("ambiguous device ownership", malformed)
        self.assertTrue(tools.mount.exists())
        self.assertFalse(any(args[1] == "detach" for args in tools.log))


if __name__ == "__main__":
    unittest.main()
