# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The tagged publisher's strict descriptor handoff. See doc/angelo/releasing.rst."""

import hashlib
import io
import json
import os
import re
import stat
import sys
from contextlib import ExitStack, contextmanager

import builder_paths
import msi_signing
import publisher_checks as checks
import release_checks
import release_downloads as layout
from published_files import Item, PublishError
from r2_client import BLOCK

OPTION = "--bound-inputs-v1"
KIND = "angelo-publisher-inputs-1"
DARWIN_OPTION = "--bound-inputs-v2"
DARWIN_KIND = "angelo-publisher-inputs-2"
SHA256 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
MAX_DESCRIPTOR = (1 << 31) - 1
MAX_METADATA = 4 << 20


def requested(argv):
    # Keep malformed bound invocations on the credential-free intake path, too.
    return any(arg.startswith("--bound") or arg.partition("=")[0] in ("--cut", "--verified-sha256")
               for arg in argv)


def parse_options(argv):
    bound_option = DARWIN_OPTION if DARWIN_OPTION in argv[::2] else OPTION
    expected = {bound_option, "--cut", "--version", "--verified-sha256"}
    if len(argv) != 2 * len(expected) or set(argv[::2]) != expected:
        raise PublishError("expected exactly %s FD --cut COMMIT --version VERSION --verified-sha256 SHA256"
                           % bound_option)
    options = dict(zip(argv[::2], argv[1::2]))
    value, cut, verified = options[bound_option], options["--cut"], options["--verified-sha256"]
    if not re.fullmatch(r"[1-9][0-9]{0,9}", value) or not 3 <= int(value) <= MAX_DESCRIPTOR:
        raise PublishError("the manifest requires an inherited descriptor number of 3 or greater")
    if not COMMIT.fullmatch(cut) or not SHA256.fullmatch(verified):
        raise PublishError("bound inputs require a full cut commit and a VERIFIED SHA-256 in lower-case hex")
    version = layout.check_version(options["--version"])
    if version != layout.checkout_version():
        raise PublishError("the bound version differs from the tagged publisher's release version")
    return int(value), cut, version, verified, bound_option == DARWIN_OPTION


def darwin_custody():
    if sys.platform != "darwin":
        raise PublishError("bound v2 requires Darwin native custody")
    import publisher_darwin_custody
    publisher_darwin_custody.require_qualified()
    return publisher_darwin_custody


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("non-JSON constant")


def read_object(subject, *, encoding="utf-8"):
    with subject.open() as handle:
        try:
            data = json.loads(handle.read().decode(encoding), object_pairs_hook=_unique_object,
                              parse_constant=_reject_constant)
        except (ValueError, RecursionError) as error:
            raise PublishError("%s must be valid JSON with unique fields (%s)" % (
                subject.name, type(error).__name__)) from None
    if not isinstance(data, dict):
        raise PublishError("%s must be a JSON object" % subject.name)
    return data


def _require_immutable(fd, name):
    if sys.platform != "linux":
        raise PublishError("bound publishing has no qualified immutable descriptor and canonical DMG path on this host")
    import fcntl

    required_flags = ("F_GET_SEALS", "F_SEAL_WRITE", "F_SEAL_GROW", "F_SEAL_SHRINK", "F_SEAL_SEAL")
    if not all(hasattr(fcntl, flag) for flag in required_flags):
        raise PublishError("bound publishing needs kernel-enforced file seals")
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    if (flags & (os.O_ACCMODE | os.O_PATH)) != os.O_RDONLY:
        raise PublishError("%s requires an inherited read-only descriptor" % name)
    required_seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
    try:
        seals = fcntl.fcntl(fd, fcntl.F_GET_SEALS)
    except OSError:
        seals = 0
    if (seals & required_seals) != required_seals:
        raise PublishError("%s requires immutable backing with write, grow, shrink and seal locks" % name)


class _DescriptorReader(io.RawIOBase):
    """A local cursor independent of the inherited open description's shared offset."""

    def __init__(self, fd, size):
        super().__init__()
        self.fd, self.size, self.offset = fd, size, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=os.SEEK_SET):
        if whence == os.SEEK_CUR:
            offset += self.offset
        elif whence == os.SEEK_END:
            offset += self.size
        elif whence != os.SEEK_SET:
            raise ValueError("unsupported seek origin")
        if offset < 0:
            raise ValueError("negative seek offset")
        self.offset = offset
        return offset

    def tell(self):
        return self.offset

    def readinto(self, buffer):
        length = min(len(buffer), self.size - self.offset)
        if length <= 0:
            return 0
        block = os.pread(self.fd, length, self.offset)
        if not block:
            raise OSError("frozen publisher input ended before its recorded size")
        buffer[:len(block)] = block
        self.offset += len(block)
        return len(block)


class BoundFile:
    """A checked object and its canonical release name, held by the intake context."""

    def __init__(self, stack, fd, name, size_limit, require_immutable=_require_immutable, custody=None):
        self.name = name
        if not os.get_inheritable(fd):
            raise PublishError("%s descriptor was not passed for inheritance" % name)
        self.fd = os.dup(fd)
        stack.callback(os.close, self.fd)
        if not stat.S_ISREG(os.fstat(self.fd).st_mode):
            raise PublishError("%s needs a regular file descriptor" % name)
        require_immutable(self.fd, name)
        entry = os.fstat(self.fd)
        self.identity, self.size = (entry.st_dev, entry.st_ino), entry.st_size
        self.timestamps = entry.st_mtime_ns, entry.st_ctime_ns
        if not 0 < self.size <= size_limit:
            raise PublishError("%s is outside its allowed byte count" % name)
        self.sha256 = None
        self.custody = custody

    @contextmanager
    def open(self):
        if self.custody is not None:
            self.custody.check_subject(self)
        with io.BufferedReader(_DescriptorReader(self.fd, self.size)) as reader:
            yield reader
        if self.custody is not None:
            self.custody.check_subject(self)

    def validate(self, record):
        if self.identity != (record["device"], record["inode"]):
            raise PublishError("%s descriptor identity differs from the manifest" % self.name)
        if self.size != record["size"]:
            raise PublishError("%s byte count differs from the manifest" % self.name)
        digest, count = hashlib.sha256(), 0
        with self.open() as handle:
            for block in iter(lambda: handle.read(BLOCK), b""):
                digest.update(block)
                count += len(block)
        sha256 = digest.hexdigest()
        if count != self.size or sha256 != record["sha256"]:
            raise PublishError("%s bytes differ from the manifest" % self.name)
        self.sha256 = sha256


def _file_record(record, name):
    if (not isinstance(record, dict) or set(record) != {"fd", "device", "inode", "size", "sha256"}
            or any(type(record[field]) is not int for field in ("fd", "device", "inode", "size"))
            or not 3 <= record["fd"] <= MAX_DESCRIPTOR or record["device"] < 0 or record["inode"] < 1
            or not isinstance(record["sha256"], str) or not SHA256.fullmatch(record["sha256"])):
        raise PublishError("%s has an invalid descriptor record" % name)
    return record


@contextmanager
def capture(manifest_fd, cut, version, verified, *, darwin=False):
    dmg = layout.installer_name(version, "macos-arm64")
    msi = layout.installer_name(version, "windows-x64")
    sizes = {dmg: checks.MAX_UPLOAD, msi: checks.MAX_UPLOAD, "verify.json": MAX_METADATA,
             msi + ".signing.json": MAX_METADATA, msi + ".builder-paths.json": MAX_METADATA}
    engine = darwin_custody() if darwin else None
    immutable = engine.require_frozen_file if engine is not None else _require_immutable
    launch = None
    if engine is not None:
        from publisher_darwin_launch import Launch

        launch = Launch()
    with ExitStack() as stack:
        manifest_name = engine.MANIFEST_NAME if engine is not None else "bound manifest"
        manifest = BoundFile(stack, manifest_fd, manifest_name, MAX_METADATA, immutable)
        record = read_object(manifest)
        fields = {"kind", "cut", "version", "verified_sha256", "files"}
        if darwin:
            fields.add("custody")
        if set(record) != fields or (
                record["kind"], record["cut"], record["version"], record["verified_sha256"]) != (
                    DARWIN_KIND if darwin else KIND, cut, version, verified):
            raise PublishError("bound manifest does not match %s, the cut, release version and VERIFIED digest"
                               % ("v2" if darwin else "v1"))
        files = record["files"]
        if not isinstance(files, dict) or set(files) != set(sizes):
            raise PublishError("bound manifest requires exactly the five canonical installer and witness names")
        custody = engine.Custody(record["custody"]) if engine is not None else None
        if custody is not None:
            custody.check_subject(manifest)
        seen_fds, seen_files = {manifest_fd}, {manifest.identity}
        captured = {}
        for name, size_limit in sizes.items():
            entry = _file_record(files[name], name)
            fd = entry["fd"]
            if fd in seen_fds:
                raise PublishError("bound manifest uses a descriptor more than once")
            subject = BoundFile(stack, fd, name, size_limit, immutable, custody)
            if subject.identity in seen_files:
                raise PublishError("bound manifest uses a file object more than once")
            subject.validate(entry)
            captured[name] = subject
            seen_fds.add(fd)
            seen_files.add(subject.identity)
        yield captured, manifest, custody, launch


def check_windows_witnesses(msi, files, cut, signed):
    signing = files[msi.name + ".signing.json"]
    record = read_object(signing)
    if set(record) != {"kind", "installer", "sha256", "signing"}:
        raise PublishError("%s has unexpected signing record fields" % signing.name)
    problem = msi_signing.record_problem(record, msi.name, signing.name, lambda: msi.sha256, "signed", signed)
    if problem:
        raise PublishError(problem)

    receipt = files[msi.name + ".builder-paths.json"]
    report = read_object(receipt)
    if (set(report) != {"kind", "installer", "sha256", "hits", "files", "allow_sha256"}
            or (report["kind"], report["installer"], report["sha256"]) != (
                builder_paths.RECEIPT_KIND, msi.name, msi.sha256)
            or type(report["hits"]) is not int or report["hits"] != 0
            or type(report["files"]) is not int or report["files"] <= 0
            or not isinstance(report["allow_sha256"], str) or not SHA256.fullmatch(report["allow_sha256"])):
        raise PublishError("%s must be a clean builder-path receipt for these MSI bytes" % receipt.name)

    verify = read_object(files["verify.json"], encoding="utf-8-sig")
    required = {"commit", "signed_msi_sha256", "unsigned_msi_sha256", "certificate",
                "files", "tables", "summary", "streams"}
    if (set(verify) - {"sign_set"} != required or verify["commit"] != cut
            or verify["signed_msi_sha256"] != msi.sha256
            or not isinstance(verify["unsigned_msi_sha256"], str) or not SHA256.fullmatch(verify["unsigned_msi_sha256"])
            or verify["unsigned_msi_sha256"] == msi.sha256
            or any(not isinstance(verify[key], dict) or not verify[key] for key in ("files", "tables"))
            or any(not isinstance(verify[key], str) or not verify[key].strip() for key in ("summary", "streams"))):
        raise PublishError("verify.json must record completed verification for this cut and these signed MSI bytes")
    if "sign_set" in verify:
        sign_set = verify["sign_set"]
        if not isinstance(sign_set, list) or not sign_set or any(
                not isinstance(entry, str) or not entry.strip() for entry in sign_set):
            raise PublishError("verify.json has an invalid sign_set witness")
    certificate = verify["certificate"]
    try:
        certificates = json.loads(release_checks.IDENTITY.read_text(encoding="utf-8"))["windows"][
            "authenticode_certificates"]
    except (OSError, ValueError, KeyError, TypeError):
        raise PublishError("the tagged publisher has no Windows certificate pins") from None
    if (not isinstance(certificate, str) or not re.fullmatch(r"[0-9A-F]{40}", certificate)
            or not isinstance(certificates, list) or certificate not in certificates):
        raise PublishError("verify.json requires a certificate thumbprint pinned in the tagged identity")


def plan(files, cut, version, runner, host_platform, custody, launch):
    installers = {platform: files[layout.installer_name(version, platform)]
                  for platform in ("macos-arm64", "windows-x64")}
    for subject in installers.values():
        with subject.open() as handle:
            checks.check_installer_header(handle, subject.name)
    msi = installers["windows-x64"]
    with msi.open() as handle:
        signed = checks.MSI_SIGNATURE_STREAM in checks.read_msi_entries(handle, msi.name)
    check_windows_witnesses(msi, files, cut, signed)

    dmg = installers["macos-arm64"]
    if custody is None:
        raise PublishError("bound publication cannot check %s without a protected canonical macOS path" % dmg.name)
    import publisher_darwin_custody
    import publisher_native_dmg

    path = custody.check_subject(dmg)
    report = publisher_native_dmg.verify(
        dmg, custody, launch, runner, lambda run: checks.check_disk_image(path, run, host_platform),
        sync_event=publisher_darwin_custody.sync_event)
    checks.check_macos_scan(path, report)
    items = [Item(version, subject.name, None, subject.size, subject.sha256, platform, input_file=subject)
             for platform, subject in installers.items()]
    sums = layout.sums_text({item.name: item.sha256 for item in items}).encode("ascii")
    return items, sums
