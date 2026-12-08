.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Fab assets on demand — source integration
=========================================

The source contains a cached human Fab interface, a serialized browser owner and the
Fab branches of the existing ``angelo_library_search`` and ``angelo_library_import``
tools (toolset 53). This describes implemented source contracts, not a validated live
connection or release acceptance. Actual product-account sign-in, selected download,
native import/Undo and combined-application validation remain open gates. No build or
working-live-Fab claim follows from the offline host checks.

Fab files are not added to the public Angelo catalog or redistributed. A listing is
added from any Download row in a format Angelo reads, at most 256 MiB: a converted GLB,
FBX, ``.blend``, OBJ, glTF, USD/USDZ, or a PBR texture set. Detection, unpacking, the
sandboxed converter and texture sets are in :doc:`fab_formats`.

Cached human interface and agent tools
-------------------------------------

``fab_host`` is the shared owner behind the thin ``library_host`` facade. Registration
preloads its dependencies and captures the existing private state root. Drawing reads
bounded cached snapshots only; it performs no disk, account or browser work. Explicit
Connect, Check Sign-in, Disconnect, search and lookup commands enqueue work on the same
serialized worker. Creating a host does not open a browser. Unsupported or unavailable
owners remain unavailable, rather than acquiring a synthetic connected state.

A sign-in acknowledgement is not account proof. Connected state requires the actual
account observer and a new Session. Fresh sign-in uses an owned, visible manual browser.

The details footer (``fab_overlay_footer``) offers an action only with its whole note:
Add to scene on an asset not yet in the person's Fab library says it also adds it there,
accepting its license; Buy on Fab says the asset is paid and bought on Fab. The note wraps in reading
order beside the button into as many rows as it needs and the footer grows into the
details; where it cannot be drawn whole, the action is not offered and the panel asks to
be enlarged. A note is never clipped, elided or dropped while its action is enabled
(2.2.0: German, Dutch and Russian dropped at the 380 px width).
``test_blender_fab_notice_width`` checks every shipped language at that width with the
shipped font and catalogues. The same holds for what the person reviews: the title and
publisher (a CC BY credit) wrap whole, a version name too long for its row is shown whole
in the footer's review, and nothing Blender draws over the view (the Adjust Last Operation
HUD, a sidebar) may cover the note while the action is offered (``disclosure_gate``).

Acquisition is bound to what was reviewed: Add to scene's click carries the license, title,
author and version its note named, and the listing joins the person's Fab library only while
Fab still shows them; an agent import adds it only when its approval card said so; a person's
own import never acquires at download.

Known limit (2.2.0): if Fab changes a listing's license in the few seconds between Angelo
reading it (Fab shows it only in its Download dialog) and pressing Add to My Library on the
freshly loaded page, the add can accept the newer license; Angelo then shows the new facts
and refuses the scene import. A press-time check of the license is a 2.3.0 item (it needs a
live check on an account).

Check Sign-in closes and drains that runtime, retains the same private profile and opens
a new managed runtime before observing the account. A retained profile resumes managed
without another automatic login attempt. Every transition preserves the actual owner,
profile and runtime fences. Source and mock-owner checks do not establish Windows support.

Human public browsing may show unverified listing metadata independently of the paid
suggestion policy. Those discoveries are not selectable/import-ready and are not
agent recommendations; their kind is omitted unless actually observed. Lookup and
selection require the actual immutable item/version facts. Hit metadata binds the
runtime generation, request, item and version; changed account or request state makes
old selections unusable. The UI displays the observed license/access and exact size,
or the honest maximum when size is unknown, before Use. Current errors remain visible
when earlier results or details are retained.

The same two library tools expose ``source="fab"`` search and exact ``variant_id``
import. Agent search requires a nonempty query and an already connected Session; it
never opens a login flow or changes preferences. Fab accepts no previews, offsets,
resolution or object targets. The public Angelo and Blender sources keep their own
browsing and import contracts. Connected MCP apps keep read-level search and
edit-level, individually approved, window-only import. Headless search cannot create
a UI-owned Fab connection, and an absent Session refuses. The existing worker-library
refusal remains; no second RPC import broker is introduced.

The saved **Suggest paid assets** preference defaults to off and belongs to the
person, not the tool arguments. Off retains agent suggestions only when observed as
free or already owned; unknown access is never guessed free. On can include observed
purchase suggestions, but never buys, acquires an item or accepts terms. Turning the
preference off filters retained and in-flight agent suggestions. Public human Browse
is not a route for an agent to evade this policy.

Observed permission and immutable selection
------------------------------------------

``fab_browser_transport`` admits exact private account/listing/choice records into the
existing ``fab_provider.Session``. A current normal-download UI observation is
``download_permission``: available, terms_required or unknown. It is not proof that the
latest EULA was accepted. The observed license label remains a label; historical legal
pages grant neither current permission nor entitlement. Unknown permission refuses
without inventing a terms gate. Every preparation revalidates the current account,
access, permission and exact chosen version, including cache hits.

A Session retains at most 200 immutable metadata records for at most 20 minutes.
Search is metadata-only, at most 20 results. Human lookup retains its own explicit
selection independently of the agent paid-suggestion filter. Browser version labels
come from the actual sanitized filename; no quality, file size or ready kind is
invented from an unverified discovery. Signed URLs, credentials, raw account identity
and cache paths are not model-facing fields.

Approval captures the exact Session/item/version plus scene/controller binding.
``prepare(..., expected=selection)`` uses that original selection. Changed facts require
a fresh choice and approval. The worker retains the already computed payload size and
SHA-256 in a private frozen ``PayloadProof``; Main does not read receipts or rehash files.
The existing cache lease stays alive through preparation and the verified private payload copy.
Cache receipts detect corruption, not a publisher signature or license grant.

Stock import and native Undo
----------------------------

The Fab path uses the same ``blender_asset_commit.AssetCommit`` and the ordinary native
asset transaction: ``payload_format="glb"`` for a converted GLB, ``"blend"`` for the
converter's clean ``.blend`` of every other format (:doc:`fab_formats`). Global Undo must be
enabled and Undo Steps above zero before approval/download. The shared transaction
capabilities and begin/finish/status/close/recover/pending methods must be present;
a missing contract refuses before download or scene mutation.

The worker prepares a verified private payload copy. Main captures a fresh native
before image, then calls Blender's stock glTF importer inside that scope through
``asset_stock_import.apply_glb``, or appends the clean ``.blend`` through
``blender_asset_import.apply_item``. A texture set's material goes on the selected
editable meshes, or into the file's asset library when none is selected. The adapter checks actual new objects, packed images,
placement and provenance, and rejects executable data before native publication.
Nested Undo pushes are suppressed; a successful import publishes one native Undo step.
The original approval/scene binding and ``PreparedImport.consume`` Session/cache lease
remain in force. The stock importer runs inside the native dirty-before/restore/Undo
transaction.

On failure, native restoration must produce a checked RESTORED receipt before the
adapter claims the scene unchanged. Unknown or failed restoration keeps the exact
recovery owner and blocks another asset import. Explicit recovery queries that owner;
it never replays the import. Source-only checks and historical generic GLB imports do
not establish current dirty-preimage, rollback, single-Undo or platform acceptance.

Human and agent imports share one active owner. Cancel signals immediately, but the
exact retired job/native/cache owner is retained until the worker is terminal and
close is proved. Acquired native scopes require closed COMMITTED or RESTORED status
without recovery_required. A begin failure without a returned scope is treated as
pristine only after the native pending-owner query and original context checks succeed;
absence after an unknown native query is never proof.
Uncertain cleanup blocks new imports and retains the owner, even if the Controller
stops polling. Disconnect and unregister cannot discard that ownership.

Browser lifetime and remaining validation
-----------------------------------------

The existing serialized worker services the permanent download observer between jobs.
An idle timeout alone makes no health claim. Actual taint revokes the transport and
closes/drains that same browser owner on the same worker; cleanup failures remain
owned and visible. Main only consumes the coalesced cached failure.

Disconnect purges the authorized owned profile. Cancel purges a fresh profile
after checked cleanup. When startup stops before claiming an untouched macOS
retained lease, Angelo validates and releases the lease for a later Connect.
On Windows, cleanup preserves a kept profile if activation fails or ownership
is uncertain. Ordinary shutdown may retain the profile through
``Connection.close_normal_shutdown`` with the owner's verified account and
runtime witness. Other shutdowns follow the platform's cleanup rules. The
managed macOS browser receives ``Browser.close`` over its owned pipe. Retention
then requires passive leader and helper drain and a clean leader exit. Windows requires passive completion
of the owned browser Job. Windows authorizes an explicit Disconnect to purge a
retained profile only for the exact browser Connection of an active Session.
A normal Windows Quit uses the native ``exit_pre`` notification and that
same Session to request durable retention. Other teardown uses the cleanup
path, which keeps a retained reservation when ownership cannot be settled.

An unconfirmed sign-in is never kept, and its loss is always said (coordinator ruling, 12-01; QA 12-01: a sign-in
finished on Epic's side but not confirmed with Check Sign-in was erased under "The Fab action stopped."). Before the
first sign-in window opens, and while it is open, the Library says to press Check Sign-in before closing the Fab
window (``SIGN_IN_FIRST``, ``SIGN_IN_REQUIRED``); after Disconnect erases a kept sign-in, that hint returns (it is
read again after every close). When the window closes first, its profile is erased like any failed open and the
Library says so (``SIGN_IN_WINDOW_CLOSED``, with Sign in to Fab). A closed window is the browser's exit or, with the
browser still running, no window of it left: Linux asks X through the relay, macOS asks the window server (a
minimized, hidden or offscreen window is still there). When the recorded window goes but the browser still has
another (a federated sign-in's popup, a tab dragged out, a window Chrome opened itself), that window is followed as
the sign-in window. The private browser runs with Chrome's own sign-in off (``--allow-browser-signin=false``, on
every system), so a web Google sign-in, a Google Workspace account's in particular, never offers to move the tab into
another Chrome profile, where the sign-in would be outside Angelo's profile (QA 12-01: a Google sign-in on Epic ended
"closed" a minute in, twice). Check Sign-in acts only on the attempt the
person saw: a click whose own refresh finds the window closed does nothing, the worker never acknowledges without the
open attempt (never a fresh browser), and the hand-off checks the window is still open under the attempt's lock, a
closed one being erased and said the same way. Only the person's own Quit (Blender's ``exit_pre``, never an add-on
disable) leaves a note in the account store (``fab-sign-in-unfinished``, no content) after the open sign-in, or the
window still opening, was erased; the next launch's Library says it once (``SIGN_IN_UNFINISHED``; macOS and Linux).
When the window's existence can't be read (no answer from the display), it is never taken as closed. Erasing is always the
request's own profile, verified by identity through its lease: never a parent folder, another profile, or what was
put at its name. Check Sign-in is not run on its own while the window is open: the sign-in browser has no DevTools
channel by design, and Check Sign-in closes that window to hand the profile over, so running it on a timer would
close the window mid-sign-in.

On an upgrade from 2.1.0, Windows reopens a kept Fab profile in its original
directory after checking the private binding, both privacy registry entries,
the profile lifetime lock and Chrome's profile-lock evidence. The new managed
browser verifies the current Fab account before Angelo starts a Session.
A known cancellation before launch keeps the original profile available for a
later attempt. The first checked Quit on the new runtime records the durable
finish for later starts.

**Sign in to Fab** on an expired kept sign-in (``ACCOUNT_UNVERIFIED``) uses the
same ticketed ``library_host.fab_reconnect`` action in the Library and Preferences.
The worker starts a fresh manual sign-in after the expired connection closes
and the profile store admits a fresh allocation. A preserved profile that
needs recovery directs the user to support. Cancellation during close
prevents replacement startup, and startup observes the same cancellation through
the native launch boundary. Reconnect invalidates the old results, selection and
pending UI actions. An unproved close leaves ``cleanup_required``.
Expiry belongs to the connection generation. Public search and lookup can update their
own feedback while both reconnect controls continue to offer **Sign in to Fab**.

On macOS, Fab checks the owner, mode and ACL of each held directory before
descending or creating a child. Ancestors may be system-owned and the system
temporary directory may be sticky. The exact connection store, scratch store,
profile and download landing require owner-only access. Fab rechecks these
directories at their I/O boundaries, including before reading the profile owner
token or enabling Chrome downloads. The macOS temporary fallback uses a
per-user private directory under the system temporary root and passes the same
checks. On Windows, the landing provisions configured scratch through held
local, reparse-refusing directory handles and creates an owner-only child.

Fab reads the retained-profile registry and its last-good copy under the
existing account-store lock with bounded regular-file reads. A missing primary
may use a valid last-good copy. An unreadable registry can prevent profile
creation or purge, and purge checks both copies before removing the profile.
In the compiled macOS app, creating or claiming a fresh lease requires a native
record holding the profile directory open. Native query and registration check
the lease's device and inode against the directory they open. An existing
record for a replacement at the same name cannot satisfy that check.
The native allocator creates the leaf relative to the held scratch directory
and transfers the open descriptor to the unpublished lease, including when
native registration refuses it. Python can allocate a fallback only when native
allocation reports no directory was made. The lease holds that exact allocation
before checking the leaf ACL or creating the owner marker and lease lock. An
unreadable or refused ACL, incomplete metadata, or refused native registration
keeps Connect blocked and leaves the same lease available for Disconnect and
normal shutdown. The fresh lease becomes claimable only after the metadata
transaction exits successfully, including the close of ``connections.lock``.
An uncertain close keeps the same unpublished owner reserved. The store never
retries the old descriptor number.

Disconnect rechecks the leaf's identity and access under the store lock. An
unpublished allocation can retire only if it contains at most the marker and
lock files whose descriptors this attempt holds. Each entry must still match
its canonical name. Angelo streams directory entries and stops at the first
unexpected entry, consuming at most the two checked entries and one extra.
The final ``rmdir`` checks emptiness in the kernel after a fresh name lookup.
An occupied allocation, replacement directory or unresolved close keeps the
cleanup owner. When a fully checked lease lacks its native record, Disconnect
retries exact registration after verifying its marker and lease lock.

The attempt pins the binding file before replacing the metadata name. After
proved removal and descriptor retirement, rollback prunes any registry writes.
It then rereads the binding through the held metadata directory, matches the
row and file identity to the failed attempt, and checks the name again before
unlinking. A changed or uncertain observation preserves the binding and the
same cleanup owner for retry. The final lookup and unlink are separate system
calls, so a same-user rename can still change the name between them. Cold
resume uses the retained binding and its checked Python directory hold.

On macOS, purge opens the profile relative to the held private scratch directory
and checks the opened device and inode against the lease. It walks entries from
that descriptor, opens each child directory without following links and checks
the opened child against the observed entry before descending. It unlinks
symlinks as entries and refuses to cross filesystems. The walk preserves the
checked owner marker and lock by device and inode, including when enumeration
returns a different spelling. During the walk, Angelo looks up the canonical
names through the held profile so a replacement reached through an alternate
spelling also stops purge. A distinct file on a case-sensitive volume is
ordinary profile content. Angelo checks each reserved entry again just before
unlinking it. The lookup and unlink are separate system calls.
Recursive traversal stays on the opened descriptors even if names change. For
each nested directory and the profile root, the final ``rmdir`` uses the name
relative to the held parent after a fresh identity check. These are separate
system calls. If a name changes between them, ``rmdir`` can remove an empty
directory occupying that name at the time of the call. A refusal keeps the
cleanup binding and lease reserved. The same in-process lease can retry a
partial purge, using its held lock and tracking which lease entries it already
unlinked.

When tree removal reports success, Angelo verifies the original device and inode
against the Python hold and any native record before retiring them. The original
name must be absent. A zero link count establishes unlinking. With a nonzero
link count, Angelo requires two matching absolute ``F_GETPATH`` results and
observes that the returned name is absent. This is a filesystem observation.
The lookup API specifies how to get a descriptor's path and leaves its behavior
after rename or removal unspecified. A live moved directory, a replacement at
the original name or an unproved descriptor observation keeps the cleanup
binding reserved. An uncertain close keeps the lease reserved and discards the
old descriptor number from that ownership record. The operating system may
assign the number to another resource, which the old record never inspects or
closes.
After proved removal and retirement, a failed registry write leaves the exact
lease available for Disconnect to retry. The retry rereads the copies under the
store lock, removes only that profile's entries and retires the binding after
both updates. macOS binding and registry writes use the held metadata directory.

Windows retains its pinned store ancestors through the shared registry replace.
After confirmed release of the profile root, Disconnect can retry retention
publication failure only when the failure is known to have occurred before
replacement and closure of the metadata handles was proved. Under the store
lock, Angelo matches the exact cleanup binding and compares the reopened
directory's volume, file ID and owner SID to the originals. It verifies the
owner marker's original file identity and token, reacquires the lifetime lock
by its original file identity, and checks for browser use before purging.
Uncertain native metadata outcomes leave the owner reserved. After proved
removal, a registry write failure also keeps the exact lease and cleanup binding
for a same-owner Disconnect retry.

On macOS, a positive spawn pin is required before browser startup can succeed.
Only the pinned leader, Angelo's own unreaped child, can receive a cleanup
signal. After a failed startup observation, cleanup can recheck that exact child
within a bounded deadline for purge only. A positively identified exited child
stays unreaped through passive helper and profile-use checks. A verified drain
allows Angelo to reap that child. Angelo waits for helpers with proved kernel
identities and for unproved processes from the browser bundle that started no
earlier than the leader and name the profile in an exact flag. An unproved
candidate blocks drain if it is tracked, belongs to the leader's process group
or names the profile. Unrelated Chrome instances with readable identities and
arguments are ignored. Unreadable process facts cannot establish absence.
An earlier process outside tracked
lineages and the leader's group can be excluded during drain when its kernel
facts are stable and readable arguments do not identify the profile. Empty
argument observations are unknown. A confirmed zombie cannot write.
If the bounded drain cannot prove all relevant processes have exited, Angelo
keeps the profile for Disconnect.

Focused host fixtures exercise source boundaries, selection and cancellation rules,
the two-phase human/agent path, idle ownership and exact schemas with stand-ins. They
are not live account/download, native effects, native UI pixels or conversational
model evidence. The compiled macOS retirement fixture records the fixture roots'
filesystem types and the held descriptors' link counts and path lookup outcomes.
It refuses leaf ACL validation after real native allocation and checks Connect,
claim, repeated Disconnect, shutdown cleanup, and an ordinary subsequent Connect
with a stand-in at browser startup. An empty replacement directory and a file
in the original allocation survive refused cleanup. The worker injects marker,
lock and binding failures, a connections-lock close error with descriptor reuse,
and a binding replacement after profile retirement and registry pruning. It
checks that the first unexpected entry ends inspection of a populated allocation.
In a ``WITH_GTESTS`` binary it also forces registration refusal after native allocation
and verifies the exact allocation reaches Disconnect. The existing uncertain-close
fixture verifies that retirement retry leaves the reused descriptor alone. The
purge fixture records whether the volume resolves alternate reserved spellings
as aliases or distinct names and checks that replaced entries survive refusal.
APFS acceptance requires a complete successful receipt on APFS from the candidate
binary with matching bundled add-on sources. The separate synthetic native-UI fixture can verify registered
controls without making its controlled replies a production backend. Actual account,
selected physical download, all exposed Blender effects, GLB Undo/recovery,
supported-platform checks and final combined-application validation remain required.

Linux
-----

Linux (from 2.2.0) runs the macOS owners: ``BrowserProcess``, ``ProfileStore``/``ProfileLease`` and
``Landing``/``CompletedFile``, with the same private profile, lock, binding, landing and drain contracts. Only the
facts underneath are Linux's own, behind the same functions (``fab_browser_platform``). The break-it review's round 1
(c94a347ac13) findings are closed as noted.

* **Which Chrome.** ``fab_browser_linux.chrome_program``: Google Chrome (``/opt/google/chrome/chrome``) or a
  distribution's Chromium (``/usr/lib/chromium``, ``/usr/lib64/chromium-browser``, ``/usr/lib64/chromium``,
  ``/usr/lib/chromium-browser``), only as a real ELF program file that root owns, in folders only root may write;
  never a launcher script, a program link, ``PATH`` or a folder the environment names. A link along the folder counts
  only when root owns it (an ostree system's ``/opt`` → ``/var/opt``) and resolves to the real folder. Snap and Flatpak
  browsers are not used: their confinement moves the process and profile out of reach of these checks.
* **Admitted when verified (macOS and Linux).** Once an agent script has run, C's ``may_run`` starts only installed,
  ``PATH`` or vouched programs, as they were when a script first ran: Chrome is none of the first two, and a vouch
  cannot follow an in-place update (C keeps the facts it captured), so 2.1.0 on macOS failed with START_FAILED after
  any script and a vouch would fail after every Keystone update. ``fab_browser_process.program_admitted`` also admits
  the program verified at that moment for what no script can produce: Google's code signature on macOS
  (``fab_browser_signature``: the whole application, nested code included, strictly, against
  ``anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV"``), the root-only installation on Linux. Chrome
  is never vouched. A Chrome failing its signature is refused before anything starts, and Fab says "Google Chrome's
  signature couldn't be verified. Reinstall Google Chrome, then try again." (``CHROME_UNVERIFIED``).
  A leader that fails its running check is SIGKILLed at once (Angelo's own unreaped child), then drained and reaped
  like any close, in both modes; the refusal stays the reason shown.
  The version floor (no older than the Chrome installed when Angelo started, or the newest verified since) is compared
  with the version the validated signature seals (``kSecCodeInfoPList``), on the static code and again on the running
  leader, never with an Info.plist read again by path.
  **What this covers:** a program swapped before the browser starts, and a leader that isn't what was checked. A
  writer present during the session (one that swaps a helper or a framework after the leader started) is outside
  it: Chrome's helpers are not re-verified as they start.
  **Agent scripts:** a confined script that rebinds this state (the floor, ``REQUIREMENT``, the Chromium record or
  ``program_admitted``) gets it put back when it ends, by C's namespace journal ("a module's namespace is as the
  region found it, data included", doc/angelo/script_confinement.rst); while it runs, the rebinding is live, as for
  every Python-held gate (the documented residual "Angelo's own running state"). Pinned by
  ``test_native_script_confinement`` and ``test_blender_confinement_attacks`` (``rebind_fab_admission``).
* **Chromium on macOS: trusted as it was when Angelo started.** Google Chrome (``/Applications/Google Chrome.app``)
  keeps priority; without it Fab uses ``/Applications/Chromium.app``. The trust differs, and this is the difference:
  Chrome is trusted by Google's signature, whatever happened to it since Angelo started, while Chromium has no
  publisher signature to check, so it is trusted only as it was when Angelo started, before any script could run.
  The common builds (chromium.org's snapshots; Homebrew's ``chromium`` cask is disabled since 2026-09-01) carry only
  the linker's ad hoc signature, with no seal over the bundle (``Sealed Resources=none``; probed: snapshot 1755459,
  652 entries, 378 MB), so no seal is asked for. ``fab_host.register`` records it then
  (``fab_browser_signature.remember_chromium``; not in a worker Blender): in C through ``owned_paths.vouch_program``
  (``may_run`` while unchanged), and in Python the whole bundle's ``fab_browser_verdict.bundle_snapshot`` (every
  entry's type, mode, device, inode, size, modification and change times and a link's target, read with ``lstat``,
  never through a link) and each architecture's code hash of its executable. A write changes the change time, which
  only the kernel sets, and a replaced file has another inode, so an equal snapshot means nothing was written, added,
  removed, moved or replaced, provided every time had left its volume's clock step when it was recorded
  (``change_clock.settled``: APFS stamps fine-grained times; a bundle still in its step is not recorded). It is never
  re-recorded later in the process. Every start (``fab_browser_launch.program_refusal`` → ``chromium_refusal``) admits
  Chromium only while C still admits it and its snapshot equals the record (about 10 ms for the snapshot's bundle,
  against hashing 378 MB); Google's signature route never admits it. After the start, the running leader must carry
  a recorded code hash (``running_signed`` with ``running_requirement``). So any update, reinstall or rewrite after
  Angelo started refuses Chromium until Angelo restarts, and a script can never make or change the Chromium Fab
  starts. Refusals: "Chromium changed after Angelo started. Restart Angelo to use it with Fab."
  (``CHROMIUM_CHANGED``), "Chromium was installed after Angelo started. Restart Angelo to use it with Fab."
  (``CHROMIUM_NOT_RECORDED``), and "This Chromium has no code signature, so Fab can't confirm what runs. Use Google
  Chrome with Fab." (``CHROMIUM_UNVERIFIED``: an executable with no code signature at all, so what runs can't be
  pinned). **Limit:** the running check pins Chromium's executable only (a stub that loads its framework), and
  Chromium asks for no library validation, so a framework or helper swapped while it runs is outside the check;
  before it starts, the snapshot covers every file.
* **Chrome's full check, reused (macOS).** The full check hashes Chrome's whole bundle (about 3.7 s, the same first
  in a process or repeated: measured on Mac 1, Chrome 158.0.8127.37), and it was paid at every start after an agent script.
  ``fab_browser_verdict`` keeps a passing verdict while the bundle's snapshot is unchanged (taken settled before the
  check and equal after it), only for a Chrome signed for the hardened runtime with library validation (Chrome's
  code directory flags ``kill,restrict,library-validation,runtime``), and after a start that used it the running leader
  must show both too (``running_signed(..., hardened=True)``), or it is refused and the verdict dropped. The check
  runs ahead in the background after each agent script (``after_scripts`` around ``BlenderExecutor``'s run), in
  Angelo's windowed process only, and only when the bundle changed; before the first script none is needed (C's
  ``may_run`` admits Chrome then). A start waits for a background check in progress rather than repeating it.
* **Process facts.** ``/proc``, not ``ps`` (which truncates a program to 15 bytes): the real user, parent, group,
  start time in clock ticks and the program file, only while ``/proc`` is Angelo's own PID namespace
  (``/proc/self`` is Angelo's PID). Arguments come from ``/proc/PID/cmdline``, joined as macOS joins ``ps``'s
  (Chromium may rewrite its process title into one string). No other process's environment is read.
* **Ownership (macOS and Linux): kernel facts, never an environment entry or an argument.** Two proofs only. The
  leader is pinned at spawn (``ProcessOwner.pin_spawned``: Angelo's own unreaped child, in its own group, running a
  program of the bundle or installation, whose PID cannot be reused before Angelo reaps it). A helper is proved by
  kernel parentage: its parent is proved in the same inspection, it started no earlier, and it runs a program of the
  same bundle or installation. A proved identity stays proved after reparenting; on Linux an exec in place (same PID
  and start) is the same process, judged by its new program. Before 2.2.0 an ``ANGELO_FAB_PROCESS_OWNER`` marker in
  the browser's environment also proved: anything running as the person can copy an environment entry into another
  process, and ``ps eww`` printed the environment after the arguments, so argument text could match it too
  (review MUST 3). No marker is given to the browser now and none proves anything; macOS 26 shows no other process's
  environment anyway. An argument is a claim, never a proof: a program of the bundle or installation that started no
  earlier than the pinned leader and names the private profile in an exact ``--flag=PROFILE[/...]`` argument, but
  that nothing proves, is only waited for (``_waited_by_argument``): never signaled and no reason to refuse; the
  drain ends once it exits by itself, else ``HELPERS_SURVIVED``. On Linux that is Chrome's crashpad handler, which
  Chrome detaches from its parent before Angelo can see it and which names the profile (its database is there); on
  macOS Chrome 158's handler names no profile (below), so it is neither waited for nor signaled. Any other unproved
  process in the leader's group, or naming the profile, refuses the drain (the profile is kept for Disconnect).
  Linux inspects only the leader's group, pinned identities, the installation's programs naming the profile and their
  descendants, so the person's own Chrome is never counted or signaled, and a readable program from outside the
  installation (anything the browser launched) is foreign: never proved, never signaled, never a reason to refuse.
  Signal authority: macOS signals only the pinned leader (its signal can't be tied to an inspected helper instance).
  Linux signals the leader through ``fab_browser_linux.signal_exact`` (a pidfd checked against its start; by PID
  only where the kernel has no pidfd at all, Rocky 8's 4.18, as Angelo's own unreaped child whose PID the kernel
  cannot reuse). A Linux helper is signaled only through a pidfd opened while its parent was a live anchor of the same
  inspection: the leader, or a helper whose held pidfd still reaches its process; the parent is checked again after
  the helper's row was read with its descriptor held, and at delivery the helper must still run a readable program
  of the installation. Identities remembered from an earlier pass, helpers under a helper without a pidfd, and any
  helper when the pidfd can't be opened or signaled through are only waited for, the cleanup owner kept if they
  stay; every drain ending closes the descriptors. Before 2.2.0 a missing pidfd fell back to a bare PID signal for
  every process, and a remembered row could later be given a descriptor (reviews MUST 2). A process that released
  its memory on its way out counts as a zombie. macOS facts are the kernel's (``fab_browser_macos_procs``:
  ``proc_pidpath`` and the start from ``PROC_PIDTBSDINFO``, wall-clock microseconds), never ``ps``'s argv[0], which a
  process picks, or its one-second local time.
  Measured on Mac 1 with the earlier implementation (macOS 26.3, Chrome 158, 08b2ff44638, leader frozen with SIGSTOP
  before the close; evidence of the drain's timing, not of the rules above): the drain
  ended in 4.15 s, signaling only the spawn-pinned leader and its own descendants (SIGTERM at 2.1 s, the leader's
  SIGKILL at 4.1 s); Chrome's crashpad handler (reparented to launchd, its own group, not naming the profile) was
  neither waited for nor signaled and exited by itself 0.13 s after the leader's SIGKILL. In an isolated HOME with no
  login keychain Chrome's first navigation takes 15 s (Fab's call limit), 0.2-1 s with ``--use-mock-keychain``: a
  test-setup artifact, not a product delay.
* **Known limit on macOS: Chrome's crash reports.** Chrome on macOS keeps its crash database in the person's own
  ``~/Library/Application Support/Google/Chrome/Crashpad``, whatever ``--user-data-dir`` says, so a crash of Fab's
  browser is recorded there and handled by the person's own Chrome crash settings. Measured on Mac 1 (Chrome 158): the
  handler's ``--database`` was that folder with no switch, with ``--crash-dumps-dir`` and with
  ``--disable-crash-reporter``; no Chrome switch moves it. Linux keeps them in the private profile
  (``BREAKPAD_DUMP_LOCATION``). ``CFFIXED_USER_HOME`` would move it, but it also moves Chrome's keychain lookups, which
  hold the kept sign-in's encryption key, so it is not used.
* **Private folders, proved before anything is made (review MUST 1 and 2).** The profile store's connection and
  scratch folders and every profile are held by ``private_io.fab_directory``: the path is walked from the root a held
  directory at a time, each missing level is made inside its proved parent (``mkdir`` with ``dir_fd``, then opened
  without following links), a ``..`` anywhere is refused, and a refused path makes nothing. Before 2.2.0
  ``scratch_root()`` made its folder (``mkdir`` with parents) before Fab checked it, following a link another user
  planted in a shared XDG state location. Every level must be the person's or the system's and writable by no one
  else, or sticky (``/tmp``), whose next level is then the person's own. A link is followed only where only the
  person or the system could have made it (macOS's ``/var``, an ostree system's ``/home`` -> ``var/home``, a home an
  administrator moved), its target walked by the same rules, never inside a shared sticky folder (a link's owner
  does not show who put its name there), and never at the Fab folder itself, which stays the actual directory for
  its whole life; before 2.2.0 any link refused. Every lease, fresh or resumed after a restart, records its exact
  folder in C's Fab registry, the same on macOS and Linux (``own_fab_directory``: the open directory of that
  identity, one checked native call taken under the lease's lock), which Angelo's recovery record and the folder's
  retirement check; retirement is by identity after removal on every path (purge, unpublished rollback), Linux
  proving removal by the held descriptor's zero link count, and a native allocation that fails after making its
  folder removes it again. A kept profile's holds (Python's and C's) end with its lease, so another Angelo may purge
  it; a resume takes both again only after its lock (reviews MUST 1). On Linux the person's own
  private group may write a level (umask 002 desktops such as Ubuntu make ``~/.local/state`` group-writable): their
  primary group, named as they are, with no other supplementary member and no other account's primary group; an
  account directory that cannot list the person (SSSD without enumeration) vouches for no one. The scratch folder is
  ``<data folder>/scratch``, else ``/tmp/angelo-fab-scratch-<uid>`` (``/private/tmp`` on macOS).
* **Owner-only where Fab keeps state.** The connection folder, the scratch folder and each profile must give the
  group and others nothing (``mode & 0o077 == 0``), checked at store open, allocation, resume, every lease validation
  and the browser's claim; an existing ``0755`` store refuses (``PROFILE_METADATA_UNSAFE`` / ``PROFILE_ROOT_UNSAFE``).
  Nothing else may grant access: on macOS no ``allow`` entry in a folder's ACL may name anyone but the person,
  inherited or not (``fab_browser_privacy``); on Linux no named user or group in a level's POSIX access ACL may write
  (``private_io.linux_foreign_write``), and at the leaf the mode is the whole answer, since a folder's group bits are
  its ACL's mask, which bounds every named entry. A file inside an owner-only folder is out of everyone else's reach
  whatever its own entries say.
* **A failed open is cleaned up at once.** When opening fails, the host closes the failure's exact partial owner right
  away on its worker (``fab_host_state.closed_now``), the same close Disconnect runs, so nothing kept changes. Fab then
  shows the failure and the next Search runs. Before 2.2.0 every such owner waited for Disconnect, so a failure before
  the browser even started left "Fab could not finish disconnecting" and refused Search until Disconnect in
  Preferences. An owner whose close is unproved is still kept for Disconnect. The same holds for a sign-in window
  whose foreground proof fails, and on every system; on Windows a profile that needs recovery
  (``PROFILE_RECOVERY_REQUIRED``) is still kept for its own recovery path. The sign-in window opens Fab's home page
  (``fab_browser_launch.SIGN_IN_PAGE``) on every system: the person clicks Sign in on Fab's page, signs in, then
  presses Check Sign-in in Angelo while that window is still open. Opening Fab's sign-in page directly (fab.com/login,
  2.2.0 audit FB-2) lost every sign-in in QA (12-01): the window closed as the sign-in finished.
* **A failed open keeps a kept sign-in when nothing opened the profile.** ``ProfileLease.close_for`` releases only
  Angelo's lock, leaving the binding retained, when the lease resumed a retained profile, the browser never even
  attempted its spawn (``BrowserProcess._spawn_attempted``, set just before ``posix_spawn``; only a failed
  constructor is in that state, so Disconnect of an open browser still erases), Chrome never locked the profile (no
  ``Singleton`` entry) and the lease still validates. Any failure after a spawn attempt erases, as before.
* **A reopen that never took the lock hands out no owner.** ``ProfileStore._resume`` raises
  ``PROFILE_REOPEN_INCOMPLETE`` without an owner when the lease failed before holding its lock (another holder, a
  transient ``EMFILE``): Angelo holds nothing, so the host's immediate cleanup can never erase the kept profile.
* **Known limits of the macOS facts.** Starts are the kernel's wall-clock time: a clock stepped backwards between a
  leader and its helper refuses the drain (fail-closed). A starved profile check counts only this thread's CPU, so a
  slow ``ps`` child also reads as starved and is re-run, never admitted.
* **A starved profile check runs again.** The profile's in-use check gives each pass 3 seconds. A pass that runs out of
  time while its thread used under a quarter of that time on the CPU was waiting for Python's lock behind a long
  main-thread frame or script, so it runs again, at most twice (``fab_browser_profile._starved``; measured on the Fab
  QA machine: 3.16 s wall, 0.07 s CPU). A pass that did use the CPU, and any other refusal, still refuses.
* **The first failure stays the cause.** When opening fails and the cleanup after it cannot be proved, the error keeps
  the first failure's code (``TIMEOUT``, a start refusal, ``START_FAILED``), carries the cleanup's as
  ``cleanup_code``/``cleanup_reason``, and keeps the owner the host must still clean up
  (``fab_browser_cause.kept_cause``: ``BrowserProcess.__init__``, ``Connection.__init__``,
  ``_open_profile_connection``). Published 2.1.0 on macOS 26 showed a start ``TIMEOUT`` only as the drain's refusal.
* **What the browser may start.** Its ``PATH`` is its own root-owned installation folder: it finds no ``xdg-open``,
  ``xdg-email`` or other helper, so it starts no external handler (mailto, a custom scheme, opening a download) and no
  program from a folder the person or a script can write.
* **Window proof.** Manual sign-in needs the one owned window in front, as on macOS. ``fab_browser_x11`` speaks the
  X protocol itself (no X library): the X server's own record of which process made a window (X-Resource
  ``QueryClientIds``), the window manager's managed and active windows and a pager activation request (EWMH). Only a
  local display is used, and only when its abstract name (``@/tmp/.X11-unix/X<n>``, which libxcb tries first and
  which anyone could claim) and its socket in the root-owned ``/tmp/.X11-unix`` are served by the same process of root
  or this user (``SO_PEERCRED``), and when the server records Angelo's own connection with Angelo's PID (the server's
  PIDs are then Angelo's namespace). The authority file (``XAUTHORITY``, else ``~/.Xauthority``) is opened without
  following a link and without blocking, and must be this user's own regular file of at most 64 KiB, else the display
  refuses (``AUTHORITY_UNSAFE``): before 2.2.0 a FIFO planted at a stale authority path held the Fab worker in
  ``open`` (review MUST 4). The browser never reads that path and never holds the cookie: it reaches the display
  only through Angelo's relay (``fab_browser_x11_relay``), a display of Angelo's own bound in the abstract namespace
  (``:<n>``; a bound abstract name can't be taken by anyone else, and it ends with Angelo's process), with
  ``XAUTHORITY`` naming a file in its private profile that never exists. Only this user's processes may connect
  (``SO_PEERCRED`` on the accepted socket). For each connection the relay connects to the session's display, checks
  that this very socket's peer is the X server proved when the browser started, and only then sends the setup with
  the session's cookie in place of whatever the browser sent; then it forwards bytes and their descriptors
  (``SCM_RIGHTS``: MIT-SHM and DRI3) both ways unchanged. A connection that reaches any other server gets nothing:
  the browser's connection is closed and the start or sign-in ends with ``DISPLAY_CHANGED`` ("the display changed
  while Fab was opening"), its leader killed. Before 2.2.0 Chrome got the display's name and a copy of its cookie,
  and if the proved server restarted between Angelo's checks and Chrome's own connection, another local account could
  answer at the vacant abstract name and receive that cookie, which a restarted server could still honour (review
  d15df002ae7 MUST 3). The X server records Angelo as the client of the relayed connections, so the window proof asks
  the relay: each connection's resource range from the server's setup reply and the browser process the kernel names
  at its end, the same fact the server's own X-Resource PID comes from. The relay's display follows the browser: it
  is closed once the browser is drained. During the sign-in wait the proved window is looked up on the display the
  browser was started for, and a window manager list being rebuilt is unknown, never "closed". Keeping the managed browser behind the editor and bringing it forward for a listing find its windows the same
  way, through its relay, and the editor's as Angelo's own windows that are none of the relay's (audit #293: both
  looked windows up by the browser's raw PID and moved nothing once the relay was in place). A display naming a
  screen (``:0.1``) is read on that screen's root, and the relay gives Chrome the same screen. Measured on Ubuntu 24.04 with
  Chrome 158 (``fab_linux_relay_bench.py``, 10 alternating rounds each on Xvfb and on sway's XWayland): page loads,
  grid image decoding and scroll frame pacing (16.7 ms median, 16.8 ms p95) match Chrome given the display directly;
  the relay costs about 0.1 s of CPU per browser session. Chrome gets the relay's ``DISPLAY`` only for such a display, and runs on X11 then,
  which in a Wayland session is XWayland (``--ozone-platform=x11``). ``WAYLAND_DISPLAY`` only for an actual socket of
  this user's in a folder whose whole path is proved and owner-only (``XDG_RUNTIME_DIR`` for a socket name, the
  socket's own folder for an absolute one), and ``XDG_RUNTIME_DIR`` only when it passes the same check by itself. Without a verified display (Wayland without XWayland, a display missing its
  abstract name), or with a window manager that does not publish its windows and the active one (weston), manual
  sign-in refuses and Fab says it is not available on this platform; managed browsing of a profile already signed in
  still works. Typed text in an XWayland window can be observed by other X programs of the same user, which the
  design already places out of scope.
* **Normal quit.** SIGTERM to the leader is Chrome's own clean shutdown on Linux (exit 0 within 0.1 s, every helper
  gone). The leader is Angelo's unreaped child, so its PID cannot name another process. Retention still needs exit 0
  and a complete helper drain.
* **Profile isolation.** Cookies and saved data stay in the private profile (``--password-store=basic``), never in
  the person's desktop keyring. Basic means Chrome's fixed key: at rest they are effectively plain text, protected
  only by the profile's 0700 folder. The disk cache (``--disk-cache-dir``) and the crash database
  (``BREAKPAD_DUMP_LOCATION``; Chrome otherwise uses the person's own ``~/.config/google-chrome/Crash Reports``) are
  inside the profile. The browser reaches no session bus (``DBUS_SESSION_BUS_ADDRESS=disabled:``). Like Chrome on
  macOS with the shared Keychain, it still reads and writes the person's NSS database ``~/.pki/nssdb`` (certificate
  authorities and client certificates the person installed); nothing else persistent leaves the profile.
* **Placement.** Behind Angelo and in front for a listing use the same X11 facts; Angelo as a native Wayland window
  has no X window to bring forward, so the browser then stays where the compositor put it.
* **Availability limits (all fail closed).** Where unprivileged user namespaces are off, Chrome falls back to its
  setuid sandbox, whose helpers the kernel makes unreadable: a drain cannot prove them and keeps the profile (Fab then
  needs attention); the namespace sandbox is the default on Ubuntu (with its Chrome AppArmor profile), Debian, Fedora
  and RHEL-family systems. 8192 of this user's processes and 128 browser processes are the inspection limits.

* **Stated limits for 2.2.0 (release coordinator ruling, 12-01; review 16549a8fe9b MUST 5-10, follow-up in the
  next release).** Each needs a restart race, another display server taking over, or a stalled descriptor, never
  ordinary use. Apart from the exceptions named next, each fails closed: the browser is refused or closed and the
  Library shows its normal Check Sign-in / try again path, never forwarding to an unproved process or a stale
  display, never acting on another program's window. Where a cleanup itself can't be proved, Fab needs attention
  (Disconnect, or a restart) before the next sign-in. The exceptions, stated limits by the coordinator's rulings
  (12-01) rather than closed: the compiled allocator's rollback by name (MUST 5); two live X servers sharing one
  listener (MUST 7); the X11 dispatch interval (MUST 9); the instant between the relay's gate check and the writes of
  one received chunk; a listener swapped and swapped back between a ``connect`` and its check (both need a same-user
  process or the compositor acting within microseconds); and, on kernels without ``SO_PEERPIDFD``, a
  connector's PID reused while its connection waits in the queue or within one clock tick of the accept (it needs
  the connector to exit and an admitted browser process to take its PID in that time). On X11 a same-user process
  can already reach the display directly, and refusing on kernels without ``SO_PEERPIDFD`` would break Fab for every
  user of those systems.

  - *Profile allocation rollback* (MUST 5): when the compiled rollback itself fails, Python never adopts or removes
    what is at that name (it may be a replacement): the owner is kept and Fab needs attention until Angelo restarts.
    The compiled rollback itself removes by name, in the instant after its own ``mkdirat`` in Angelo's owner-only
    Fab scratch folder, and only an empty folder (``rmdir``).
  - *Leader program* (MUST 6): the leader is pinned only as the exact program Angelo launched (Linux); one that ran
    another installed program before the first read refuses the start (``START_FAILED``). The relay forwards nothing
    until that pin is decided, then only for the pinned leader or processes below it running its installation's
    programs: checked when a connection arrives, again (as the same process: PID, start and program) right before
    its setup goes upstream, and while it runs: the vetter reads every live stream's process in one pass, then waits
    0.5 s. The connecting process must have started before its connection was accepted, and its proof is read again
    right before the setup is sent; where the kernel gives the connector's own identity (``SO_PEERPIDFD``, Linux
    6.5+) it must be the process the credentials name, at admission, right before the setup and while the stream
    runs; a failed lookup on such a kernel refuses the connection. One gate on the stream's proof and the display's
    refusal is checked just before the setup and its reply are sent, and before each chunk read from the socket is
    forwarded (a chunk can span several X11 messages and socket writes). A stream
    that no longer passes, even mid-setup, gets no range and loses both directions. A refused pin or
    a failed start closes the relay (listener, sentinel and every stream) before any drain; the relay admits nothing
    until its vetter runs. The limits: a process change is seen at the next pass (0.5 s plus one pass); a refusal
    that lands between the gate's check and the writes of one received chunk lets that chunk through (the gate is
    checked once per chunk read from the socket, which can hold several X11 messages and can take more than one
    socket write); and on kernels without ``SO_PEERPIDFD`` (Debian 12, RHEL 9) the
    connector is known by its PID only: if it exits while its connection waits in the queue and an admitted process
    of the browser takes that PID before the accept is timed (or within one clock tick after), the two are not told
    apart.
  - *X server generation* (MUST 7): the sentinel interns an atom only its server generation knows; each of Angelo's
    own window connections (presence, foreground, activation, placement) proves it before its first window query, a
    server that answers without it latches ``DISPLAY_CHANGED``, and the sentinel's hang-up is seen even behind queued
    data. A latch ends every relayed connection at once. The limit: the browser's own relayed connections are proved
    by the listener's credentials and the live sentinel, not by that atom (it would shift the X sequence numbers the
    browser expects), so this fails closed except in a configuration with two live X servers sharing one listener,
    which no supported desktop runs. A relay starts only with a provable listening socket file; one replaced since
    then refuses every new setup, and the generation check (every vetter pass, and the one made before a sign-in is
    kept) latches ``DISPLAY_CHANGED`` and ends every stream. The stated limit (coordinator ruling): a listener swapped
    and swapped back between a ``connect`` and that check is not seen, so a replacement could receive that one
    connection's setup.
  - *Cause codes* (MUST 8): a display that disappears during a clean drain can be reported as an unproved drain
    instead of ``DISPLAY_CHANGED``; the browser is still closed and the profile kept for Disconnect.
  - *Resource bases and window replies* (MUST 9): a range names the browser only while its upstream connection is
    open (a hang-up is seen behind unread replies) and the relay has latched no change; activation re-reads the
    window's owner on its own connection right before the event; ``BadWindow`` means "gone" only for that very
    ``GetWindowAttributes`` (sequence, opcode, window). The limit (coordinator ruling 12-01): X11 has no atomic
    dispatch, so between that last owner check and the window manager acting on the request, the window's ID could
    in principle name another window. That needs the owning client to disconnect and its exact ID to be reused
    within microseconds, and the worst outcome is the window manager focusing another window, with no input or data
    sent to it. Skipping activation instead would break keeping the browser behind Angelo, bringing it forward for a
    listing, and the sign-in window's foreground check.
  - *Relay bookkeeping* (MUST 10): the setup deadline starts in the worker. Every socket stays tracked until its
    own close is proved, each closed independently, except a sentinel whose construction failed (the relay, and so
    the browser start, fails then), a connection accepted in the instant ``disable`` runs, and one refused before it
    is tracked: their close is attempted at once, none is forwarded anywhere, and one whose close fails has no owner
    to retry it (it ends with Angelo's process). A tracked one that won't close keeps the relay as the browser's
    owner, so Fab needs attention (Disconnect, or a restart) before the next sign-in.
  - *Unfinished sign-in note*: when the first erasure of a Quit-cancelled start fails and a later retry succeeds,
    the next launch says nothing; the sign-in is still erased, never kept.
  - *Chrome removed after a failed start*: cleaning up a failed start's private profile first checks that no Chrome
    is using it, which needs a supported Google Chrome or Chromium installed. If neither is (removed in between),
    that cleanup and Disconnect are refused (``CHROME_REQUIRED``) and the profile is kept; it fails closed. Restoring
    Chrome and pressing Disconnect in the same Angelo session completes the cleanup, and Fab connects again. After a
    restart first, the profile's record can stay pending: Fab then refuses to connect (``PROFILE_RECOVERY_REQUIRED``)
    and the Library directs the person to support, and the profile folder stays in Angelo's private scratch.
  - *Session end* (2.2.0 known issue, maintainer ruling 12-02): Fab does not act on the operating system's notice
    that it is shutting down, restarting or ending the session. The browser and Angelo are then ended together, not
    through Angelo's Quit, so the clean-quit proof a kept sign-in needs is missing and the profile is erased: the
    person signs in again. Seen on Linux (a shutdown while connected, 12-02); macOS and Windows were not tested and,
    by the code, may do the same (Windows' GHOST handles no ``WM_QUERYENDSESSION``; macOS logout also quits the
    browser itself). It fails toward privacy: nothing is kept that was not proved clean. Quitting Angelo first keeps
    the sign-in. The fix, Fab's ordinary close (``close_normal_shutdown``) on each platform's session-end notice, is
    planned for 2.3.0.

The converter child runs without a sandbox on Linux, as on Windows (:doc:`fab_formats`).

Evidence (2026-11-26): ``tests/python/angelo_agent/fab_linux_live.py`` (connect signed out, search, manual
window proof, graceful hand-off to a managed browser, purge; and the selected download's file owners on a public
glTF sample) passed with no leftover process or profile on Ubuntu 24.04 and Rocky 9 (Google Chrome 158) and Debian
12 (Chromium 156) under X11 with openbox, and under GNOME's mutter 46 and sway 1.7 Wayland sessions through XWayland;
again after the round-1 fixes on Ubuntu 24.04 and Debian 12. Host tests: ``test_native_fab_linux_owners.py``,
``test_native_fab_linux_x11.py`` (a stand-in X server, and real abstract and filesystem sockets on Linux),
``test_native_fab_linux_x11_relay.py`` (the relay against stand-in servers: cookie, refusal, descriptors), and the
POSIX owner suites, which run on Linux with macOS's stand-in process facts (``fab_posix_facts.py``). The in-app run
with a signed-in account (download, convert, import, Undo) is ``fab_linux_gui_live.py`` on the Fab QA machine.
