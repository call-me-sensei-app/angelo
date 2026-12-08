# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signing transfer ownership and exact guest evidence through the workstation CLI."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from host_test_policy import environment_skip  # noqa: E402
from gcp_windows_fake_storage import (  # noqa: E402
    PRODUCER_VERDICTS, objects, publish_transfer_result, put, seed, transaction,
)

from gcp_windows_dry_run_fixture import SCRIPTS, SigningHoldFixture  # noqa: E402
from gcp_windows_fake_iam import ANALYSIS_ACTION  # noqa: E402


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "gcp_windows_validate.sh is a bash launcher run from the macOS workstation, with git, not on Windows"))
class SigningTransfer(SigningHoldFixture):
    def private_record(self, path, record):
        path.write_text(json.dumps(record))
        path.chmod(0o600)

    def signer_output(self, contents):
        attempt = self.hold.parent
        source = attempt / "msi-job" / "signed-msi" / self.msi_name
        source.parent.mkdir(parents=True)
        source.write_bytes(contents)
        signed = hashlib.sha256(contents).hexdigest()
        checksum = source.parent.parent / "signed-msi.sha256"
        checksum.write_bytes(signed.encode() + b"\r\n")
        claim = attempt / f"kms-{'9' * 32}.json"
        self.private_record(claim, {"signer": "fixture invocation"})
        self.private_record(attempt / "signed.json", {
            "claim": claim.name, "files": {str(path.relative_to(attempt)): hashlib.sha256(path.read_bytes()).hexdigest()
                                           for path in (source, checksum, claim)}})
        return source, signed

    def producer(self, label):
        script = self.hold / f"{label}_signed.ps1"
        if label == "verify":
            script.write_bytes((SCRIPTS / "windows_signing_freeze" / script.name).read_bytes())
        else:
            # The pinned kit owns these producers. Model their wire output in
            # the fake guest while exercising the actual rendered Studio wrapper.
            script.write_text('Write-Output "ARTIFACT $artifact sha256 $artifactSha"\n'
                              + PRODUCER_VERDICTS[label] + "\n")
        return script

    def transfer_call(self, operation, request, proof, source=None, **options):
        args = [str(request), str(proof)]
        if source is not None:
            args.append(str(source))
        return self.signing_call("request", "artifact", operation, *args, **options)

    def command_objects(self, req):
        name = f"cut220-{req['hold']}-{req['label']}-{req['transfer']}"
        return f"{self.bucket}/cmd/{name}.ps1", f"{self.bucket}/cmd-out/cmd-cmd-{name}.log"

    def assert_submitted_before_recovery(self, request, proof, req, failed):
        command, log = self.command_objects(req)
        self.assertIn("HTTPError 403: incomplete list", failed.stderr)
        self.assertIn(f"storage ls --all-versions {log}", self.calls.read_text())
        claim = json.loads((self.hold / f"signing-transfer-{req['transfer']}.json").read_text())
        self.assertEqual(claim["state"], "submitted")
        self.assertEqual(claim["request_sha256"], hashlib.sha256(request.read_bytes()).hexdigest())
        evidence = self.hold / claim["evidence"]
        self.assertFalse((evidence / "log.json").exists())
        self.assertFalse((evidence / "result.json").exists())
        self.assertFalse(proof.exists())

        rows = objects(self.calls.parent)
        artifact = rows[req["uri"]]
        self.assertEqual(artifact["metadata"]["angelo-signing-transfer"], req["transfer"])
        self.assertIn(f"ARTIFACT {req['uri']}#{artifact['generation']} ", rows[log]["body"])
        origin = rows[log]["metadata"]
        self.assertEqual(origin["angelo-signing-submission"], claim["token"])
        self.assertEqual(origin["angelo-signing-command-sha256"], claim["command_sha256"])
        for uri in (log + ".exit", log + ".consumed"):
            self.assertEqual(rows[uri]["metadata"], origin)
            self.assertEqual(rows[uri]["body"], "0\r\n")
        self.assertNotIn(command, rows)
        return rows

    def transfer_intent(self, number, source, signed, label="", pinned=None, **overrides):
        transfer = f"{number:032x}"
        output = {"": f"signed/{self.msi_name}", "verify": "verify/verify.json",
                  "bp": f"builder-paths/{self.msi_name}.builder-paths.json",
                  "rec": f"signed/{self.msi_name}.signing.json"}[label]
        request = self.hold / f"transfer-{transfer}.json"
        record = dict(kind="angelo-signing-transfer-1", transfer=transfer, hold=self.hold.name[5:],
                      ownership_sha256=hashlib.sha256(self.receipt.read_bytes()).hexdigest(), cut=self.commit,
                      attempt=self.env["CUT220_SIGN_ATTEMPT"], payload_attempt=self.env["CUT220_SIGN_PAYLOAD"],
                      signed_msi_sha256=signed, input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                      label=label, uri=f"{self.frozen}/{output}", signed_msi_object=pinned,
                      operation="run" if label else "put")
        self.private_record(request, record | overrides)
        return request, request.with_suffix(".proof.json"), record

    def signed_input(self, **env):
        source, signed = self.signer_output(b"\x00\xffMSI from the signing attempt\r\n")
        request, proof, record = self.transfer_intent(1, source, signed)
        self.signing_call("request", "artifact", "put", str(request), str(proof), str(source), **env)
        data = json.loads(proof.read_text())
        self.assertEqual(data["submission"], {"id": record["transfer"], "result": "created"})
        seal = self.work2 / f"{self.msi_name}.sha256.json"
        self.private_record(seal, dict(hold=record["hold"], transfer=record["transfer"], object=data["object"],
                                       sha256=signed, proof_sha256=hashlib.sha256(proof.read_bytes()).hexdigest()))
        return source, signed, data["object"]

    def test_transfer_put_requires_a_submitted_exact_create_and_retains_unknowns(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        source, digest = self.signer_output(b"same bytes from different callers")
        request, proof, rec = self.transfer_intent(6, source, digest)
        seed(self.calls.parent, rec["uri"], source.read_text())
        self.signing_call("request", "artifact", "recover", str(request), str(proof), code=4)
        with transaction(self.calls.parent) as state:
            del state["objects"][rec["uri"]]
        self.signing_call("request", "artifact", "put", str(request), str(proof), str(source), code=3)
        self.signing_call("request", "put-new", str(source), rec["uri"], code=3)
        for number, outcome in enumerate(("unknown", "matching-foreign"), 7):
            request, proof, _ = self.transfer_intent(number, source, digest)
            self.signing_call("request", "artifact", "put", str(request), str(proof), str(source),
                              code=3, FAKE_TRANSFER_UPLOAD=outcome)
            self.signing_call("request", "artifact", "recover", str(request), str(proof), code=3)
            self.assertFalse(proof.exists())
        with transaction(self.calls.parent) as state:
            del state["objects"][rec["uri"]]
        request, proof, req = self.transfer_intent(9, source, digest)
        self.transfer_call("put", request, proof, source, code=3, FAKE_TRANSFER_UPLOAD="lost",
                           FAKE_SIGNING_PARTIAL_VERSIONS=self.msi_name)
        self.assertFalse(proof.exists())
        self.transfer_call("recover", request, proof)
        result = json.loads(proof.read_text())
        generation = objects(self.calls.parent)[req["uri"]]["generation"]
        self.assertEqual(result["object"], f"{req['uri']}#{generation}")
        self.assertEqual(result["sha256"], digest)

    def test_transfer_recovery_and_qualified_fetch_use_the_original_generation(self):
        self.prepare_signing(interface3=True)
        account = "archive-builder@proj.iam.gserviceaccount.com"
        self.env.update(ANGELO_GCP_BUILDER_ACCOUNT=account, FAKE_SIGNING_ACCOUNT=account)
        self.ready_signing()
        self.assertEqual((self.hold / "signing-account").read_text(), f"{account}\n")
        source, signed, pinned = self.signed_input(FAKE_TRANSFER_UPLOAD="lost")
        put_request = self.hold / f"transfer-{1:032x}.json"
        put_proof = put_request.with_suffix(".proof.json")
        seed(self.calls.parent, pinned.split("#")[0], "new live bytes")
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        script = self.producer("verify")
        request, proof, rec = self.transfer_intent(20, script, signed, "verify", pinned)
        command = f"cut220-{rec['hold']}-verify-{rec['transfer']}"
        log = self.command_objects(rec)[1]
        failed = self.transfer_call("run", request, proof, script, code=3, FAKE_TRANSFER_UPLOAD="lost",
                                    FAKE_SIGNING_PARTIAL_VERSIONS=log.rsplit("/", 1)[-1])
        original = self.assert_submitted_before_recovery(request, proof, rec, failed)
        row = original[rec["uri"]]
        for uri in (log, log + ".exit"):
            seed(self.calls.parent, uri, original[uri]["body"])
        seed(self.calls.parent, rec["uri"], "an unrelated replacement")
        self.signing_call("request", "close")
        del self.env["ANGELO_GCP_BUILDER_ACCOUNT"]
        old_env = dict(self.env, FAKE_SIGNING_POLICY_DENIED="ANALYSIS_ACCOUNT")
        self.hold = self.hold.parent / ("hold-" + "d" * 32)
        self.hold.mkdir(mode=0o700)
        self.receipt = self.hold / "ownership.json"
        self.env.update(ANGELO_VM_LOCK_SLUG="cut220-" + "d" * 32, ANGELO_GCP_OWNERSHIP_RECEIPT=str(self.receipt),
                        ANGELO_GCP_BUILDER_ACCOUNT=account)
        self.ready_signing()
        self.assertEqual((self.hold / "signing-account").read_text(), f"{account}\n")
        self.calls.write_text("")
        self.transfer_call("recover", request, proof, code=3)
        self.transfer_call("recover", put_request, put_proof, cwd=self.hold, **old_env)
        self.transfer_call("recover", request, proof, cwd=self.hold, **old_env)
        for line in self.calls.read_text().splitlines():
            if " storage cp " in line:
                self.assertFalse(line.split()[-1].startswith("gs://"), line)
        self.assertNotIn("compute instances describe", self.calls.read_text())
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())
        self.assertNotIn(" storage rm ", self.calls.read_text())
        result = json.loads(proof.read_text())
        self.assertEqual(result["object"], f"{rec['uri']}#{row['generation']}")
        submission = result["submission"]
        self.assertEqual(submission["id"], command)
        self.assertEqual(submission["verdict"], "PASS verify")
        self.assertEqual(set(submission), {"id", "command", "command_sha256", "log", "log_sha256", "status",
                                           "status_sha256", "exit", "verdict"})
        for field, uri in (("log", log), ("status", log + ".exit")):
            self.assertEqual(submission[field], f"{uri}#{original[uri]['generation']}")
            self.assertEqual(submission[field + "_sha256"],
                             hashlib.sha256(original[uri]["body"].encode("latin-1")).hexdigest())
        incoming = self.hold / ".return.a012b345"
        incoming.touch(mode=0o600)
        self.signing_call("request", "fetch", result["object"], str(incoming))
        self.assertEqual(hashlib.sha256(incoming.read_bytes()).hexdigest(), result["sha256"])
        self.signing_call("request", "fetch", result["object"], str(incoming), code=3)
        self.assertEqual(self.status.read_text(), "RUNNING")
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), signed)
        # The new hold may use the earlier hold's signed MSI seal.
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        script = self.producer("rec")
        request, proof, _ = self.transfer_intent(21, script, signed, "rec", pinned)
        self.transfer_call("run", request, proof, script)

    def test_recovery_rechecks_iam_before_reading_and_before_publishing(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        source, digest = self.signer_output(b"artifact recovery with a changing policy")
        request, proof, req = self.transfer_intent(1, source, digest)
        self.transfer_call("put", request, proof, source, code=3, FAKE_TRANSFER_UPLOAD="lost",
                           FAKE_SIGNING_PARTIAL_VERSIONS=self.msi_name)
        self.calls.write_text("")
        self.transfer_call("recover", request, proof, code=3, FAKE_SIGNING_ETAG_ACCOUNT="Changed=")
        self.assertNotIn(req["uri"], self.calls.read_text())
        self.assertFalse(proof.exists())
        self.transfer_call("recover", request, proof, code=3, FAKE_SIGNING_IAM_DRIFT_ON_COPY=self.msi_name)
        self.assertIn(f"{req['uri']}#", self.calls.read_text())
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())
        self.assertFalse(proof.exists())
        self.assertEqual(list(self.hold.glob("signing-evidence-*/result.json")), [])
        (self.calls.parent / "signing-iam-drift").unlink()
        self.transfer_call("recover", request, proof)
        self.assertEqual(json.loads(proof.read_text())["sha256"], digest)

    def test_accountless_intent_can_only_replay_a_settled_close(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        source, digest = self.signer_output(b"historical signer output")
        request, proof, _ = self.transfer_intent(1, source, digest)
        account = self.hold / "signing-account"
        recorded_account = account.read_bytes()
        account.unlink()
        self.calls.write_text("")
        self.transfer_call("recover", request, proof, code=3)
        self.signing_call("request", "close", "--force-stop", code=3)
        self.assertEqual(self.calls.read_text(), "")
        account.write_bytes(recorded_account)
        account.chmod(0o600)
        self.signing_call("request", "close")
        account.unlink()
        closed = self.hold / "signing-closed"
        exact = closed.read_bytes()
        closed.unlink()
        self.calls.write_text("")
        self.transfer_call("recover", request, proof, code=3)
        self.signing_call("request", "close")
        self.assertEqual(closed.read_bytes(), exact)
        self.assertFalse(proof.exists())
        self.assertEqual(self.calls.read_text(), "")

    def test_signed_artifact_put_recovers_its_own_generation_after_a_412(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        source, digest = self.signer_output(b"committed signed upload")
        request, proof, req = self.transfer_intent(1, source, digest)
        self.transfer_call("put", request, proof, source, FAKE_SIGNING_412_AFTER_CREATE=self.msi_name)
        generation = objects(self.calls.parent)[req["uri"]]["generation"]
        self.assertEqual(json.loads(proof.read_text())["object"], f"{req['uri']}#{generation}")

    def test_signed_artifact_retry_412_with_no_readback_keeps_the_submission_pending(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        source, digest = self.signer_output(b"upload completing after the SDK exits")
        request, proof, req = self.transfer_intent(1, source, digest)
        self.transfer_call("put", request, proof, source, code=3, FAKE_SIGNING_412_LATE_CREATE=self.msi_name)
        self.transfer_call("recover", request, proof, code=3)
        self.assertFalse(proof.exists())
        with transaction(self.calls.parent) as state:
            pending = state["pending_creates"].pop(req["uri"])
            generation = put(state, req["uri"], **pending)
        self.transfer_call("recover", request, proof)
        self.assertEqual(json.loads(proof.read_text())["object"], f"{req['uri']}#{generation}")
        creates = [line for line in self.writes() if "--if-generation-match=0" in line and line.endswith(f" {req['uri']}")]
        self.assertEqual(len(creates), 1)

    def test_transfer_refuses_conflicting_or_incomplete_receipts(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        _, signed, pinned = self.signed_input()
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        script = self.producer("bp")
        for number, outcome in enumerate(("duplicate-pass", "nonzero", "missing-artifact", "foreign-exit",
                                          "foreign-artifact", "wrong-signed", "missing-exit"), 10):
            request, proof, rec = self.transfer_intent(number, script, signed, "bp", pinned)
            with self.subTest(outcome=outcome):
                self.signing_call("request", "artifact", "run", str(request), str(proof), str(script),
                                  code=3, FAKE_TRANSFER_RESULT=outcome, FAKE_TRANSFER_UPLOAD="lost")
                self.signing_call("request", "artifact", "recover", str(request), str(proof), code=3)
                self.assertFalse(proof.exists())
                with transaction(self.calls.parent) as state:
                    del state["objects"][rec["uri"]]

    def test_transfer_validates_receipt_request_and_input_before_dispatch(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        source, signed = self.signer_output(b"input from this attempt")
        request, proof, _ = self.transfer_intent(2, source, signed, attempt="a" * 32 + "/" + "f" * 32)
        self.signing_call("request", "artifact", "put", str(request), str(proof), str(source), code=3)
        request, proof, _ = self.transfer_intent(3, source, signed)
        wrong_source = self.hold / self.msi_name
        wrong_source.write_bytes(b"changed input")
        self.transfer_call("put", request, proof, wrong_source, code=3)
        signer_bytes = source.read_bytes()
        source.write_bytes(b"rewritten signer output")
        self.transfer_call("put", request, proof, source, code=3)
        self.transfer_call("recover", request, proof, code=3)
        source.write_bytes(signer_bytes)
        raw = self.receipt.read_bytes()
        for invalid in ({k: v for k, v in json.loads(raw).items() if k != "source_nonce"},
                        dict(json.loads(raw), source_nonce="12-34-" + "f" * 32)):
            self.receipt.write_text(json.dumps(invalid))
            self.signing_call("request", "artifact", "recover", str(request), str(proof), code=3)
        self.assertFalse(proof.exists())
        self.receipt.write_bytes(raw)
        self.transfer_call("put", request, proof, source)

    def test_all_producer_wrapper_formats_promote_only_after_exact_consumption(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        _, signed, pinned = self.signed_input()
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        for number, label in enumerate(("bp", "rec", "verify"), 30):
            with self.subTest(label=label):
                script = self.producer(label)
                request, proof, req = self.transfer_intent(number, script, signed, label, pinned)
                self.transfer_call("run", request, proof, script)
                result = json.loads(proof.read_text())
                command, log = self.command_objects(req)
                rows = objects(self.calls.parent)
                self.assertNotIn(command, rows)
                self.assertEqual(rows[log + ".consumed"]["body"], rows[log + ".exit"]["body"])
                self.assertEqual(result["submission"]["verdict"], f"PASS {label}")
                self.assertEqual(result["object"], f"{req['uri']}#{rows[req['uri']]['generation']}")
                self.transfer_call("recover", request, proof)

    def test_verdict_fields_are_validated_independently_of_an_owned_artifact(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        _, signed, pinned = self.signed_input()
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        outcomes = {
            "bp": ("generic-pass", "wrong-verdict-name", "wrong-verdict-signed", "wrong-verdict-uri",
                   "wrong-verdict-generation", "wrong-verdict-digest"),
            "rec": ("generic-pass", "wrong-verdict-name", "wrong-verdict-signed", "wrong-verdict-uri"),
            "verify": ("generic-pass", "reversed-verdict"),
        }
        number = 40
        for label, faults in outcomes.items():
            script = self.producer(label)
            for fault in faults:
                with self.subTest(label=label, fault=fault):
                    request, proof, req = self.transfer_intent(number, script, signed, label, pinned)
                    number += 1
                    self.transfer_call("run", request, proof, script, code=3, FAKE_TRANSFER_RESULT=fault)
                    self.transfer_call("recover", request, proof, code=3)
                    self.assertFalse(proof.exists())
                    with transaction(self.calls.parent) as state:
                        del state["objects"][req["uri"]]

    def test_partial_publication_and_lost_delete_reply_resume_saved_results(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        _, signed, pinned = self.signed_input()
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        nonce = json.loads(self.receipt.read_text())["source_nonce"]
        faults = ("missing-log", "missing-exit", "copy-readback-pending", "delete-pending", "lost-delete-readback-pending")
        script = self.producer("rec")
        for number, fault in enumerate(faults, 60):
            with self.subTest(fault=fault):
                request, proof, req = self.transfer_intent(number, script, signed, "rec", pinned)
                command, log = self.command_objects(req)
                self.transfer_call("run", request, proof, script, code=3,
                                   FAKE_TRANSFER_RESULT=fault, FAKE_TRANSFER_UPLOAD="lost")
                before = objects(self.calls.parent)
                self.assertNotIn(log + ".consumed", before)
                if fault != "lost-delete-readback-pending":
                    self.assertIn(command, before)
                self.transfer_call("recover", request, proof, code=3,
                                   FAKE_SIGNING_HIDE_LIVE=command.rsplit("/", 1)[-1])
                self.assertFalse(proof.exists())
                with transaction(self.calls.parent) as state:
                    publish_transfer_result(state, command, nonce)
                after = objects(self.calls.parent)
                self.assertEqual(before[req["uri"]], after[req["uri"]])
                for sidecar in (log, log + ".exit"):
                    if sidecar in before:
                        self.assertEqual(before[sidecar], after[sidecar])
                self.assertNotIn(command, after)
                if fault == "delete-pending":
                    # Even after a consumption receipt, a live command at that name blocks proof.
                    seed(self.calls.parent, command, "replacement submitted after consumption")
                    self.transfer_call("recover", request, proof, code=3)
                    with transaction(self.calls.parent) as state:
                        del state["objects"][command]
                self.transfer_call("recover", request, proof)
                with transaction(self.calls.parent) as state:
                    del state["objects"][req["uri"]]

    def test_replacement_generation_and_failed_native_exit_stay_unpromotable(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        _, signed, pinned = self.signed_input()
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        nonce = json.loads(self.receipt.read_text())["source_nonce"]
        script = self.producer("bp")
        request, proof, req = self.transfer_intent(70, script, signed, "bp", pinned)
        command, log = self.command_objects(req)
        self.transfer_call("run", request, proof, script, code=3,
                           FAKE_TRANSFER_RESULT="replace-at-delete", FAKE_TRANSFER_UPLOAD="lost")
        replacement = objects(self.calls.parent)[command]
        with transaction(self.calls.parent) as state:
            before = dict(state["objects"])
            publish_transfer_result(state, command, "a successor nonce")
            self.assertEqual(state["objects"], before)
            publish_transfer_result(state, command, nonce)
            self.assertEqual(state["objects"][command], replacement)
            self.assertNotIn(log + ".consumed", state["objects"])
        self.transfer_call("recover", request, proof, code=3)
        script = self.producer("verify")
        request, proof, req = self.transfer_intent(71, script, signed, "verify", pinned)
        command, log = self.command_objects(req)
        self.transfer_call("run", request, proof, script, code=3, FAKE_TRANSFER_RESULT="failed-producer")
        rows = objects(self.calls.parent)
        self.assertNotIn(req["uri"], rows)
        self.assertNotIn(command, rows)
        self.assertEqual(rows[log + ".exit"]["body"], "7\r\n")
        self.assertEqual(rows[log + ".consumed"]["body"], "7\r\n")
        self.assertIn("FAIL verify: primary upload failed", rows[log]["body"])
        self.transfer_call("recover", request, proof, code=3)
        self.assertFalse(proof.exists())

    def test_msi_seals_gate_live_dispatch_and_historical_recovery(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        source, signed, pinned = self.signed_input()
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={signed}")
        script = self.producer("rec")
        request, proof, req = self.transfer_intent(80, script, signed, "rec", pinned)
        upload_seal = self.work2 / f"{self.msi_name}.sha256.json"
        original_seal = upload_seal.read_bytes()
        self.private_record(upload_seal, dict(json.loads(original_seal), proof_sha256="0" * 64))
        self.transfer_call("run", request, proof, script, code=3)
        self.assertNotIn(req["uri"], objects(self.calls.parent))
        upload_seal.write_bytes(original_seal)
        _, log = self.command_objects(req)
        failed = self.transfer_call("run", request, proof, script, code=3, FAKE_TRANSFER_UPLOAD="lost",
                                    FAKE_SIGNING_PARTIAL_VERSIONS=log.rsplit("/", 1)[-1])
        rows = self.assert_submitted_before_recovery(request, proof, req, failed)
        original_upload = next(self.hold.glob(f"signing-evidence-{1:032x}.*/input"))
        for path in (source, self.receipt, original_upload):
            raw = path.read_bytes()
            path.write_bytes(raw + b" ")
            self.transfer_call("recover", request, proof, code=3)
            path.write_bytes(raw)
        self.private_record(upload_seal, dict(json.loads(original_seal), proof_sha256="0" * 64))
        self.transfer_call("recover", request, proof, code=3)
        self.assertFalse(proof.exists())
        upload_seal.write_bytes(original_seal)
        self.transfer_call("recover", request, proof)
        self.assertEqual(json.loads(proof.read_text())["object"], f"{req['uri']}#{rows[req['uri']]['generation']}")


if __name__ == "__main__":
    unittest.main()
