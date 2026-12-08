# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bound-only native checks and durable handoff of a possibly attached DMG."""

import json
import os
import plistlib
import re
import stat
import subprocess
from xml.parsers.expat import ExpatError

import publisher_dmg_scan
from publisher_darwin_launch import SYSTEM_TOOLS
from published_files import PublishError

DISK = re.compile(r"/dev/disk[0-9]+")
DEVICE = re.compile(r"/dev/disk[0-9]+(?:s[0-9]+)*")
EVENTS = "native-dmg.jsonl"
MOUNT = "mount"


class _UniqueFields(dict):
    def __setitem__(self, key, value):
        if key in self:
            raise ValueError("duplicate plist field")
        super().__setitem__(key, value)


def _plist(text):
    try:
        data = plistlib.loads(text.encode("utf-8"), dict_type=_UniqueFields)
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError, ExpatError) as error:
        raise PublishError("hdiutil returned an unreadable plist") from error
    if not isinstance(data, dict):
        raise PublishError("hdiutil returned an unexpected plist")
    return data


def _entities(image):
    entries = image.get("system-entities") if isinstance(image, dict) else None
    if not isinstance(entries, list) or not entries:
        raise PublishError("hdiutil returned no device inventory")
    devices = {}
    for entry in entries:
        device = entry.get("dev-entry") if isinstance(entry, dict) else None
        mount = entry.get("mount-point") if device is not None else None
        if (not isinstance(device, str) or not DEVICE.fullmatch(device) or device in devices
                or (mount is not None and (not isinstance(mount, str) or not mount.startswith("/")))):
            raise PublishError("hdiutil returned ambiguous device ownership")
        devices[device] = mount
    return devices


def _inventory(text):
    images = _plist(text).get("images")
    if not isinstance(images, list):
        raise PublishError("hdiutil info did not report its attached images")
    result, devices, mounts = {}, set(), set()
    for image in images:
        name = image.get("image-path") if isinstance(image, dict) else None
        if not isinstance(name, str) or not name or name in result:
            raise PublishError("hdiutil info returned ambiguous image ownership")
        entries = _entities(image)
        paths = [path for path in entries.values() if path is not None]
        if devices.intersection(entries) or mounts.intersection(paths) or len(paths) != len(set(paths)):
            raise PublishError("hdiutil info returned shared devices or mount points")
        devices.update(entries)
        mounts.update(paths)
        result[name] = entries
    return result, devices, mounts


def _require_attachment_custodian(custody, image):
    """Require an attempt-scoped owner of attach, teardown and unresolved recovery."""
    # No trusted reservation or OS-backed device owner is integrated. A kit
    # lock, an info result or a caller's assertion cannot stand in for one.
    raise PublishError("Darwin DMG dispatch has no qualified attachment custodian; retain pending recovery")


class _Verification:
    def __init__(self, image, custody, launch, runner, journal, workspace, sync_event):
        self.image, self.custody = image, custody
        self.launch = launch
        self.path = str(custody.check_subject(image))
        self.mount = custody.workspace / MOUNT
        self.runner = runner or subprocess.run
        self.journal = journal
        self.workspace, self.sync_event = workspace, sync_event
        self.released = False

    def record(self, state, **fields):
        self.journal.write(json.dumps({"state": state, **fields}, sort_keys=True) + "\n")
        self.journal.flush()
        self.sync_event(self.journal.fileno())

    def command(self, argv, *, persist_result=False):
        self.check_bindings()
        if argv[:3] == ["xcrun", "stapler", "validate"]:
            # Adapt the shared notarization check without invoking xcrun or
            # allowing Rosetta to choose a different tool ABI.
            command = ["/usr/bin/arch", "-arm64", str(self.launch.stapler), *argv[2:]]
        elif argv[0] in ("codesign", "spctl") or argv[:2] in (["hdiutil", "info"], ["hdiutil", "attach"]):
            command = [SYSTEM_TOOLS[argv[0]], *argv[1:]]
        else:
            raise PublishError("unexpected native DMG command")
        result = self.runner(command, check=False, capture_output=True, text=True, timeout=600,
                             env=self.launch.environment, cwd=self.launch.cwd)
        if persist_result:
            self.record_result(argv[1], result)
        if result.returncode:
            raise PublishError("%s failed (%d): %s" % (" ".join(argv[:2]), result.returncode,
                                                       (result.stderr or result.stdout).strip()[-1500:]))
        self.check_bindings()
        return result

    def check_bindings(self):
        self.launch.check()
        self.custody.check_subject(self.image)
        self.custody.check_workspace()

    def record_result(self, operation, result):
        self.record(operation + "_result", returncode=result.returncode,
                    stdout=result.stdout[-16000:], stderr=result.stderr[-4000:])

    def inventory(self):
        return _inventory(self.command(["hdiutil", "info", "-plist"]).stdout)

    def verify(self, check_signature):
        self.check_bindings()
        os.fsync(self.workspace)
        try:
            reservation = _require_attachment_custodian(self.custody, self.image)
        except PublishError as error:
            self.record("dispatch_refused", image=self.path, image_device=self.image.identity[0],
                        image_inode=self.image.identity[1], sha256=self.image.sha256, size=self.image.size,
                        error=str(error))
            raise
        completion = None
        with reservation as attachment:
            completion = self.scan_and_release(check_signature, attachment)
        if completion is None:
            raise PublishError("DMG attachment custodian exited without verified teardown")
        self.check_bindings()
        self.record("released")
        self.released = True
        report, scan_error = completion
        if scan_error is not None:
            raise scan_error
        return report

    def scan_and_release(self, check_signature, attachment):
        os.mkdir(MOUNT, mode=0o700, dir_fd=self.workspace)
        mount_entry = os.stat(MOUNT, dir_fd=self.workspace, follow_symlinks=False)
        os.fsync(self.workspace)
        self.record("checking", image=self.path, image_device=self.image.identity[0],
                    image_inode=self.image.identity[1], sha256=self.image.sha256, size=self.image.size,
                    mount=str(self.mount), mount_device=mount_entry.st_dev, mount_inode=mount_entry.st_ino)
        check_signature(self.command)
        images, previous_devices, mounts = self.inventory()
        if self.path in images or str(self.mount) in mounts:
            raise PublishError("an attached image already uses the bound DMG or its mount point")
        self.record("attaching")
        result = self.command(["hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-owners", "on",
                               "-mountpoint", str(self.mount), "-plist", self.path], persist_result=True)
        attached = _entities(_plist(result.stdout))
        whole_disks = [device for device in attached if DISK.fullmatch(device)]
        mounted = [device for device, path in attached.items() if path is not None]
        if (len(whole_disks) != 1 or len(mounted) != 1 or attached[mounted[0]] != str(self.mount)
                or mounted[0] == whole_disks[0] or previous_devices.intersection(attached)
                or any(device != whole_disks[0] and not device.startswith(whole_disks[0] + "s")
                       for device in attached)):
            raise PublishError("attach did not report a new whole disk with the single owned mount point")
        device = whole_disks[0]
        self.confirm_attachment(attached)
        self.record("attached", device=device, entities=attached)
        report, scan_error = None, None
        try:
            report = publisher_dmg_scan.scan(self.custody, self.mount, mounted[0], mount_entry)
        except Exception as error:
            self.record("scan_failed", error=str(error)[-4000:])
            scan_error = error
        self.confirm_attachment(attached)
        # The reservation's custodian owns actual teardown. Inventory supplies
        # corroborating evidence about the attachment.
        result = attachment.detach(device, attached)
        self.record_result("detach", result)
        if result.returncode:
            raise PublishError("custodian detach failed (%d): %s" %
                               (result.returncode, (result.stderr or result.stdout).strip()[-1500:]))
        images, devices, mounts = self.inventory()
        if self.path in images or devices.intersection(attached) or str(self.mount) in mounts:
            raise PublishError("the owned disk image still appears in hdiutil info after detach")
        self.remove_mount(mount_entry)
        return report, scan_error

    def confirm_attachment(self, attached):
        images, _, _ = self.inventory()
        if images.get(self.path) != attached:
            self.record("ownership_conflict", expected=attached, observed=images.get(self.path))
            raise PublishError("hdiutil info does not confirm the exact owned disk image attachment")

    def remove_mount(self, original):
        entry = os.stat(MOUNT, dir_fd=self.workspace, follow_symlinks=False)
        if not stat.S_ISDIR(entry.st_mode) or (entry.st_dev, entry.st_ino) != (original.st_dev, original.st_ino):
            raise PublishError("mount directory does not match the original empty directory after detach")
        try:
            os.rmdir(MOUNT, dir_fd=self.workspace)
        except OSError as error:
            raise PublishError("could not remove the owned mount directory: %s" % error) from error
        os.fsync(self.workspace)


def verify(image, custody, launch, runner, check_signature, *, sync_event):
    history = custody.workspace / EVENTS
    with custody.open_workspace() as workspace:
        fd = os.open(EVENTS, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=workspace)
        with os.fdopen(fd, "w", encoding="utf-8") as journal:
            verification = _Verification(image, custody, launch, runner, journal, workspace, sync_event)
            try:
                return verification.verify(check_signature)
            except Exception as error:
                try:
                    if not verification.released:
                        verification.record("failed", error=str(error)[-4000:])
                except OSError as journal_error:
                    raise PublishError("bound DMG verification failed and could not persist the failure in %s: %s "
                                       "(verification error: %s)" % (history, journal_error, error)) from error
                raise PublishError("bound DMG verification failed; inspect guarded recovery record %s: %s" %
                                   (history, error)) from error
