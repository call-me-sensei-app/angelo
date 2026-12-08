.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Owned ordinary Windows proof
============================

The ordinary wire starts with Studio commit
``36debbca8c54a2b838ab4d831083b7846d544928`` and the receipt-guarded
``gcp_windows_validate.sh proof`` actions. Its committed markers are
``ANGELO_GCP_REQUEST_OWNER_INTERFACE=4``,
``ANGELO_GCP_ORDINARY_PROOF_INTERFACE=1`` and
``ANGELO_WINDOWS_ORDINARY_PROOF=1``. Those markers identify source
interfaces. Fresh positive evidence requires a separately negotiated
terminal schema and a qualified deployment.

Version 1 wire
--------------

``ANGELO_GCP_ORDINARY_PROOF`` selects ``release``, ``t4-desktop`` or
``t4-system`` for receipt-based ``redo``, with stages ``release``, ``gui``
or ``none``, respectively. The sender uses the full expected source SHA,
a positive owned hold and stop-when-done. T4 supplies the candidate commit
and MSI SHA-256 through ``ANGELO_GCP_ORDINARY_CANDIDATE_COMMIT`` and
``ANGELO_GCP_ORDINARY_CANDIDATE_SHA256``. Release readiness reports the
digest checked against the actual MSI.

The storage prefix is
``gs://<bucket>/ordinary-proof/v1/<boot_nonce>/<boot_id>/``. It contains
``command.ps1``, ``command.log``, ``command.exit``, ``execution.json``,
``terminal.json`` and, for release, ``freeze.json`` and
``freeze-manifest.json``. The shared manifest is
``frozen/<source_commit>/manifest.json``. The raw command exit is a
decimal integer followed by LF. Shared ``result/DONE`` is exactly
``validate exit code: 0`` followed by CRLF.

Records are compact ASCII JSON with zero trailing bytes and unique keys
in this order.

* Common fields are ``schema`` (integer 1), ``kind``, ``mode``,
  ``request`` (the full lock slug), ``boot_nonce`` (the source nonce),
  ``boot_id`` (decimal Windows UTC last-boot ticks), ``source_commit``,
  ``lease_generation``, ``candidate_commit`` and ``candidate_sha256``.
* ``ready`` has just the common fields.
* ``execution`` appends ``command``, ``log``, ``exit``, ``exit_code``
  (integer), ``timed_out`` (boolean), and ``freeze`` (a descriptor for
  a successful release command, otherwise null).
* ``freeze`` appends ``command``, ``manifest`` and ``raw_manifest``.
  The shared ``manifest`` descriptor has only ``generation`` and ``sha256``.
* ``terminal`` appends ``validate_exit`` (integer zero), ``desktop``
  (``complete`` or ``not-requested``), ``release_confirmed`` (boolean
  true), ``execution`` and ``done``.

Other descriptors have ordered string fields ``generation``, ``ticket``
and ``sha256``, with paths inferred from the record and mode. Writes
are create-only with ``angelo-proof-ticket`` at metageneration 1. An
acknowledgment is ``<boot_id>|<generation>|<ticket>|<sha256>``.

Instance metadata ``angelo-ordinary-proof`` carries
``<mode>|<candidate_commit>|<candidate_sha256>``. Release uses ``-`` for
the digest before readiness. The controller writes acknowledgments to
``angelo-ordinary-command``, ``angelo-ordinary-release`` and
``angelo-ordinary-finish``. These start at ``-``. Compute guest attributes
use namespace ``angelo-ordinary-v1`` and keys ``<boot_nonce>-ready``,
``<boot_nonce>-execution`` and ``<boot_nonce>-terminal``. Readiness carries
its JSON body. The other values are acknowledgment strings.

Revised terminal
----------------

The separate markers are ``ANGELO_GCP_ORDINARY_TERMINAL_SCHEMA=2`` and
``ANGELO_WINDOWS_ORDINARY_TERMINAL_SCHEMA=2``. Negotiation requires a
separate ``ANGELO_GCP_ORDINARY_TERMINAL_SCHEMA=2`` request and
``angelo-ordinary-terminal-schema=2`` instance metadata. The v1 paths,
readiness, execution, freeze records, context and acknowledgment strings
are retained. The terminal uses integer schema 2 and adds an ordered
``artifacts`` object after ``done``. The descriptor fields retain their
v1 order. Paths are relative to the owned bucket.

* Release uses ``release_manifest`` for
  ``result/release/angelo-release-build.json``, ``release_results`` for
  ``result/release/release-results.json``, and ``msi`` for
  ``result/release/<msi.name>`` from the pinned manifest. The MSI leaf
  must be safe and its digest must match the admitted candidate. Studio
  publishes these from the checked validation outputs. Diagnostic uploads
  skip the committed locations.
* T4 uses ``t4_inventory`` for
  ``cmd-out/t4-gpu-<request>-<source_commit first 12>/t4-artifacts.json``.
  The checked child must write the inventory into the per-boot directory
  passed as ``ANGELO_WINDOWS_ORDINARY_ARTIFACT_DIR``; SYSTEM owns the
  create-only upload at the shared inventory path. The inventory keeps
  its ``schema``, ``commit``, ``tag`` and ``files`` shape. Its digests
  bind ``gui-summary.json``, ``gui-summary.txt``, ``summary.json``,
  ``summary.txt`` and ``gpu-backend.json`` at the same prefix. The backend
  must be ``VULKAN``. A child without this evidence, including a SYSTEM
  run without the required desktop output, remains held.

The revised release freeze requires one transcript checksum, one
``freeze manifest <generation> <sha256>`` line and one matching
``PASS freeze`` line in that order. The child-reported generation is used
for the shared readback. The shared object, transcript and private raw
manifest must agree on the digest and the manifest must bind the exact
candidate. Replay also binds the admitted command, its raw log and its
raw exit.

The distinct ``finish_consumed.json`` record uses schema 2 and the
same ordered context, then ``terminal`` (descriptor) and
``authorization`` (the canonical acknowledgment string for that
terminal). The guest anchor key is ``<boot_nonce>-finish_consumed``.
After the originating SYSTEM path validates controller authorization and
durably writes its local DONE, it writes and reads back the witness,
publishes its anchor through the qualified origin transport, and requests
native shutdown. Off replay requires the original witness anchor and
independent evidence that the corresponding native shutdown took place.
A forced stop, expiry or abrupt loss stays held, including when it follows
a valid consumption witness.

Authority and recovery
----------------------

Dispatch and both guest entry points refuse fresh ordinary use until a
protected deployment establishes first-use custody. It must cover the
actual downloaded receiver, its Python and PowerShell dependencies, any
cached copies on reboot, the verified source and its runtime dependencies,
and the desktop entry before any of those bytes execute. Source snapshots
and a tree check after loading the receiver cannot establish that custody.

The guest producer accepts a separately supplied runtime authority
dependency. Its ``producer`` operation requires LocalSystem in session
zero and joins the owner, numeric instance, boot, named record, exact
anchor and bytes. It must durably attest the originating producer and
make the finish anchor recoverable after power-off. The ``controller``
operation must establish effective controller-only authority for the exact
metadata key and value. A protected native shutdown request must also be
attributed to that SYSTEM path. The host's independent verifier binds
project, zone, VM and numeric instance ID, bucket, lock, common context and
terminal revision. It checks ``producer`` record bytes, ``controller``
authority, ``finish_anchor`` recovery and ``shutdown`` attribution.
Scoped fixtures may supply those dependencies directly.

The guarded operator supplies a connected local Unix stream descriptor for
each protected invocation as ``proof --authority-fd FD ACTION [FILE]``.
The descriptor is an explicit capability from the operator's provisioned
authority peer. Provisioning must qualify the peer and restrict use of its
endpoint to the guarded operator. The sender probes that peer before
entering its guard, then binds to the receipt, lease, candidate, numeric
instance and negotiated terminal revision under the guard. The peer must
independently authorize that scope. The sender rechecks the numeric
instance against the guard before returning a pin or publishing a
metadata acknowledgment. Provisioning and producer custody are separate
requirements. Fresh dispatch stays held pending both.

The peer transport is compact canonical ASCII JSON, one frame per line.
Requests start with integer ``schema`` (1) and ``operation``. Responses
have ordered fields ``schema`` (1), ``accepted`` (boolean) and ``evidence``
(canonical base64 for returned bytes, otherwise null). Operations are
serialized on the descriptor. An interrupted exchange requires a fresh
connection. ``preflight`` checks availability. ``bind``
checks the supplied ``scope``, ``action``, ``expected`` boot fields and
``candidate_sha256`` from the VM profile. ``collect`` and ``verify``
carry ``scope``, ``kind``, the base64 ``statement``, the exact base64
``anchor`` and ``record`` when applicable, and boolean ``live``. ``verify``
also carries the exact base64 ``evidence``. The peer returns the original
attestation bytes for collection and independently verifies those same
bytes on every use. ``recover_finish_anchor`` carries ``scope``, the
ordered boot ``context`` and the terminal pin. It returns the original
anchor bytes from the qualified producer transport. The reader still
checks the recovered record's full object identity and producer authority.

Authority statements use compact canonical ASCII JSON with fields in
this order: integer ``schema`` (1), ``kind``, ``owner``, ``bucket``,
``instance_id`` (decimal string), ``terminal_schema`` (integer 2),
the eight common context fields beginning at ``mode``, then the named
commitment fields. ``owner`` preserves the ordered receipt fields
``project``, ``zone``, ``vm``, ``lock``, ``commit``, ``source_nonce``.
``instance-id`` retains the numeric instance as ASCII without LF.
Kit reuses the exact retained ``<kind>.attestation`` bytes and verifies
them against the same statement. A local cached attestation still
requires the peer's verification. Off replay requires the retained
attestations for the preceding live phases and may collect the original
producer consumption witness and native shutdown attestation after off.

* ``controller`` commits to ``keys`` in command, release, finish order.
  ``command_authority`` uses ``metadata_key`` and null ``metadata_value``
  before creating the command. ``command_authorized`` and
  ``release_authorized`` use those same fields with the exact pin.
  ``finish_authorized`` starts with ``terminal``, then those same two
  fields. Live checks require effective controller-only write authority.
* ``ready`` uses ``sha256`` of the exact v1 readiness bytes. ``execution``
  and ``terminal`` use their respective named pins. ``finish_producer``
  uses the ``finish_consumed`` pin. These attest the originating SYSTEM
  path and the exact bytes, independently of the controller checks.
* Off replay uses ``finish_consumed.attestation`` for the actual native
  shutdown and its causal link to consumption. Its commitment fields are
  ``terminal``, ``finish_consumed`` (the original anchor),
  ``finish_consumed_sha256`` (the original body digest), ``metadata_key``,
  ``metadata_value``, ``authorization_sha256`` (the finish authorization
  statement digest) and ``authority_evidence_sha256`` (the exact retained
  finish authorization attestation digest). The peer must independently
  establish the causal native shutdown of that numeric instance and
  boot. A power-state read or request to shut down alone is insufficient.

Guest attributes are accessible to processes that can reach the VM's
metadata endpoint. Tickets, generation acknowledgments, rereads and
hashes bind bytes and object identity. Compute metadata readback shows a
value but cannot prove which principal may write it or whether SYSTEM
consumed it. Neither transport supplies the required origin or shutdown
attribution on its own.

SYSTEM records the setup boot and actual desktop SID under the protected
per-nonce directory. The worker must run under that SID with an elevated
administrator token in the interactive boot. SYSTEM reads back its
execution before controller release and then checks matching session
completion, logoff, disabled autologon, cleared password and Run entry,
restored UAC, and account and profile removal. LocalSystem, local
Administrators (including that worker), and reviewed code executing
with their privileges are within the producer trust boundary.
TrustedInstaller is allowed on protected Windows ancestors. The private
paths reject unrelated owners, writers and reparse points. Qualification
must independently rule out other privileged principals or code on the
deployed runtime.

With those dependencies, the live actions are ``ready``, ``send FILE``
with the exact rendered command, ``execution``, ``release``, ``terminal``
and ``ack`` in that order. Optional live ``consumed`` captures the witness
before off. Bound ``verify`` replays it when off under the original
ownership guard, checks the candidate and exact pinned evidence, and
checks for shared ``FAILED``. On success, stdout remains the terminal
pin plus LF. The original ``finish_consumed.anchor`` and
``finish_consumed.json`` are retained byte-for-byte in ``ordinary-proof-v1/``
beside the receipt. Kit schema 4 uses those exact files with the terminal
pin and authenticated shutdown witness before restoring the lease.
The Kit must adapt the normal cut and direct chain to this order and
retain their release, primary, repeat and signing-input joins before
promotion. The installed proofs, legacy diagnostics and named R12
retain their own interfaces and qualification.

``proof archive`` is a read-only capture under the still-owned receipt.
It reports a hold (status 3), retains the available exact anchored bytes
under ``ordinary-proof-v1/`` beside the receipt and labels separately
observed shared DONE or FAILED with their observed generation. A
complete-looking archive still needs authenticated proof. Preserve missing
or ambiguous evidence and ownership for recovery. A successful empty
guest-attribute query in a phase that is polling for evidence is pending
(status 4). Refusal, mismatch or transport failure uses status 3.

A failed command upload keeps its original bytes and ticket.
``proof reconcile-send`` requires its original acknowledged generation
and never creates a replacement. Ambiguous metadata writes use the
existing ownership recovery journal. The guest keeps one-use intents and
acknowledged generations under
``%ProgramFiles%\AngeloOrdinaryProof\<nonce>\<boot_id>\``. An interrupted
publication or unexpected reboot cannot repeat the claimed child, mint a
replacement witness or establish native completion.
