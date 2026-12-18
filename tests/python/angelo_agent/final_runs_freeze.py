# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The final runs' candidate: one frozen copy of the built app and what it is (final_runs.py ``freeze``).

The copy is made once (a clone on APFS), never overwritten, and checked
against the source file by file; ``RECEIPT.json`` records its executable's
digest, a digest of the whole inventory and ``--version``. Every step checks
the executable again and a billed run the whole inventory, so a rebuild during
the campaign cannot mix conditions.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RECEIPT = "RECEIPT.json"


def digest(path, block=8 << 20):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(block), b""):
            value.update(chunk)
    return value.hexdigest()


def executable(app):
    """The app's executable: ``Angelo.app/Contents/MacOS/Angelo`` on macOS, the folder's ``angelo.exe`` on Windows."""
    app = Path(app)
    for candidate in (app / "Contents/MacOS/Angelo", app / "angelo.exe", app / "blender.exe"):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("No Angelo executable in %s" % app)


def inventory(root):
    """``[(relative path, bytes, sha256)]`` of every file (the frozen app's identity)."""
    rows = []
    for folder, _dirs, files in os.walk(root):
        for name in files:
            path = Path(folder) / name
            if not path.is_symlink():
                rows.append((str(path.relative_to(root)), path.stat().st_size, digest(path)))
    return sorted(rows)


def freeze(source, into, require_version=False):
    """Copy the candidate app once (a clone on APFS) and record what it is; never overwrite a freeze."""
    source, into = Path(source).resolve(strict=True), Path(into).resolve()
    if into.exists():
        raise FileExistsError("Never overwrite a freeze: %s" % into)
    into.mkdir(parents=True)
    target = into / source.name
    if sys.platform == "darwin":
        subprocess.run(["/bin/cp", "-cRp", str(source), str(target)], check=True)
    else:
        shutil.copytree(source, target, symlinks=True)
    rows = inventory(target)
    if rows != inventory(source):
        raise RuntimeError("The copy differs from the source (was it rebuilt during the freeze?)")
    exe = executable(target)
    version = subprocess.run([str(exe), "--factory-startup", "--version"], capture_output=True, text=True, timeout=120)
    if require_version and (version.returncode or not version.stdout.strip()):
        raise RuntimeError("The frozen candidate did not report its version")
    receipt = {"source": str(source), "app": str(target), "executable": str(exe), "executable_sha256": digest(exe),
               "inventory_sha256": hashlib.sha256(json.dumps(rows).encode()).hexdigest(), "files": len(rows),
               "version": [line.strip() for line in version.stdout.splitlines() if line.strip()][:8],
               "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    (into / RECEIPT).write_text(json.dumps(receipt, indent=2))
    return receipt


def verify_candidate(config, full=False):
    """The frozen app is unchanged: its executable's digest (each step) or its whole inventory (``full``)."""
    receipt = json.loads((Path(config["candidate"]) / RECEIPT).read_text())
    return verify_receipt(receipt, full)


def verify_receipt(receipt, full):
    if digest(receipt["executable"]) != receipt["executable_sha256"]:
        raise RuntimeError("The frozen candidate's executable changed: refusing to mix conditions")
    if full and hashlib.sha256(json.dumps(inventory(receipt["app"])).encode()).hexdigest() != receipt["inventory_sha256"]:
        raise RuntimeError("The frozen candidate's files changed: refusing to mix conditions")
    return receipt


def msi_scope(into, msi_sha256):
    into = Path(into).absolute()
    if (not re.fullmatch(r"[0-9a-f]{64}", msi_sha256) or into.name != f"candidate-msi-{msi_sha256[:12]}"
            or into.resolve() != into):
        raise ValueError(f"The MSI candidate folder does not match the full digest: {into}")
    return into


_WINDOWS = os.name == "nt"
_RENAME_RETRIES = 20
_RENAME_PAUSE = 0.05   # Seconds; growing backoff while Windows Defender / indexer releases a freshly staged file.


def _rename_dir(source, target):
    """Rename ``source`` to ``target``; on Windows retry transient WinError 5/32 while a scanner holds a staged file."""
    attempts = _RENAME_RETRIES if _WINDOWS else 1
    for attempt in range(attempts):
        try:
            os.rename(source, target)
            return
        except PermissionError as error:
            if not _WINDOWS or getattr(error, "winerror", None) not in (5, 32) or attempt == attempts - 1:
                raise
            time.sleep(_RENAME_PAUSE * (attempt + 1))


def freeze_msi(source, into, msi_sha256):
    """Publish the Windows freeze and its full installer digest through one directory rename."""
    into = msi_scope(into, msi_sha256)
    if into.exists():
        raise FileExistsError(f"Never overwrite a freeze: {into}")
    # Staged privately (tempfile's folder is owner-only, on Windows too since Python 3.13), so nothing another account
    # can change is launched while the copy is checked and its --version read; published by one rename, then given its
    # parent's access: the rename keeps the stage's owner-only list, and the bench user (another account) could not
    # start the frozen app's Python (Opus gate dry on angelo-win-ab-opus, 2026-12-01).
    with tempfile.TemporaryDirectory(prefix=".msi-freeze-", dir=into.parent) as work:
        staged = Path(work) / "candidate"
        receipt = freeze(source, staged, require_version=True)
        for field in ("app", "executable"):
            receipt[field] = str(into / Path(receipt[field]).relative_to(staged))
        receipt["msi_sha256"] = msi_sha256
        (staged / RECEIPT).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        _rename_dir(staged, into)
    inherit_access(into)


def inherit_access(folder):
    """On Windows, ``folder`` and everything in it inherit their parent's access again (icacls /reset); elsewhere
    nothing (POSIX modes are unaffected by the stage)."""
    if os.name != "nt":
        return
    icacls = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "icacls.exe")
    subprocess.run([icacls, str(folder), "/reset", "/T", "/C", "/Q"], check=True, capture_output=True, timeout=1800)


def recorded_msi(into, receipt):
    """The MSI digest a freeze records: in its receipt, or for a complete older freeze in its separate MSI.json (an old
    receipt on its own cannot establish which installer produced the app under a truncated cache key)."""
    if "msi_sha256" in receipt:
        return receipt.get("msi_sha256")
    raw = (Path(into) / "MSI.json").read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Windows PowerShell Set-Content used the system code page by default.
        text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "mbcs")
    return json.loads(text).get("msi_sha256")


def verify_msi(source, into, msi_sha256):
    """Verify the installer and the exact frozen app scope before reopening the candidate."""
    source = Path(source).resolve()
    into = msi_scope(into, msi_sha256)
    for record in (into / RECEIPT, into / "MSI.json"):
        if record.resolve() != record:
            raise ValueError(f"Candidate record was redirected: {record}")
    receipt = json.loads((into / RECEIPT).read_text(encoding="utf-8"))
    recorded = recorded_msi(into, receipt)
    if recorded != msi_sha256:
        raise ValueError(f"Frozen candidate does not confirm MSI SHA-256 {msi_sha256}")
    app = into / source.name
    exe = executable(app)
    if (Path(receipt["source"]) != source or Path(receipt["app"]) != app or Path(receipt["executable"]) != exe
            or app.resolve(strict=True) != app or exe.resolve(strict=True) != exe):
        raise ValueError(f"Frozen candidate paths are outside the expected install scope: {into}")
    if not receipt.get("version"):
        raise ValueError(f"Frozen candidate lacks version evidence: {into}")
    verify_receipt(receipt, full=True)


def inventory_record(candidate, nonce):
    """The frozen candidate as a session leaves it, against its own receipt (``inventory-record``): the release kit
    compares ``inventory_sha256`` with the anchor the SYSTEM preparation copied into facts.json
    (``candidate_source.inventory_sha256``), since the receipt beside it is in the bench user's folder too."""
    candidate = Path(candidate).absolute()
    for record in (candidate / RECEIPT, candidate / "MSI.json"):   # As verify_msi: records read where they are.
        if record.exists() and record.resolve() != record:
            raise SystemExit(f"Candidate record was redirected: {record}")
    receipt = json.loads((candidate / RECEIPT).read_text(encoding="utf-8"))
    app, exe = Path(receipt["app"]), Path(receipt["executable"])
    try:   # The candidate's own top folder, its executable inside, no parent step or link: else it proves nothing.
        inside = (candidate.resolve(strict=True) == candidate and app.resolve(strict=True) == app
                  and exe.resolve(strict=True) == exe and app.parent == candidate and app in exe.parents
                  and [entry for entry in candidate.iterdir() if entry.is_dir()] == [app])   # The one app folder.
    except OSError:
        inside = False
    now = hashlib.sha256(json.dumps(inventory(app)).encode()).hexdigest() if inside else None
    exe_now = digest(exe) if inside else None
    try:
        msi = recorded_msi(candidate, receipt)
    except (OSError, ValueError):
        msi = None
    return {"schema": 1, "nonce": nonce, "candidate": str(candidate), "msi_sha256": msi,
            "executable_sha256": exe_now, "inventory_sha256": now,
            "receipt_inventory_sha256": receipt.get("inventory_sha256"),
            "ok": inside and now == receipt.get("inventory_sha256") and exe_now == receipt.get("executable_sha256")}


if __name__ == "__main__":
    if sys.argv[1:2] == ["inventory-record"]:
        print(json.dumps(inventory_record(*sys.argv[2:4])))
        sys.exit(0)
    action, source, into, msi_sha256 = sys.argv[1:]
    if action == "freeze-msi":
        freeze_msi(source, into, msi_sha256)
    elif action == "verify-msi":
        verify_msi(source, into, msi_sha256)
    else:
        sys.exit("Expected freeze-msi or verify-msi")
