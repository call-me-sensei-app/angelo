.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Snapshot policy, storage and retention
======================================

``angelo_agent/checkpoint_policy.py`` owns validated, human-selected settings.
The private profile file is ``checkpoint-policy.json``; it contains no account
credentials. Missing settings use ``EVERY_REQUEST`` and the default retention
limits (2 GiB of snapshot storage, unlimited count and age). Malformed settings
use ``EVERY_REQUEST``, supply an actionable ``CheckpointPolicyStore.error`` and
**pause automatic removal** until the human saves the settings again, so a
damaged file can never delete history. No model tool may change these settings.

``EVERY_REQUEST`` remains the default: capture a complete scene copy on the main
thread before submitting each request. Capture failure preserves the draft and
does not start the request. ``BEFORE_FIRST_EDIT`` is an explicit human choice:
do not capture on message submission or read-only work. Capture immediately
before the first **approved** scene/file effect, including isolated native
program staging. It restores the state before that edit, not before the message.
Manual edits made between sending and the first approval are part of that
baseline. After successful capture, bind the actual UUID and
``before_first_approved_edit`` scope to the owning request's user message. Never
show a restore link or a made-up checkpoint for an unedited request.
``performance.rst`` records the measured capture time and retained bytes per
message under each policy for large synthetic documents, and the deduplicated
storage measurements.

Host integration
----------------

Private Sculpt checkpoint pairs
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The private native route retains a WindowManager capture owner from before
modified-image saving and SAVE_PRE through serialization, publication, POST and
terminal observation. Normal artist Save is unchanged. At the actual writer
barrier it captures distinct live Sculpt owners and binds their Object, Mesh,
nullable Key and canonical Scene/ViewLayer identities to actual BASE writer
tokens. A version4 point contains both ``scene.blend`` and ``sculpt.runtime``.
Ordinary captures with no runtime owners complete as version3 and do not pay a
companion write; an ordinary request capture on a fine-clock volume pays no
whole-BASE hash either (safety and coarse-clock captures do: "Content
binding").

Version4 metadata validation is structural and never authorizes scene loading.
Restore uses ``CheckpointRecovery`` to verify private working copies of both
components, then the native reader decodes the companion and resolves selected
BASE tokens before replacing any document. The UI completes a protected safety
capture, saves its recovery notice and passes the actual retained native safety
capsule to Restore. A dictionary or a successful save submission cannot replace
that capability. The existing load-handler order and initial Undo boundary are
part of the native integration contract.

An object shown by more than one graph (the same Multires object in Sculpt
Mode in two Scenes or windows) restores every graph's grids exactly: install
admits every selected graph for materialization before evaluating any of them,
because admission tags the object in each graph that contains it. Every
refusal names its check, and Restore's error carries those reasons.

A refusal before replacement leaves the document untouched. A failure after
replacement (``WM_checkpoint_restore`` reports it) reloads the protected
safety capture of the pre-Restore document through the same native path:
native code admits exactly one reload of that Restore's own safety capture
into the failed document it left, without a new safety capture of it
(``reload_failed_restore``). The outcome is recorded as not applied and
reloaded, with no workspace file changes; only if the reload fails too is it
partial recovery with the durable safety link. The ``WITH_GTESTS`` seam
``_test_fail_next_checkpoint_install`` in ``_bpy._angelo_undo`` exercises it.

A restored document is never its private BASE file's content (that file lacks
the installed Sculpt state), so the read leaves it modified: quit prompts and
auto-save writes it.

Terminal one-file import recovery
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

An attachment or Team Library scene import that cannot settle its native
Undo transaction can retain its guard on the document. If native rollback is
available, Asset Recovery still uses the import's retained Before. For a
terminal receipt, the activity row offers scene recovery for the exact native
transaction and the chat and request checkpoint bound before the import began.
If rollback fails after dispatch, the native guard keeps protecting the Main
left by the decoder and still admits that checkpoint. Retention protects the
bound checkpoint during deferred delivery and native recovery. The checkpoint
is prepared again using
the sealed version 3 BASE or the sealed version 4 BASE and Sculpt companion.
Native preparation reads retained descriptors and verifies the decoded files.

Confirmation fixes the transaction and scene-only mode for execution. A dismissed
or stale confirmation expires with its owner, and the settled activity row
keeps the original receipt and loses its recovery action. The guard stays in
force until the checkpoint's protection owns replacement. A refusal before
replacement keeps the original import owner and receipt. Replacement retires
the owner's private resources and preserves the original publication outcome.
The UI uses the native replacement result to distinguish refusal from partial
recovery. Successful recovery establishes the scene's initial Undo boundary.
It keeps chat history, workspace files and their history markers. Its
confirmation explains that the uncertain scene has no Undo restore snapshot.

Content binding
~~~~~~~~~~~~~~~

Native's stamps are the only bridge between the bytes Blender writes and the
bytes Python hashes, and a stamp misses a same-size rewrite that keeps the
modification time: on APFS one that puts the time back (``futimens``), on NTFS
one inside the 15.6 ms tick. Native therefore binds a capture to its own write,
and Python's hash is compared with it inside native before anything is
published:

* **What native records.** The XXH3-128 (``BLI_hash_xxh3.hh``) of exactly the
  bytes it wrote, updated as each write is accepted, with no extra pass, copy
  or seek: the BASE writer's descriptor sink appends every buffer the
  descriptor accepted in full (``CheckpointWriteContext::content``), and the
  RUNTIME companion's sink every byte count a write accepted
  (``WM_checkpoint_write_all``). The binding never leaves native code:
  ``capture_facts`` is unchanged and no call returns it.
* **When.** Decided once, before the BASE writer runs: the owner's
  ``_native_binding()`` answers yes for a safety capture, and for an ordinary one
  whose fresh, empty BASE carries a timestamp two captures could share
  (``coarse_timestamps`` with its volume); native also binds whenever an Object
  is in Sculpt mode with a Sculpt session, the one state from which a capture
  can select Sculpt owners. RUNTIME is always bound. An ordinary request
  capture on a fine-clock volume binds nothing and costs nothing more.
* **The comparison.** ``publish`` feeds every 8 MiB chunk of its single
  BLAKE2b read to native hashers (``capture_hasher(capsule, owner, role)``:
  objects Python cannot construct, fixed to one capture and role, whose only
  method is ``update``) and calls ``capture_bind`` before the facts re-read and
  before any name is published: Sculpt pairs, every safety capture, and
  coarse-clock ordinary captures (whose hash moved from ``finish`` into
  ``publish``, before POST). Native checks each hasher's capture, role and exact
  byte count, finalises it once and compares; a capture is bound once.
* **Refusals, all fail closed.** A difference, a missing hasher or binding, or
  an older native without these calls refuses the capture ("The retained
  native checkpoint output changed"): the attempt fails, ``capture_abort``
  dispatches SAVE_POST_FAIL, and nothing is READY. Native refuses POST for a
  pair or a capture whose owner asked for binding until it is bound, Restore
  refuses an unbound safety capture, a capture whose Sculpt owners have no BASE
  binding is refused before their snapshot, and so is a safety capture whose
  owner did not ask for binding or an owner without ``_native_binding``. An
  ordinary BASE predicted fine whose stamp then reads as coarse (about one in a
  million on a fine-clock volume) is refused, and the next request captures
  again.
  The owner keeps its own flag too, set only when ``capture_bind`` returned:
  ``publish`` refuses a capture that needed binding without it, before any name
  or record is published, and ``finish`` records such a pair ``INVALID`` (never
  ``VALIDATED`` or ``INTERRUPTED_VALID``, which Restore accepts) whatever POST
  said, so a Python regression that skips the bind leaves nothing restorable
  even though native's POST refusal is all it would otherwise meet. Restore's
  own refusal of an unbound safety capture is a second layer no test reaches by
  design: Restore needs that capture's successful POST, which already required
  the bind.
* **No format change.** A pair is sealed as before; a bound ordinary capture
  gets the existing version 3 content seal over the digest ``publish``
  compared, where it had an identity seal before. Released 1.0.9 and 1.0.10
  verify content seals (``copy_sealed``'s content branch, ingestion), so a
  downgrade reads what this build writes ("Downgrade" below).

XXH3 is not cryptographic, which is within the seal's threat model: it catches
accidental and foreign rewrites, not a same-user attacker who can re-seal.
The binding proves the published bytes are the ones written, not that they
are durable (``publish`` still synchronizes them). Between the bind and a
Restore, the safety files are checked by their stamps
(``safety_content_valid``); a rewrite that keeps them there is seen only if
the Restore fails after replacing the document, when the reload re-hashes the
safety files against their record and refuses: the safety capture is lost,
but wrong bytes are never loaded.

The one residual in 1.0.10: an ordinary request capture on a fine-clock volume
stays bound by its stamps alone. Its BASE is identity-sealed (size,
modification time in microseconds, inode) and never read back on a request,
so a foreign same-size rewrite that puts the modification time back, between
native's last write and the publication, is sealed. Binding it would need a
new record or seal field, which the downgrade contract forbids: released
builds refuse an unknown record field (see "Downgrade"), or a BLAKE2b pass on
the request path. The snapshot worker's ingestion has the same reach: it
verifies an identity seal by the stat of the bytes it read and re-seals those
bytes as content (``snapshot_ingest._adopt``), so such a rewrite ingestion
cannot see becomes content-sealed. 1.1 closes both, chosen by measurement:
either a binding kept beside the record (as the ``checkpoint-scenes`` maps are)
and verified by ingestion and ``copy_sealed`` on bytes they already read, or a
BLAKE2b computed at write time on a worker thread that emits the standard
content seal; either hasher runs off the main thread with the GIL released.

Tests: ``BLI_hash_xxh3_test``, ``writefile_checkpoint_binding_test`` and
``wm_checkpoint_write_test`` (GTests: the binding equals the final file's XXH3,
a same-size rewrite with the times put back keeps the stamp but not the
binding, short, interrupted and zero writes hash exactly the accepted bytes);
``test_native_checkpoint_content_binding`` and
``test_native_checkpoint_publication_boundary`` (host, a stand-in native:
refusals with real files and on a coarse change clock, the chunks fed,
fail-closed older builds); ``test_blender_checkpoint_content_binding`` (built
app: the rewrite refused for an Object-mode safety capture, a Sculpt pair and
Restore to version 3 and version 4 targets, POST and hasher admission, no API
returning the binding).

The document after a Restore
----------------------------

Blender opens a document only from a file, so Restore, Undo restore and a safety
reload open a private working copy of the snapshot
(``<state>/checkpoints/<session>/recoveries/recovered-<uuid>.blend``); writing the
snapshot over the person's file instead would replace it before they decided
anything. The working copy is never the document a person sees or saves: once it
has opened, ``restored_document.adopt`` asks the native
``WM_angelo_adopt_restored_document`` (``wm_files.cc``) to make it **the document
that was open at the Restore**: ``restored_document.begin`` has the native side
remember that document's path just before the load (``WM_angelo_restore_begin``),
and ``adopt`` takes no path, so nothing a snapshot recorded can reach it (after a
Save As the snapshot's path is the old file). The document may have any name
(``stool.blend1``, a file with no extension); it must be absolute, not a working
copy, and a regular file unless it was removed while open. Then:

* the title bar, Save, the quit prompt ("Save changes to stool.blend?") and every
  chat name that file; ``bpy.data.filepath`` is the person's document path
  everywhere, and a chat bound to that file stays bound to it;
* the document is marked modified (the restored scene is not that file's
  content), so the quit prompt asks;
* each path the document held relative before Restore (``//textures/brick.png``,
  packed images and linked libraries included) gets its relative spelling back,
  resolved against the document's own folder: a snapshot holds every external
  path absolute, and saving over the file keeps its path style. A path the
  document did not hold before Restore (an image deleted since that snapshot)
  stays absolute. Save also keeps the file's compression, read from its header;
* an Untitled document stays Untitled, and Save asks for a path as for any new
  file. File ▸ Revert reopens the saved file, discarding the restored scene; the
  snapshot stays available in the chat.

**The question.** Until the person confirms, nothing writes the restored
document's file:

* Save (⌘S, File ▸ Save) asks once: "Save the restored scene over
  "<path>"? The snapshot from before the restore stays available." The path is
  whole, or ``…/<folder>/<name>`` when it is long, so two ``stool.blend`` files
  are never confused. Its Save is the confirmation; Cancel writes nothing.
* Choosing Save in the quit prompt (a dialog naming the file) is the decision
  too. The update card's Save and Restart asks the same question
  (``update_restart``) and restarts only once the document was saved to its own
  path with its question closed and nothing left unsaved, read after the save (a
  snapshot capture or a Save Copy elsewhere runs ``save_post`` too and never
  counts). On a recovery copy the card says why it cannot save
  ("This scene is a recovery copy, not your file: save it with File > Save As").
* Any other write of that file while the question is open (a script's or
  add-on's ``wm.save_mainfile``, Save As or Save Copy onto it, an approved agent
  script, ``bpy.data.libraries.write``) is refused before writing, with "Save the
  restored scene from File > Save first". Every path-based ``.blend`` write passes
  one admission (``BLO_write_admit_set`` in ``BLO_write_file``), and "that file"
  is decided as the file system decides it (``wm_angelo_file_identity.cc``), not
  by the path's spelling: an existing file by its volume and file number (POSIX
  ``st_dev``/``st_ino``; on Windows the 128-bit file ID first, since ReFS and Dev
  Drive do not keep the 64-bit index unique, then the 64-bit index; a zero
  serial number or file number, as some SMB and NAS servers report, is unknown,
  never a match), so a symlinked folder, a hard link, another case or Unicode
  form on a case- or normalization-insensitive volume, ``/tmp`` and
  ``/private/tmp``, a Windows short name or a mapped drive and its UNC path are
  the same file. A file that does not exist yet (or whose identity is unknown)
  is matched by its folder's identity and a file-system name comparison:
  canonical equivalence and case folding on macOS (APFS, HFS+), ordinal
  case-insensitivity on Windows (NTFS, ReFS), the bytes elsewhere. So a file
  deleted while the question is open is recreated at the person's path only after
  the question, whatever case or Unicode form names it. The Windows code compiles
  on every host in ``test_native_windows_file_identity.py`` (stand-in Win32
  declarations, ``-fsyntax-only``). Only the popup's own operator carries the confirmation
  (``op->customdata``), and only for its own write; a script cannot. Save As to
  another file, a Save Copy elsewhere and Save Incremental (``stool1.blend``) are
  ordinary saves. **By design**, Save As to another file ends the question (the
  person chose where the document lives), so a later Save As back over the old
  file is an ordinary, deliberate save.
* A confirmed save, or any save that makes another file the document, ends the
  question. Only a successful read that replaces the document's data ends it
  otherwise: a failed open, Load Factory Preferences, Revert to Saved Preferences
  and a settings import (``settings_import_apply``) leave it, and a Restore that
  is refused before replacement leaves it too.
* Auto-save and ``quit.blend`` carry the document's path (Blender's recovery
  write); the open question is kept beside them in ``<file>.angelo-restored``, so
  Recover Auto Save and Recover Last Session ask again on the first save over the
  file. The note names the file it accompanies (its identity, size and
  modification time); a note that does not match the file being recovered (left
  by another session, or the file replaced since) is ignored and removed.

**A recovery copy.** Only a ``recovered-*.blend`` inside a ``recoveries`` folder
under the state folder's ``checkpoints`` is a working copy
(``WM_angelo_recovery_copy``; the add-on names the state folder with
``set_state_root``): a person's own ``recoveries/recovered-x.blend`` elsewhere is
their file. The native step refuses when the open document is not a working copy
or the remembered document is not a project file. When it refuses, the person is
never left editing the private copy unknowingly: it is marked modified, the title
says "Recovered scene (not your file)", the restore notice says "Your scene is open
as a recovery copy" (``recovery_copy_open``, also after a safety reload), Save and
the quit prompt's Save ask where to save it as Save As does, and no save ever
writes into the private copy. Recent files never list a working copy.

Add-on handlers behave as with File > Save and File > Open: one that raises
during a capture (``save_pre``, ``save_post``) or during Restore, the safety
reload or Undo restore (``load_pre``, ``load_post``) is printed and, for Restore,
reported as an operator warning; it never fails the capture or the Restore. The
native callback observer still validates every effect a handler had on the data.
Its before and after witnesses compare exactly: arrays of plain values byte for
byte, records with padding (a Multires modifier's profile) member by member,
because a padding byte holds whatever memory it was built in and two witnesses of
unchanged data would otherwise differ (``values_equal`` refuses a padded type at
compile time).

Recovery is never less available than File > Open and never claims exactness it
does not have. A load handler that edits a selected Sculpt object (its owners,
mode or coarse mesh, or the attribute layout of a Dyntopo mesh, which a Dyntopo
install would otherwise drop at the next flush) is refused by name, and the exact
pre-Restore state reloads. A failed reload is retried once (transient faults),
then retried with add-on load handlers suspended. A handler is Blender's or
Angelo's own, and keeps running, only when the file of its code object lies in
Blender's scripts folder or Angelo's package folder; its ``__module__``, which any
add-on can set, never decides. An add-on that edits on every load thus leaves
Restore not applied with nothing lost. The check sees the change, not its author,
so ``load_handlers_suspended`` lists every suspended add-on (a module name only
when that module's file is the handler's code file, otherwise the code file's
name) and the notice says one of them changes the file when it loads, to disable
that one and Restore again, and that their setup for a newly opened file (for
example message-bus subscriptions) was skipped for this document and runs again
at the next file open. It is not rerun after the reload, which would edit the
document the reload just made exact. Undo restore follows the same rule, so it never
loses the pre-Restore work. Only when every reload fails is the outcome
partial, and the notice then says the scene lacks recorded Sculpt work: a BASE
file never holds the Sculpt runtime and is never presented as the recorded
state.

Jobs: joining a job thread with the GIL held would never return when the job
needs the GIL to end (an icon preview freeing its depsgraph), so every job kill
releases the GIL around the join (``wm_jobs_kill_job``). This covers Restore,
the safety reload, ``open_mainfile`` and ``asset_generate_preview`` called from
Python.
Restore also stops window-manager jobs (``quiesce_jobs``) right before its
safety capture, so no preview written into Main afterwards makes the document
differ from that capture. ``test_blender_checkpoint_preview_jobs`` (GUI) and its
background variant repeat both.

Every READY record this build publishes, version 3 and version 4, carries
``component_seal``: ``<key id>`` then ``.`` or ``:`` then an HMAC-SHA256 over the
capture identity, version, storage, capture boundary, scene size and a binding
of the BASE, plus the companion declaration of a version 4 pair
(``checkpoint_seal.py``). Two bindings keep the request path free of any read:

* identity (``:``): an ordinary version 3 request capture is sealed at publication, in
  the same atomic record write, over its BASE's size, modification time in
  microseconds (the precision time-preserving tools keep) and inode (the NTFS
  file index on Windows). Nothing is pending, so a crash or quit never leaves a
  capture unsealed. Restore checks the stable stat of the very file it copied.
  Where the BASE's timestamp has no sub-millisecond part (HFS+, FAT, exFAT, SMB:
  two captures can share one) publication binds content instead, compared with
  native's own write ("Content binding"); only there does a request pay for a
  hash. A profile copied to another volume keeps no
  inodes, so its full copies that deduplication has not yet bound by content are
  refused; the snapshot service binds every full copy at start-up, but a
  session without it (a headless script) keeps identity seals.
* content (``.``): the BLAKE2b-256 of the BASE. A version 4 pair binds the
  digests its publication already computed, and so does every safety capture
  (version 3 when nothing is in Sculpt mode), after native compared them with
  what it wrote. The snapshot worker's
  deduplication, which reads every full copy off the request path anyway,
  verifies the identity seal over the bytes it stores and re-seals the stored
  record with their digest; a full copy whose seal does not verify is kept as a
  full copy.

Measured with the product's snapshot benchmark (repeat-capture net
instructions, one binary, unsealed capture as the control), the identity
seal costs nothing measurable: 42.0M against 42.1M at 16 MB, 42.9M against
43.0M at 48 MB, 47.4M against 47.3M at 193 MB. Hashing the BASE on the request
path instead cost 259M, 675M and 2,546M (BLAKE2b) or, streamed through the
writer, 3.4M, 29.7M and 116M more (XXH3-128). The declared sizes and hashes
alone are plain metadata, and BASE writer tokens are stable across captures of
one session, so without the seal a ``scene.blend`` or companion of another
capture, or a record rewritten to another version or storage, would otherwise
pass.

Threat model: the seal binds components to their own capture and rejects
cross-profile replays and accidental mixes of checkpoint folders: another
capture's ``scene.blend``, or one rewritten in place, has another modification
time or digest. It does not defend against a same-user attacker with write
access to the profile, who can read the key, re-seal a forged record or reset a
file's modification time; the key therefore stays in the profile.

The key is 32 random bytes in the profile's private ``checkpoint-seal`` folder
(0600, a file-journal target never). Only sealing creates it, atomically (a
temporary file, fsync, then a no-overwrite link); verification never does. A
key file that is not exactly 32 bytes is moved aside (``damaged-<id>.key``) and a
new key starts for new captures, with a chat notice; a damaged key never blocks
a capture or a request. A seal names its key by an identifier derived from it,
so Restore says either that the seal key is missing or damaged and earlier
checkpoints can't be verified, or that a record is not bound to its own capture
(a mismatch). The process keeps every key it used, so a Restore and its Undo
restore stay verifiable for the rest of the session even if the key file is
lost meanwhile. A request seals with the key its process loaded after one
``stat`` of the key file, compared with the file's device, inode, size and
modification time when the process last read or wrote it (no extra system call);
the snapshot worker re-reads the file on every seal. A missing file is written
again from that key, without overwriting, and the snapshot worker does the same
for a missing or damaged one, so a Sculpt-only session that loses the file keeps
every checkpoint verifiable after a restart. A file that now holds another valid
key (a second Angelo on the profile, a profile synced from another computer) is
never overwritten: its key seals new captures, the process keeps its own in
memory and beside it on disk (``retired-<id>.key``, no overwrite), and a chat
notice says so; every record of both keys stays verifiable after a restart. A
process that quits before its next seal after such a replacement keeps no copy,
and its records are then reported as unverifiable; an in-place rewrite within
one timestamp tick of a coarse file system is seen at the worker's next seal.
Only a process without the key starts a
new one, with a chat notice whenever sealed
checkpoints exist whose key is gone (the snapshot worker's pump posts it). A
seal from a key this profile never had (not in ``keys.json``, the list of its
keys, nor on another of its records) is reported as sealed by another profile.
``cutoff.json`` records the capture boundary at which sealing began: an
unsealed version 1/2 record, or an unsealed version 3 record from before it, is
a legacy capture and is admitted as one; every later READY record, and every
version 4 record, must be sealed (no unsealed version 4 record is valid). A missing
or damaged cutoff file is derived from the earliest sealed record on disk (so
deleting it neither strands legacy captures nor admits later unsealed ones) and
rewritten at the next seal outside a request; a profile with no sealed record
has no cutoff. ``CheckpointRecovery.prepare`` and ``recovery_copy`` refuse
before any byte is restored; ``availability`` reports a missing required seal or
an unavailable key without reading the BASE.

Limitation: ordinary Multires Sculpt Redo is not guaranteed bit-for-bit lossless
through dependency evaluation and displacement writeback. This is separate from
the exact checkpoint capture, Restore and Undo Restore guarantee. Recovery
acceptance compares continued brush/Undo/Redo byte-for-byte against an ordinary
reference from the same scene, retaining exact Undo and both owners' data. The
ordinary stroke-versus-Redo difference is recorded explicitly; no geometric
tolerance or false lossless-completion claim is permitted.

The first Undo after cold recovery targets the complete checkpoint baseline;
its whole state is compared with that captured baseline, including original
shared displacement data. Later Sculpt-delta Undo steps use the corresponding
ordinary reference. The expected target is declared before applying the edit.

The strict Dyntopo continuation fixture uses native fixed-Y Draw and retains
dynamic topology refinement. Only newly created vertices from independently
executed strokes may be matched by a unique, exact float32 correspondence;
original vertex slots, masks, hidden flags and every oriented face remain exact.
Ambiguous correspondence fails. Capture, Restore, Undo Restore and the complete
Undo baseline keep their original byte-exact checks, including coarse storage.
AREA Draw is not bitwise repeatable in a zero-checkpoint ordinary control. That
is a measurement limitation, separate from the Redo limitation; it does not restrict
available brushes or certify arbitrary brush re-execution as deterministic.

The safety capsule retains the exact directory, component descriptors and
capture pin after WindowManager capture ownership closes. Immediately before
Restore consumes it, the original safety purpose, protected terminal metadata,
verified component receipts and held files are checked again; native code also
compares current Main and Sculpt content with its owned safety witness. Journals
may be freshly added without changing those component receipts. Explicit
``capture_release`` closes the retained resources after native scene consumption,
before its safety journal participates in file restore, and on every failure;
ordinary request captures release them immediately.

Allowed v4 journal/protection changes preserve fresh capture fields. File
restore checks the selected capture, each selected before-image owner and each
current-effect owner before changing files; those private bindings are separate
from the public journal entries. A ready journal on an unavailable v4 scene may
still be needed by a retained legacy restore point. Active capture pins are
checked with independent nonblocking opens under the profile transaction.

Unavailable capture bytes remain actual storage usage and keep their unpruned
manifest references, but they do not by themselves justify evicting usable
history. For example, 80 MiB usable plus 40 MiB pending under a 100 MiB budget is
reported as 120 MiB and unmet; the pending 40 alone does not evict the usable 80.
Independent age/count limits and existing usable-byte overage still apply.

Private capture destinations
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``checkpoint_capture.CaptureOwner.reserve`` owns a fresh private v4 reservation,
an existing capture pin and a held checkpoint directory. It freezes the profile,
session, capture and ordered boundary independently of mutable store attributes.
Each metadata operation takes the existing profile transaction and uses the held
directory with a fresh lexical identity check; the transaction is not retained
across native callbacks. Public version3 reservation and completion keep
their existing metadata and I/O behavior.

The closed roles are BASE (``scene.blend@`` to ``scene.blend``) and RUNTIME
(``sculpt.runtime@`` to ``sculpt.runtime``). ``declare_output`` records intent;
``create_output`` then creates an empty anchored file exclusively, retains its
descriptor, synchronizes it and records its actual identity before returning an
``OwnedOutput``. ``borrow_descriptor`` hands that resource to the synchronous
private writer once. The writer must not close it or retain it beyond the owner.
The native result is opaque and bound to this exact owner and descriptors.
``publish`` checks native verification facts, hashes the actual held pair,
synchronizes it and publishes the fixed names without overwrite. Only then does
fresh metadata become READY/PENDING. Native POST admission requires those real
published resources. ``finish`` records VALIDATED or INTERRUPTED_VALID from the
actual native POST outcome; a failed POST still fails the request (a SAVE_POST
handler that raises is printed, not a POST failure). Original capture
purpose and the immutable verified component receipt remain bound through fresh
terminal readback, while file journals and protection retain later changes.

``capture_outputs`` is an append-once v4 ledger with at most two role slots.
Directory/file identity words are canonical decimal strings, preserving signed
values and bits outside the signed63 component-count range. They are bounded
metadata observations, not persistent generation tokens. Fresh ledger writes
preserve current file journals and protection. Structural validation returns
independent copies and cannot turn a caller-supplied dictionary into ownership.

Creation and metadata replacement are separate operations. ``_native_output``
declares each role in ``checkpoint.json`` before creating the empty
``scene.blend@`` or ``sculpt.runtime@`` file, so an orderly write failure after
creation leaves a declared intent-only entry that inventory measures cleanly.
A failed metadata acknowledgment can follow visible replacement; the attempt
then returns no writer, permits no retry, and keeps truthful partial state.
Intent-only residue is measurable under its exact declared name but never
becomes a creation fact from file presence. Unknown files and links retain the
existing strict refusal rules. **Abrupt-stop limit:** each atomic metadata
write (``checkpoint_filesystem._write_json``) stages a sibling ``.<uuid>.tmp``
file before replacing ``checkpoint.json``; if the process terminates abruptly
(crash or power loss) after creating that temporary file and before replacement
or cleanup runs, the surviving ``.tmp`` file is treated as an unknown file and
intentionally blocks inventory and pruning (fail closed) rather than silently
sweeping unrecognized files.

Close the native owner before calling ``abandon`` in ``finally``; active native
ownership prevents premature descriptor closure. Abandon consumes resources before cleanup, closes
each held resource once, and uses the existing close-only pin abandonment when
no profile transaction is available. It leaves metadata and output names intact;
close failures remain observable and are not retried. An unrelated reused
descriptor is not handed out or deliberately closed. This is a synchronous,
quiescent resource contract, not protection against a caller illegally closing
and reopening the same borrowed file behind the owner.

A descriptor that reaches native code is a number its caller chose. Every
native function that is given one asks ``BLI_file_descriptor_is_open`` before
the C runtime sees it, and refuses one that is not open: on Windows the runtime
ends the process for a descriptor that is negative, out of range or closed,
where POSIX reports ``EBADF``. ``test_native_descriptor_checks.py`` reads the
native sources for the uses it can recognise: a descriptor that is an integer
parameter (of a function or a lambda), a local that a call filled, or a value
converted from a Python object, given to a C runtime descriptor function before
the check appears in the text of that function. A
function that hands a descriptor on unchecked by design is listed there with
its reason, and its callers then carry the duty. It is an aid, not a proof: it
reads the order of the text, not of execution, and it does not follow a
descriptor kept in a struct. The check is also not a hold: a descriptor its
owner closes afterwards, on another thread, is that owner's error.

``test_native_checkpoint_capture_outputs.py`` exercises real temporary profiles
and the existing NT adapter stand-in, including metadata acknowledgment failures,
stale bindings, live descriptor ownership, cleanup and unchanged legacy routes.
Its arbitrary payload bytes test resources only; actual native companion and
Windows runtime behavior require their separate integration checks.

Completed full pairs participate in existing retention limits. Before any batch
tombstone, removal checks capture pins, the original output/directory identities,
the finite published names and complete component hashes. Unknown files,
temporary residue or changed bytes refuse removal. The v4 tombstone discharges
the output ledger and keeps the same ordered history boundary. Availability and
inventory checks are bounded presence/size observations; Restore still performs
the complete byte and native verification.

.. code-block:: python

   policies = CheckpointPolicyStore(private_profile)
   policy = policies.load()
   # Only the human settings operator performs this write after confirmation:
   policies.save({"capture_mode": "BEFORE_FIRST_EDIT"}, user_confirmed=True)
   # Freeze the loaded policy for each request. The main-thread controller hook
   # ensures a real checkpoint before effects, never on a provider worker.
   capture_at_submit = requires_capture(policy)
   scope = capture_scope(policy)
   record, path = checkpoints.reserve(original_project, capture_mode=policy["capture_mode"])
   # Native save_as_mainfile(copy=True) writes path, on the main thread.
   record = checkpoints.complete(record["id"], capture_ms=measured_capture_ms)
   # Existing callers saving scene_bytes remain supported and measure capture
   # duration from reserve to successful metadata persistence automatically.
   # The full copy is now a complete restore point. Hand it to the snapshot
   # worker; this never blocks or fails the capture (see Deduplicated storage).
   snapshot_service.after_capture(controller, record)

File tools durably journal the first pre-write version in each global capture
window before modifying a file. A capture in **any** chat starts a new window,
including for a continuing request that began earlier. Thus request A can write
once before B's capture and again after it; restoring B recovers A's intermediate
file contents rather than A's original version. Restore selects before-images
by their actual globally ordered write sequence, not by the originating request's
date. A separate last-effect sequence identifies the current output kind when a
before-image is reused within the same window; its backup kind stays immutable.
Scene and file restore still cannot undo arbitrary Python/network/export effects.
Native scene staging must never exist when the baseline is serialized. A safety
snapshot uses ``reserve(..., purpose="safety")`` or ``mark_protected(id)`` before
restore changes begin. Main-thread native save is never moved to a worker.

Unsaved image pixels
--------------------

A snapshot is a private save, and a save keeps an image's pixels only as its
own file or its packed data holds them: pixel edits that were unsaved when a
snapshot was taken (painting, a bake, a script writing ``Image.pixels``) are in
no snapshot. Unlike a normal Save, a capture never writes the person's image
files, whatever the Save Modified Images preference: saving them would
overwrite an original with pixels the person never chose to keep
(``WM_checkpoint_capture_write``; ``ui.capture_checkpoint`` also holds the
preference at Never Save while it captures). Nor does a capture pack external
files into the live document when Automatically Pack Resources is on, as a
normal Save does: a checkpoint never changes the document. The snapshot
references each external file by its absolute path, as the live document
references it (relative paths are written absolute because the snapshot lives
in a private folder; Restore gives back each path's relative spelling, "The
document after a Restore"), and keeps the person's Automatically Pack setting, so
the restored document packs on their next Save, as the original would. Builds whose native
module says ``capture_never_packs`` skip the packing in C++; on older builds
``ui.capture_checkpoint`` holds the setting off around the capture, and their
snapshots record it off. Packing a private copy instead would make Restore
inexact: the live document held those files unpacked. Blender itself still
packs an image when it loads its pixels with the setting on, as it always
does. An image kept in its own file opens as that file is now. This is honest
partial recovery by design, not a pixel backup (``checkpoint_images``):

* the Restore and Undo restore dialog states that rule, names the images whose
  unsaved pixel edits a restore would discard now (they are in no snapshot,
  so Undo restore cannot bring them back) and, for Undo restore, the images
  whose unsaved edits its safety snapshot never held;
* the restore notice records ``unsaved_images``, the images unsaved when
  Restore began (read before the safety capture), and once the recovery scene has opened the chat
  says which unsaved edits were discarded (``unsaved_images_discarded``; a
  warning report too) and, after an Undo restore, which ones its safety
  snapshot did not hold (``unsaved_images_not_restored``). A restore that never
  opened its scene discarded nothing and says nothing of the kind.

The Render Result and the compositor's Viewer are not counted: no save keeps
them. Bake jobs keep their own pixel backup for Cancel (``long_jobs.rst``).

Ordered journal contract
------------------------

Snapshot metadata version 3 adds an integer ``boundary``. Its journal versions
add ``sequence``, ``window``, ``phase``, ``effect_sequence`` and ``effect_kind``.
The private ``checkpoint-timeline.json`` assigns profile-wide sequence numbers
under the same transaction as capture/file effects. Before allocating, the
clock is checked against every recorded capture and write order whenever the
process cannot trust it: on its first allocation, and whenever the file is not
exactly the clock this process last validated or wrote (device, inode, size,
modification and change times, and content). Any other writer replaces the file
(another app instance, a restored backup, a stale copy, a hand edit), so a stale
but structurally valid clock cannot recycle an old gap. A trusted clock is newer
than every order a record can hold, so allocation then reads and writes only the
clock: a request's capture costs the same with 10 or 10,000 stored snapshots
(see "Per-request cost and stored history" below). Failed operations may leave
unused sequence numbers, never silently reset or reconstruct an ordered clock.

``journal(..., pending=True)`` returns the canonical prepared entry. Actual file
effect callers hold the profile transaction through preparation, anchored
publication/deletion and ``commit_journal(id, entry)``. FileWorkspace and Studio
already do this; applications should use those owners rather than reproduce the
protocol. Direct protected safety journaling remains ready immediately by
default because it records the state before Restore, not a proposed export.
``rollback_journal(id, entry, previous=None)`` discards an unused prepared version;
when reusing a version, ``previous`` must be that same version's prior receipt,
not an earlier-window before-image.

The closed phases are ``pending``, ``ready`` and ``discarded``. Discarded entries
never authorize restoration or deletion of a later foreign collision. Cleanup
ownership is recorded before removing a backup, so an unavailable unlink leaves
known inert storage, not an unexplained file. An uncertain applied effect keeps
its before-image pending and blocks combined restore/retention until reconciled;
the host must not blindly retry or release it. A proven successful publication
or unlink followed by a failed acknowledgement keeps its ready recovery image
and reports possible partial effects. Streamed before-images enforce actual byte
counts and source stability, not just a size observed before copying.

Ordinary existing-file backups remain at most 20 MiB. Agent Studio exports may
create new outputs up to 150 MiB, never overwrite. ``restore_plan`` still returns
``(target, backup, entry)`` tuples, with host-derived ``current_kind`` evidence.
This live-output bound is independent of the historical backup kind: deleting a
small file in A and exporting a large file to its absent name in B does not
invalidate A's ordinary backup. Passing that plan entry to protected safety
journaling permits a marked ``studio_export_safety`` copy up to 150 MiB. Ordinary
file-tool reads/writes/deletes do not acquire that larger limit.

File effects use held non-symlink directory descriptors and no-follow handles;
workspace symlinks are rejected even when their destination is in the root.
Hidden/blocked paths and excluded application directories remain unavailable.
No race-prone path fallback is used for scoped tools on platforms lacking safe
descriptor-relative primitives. Directory listing admits at most 4096 entries
before sorting and returns at most 200; individual file bounds remain unchanged.

``restore_since`` retains its integer success result: the journal entries it
applied. Its ``changed`` attribute (``checkpoint_restore.RestoredFiles``) counts
the files it actually changed, and the restore notice reports that count: a
file already holding the restored bytes and mode, or a new file already absent,
is restored without a change (an Undo restore after a Restore that never
reached its files reverts 0 file changes, not 1). During application,
``OSError``/``ValueError`` retains its type and may carry ``restored_files`` and
``restored_paths`` for confirmed effects. ``restore_progress_exact=False`` means
additional effects are uncertain; do not interpret the confirmed count as an
exact total. Whole-plan admission failures may lack these fields. Native UI owns
the separate document-open outcome, durable pre-open safety link and all-chat
rebinding; a file error must never be represented as an unchanged scene after a
successful scene load. There is no automatic live rollback or retry.

After a relaunch, a chat whose restore notice is still ``pending`` or
``partial`` starts a fresh native context and gains one row
(``session_validation.recovery_check``): the model reads, as ``model_text``,
that the outcome is uncertain and that recovery and earlier edits must not be
repeated automatically; the person reads that the restore didn't fully finish
and what to check. Text written for the model is never the person's row
(``agent_chat.rst``, "Request snapshots").

Rebinding keeps each chat on its own scene, never on whichever scene the main
window shows (a lead's merges land in its scene). A file read gives every scene
a new session id; within one load of a file a session id names one scene,
renamed or not. So each capture keeps a scene map: the load serial and each
scene's full name by its session id (``{"load": ..., "names": [[uid,
name_full], ...]}``, ``checkpoint_scene_map.py``), and the restored file holds
exactly those names. Before the load (Restore and its safety reload alike) each
chat holding work about a scene of the open file is recorded with its key and
that scene's current name; afterwards it is rebound to the restored scene with
the name its scene had when the loaded checkpoint (the selected one, or the
safety capture) was captured. Names changed since the capture (two scenes
swapping names, a rename, a name taken by a newer scene) therefore never move a
chat onto another scene, and a scene made after the capture is not in the file.
Each restored scene then continues the captured scene of its name, and each
chat's key after the load continues its key before it, in memory, so a later
Restore of any earlier load's checkpoint (Undo restore, or a request checkpoint
taken between two Restores) finds each chat's scene the same way; keys that
lead to two scenes of the checkpoint's load give no answer (by name). A Restore
that read a map also keeps its load's provenance: the loads it descends from and
the scenes it had right after the read. A scene made later in that load (or in
a load restored from it) is in no capture of those earlier loads, so a chat on
it is told its scene is missing from such a checkpoint, never bound to a scene
that happens to have its name there. Only a scene with no provenance (a load no
Restore with a map made) rebinds by name. These links are bounded: each Restore
keeps only what the open document's scenes and the chats' keys reach, compacted
to the loads a checkpoint map this process kept still names, so their size
depends on scenes, chats and retained checkpoints, never on how many Restores
ran. If the restored file has no such scene, the chat
keeps a key no scene has: it is not invalidated, its scene reads as missing, and
whatever needs the window waits (a new chat continues the work). A chat with no
work, or one already bound to another file, follows the shown scene, as before.
A restored chat still waiting for its own file (``document_identity``, see
"Composer" in ``agent_chat.rst``) is not about the restored document: Restore
leaves it waiting, and Restore from such a chat is refused until its file is
open. A Restore keeps the document's path where the person's document lived
before it (never the path the checkpoint recorded, so a checkpoint from before
a Save As never makes the file it left behind the chat's document again). It
restores only this document's own history, so the restored state keeps the
document's id when its snapshot carries none (one taken before the first Save)
and takes the snapshot's id when it carries another. A save onto the copy a
Restore opened, or anywhere in Angelo's state folder, never moves the document.
Chats are rebound by Restore itself, as above, so a chat bound to its file stays
bound, whether the recovery copy is open after the Restore or the person's own
file stays the open path; every rebind ends a lead's worker batch and stops its
workers (``worker_ending.reloaded``), so no part built before the Restore
merges. A request snapshot never writes the id into the document; only a Save
does.

The map is kept in the profile's private ``checkpoint-scenes`` folder,
``checkpoint-scenes/<session>/<checkpoint>.json``, never in a record or a
checkpoint folder: Angelo 1.0.5 refuses an unknown record field ("Invalid
snapshot metadata") and an unrecognized file in a checkpoint folder
("Unrecognized files in snapshot storage"), and either refuses every Restore in
its profile, while nothing it runs lists the profile folder
(``tests/python/angelo_agent/probe_downgrade_checkpoint_formats.py``). After a
downgrade to the released 1.0.5 (app 8af1c2a0a35), its inventory of a profile
this build wrote is clean, and it lists and restores this build's ordinary
(record version 3) and Sculpt runtime-owner (version 4) checkpoints, removing
edits made after each: the record formats and their validation are unchanged
since 1.0.5, which already reads version 4 (``checkpoint_capture_state``). A
two-build probe, this build producing and the released app consuming the same
profile, asserts exactly that
(``tests/python/angelo_agent/probe_downgrade_two_builds.py``; recorded
2026-10-25 on macOS: inventory issues none, both Restores FINISHED). Content
binding changes no record or seal format: a safety capture and a coarse-clock
ordinary capture carry the version 3 content seal released builds already
verify, and the probe also produces an Object-mode safety capture and a
content-sealed ordinary one for the released app to list and Restore. 1.0.5
ignores the scene maps, so it rebinds chats by name as it always did. The map
is kept only when no add-on's save handler (``save_pre``/``save_post``) is
registered at any point of the capture (``handler_owner.bundled``: Blender's
and Angelo's own code, by the file of the handler's code object): an add-on can
rename scenes around the write, and add or reorder handlers during the dispatch,
so no read outside the native write proves the written names
(``probe_scene_map_save_pre.py``: ``late`` and ``reverse`` modes). With such a
handler there is no map and Restore rebinds by name, as 1.0.5 does; a rename an
add-on makes and undoes around the write then remains 1.0.5's limit. Otherwise
the names are read where the file is written (a ``save_pre`` handler added last,
a ``save_post`` one put first) and just before the capture; reads that differ
keep no map. It is written after the capture succeeds,
atomically (temporary file, fsync, rename) under the profile
transaction; one that cannot be written never fails the capture, and a map
larger than an eighth of the metadata limit is left out. A missing map (a
checkpoint of an earlier build, of a worker Blender, or one whose map was lost),
a malformed one, or a chat whose scene is of another load (a checkpoint from
another session) rebinds by the name read before the load, as before. Removing
a checkpoint removes its map; a map left behind (its checkpoint gone or
removed by any other way, including a removal by 1.0.5) and a temporary file a
crash left are dropped by the snapshot worker's maintenance under the profile
transaction, keeping any map whose record cannot be read. No file tool can
journal or write into the folder (``_PRIVATE_NAMES``), and no file tool can
list or read the profile at all: every application-state folder is refused to
every file tool wherever the workspace is, even when the project is saved in
one or in a folder inside it. One registry lists them (``private_roots.py``):
the agent state folder, the account store, the pre-rename state folder and the
per-user data folders (current and pre-rename) where migration retains native
CLI profiles, and each connection's saved native profile. Folders are compared
by identity (device and inode) on every folder from above the workspace down to
the target and on each folder actually opened, so a case or Unicode spelling of
a private folder on a filesystem that treats them as one is still refused;
paths are compared too where a filesystem has no inode. The one exception is
explicit: the chat's own folder (``<profile>/workspaces/<chat id>``,
``chat_workspace``; ``FileWorkspace(..., own=...)``), only when the workspace is exactly that real
folder (a link there grants nothing) and it is not itself private; then only the
folders above it are exempt, never a private folder inside it. Folders Angelo
makes for its own processes' state (a worker Blender's, a headless session's:
state, accounts, log) are registered by their creators where they are made
(``private_roots.allocate``), which keeps each folder's identity from the moment
it is made, so one renamed or moved anywhere stays private. ``private_roots``
itself holds the one table of those families (``angw-*``, short so a worker's
deepest path fits Windows' 259 characters, and earlier builds' ``angelo-worker-*``;
``angelo-headless-*`` in the temporary folder) and the creators take their
prefixes from it, so a folder a crashed child left is private from the first
file-tool call of a fresh process, whatever modules are loaded, until swept.
Every native CLI profile folder a connection ever named is recorded in the
account store (``retained-native-profiles.json``, on each save of the
connections and each workspace set-up) and stays private while it exists on
disk, after its connection is removed too. Every write of that list is a merge
read after taking the account store's lock, so two writers never drop each
other's entries; an entry is forgotten only when the system says its folder does
not exist (any other lookup error keeps it); a list that cannot be read or is
damaged is never rewritten and makes file tools refuse every operation until it
can be read; and a connection removal whose profile cannot be recorded is not
saved. File tools read this registry as it is at every check (cached by the list
file's identity and time), so a workspace made earlier consumes a later
registration; when the list cannot be read they keep refusing what it last
listed and refuse nothing else, and recover on the next good read. Native CLI
homes the environment names (``CODEX_HOME``, ``CODEX_SQLITE_HOME``,
``CLAUDE_CONFIG_DIR``, as for a reused sign-in) are private and recorded. Every
temporary or scratch folder Angelo makes goes through ``private_roots``
(``allocate``, ``mkdtemp``, ``TemporaryDirectory``) with a prefix from its one
table, so a crashed process's leftovers are private too. And by the operating
system's convention, whoever wrote there (``private_conventions.py``): macOS
``~/Library`` except the person's document stores in it (``Mobile Documents``,
``CloudStorage``), Windows ``%APPDATA%`` and ``%LOCALAPPDATA%``, every hidden
entry in the home folder, every folder named ``codex-profile`` or
``claude-profile``, and every version's Angelo state (the product folder above
``<major.minor>/config/angelo-agent``) are refused, judged on the path the
system has for the folder actually opened. The ``~/Library`` exemptions are a
deliberate contract (maintainer, 2026-10-25, for 1.0.6): only iCloud Drive
(``~/Library/Mobile Documents``) and the file-provider folders
(``~/Library/CloudStorage``: Dropbox, OneDrive, Google Drive and the like) stay
readable, because people keep projects there; everything else under ``~/Library``
is refused. Privacy comes first: another location is exempted only when a real
case shows a person's projects live there, never in advance. The temporary folder is exempt from
the convention (Windows keeps it under ``%LOCALAPPDATA%``; a project opened from
an archive there keeps its file tools). Angelo makes its own process and scratch
folders in ``<per-user data folder>/scratch`` (``private_roots.scratch_root``),
a stable folder inside a private root, so a leftover is private by where it is,
after a restart or a change of the temporary folder too; the headless sweep
looks there and in the temporary folder. Each allocation, and each private root
a workspace learns, is held open (POSIX): a known allocation stays private
wherever it is moved, whatever happened to its owner file, a removed folder's
number (which Linux gives the next new folder) never makes another folder
private, and a learned identity stops counting once its folder is gone. Any
folder holding an owner file (``.angelo-private-owner``) is private, so an
earlier process's allocation is found after a restart. Workspaces refresh when
any registry file changes (both lists and their last good copies); a missing
list beside its last good copy is a loss, so the copy stands; and runtime homes
are recorded in the account-independent used-store list too. The
retained-profile list keeps a last good copy beside it for a fresh process
whose list cannot be read, and every state folder and account store Angelo used
is recorded in the per-user data folder (``used-private-stores.json``). The
checkpoint store's own workspace checks take the store's chat's own folder as
their exception (a file journaled in the folder every chat shared before 2.2.0
restores where ``chat_workspace.migrate`` moved it), and every reader or writer that opens a folder ``path()``
admitted (the ``.blend`` metadata reader, Studio exports) opens it through
``FileWorkspace.folder``; a family member is matched by its name on disk where a file
tool meets it, never by listing the temporary folder. File tools open the target
folder one level at a time from the workspace, on POSIX descriptors and on
Windows' verified handles alike (a handle's volume serial and file index), check
that the workspace opened is the folder set up, and check every folder actually
opened, whatever path reached it; on Linux they never cross a bind mount of a
subfolder (``/proc/self/mountinfo``). Known limits: macOS and Windows offer no
bind mount without administrator rights (a link, junction or mount point is
refused anyway); a workspace that is itself a bind mount of a private subfolder
is not detected; and on Linux, which is not a 1.0 platform, a bind mount of a
single private file onto a workspace file, or a mount made between the mount
table's read and an open, is not refused. The Windows walk is proved through the
backend's test stand-in; its NTFS run is part of the Windows checks.

Legacy version 1/2 scenes, metadata and backups remain readable and are not
rewritten to invent missing write order. Their journals cannot serve as writable
request baselines. An admitted legacy scene without ambiguous journals can still
recover subsequent ordered file changes; a combined legacy-point restore with
unprovable old journal timing fails with an explicit limitation while preserving
the scene/history. Ambiguous old journals stay protected. Timeline initialization
records a digest of the admitted legacy capture/journal metadata; later legacy
additions/changes cannot silently be treated as pre-migration writes: restore and
retention check the digest every time and refuse. A capture in a process that
already trusts its clock is still admitted, with an order later than every
recorded one; the next locked whole-history check (the snapshot worker's
maintenance after each capture, a restore, Review Snapshot Retention) or the
next process start makes further captures refuse. The same holds for any other
damaged record. Do not share a profile concurrently with an older application
that cannot honor this protocol.

Journal roots are absolute. When ``state_migration.py`` moves the pre-rename
profile to ``angelo-agent`` (``native_editor_build.rst``, "Legacy names"), it
rewrites, under this profile transaction, every ordered record's journal
``root`` (and every record's ``original_path``) that pointed into the old
folder, so restoring writes into the moved default workspace. Legacy version 1/2
journals keep their recorded roots, because their content is the timeline's
legacy admission evidence. Records are rewritten through the same atomic
metadata replace; a marker in the new profile makes an interrupted rewrite
resume on the next launch (``test_native_state_migration.py``).

Deduplicated storage
--------------------

For version3 points, the native main-thread copy completes as READY. That full
copy *is* the checkpoint until a background
worker (``snapshot_worker.py``, one thread per profile, never touching ``bpy``)
moves it into a private profile-wide store, ``<profile>/snapshot-store``:

* ``snapshot_blocks.py`` cuts the file at its own block headers (``BLENDER17-01``
  and pre-5.0 ``BLENDER_V``/``-`` headers). Blocks of at least 64 KiB are split
  into 1 MiB pieces so a partial edit of a large array only stores the touched
  pieces; smaller blocks are grouped per ID (a group starts at every non-``DATA``
  block and closes at 16 KiB). Unknown or compressed formats, truncated blocks
  and impossible lengths fall back to fixed 1 MiB chunks; segmentation never
  fails, and the segments always concatenate to the exact input.
* ``snapshot_store.py`` / ``snapshot_store_writer.py`` keep one copy of every
  unique chunk (BLAKE2b-256) in append-only ``packs/pack-<id>.dat`` files of about
  64 MiB, indexed by ``index.sqlite`` (WAL, ``synchronous=FULL``). New chunks use
  zlib level 1 only when that saves at least an eighth. Each snapshot has a
  manifest: whole-file BLAKE2b-256 digest, size and ordered chunk IDs.
* ``snapshot_ingest.py`` streams the full copy (no-follow, single link,
  unchanged while read), commits chunks and the manifest, **reassembles the
  manifest while still holding the store lock** (so concurrent compaction cannot
  retire a pack mid-read) and requires the exact whole-file digest, size and
  every chunk digest, then releases the store lock before acquiring the profile
  transaction to re-check the record, manifest, capture pin and file identity,
  record ``storage: "store"`` and ``scene_hash`` and only then delete the full
  copy. Any failure keeps the full copy authoritative and reports a concise chat
  notice.

Restore uses the same ``recovery_copy`` → ``open_mainfile`` path. For a stored
point it writes the reassembled bytes into the working copy and refuses to open
anything whose whole-file digest or size differs from ``scene_hash`` /
``scene_bytes``; there is no semantic diff or patch of Blender data. Every
intermediate state restores: before ingestion (full copy), after a manifest
commit but before adoption (full copy; the next start re-ingests and replaces the
manifest), and after adoption with a leftover full copy (the store is
authoritative; start-up recovery verifies the store copy outside the profile
transaction under the store lock, then briefly reacquires the profile
transaction to re-check the record, manifest, capture pin and file identity
before deleting the leftover). **Known limits:** if an adopted record's store
manifest is damaged, start-up recovery preserves its leftover full copy and
continues processing unrelated snapshots, but Restore still selects the store
for that ``storage: "store"`` record even when the healthy full copy survives.
Likewise, if an interrupted ingestion leaves a READY full copy whose committed
manifest has a damaged chunk-ID list, start-up recovery queues the snapshot,
``commit_manifest()`` fails and rolls back while trying to decode the old chunk
list to adjust reference counts, and automatic repacking continues to fail on
subsequent launches even though the intact full copy remains restorable.
A crash while writing leaves only unreachable pack bytes, which the next writer
truncates or removes. ``availability`` checks that the manifest exists; restore
still verifies every byte.

At start-up the worker queues every READY version-3 full copy oldest first,
including snapshots captured before deduplication existed (migration), and runs
leftover full-copy verification in a separate task behind that finite startup
batch and its retries and ahead of automatic retention maintenance; after the
startup batch finishes, dispatch is FIFO and a queued or refreshed maintenance
run keeps its slot so later captures cannot starve it. When a packing worker is
running for the profile (``snapshot_service.running(root)``), native ordinary
capture persists a pending-pack marker
(``<profile>/checkpoint-pack-pending/<session>_<checkpoint>.pending``, kept
outside ``checkpoint.json`` and checkpoint folders to preserve downgrade
compatibility with released builds) in the same profile transaction as ``READY``
publication, closing the interval before ingestion is submitted to the worker
queue. While any version-3 full copy carries that marker or is queued/running
for ingestion, maintenance keeps its FIFO slot and continues enforcing age
limits, count limits, protection, physical-usage accounting and store cleanup,
while the retention planner excludes those unpacked full copies from
byte-pressure eviction so history that will fit after deduplication is not
removed prematurely (over-limit notices are suppressed when deferred unpacked
copies are the only reason usage exceeds ``max_bytes``). Ingestion clears the
marker on adoption, skip, failure or busy-retry exhaustion (and pruning /
orphan sweeps remove stale markers); once the deferred ingestion attempts finish
(whether they succeed, are skipped, fail or exhaust busy retries), maintenance
replans once against the actual post-ingest deduplicated or surviving full-copy
state. **Known limits (deferral and lock-contention handoffs):** (1) after
start-up, exhausting busy retries on a foreground ingestion defers recovery so a
later submission can wake recovery in the priority deque and place rediscovered
work ahead of ordinary FIFO tasks; likewise, a busy maintenance run handing its
retry off to the main-thread pump releases its maintenance slot before the pump
resubmits, which can let a later queued capture start first. (2) Two Angelo
instances sharing a profile (unsupported for concurrent use): the persisted
pending-pack marker lets a second instance's maintenance defer byte-only
removals for newly published version-3 full copies across processes, but the
second instance is not notified when the first finishes or fails packing (so a
deferred replan in the second instance waits for its next maintenance trigger),
and pre-existing unmarked full copies queued only in another instance's local
start-up migration queue remain visible only to that instance's worker.
(3) In ``snapshot_worker._maintain``, ``clean_store()`` runs after
``enforce_retention()`` and before ``_deferred_replan`` is registered, so an
I/O error raised by ``clean_store()`` on a pass that deferred byte removals can
strand that deferred replan if the queued ingestion then fails or is skipped,
leaving usage over budget until the next maintenance trigger. (4) In
``test_native_w4_wake_and_snapshots.py``, the
``ingest_failure_triggers_replan_via_service`` subtest holds pumping until after
the first maintenance pass completes, so the blocking capture's ordinary
``ingested`` event can schedule a pass alongside the failure-specific replan
handoff (the direct-worker subtests and the gated-handoff failure fixture
isolate the exact post-failure replan without a preceding ``ingested`` event).
(5) If terminal marker removal (``checkpoint_pack_pending.clear``) fails with an
I/O error on a failed, skipped or busy-exhausted ingestion while the full copy
remains ``READY``, the surviving marker can keep deferring byte-only removals
(orphan sweeps preserve markers for ``READY`` full copies) until ingestion is
retried and succeeds or the marker is removed.
(6) Cross-process worker captures in both hosted mode (default,
``ANGELO_WORKER_CHAT_HOST=1``) and lane mode (``ANGELO_WORKER_CHAT_HOST=0``)
keep the v2.2.0/release retention behavior: worker processes run without a local
packing worker for the shared lead profile and do not publish pending-pack
markers at ``READY``, so their unpacked full-copy bytes count immediately
against ``max_bytes`` and can push older unprotected history out (in lane mode
until the lead submits ingestion via ``after_capture()`` after the capture RPC
returns; in hosted mode until a lead recovery scan discovers and queues them).
Active-snapshot protection (``protected_snapshot_refs``) also keeps release
limits and covers lead chats rather than worker chats: automatic maintenance
protects a worker checkpoint only while its boundary is above that run's
maintenance watermark (once at or below the watermark, automatic retention
evaluates it under the configured count, age, and byte limits and can prune a
live worker checkpoint); manual **Review Snapshot Retention** does not use the
maintenance watermark and instead relies on its busy check (refusing to plan or
prune while any chat is busy) and exact confirmation. Both modes are covered by
a dedicated post-v2.3.0 cross-process retention design. (7) Local enqueue
failure: if ``snapshot_service.after_capture()`` fails while submitting a
locally marked capture to the running worker (``worker.submit_ingest``), it
clears the pending-pack marker on disk without triggering an immediate replan,
so any maintenance pass that already deferred byte-only removals on that marker
waits until the next maintenance trigger (and the unpacked copy waits for a
recovery scan).
Transient profile-lock
contention keeps one deferred startup scan eligible through adoption until
migration finishes, and retention never double-counts a redundant full copy
beside an already-accounted store manifest. Each full
copy is deleted only after its reassembly verified byte-identical. Legacy
version 1/2 records are never rewritten and stay full copies.
Version4 pairs remain full copies; BASE adoption and leftover-copy deletion do
not yet accept that format. Their complete-pair retention remains available.

Store maintenance (``snapshot_maintenance.py``) runs on the worker after
retention: manifests whose record is PRUNED or gone are dropped (READY records
are never touched; unreadable records are kept), garbage collection rebuilds
reference counts from the manifests before deleting unreferenced chunks/packs,
and compaction copies the verified live chunks of packs with at least 25% (and
1 MiB) dead space into the newest pack and then deletes the old pack. Store
directories are 0700 and files 0600; the directory chain is opened without
following links, index files are checked as single-link private regular files
before SQLite opens them by path (it cannot open a descriptor), and unknown
files in ``packs`` stop maintenance without being removed. **Known limit
(index side-file retry):** checking ``index.sqlite-wal`` and ``index.sqlite-shm``
retries synchronously up to 8 checks with progressive backoff
(``snapshot_store._retried``) when a side file vanishes mid-check; sustained
WAL/SHM churn can request up to 163 ms of sleep per retry loop (up to 489 ms
across three loops during one manual retention plan, plus I/O and scheduling),
and exhaustion can still refuse the operation. Writers hold a store
lock (thread lock plus an inter-process file lock; writer sessions cannot nest
on the same thread) that Blender's main thread never takes. Compaction relocates
live data and therefore also holds the profile transaction, which restore holds
while it reads; the lock order is always profile transaction, then store lock,
and maintenance tries the store lock without waiting (non-blocking) while
holding the transaction, deferring cleanly on contention so another instance's
ingestion or verification never stalls a capture. Garbage collection runs
outside the profile transaction with a bounded store-lock wait, and a busy
store cleanup keeps one deferred cleanup-only retry eligible independently of
retention supersession with bounded backoff that yields to queued ingestion,
without re-running retention.
Policy saves coordinate with retention tombstone commits via a dedicated
policy lock (``checkpoint-policy.lock``) independent of ``checkpoint.lock`` so
a looser saved policy stops pending deletions without blocking behind Restore.
Profiles holding deduplicated snapshots cannot be read by builds older than
this storage format.

File-journal before-images remain separate small files beside each record and
are not deduplicated.

Not provided by this storage format: instant restore from Blender's in-memory
undo steps, or capturing directly from the undo memfile in C++ instead of a
second serialization.

Retention
---------

``max_bytes``, ``max_count`` and ``max_age_days`` are non-negative integer
settings; zero means unlimited. The default is a **2 GiB storage budget** with
unlimited count and age. The saved policy is the human's standing choice and is
**enforced automatically** (``snapshot_retention.py``): after every ingestion,
at start-up and when settings change, the worker removes the oldest unprotected
restore points until every limit is met. Policy files from the earlier
proposal-only format (version 1) keep their count/age limits; their
``max_bytes`` of zero, which was the only default then, becomes the 2 GiB
default. Users can raise it or set zero (unlimited) in Snapshot Settings, which
explains the default beside the field: unchanged scene data is stored once, so
2 GiB usually holds many restore points.

Automatic removal never touches:

* durably protected safety snapshots;
* the current/active request snapshot of every lead chat; the main thread
  collects these references for each run (``snapshot_service.request_maintenance``)
  together with the timeline position (watermark) at that moment, and points
  captured after that watermark are protected on that automatic run too because
  their chats may not have bound them yet (worker chats in hosted and lane modes
  are not covered by ``protected_snapshot_refs`` and rely only on this watermark
  during automatic maintenance; see "Deduplicated storage", known limit (6));
* checkpoints owning write versions at or after the earliest retained capture
  boundary (the file-restore dependency rule below), and legacy points whose
  journal order cannot be proved. A READY capture, and any version 4 capture,
  sets that boundary only while Restore can select it or its capture is still
  pinned: one no Restore admits (a late settle that failed, a crash or failed
  POST between publish and finish, an INVALID pair, a version 4 reservation
  whose owner is gone) can never become a restore point and nothing sweeps it,
  so it holds no later write version. A legacy reservation keeps the
  conservative rule (its journal or protection anchors), since legacy captures
  write no pins and a live owner may still complete one.

When protection prevents meeting a limit, the run says so: a concise chat notice
names the usage, the limit and how many points are protected (active requests,
safety snapshots or file-restore chains). Each removal run posts one notice
with the number of points and bytes released; an unchanged over-limit state is
reported once, not after every capture. Removed points keep PRUNED tombstones,
so their Restore links show unavailable. A malformed history blocks removal and
is reported; nothing is deleted.

Git cleanup signal (``snapshot_git.py``): when a removal is needed, the worker
asks, for each snapshot's saved project path, whether the file lives in a git
work tree and HEAD's committed version is byte-identical to the latest saved
file. Snapshots of that project captured before the commit time of that version
are removed first; protections still apply and nothing is removed only because
of git. It uses only the ``git`` executable on PATH, read-only plumbing
commands (``rev-parse``, ``cat-file``, ``log``) with a 10-second timeout, no
shell, no stdin, ``GIT_OPTIONAL_LOCKS=0`` and a sanitized ``GIT_*``
environment. The file is hashed in Python (Git LFS pointers by SHA-256 and
size) instead of ``git hash-object``, whose clean filters can write into the
repository. Missing git, timeouts, untracked or modified files mean no signal.

Planning (shared by automatic runs and the manual review) is pure Python over
filesystem metadata and the store index:

.. code-block:: python

   active = [(controller.state["id"], controller.request_checkpoint)]
   plan = checkpoints.prune_plan(policy, protected_refs=active)
   # Manual review: show candidates[].ref, bytes, protection reasons and
   # budget_met, ask the human to confirm, then apply that exact proposal.
   result = checkpoints.prune(plan, user_confirmed=True, protected_refs=active)
   # Automatic: snapshot_retention.enforce_retention(checkpoints, policy,
   #   protected_refs=active, watermark=timeline_sequence) plans and removes in
   #   one profile transaction.

Automatic runs first plan without the profile transaction (a probe). When the
probe finds nothing to remove, the budget met and no issue, the run ends there:
it deletes nothing, so a read racing a concurrent write cannot do harm, and a
change it missed is seen by the next run. Otherwise the run plans and removes
under the transaction exactly as above; the probe only stands in for the first,
advisory plan that feeds the git preference, and not when it saw an issue that
could be a write in progress. Orphan-manifest cleanup selects its suspects the
same way and re-checks only those under the transaction.

A reference is a ``(session_uuid, checkpoint_uuid)`` pair or
``session_uuid/checkpoint_uuid`` string. Do not pass ``None`` references. The
dependency rule is deliberately conservative and can leave a budget unmet; it
does not compact or rewrite history. Batches are ordered so every committed
prefix preserves the file-restore chain of every surviving point, and mutual
dependencies stay protected. When it reinstates a candidate, selection
repeats so that a later unprotected point can still be chosen.

Byte accounting: the budget covers snapshot folders (metadata, journal
before-images, full copies awaiting ingestion) plus the store's live chunk bytes
(stored size, after compression) and index files; locally marked or queued full
copies defer byte-only eviction until packed, whereas unmarked unpacked worker
copies count immediately and can push older history out (see "Deduplicated
storage", known limit (6)). Shared chunks are counted
once. A candidate's ``bytes`` are its own files plus the store bytes its removal
actually releases after the earlier candidates, that is, the chunks no remaining
snapshot references (``store_bytes``). Removing an old point whose blocks newer
points still use therefore releases little. Manifests of already removed points
count as released. Pack space freed by removed chunks is reclaimed by compaction,
so the store's physical size can briefly exceed its live bytes. The planned
``remaining_bytes`` is an upper bound: it reserves 1 KiB for each new tombstone.
``budget_met`` can therefore be false for a very small byte budget even when
every unprotected point is proposed for removal.

``prune`` and automatic runs report ``bytes_freed`` (snapshot files removed
immediately) and ``store_bytes_pending`` (shared store bytes released by the
following garbage collection). Small metadata tombstones remain. Their
``PRUNED`` state, and ``availability(id)`` result, let the UI mark restore
unavailable without deleting the user's transcript or pretending that history
still has backing data. Deleted points cannot be used as file-journal anchors.
Already-completed restore copies in ``recoveries`` are not candidates and are
not included in these budgets.

The manual review (**Review Snapshot Retention**) does not use the automatic
maintenance watermark; instead it refuses to plan or prune while any chat is
busy, requires ``user_confirmed=True`` for the exact listed snapshots, and
rejects a plan if the inventory, exact candidates or supplied protected
references changed (a finished ingestion also changes the inventory). Malformed, missing, linked or
unexpected storage fails closed. Only named regular files in validated UUID
snapshot directories are unlinked, never arbitrary directories, credentials or
original user projects. Removal is unavailable when the platform can anchor
neither descriptor-relative (POSIX) nor handle-relative (Windows, see "Windows
file anchoring") deletion; history stays intact. Cooperating application
processes serialize journal/retention transactions with a private profile lock;
contention returns an actionable error after two seconds instead of blocking
the UI indefinitely. Several app instances sharing one profile do not see each
other's active requests; do not run them concurrently on one profile.

``incomplete_plan`` proposes at most 16 empty reservations older than 24 hours by
default. Its explicit bounds are age >=300 seconds and count 1..64. It excludes
scenes, journal-bearing records and protected references, requires the same human
confirmation, and leaves unavailable tombstones. It never sweeps usable history.

Per-request cost and stored history
-----------------------------------

Every request's capture runs on Blender's main thread before the model is
called, so its cost is added to every message. It must not depend on how many
snapshots the profile already holds:

* **Capture (main thread), O(1):** ``reserve`` reads and writes the trusted
  timeline clock and writes the new record; ``save`` rewrites that record;
  ``snapshot_service.after_capture`` queues ingestion. No other record is
  listed or read. Only the first capture of a process (and one after a foreign
  clock or a confirmed history problem) validates the whole history once.
* **Whole history, O(n), never per capture on the main thread:** restore plans,
  retention plans and Review Snapshot Retention, worker start-up recovery, and
  the worker's per-capture maintenance (one lock-free probe for retention and
  orphan manifests, store accounting when an upper bound does not settle the
  byte limit, and, after a dropped manifest, garbage collection; see "The
  worker's per-capture probes" below). The profile
  scan (``checkpoint_inventory.py``) walks session and snapshot folders with
  held POSIX descriptors or Windows handles
  (``checkpoint_filesystem._private_child``), a few system calls per snapshot.
  Each child is opened relative to its held parent with the checks the backend's
  own walk applies to every component (on Windows ``anchored_windows.open_child``:
  opened as itself, no link, junction or mount point, its own long name; see
  "Windows file anchoring" below); the legacy path backend keeps validating each
  folder's whole chain.
* **Profile transaction:** per capture the worker holds it only briefly, to
  adopt the ingested snapshot and to look for packs to compact (orphan suspects,
  usually none, are re-checked one by one). It holds it for a whole-history scan
  only when retention must remove points or its probe met a write in progress,
  and once at start-up recovery, so a capture normally never waits behind the
  worker's scans.

The bound matters because history grows without limit: when every allocation
scans every record and the worker's maintenance holds the transaction for three
scans, each message waits about 1.2 s once 700 snapshots are stored
(``performance.rst``, "Request capture cost and stored history").
``test_native_snapshot_history_scaling.py`` pins the contract
by counting the capture's system calls and record reads with 10 and 1,000 stored
snapshots on the POSIX backend, on the Windows backend through the host tests' NT
stand-in (``fake_nt_files.py``) and on the legacy path backend; the snapshot
benchmark's history phase ratchets the native capture with 10 and 1,000 stored
snapshots.

A new per-capture step must not list or read other records; whole-history work
belongs on the snapshot worker, lock-free where it only decides that nothing
needs doing.

The worker's per-capture probes
-------------------------------

The worker's maintenance runs after every capture and shares the GIL with
Blender's main thread, so its cost per capture is what a long session pays in
the background (``performance.rst``, "Per-edit cost over a long session"):

* **Probes re-read only changed records** (``checkpoint_inventory_cache``).
  The lock-free retention and orphan probes (``inventory(..., probe=True)``)
  keep each record's measurement with the state it was measured from: the
  ``lstat`` of its folder (device, inode, modification and change time) and of
  every file in it (device, inode, size, mode, links, modification and change
  time), taken before the record is read. A record whose folder and files are
  all unchanged gives exactly the measurement kept; anything added, removed,
  replaced or written in place changes one of them and is measured again. A
  measurement is kept only when all those times are more than two seconds
  older than its scan, so a later change cannot share a timestamp with it on a
  coarse file-system clock, and the change time cannot be set back by a
  program (FAT and exFAT report the modification time as the change time; on
  macOS snapshot storage on those volumes already fails closed on their
  AppleDouble ``._`` files, and the profile lives on the system volume).
  Checking a record costs one ``lstat`` of its folder and one of each
  file (two system calls for a deduplicated snapshot), nothing read. A probe
  has no inventory token (it never backs a removal). Every scan under the
  profile transaction (restore plans, removal plans and reviews, worker
  recovery, timeline validation) still measures every record afresh. Only the
  POSIX descriptor backend keeps measurements; on Windows and the legacy path
  backend every probe measures every record.
* **Garbage collection only after a dropped manifest.** Only dropping a
  manifest (retention's orphan cleanup, or an ingestion replacing one) leaves
  chunks unreferenced, so ``clean_store`` recounts the store only when this
  process dropped one since it last collected it, and at least once per process
  (``snapshot_store_writer.garbage_possible``). A skipped collection deletes
  nothing: it can only leave garbage for later, never lose data.
* **One probe scan per run, and store bytes from a bound first.** When
  retention ends at its probe, the orphan probe uses that same inventory
  instead of scanning again (both are advisory). The retention probe first
  plans with an upper bound of the store's bytes (every stored chunk counted
  live, two aggregate queries, ``snapshot_accounting.StoreBound``); it reads
  every manifest for the exact accounting only when that bound does not
  already show the history within its limits. Store bytes matter only to the
  byte limit and the bound is never below them, so a plan the bound finds
  nothing to do for is one the exact accounting would find nothing to do for
  too; that run's summary then reports the bound's byte figures.
* **Pauses for the main thread** (``background_pauses``). The probes, store
  accounting and retention planning sleep 0.2 ms after every half millisecond
  of their own work, which hands the GIL to a waiting main thread at once
  instead of after Python's 5 ms switch interval. The budget is measured time:
  a sleep that overruns (0.2 ms asked takes about 0.3 ms on a Mac) earns more
  work before the next (up to 2 ms), so pauses take at most 30% of a pass.
  They never pause while holding the profile transaction, which the main
  thread's next capture needs, and garbage collection, which holds the store's
  writer lock that another app's ingestion waits for, does not pause at all;
  only the worker's thread pauses.
* **A damaged manifest** (a chunk list that does not decompress) is a store
  accounting issue, which blocks removal plans as any unreadable store does.
  A probe the store bound ends never reads manifests, so it does not report
  one; the next exact plan does.

A probe still calls ``lstat`` for every record, so it stays linear in the history,
but a few system calls per record (which release the GIL) replace reading,
validating and fingerprinting each one: in the long-session replay a capture's
maintenance at 500 edits (about 600 snapshots) takes about 0.1 billion
instructions, against about 2.0 billion without the measures above
(``performance.rst``, "Per-edit cost over a long session"). ``test_native_snapshot_probe_cache.py``
pins that a probe always equals a fresh scan through every kind of change,
reads an unchanged settled history not at all and measures recent or locked
records afresh, that a run that removes nothing scans once, the bound and its
exact fallback, when garbage collection runs, and when the worker pauses.

Windows file anchoring
----------------------

The file tools, ``angelo_studio_export``, file journals and restores, and every
steady-state snapshot read, write and removal go through ``checkpoint_filesystem``.
On macOS and Linux a folder is a directory descriptor (``openat``/``O_NOFOLLOW``).
On Windows (``anchored_windows.py`` over the ctypes binding ``windows_nt.py``) it is
a directory handle with the same guarantee; there is no path-string fallback on
either. The exceptional seal-recovery scan (``checkpoint_seal._sealed_records``,
reached when ``cutoff.json`` or the seal key is missing or damaged—including
on a request recovering via ``_request_key`` -> ``_signing_key``—or when
verifying a checkpoint with an unknown seal ID reaches ``_profile_key_id`` to
refuse a rotated or foreign key even while the current cutoff and key are
healthy) is a documented exception to this handle-anchoring guarantee: it reads
``checkpoint.json`` through ``shared_replace.open_file(..., nofollow=True)``
(sharing delete on Windows, with ``nofollow.guarded`` two-look verification on
the final component) after ``is_symlink()`` checks. Consequently, it does not
anchor parent directories: on Windows, a directory junction at a session or
record directory can pass ``is_symlink()`` filters, and on POSIX, replacing a
checked ancestor directory with a symlink between traversal and open can
redirect the scan despite final-component ``O_NOFOLLOW``. In either ancestor
case, the scan can read checkpoint metadata outside the profile.

**Threat model.** The inputs are untrusted: the relative paths a model chooses,
and a workspace that may hold hostile entries (a cloned project with symbolic
links, junctions or mount points pointing outside it, 8.3 short-name aliases,
alternate data streams) or be changed by another process while Angelo works
(folders renamed or replaced by links between Angelo's check and its effect).
The guarantee (for handle-anchored operations through ``checkpoint_filesystem``,
excluding the seal-recovery scan exception noted above): every read, write,
publication, replacement and deletion acts on an object reached from the volume
root through real directories only, so nothing outside the selected workspace
(or Angelo's private profile) is read, created, changed or deleted, whatever is
swapped during the operation. Out of scope, as on POSIX: a program running as
the same user can change the workspace directly, and kernel filter drivers are
trusted.

**How Windows keeps it.**

* *One name at a time, relative to a verified handle.* A path is opened from its
  volume root (``CreateFileW`` with ``FILE_FLAG_BACKUP_SEMANTICS`` and
  ``FILE_FLAG_OPEN_REPARSE_POINT``) one component at a time with NtCreateFile and
  ``OBJECT_ATTRIBUTES.RootDirectory``, the counterpart of ``openat``: no step
  resolves a path string again, so renaming or replacing an ancestor after it was
  opened changes nothing. This is the recipe Rust's standard library adopted for
  CVE-2022-21658.
* *No link is followed.* Every component and file is opened with
  ``FILE_OPEN_REPARSE_POINT`` and ``OBJ_DONT_REPARSE`` (Windows 10 1709 and later;
  an older Windows rejects the flag and is retried without it, which keeps the
  guarantee because each open names one component that is itself opened as a
  reparse point). A name-surrogate reparse point (symbolic link, junction, mount
  point; ``IsReparseTagNameSurrogate``) is refused, never followed.
  ``FileWorkspace`` also refuses junctions lexically (``Path.is_junction``), as it
  refuses symbolic links.
* *Each component is its own long name.* GetFinalPathNameByHandleW (normalized,
  no volume) must name the opened object as requested, so an 8.3 alias such as
  ``GIT~1`` for ``.git`` or ``ENV~1`` for ``.env`` is refused even if it appeared
  after lexical admission. Paths Angelo walks are first written with long names
  (GetLongPathNameW, which expands aliases and resolves no link).
* *Inside the workspace by the handles, not the strings.* File tools, export and
  restore pass the workspace as ``within``: the final path of the opened folder
  (GetFinalPathNameByHandleW) must lie inside the final path of the workspace root
  opened in the same walk.
* *Effects act on the verified handle.* Rename-over (FileRenameInformationEx with
  POSIX semantics), no-overwrite publication (a new hard link, FileLinkInformation)
  and deletion (FileDispositionInformationEx) are NtSetInformationFile requests on
  the handle that was checked, so the object changed is the object checked.
  Background jobs (``long_jobs.rst``) add three effects with the same rule:
  creating a new child folder (NtCreateFile with ``FILE_CREATE`` relative to the
  verified parent; ``mkdirat`` on POSIX), a no-overwrite hard link into another
  verified folder (FileLinkInformation naming that folder's handle; ``linkat``)
  and deleting one entry itself, an empty folder or a link included
  (FileDispositionInformationEx on a handle opened as itself; ``unlinkat``).
  A job never moves, renames or replaces a file: a taken output name gets the
  next free one (``long_jobs.rst``, "Taken names").
  File systems without the extended classes use the legacy ones. Truncation
  (``O_TRUNC``) happens through the handle after the checks: NtCreateFile's
  overwrite dispositions act first, and on NTFS ``FILE_OVERWRITE`` with
  ``FILE_OPEN_REPARSE_POINT`` empties a symbolic link before it can be refused.
  Every handle carries ``FILE_READ_ATTRIBUTES`` (a write-only handle could not be
  checked).
* *Names Windows would change are refused.* Alternate data streams (``:``),
  device names (``NUL``, ``con.txt``, ``COM1``...), trailing dots or spaces,
  separators and wildcards: the file tools never create a file Windows tools would
  see under another name. A drive-relative (``C:notes``) or root-relative
  (``\notes``) path is refused lexically.
* *The POSIX checks carry over unchanged:* regular single-link files only,
  identity rechecks before and after reads and copies, bounded sizes, and journals
  committed before an effect is acknowledged.

**Differences and limits.**

* A data reparse point that is not a link (OneDrive placeholder, deduplicated or
  compressed file) is a file: it is read through a reopened handle that must be
  the same file (same volume and file ID). Workspace writes publish a new file.
  Only File > Export opts into opening a picked existing file through its
  provider for an in-place write, with the same identity check. No OneDrive
  folder has been tested.
* Windows keeps only the owner-write bit of a POSIX mode (as read-only). Private
  storage relies on the per-user profile folder's access list (``%LOCALAPPDATA%``).
* NTFS journals directory metadata itself; Angelo does not flush directories
  (FlushFileBuffers would need write access to them).
* NTFS stamps change and modification times from the system clock, which
  advances in ticks (15.625 ms by default, down to 0.5 ms while a program raises
  the timer resolution), so a stat cannot tell a same-size write made in the
  tick of the file's last stamp from no write. Measured on Windows Server 2022
  with CPython 3.13 (``tests/python/angelo_agent/probe_volume_stamps.py``, 200
  writes per file system): on NTFS, ChangeTime equals LastWriteTime, both the
  clock's reading at the write and never ahead of it, and closing the handle
  moves neither; on FAT32 and exFAT, ChangeTime is 0, LastWriteTime is kept in
  2 s steps rounded up (ahead of the clock by up to 2 s when seen), and closing
  a handle stamps it again (exFAT at every close, FAT32 at some); everywhere
  ``st_ctime_ns`` is the ChangeTime and ``st_dev``'s low 32 bits the volume
  serial. One helper, ``angelo_change_clock`` (``scripts/modules``;
  ``angelo_agent.change_clock``), judges each time a stat carries on its own,
  against the step of its volume, decided by the volume's file system (on
  Windows 2 s on FAT and exFAT, none on NTFS and ReFS). The volumes are listed on a thread of
  their own, once per process and when a device is first seen: every volume is
  asked at once within one 2 s bound (a slow one is left out and asked again
  later), a listing whose volume names are unchanged asks none, and a device no
  volume has is looked for again a minute later. A thread that cannot start
  leaves nothing recorded. Nothing waits for the listing: until a device is
  known, and for a share, a time with no sub-millisecond part counts as kept in
  the coarsest step its trailing zeros allow, rounded either way. On a known
  volume a write now carries a value from the clock's reading to a step, or 16
  ms, after it (a share's server may run that far ahead); elsewhere from a step
  before it too. A time in that window is not past yet. Off Windows the mount
  table decides (``angelo_change_clock_volumes``: macOS ``getfsstat`` without
  waiting, whose ``f_fsid`` is a file's ``st_dev``, and Linux's mountinfo),
  in the caller's thread at a device's first sight (about 80 us; a known device
  costs a dict lookup, about 0.4 us). Measured on macOS 26.6 with disk images:
  APFS stamps nanosecond times, so nothing waits or reads a clock there; HFS+
  keeps 1 s steps, FAT 2 s and exFAT 10 ms, each rounded down (a write now
  stamps from a step before the clock's reading up to it), closing restamps
  none, and FAT and exFAT report the modification time as the change time, so
  there it is judged as one a program can set. Before this, every settle
  returned at once off Windows, and a same-size rewrite in the second of a
  file's last stamp kept every stat field on 30 of 30 tries on HFS+ and FAT
  and 18 of 30 on exFAT. A share (SMB, NFS, AFP, WebDAV), a FUSE or any other
  type, and APFS that is not local count as the coarsest: 2 s either side of
  the clock; whether closing a writer restamps there is not measured, so, as
  on Windows, a writer's stat is judged by its own time (one kept in 2 s steps
  may be FAT's and is refused; any other restamp at close only makes a later
  check see a change, which fails closed). The checkpoint store is in Angelo's
  data folder inside the home folder (or the state override), never beside the
  project, so this matters only for a home folder on a share. Where a Sculpt
  snapshot or its Restore is refused so (on a share whose stamps are whole
  seconds, about every other one), the person reads why and what to do
  (``checkpoint_store_text``, translated, at both of publication's writer
  settles and the Restore's). A device number passes to the
  next volume mounted, so a watch on a thread of its own counts mounts and
  unmounts (macOS: a kqueue ``EVFILT_FS`` filter; Linux: mountinfo polled), and
  a kept answer stands only while that count holds (an int compare); a
  witness's change time whose trailing zeros do not fit its answer lists the
  mounts again, once per stamp shape and count. Without a watch (its thread
  could not start or ended) that stamp check decides alone and every answer
  expires a minute after its listing, when a watch is started again. Linux's
  disk and memory file systems stamp from the kernel's tick clock (before
  6.13), so they are judged 16 ms either side of the clock, a wait short
  enough for a UI, or by a stamp's own whole-second step (ext2 to ext4 with
  small inodes keep seconds); Angelo ships no Linux build, its test runs use
  Linux. A wait for a step
  longer than a tick is made everywhere except where it would freeze a UI, the
  main thread of a Blender with windows: there the file fails closed as changed,
  with a message that says to read it again in about 2 s (a file tool runs
  there: a just-written file on a FAT stick, an HFS+ disk or a share costs
  the agent a retry; macOS exFAT's 10 ms step is waited out even there,
  never a frozen interface), while a thread, a background or headless Blender
  and the MCP server wait the step out. A snapshot capture and a Restore are
  steps the person already waits for, so their copies run inside
  ``change_clock.awaited()`` and wait the step out on the main thread too
  (``capture_checkpoint``, safety captures included; ``CheckpointRecovery.prepare``;
  and in the Restore operator its ordinary working copy, the safety reload's
  copy, each project file's before-image and each backup it puts back
  (``restore_since``)); refusing there refused every
  request and every Restore where the home folder was on such a volume
  (break-it, share follow-up). The Restore's chat-journal reads stay outside
  it and degrade as before rather than wait. It is a plain
  freeze of the interface, as the capture's own save already is: no busy
  surface shows during it. Each settle waits at most until its newest time is
  past (on a share up to 2 s after the write, plus up to 2 s more if the
  server's clock runs ahead; 1 s on HFS+; 2 s on FAT; nothing on APFS, NTFS or
  exFAT's 10 ms), and fails closed past that plus ``LIMIT_S``, or at once for a
  change time beyond the window (``ClockAhead``: this computer's clock, or a
  share's server's, set wrong), which a capture or a Restore refuses in the
  person's words before its scene opens: what happened, that the scene is
  unchanged, and to let both clocks update automatically
  (``checkpoint_store_text.awaited``, translated in the Restore's error
  report and in its chat row once one exists). After the scene opened, the backups put back keep the clock's own
  wait, so a failure keeps how many files were put back, and the safety
  reload's stored English diagnostic gives the clock's own reason, never the
  sentence that says the scene is unchanged. An ordinary capture on such a
  volume settles once (before its hash), a Sculpt capture twice (its pair,
  then the pair's links), a Restore's working pair once (a refused preparation removes both
  working copies, keeping any removal error with its own), and a Restore also
  waits for its safety capture's settles, once per freshly written project file
  it keeps a before-image of and once per fresh backup it puts back; the
  profile's snapshot lock is held
  meanwhile, so another app updating snapshots there gives up after its 2 s
  wait and tries later. A stat taken on a handle Angelo still
  writes through (the capture's outputs, a Restore's working copies) is never
  trusted on a volume that stamps at close (or, where the volume is not known
  yet, whose modification time is kept in 2 s steps); the
  checkpoint store needs hard links, which FAT and exFAT lack, so this refuses
  only what publication would refuse anyway. The chat journal's append, whose
  identity is taken on its open handle, needs no such rule: an identity a close
  moved fails the next append's check, and the rewrite then writes over the file
  only when its bytes are the ones last written (CRC-32, ``session_guard``).
  Beyond the window, a modification
  time (always judged; a program can set it) is past, and a change time (judged
  for a witness that compares it) means the clock was set back. A change time of
  0 (none kept) is no time. A witness that binds bytes read after it, or an
  approval, a persisted key or a later check to the file as it is, first waits
  for that (``settle``/``settle_all``/``settled_key``: capture and Restore
  hashing, a published Sculpt pair's two components together as ``publish``'s
  last step, so that from the moment it returns any write to either, by any
  writer, is caught by the next check (``finish``, Restore), before-image
  and job-output copies, file-tool reads, listings and write preconditions, the
  chat journal's load, snapshot ingestion, ``.blend`` listings, saved-project
  receipts, memory evidence, Studio export and approval fingerprints, worker
  merges, headless and export identities and add-on engine verdicts), and a
  cache keeps nothing read under a time still in its window
  (``settled``/``cache_key``: the render-device listing, script approvals,
  retained profiles, the MCP app registry, the bake digest's decode cache
  and the other stat-keyed caches). A change detector, which acts on a key that
  differs from the last (the web link's image files, web shader files, bake
  digests and World picture keys), keys a file through ``change_keys``: by its
  stat when first seen settled, else by the SHA-256 of its bytes, kept for that
  stat once settled, so the clock's tick and its passing never read as a change
  (``cache_key``'s fresh key per call would act at every call and once more).
  A file whose times are past costs one clock read;
  one in the window waits at most a tick (a coarse step off the main thread),
  and on APFS nothing is read. A change time
  beyond the window fails closed at once as a change, and stands for a key no
  other ever equals (a random UUID, so a persisted or sent key never matches); a
  cache keeps a key whose change time is beyond it, since every write until the
  clock gets there stamps an earlier time. A worker chat's mirror reads a hosted
  chat without waiting (nothing in Angelo writes it then, and its tail rests on
  the file's identity and bytes); its loads after a hand-off or a recovery, and
  any read after a failed one, settle, since a save writes over what they read.
  Limits:
  Sculpt pairs, every safety capture and ordinary BASEs on coarse-clock volumes
  are bound to native's own write ("Content binding"), so a foreign rewrite
  before ``publish`` hashes them is refused there. One after the hash is
  refused where the bytes are next read against the record: a pair's working
  copies are re-hashed before its Restore, and a content-sealed version 3 BASE
  is hashed as it is copied. A safety capture held for a Restore is checked by
  its stamps until the Restore consumes it; its bytes are re-hashed only by the
  reload after a Restore that failed, which refuses them. The one residual of 1.0.10 is an ordinary request
  BASE on a fine-clock volume: identity-sealed and never waiting, to keep the
  request path free of reads and waits, so a same-size rewrite in the tick of
  its last write, or one that puts its modification time back, is outside what
  its identity seal sees and is sealed. It stays because binding it needs a new
  record or seal field, which the downgrade contract forbids ("Downgrade"), or a
  hash on the request path; ingestion re-seals such an identity-sealed file's
  bytes as content (``snapshot_ingest._adopt``); 1.1 closes both with a binding
  kept beside the record or a write-time BLAKE2b ("Content binding"). Beyond the
  bound bytes, a write, by any writer, inside the tick of a file's own last
  stamp, made before the settle that follows it (a file Angelo itself just
  wrote), carries that same stamp, and no wait can order a writer whose timing
  is independent of Angelo's. The
  native owner learns of a publication only once ``publish`` returns, which is
  the boundary the checks hold. The pair's settle waits for the tick boundary
  after the links' stamps, so placing it last, after the READY record and its
  checks, only overlaps that record's work with the wait; the writes no stat
  sees are the same, or fewer when the clock is set back meanwhile (the late
  settle then refuses the attempt). The READY record can be durable before that tick passes,
  which is safe: only ``finish``, after ``publish`` returns, records
  ``VALIDATED``; a settle that raises fails the attempt, which refuses native
  POST admission and ``finish``; and a writer's stat on FAT or exFAT, where
  closing restamps, is refused by the settle before hashing, before any name is
  published. ``test_native_change_clock`` pins the helper's side of this limit
  (it waits for exactly that tick); ``test_native_checkpoint_publication_boundary``
  pins the boundary on a fake coarse clock (both seals settled when ``publish``
  returns, a write right after it refused by ``finish``, a failed settle never
  ``VALIDATED``, a write inside native's own tick before ``publish`` refused by
  the binding); so is a
  write through a memory mapping (stamped when
  the system flushes it), another program's write on FAT or exFAT that it has
  not closed yet (its time is stamped at the close), a
  modification time set ahead on purpose that a later write reaches, a clock
  stepped back after a settle, and a network share (SMB): its server stamps with
  its own clock, so a change time up to 16 ms ahead of this one waits and one
  further ahead is refused until this clock catches up (a transient refusal),
  and its client may answer a stat from its metadata cache.
* A file system without hard links (FAT, exFAT) refuses new-file publication, as
  on POSIX: the file tools and Studio export say so and change nothing.
* Handles are opened sharing read, write and delete (POSIX behaviour), so another
  program can still rename an open folder; the walk is unaffected because nothing
  is resolved again. NTFS itself refuses to rename an ancestor of a folder Angelo
  holds open (access denied, on Server 2022), so that swap cannot even begin
  while an operation runs.
* A file another program holds open without delete sharing (Python's ``open()``
  and many editors open files that way) cannot be replaced or deleted on Windows,
  which POSIX never refuses. The file tools then fail with nothing changed and the
  journal entry released. Snapshot retention opens every file of a snapshot for
  deletion before it writes the snapshot's tombstone, so such a file refuses the
  whole removal ("Another program has this file open; nothing was removed") and the
  next retention run tries again; otherwise the tombstone would outlive the file
  and the inventory would refuse all later retention.
* FAT and exFAT have no FileAttributeTagInfo; attributes come from FileBasicInfo,
  and a reparse point whose tag cannot be read counts as a link.
* WOF compression (``compact /exe``) is invisible to the backend: wof.sys hides its
  reparse point even from an open with ``FILE_OPEN_REPARSE_POINT``, so such a file
  reads and is replaced like any other. A reparse point no driver handles fails
  closed on read.

Single opens that must not follow a link (``nofollow``)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Outside the anchored backend, an open of one name that must not follow a link
(a preset, a record, a key, a marker, a private file) goes through
``angelo_agent.nofollow``: ``nofollow.open``, or ``shared_replace.open_shared`` /
``open_file`` with ``nofollow=True``. Windows has no ``O_NOFOLLOW`` (it reads as 0),
so a bare flag refused a link on POSIX and followed one on Windows (2.3.0's R3
release run: a shape key preset loaded through a symbolic link). POSIX keeps the
flag. Windows looks at the final component twice (``lstat``), before and after
the open: a link or name-surrogate reparse point at either look is refused
(``ELOOP``); otherwise the descriptor is kept when it is the plain file seen at the
first look (a writer's atomic replace since then leaves the reader its file) or the
plain file at the name now. A file identity of zero (some SMB or NAS servers) is
unknown, never a match: then the descriptor is kept only when the second look
succeeded, saw a plain file, and both comparisons were inconclusive. A name missing at the second look leaves the first
look's identity to decide; a second look that fails otherwise (a delete still
pending answers "access denied", which can hide what is there) refuses the open.
On POSIX a journal rewrite locks the file at the name itself (a file replaced
between its open and its lock, or created after an open found none, is let go and
the name opened again); on Windows there is no lock: the rewrite closes its handle
and checks the name again just before the replace, and the lease and the worker
hand-off keep one writer where a lease can be had (``session_lease.held`` lets a
store write when no lease file can be opened or locked, for instance a read-only
state folder: a save that then fails reports why, and one that succeeds is not
guarded by a lease). Either way it trusts a held file's CRC only when the
descriptor is verifiably that file: equal, known device and file IDs, never a name
gone since the open (``session_guard._open_destination``). Limits: a transient link to the very file seen first passes (the descriptor
is that file); a link followed by the open and gone by the second look can pass
where no identity is known; a create or truncate has acted on a link's target
before the second look; ancestor folders are not looked at. A caller that judges
the opened file (owner, access list) judges the descriptor, never the name
(``external_cli_protocol._private_file``: ``windows_private.private_descriptor``). The chat lease opens its own name on Windows
(``FILE_FLAG_OPEN_REPARSE_POINT``) and refuses a reparse point before it locks or
writes anything. ``O_CREAT | O_EXCL`` and ``dir_fd`` opens need no help (they
follow nothing, or are POSIX's). ``test_native_nofollow_opens`` scans the literal
spellings of ``O_NOFOLLOW`` in the add-on and holds each to those, or to code named
as POSIX-only with its reason.

Validation
----------

Run the dependency-free policy, adversarial storage and restore-chain suite::

   python3 -m unittest discover -s tests/python/angelo_agent -p test_native_checkpoint_policy.py -v
   python3 -m unittest discover -s tests/python/angelo_agent -p test_native_files_checkpoints.py -v
   python3 -m unittest discover -s tests/python/angelo_agent -p test_native_ordered_recovery.py -v
   python3 -m unittest discover -s tests/python/angelo_agent -p test_native_file_anchoring.py -v
   python3 -m unittest discover -s tests/python/angelo_agent -p test_native_recovery_acknowledgements.py -v
   python3 -m unittest discover -s tests/python/angelo_agent -p 'test_native_snapshot_*.py' -v
   python3 -m unittest discover -s tests/python/angelo_agent -p 'test_native_windows_*.py' -v
   python3 -m unittest discover -s tests/python/angelo_agent -p test_native_restored_document.py -v

``test_native_windows_anchoring.py`` drives the Windows backend on any host
through ``fake_nt_files.FakeNtApi`` (POSIX descriptors standing in for handles):
link and file refusals in the chain, links reported but never followed, 8.3
aliases, Windows-invalid names, publication/replacement/removal, placeholder
reads, ``within`` on final paths, and the file tools, restore and retention end
to end. ``test_native_windows_nt.py`` checks the binding's marshalling through
fake ntdll/kernel32 (relative opens, the OBJ_DONT_REPARSE fallback, rename/link
buffer layouts, legacy classes, directory records, error mapping). They prove the
logic, not NTFS. The stand-in keeps access rights per handle and models files
another program holds without delete sharing, so a handle that cannot read its
own attributes, or a retention that tombstones before it can delete, fails there
too. It needs ``O_PATH`` or ``O_SYMLINK`` and skips on Windows.

On Windows, ``tests/python/angelo_agent/windows_agent_checks.py ntfs``
(``windows_ntfs_checks.py``; an administrator) drives the real backend on NTFS
and on a FAT32 virtual disk, with CI's Python and inside ``Angelo.exe``: symbolic
links and junctions in the chain and as entries, a truncating open of a link, a
reparse tag no driver handles, a WOF-compressed file, 8.3 aliases, reserved and
stream names, Unicode names and case, a directory listing larger than one 64 KiB
record batch, a path of more than 400 characters with long paths off, a file held
open with and without delete sharing, an ancestor renamed under a held handle,
retention with a snapshot held open, the file tools with restore, publication,
read-only replacement and removal, and FAT32's legacy classes and refused
publication. The host suite, including these storage suites, also runs on
Windows (see "Windows validation" in ``agent_execution.rst``).

The ``test_native_snapshot_*`` suites cover segmentation (current, legacy,
compressed, truncated and corrupt files), dedup and sub-chunks, exact reassembly
and corruption detection, every crash/adoption state, verification failure,
concurrent capture and ingestion, garbage collection and compaction, automatic
retention with each protection, the 2 GiB default and unlimited settings, the
git signal against a fake ``git``, migration that deletes a full copy only after
verification, permissions, link refusal and the worker/host glue.
``test_native_snapshot_history_scaling.py`` adds the per-request contract above:
identical capture work with 10 and 1,000 stored snapshots on the POSIX, Windows
(NT stand-in) and legacy path backends, the whole-history check for a foreign
clock and after a locked check found damage, a link or junction in place of a
snapshot folder refused by the per-child walk, and lock-free maintenance that
falls back to the locked plan.

The existing ``test_blender_checkpoints.py`` must be run in an isolated native
Blender process with ``--background --factory-startup`` to verify real scene/file
restore and the unchanged original project. It signs in to nothing and calls no
provider.
``test_blender_restore_keeps_file.py`` (BACKGROUND) proves "The document after a Restore" in the compiled
app: the document open at the Restore after Restore and Undo restore (also after a Save As, and from an Untitled-era
snapshot), its relative, packed and library paths, compression, preference reads and failed opens that keep the
question, the refused script saves, Save Copy and Save Incremental, Recover Auto Save, Revert, an Untitled document,
a person's own ``recovered-*`` file and the refusal state. ``test_blender_restore_keeps_file_gui.py`` (GUI, event
simulation, Director) proves the parts that need a window: the title bar names the person's file, File > Save
shows the question and writes only on its Save, and the close-file dialog, Restart to Update's save card and the
quit prompt each save the person's file.
``test_blender_ordered_recovery.py`` additionally verifies actual native
intermediate-scene/file recovery and a 22 MiB same-filename export/safety round
trip. ``test_blender_snapshot_dedup.py`` captures real snapshots after typical
edits, lets the worker migrate and ingest them, checks each recorded hash against
the captured file and restores every point through the product operator to its
exact captured scene. Run the native suites through ``run_native_suites.py``.
All fixtures are temporary and no provider, account or user project is used.
Controller tests additionally pin default submission capture and the deferred
capture-before-approval-effects/staging ordering. UI must verify truthful scope,
unavailable restore links, and exact user-confirmation candidates in the app.
