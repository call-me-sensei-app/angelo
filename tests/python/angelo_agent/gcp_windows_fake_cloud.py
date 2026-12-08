#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

"""Fake gcloud executable for Windows launcher and lock fixtures."""

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from gcp_windows_fake_iam import handle_signing_iam
from gcp_windows_fake_storage import handle_locks, handle_signing, option, put, seed, transaction

SIGNING_BOOT_KEYS = ("windows-startup-script-ps1", "angelo-queue-loader")

args = sys.argv[1:]
with open(os.environ["FAKE_CALLS"], "a") as log:
    print(" ".join(args), file=log)
root = Path(os.environ["FAKE_CALLS"]).parent
words = [arg for arg in args if not arg.startswith("--")]
op, format_name = words[:3], option(args, "format")

ready_url = words[-1].split("#", 1)[0].endswith("/result/PREBOOT-READY")
mcp_url, _, mcp_version = words[-1].partition("#")
mcp_log = re.fullmatch(r"gs://[^/]+/cmd-out/cmd-cmd-gui-\d{8}-\d{6}-mcp-[0-9a-f]{32}\.log(?:\.exit)?", mcp_url)
mcp_result = re.fullmatch(r"gs://[^/]+/mcpwin/[0-9a-f]{32}/.+", mcp_url)
if not (ready_url or mcp_log or mcp_result) and handle_locks(root, args):
    if (words[:2] == ["storage", "cp"] and "/bench/candidate/" in words[-1]
            and os.environ.get("FAKE_DROP_PREBOOT_ON_UPLOAD")):
        Path(os.environ["FAKE_DROP_PREBOOT_ON_UPLOAD"]).unlink()
    sys.exit(0)

signing = os.environ.get("FAKE_SIGNING")
project = option(args, "project") or (os.environ["ANGELO_GCP_PROJECT"] if signing else "")
zone = option(args, "zone") or os.environ["ANGELO_GCP_ZONE"]
name = words[3] if op[:2] == ["compute", "instances"] and len(words) > 3 else os.environ["ANGELO_GCP_NAME"]
primary = (project, zone, name) == ("proj", os.environ.get("FAKE_PRIMARY_ZONE", zone), "vm")
machine = root if primary else root / "instances" / project / zone / name
machine.mkdir(parents=True, exist_ok=True)
metadata, status, identity = machine / "metadata.json", machine / "status", machine / "instance-id"
# Keep the primary machine's marker distinct from root/DONE on case-insensitive filesystems.
done_marker = machine / "done-marker"
items = json.loads(metadata.read_text()) if metadata.exists() else {}
signing_account = os.environ.get("FAKE_SIGNING_ACCOUNT", f"{name}-build@{project}.iam.gserviceaccount.com")
if signing and handle_signing(root, args, items):
    sys.exit(0)
if signing and handle_signing_iam(root, args, project, name, signing_account):
    sys.exit(0)
step_file, steps_file = root / "step", root / "steps.json"
steps = json.loads(steps_file.read_text()) if steps_file.exists() else []
step = int(step_file.read_text()) if step_file.exists() else 0
step_power, step_results = steps[min(step, len(steps) - 1)] if steps else ("TERMINATED", "")
power = status.read_text() if status.exists() else step_power


def mcp_witness(guest, items):
    """Seal a simulated guest's records for the exact queued command; never run PowerShell here."""
    if "function Test-ProofReport" in guest:
        only = re.search(r'\[string\]\$Only = "([^"]*)"', guest)
        step = "hidden_proof_unbilled" if only and only[1] == "unbilled" else "hidden_proof"
        names = ("install", "installed_is_the_commit", "startup", "startup_breakdown", step)
        return "".join(f"PASS {name}: {{}}\r\n" for name in names).encode(), None
    matches = re.search(r'\[string\]\$Suites = "([^"]*)"', guest)
    requested = matches[1].split() if matches else []
    source = re.search(r'\[string\]\$SourceCommit = "([a-f0-9]{40}(?:[a-f0-9]{24})?)"', guest)
    if not source or source[1] != items["angelo-src-commit"]:
        sys.exit("queued command lacks the exact primary boot source pin")
    revision = source[1]
    steps = f'PASS source: "{revision}"\r\nPASS install: {{}}\r\nPASS overlay: {{}}\r\nPASS round_trip: {{}}\r\n'.encode()
    if not requested:
        return steps, None

    fault = os.environ.get("FAKE_MCP_SUITE_WITNESS", "")
    executable = b"installed binary"
    binary = dict(path=r"C:\Program Files\Angelo\Angelo.exe", sha256=hashlib.sha256(executable).hexdigest(), bytes=len(executable))
    runner_binary = dict(binary, sha256="b" * 64) if fault == "binary" else binary
    ran = requested[:-1] if fault in {"missing-suite", "skipped"} else requested
    skipped = [{"name": requested[-1], "reason": "fixture dependency missing"}] if fault == "skipped" else []
    failed = fault == "native-fail"
    summary = dict(source_revision="f" * 40 if fault == "source" else revision, binary=runner_binary,
                   includes=requested, success=not failed, interrupted=fault == "interrupted",
                   suites=[dict(name=suite, status="failed" if failed else "passed") for suite in ran], skipped=skipped)
    raw = (json.dumps(summary, indent=2).replace("\n", "\r\n") + "\r\n").encode()
    attestation = dict(exit=7 if fault in {"runner-exit", "native-fail"} else 0, source_revision=revision,
                       binary=binary, summary_sha256=hashlib.sha256(raw).hexdigest())
    steps += (b"FAIL" if failed else b"PASS") + b" native_suites: " + json.dumps(attestation).encode() + b"\r\n"
    if fault == "modified":
        raw += b"\r\n"
    return steps, None if fault == "missing-summary" else raw


def mcp_kind(url):
    leaf = url.rsplit("/", 1)[-1]
    if leaf.endswith(".log.exit"):
        return "exit"
    if "/cmd-out/" in url:
        return "log"
    return {"steps.log": "steps", "summary.json": "summary"}.get(leaf)


def replace_mcp(state, url):
    current = state["objects"][url]
    state.setdefault("mcp_previous", {})[f"{url}#{current['generation']}"] = current
    put(state, url, current["body"])  # A same-byte replacement still changes the generation.


def publish_mcp(command, guest, bucket, boot_metadata, power_file):
    """Publish once, as the guest and then the queue would. References come from the producing writes."""
    token = command.rsplit("-", 1)[-1]
    if f'$scope = "{token}"' not in guest:
        sys.exit("queued command lacks its exact result scope")
    hidden = "function Test-ProofReport" in guest
    if not hidden and "--print-created-message" not in guest:
        sys.exit("ordinary guest lacks generation-bearing uploads")
    log = f"gs://{bucket}/cmd-out/cmd-cmd-gui-{command}.log"
    queue_exit = os.environ.get("FAKE_MCP_EXIT", "0")
    with transaction(root) as state:
        def upload(url, raw):
            generation = put(state, url, base64.b64encode(raw).decode())
            if os.environ.get("FAKE_MCP_STALE_UPLOAD", "") == mcp_kind(url):
                replace_mcp(state, url)
            return f"{url}#{generation}"

        body = b""
        if queue_exit == "fetch-failed" or os.environ.get("FAKE_MCP_NOT_RUN"):
            body = b"NOT RUN: fixture could not fetch the command\r\n"
        elif not os.environ.get("FAKE_MCP_NO_RESULT"):
            run = f"gs://{bucket}/mcpwin/{token}/"
            reported = run.replace(token, os.environ.get("FAKE_MCP_WRONG_SCOPE", token))
            steps, summary = mcp_witness(guest, boot_metadata)
            lines = [f"results: {reported}", f"results-sha256: {hashlib.sha256(steps).hexdigest()}"]
            if not os.environ.get("FAKE_MCP_STEPS_MISSING"):
                payload = steps + (b"changed" if os.environ.get("FAKE_MCP_BAD_DIGEST") else b"")
                steps_ref = upload(run + "steps.log", payload)
                if not hidden and os.environ.get("FAKE_MCP_NO_UPLOAD_REF") != "steps":
                    lines.append(f"results-steps: {steps_ref}")
            if summary is not None:
                summary_ref = upload(run + "suites/angelo-native-suites-fixture/summary.json", summary)
                if os.environ.get("FAKE_MCP_NO_UPLOAD_REF") != "summary":
                    lines.append(f"results-summary: {summary_ref}")
            upload(run + "install.log", b"simulated installation\r\n")
            body = steps + ("\r\n".join(lines) + "\r\n").encode()
        if not os.environ.get("FAKE_MCP_LOG_MISSING"):
            upload(log, body)
        if queue_exit != "missing":
            raw_exit = os.environ.get("FAKE_MCP_RAW_EXIT")
            upload(log + ".exit", raw_exit.encode() if raw_exit is not None else queue_exit.encode() + b"\r\n")
    if queue_exit == "missing":
        power_file.write_text("TERMINATED")


def mcp_evidence_io():
    verb = words[1]
    kind = mcp_kind(mcp_url)
    with transaction(root) as state:
        current = state["objects"].get(mcp_url)
        if verb == "cat" and current and mcp_version == current["generation"]:
            if os.environ.get("FAKE_MCP_REPLACE_ON_READ", "") == kind:
                replace_mcp(state, mcp_url)
        previous = state.get("mcp_previous", {}).get(words[-1])
    if verb == "ls" and not mcp_version:
        if not current:
            sys.exit("ERROR: (gcloud.storage.ls) One or more URLs matched no objects.")
        print(mcp_url)
    elif verb == "objects" and not mcp_version and current and format_name == "value(generation,size)":
        print(f"{current['generation']}\t{len(base64.b64decode(current['body']))}")
    elif verb == "cat" and mcp_version and (previous or (current and current["generation"] == mcp_version)):
        raw = base64.b64decode((previous or current)["body"])
        sys.stdout.buffer.write(raw[:-1] if os.environ.get("FAKE_MCP_SHORT_READ", "") == kind else raw)
    else:
        sys.exit("fixture evidence requires an existing object and an exact generation on reads")


def instance(project, zone, name, state):
    meta = state / "metadata.json"
    current = json.loads(meta.read_text()) if meta.exists() else {}
    return dict(id=(state / "instance-id").read_text(), name=name, zone=zone,
                status=(state / "status").read_text() if (state / "status").exists() else "TERMINATED",
                selfLink=f"https://www.googleapis.com/compute/v1/projects/{project}/zones/{zone}/instances/{name}",
                metadata={"items": [dict(key=k, value=v) for k, v in current.items()]})


def listed_instances():
    found = [instance(*entry.parent.relative_to(root / "instances").parts, entry.parent)
             for entry in (root / "instances").glob("*/*/*/instance-id")]
    if (root / "instance-id").exists():
        found.append(instance("proj", os.environ.get("FAKE_PRIMARY_ZONE", zone), "vm", root))
    return found


def check_signing_boot(machine, metadata):
    with transaction(root) as state:
        queue = state["objects"].get(f"gs://{metadata['angelo-bucket']}/tools/windows_command_queue.ps1")
    if not queue or hashlib.sha256(queue["body"].encode("latin-1")).hexdigest() != metadata.get("angelo-queue-sha256"):
        sys.exit("signing boot did not pin the uploaded queue bytes")
    for key in SIGNING_BOOT_KEYS:
        captured = machine / f"staged-{key}"
        if not captured.is_file() or metadata.get(key, "").encode("utf-8") != captured.read_bytes():
            sys.exit(f"signing boot did not use the staged {key} bytes")


resource = None
if words[:2] in (["compute", "networks"], ["compute", "firewall-rules"], ["iam", "service-accounts"]):
    if op == ["compute", "networks", "subnets"]:
        resource, resource_verb, resource_args = "subnets", words[3], words[4:]
    else:
        resource, resource_verb, resource_args = words[1], words[2], words[3:]

if mcp_log or mcp_result:
    mcp_evidence_io()
elif resource:
    directory = root / "resources" / resource
    directory.mkdir(parents=True, exist_ok=True)
    if resource_verb == "list":
        print(json.dumps([json.loads(file.read_text()) for file in directory.iterdir()]))
    else:
        key = resource_args[0]
        if resource == "service-accounts" and resource_verb == "create":
            key = f"{key}@{project}.iam.gserviceaccount.com"
        resource_file = directory / key
        if resource_verb == "describe":
            sys.exit(0 if resource_file.exists() else 1)
        if resource_verb == "create":
            identifier = str(time.time_ns())
            resource_file.write_text(json.dumps(dict(name=key, id=identifier, region=option(args, "region"),
                                                     email=key, uniqueId=identifier)))
        elif resource_verb == "delete":
            if os.environ.get("FAKE_FAIL_DELETE") == resource:
                sys.exit("delete reply lost before confirmed progress")
            resource_file.unlink()
elif op == ["compute", "instances", "describe"]:
    if os.environ.get("FAKE_PROVISION") and not identity.exists():
        sys.exit("instance is absent")
    if format_name.startswith("json"):
        if os.environ.get("FAKE_READBACK_FAIL") and items.get("angelo-lock"):
            sys.exit("VM metadata is unreadable after write")
        snapshot = dict(id=identity.read_text() if identity.exists() else "1234", name=name, zone=zone, status=power,
                        selfLink=f"https://www.googleapis.com/compute/v1/projects/{project}/zones/{zone}/instances/{name}",
                        metadata={"items": [dict(key=k, value=v) for k, v in items.items()]})
        if signing:
            start = root / "signing-start"
            duration = root / "signing-duration"
            snapshot.update(id=os.environ.get("FAKE_SIGNING_INSTANCE_ID", "974210"),
                            lastStartTimestamp=start.read_text() if start.exists() else "2026-08-01T02:22:34Z",
                            serviceAccounts=[{"email": signing_account}],
                            scheduling={"maxRunDuration": {"seconds": duration.read_text() if duration.exists() else "28800"},
                                        "instanceTerminationAction": "STOP"})
        print(json.dumps(snapshot))
    elif format_name == "value(status)":
        print(power)
    elif format_name.startswith("value(metadata.items."):
        print(items.get(format_name.removeprefix("value(metadata.items.").removesuffix(")"), ""))
    elif format_name == "value(scheduling.maxRunDuration.seconds)":
        duration = root / "signing-duration"
        print(duration.read_text() if signing and duration.exists() else "28800")
    elif format_name == "value(serviceAccounts[0].email)":
        print("fixture-service-account@example.invalid")
elif op == ["compute", "instances", "list"]:
    if os.environ.get("FAKE_VM_LIST_FAIL"):
        print("[]")  # A parseable partial response cannot admit a sender.
        sys.exit("could not enumerate all zones")
    if os.environ.get("FAKE_VM_LIST_PARTIAL"):
        print("[]")  # The missing zone could hold a second reader.
        if os.environ.get("CLOUDSDK_COMPUTE_ALLOW_PARTIAL_ERROR") == "false":
            sys.exit("could not enumerate all zones")
        print("WARNING: could not enumerate all zones", file=sys.stderr)
        sys.exit(0)
    after = os.environ.get("FAKE_SHARERS_AFTER_LOCK") if items.get("angelo-lock") else None
    print(after or os.environ.get("FAKE_SHARERS") or json.dumps(listed_instances()))
elif op == ["compute", "instances", "create"]:
    if os.environ.get("FAKE_CREATE_FAIL"):
        (machine / "accepted-create").write_text(option(args, "metadata"))
        sys.exit("create reply lost before the instance appeared in list")
    identity.write_text(str(time.time_ns()))
    metadata.write_text(json.dumps(dict(entry.split("=", 1) for entry in option(args, "metadata").split(",") if entry)))
    status.write_text("TERMINATED")
elif op == ["compute", "instances", "delete"]:
    identity.unlink()
    status.unlink(missing_ok=True)
    metadata.unlink(missing_ok=True)
elif op == ["compute", "instances", "add-metadata"]:
    updates = dict(entry.split("=", 1) for entry in option(args, "metadata").split(",") if entry)
    for entry in option(args, "metadata-from-file").split(","):
        if entry:
            key, path = entry.split("=", 1)
            updates[key] = Path(path).read_text()
            if signing and key in SIGNING_BOOT_KEYS:
                (machine / f"staged-{key}").write_bytes(Path(path).read_bytes())
    items.update(updates)
    if "angelo-src-nonce" in updates:
        if os.environ.get("FAKE_CHANGE_CANDIDATE"):
            Path(os.environ["FAKE_CHANGE_CANDIDATE"]).write_bytes(b"replacement")
        change = os.environ.get("FAKE_CHANGE")
        if change == "angelo-lock":
            items[change] += "-replaced"   # Same slug and epoch, different exact lock.
        elif change:
            items[change] = "other-request"
        if os.environ.get("FAKE_RECEIPT_RACE"):
            Path(os.environ["ANGELO_GCP_OWNERSHIP_RECEIPT"]).write_text("already here")
    metadata.write_text(json.dumps(items))
    if "angelo-lock" in updates and os.environ.get("FAKE_SIGNING_MOVE_SOURCE"):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--allow-empty",
                        "-qm", "move the clean sender after acquisition"], check=True)
    if "angelo-lock" in updates and os.environ.get("FAKE_LOCK_WRITE_FAIL"):
        sys.exit("reply lost after metadata update")
    if "angelo-bench-candidate-msi" in updates and "angelo-src-nonce" not in updates and not steps:
        done_marker.touch()
        status.write_text("TERMINATED")
elif op == ["compute", "instances", "remove-metadata"]:
    keys = option(args, "keys").split(",")
    for key in keys:
        items.pop(key, None)
    metadata.write_text(json.dumps(items))
    if os.environ.get("FAKE_LOST_METADATA_REMOVE") in keys:
        sys.exit("reply lost after metadata removal")
elif op == ["compute", "instances", "set-scheduling"] and signing:
    limit = option(args, "max-run-duration")
    (root / "signing-duration").write_text(str(int(limit[:-1]) * {"h": 3600, "m": 60}[limit[-1]]))
    drop = os.environ.get("FAKE_SIGNING_DROP_ON_SCHEDULE")
    if drop:
        items.pop(drop, None)
        metadata.write_text(json.dumps(items))
elif op == ["compute", "instances", "start"]:
    if signing:
        check_signing_boot(machine, items)
    failure = os.environ.get("FAKE_START_FAIL")
    if os.environ.get("FAKE_COMPLETE_ON_START"):
        status.write_text("TERMINATED")
        done_marker.touch()
    elif failure != "off":
        status.write_text("RUNNING")
        if signing:
            start = root / "signing-start"
            boot = (datetime.fromisoformat(start.read_text().replace("Z", "+00:00")) + timedelta(seconds=1)
                    if start.exists() else datetime.fromisoformat("2026-09-18T08:04:45+00:00"))
            start.write_text(boot.isoformat().replace("+00:00", "Z"))
            if not os.environ.get("FAKE_SIGNING_STALE_CONFIRMATION"):
                seed(root, f"gs://{items['angelo-bucket']}/input/confirmed-commit", items["angelo-src-commit"])
        if not failure and items.get("angelo-bench-mode"):
            (machine / "preboot-record").write_bytes(
                f"ready-v1|{items['angelo-src-nonce']}|{items['angelo-src-commit']}\n".encode())
            (machine / "preboot-ready").touch()
    if failure:
        sys.exit(1)
elif op == ["compute", "instances", "stop"]:
    if os.environ.get("FAKE_STOP_FAIL"):
        status.write_text("TERMINATED")
        sys.exit("stop outcome unknown")
    status.write_text("TERMINATED")
elif words[:2] == ["storage", "cat"]:
    if words[-1].endswith("/live/HEARTBEAT") and os.environ.get("FAKE_RELEASE_WAIT"):
        now = int(time.time())
        print(f"at: {now} progress: {now - 3600} newest: release-build")
        status.write_text("TERMINATED")
        done_marker.touch()
    elif ready_url and (machine / "preboot-ready").exists():
        record = machine / "preboot-record"
        if words[-1].partition("#")[2] != str(record.stat().st_mtime_ns):
            sys.exit("fixture readiness read needs its exact generation")
        sys.stdout.buffer.write(record.read_bytes())
    elif words[-1].endswith("/result/DONE"):
        sys.stdout.buffer.write((root / "DONE").read_bytes() if (root / "DONE").exists() else b"validate exit code: 0\n")
    elif words[-1].endswith("/result/FAILED"):
        sys.stdout.buffer.write((root / "FAILED").read_bytes() if (root / "FAILED").exists() else b"the stage threw\n")
    elif words[-1].endswith("/result/release/release-results.json") and step >= 2 and (root / "release-results.json").exists():
        sys.stdout.buffer.write((root / "release-results.json").read_bytes())
    elif words[-1].endswith("/live/HEARTBEAT") and (root / "beat").exists():
        print("at: " + (root / "beat").read_text())
    else:
        confirmed = Path(os.environ["FAKE_CONFIRMED"])
        if not words[-1].endswith("/input/confirmed-commit") or not confirmed.is_file():
            sys.exit(1)
        print(confirmed.read_text())
elif op == ["storage", "objects", "describe"] and ready_url:
    if not (machine / "preboot-ready").exists():
        sys.exit("fixture readiness is absent")
    print((machine / "preboot-record").stat().st_mtime_ns)
elif op == ["storage", "buckets", "describe"]:
    if format_name == "json":
        print((root / "bucket.json").read_text())
    else:
        print(os.environ.get("FAKE_BUCKET_PRIVACY", "True\tenforced"))
elif op == ["storage", "buckets", "get-iam-policy"]:
    print((root / "policy.json").read_text())
elif words[:2] == ["storage", "ls"]:
    if words[-1].endswith("/result/DONE") and done_marker.exists():
        print(words[-1])
    elif words[-1].endswith("/result/"):
        if power == "RUNNING" and os.environ.get("FAKE_POLL_FAIL"):
            if os.environ.get("FAKE_STALE_DURING_POLL"):
                items["angelo-src-nonce"] += "-replacement"
                metadata.write_text(json.dumps(items))
            sys.exit("result polling denied")
        if os.environ.get("FAKE_PAUSE_RESULT"):
            (root / "polling").touch()
            until = time.monotonic() + 30
            while not (root / "continue-poll").exists():
                if time.monotonic() > until:
                    sys.exit("result polling fixture timed out")
                time.sleep(0.01)
        if steps:
            for marker in step_results.split():
                print(words[-1] + marker)
            # In a preboot delivery, later guest results depend on the MSI being named.
            if not os.environ.get("FAKE_ADVANCE_AFTER_CANDIDATE") or items.get("angelo-bench-candidate-msi"):
                step_file.write_text(str(step + 1))
        elif done_marker.exists():
            print(words[-1] + "DONE")
        elif (machine / "preboot-ready").exists():
            print(words[-1] + "PREBOOT-READY")
    elif words[-1].endswith("/live/") and os.environ.get("FAKE_RESULT_LIST_FAIL"):
        sys.exit("ERROR: (gcloud.storage.ls) HTTPError 403: denied")
elif words[:2] == ["storage", "rm"] and words[-1].endswith("/result/"):
    done_marker.unlink(missing_ok=True)
    for result in ("preboot-ready", "preboot-record"):
        (machine / result).unlink(missing_ok=True)
elif signing and words[:2] == ["storage", "cp"] and words[-1].endswith("/tools/"):
    with transaction(root) as state:
        for source in map(Path, words[2:-1]):
            put(state, words[-1] + source.name, source.read_bytes().decode("latin-1"))
elif words[:2] == ["storage", "cp"] and words[-1].endswith("/bench/mcp-runtime.tar.gz"):
    if not items.get("angelo-lock", "").startswith(os.environ["ANGELO_VM_LOCK_SLUG"] + " "):
        sys.exit("SHARED runtime uploaded without this attempt's lock")
    (root / "uploaded-runtime").write_bytes(Path(words[-2]).read_bytes())
elif words[:2] == ["storage", "cp"] and "/cmd-gui/" in words[-1]:
    command = Path(words[-1]).stem
    guest = Path(words[-2]).read_bytes()
    (machine / "queued").write_text(command)
    (machine / "queued-guest.ps1").write_bytes(guest)
    if re.fullmatch(r"\d{8}-\d{6}-mcp-[0-9a-f]{32}", command):
        publish_mcp(command, guest.decode(), words[-1].split("/")[2], items, status)
elif words[:2] == ["storage", "cp"] and words[-1].endswith("/release-signing/SHA256SUMS"):
    (root / "signing-checksums").write_bytes(Path(words[-2]).read_bytes())
elif words[:2] == ["storage", "cp"] and words[-1].endswith("/cmd-gui-release"):
    if not os.environ.get("FAKE_POLL_FAIL"):
        status.write_text("TERMINATED")
        done_marker.touch()
elif words[:2] == ["storage", "rsync"] and "/mcpwin/" in words[-2]:
    command = (machine / "queued").read_text()
    token = command.rsplit("-", 1)[-1]
    if not words[-2].endswith(f"/mcpwin/{token}"):
        sys.exit("unexpected MCP result prefix")
    prefix = words[-2] + "/"
    queue_log = f"gs://{prefix.split('/')[2]}/cmd-out/cmd-cmd-gui-{command}.log"
    excluded = re.compile(option(args, "exclude"))
    with transaction(root) as state:
        for url in state["objects"]:
            if not (url.startswith(prefix) or url in {queue_log, queue_log + ".exit"}):
                continue
            if os.environ.get("FAKE_MCP_REPLACE_DURING_RSYNC", "") == mcp_kind(url):
                replace_mcp(state, url)
            if url.startswith(prefix) and not excluded.match(url.removeprefix(prefix)):
                destination = Path(words[-1]) / url.removeprefix(prefix)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(base64.b64decode(state["objects"][url]["body"]))

if signing and (pattern := os.environ.get("FAKE_SIGNING_IAM_DRIFT_AFTER")) and re.search(pattern, " ".join(args)):
    (root / "signing-iam-drift").touch()
