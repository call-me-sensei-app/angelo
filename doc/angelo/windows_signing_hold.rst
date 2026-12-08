.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Windows signing hold interface (3)
==================================

The kit registers a private ``hold-<32 hex>`` directory with retirement before
dispatch. Keep the project, zone, VM, bucket, cut commit, request slug and
``ownership.json`` path with that registration. Use a new directory for every
start. ``redo --signing-hold`` requires ``ANGELO_GCP_EXPECTED_SOURCE=$COMMIT``
with the full lowercase commit. The sender compares it before acquisition and
checks the same commit again under the guard before source upload and start.
Set ``ANGELO_GCP_BUILDER_ACCOUNT`` on dispatch if the builder uses an account
other than its provisioned ``<VM>-build@<project>.iam.gserviceaccount.com``.
Studio validates the account against the stopped instance and records it in
``signing-account``, written once before the intent (the intent keeps its nine
fields for the kit). Later requests, including artifact recovery and close, use that
value and refuse a conflicting override.
``request close`` uses recorded authority and can run after the checkout moves.
An accountless legacy intent can replay a locally verified settlement.
Collecting live signing evidence or retiring a live intent requires its
reconciled account.

Builder bucket and IAM
----------------------

The named builder bucket must belong to the builder's project, with uniform
bucket-level access and enforced public-access prevention. Its IAM policy must
grant the dedicated builder account unconditional ``roles/storage.objectAdmin``.
The only other members allowed in that policy are the legacy project owner,
editor and viewer convenience members for the builder's project ID or number.

The Compute inventory must cover every zone of the builder's project. The
project's effective organization policy must report
``constraints/iam.disableCrossProjectServiceAccountUsage`` with
``booleanPolicy.enforced`` set to true. This prohibits cross-project attachment
of the builder service account.

Studio queries Cloud Asset at the top of the reported project hierarchy. It
uses the organization if present, the highest reported folder otherwise, or
the project if it has no ancestors. The queries expand groups and include
grants inherited from folders and the organization. The workstation obtains an
access token from ``gcloud auth print-access-token`` and sends it to ``curl``
over stdin. The REST requests charge quota to the builder project. The first
failed transport, non-200 response, malformed result or incomplete analysis
ends admission. Studio requires both the response and its reported analyses
to be fully explored.

The four queries use the following resource selectors and permission lists.

Signing bucket
   ``storage.objects.create``, ``storage.objects.delete``,
   ``storage.objects.update``, ``storage.objects.setIamPolicy``, ``storage.objects.restore``,
   ``storage.buckets.update``, ``storage.buckets.delete``,
   ``storage.buckets.setIamPolicy``, ``storage.managedFolders.create``,
   ``storage.managedFolders.setIamPolicy``, ``storage.folders.create``,
   ``storage.folders.delete``, ``storage.folders.rename``.

Dedicated builder service account
   ``iam.serviceAccounts.actAs``, ``iam.serviceAccounts.getAccessToken``,
   ``iam.serviceAccounts.signBlob``, ``iam.serviceAccounts.signJwt``,
   ``iam.serviceAccounts.implicitDelegation``,
   ``iam.serviceAccounts.getOpenIdToken``, ``iam.serviceAccounts.setIamPolicy``,
   ``iam.serviceAccountKeys.create``, ``iam.serviceAccountKeys.upload``.

Builder VM
   ``compute.instances.setMetadata``, ``compute.instances.setServiceAccount``,
   ``compute.instances.setIamPolicy``, ``compute.instances.attachDisk``,
   ``compute.instances.detachDisk``, ``compute.disks.setIamPolicy``,
   ``compute.disks.update``, ``compute.disks.use``,
   ``compute.disks.useReadOnly``, ``compute.disks.createSnapshot``,
   ``compute.snapshots.create``, ``compute.images.create``.

Builder project
   ``resourcemanager.projects.setIamPolicy``, ``resourcemanager.folders.setIamPolicy``,
   ``resourcemanager.organizations.setIamPolicy``, ``resourcemanager.projects.move``,
   ``iam.roles.create``, ``iam.roles.update``, ``compute.projects.setCommonInstanceMetadata``,
   ``orgpolicy.policy.set``.

Studio reviews the authority the four queries return on the selected resources,
including grants inherited by those resources. The permission lists also ask
for related access that Analyzer might return. See L2 for authority that exists
solely on resources outside these selectors.

Studio treats users, groups, the dedicated builder account and this project's
legacy convenience members as operators. It also accepts Google-managed
service agents with this project's number on fixed Google-owned hosts:
``service-<project number>@<host>.iam.gserviceaccount.com`` on
``compute-system``, ``dataflow-service-producer-prod`` and
``container-engine-robot``, and
``<project number>@cloudservices.gserviceaccount.com``. A
``service-<number>@gcp-sa-*`` address is not exempt: the pattern alone does
not prove a Google-managed identity. Each such agent that holds a checked
permission must be named by its exact address in
``ANGELO_GCP_SIGNING_ACCEPTED_WRITERS``, and admission names any other one
when it refuses.

Any other identity found holding a checked permission blocks admission unless
it is a reviewed service account named in
``ANGELO_GCP_SIGNING_ACCEPTED_WRITERS`` (comma-separated ``serviceAccount:``
members). At first admission Studio writes the sorted, unique
``identity|resource|role`` lines to the private ``signing-writer-exceptions``
record. The resource is the binding's attachment point. A conditional grant
appends `` (conditional)`` to its role. Studio counts each reported conditional
grant for the whole hold regardless of the condition's evaluation at admission.
A hold with no exceptions records a dash followed by one LF.

Policy Analyzer allows a small daily quota of analyses per project (20 at the
time of writing). Per hold Studio makes at most four Analyzer HTTP requests,
one per resource, all at admission. Each query uses one direct REST GET with
client retries and redirects disabled. Studio verifies the stopped VM's
dedicated account and validates the first IAM snapshot before the first query.
A new snapshot after the last successful response independently reads and
validates these inputs again.

- the project identity, the newly listed ancestor chain and each policy etag
  (organization, folders, project);
- the custom roles of the organization and the project, including deleted ones,
  with their etags;
- the bucket settings and IAM policy, effective cross-project organization
  policy, and IAM policy etags of the builder account and VM;
- an empty user-managed key inventory on the dedicated builder account. Studio
  lists all user-managed keys with ``gcloud iam service-accounts keys list
  --managed-by=user``, including disabled keys. A failed or invalid listing
  refuses the hold;
- an empty managed-folder listing. Managed folders carry separate IAM
  policies outside the bucket analysis.

Admission requires both canonical snapshots to match. The private
``signing-iam-fingerprint`` contains
``iam-v2|intent_sha256|account_sha256|snapshot_sha256|exceptions_sha256``
with one final LF. The intent, account and exception digests cover their exact
record bytes. Live evidence and positive results require this seal and the
canonical exception record. Missing, empty, truncated or changed sealed
records block those paths. Each sealed exception's identity must still be
named in ``ANGELO_GCP_SIGNING_ACCEPTED_WRITERS``.

Studio verifies the seal with live reads of the same inputs. Each source and
queue-tool upload and the Compute boot metadata publication requires the seal
before writing. The prestart checks also require it before the ownership receipt
and after scheduling, immediately before start. These checks use zero additional
Analyzer requests.

Ready, artifact recovery and fresh positive close also use the live seal.
Studio checks before collecting evidence and rechecks before recording or
publishing positive results after a wait. A mismatch requires a new hold for
future signing results. An exact incomplete retirement remains possible. A
settlement with durable guard completion replays its local records without
cloud reads.

Human operators are trusted. Group membership is not part of the fingerprint:
it is read as of the admission analysis and can change between that check and
use of the signing hold. The two matching live snapshots establish input
stability across the reads. Policy Analyzer does not report the live etags it
evaluated.

Stated custody limits
~~~~~~~~~~~~~~~~~~~~~

The hold ships with these limits (2.2.0 release rulings). Admission writes L1-L3
to the private ``signing-custody-limits`` record beside the writer exceptions,
as one ``custody-v1|L1 ...|L2 ...|L3 ...`` line. Every sealed IAM check requires
that record to equal the running Studio's exact bytes. The release kit's cut
receipt carries the same L1-L3 beside the reviewed writer exception. L4 is stated
here only; it is not part of those records.

- L1: Policy Analyzer answers carry no policy etags. The hold binds them to
  identical IAM snapshots read before and after the analysis, not to the
  versions the analyzer evaluated.
- L2: the analysis is four queries per hold (bucket, builder account, VM,
  project). Authority that exists only on another resource falls outside the
  analysis, including administration of folder or organization IAM and
  permissions that apply only to an attached disk. This includes grants
  inherited by those other resources. Studio still checks ancestor IAM etags
  in the live seal.
- L3: Google's changes to predefined roles, and token-creation grants on an
  admitted service account in another project, change no IAM input the hold
  seals.
- L4: the source bundle and the source helpers the guest runs are not verified
  by digest against startup metadata (only the bootstrap, the loader and the
  queue tool are; see below). An operator able to grant themselves write access
  to the builder bucket and revoke it again within the window between two IAM
  checks of a boot upload (seconds) could swap a source helper before the guest
  runs it. The next release binds every source input to verified startup
  metadata.

The builder account's cross-project attachment is not a limit. Admission
requires the effective ``iam.disableCrossProjectServiceAccountUsage`` policy,
and release evidence records that the constraint never changed during the
release account's lifetime. Next release: release builder buckets move to a
project without app credentials, which removes the writer exception and
narrows L2 and L3.

Artifact requests
-----------------

Use ``request artifact put REQUEST PROOF SOURCE`` to upload the signed MSI
and ``request artifact run REQUEST PROOF SCRIPT`` for the ``verify``, ``bp``
and ``rec`` producers. Keep ordinary ``request run FILE repack`` and
``request put-identical FILE URI`` for their existing inputs. Fetch an
accepted artifact by its generation-qualified URI into an approved local
destination during a ready hold.

Use absolute ``transfer-<id>.json`` and ``transfer-<id>.proof.json`` paths
in the exact producing receipt's directory. The request
binds the hold and receipt digest, cut, signing and payload attempts,
operation, label, output URI and input hash. A witness request also names
the signed MSI object generation. Studio checks the kit's ``signed.json``
snapshot against the signer output, signer SHA-256 file and invocation file.
A signed MSI tie and each witness operation also check
``work2/<msi>.sha256.json`` against the originating put request, receipt,
saved input, proof and cloud creation metadata. The put hold may differ
from the witness hold within the same signing attempt.

The workstation snapshots the request, receipt and input and acquires the
transfer ID before dispatch. A put uses a create-only upload with its own
submission metadata. The proof binds the exact request digest, output object
generation and SHA-256. The put ``submission`` contains the transfer ID and
the result ``created``. A run records the command ID, generation-qualified
command, log and exit objects with their digests, exit code zero and the
compact ``PASS <label>`` verdict. The full producer verdict stays in the
raw log.

``request artifact recover REQUEST PROOF`` uses the original receipt and
attempt, including after a newer hold starts. It may publish the local proof
or fence an unsubmitted request. The originating account and IAM seal are
required before cloud evidence collection and checked again before proof
publication. Exit 4 means the exclusive unsubmitted claim
rules out a delayed submission. Exit 3 covers conflicting or unreadable
evidence, a submitted operation with missing evidence, and a failed command.
Recovery uses storage reads and the original local records.

New payload and certificate uploads use a create-only write with a unique
creation token. Studio takes the success acknowledgement from stderr and
verifies the pinned generation, original metadata and bytes. An ambiguous upload
reply can be recovered from a unique matching generation. When an object is
already present before a create, ``put-identical`` can reuse it after verifying
its generation and bytes. An existing certificate can be handed off after
validating its exact live generation and bytes.

Signing create-only uploads retain Cloud SDK retries. A 412 can come from a
later SDK attempt while the original write is still in flight. Absent or foreign
readback leaves the operation pending. Release and binary uploads can attribute
an ambiguous reply by generation-pinned bytes and exact original creation
metadata. A failed create of signing ownership objects (operation guard, lease,
compatibility marker or retirement fence) requires control-plane reconciliation.
The artifact and guest queue protocols keep their own submission and
generation evidence.

Queue completion
----------------

Every new signing boot loads the rendered queue for its source nonce. It
checks the guest source nonce and cut and the live signing metadata before
running work. The ordinary console and desktop queues use the stock behavior.

Studio saves the staged bootstrap and loader SHA-256 digests, in that order,
as a pipe-delimited line in ``signing-boot-sha``. These two scripts and the
queue tool are the boot inputs verified by digest; the source bundle and its
helpers are covered only by the IAM checks around each upload (stated limit L4). The bootstrap includes the
hold's nonce prefix. Studio checks these digests and the rendered queue's
``signing-queue-sha`` against Compute's startup script, loader and
``angelo-queue-sha256`` readback before publishing the ownership receipt and
again before starting the VM.

The rendered console queue recognizes the current request slug's ready,
repack and witness commands. A foreign object, nested entry or ambiguous
recursive listing prevents a confirmed drain.

A witness wrapper checks the hold, source cut and script digest, supplies
``ANGELO_SIGNED_MSI_OBJECT`` and ``ANGELO_SIGNING_TRANSFER_ID``, and forwards
the producer's exit. The guest fetches the described command generation and
records an exclusive local start claim before launching it. It preserves the
native log and exit bytes, retries create-only publication, and reads both
sidecars back by generation, metadata and digest. Only then does it attempt
the exact command generation's conditional delete. The guest records the
attempt and requires an explicit native result before it can reconcile a
lost delete reply from generation absence. An unreported exit, disappearance
before any attempt or an observed replacement leaves the claim incomplete.
The guest confirms absence, publishes ``.log.consumed``
with the original exit bytes and the same metadata, and marks the claim
complete. A claim with no sealed native result never launches again.

The guest keeps polling during release until every claim is complete and
the live queue is authoritatively empty. An interrupted consumption upload can
complete after the command name has disappeared. The guest checks the drain
again before publishing positive proof. The poll deadline does not extend the
150-minute Compute stop limit.

The artifact host checks all three original sidecar generations and requires
the live command name to be clear. A missing sidecar, a live command or an
ambiguous storage response leaves the request unresolved. A failed producer
still publishes its native result and can be drained. Ready and regular
signing commands on the rendered queue also wait for the consumption sidecar.

Witness verdicts
----------------

Each producer verifies the pinned signed MSI input against the signed SHA-256
tie. It creates its primary witness under the request's output path, with
``angelo-signing-transfer`` metadata, and reports its exact created
generation and SHA-256 in ``ARTIFACT <URI>#<generation> sha256 <digest>``.
The ``bp`` and ``rec`` producers also read back the created object before
logging ``ARTIFACT``. Builder-paths report and publisher diagnostic uploads
are best effort.

Studio requires one ordered wrapper start, ``ARTIFACT``, full producer
verdict and wrapper exit, with native and wrapper exit codes both zero.
The producer verdicts have these formats::

    PASS bp: <MSI name> <signed MSI SHA-256> receipt -> <receipt URI>#<generation> sha256 <receipt SHA-256>
    PASS rec: <MSI name> <signed MSI SHA-256> signing record -> <canonical signing record URI>
    PASS verify: the signed MSI differs from the gated unsigned MSI by signatures alone

Studio reads the pinned output and checks its JSON and digest. The kit
checks the verifier's certificate pin when capturing the witness. The kit
must embed the interface 3 verifier with its pinned Python helpers.

Closing and retirement
----------------------

Run ``request close`` on every registered hold, including those without an
``ownership.json``. ``signing-intent`` is published under the guard before any
lease or VM lock is taken: the registration context, cut, nonce, instance ID
and prior boot. The dedicated account is in ``signing-account``; an intent
without one requires control-plane reconciliation.
A hold without an intent can close after proving the builder idle and free of
request authority under the guard. An intent without a receipt can close only
when its exact authority and unchanged boot are provable. Once
``signing-scope`` is published, its lease generation, lock, instance, prior boot,
cut, nonce and bucket must match the hold's authority even before the receipt
exists. If lease creation completed before either VM lock key was written,
close checks the full intent, the live lease generation, the absence of both
keys and of a compatibility marker, and the unchanged stopped instance and
boot. It retires that lease by generation under the guard. The bucket fence
prevents delayed acquisition by the same request ID at another receipt path.
A pending operation guard or unresolved start requires control-plane
reconciliation.

The sender records ``signing-drain-v1`` as
``drain-v1|cut|nonce|queue_sha256`` and stores the same digest in
``signing-queue-sha``. The signing loader requires its nonce-specific rendered
queue and readiness checks its digest. The sender saves the exact
``signing-release`` plan before submission. The first eight fields are the
closure context and seals below. Its remaining fields are::

    drain-v1|cut|nonce|instance|boot|token|deadline

The host creates ``gs://<bucket>/cmd-release`` once, then authorizes its
immutable generation with a create-only object at
``gs://<bucket>/signing-releases/<nonce>/permit``. The plan, permit and
guest proof carry exactly two creation metadata entries
``angelo-signing-release=<token>`` and
``angelo-signing-plan-sha256=<plan SHA-256>``. All three object records and
their local copies are ASCII with a single final LF. The permit is::

    drain-v1|nonce|cut|instance|boot|token|marker_generation|plan_sha256

The local ``signing-release-submitting`` and ``signing-release-authorizing``
hold the exact proposed records before their respective puts. A retry beyond
that boundary can recover the unique live generation with matching original
creation metadata and pinned bytes. Studio uses the exact readback to decide
ownership and saves the SDK diagnostic for reconciliation. A competing object
with matching bytes and different creation metadata leaves the write pending.
``signing-release-submitted`` is the plan line with ``|marker_generation``
appended. ``signing-release-authorized`` is the permit line with
``|permit_generation`` appended. A lost marker put reply can recover the
still-live original and proceed to authorization. A lost permit put reply
can recover the durable permit even after the guest has consumed the marker.
Studio checks sealed IAM before creating either object. After authorization,
the saved permit and plan deadline control the grace period even when IAM
has drifted. Fresh positive evidence still requires the seal.

After the drain, the guest checks the marker generation named by the exact
permit, reads its immutable bytes, checks the plan digest and current hold,
and conditionally deletes that live generation. A replacement survives the
conditional delete. Only an acknowledged delete permits publishing
``gs://<bucket>/signing-releases/<nonce>/drained`` at the nonce's scoped
location. Its bytes are::

    drain-v1|nonce|cut|instance|boot|token|marker_generation|plan_sha256|permit_generation|queue-empty

The guest retries the create-only proof from its saved delete receipt.
A storage job succeeds only after it completes and reports an explicit
integer exit code of zero from the launched process. A missing job state,
result or code is unresolved. The Cloud SDK writes progress to stderr even
when the delete succeeds. A lost delete reply without that
receipt leaves release incomplete. Marker absence alone never proves the
guest deleted it. The host reads the exact proof generation and validates its
original metadata and bytes against both locally pinned submissions. It also
checks marker absence, the empty live queue, the exact stopped boot, and
generation-pinned copies of ``result/DONE`` and the finalized bootstrap
transcript identifying the source nonce. Studio checks the IAM seal again
after the guest stops and before saving positive evidence. An archive alone
cannot prove release.

If the originating boot is off without a drain proof and authority is clear,
plain ``request close`` records ``off-incomplete``, including after a lost
marker-delete reply. Close may withdraw its own live release marker by the
pinned generation. If the boot remains on past its release grace
(default 15 minutes), an operator can request ``close --force-stop``, which
records ``forced-stop`` if it stops the VM. Both incomplete outcomes return 5
and prohibit promotion from that hold. If the seal changes before settlement,
an exact pending positive plan retires ``off-incomplete``. Exit 3 leaves ownership unresolved,
including any foreign marker, unreadable evidence or pending operation guard.
An exact drain with unfinished archives can be retried, or explicitly retired
incomplete through the same force option. Guest release and never-started
return 0. A successor requires a provably empty command prefix and absent
release marker. If a command survives, startup refuses to take it over. If
only the old nonce's local result journal survives, a successor can start on
an empty queue and the old journal remains with its origin. Artifact recovery
still requires that origin's complete sidecars.

Closure schema and kit handoff
------------------------------

``signing-closing`` now has 16 pipe-delimited fields. The first 15 remain
project, zone, VM, bucket, request slug, intent SHA-256, receipt SHA-256,
scope SHA-256, outcome, metadata cleanup mode, exact lock, lease generation,
compatibility-marker generation, archive index (basename and SHA-256 joined
by a colon), and the three metadata ties. Field 16 is
``drain-v1:<drained generation>:<SHA-256 of signing-drained>`` for
``guest-release``, or ``-`` for other outcomes. The host saves the exact
guest object bytes in ``signing-drained``. The corresponding
``signing-drained-generation`` line is ``<drained generation>:<SHA-256>``.

The operation guard stays pending through removal of the lease and publication
of ``signing-settled``. That record binds the SHA-256 of the entire closing
plan to the stopped instance and boot after metadata and run-limit restoration
and confirmation of lock, compatibility marker and lease absence. Before
publishing it, Studio records ``signing-close-guard`` as
``guard-v1|settled fields|guard generation|guard record``. The guard record
includes the project, zone, VM, request slug and unique operation token.

Close durably copies the pin into ``signing-guard-finished`` after the exact
conditional guard delete is acknowledged or live storage proves that generation
is gone. If the exact guard is still live, replay checks its pinned bytes and
removes it by generation. A successor's guard is left alone. An older
settlement without a guard pin requires authoritative absence of the live guard
name and records ``guard-absent-v1|settled fields``. Unreadable or conflicting
evidence leaves the close unresolved.

``signing-closed`` repeats the exact plan bytes and requires the durable guard
confirmation. Studio accepts concurrent publication of identical bytes. Local
replay checks the settlement, guard confirmation and, for guest release, the
archive and drain evidence. It can complete during a successor boot without
reading or changing its VM state. The archive index still has two lines for
DONE and the transcript.

For fresh settlement and promotion, kit R15 must parse field 16 and validate
the drain generation line, exact ``signing-drained`` bytes and hash, the plan
hash and the marker and permit generation records. It must bind the cut,
nonce, instance, boot and request seal to the registered producing hold
and keep the existing receipt, settled digest, outcome/exit and archive
checks. Fresh Phase 2 promotion should require this positive proof for the
origin of the MSI and of each witness, then carry the complete originating
closure digests in the Phase 2 proof used by VERIFIED and publication replay.
A later hold that only reopens pinned generations may still retire with
exit 5. Transfer interface 3, its requests and its producer verdicts keep
their existing formats.

Studio can replay settled 15-field never-started, forced-stop and
off-incomplete records. A 15-field positive record returns 3 on Studio
close replay because it has no exact drain proof. Studio preserves those
historical bytes. A still-live pre-drain boot requires explicit force to
stop; a provably stopped one can retire incomplete. Any live legacy marker
needs an already recorded exact generation and bytes for withdrawal. The kit
should accept historical 15-field positive records only through its versioned
reader for already released history. Fresh promotion and fresh VERIFIED
collection require the documented 16-field evidence.
