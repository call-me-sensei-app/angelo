#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Publishes a release's installers to Cloudflare R2 and proves the public download works.

Runbook: doc/angelo/releasing.rst, "Publishing the installers". The layout (bucket ``angelo-downloads``, served only
at https://downloads.angelo.studio/<version>/) is ``release_downloads.py``'s. From the repository root::

    # Every local check and the plan; no network, no credentials:
    python3 scripts/angelo/publish_installers.py --version 1.0.0 \\
        --dmg dist/macos/Angelo-1.0.0-macos-arm64.dmg --msi dist/windows/Angelo-1.0.0-windows-x64.msi --dry-run

    # Publish (publish_installers.sh fills the credentials from the Keychain):
    scripts/angelo/publish_installers.sh --version 1.0.0 --dmg ... --msi ...

    # Deltas for the macOS app (make_update_delta.py) go up in the same run as their version's installers:
    scripts/angelo/publish_installers.sh --version 1.0.1 --dmg ... --msi ... \\
        --delta dist/deltas/Angelo-1.0.0-to-1.0.1-macos-arm64.delta.tar.xz

    # A platform for the version this checkout builds, already published (SHA256SUMS is kept; <installer>.sha256):
    scripts/angelo/publish_installers.sh --version 1.0.1 --msi ... --add-to-version

    # A version published before every installer had its own checksum file: add the missing <installer>.sha256
    # files, each from SHA256SUMS's line, then download every installer again to prove them:
    scripts/angelo/publish_installers.sh --version 1.0.2 --add-checksum-files

    # Verify a published version again, over public HTTPS only (no credentials):
    python3 scripts/angelo/publish_installers.py --version 1.0.0 --dmg ... --msi ... --verify-only

    # The one-time setup check: write, read and delete a probe object, and ask the custom domain for it:
    scripts/angelo/publish_installers.sh --check

Publishing refuses, before anything is sent: a file not named ``Angelo-<version>-<platform>.<dmg|msi|tar.xz>``, a Git
LFS pointer, a Linux tarball whose ``.minisig`` or inner signed manifest does not verify against the shipped Linux
release keys (``sign_linux_release.verify_tarball``) or that lacks a clean builder-path receipt, a disk image that is not signed, stapled and accepted by Gatekeeper as notarized Developer ID (on macOS
only; ``sign_notarize_macos.check_notarized_image``), an MSI that is not what the release declares
(``--msi-signing unsigned|signed`` must match the build's signing record and the MSI's own signature;
msi_signing.py), an installer that embeds a builder path or credential (``builder_paths.py``: the disk
image is mounted read-only and scanned on macOS; an MSI needs the clean receipt the Windows stage writes for exactly
its bytes, ``<msi>.builder-paths.json``), and any object it would write that already exists: no published file is
ever changed. Every installer gets ``<installer>.sha256`` beside it, listing it and the deltas with it, so a download's
checksum is always at its address plus ``.sha256``. A version's first publish uploads its installers, their
``.sha256`` files, then ``SHA256SUMS`` (written here); it also refuses a version holding any installer or checksum
file already. ``--add-to-version`` adds platforms to a version whose ``SHA256SUMS`` exists, never rewriting it, and
only to the version this checkout builds (the identity's label): first each platform's ``<installer>.sha256``, then
those files (``published_files.py``). It refuses a platform the version has and any state the version's verification would
reject (``published_files.coverage``), naming every object a cut-off publish left. Every write carries
``release_downloads.headers`` and ``If-None-Match: *``. Then every file a checksum file lists is downloaded from
the custom domain and compared with it, and every file sent with what was sent: status, size, headers, SHA-256.

Credentials come only from the environment: ``R2_ACCOUNT_ID``, ``R2_DOWNLOADS_ACCESS_KEY_ID`` and
``R2_DOWNLOADS_SECRET_ACCESS_KEY`` (an Account API token with Object Read & Write on this bucket alone). Nothing
here prints, logs or stores a credential, a signature or a provider's error body. Standard library only.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import publisher_inputs  # noqa: E402
import r2_client  # noqa: E402
import release_checks  # noqa: E402
import release_downloads as layout  # noqa: E402
from published_files import (BucketView, Item, PublishError, check_written, checksum_item,  # noqa: E402
                             public_request, refuse_rejected, status_error, stopped_writing, sums_item,
                             verify_version)
from publisher_checks import (CFB_END, CFB_FREE, CFB_MAGIC, DELTA_FORMAT, DELTA_NAME,  # noqa: E402,F401
                              MAX_UPLOAD, MSI_SIGNATURE_STREAM, check_delta, check_disk_image, check_installer,
                              linux_signature_problem, msi_entries, plan, sha256_of, signature_item)

ENVIRONMENT = ("R2_ACCOUNT_ID", "R2_DOWNLOADS_ACCESS_KEY_ID", "R2_DOWNLOADS_SECRET_ACCESS_KEY")
ACCOUNT_ID = re.compile(r"[0-9a-f]{32}")
CHECK_PREFIX = "_check/"
# The website's names for the platforms (angelo-website src/data/release.ts, RELEASE.sha256).
WEBSITE_KEYS = {"macos-arm64": "macos", "windows-x64": "windows", "linux-x64": "linux"}


class Target:
    """One target: in the production configuration the bucket's S3 endpoint and the custom domain. Tests point
    both at a loopback stand-in; the command line never changes them."""

    def __init__(self, endpoint, public_base, bucket=layout.BUCKET, context=None):
        self.endpoint, self.public_base, self.bucket, self.context = endpoint, public_base.rstrip("/"), bucket, context

    @classmethod
    def production(cls, account_id):
        return cls("https://%s.r2.cloudflarestorage.com" % account_id, layout.BASE_URL)


# -- the bucket --------------------------------------------------------------------------------------------------

def credentials_from(environ):
    """``(account id, Credentials)`` from the environment; names a missing variable, never shows a value."""
    missing = [name for name in ENVIRONMENT if not environ.get(name, "").strip()]
    if missing:
        raise PublishError("%s not set: run through scripts/angelo/publish_installers.sh, which reads them from the "
                           "Keychain, or set them in the environment" % ", ".join(missing))
    account = environ["R2_ACCOUNT_ID"].strip()
    if not ACCOUNT_ID.fullmatch(account):
        raise PublishError("R2_ACCOUNT_ID is not a Cloudflare account id (32 lower-case hex characters)")
    values = [environ[name].strip() for name in ENVIRONMENT[1:]]
    if any(re.search(r"\s", value) for value in values):
        raise PublishError("an R2 credential contains white space; store it again")
    return account, r2_client.Credentials(*values)


def checksum_files(version, items, sums, add):
    """The checksum files this run writes, ``[(Item, bytes)]``. Every installer gets ``<installer>.sha256`` beside it,
    listing it and the deltas of its platform in this run, so each download has its checksum at one predictable
    address. A first publish writes them after its files and ``SHA256SUMS`` last (once it exists the version is
    complete); ``--add-to-version`` writes them before its files and never ``SHA256SUMS`` (every object an addition
    writes is named by a checksum file before it exists, so a cut-off is always found)."""
    own = [checksum_item(item, [other for other in items if (other.source is not None or other.signs is not None)
                                and other.platform == item.platform])
           for item in items if item.source is None and item.signs is None]
    return own if add else own + [(sums_item(version, sums), sums)]


def refuse_existing(bucket, version, items, add):
    """Refuse before anything is sent unless every object this run writes is absent and the bucket's view of the
    version is the state the run expects; the names the bucket showed absent, which the verification afterwards
    never asks the custom domain for. A first publish needs a version with no ``SHA256SUMS``, installer or
    ``.sha256`` at all. An addition needs ``SHA256SUMS``, a version its own verification would accept
    (``published_files.coverage``: nothing covered twice, nothing listed missing, no installer uncovered) and
    no file it adds listed already."""
    view = BucketView(bucket, version)
    names = {item.name for item in items}
    installers = [layout.installer_name(version, platform) for platform in layout.INSTALLERS]
    if not add:
        candidates = [item.name for item in items] + [layout.SUMS] + [name for name in installers if name not in names]
        candidates += [layout.checksum_name(name) for name in installers]
        found = [view.key(name) for name in candidates if view.exists(name)]
        if view.key(layout.SUMS) in found:
            hint = ("%s is written once; to add another platform's installer to the version, pass --add-to-version"
                    % layout.SUMS)
        else:
            hint = ("a publish of %s stopped before its %s: delete these objects and publish the version again"
                    % (version, layout.SUMS))
        if found:
            raise PublishError("already published, and never overwritten: %s. %s" % (", ".join(found), hint))
        return view.absent()
    sums = view.checksums(layout.SUMS)
    if sums is None:
        raise PublishError("%s is not published (no %s): publish it without --add-to-version" % (version, layout.SUMS))
    refuse_rejected(view, version, sums, "so nothing is added")
    # Every file a checksum file lists exists (coverage), so a name already listed is among those found here.
    planned = [item.name for item in items] + [entry.name for entry, _ in checksum_files(version, items, b"", add)]
    found = [view.key(name) for name in planned if view.exists(name)]
    if found:
        raise PublishError("already published, and never overwritten: %s. A platform's installer is published once "
                           "per version; publish a new version instead" % ", ".join(found))
    return view.absent()


def upload(bucket, item, data=None):
    headers = dict(item.headers, **{"If-None-Match": "*"})
    print("uploading %s (%.1f MB)" % (item.key, item.size / 1e6), file=sys.stderr)
    if data is not None:
        status = bucket.put_bytes(item.key, data, headers)
    elif item.input_file is not None:
        with item.input_file.open() as handle:
            status = bucket.put_stream(item.key, handle, item.size, item.sha256, headers)
    else:
        status = bucket.put_file(item.key, item.path, item.size, item.sha256, headers)
    if status == 412:
        raise PublishError("%s appeared while publishing (HTTP 412): it was not overwritten" % item.key)
    if status != 200:
        raise status_error("PUT", item.key, status)


def summary(version, items, verified, installers, published):
    """What the website (RELEASE.sha256: every installer the version has) and the update feed
    (sign_update_feed.py build: this run's files) take from this run."""
    return {
        "version": version, "published": published, "verified": verified,
        "sums": layout.url(version, layout.SUMS),
        "checksum_files": [record["url"] for record in verified if record["url"].endswith(layout.CHECKSUM_SUFFIX)],
        "website_sha256": {WEBSITE_KEYS.get(platform, platform): digest for platform, digest in installers.items()},
        "feed_downloads": ["%s=%s" % (item.platform, item.path) for item in items
                           if item.source is None and item.signs is None and item.path is not None],
        "feed_deltas": ["%s=%s=%s" % (item.platform, item.source, item.path) for item in items if item.source is not None],
    }


# -- commands ----------------------------------------------------------------------------------------------------

def publish(arguments, target=None, runner=None, environ=os.environ, host_platform=sys.platform):
    add = getattr(arguments, "add_to_version", False) and not arguments.verify_only
    if add and arguments.version != layout.checkout_version():
        raise PublishError("--add-to-version publishes only the version this checkout builds (%s), not %s: a "
                           "platform is added to a version from that version's own release line"
                           % (layout.checkout_version(), arguments.version))
    items, sums = plan(arguments.version, arguments.dmg, arguments.msi, runner, host_platform,
                       arguments.msi_signing, signatures=not arguments.verify_only,
                       deltas=getattr(arguments, "delta", None) or (), tarball=getattr(arguments, "tarball", None))
    return publish_checked(arguments.version, items, sums, target, environ, add=add,
                           dry_run=arguments.dry_run, verify_only=arguments.verify_only)


def bound_environ(launch):
    """Resolve missing credentials only after the bound plan has passed every local check."""
    from publisher_darwin_launch import SYSTEM_TOOLS

    service = launch.launch_env.get("ANGELO_KEYCHAIN_SERVICE")
    if not service:
        raise PublishError("Darwin bound publication requires the launcher-selected Keychain service")
    values = {}
    for name in ENVIRONMENT:
        try:
            result = subprocess.run(
                [SYSTEM_TOOLS["security"], "find-generic-password", "-s", service, "-a", name, "-w"],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                env=launch.environment, cwd=launch.cwd, timeout=30)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            raise PublishError("could not read the Keychain item for %s" % name) from None
        values[name] = result.stdout.rstrip("\n")
    return values


def publish_bound(argv, target, runner, host_platform):
    fd, cut, version, verified, darwin = publisher_inputs.parse_options(argv)
    with publisher_inputs.capture(fd, cut, version, verified, darwin=darwin) as (files, manifest, custody, launch):
        items, sums = publisher_inputs.plan(files, cut, version, runner, host_platform, custody, launch)
        launch.check()
        custody.check_workspace()
        for subject in (manifest, *files.values()):
            custody.check_subject(subject)
        result = publish_checked(version, items, sums, target, bound_environ(launch))
        result["bound_inputs"] = {"cut": cut, "verified_sha256": verified,
                                  "files": {name: {"size": subject.size, "sha256": subject.sha256}
                                            for name, subject in files.items()}}
        return result


def publish_checked(version, items, sums, target, environ, *, add=False, dry_run=False, verify_only=False):
    checksums = checksum_files(version, items, sums, add)
    if dry_run:
        result = {"dry_run": True, "bucket": layout.BUCKET,
                  "objects": [{"key": item.key, "url": item.url, "size": item.size, "sha256": item.sha256,
                               "headers": item.headers} for item in items + [entry for entry, _ in checksums]]}
        result["checksum_files"] = {entry.name: data.decode("ascii") for entry, data in checksums
                                    if entry.name != layout.SUMS}
        if add:
            result["adds_to_published_version"] = True
        else:
            result["sha256sums"] = sums.decode("ascii")
        return result
    absent = ()
    if not verify_only:
        account, credentials = credentials_from(environ)
        target = target or Target.production(account)
        bucket = r2_client.Bucket(target.endpoint, target.bucket, credentials, context=target.context)
        try:
            refuse_existing(bucket, version, items, add)
            if add:                      # Each platform's checksum file first: it names what follows.
                writes = [(entry, data) for entry, data in checksums] + [(item, None) for item in items]
            else:                        # Each <installer>.sha256, then SHA256SUMS last: the version is complete.
                writes = [(item, None) for item in items] + checksums
            sent = []
            try:
                for entry, data in writes:
                    upload(bucket, entry, data)
                    sent.append(entry.key)
            except (PublishError, r2_client.R2Error) as error:   # Name what it left, and what the bucket shows.
                raise stopped_writing(bucket, version, error, sent) from None
            absent = check_written(bucket, version)
        except r2_client.R2Error as error:
            raise PublishError(str(error)) from None
    target = target or Target(None, layout.BASE_URL)
    print("verifying %s/%s/ from the public address" % (target.public_base, version), file=sys.stderr)
    written = [] if verify_only else [entry for entry, _ in checksums]
    verified, installers = verify_version(target, version, items, written, absent)
    return summary(version, items, verified, installers, published=not verify_only)


def backfill_files(version, sums):
    """``[(Item, bytes)]``: ``<installer>.sha256`` for every installer ``SHA256SUMS`` lists, with the deltas of its
    platform it lists, each line copied from ``SHA256SUMS`` (the layout a first publish writes since 1.0.6)."""
    files = []
    for platform in layout.INSTALLERS:
        name = layout.installer_name(version, platform)
        if name in sums:
            deltas = [Item(version, delta, None, None, digest, platform) for delta, digest in sorted(sums.items())
                      if layout.is_delta_of(delta, version, platform)]
            files.append(checksum_item(Item(version, name, None, None, sums[name], platform), deltas))
    return files


def add_checksum_files(arguments, target=None, environ=os.environ):
    """``--add-checksum-files``: a published version's missing ``<installer>.sha256`` files. Only checksum files are
    written, never over one that exists, and only for a version whose bucket view its verification accepts; then
    the whole version is verified from the custom domain, every installer downloaded and compared with its line."""
    version = arguments.version
    layout.check_version(version)
    if arguments.dry_run:   # Offline, like every dry run: what SHA256SUMS would give is known only at publish time.
        names = [layout.installer_name(version, platform) for platform in layout.INSTALLERS]
        return {"dry_run": True, "bucket": layout.BUCKET, "adds_checksum_files": True,
                "objects": [{"key": layout.object_key(version, layout.checksum_name(name)),
                             "lists": "%s and its deltas, as %s lists them, when it does and this file is absent"
                             % (name, layout.SUMS)} for name in names]}
    account, credentials = credentials_from(environ)
    target = target or Target.production(account)
    bucket = r2_client.Bucket(target.endpoint, target.bucket, credentials, context=target.context)
    try:
        view = BucketView(bucket, version)
        sums = view.checksums(layout.SUMS)
        if sums is None:
            raise PublishError("%s is not published (no %s)" % (version, layout.SUMS))
        refuse_rejected(view, version, sums, "so no checksum file is added")
        files = [(entry, data) for entry, data in backfill_files(version, sums) if not view.exists(entry.name)]
        if not files:
            raise PublishError("every installer %s's %s lists has its own checksum file already" % (version, layout.SUMS))
        sent = []
        try:
            for entry, data in files:
                upload(bucket, entry, data)
                sent.append(entry.key)
        except (PublishError, r2_client.R2Error) as error:
            raise stopped_writing(bucket, version, error, sent) from None
        absent = check_written(bucket, version)
    except r2_client.R2Error as error:
        raise PublishError(str(error)) from None
    print("verifying %s/%s/ from the public address" % (target.public_base, version), file=sys.stderr)
    verified, installers = verify_version(target, version, (), [entry for entry, _ in files], absent)
    return summary(version, [], verified, installers, published=True)


def check(target=None, environ=os.environ, report=print):
    """The setup check; True when every step passed. The probe is a random ``_check/`` key holding a random line,
    stored ``no-store`` so no cache keeps it, and deleted again."""
    account, credentials = credentials_from(environ)
    target = target or Target.production(account)
    bucket = r2_client.Bucket(target.endpoint, target.bucket, credentials, context=target.context)
    key = "%s%s.txt" % (CHECK_PREFIX, uuid.uuid4().hex)
    body = ("angelo downloads check %s\n" % uuid.uuid4().hex).encode("ascii")
    passed = True

    def step(label, run):
        nonlocal passed
        try:
            run()
            report("ok    %s" % label)
        except (PublishError, r2_client.R2Error) as error:
            passed = False
            report("FAIL  %s: %s" % (label, error))

    def write():
        status = bucket.put_bytes(key, body, {"Content-Type": "text/plain", "Cache-Control": "no-store",
                                              "If-None-Match": "*"})
        if status != 200:
            raise status_error("PUT", key, status)

    def read():
        status, data = bucket.get(key)
        if status != 200 or data != body:
            raise status_error("GET", key, status) if status != 200 else PublishError("the content differs")

    def domain():
        received = []
        status, _ = public_request(target, "GET", key, sink=received.append)
        if status != 200 or b"".join(received) != body:
            raise PublishError("%s/%s answered %s%s: connect %s to %s as a custom domain" % (
                target.public_base, key, status, "" if status != 200 else " with other content", layout.HOST,
                layout.BUCKET))

    def delete():
        status = bucket.delete(key)
        if status not in (200, 204):
            raise status_error("DELETE", key, status)
        status, _ = bucket.head(key)
        if status != 404:
            raise status_error("HEAD after delete", key, status)

    step("write a probe object (%s) to %s" % (key, layout.BUCKET), write)
    if passed:
        step("read it back through the S3 API", read)
        step("%s serves it over HTTPS" % target.public_base, domain)
        step("delete it", delete)
    report("\n%s: %s" % (layout.BUCKET, "ready to publish." if passed else "not ready."))
    return passed


def legacy_cli(argv, target, runner, environ, host_platform):
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="Tagged kit handoff: --bound-inputs-v1 FD --cut COMMIT --version VERSION --verified-sha256 SHA256")
    parser.add_argument("--version", help="MAJOR.MINOR.PATCH, the version the installers carry")
    parser.add_argument("--dmg", help="the stapled disk image, Angelo-<version>-macos-arm64.dmg")
    parser.add_argument("--msi", help="the signed Windows installer, Angelo-<version>-windows-x64.msi")
    parser.add_argument("--tarball", help="the signed Linux release, Angelo-<version>-linux-x64.tar.xz, with its .minisig "
                                          "and builder-path receipt beside it (sign_linux_release.py)")
    parser.add_argument("--delta", action="append", default=[],
                        help="an update delta for this version (make_update_delta.py), published with its installer")
    parser.add_argument("--add-to-version", action="store_true",
                        help="add these platforms' installers to the version this checkout builds, already "
                             "published: SHA256SUMS stays as it is; each platform gets <installer>.sha256, listing "
                             "its installer and deltas")
    parser.add_argument("--add-checksum-files", action="store_true",
                        help="give a version published before every installer had <installer>.sha256 the missing "
                             "ones, each from SHA256SUMS's line; takes only --version (and --dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="check and show the plan; no network, no credentials")
    parser.add_argument("--verify-only", action="store_true",
                        help="upload nothing; check the published files over public HTTPS against these files")
    parser.add_argument("--msi-signing", choices=("unsigned", "signed"),
                        help="what this release's MSI is (required with --msi): it must match the build's record "
                             "(<msi>.signing.json) and the MSI's own signature")
    parser.add_argument("--allow-unsigned-msi", dest="msi_signing", action="store_const", const="unsigned",
                        help="the same as --msi-signing unsigned")
    parser.add_argument("--check", action="store_true",
                        help="setup check: write, read and delete a _check/ probe and fetch it from the custom domain")
    arguments = parser.parse_args(argv)
    if arguments.check:
        if (arguments.version or arguments.dmg or arguments.msi or arguments.tarball or arguments.dry_run
                or arguments.verify_only or arguments.add_to_version or arguments.add_checksum_files):
            parser.error("--check takes no other option")
        return 0 if check(target, environ) else 1
    if not arguments.version:
        parser.error("--version is required")
    if arguments.dry_run and arguments.verify_only:
        parser.error("--dry-run and --verify-only exclude each other")
    if arguments.add_checksum_files:
        if (arguments.dmg or arguments.msi or arguments.tarball or arguments.delta or arguments.verify_only
                or arguments.add_to_version or arguments.msi_signing):
            parser.error("--add-checksum-files takes only --version and --dry-run")
        result = add_checksum_files(arguments, target, environ)
    else:
        result = publish(arguments, target, runner, environ, host_platform)
    print(json.dumps(result, indent=2))
    return 0


def main(argv=None, target=None, runner=None, environ=None, host_platform=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    environ = os.environ if environ is None else environ
    host_platform = host_platform or sys.platform
    try:
        if publisher_inputs.requested(argv):
            print(json.dumps(publish_bound(argv, target, runner, host_platform), indent=2))
            return 0
        return legacy_cli(argv, target, runner, environ, host_platform)
    except (PublishError, layout.LayoutError, release_checks.CheckError, OSError) as error:
        print("publish_installers: %s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
