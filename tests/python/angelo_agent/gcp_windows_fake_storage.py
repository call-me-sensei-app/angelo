# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Object generations for the offline Windows launcher fixtures.

The fake holds its transaction lock only for one cloud command. The barrier is
outside that transaction, so both senders can reach their conditional writes.
"""

from contextlib import contextmanager
import base64
import fnmatch
import json
import os
from pathlib import Path
import sys
import time


@contextmanager
def transaction(root):
    import fcntl

    with (root / "objects.flock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        path = root / "objects.json"
        state = json.loads(path.read_text()) if path.exists() else {"next": 1, "objects": {}}
        yield state
        path.write_text(json.dumps(state))


def put(state, url, body, metadata=None):
    generation = str(state["next"])
    previous = state["objects"].get(url)
    if previous:
        state.setdefault("versions", {})[f"{url}#{previous['generation']}"] = previous
    state["objects"][url] = {"generation": generation, "body": body, "metadata": metadata or {}}
    state["next"] += 1
    return generation


def seed(root, url, body):
    with transaction(root) as state:
        return put(state, url, body)


def objects(root):
    with transaction(root) as state:
        return dict(state["objects"])


def wait_at_barrier(root, participant):
    barrier = root / "claim-barrier"
    (barrier / participant).touch()
    deadline = time.monotonic() + 20
    while len(list(barrier.iterdir())) < 2:
        if time.monotonic() >= deadline:
            sys.exit("operation fixture barrier timed out")
        time.sleep(0.01)


def option(args, name):
    prefix = "--" + name + "="
    return next((arg[len(prefix):] for arg in args if arg.startswith(prefix)), "")


def handle_locks(root, args):
    """Return True for lease, operation and compatibility-marker commands."""
    words = [arg for arg in args if not arg.startswith("--")]
    if words[:1] != ["storage"] or len(words) < 3:
        return False
    url, _, pinned = words[-1].partition("#")
    leaf = url.rsplit("/", 1)[-1]
    candidate = "/bench/candidate/" in url or "/mcpwin-msi/" in url
    version_list = words[1] == "ls" and "--all-versions" in args
    # In signing mode the signing fake owns every other object, its version listings and generation reads included.
    if (leaf not in {"angelo-windows-operation", "angelo-windows-lease", "angelo-windows-teardown"}
            and not leaf.startswith("LOCK-") and "/signing-fences/" not in url
            and (os.environ.get("FAKE_SIGNING") or not (candidate or version_list or pinned))):
        return False
    verb = words[1]
    if verb == "cp":
        body = base64.b64encode(Path(words[-2]).read_bytes()).decode() if candidate else sys.stdin.read()
        participant = os.environ.get("FAKE_CLAIM_BARRIER")
        gate = os.environ.get("FAKE_CLAIM_URL")
        if participant and leaf == "angelo-windows-operation" and (not gate or gate == url):
            wait_at_barrier(root, participant)
    error = ""
    result = ""
    progress = ""  # What the SDK writes to stderr once it has acted, even when the command then succeeds.
    with transaction(root) as state:
        rows = state["objects"]
        current = rows.get(url)
        if verb == "ls":
            matched = sorted(key for key in rows if fnmatch.fnmatchcase(key, url))
            if (leaf == "LOCK-*" and os.environ.get("FAKE_MARKER_LIST_FAIL")) or os.environ.get("FAKE_LOCK_LIST_FAIL") == leaf:
                error = "ERROR: (gcloud.storage.ls) HTTPError 403: denied"
            elif matched:
                if version_list:
                    matched = [key + "#" + rows[key]["generation"] for key in matched]
                result = "\n".join(matched) + "\n"
            else:
                error = "ERROR: (gcloud.storage.ls) One or more URLs matched no objects."
        elif verb == "cp":
            expected = "0" if not current else current["generation"]
            if os.environ.get("FAKE_SIGNING_412_CONFLICT") == leaf:
                put(state, url, body if "/signing-fences/" in url else "competing operation\n", {"writer": "other"})
                error = PRECONDITION_FAILED
            elif option(args, "if-generation-match") != expected:
                progress = storage_progress(verb, words, url)  # The SDK reports the copy before the server refuses it.
                error = PRECONDITION_FAILED
            else:
                put(state, url, body)
                progress = storage_progress(verb, words, url)
                if candidate:
                    (root / "uploaded-candidate").write_bytes(base64.b64decode(body))
                if os.environ.get("FAKE_UNCERTAIN_CREATE") == leaf:
                    error = "connection lost after object creation"
        elif verb == "objects":
            if current:
                result = current["generation"] + "\n"
            else:
                error = "object describe did not find a live generation"
        elif verb == "cat":
            if current and pinned == current["generation"]:
                result = current["body"]
                if candidate and os.environ.get("FAKE_REPLACE_CANDIDATE_ON_READ"):
                    put(state, url, result)
            else:
                error = "object cat could not read the pinned generation"
        elif verb == "rm":
            # Model replacement between the last read and the remove, just before
            # the storage service evaluates its write precondition.
            if os.environ.get("FAKE_REPLACE_AT_DELETE") == leaf:
                put(state, url, "replacement owner\n")
                current = rows[url]
            if os.environ.get("FAKE_PAUSE_DELETE") == leaf:
                error = "temporary delete failure"
            elif not current:
                error = no_match(verb, words[-1])
            elif (pinned or option(args, "if-generation-match")) != current["generation"]:
                progress = storage_progress(verb, words, url)  # The SDK reports the delete before the server refuses it.
                error = PRECONDITION_FAILED
            else:
                del rows[url]
                progress = storage_progress(verb, words, url)
                if os.environ.get("FAKE_LOST_DELETE") == leaf:
                    error = "reply lost after object removal"
        else:
            error = "unexpected lock command"
    sys.stderr.write(progress)
    if error:
        sys.exit(error)
    if candidate and verb == "cat":
        sys.stdout.buffer.write(base64.b64decode(result))
    else:
        sys.stdout.write(result)
    return True


# The Cloud SDK's real output shapes (gcloud storage, checked live 2026-12-01): progress goes to stderr even on
# success, and a precondition failure is `ERROR: HTTPError 412: ...` without the command prefix.
PRECONDITION_FAILED = "ERROR: HTTPError 412: At least one of the pre-conditions you specified did not hold."
RM_HEADING = "Removing objects:\n"


def no_match(verb, uri):
    heading = RM_HEADING if verb == "rm" else ""
    return f"{heading}ERROR: (gcloud.storage.{verb}) The following URLs matched no objects or files:\n{uri}"


def storage_progress(verb, words, url):
    if verb == "rm":
        return f"{RM_HEADING}  \nRemoving {words[-1]}...\n"  # As requested: a pinned delete keeps its #generation.
    source, target = (word if word.startswith("gs://") else f"file://{word}" for word in words[-2:])
    return f"Copying {source} to {target}\n  \n"


def handle_signing(root, args, metadata):
    """Model the release builder's queue and generation-pinned artifacts."""
    words = [arg for arg in args if not arg.startswith("--")]
    if words[:1] != ["storage"]:
        return False
    verb = words[1]
    remote = [word for word in words if word.startswith("gs://")]
    if len(remote) != 1:
        return False
    url, _, pinned = remote[0].partition("#")
    leaf = url.rsplit("/", 1)[-1]
    if not (any(part in url for part in ("/frozen/", "/cmd/", "/cmd-out/", "/logs/bootstrap-", "/result/", "/signing-releases/"))
            or leaf in ("confirmed-commit", "cmd-release")):
        return False
    error, result, created = "", "", ""
    release_upload = os.environ.get("FAKE_SIGNING_RELEASE_UPLOAD")
    marker_upload = release_upload if leaf == "cmd-release" else None
    permit_upload = release_upload if leaf == "permit" and "/signing-releases/" in url else None
    with transaction(root) as state:
        rows = state["objects"]
        current = rows.get(url)
        if pinned and (not current or current["generation"] != pinned):
            current = state.get("versions", {}).get(f"{url}#{pinned}")
        if verb == "ls":
            pattern = url + "*" if url.endswith("/") else url
            if pinned:
                found = [f"{url}#{pinned}"] if current else []
            elif "--all-versions" in args:
                found = sorted(key for key in state.get("versions", {}) if key.split("#")[0] == url)
                if current:
                    found.append(f"{url}#{current['generation']}")
            else:
                found = sorted(key for key in rows if fnmatch.fnmatchcase(key, pattern))
            if (marker_upload == "before-submit"
                    and (Path(os.environ["ANGELO_GCP_OWNERSHIP_RECEIPT"]).parent / "signing-release").exists()):
                error = "ERROR: (gcloud.storage.ls) HTTPError 403: denied before submission"
            elif os.environ.get("FAKE_SIGNING_HIDE_LIVE") == leaf:
                error = "ERROR: (gcloud.storage.ls) One or more URLs matched no objects."
            elif (os.environ.get("FAKE_SIGNING_PARTIAL_LIST") == leaf
                    or ("--all-versions" in args and os.environ.get("FAKE_SIGNING_PARTIAL_VERSIONS") == leaf)):
                result = "\n".join(found)
                error = "ERROR: (gcloud.storage.ls) HTTPError 403: incomplete list"
            elif found:
                result = "\n".join(found) + "\n"
            else:
                error = "ERROR: (gcloud.storage.ls) One or more URLs matched no objects."
        elif verb == "objects":
            if current:
                if option(args, "format") == "json":
                    bucket, name = url.removeprefix("gs://").split("/", 1)
                    result = json.dumps(dict(bucket=bucket, name=name, generation=current["generation"], metageneration="1",
                                             custom_fields=current["metadata"], storage_url=f"{url}#{current['generation']}"))
                else:
                    result = current["generation"] + "\n"
            else:
                error = "could not describe an absent object"
        elif verb == "cat" and (leaf in ("confirmed-commit", "cmd-release") or "/result/" in url):
            # A successor's redo saves the predecessor's terminal result before clearing result/.
            if "/result/" in url and os.environ.get("FAKE_SIGNING_DENY_PREDECESSOR") == leaf:
                error = "predecessor result read denied"
            elif current and (leaf == "confirmed-commit" or "/result/" in url or pinned == current["generation"]):
                result = current["body"]
            else:
                error = "no confirmed source"
        elif verb == "cp" and words[-1].startswith("gs://"):
            custom = dict(pair.split("=", 1) for pair in option(args, "custom-metadata").split(",") if pair)
            outcome = os.environ.get("FAKE_TRANSFER_UPLOAD") if "angelo-signing-transfer" in custom else None
            body = Path(words[-2]).read_bytes().decode("latin-1")
            if os.environ.get("FAKE_SIGNING_PAUSE_WRITE") == leaf:
                error = "temporary upload failure"
            elif os.environ.get("FAKE_SIGNING_412_LATE_CREATE") == leaf:
                # The retry lost to a competitor that disappeared before readback.
                # The original attempt can still create the object after the SDK exits.
                state.setdefault("pending_creates", {})[url] = {"body": body, "metadata": custom}
                error = PRECONDITION_FAILED
            elif marker_upload == "conflict" or os.environ.get("FAKE_SIGNING_412_CONFLICT") == leaf:
                put(state, url, body, {"writer": "other"})
                error = PRECONDITION_FAILED
            elif marker_upload == "unconfirmed":
                error = "ERROR: (gcloud.storage.cp) could not confirm upload after authentication failure"
            elif outcome == "matching-foreign":
                put(state, url, body)
                error = "connection lost after competing object appeared"
            elif outcome == "unknown":
                error = "upload completion unknown"
            elif current or option(args, "if-generation-match") != "0":
                error = PRECONDITION_FAILED
            else:
                generation = put(state, url, body, custom)
                if "/cmd/" in url:
                    command = rows[url]
                    if custom:
                        finish_transfer_command(state, url, command, metadata)
                    else:
                        del rows[url]
                        finish_signing_command(root, state, url, metadata)
                elif leaf == "permit" and permit_upload != "lost-live":
                    finish_signing_release(root, state, url.split("/signing-releases/")[0] + "/cmd-release", metadata)
                    blocked_record = os.environ.get("FAKE_SIGNING_BLOCK_CLOSE_RECORD")
                    if blocked_record in ("signing-settled", "signing-closed"):
                        (Path(os.environ["ANGELO_GCP_OWNERSHIP_RECEIPT"]).parent / blocked_record).mkdir()
                if os.environ.get("FAKE_SIGNING_412_AFTER_CREATE") == leaf:
                    error = PRECONDITION_FAILED
                elif (marker_upload == "lost-live" or permit_upload == "lost-consumed"
                      or os.environ.get("FAKE_SIGNING_LOST_WRITE") == leaf or outcome == "lost"):
                    error = "connection lost after object creation"
                elif "--print-created-message" in args:
                    created = f"Created: {url}#{generation}\n"
        elif verb == "cp":
            # FAKE_SIGNING_REPLACE_ONCE=leaf:before|after: a writer replaces the object once, before or after our copy
            # (the bucket keeps no old generations, so a replacement before the copy fails it like the real CLI);
            # leaf:always replaces it before every copy.
            once, _, when = os.environ.get("FAKE_SIGNING_REPLACE_ONCE", "").partition(":")
            marker = root / f"replaced-once-{leaf}"
            if when == "always" and marker.exists():
                marker.unlink()
            when = "before" if when == "always" else when
            if current and once == leaf and when in ("before", "after") and not marker.exists():
                marker.write_text(when)
                if when == "after":
                    Path(words[-1]).write_bytes(current["body"].encode("latin-1"))
                put(state, url, current["body"], current["metadata"])
                if when == "before":
                    error = no_match(verb, remote[0])
            elif not current or current["generation"] != pinned:
                error = no_match(verb, remote[0])
            else:
                Path(words[-1]).write_bytes(current["body"].encode("latin-1"))
                if os.environ.get("FAKE_SIGNING_REPLACE_READ") == leaf:
                    put(state, url, current["body"])
                if leaf == "confirmed-commit" and os.environ.get("FAKE_SIGNING_STALE_CONFIRMATION"):
                    (root / "status").write_text("TERMINATED")
        elif verb == "rm":
            if current and os.environ.get("FAKE_SIGNING_REPLACE_AT_DELETE") == leaf:
                put(state, url, current["body"], current["metadata"])
                current = rows[url]
            if url.endswith("/result/") and "-r" in args:
                for key in list(rows):
                    if key.startswith(url):
                        del rows[key]
            elif os.environ.get("FAKE_SIGNING_PAUSE_DELETE") == leaf:
                error = "temporary delete failure"
            elif not current:
                error = no_match(verb, remote[0])
            elif option(args, "if-generation-match") != current["generation"]:
                error = PRECONDITION_FAILED
            else:
                del rows[url]
                if os.environ.get("FAKE_SIGNING_LOST_DELETE") == leaf:
                    error = "reply lost after object removal"
        else:
            error = "unexpected signing fixture operation"
    if verb == "cp" and os.environ.get("FAKE_SIGNING_IAM_DRIFT_ON_COPY") == leaf and not error:
        (root / "signing-iam-drift").touch()
    if verb in ("cp", "rm") and "The following URLs matched no objects or files:" not in error:
        sys.stderr.write(storage_progress(verb, words, url))
    if created:
        sys.stderr.write(created)
    if verb == "cat" and "/result/" in url:
        sys.stdout.buffer.write(result.encode("latin-1"))
    elif result:
        sys.stdout.write(result)
    if error:
        sys.exit(error)
    return True


# Every module a fake gcloud (this one or gcp_windows_fake_cloud.py) imports beside itself. Fixtures install them with
# install_fake_modules, never by copying files one at a time: a hand-copied set missed a newly split module and the
# fake failed to import (test_native_gcp_vm_lock.FakeModuleSet pins this).
FAKE_MODULES = ("gcp_windows_fake_storage.py", "gcp_windows_fake_guest.py", "gcp_windows_fake_iam.py")


def install_fake_modules(destination):
    import shutil
    here = Path(__file__).resolve().parent
    for name in FAKE_MODULES:
        shutil.copy(here / name, destination)


# Last: the guest outcomes import `put` from this module (re-exported for the tests that name them here).
from gcp_windows_fake_guest import (  # noqa: E402,F401
    PRODUCER_VERDICTS, finish_builder_paths, finish_signing_command, finish_signing_release, finish_transfer_command,
    publish_transfer_result,
)
