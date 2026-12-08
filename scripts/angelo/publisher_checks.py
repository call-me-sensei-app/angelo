# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local installer, detached signature and delta checks for the Studio publisher."""

import hashlib
import json
import re
import struct
import sys
import tarfile
from pathlib import Path

import builder_paths
import msi_signing as msi_signing_module
import r2_client
import release_checks
import release_downloads as layout
from published_files import Item, PublishError

DELTA_NAME = re.compile(r"[A-Za-z]+-(%s)-to-(%s)-([a-z0-9-]+)\.delta\.tar\.xz"
                        % (layout.VERSION_PATTERN, layout.VERSION_PATTERN), re.ASCII)
DELTA_FORMAT = "angelo-bundle-delta-1"   # update_delta.FORMAT; this tool stays importable without the add-on.
# One PUT carries at most about 5 GiB on R2; the installers are well under a gigabyte.
MAX_UPLOAD = 5_000_000_000
# Compound File Binary (MS-CFB), the container of an MSI, and the stream Authenticode adds when it signs one.
CFB_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
CFB_END, CFB_FREE = 0xFFFFFFFE, 0xFFFFFFFF
MSI_SIGNATURE_STREAM = "\x05DigitalSignature"


def sha256_of(path):
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(r2_client.BLOCK), b""):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def msi_entries(path):
    with open(path, "rb") as handle:
        return read_msi_entries(handle, path.name)


def read_msi_entries(handle, name):
    """The names of every stream and storage in an MSI's directory (MS-CFB section 2.6)."""
    header = handle.read(512)
    if len(header) < 512 or header[:8] != CFB_MAGIC:
        raise PublishError("%s is not a Windows Installer package (no Compound File header)" % name)
    shift = struct.unpack_from("<H", header, 0x1E)[0]
    if shift not in (9, 12):
        raise PublishError("%s has an unknown sector size" % name)
    size = 1 << shift
    fat_count, first_directory = struct.unpack_from("<II", header, 0x2C)
    first_difat, difat_count = struct.unpack_from("<II", header, 0x44)

    def sector(number):
        handle.seek((number + 1) * size)
        data = handle.read(size)
        if len(data) != size:
            raise PublishError("%s is truncated" % name)
        return data

    fat_sectors = [n for n in struct.unpack_from("<109I", header, 0x4C) if n not in (CFB_END, CFB_FREE)]
    next_difat = first_difat
    for _ in range(difat_count):
        entries = struct.unpack("<%dI" % (size // 4), sector(next_difat))
        fat_sectors += [n for n in entries[:-1] if n not in (CFB_END, CFB_FREE)]
        next_difat = entries[-1]
    fat = []
    for number in fat_sectors[:fat_count]:
        fat += struct.unpack("<%dI" % (size // 4), sector(number))
    names, number, seen = [], first_directory, set()
    while number not in (CFB_END, CFB_FREE):
        if number in seen or number >= len(fat):
            raise PublishError("%s has a broken directory chain" % name)
        seen.add(number)
        data = sector(number)
        for offset in range(0, size, 128):
            length, kind = struct.unpack_from("<HB", data, offset + 64)
            if kind in (1, 2) and 2 <= length <= 64:  # A storage or a stream.
                names.append(data[offset:offset + length - 2].decode("utf-16-le", "replace"))
        number = fat[number]
    return names


def check_disk_image(path, runner, platform):
    """Refuse a disk image that is not signed, stapled and accepted by Gatekeeper as notarized; macOS only."""
    if platform != "darwin":
        raise PublishError("the disk image's signature and stapled ticket can only be checked on macOS")
    import sign_notarize_macos  # Imported here: it reads the identity and loads macOS-only helpers.
    runner = runner or sign_notarize_macos.Runner()
    try:
        runner(["codesign", "--verify", "--strict", "--verbose=2", str(path)])
        return sign_notarize_macos.check_notarized_image(path, runner)
    except sign_notarize_macos.ReleaseError as error:
        raise PublishError("%s is not a signed, stapled and notarized disk image: %s" % (path.name, error)) from None


def check_macos_installer(path, runner, host_platform):
    check_disk_image(path, runner, host_platform)
    try:
        report = builder_paths.scan_disk_image(path, runner)
    except builder_paths.ScanError as error:
        raise PublishError("%s: %s" % (path.name, error)) from None
    check_macos_scan(path, report)


def check_macos_scan(path, report):
    if report["hits"]:
        raise PublishError("%s embeds builder paths or credentials:\n%s" % (
            path.name, "\n".join(builder_paths.summary(report)[1:])))


def check_installer_header(handle, name):
    if release_checks.is_lfs_pointer(handle.read(1024)):
        raise PublishError("%s is a Git LFS pointer, not the installer" % name)


def check_installer(version, platform, path, runner=None, host_platform=sys.platform, msi_signing=None,
                    signatures=True):
    """The checked ``Item`` for one installer, or PublishError naming the first problem. ``signatures`` False
    (``--verify-only``, which compares published files with local ones) skips the signature checks."""
    path = Path(path)
    name = layout.installer_name(version, platform)
    if path.name != name:
        raise PublishError("%s must be named %s to be published as %s's %s installer" % (path, name, version,
                                                                                         platform))
    if not path.is_file():
        raise PublishError("%s is not a file" % path)
    with open(path, "rb") as handle:
        check_installer_header(handle, path.name)
    if signatures and platform == "macos-arm64":
        check_macos_installer(path, runner, host_platform)
    elif signatures and platform == "linux-x64":
        problem = builder_paths.receipt_problem(path) or linux_signature_problem(version, path)
        if problem:
            raise PublishError(problem)
    elif signatures:
        signed = MSI_SIGNATURE_STREAM in msi_entries(path)   # first: refuses what is not an MSI at all
        problem = builder_paths.receipt_problem(path)
        if problem:
            raise PublishError(problem)
        # The release declares what its MSI is (--msi-signing); the build's record and the MSI itself must agree.
        problem = msi_signing_module.problem(path, msi_signing, signed)
        if problem:
            raise PublishError(problem)
        if msi_signing == "unsigned":
            print("warning: publishing %s without an Authenticode signature (declared unsigned)" % path.name,
                  file=sys.stderr)
    digest, size = sha256_of(path)
    if not 0 < size <= MAX_UPLOAD:
        raise PublishError("%s is %d bytes; one upload carries 1 byte to %d" % (path.name, size, MAX_UPLOAD))
    return Item(version, name, path, size, digest, platform)


def linux_signature_problem(version, path):
    """None when the tarball's ``.minisig`` and the signed manifest inside it verify against the Linux release keys
    this checkout ships (sign_linux_release.py); otherwise the reason."""
    import sign_linux_release   # Imported here: it loads the add-on's verifier.
    try:
        sign_linux_release.verify_tarball(path, version, sign_linux_release.release_manifest.KEYS_FILE)
    except (sign_linux_release.ReleaseToolError, sign_linux_release.release_manifest.ManifestError, OSError,
            tarfile.TarError) as error:
        return "%s is not a signed Linux release: %s" % (path.name, error)
    return None


def signature_item(version, installer):
    """The checked ``Item`` for the detached signature published beside ``installer`` (a Linux tarball's .minisig,
    already verified by ``check_installer``)."""
    name = layout.signature_name(version, installer.platform)
    path = Path(installer.path).with_name(name)
    digest, size = sha256_of(path)
    item = Item(version, name, path, size, digest, installer.platform)
    item.signs = installer.name
    return item


def check_delta(version, path, platforms):
    """The checked ``Item`` for one delta (``make_update_delta.py``): named for this version, for a platform whose
    installer is in the same run, and a delta whose description goes from its named version to this one."""
    path = Path(path)
    match = DELTA_NAME.fullmatch(path.name)
    if match is None or match.group(2) != version:
        raise PublishError("%s is not named Angelo-<older version>-to-%s-<platform>.delta.tar.xz" % (path.name, version))
    source, platform = match.group(1), match.group(3)
    if path.name != layout.delta_name(source, version, platform):
        raise PublishError("%s must be named %s" % (path.name, layout.delta_name(source, version, platform)))
    if platform not in platforms:
        raise PublishError("%s's installer for %s must be published in the same run" % (path.name, platform))
    try:
        with tarfile.open(path, mode="r|xz") as archive:
            first = archive.next()
            description = json.loads(archive.extractfile(first).read()) if first and first.name == "delta.json" else {}
    except (OSError, tarfile.TarError, ValueError, EOFError, AttributeError):
        description = {}
    if (description.get("format"), description.get("from"), description.get("to")) != (DELTA_FORMAT, source, version):
        raise PublishError("%s is not a %s delta from %s to %s" % (path.name, DELTA_FORMAT, source, version))
    digest, size = sha256_of(path)
    if not 0 < size <= MAX_UPLOAD:
        raise PublishError("%s is %d bytes; one upload carries 1 byte to %d" % (path.name, size, MAX_UPLOAD))
    item = Item(version, path.name, path, size, digest, platform)
    item.source = source
    return item


def plan(version, dmg=None, msi=None, runner=None, host_platform=sys.platform, msi_signing=None,
         signatures=True, deltas=(), tarball=None):
    """The checked installers (with their signatures, then deltas) and ``SHA256SUMS`` (bytes) for a version."""
    layout.check_version(version)
    given = [(platform, path) for platform, path in (("macos-arm64", dmg), ("windows-x64", msi),
                                                      ("linux-x64", tarball)) if path]
    if not given:
        raise PublishError("give the disk image (--dmg), the MSI (--msi), the Linux tarball (--tarball) or several")
    items = [check_installer(version, platform, path, runner, host_platform, msi_signing, signatures)
             for platform, path in given]
    items += [signature_item(version, item) for item in list(items) if item.platform in layout.SIGNATURES]
    items += [check_delta(version, path, {platform for platform, _ in given}) for path in deltas]
    sums = layout.sums_text({item.name: item.sha256 for item in items}).encode("ascii")
    return items, sums
