.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Releasing Angelo
****************

The release procedure for both platforms. Steps marked [Credentials] need the
release's own certificates, keys and accounts; everything else runs from the
repository, and every step has a dry run (`Rehearsals`_).

One release is one commit, tagged ``v<version>``, built on both platforms. The
tools take certificate names, profile names and key resource names only; none
reads, prints or stores a password, private key or token, and none has a
built-in default for one: a missing setting stops the tool with a message that
names it.

================================================  ==========================================================
Tool                                              Does
================================================  ==========================================================
``scripts/angelo/sign_notarize_macos.py``         Stage, check, sign inside out, verify, launch-check, styled
                                                  disk image, sign, notarize, staple, validate (macOS).
``scripts/angelo/macho.py``, ``dmg_macos.py``     Mach-O inventory; the disk image and its stored window.
``scripts/angelo/sign_windows.ps1``               Authenticode with a Cloud KMS key or Azure Artifact
                                                  Signing: preflight, sign, verify, verify the MSI's
                                                  contents (Windows).
``scripts/angelo/windows_sign_staging.cmake``     CPack hook that signs what CPack is about to pack.
``scripts/angelo/build_release_windows.ps1``      ``-Sign``: preflight first, signing inside cpack, then the
                                                  MSI signed and checked file by file.
``scripts/angelo/sign_update_feed.py``            ``add-key`` (trust the KMS key), ``build``, ``sign``,
                                                  ``verify`` the update feed.
``scripts/angelo/make_update_delta.py``           The macOS update delta from the previous release's disk
                                                  image to this one's, checked by rebuilding the new app.
``scripts/angelo/publish_installers.py``          Upload the installers, each one's ``.sha256`` and
                                                  ``SHA256SUMS`` to the downloads bucket, then verify the public
                                                  download (`Publishing the installers`_); ``--add-to-version``
                                                  adds a platform later; ``--add-checksum-files`` gives an older
                                                  version its missing ``.sha256`` files; ``--check`` tests the
                                                  bucket and domain.
``publish_installers.sh``                         The same, with its R2 credentials read from the Keychain.
``scripts/angelo/release_downloads.py``           The download layout every tool shares; ``r2_client.py`` is
                                                  the S3 (SigV4) client; ``published_files.py`` the
                                                  checksum files and the public verification.
``scripts/angelo/source_release.py``              The GPL source archive, dependency manifest, library
                                                  sources and written offer for a tag.
``scripts/angelo/release_checks.py``              Shared checks: Git LFS pointers (``lfs-pointers <install>``:
                                                  no shipped file may be a pointer; both release builds and
                                                  the macOS signer refuse one), build bytecode, the shipped
                                                  update keys, the agent runtime (``agent-runtime <folder>``).
``scripts/angelo/release_launch_checks.py``       The launch check, and the seal check (``seal``): a launch
                                                  writes nothing inside the app (`Nothing is written inside
                                                  the app`_).
``windows_agent_runtime_check.ps1`` (Windows)     The agent runtime an MSI or an install carries, checked
                                                  and run from there (`Agent runtime`_).
``scripts/angelo/agent_runtime_notices.py``       The agent runtime's third-party notices, from the Codex
                                                  fork's lock file at the pinned commit.
================================================  ==========================================================

The commands below use these settings, all the release's own; nothing in the
repository supplies them:

========================================  ==============================================================================
Setting                                   Value
========================================  ==============================================================================
``ANGELO_SIGN_IDENTITY``                  The Developer ID Application certificate's name or SHA-1 (``--identity``).
``ANGELO_NOTARY_PROFILE``                 The ``xcrun notarytool store-credentials`` profile name (``--notary-profile``).
``ANGELO_SIGN_CERTIFICATE``               The Windows code-signing certificate file, public part only (``-SignCertificate``).
``ANGELO_SIGN_KMS_KEY``                   The Authenticode key version, ``projects/<project>/locations/<location>/``
                                          ``keyRings/<keyring>/cryptoKeys/<key>/cryptoKeyVersions/<n>`` (``-SignKmsKey``).
``ANGELO_SIGN_BACKEND``                   ``KmsKey`` (the default: the two above), ``ArtifactSigning`` (the three below) or
                                          ``Esigner`` (SSL.com's eSigner, on the signing VM; the ``ESIGNER`` rows).
``ANGELO_SIGN_PUBLISHER``                 Artifact Signing: the validated legal name its certificates carry (not secret).
``ANGELO_SIGN_ARTIFACT_DLIB``             Artifact Signing: the x64 ``Azure.CodeSigning.Dlib.dll``.
``ANGELO_SIGN_ARTIFACT_ENDPOINT``         Artifact Signing: the account region's ``https://<region>.codesigning.azure.net``.
``ANGELO_SIGN_ARTIFACT_ACCOUNT``          Artifact Signing: the account's name (not secret).
``ANGELO_SIGN_ARTIFACT_PROFILE``          Artifact Signing: the Public Trust certificate profile's name (not secret).
``ANGELO_SIGN_AZURE_IDENTITY``            Artifact Signing: ``GceFederated`` on the Google Cloud build VM (below), else
                                          ``Environment`` (DefaultAzureCredential as the environment sets it up).
``ANGELO_SIGN_AZURE_TENANT_ID``           ``GceFederated``: the Entra tenant's id (not secret).
``ANGELO_SIGN_AZURE_CLIENT_ID``           ``GceFederated``: the signer app registration's client id (not secret).
``ANGELO_SIGN_GCE_SERVICE_ACCOUNT``       ``GceFederated`` and Esigner: the signing VM's own service account e-mail (not secret).
``ANGELO_SIGN_ARTIFACT_EKU``              Artifact Signing: the identity validation's EKU (``1.3.6.1.4.1.311.97.*``, the same in
                                          every certificate it issues); Preflight reports it when unset (not secret).
``ANGELO_SIGN_ESIGNER_HOME``              Esigner: CodeSignTool's folder, ``C:\angelo\codesigntool`` on the signing VM.
``ANGELO_SIGN_ESIGNER_JAR_SHA256``        Esigner: CodeSignTool's jar, pinned (the bootstrap records it in ``JAR-SHA256.txt``).
``ANGELO_SIGN_ESIGNER_USERNAME``          Esigner: the SSL.com account's user name (not secret).
``ANGELO_SIGN_ESIGNER_CREDENTIAL_ID``     Esigner: the certificate's eSigner credential id (not secret).
``ANGELO_SIGN_ESIGNER_SECRET_PROJECT``    Esigner: the Secret Manager project with ``sslcom-password`` and
                                          ``sslcom-esigner-totp`` (names; the values never leave the signing VM's memory).
``ANGELO_UPDATE_FEED_KMS_KEY``            The update-feed key version, in the same form (``--kms``).
``R2_ACCOUNT_ID``                         The Cloudflare account that holds the downloads bucket (not secret).
``R2_DOWNLOADS_ACCESS_KEY_ID``            The S3 access key id of the downloads token, an Account API token with Object
                                          Read & Write on ``angelo-downloads`` only (`Publishing the installers`_).
``R2_DOWNLOADS_SECRET_ACCESS_KEY``        That token's S3 secret access key.
``ANGELO_KEYCHAIN_SERVICE``               The Keychain service ``publish_installers.sh`` reads the three above from.
========================================  ==============================================================================

Order of a release
==================

1. **[Credentials] Once:** the Apple identity and notary profile, the two Cloud KMS
   keys (update feed, Authenticode) and the Windows certificate (below).
2. **[Credentials] Once:** trust the update-feed key in the source
   (``sign_update_feed.py add-key``), review and merge it. Builds made before
   this never find an update.
3. Move Claude Code's range (``ai_providers.rst``, "Claude Code's range"): run
   ``tests/python/angelo_agent/runtime_launch_check.py`` (unbilled) on the release
   Claude Code's ``stable`` channel delivers and on npm's ``latest``; set the
   floor in ``cli_runtime.RUNTIMES`` to the stable release when it passes, and
   the ceiling to the newest release the release's live agent tests ran on.
   Check upstream Blender the same way: ``python3 scripts/angelo/upstream_overlap.py
   watch`` lists the release branches, release tags (corrective releases of
   Angelo's own series) and the alpha on ``main`` newer than the fork base, with
   the release notes to read; decide which corrective release this one takes
   and note a new series for the next base move (CONTRIBUTING.md, "Newer
   Blender first").
   Each release ships its own showcase art, as Blender's splash does: the picture behind the first-launch setup
   card and beside the chat's connect options (``connect_hero.MEDIA``, ``ai_providers.rst``). Make it in Angelo,
   ideally showing the release's new features, give its entry the release (major.minor), credit and caption, and
   translate the caption. ``test_native_connect_hero`` fails while the entry is older than the version in
   ``scripts/modules/angelo_identity.json``, so a release can't ship the previous release's art.
   Then date ``CHANGELOG.md``'s entry (``## 1.0.0 — <YYYY-MM-DD>``), run
   ``python3 scripts/angelo/changelog.py export``, merge, and **tag** the commit:
   ``git tag -s v1.0.0 <commit>`` (signing the tag is optional).
4. Audit what every route receives (``prompt_audit.rst``):
   ``python3 scripts/angelo/prompt_audit.py sources`` on the commit, then
   ``tests/python/angelo_agent/prompt_route_probe.py <campaign>/probes`` (unbilled) and
   ``python3 scripts/angelo/release_checks.py prompt-audit <gate campaign> --build <commit>``.
   It fails when a route lacks a fact meant for it, receives one it must not,
   still receives runtime text Angelo turns off, or has no recording; a failure
   is fixed in the text, not in the registry.
5. Build both platforms from that commit (``build_release_macos.sh``;
   ``build_release_windows.ps1 -Package -Sign``), each with the agent runtime
   built for it (`Agent runtime`_). Bump the trust-store pins the day
   certifi, pip or webpki-roots publish (`Bundled trust stores`_).
   **Update carry-over gate** (required for a release on a newer Blender base, 1.1 first; cheap enough to run
   for every release): on macOS and on Windows,
   ``tests/python/angelo_agent/update_carry_over_gate.py --from-app <previous release's executable> --to-app
   <candidate> --out <fresh dir> --connections-from <a signed-in account folder>``. The previous release seeds a
   populated install with its own code (chats with briefs, an attachment, a snapshot with a file journal, a scene,
   changed preferences, Claude and Codex accounts); the candidate's first launch must carry everything over and
   keep it usable, show Angelo's own notice and never the setup card or Quick Setup, change nothing again on the
   next launch, leave the account folder and the previous version's preferences unchanged, and every account must
   still report signed in; the previous release must still open. A FAIL on either platform blocks publishing.
   macOS runs in a sandboxed home; Windows uses ``--profile account`` on a VM account with no Angelo folders,
   since its known folders cannot be redirected. Contract: ``app_identity.rst``, "Moving to a newer Blender base".
   Run it a second time with ``--crashing-addon`` in a fresh directory: the seed also enables a third-party add-on
   that crashes natively as it loads in the candidate; the update's first launch must end in that crash, the next
   must open with the add-on off and one notice naming it, and the one after must open normally with it still off
   (``app_identity.rst``, "A start that did not finish").
6. macOS: sign, notarize and staple (``sign_notarize_macos.py``); then the
   delta from the previous release (``make_update_delta.py``, `Update feed`_).
7. Source: ``source_release.py`` for the tag.
8. Feed: build, sign in Cloud KMS, verify. A release of a newer line publishes with ``--as-line``, so the published
   ``latest`` stays for builds before 1.0.9, and its feed goes through ``update_lines_shipped_client.py`` first.
   Recommending that line to everyone later is ``sign_update_feed.py recommend --line <line>`` (``updates_and_reports.rst``,
   "Release lines"), then sign and verify: no client release.
9. **[Credentials]** Publish: the installers and the delta
   (``publish_installers.sh``, which verifies the public download) and the
   source first, then ``stable.json``, then the website's download links.
   Every Angelo that can update itself downloads the release in the
   background from then on (``updates_and_reports.rst``, "Installing updates"),
   so publish ``stable.json`` only once the installers are final.

Steps that need release credentials
===================================

Apple: identity and notary profile [Credentials]
------------------------------------------------

* **Developer ID Application certificate** for the vendor (``vendor.name`` in
  ``scripts/modules/angelo_identity.json``) in the login keychain of the Mac
  that signs (Xcode > Settings > Accounts > Manage Certificates > + > Developer
  ID Application; the Apple Developer account holder can create it).
  ``security find-identity -v -p codesigning`` must list exactly one
  ``Developer ID Application: <Organization> (<TEAMID>)``; that name (or its
  SHA-1) is ``--identity``.
* **Notary profile**, stored in the same keychain, once::

     xcrun notarytool store-credentials <profile> --apple-id <Apple ID> --team-id <TEAMID>
     # it asks for an app-specific password (appleid.apple.com); or, with an App Store Connect API key:
     xcrun notarytool store-credentials <profile> --key <AuthKey_XXXX.p8> --key-id <ID> --issuer <UUID>

  ``<profile>`` is ``--notary-profile``. Keep the ``.p8`` out of any
  repository, and never paste a password or key into a chat or a file here.

Update-feed key ceremony [Credentials]
--------------------------------------

The Ed25519 key in Cloud KMS, in the release's own Google Cloud project, as in
``updates_and_reports.rst``, "Key ceremony", steps 1 and 2. Then export its
public key and trust it in the source::

   gcloud kms keys versions get-public-key <n> --key <key> --keyring <keyring> \
     --location <location> --project <project> --output-file update-feed-public.pem
   python3 scripts/angelo/sign_update_feed.py add-key --key-id <key-id> --pem update-feed-public.pem
   git diff scripts/addons_core/angelo_agent/update_keys.json    # one new "active" entry

``add-key`` accepts only an Ed25519 public key (it refuses a private key file),
keeps the rest of the file, is idempotent, and refuses an id already used or a
key already listed. ``--kms <key version>`` reads the key through ``gcloud``
instead of a file. Merge it before the release build: the macOS signer and
``build_release_windows.ps1 -Sign`` refuse a build without an active key
(``--allow-no-update-key`` / ``-AllowNoUpdateKey`` exist for rehearsals and are
refused with notarization).

Windows certificate and KMS key [Credentials]
---------------------------------------------

Code-signing keys must live in an HSM, and the Cloud KMS CNG provider accepts
only ``HSM`` keys: ``EC_SIGN_P256_SHA256``, ``EC_SIGN_P384_SHA384`` or
``RSA_SIGN_PKCS1_{2048,3072,4096}_SHA256`` (``RSA_SIGN_PKCS1_4096_SHA512``).
Choose what the certificate authority accepts (RSA 3072 is the most widely
accepted)::

   gcloud kms keys create <key> --keyring <keyring> --location <location> \
     --project <project> --purpose asymmetric-signing \
     --default-algorithm rsa-sign-pkcs1-3072-sha256 --protection-level hsm

Then, with the CA: give it the key's HSM attestation (Cloud KMS console, the
key version's "Verify attestation", or the CA's own Cloud KMS instructions),
create the certificate request with the key (Google's "Create a CSR" with the
Cloud KMS PKCS #11 library and OpenSSL), and receive the OV or EV code-signing
certificate. Put the **public** certificate (``.crt``/``.cer``; a ``.pfx`` is
refused) on the Windows build machine, for example ``C:\angelo\codesign.crt``,
and any intermediate the CA asks to embed as ``-SignChainFile``.

On that machine: install the Windows SDK's Signing Tools (``signtool``), the
Cloud KMS CNG provider (the ``.msi`` from the GoogleCloudPlatform
kms-integrations releases; ``certutil -csplist`` then lists "Google Cloud KMS
Provider"), and give the signing identity ``roles/cloudkms.signerVerifier`` on
that key only: ``gcloud auth application-default login`` as a person who
holds it, or the build machine's service account. Use the CA's RFC 3161
time-stamping address as ``-SignTimestampUrl`` (DigiCert's
``http://timestamp.digicert.com`` is the default).

**Or Azure Artifact Signing** (``ANGELO_SIGN_BACKEND=ArtifactSigning``):
Microsoft holds the key and issues a certificate, valid for three days, to the
organization its identity validation names, so there is no certificate file
or KMS key. Create the Artifact Signing account, the organization's public
identity validation and a *Public Trust* certificate profile in the Azure
portal (Microsoft's quickstart lists the eligible countries). On the build
machine install the Artifact Signing Client Tools (``winget install -e --id
Microsoft.Azure.ArtifactSigningClientTools``: signtool 10.0.22621.755 or
newer, .NET 8 and the dlib), set the endpoint, account and profile (the
script writes the dlib's metadata file from them, names only), and give the signing
identity the *Artifact Signing Certificate Profile Signer* role on that
profile. Outside Azure the identity is a service principal in the
environment (``AZURE_TENANT_ID``, ``AZURE_CLIENT_ID``, ``AZURE_CLIENT_SECRET``),
never a file. On the Google Cloud build VM no secret is needed at all
(``ANGELO_SIGN_AZURE_IDENTITY=GceFederated``): an Entra app registration with
no secret carries one federated credential (issuer
``https://accounts.google.com``, audience ``api://AzureADTokenExchange``,
subject the numeric unique id of a service account **only the signing VM
uses**, never the account the bench and gate VMs share, whose agents run
scripts) and the Certificate Profile Signer role on the profile. Name that
account in ``ANGELO_SIGN_GCE_SERVICE_ACCOUNT``: the script refuses a VM running
as any other account, and the shared one outright. It asks the VM's metadata
server (no proxy) for that account's ID token, checks whose and for whom it is,
renews it before each batch, sets the Azure variables only in signtool's
environment, lets only Azure's WorkloadIdentityCredential use it, and makes one
real signature at preflight, on a script of its own. Set
``ANGELO_SIGN_PUBLISHER`` to the validated legal name: a
signature counts as Angelo's when it is valid and its certificate carries that
name and the identity validation's own EKU (``ANGELO_SIGN_ARTIFACT_EKU``; a name
alone would accept any trusted certificate with it), never one certificate's
thumbprint. The signing VM's account must be one only the release owner can act
as: ``win-signer`` in its own project, ``angelo-signing``, where no one
else holds Owner, Editor, Service Account User or Token Creator, and service
account keys are refused by policy; whoever could mint its token could sign. Microsoft's
``http://timestamp.acs.microsoft.com`` is the default time-stamping service, and
the timestamp is what keeps a signature valid after its certificate's three
days. The updater accepts a release signed through either backend after one
signed through the other: it compares the publisher, not the issuer
(``updates_and_reports.rst``).

**Or SSL.com eSigner** (``ANGELO_SIGN_BACKEND=Esigner``): SSL.com holds the key
of an OV code-signing certificate in its eSigner cloud, and its CodeSignTool
signs. The certificate is an ordinary one, valid for a year, so the public
``.crt`` is ``ANGELO_SIGN_CERTIFICATE`` and a signature is Angelo's by its
thumbprint, as with a KMS key. Signing happens only on the **Windows signing
VM**: its own project (``angelo-signing``), its own account
(``win-signer``, named ``*-signer@``; the validation VMs' bootstrap
refuses such an account and ``windows_sign_bootstrap.ps1`` refuses every other),
the ``cloud-platform`` scope, and no inbound access but IAP's RDP range. Its
startup script installs CodeSignTool and the Windows SDK's Signing Tools from
pinned SHA-256s (metadata ``angelo-codesigntool-url``/``-sha256`` and
``angelo-winsdk-url``/``-sha256``; SSL.com publishes no checksum, so the pin is
the reviewed first download's), records the jar's SHA-256 for
``ANGELO_SIGN_ESIGNER_JAR_SHA256``, and powers off.

At signing time ``sign_windows.ps1`` checks the VM runs as exactly
``ANGELO_SIGN_GCE_SERVICE_ACCOUNT``. It refuses a machine whose policy logs
command lines or PowerShell module calls, and fetches the account password and
TOTP secret from Secret Manager (readable by the signer account only). Then it
runs CodeSignTool as its pinned jar under its bundled ``java.exe`` (never its
``.bat``, where cmd.exe would read a password's ``&`` or ``%``). The secrets are
kept in memory, taken out of all output, and cleared at the end. Each batch of up to
100 copies is signed with one OTP. A returned copy replaces its file only if its
Authenticode digest (``windows_pe_digest.ps1``) equals the file's: only a
signature was added. Every signature is verified with ``signtool verify /pa`` and
must carry SSL.com's timestamp (``http://ts.ssl.com``, CodeSignTool's
``TSA_URL``). **eSigner charges every file signed against the account's monthly
quota**: the report's ``esigner_signings`` counts them, and one release is
several hundred files with ``-Scope All``. A release signed through eSigner
uses ``-Scope KeyFiles`` (``ANGELO_SIGN_SCOPE``):

- **What is signed:** the app's and launcher's executables
  (``angelo_identity.json``), the agent runtime's own files and the MSI, about 6
  signings per release.
- **What is left:** every other binary stays as it is. Verification accepts it
  unsigned, but a vendor's signature on it must still be valid.

``-Scope All`` is for a backend with no per-signature fee (``KmsKey``). The
certificate is pinned in ``angelo_identity.json``
(``windows.authenticode_certificates``, SHA-1 thumbprints), so a certificate
file never decides by itself what counts as Angelo's.

**A remote-signed release.** The key never reaches the build machine. From the
release owner's machine:

1. **Probe.** ``scripts/angelo/sign_remote.sh probe`` makes one signing, checked
   valid, ours and timestamped. Do it once per new VM or certificate.
2. **Key files.** ``sign_remote.sh files --files <key files at their paths>``.
3. **First pass.** ``gcp_windows_validate.sh release-signing <certificate.crt +
   payload/>`` and a release run with ``ANGELO_GCP_RELEASE_SIGN=presigned``.

   ``build_release_windows.ps1 -Sign`` with ``ANGELO_SIGN_BACKEND=Presigned`` places
   the signed copies in the CPack hook. Each copy is checked as a private copy:
   digest equal, our timestamped signature. The build packs, records
   ``angelo-presigned-pass1.json`` and leaves the MSI as
   ``*.awaiting-signature.msi``.
4. **MSI.** ``sign_remote.sh msi`` signs the packed MSI.
5. **Second pass.** Run again with ``signed-msi/`` added: ``-SignedMsi``.

   It takes the copy only for the first pass's MSI from the same commit
   (``Assert-PackedState``). The copy must hold exactly that MSI's streams
   (``release_checks.py msi-same``: every stream and storage but the two
   signature streams, read as data). Only then come VerifyMsi and every release
   gate.

The signing VM:

- runs only code whose SHA-256s its metadata pins (``angelo-sign-code``), and a
  job is data only, attested by ``angelo-sign-job-sha256``;
- claims each job before spending (``signed/<job>/CLAIM``, created only if
  absent), so a job is signed at most once;
- never runs an MSI;
- keeps a ledger of every eSigner call, which ``sign_remote.sh`` prints.

CodeSignTool's JVM keeps no trace of the arguments (no perf data, private
crash files, no ``JAVA_*`` options), and secrets must be printable ASCII.

**Open (break-it review 1, HIGH 1).** Every Windows VM of the validation project
runs as one service account, which can write the build machine's bucket, and the
bench VMs run model-written scripts. The digest and stream checks prove the
signer changed nothing, not that its inputs are ours. Before a real signature,
the release build needs inputs nothing untrusted can write: a builder of its
own, or build4 isolated (its own account and bucket, its source checked against
the owner-set commit).

The publisher is pinned: ``angelo_identity.json``'s
``windows.authenticode_publisher`` (legal name and country). With ``-Sign`` the
release build checks the signed MSI and its ``Angelo.exe`` against it with the
updater's own comparison (``release_checks.py authenticode-publisher``), and
Artifact Signing's ``ANGELO_SIGN_PUBLISHER`` defaults to it. A certificate that
writes the name otherwise fails the release. Correct the pin only before the
first signed Windows release: once one has shipped, its installs refuse an update
that names another publisher and fall back to the notify card.

Publishing [Credentials]
------------------------

The GNU GPL requires the source of every published binary to be offered:
publish the source archive together with the installers, never after them.

* ``https://downloads.angelo.studio/<version>/``: the stapled DMG, the signed
  MSI, each with its own ``<installer>.sha256``, and ``SHA256SUMS``, each
  written once and never changed (`Publishing the installers`_).
* ``/source``: each version's source archive, dependency manifest, library
  sources, offer text and ``SHA256SUMS``; the website's ``LINKS.source`` points
  here (``urls.source`` in ``angelo_identity.json``; ``source_offer.txt`` names it).
  Upload exactly the files ``SHA256SUMS`` lists, and only when it is present
  and ``shasum -a 256 -c SHA256SUMS`` passes in its folder (an earlier run's
  file it does not list, such as a dependency-sources tar from a run with
  ``--dependency-sources``, is never uploaded): ``source_release.py``
  writes that file last, after every file was checked under a temporary name
  and renamed (``release_files.promoted``), and removes it when a run starts,
  so a failed run leaves no set it vouches for.
* ``/updates/v1/stable.json``: last, byte for byte as signed
  (``updates_and_reports.rst``, "What the website must serve").

macOS
=====

From the repository root of the tagged commit::

   ANGELO_AGENT_RUNTIME_DIR=<agent runtime folder> scripts/angelo/build_release_macos.sh
   python3 scripts/angelo/sign_notarize_macos.py --app ../build-angelo-release/bin/Angelo.app \
     --out dist/macos --identity "$ANGELO_SIGN_IDENTITY" \
     --notary-profile "$ANGELO_NOTARY_PROFILE" --launch-check

Run it in a logged-in session: the disk image's window is laid out through
Finder, which asks once to let the terminal control Finder (System Settings >
Privacy & Security > Automation). ``ANGELO_SIGN_IDENTITY``,
``ANGELO_NOTARY_PROFILE`` and ``ANGELO_SIGN_KEYCHAIN`` may replace the options.
``--out`` must not already hold an ``Angelo.app``; the build folder is never
changed. ``dist/macos`` then holds the signed and stapled ``Angelo.app``,
``Angelo-1.0.0-macos-arm64.dmg`` (stapled) and ``angelo-macos-release.json``
with every step, the DMG's size and SHA-256, and the ``--download`` value for
the feed.

What it does, refusing at the first problem:

1. **Stage** a clone of the app; drop the ``.pyc`` files Python wrote (an
   older build that ran wrote some; the build's precompiled library and
   scripts stay, `Nothing is written inside the app`_), ``.DS_Store`` and the bundled
   Python's ``python.o`` and ``libpython*.a`` (current builds no longer
   install those two; the install rule is pinned by
   ``test_native_bundle_contents.py``).
2. **Check**: the bundle id and version are this source's; the shipped
   ``update_keys.json`` has an active key; ``Contents/Helpers`` holds exactly
   the agent runtime's pinned executables, arm64 Mach-O files
   (``release_checks.agent_runtime_problems``), and
   ``Contents/Resources/agent-runtime-release.json``, the release marker
   (``release_marker_problems``); ``--allow-no-agent-runtime`` accepts a build
   without them, for rehearsals, and is refused with notarization; every Mach-O file is an executable, dylib or bundle; no
   dependency or ``LC_RPATH`` is an absolute path outside the system; no file
   loads an ``@rpath`` library beside it that no ``LC_RPATH`` reaches (the
   build's ``macos_reach_siblings.py`` gives such files ``@loader_path``, read
   from their own load commands, then signs each ad hoc again: Blender's
   precompiled Python extensions search only the bundle's ``lib`` folder, so
   MaterialX's renderers loaded only after an earlier import had loaded their
   sibling, and the build then imports every extension module alone with
   ``python_import_each.py``); no symbolic link leaves the bundle; no nested
   bundle type other than the Quick Look ``.appex``.
3. **Sign inside out** with ``--options runtime --timestamp``: the dylibs
   and Python modules (deepest first), the bundled ``python3.13`` with
   ``release/darwin/entitlements.plist``, ``Contents/Helpers/codex`` and
   ``codex-code-mode-host`` (by path, nothing else) with
   ``agent_runtime_entitlements.plist``, the ``.appex`` with
   ``thumbnailer_entitlements.plist``, then ``Angelo.app`` with
   ``entitlements.plist``. Both runtime executables are rebuilt from the pinned
   fork and signed with Angelo's identity.
4. **Verify**: ``codesign --verify --strict`` and the hardened-runtime flag on
   every signature, a Developer ID authority, a secure timestamp and one team
   for all of them, the entitlements of every file signed with entitlements
   (the app, ``python3.13``, the agent runtime, the ``.appex``) exactly as its
   file, ``codesign --verify --deep --strict`` of the app, and ``spctl``
   (refused until notarized).
5. **Launch check** (``--launch-check``, ``release_launch_checks.py``): a
   clone starts headless under the hardened runtime, calls back through
   ctypes, uses NumPy and renders an OSL material with Cycles; the clone's
   signed agent runtime reports the pinned version and writes its app-server
   schema with ``cacheAffinityKey``. Then the **seal check** on another clone
   (`Nothing is written inside the app`_), headless and, unless
   ``--unstyled-dmg`` says there is no window server, a window launch: the
   clone must be unchanged and still pass ``codesign --verify --deep
   --strict``.
6. **Notarize the app**: a ``ditto -c -k --keepParent`` zip of the signed
   app goes to ``xcrun notarytool submit --keychain-profile <profile>
   --wait``; anything but ``Accepted`` fetches Apple's log into the error.
   The ticket is stapled to the app itself (``stapler staple`` and
   ``stapler validate``) and ``spctl --assess --type execute`` must say
   "Notarized Developer ID". A ticket on the image covers only the image, so
   without this an app dragged out of it could not be verified offline on its
   first launch.
7. **Disk image**: the stapled app, an ``Applications`` link and the background,
   laid out by ``release/darwin/dmg_window.applescript.in``; the layout Finder
   stores in ``.DS_Store`` is read back and must be the script's (540 by 372
   points, 128-point icons, the app at 135, 190 and Applications at 400, 190),
   or the script runs again, three times at most, because Finder can keep its
   default window although the icons were placed. Then UDZO compression,
   ``hdiutil verify``, a read-only mount to check the layout, the link and the
   app's signature, and ``codesign`` of the image.
8. **Notarize the image** the same way, then ``stapler staple`` and
   ``stapler validate``; ``spctl --assess --type open`` must say "Notarized
   Developer ID", and the app inside the mounted image must pass
   ``stapler validate`` and ``spctl --assess --type execute``.

``--skip-notarize`` stops after signing the image, ``--no-dmg`` after
verifying the app, ``--unstyled-dmg`` builds the image without Finder (a
session without a window server); none of these is a release.

Entitlements
------------

``release/darwin/entitlements.plist`` (the app and ``python3.13``), pinned by
``test_native_sign_notarize_macos.py``. Measured on the full-feature build with
an ad-hoc hardened-runtime signature, macOS 26.3:

============================================================  ===================================================
Entitlement                                                   Why
============================================================  ===================================================
``cs.allow-unsigned-executable-memory``                       **Required; weakens the runtime.** OSL's LLVM JIT:
                                                              without it the launch check's OSL render is killed
                                                              (SIGKILL, exit -9).
``cs.disable-library-validation``                             **Required; weakens the runtime.** Native modules of
                                                              add-ons and extensions (Python wheels) are not signed
                                                              by Angelo's team. Angelo's own libraries pass
                                                              validation without it once Developer ID signs them.
``device.audio-input``                                        Voice records through a child process attributed to
                                                              Angelo; scripts and extensions. macOS still asks.
``device.camera``                                             Scripts and extensions, as Blender. macOS still asks.
============================================================  ===================================================

Left out: upstream Blender's ``cs.allow-jit``. ``allow-unsigned-executable-memory``
already permits ``MAP_JIT`` (a hardened-runtime probe mapped ``MAP_JIT`` memory
with that key alone and failed with ``EINVAL`` with none), and every check
passes without it.

``release/darwin/agent_runtime_entitlements.plist`` is applied to the agent
runtime's two executables only, by path: ``com.apple.security.cs.allow-jit``
and ``cs.allow-unsigned-executable-memory``, OpenAI's own set for ``codex``
and ``codex-code-mode-host`` (``.github/scripts/macos-signing`` in the Codex
repository). The code-mode host runs code mode's JavaScript in V8, whose JIT
maps executable memory. Both link only system frameworks, so they need no
library-validation exception, and neither needs a device, the sandbox or a
provisioning profile. The launch check runs them signed, but neither
``--version`` nor the schema runs V8: a code-mode call does. To check it on a
signed build, run the signed runtime against the local fake endpoint, unbilled::

   python3.13 tests/python/angelo_agent/codex_prompt_probe.py <folder> --task lookup \
     --codex dist/macos/Angelo.app/Contents/Helpers/codex

whose scripted model calls tools from ``exec`` (V8 in the host); a killed
host (exit -9) means an entitlement is missing. Also not needed: the App Sandbox (only the ``.appex`` is
sandboxed), ``get-task-allow`` (no debugger on a release), Apple Events,
``keychain-access-groups`` and DYLD environment variables.

Running the installed app writes nothing inside it, so its signature stays
valid and an update finds the bundle as it was signed (`Nothing is written
inside the app`_).

Windows
=======

On the Windows build machine, in the tagged source, with the agent runtime
built for Windows (`Agent runtime`_)::

   .\scripts\angelo\build_release_windows.ps1 -Package -Sign `
     -AgentRuntimeDir C:\angelo\agent-runtime `
     -SignCertificate C:\angelo\codesign.crt `
     -SignKmsKey $env:ANGELO_SIGN_KMS_KEY `
     -ResultsDir C:\angelo\results

It builds with clang-cl and lld-link, as official Blender's Windows release
(``native_editor_build.rst``, "Toolset: clang-cl": Visual Studio's two clang-cl
components are required). The release path (the cloud bootstrap's release
stage, this build and signing) runs under Windows PowerShell 5.1, mostly with
``$ErrorActionPreference = "Stop"``, where a program's redirected error output
becomes a terminating error. Every program whose error output it redirects runs
through ``Invoke-NativeCapture`` (``windows_native_call.ps1``: its own Continue
scope, the exit code judged, standard output kept apart, ``-Log`` for a stage's
live log); the two startup scripts that run before a checkout exists carry it
byte for byte. ``test_native_windows_native_call`` lists the path's scripts,
refuses any other redirect on it and fails when a script it dot-sources is not
listed. Order inside the script: ``sign_windows.ps1 -Mode
Preflight`` (signtool, the CNG provider, a code-signing certificate in date
without a private key, the key name), the update-key check and the
agent-runtime check (the files, the pinned version from ``codex.exe
--version`` and ``cacheAffinityKey`` in its app-server schema) run before
anything compiles; after ``INSTALL`` no file it wrote
(``install_manifest.txt``) may be a Git LFS pointer and the app must report
clang-cl's flags (``release_checks.py windows-toolset``); CPack then
installs into its staging folder and ``windows_sign_staging.cmake`` (passed as
``CPACK_PRE_BUILD_SCRIPTS``) signs every unsigned ``.exe``, ``.dll`` and
``.pyd`` there before WiX packs it, because CPack copies third-party DLLs and
Python modules from ``lib\windows_x64`` again and signing the build folder
would not reach the MSI. Then the MSI is signed and ``-Mode VerifyMsi``
unpacks it (``msiexec /a`` into a temporary folder) and requires a valid,
timestamped signature on every binary. ``angelo-release-build.json`` records
the certificate, key, timestamp service and counts; ``angelo-sign-*.json``
hold each step's report.

Each signature: ``signtool sign /fd sha256 /tr <RFC 3161 service> /td sha256
/f <certificate> /csp "Google Cloud KMS Provider" /kc <key version>``, in
batches with retries for a busy time-stamping service, and ``signtool verify
/pa``. A vendor's valid signature (Microsoft's runtime, GPU libraries) is kept;
a file changed after it was signed (``HashMismatch``) stops the build; any
other invalid signature is replaced. The agent runtime is the exception, by
its pin: only the unchanged ``codex-command-runner.exe`` keeps OpenAI's
signature and is never signed; ``codex.exe``, ``codex-code-mode-host.exe`` and
``codex-windows-sandbox-setup.exe`` always get Angelo's
(`Agent runtime`_, "Signing"). ``ANGELO_SIGN_CERTIFICATE``,
``ANGELO_SIGN_KMS_KEY``, ``ANGELO_SIGN_TIMESTAMP_URL`` and
``ANGELO_SIGN_CHAIN_FILE`` may replace the options.

To review what would be signed without signing (any PowerShell)::

   .\scripts\angelo\sign_windows.ps1 -Mode Sign -DryRun -Path <build>\bin\Release `
     -CertificateFile C:\angelo\codesign.crt -KmsKey <key version> -Report plan.json

Then, on a clean Windows 11: install the MSI for the signed-in user (the
default: no UAC prompt, ``%LOCALAPPDATA%\Programs\Angelo``) and for all users
(``msiexec /i <msi> ALLUSERS=1`` from an elevated prompt: the UAC prompt names
the vendor), check that
``Get-AuthenticodeSignature "C:\Program Files\Angelo\Angelo.exe"`` is
``Valid``, and run the installed agent runtime::

   .\scripts\angelo\windows_agent_runtime_check.ps1 -InstallDir "C:\Program Files\Angelo" -Release -ExpectSigned

SmartScreen reputation for a new OV certificate builds up with downloads; an EV
certificate has it at once.

Linux package
=============

Linux ships as ``Angelo-<version>-linux-x64.tar.xz``, Blender's own Linux
format, labelled beta on the downloads page. People extract it anywhere they
can write and run ``angelo`` in the folder; ``angelo -r`` (or Preferences >
System > Register) adds the desktop entry, the icon, the thumbnailer and the
``.blend`` association for the user, under Angelo's own names (``angelo``,
``angelo-thumbnailer``, ``angelo.thumbnailer``, ``angelo-x-blender.xml``), so
registering or unregistering Angelo never replaces or removes a stock
Blender's registration.

**Starting.** ``angelo`` runs upstream's ``blender-launcher``, which puts the
package's ``lib`` folder first on ``LD_LIBRARY_PATH`` and preloads the system's
TBB when it is newer than the bundled one; both look their tools up in the
system's folders first (``/usr/bin:/bin``), so a program planted in a folder of
the person's ``PATH`` never runs in a launch, and the app gets the person's
``PATH`` back. The executable keeps the launcher's preload in
``ANGELO_LAUNCH_LD_PRELOAD`` before it restores ``LD_PRELOAD`` for the programs
it starts; only the first Angelo after the launcher records it (the launcher
clears an inherited record), so an Angelo started from another one with any
environment keeps it. Angelo starts another Angelo (a render, a worker, a bake,
the animation player) as the executable itself with that environment
(``app_launch.child_environment``), never through the launcher: what C checked
is what runs. The update helper runs with the system's tool folders as its
``PATH``. If the display connection is lost (the compositor or X server ends),
Angelo writes its session recovery file (File > Recover > Last Session) and
exits on its own.

**Build.** In Blender's Linux release environment (Rocky Linux 8: glibc 2.28,
gcc-toolset-14, made by upstream's ``linux_rocky8_setup.sh``), on any Linux
host with podman or docker::

   ANGELO_AGENT_RUNTIME_DIR=/srv/agent-runtime-linux \
   ANGELO_GPU_TOOLKITS=/srv/gpu-toolkits \
   ANGELO_LIBDIR=/srv/lib/linux_x64 \
     scripts/angelo/build_release_linux_container.sh

``build_release_linux.sh`` (what the container runs) refuses a glibc other than
2.28 or a compiler other than GCC 14. ``ANGELO_GPU_TOOLKITS`` holds the GPU SDKs
at Blender's pins, laid out as upstream's buildbot config reads them
(``cuda-<major.minor>`` per pinned CUDA, ``optix-sdk-<v>``, ``rocm-<v>``,
``dlss-sdk-<v>``); ``linux_gpu_toolkits.py`` reads each version from the SDK's
own files and ``gpu_sdk_pins.py`` judges it. ``ANGELO_ALLOW_MISSING_GPU=1``
builds without the GPU kernels for development and CI; the record says so and
such a build is never a release. The build writes ``angelo-release-build.json``
(commit, libraries, compiler, glibc, SDK versions, every release feature read
back from the CMake cache: one that is off fails the configure) and splits the
debug symbols of every file it compiled into ``debug-symbols/`` (kept with the
release kit for crash reports, never shipped; the shipped file keeps a
``.gnu_debuglink`` naming only the symbol file).

**Package.** Three steps, so the release's file manifest is signed between
them and the signing key never reaches the build machine::

   python3 scripts/angelo/linux_package.py stage --install <build>/install --out STAGE
   python3 scripts/angelo/sign_linux_release.py manifest --tree STAGE/Angelo-<v>-linux-x64 ... [Credentials]
   python3 scripts/angelo/linux_package.py pack --stage STAGE --out DIST --debug-symbols <build>/debug-symbols
   python3 scripts/angelo/linux_package.py check DIST/Angelo-<v>-linux-x64.tar.xz --launch

The Linux release uses ``linux_package.py`` rather than upstream's ``make
package_archive``: the manifest has to be signed between staging and packing,
and the tarball has to be the same bytes from the same tree.
``stage`` copies the portable install into one top folder named after the
package, leaving out bytecode Python wrote at run time (the build's hash-based
bytecode stays). Every ELF file that needs a library beside it gets ``$ORIGIN``
first on its search path (``reach-siblings``, which the container build runs
where Blender's Rocky 8 environment has ``patchelf``): Blender's precompiled
Python extensions search only the package's ``lib`` folder
(``harvest_rpath_python``), so MaterialX's renderers loaded only after another
import had loaded the sibling they need. From then on the tree is final: the signed manifest lists
every file, and an update is accepted only when every file matches it.
``pack`` writes nothing into the tree; it makes the same bytes from the same
tree on any machine (entries sorted, every time the commit's, root owner with
no names, modes 0755 or 0644, links kept, fixed ``xz`` settings) and refuses a
tree whose signed manifest is missing or does not verify (``check-tree``)
unless ``--unsigned`` (development; the receipt says so). ``--debug-symbols``
packs the split symbols as ``Angelo-<v>-linux-x64.debug.tar.xz`` beside it, for
the release kit only. ``check`` refuses a package whose ELF files are not
x86-64, need a glibc newer than 2.28, ``GLIBC_PRIVATE`` or a libstdc++ newer
than Rocky 8's (unless bundled), search a path that does not start with
``$ORIGIN``, or need a library the package holds that their search path does
not reach; one of whose Python extension modules does not import alone in a
fresh, isolated process of the package's Python (a library that does not
load); whose links leave the package; that ships run-time bytecode, or
lacks the licences, the source offer, the update keys, the pinned agent runtime
and its release marker, or a verifying signed manifest; or that carries a
builder path. ``--launch`` starts ``angelo --background --factory-startup``.

**Clean distributions.** ``scripts/angelo/linux_ldd_containers.sh <tarball>``
unpacks the package in fresh Ubuntu 22.04, Ubuntu 24.04 and Fedora containers
with only a graphical session's base client libraries added (GL/EGL, X11,
Wayland, xkbcommon, fontconfig, D-Bus), and requires every ELF file to resolve
every library and the app to start in the background. GPU, display server and
desktop behaviour are the Linux QA's, on the final candidate only.

**Known Linux gaps.** Linux has the same features as macOS and Windows except
these, each shown to the person where it applies:

* **Voice** is macOS only (``platform_features``), as on Windows.
* **Input methods (CJK).** Use a Wayland session: GHOST's Wayland backend takes
  input methods through text-input-v3 (``GHOST_kCapabilityInputIME``), as
  upstream Blender. On X11 typing works, but text composed through IBus or
  Fcitx5 never arrives: the input method takes the keys and GHOST receives its
  commit as ``XLookupNone`` and drops it (measured on the Linux QA's T4,
  2026-11-26; upstream main's X11 code is the same). The Linux QA records it as
  a gap (``ime x11``) and requires plain typing (``keys x11``).
* **Saved API keys** need a running Secret Service (GNOME Keyring, KWallet 5.97
  or later, KeePassXC); without one keys stay in memory for the session and
  AI Providers says why (``ai_providers.rst``, "Linux keyrings, KDE, Flatpak and
  Snap").
* **Updates.** Angelo updates itself only in a release folder the person owns
  and extracted as released (``update_stage_linux.support``); an install in
  ``/opt`` or a folder others may write is a download offer, with the reason.
  There is no distribution package, Flatpak, Snap or AppImage, and no Arm build.
* **MCP and the CLI** use Unix sockets, as on macOS; MCP clients are found
  under ``$XDG_CONFIG_HOME`` (``external_setup``).
* **GPU coverage.** Each release's Linux QA runs on an NVIDIA T4 (Turing) in
  the cloud, with virtual displays (Xorg on the GPU and a headless Weston), on
  Ubuntu and in a Fedora userland. The AMD leg runs only on hardware whose
  shipping driver works: the cloud's Radeon PRO V620 has no working Linux driver
  (``amdgpu`` times out on the VM's flushes; AMD's DKMS driver does not build on
  its kernel), so the coverage record says ``NOT_RUN`` for AMD until a working
  AMD machine runs it. Intel Arc (oneAPI), physical monitors, desktops other
  than Weston and fractional scaling are not tested; the release notes say what
  was.
* **Window placement on Wayland.** Wayland compositors place windows
  themselves, so Angelo's floating windows open where the compositor puts
  them.

Publishing the installers
=========================

The installers are served from a public Cloudflare R2 bucket, ``angelo-downloads``,
reached only through its custom domain ``downloads.angelo.studio`` (R2 charges no
download egress); its ``r2.dev`` address stays disabled. One folder per version,
whose files are written once and never changed (``scripts/angelo/release_downloads.py``)::

   https://downloads.angelo.studio/<version>/Angelo-<version>-macos-arm64.dmg
   https://downloads.angelo.studio/<version>/Angelo-<version>-windows-x64.msi
   https://downloads.angelo.studio/<version>/SHA256SUMS
   https://downloads.angelo.studio/<version>/<installer>.sha256

Every installer's checksum is at its own address plus ``.sha256`` (since 1.0.6:
a person checking a 1.0.2 download asked for
``Angelo-1.0.2-macos-arm64.dmg.sha256`` and got a 404, because only a platform
added later had one). That file lists the installer and the deltas published
with it; a first publish writes one per installer and lists the same files, with
the same checksums, in ``SHA256SUMS``. ``SHA256SUMS`` covers the files of the
version's first publish. A platform whose
installer is ready later (the Windows installer days after the disk image, or
the other way round) is added to the published version with ``--add-to-version``:
its installer, and any delta with it, go beside the others, and
``<installer>.sha256`` (for example ``Angelo-1.0.1-windows-x64.msi.sha256``)
lists the installer and those deltas; ``SHA256SUMS`` is never rewritten. Each
object is stored with ``Cache-Control: public, max-age=31536000, immutable``,
``Content-Disposition: attachment`` and its type:
``application/x-apple-diskimage``, ``application/x-msi``, ``application/x-xz``
or ``text/plain`` (``SHA256SUMS`` and every ``.sha256``). Both hold ``shasum -a
256`` lines, so ``shasum -a 256 -c <checksum file> --ignore-missing`` checks a
download.

**Once** [Credentials]: the bucket with its custom domain, and an Account API
token with Object Read & Write on that bucket alone. Its S3 key pair and the
account id go in the login Keychain as generic passwords whose account is the
variable's name, under a service of your choice (prompted, so nothing reaches the
shell history)::

   security add-generic-password -U -s <service> -a R2_ACCOUNT_ID -w
   security add-generic-password -U -s <service> -a R2_DOWNLOADS_ACCESS_KEY_ID -w
   security add-generic-password -U -s <service> -a R2_DOWNLOADS_SECRET_ACCESS_KEY -w
   ANGELO_KEYCHAIN_SERVICE=<service> scripts/angelo/publish_installers.sh --check

``--check`` writes a random ``_check/`` object (``no-store``), reads it back,
fetches it from ``https://downloads.angelo.studio`` (proving the domain serves this
bucket), deletes it and confirms it is gone. The wrapper reads only variables not
already in the environment, puts them in the tool's environment and never on a
command line; ``--dry-run`` and ``--verify-only`` never open the Keychain.

**Each release**, after both installers are final, from the repository root::

   python3 scripts/angelo/publish_installers.py --version 1.0.0 \
     --dmg dist/macos/Angelo-1.0.0-macos-arm64.dmg \
     --msi dist/windows/Angelo-1.0.0-windows-x64.msi --dry-run
   ANGELO_KEYCHAIN_SERVICE=<service> scripts/angelo/publish_installers.sh --version 1.0.0 \
     --dmg dist/macos/Angelo-1.0.0-macos-arm64.dmg \
     --msi dist/windows/Angelo-1.0.0-windows-x64.msi

From the second release on, ``--delta dist/deltas/Angelo-<previous>-to-<version>-macos-arm64.delta.tar.xz``
publishes the macOS delta in the same run, beside the installers and listed in
``SHA256SUMS`` (``application/x-xz``). It must be named for this version, be a
delta whose description goes from its named version to this one, and come with
its platform's installer in the same run.

**A platform later**, once the version is published and verified, from a
checkout of that version's own release line (the same command with the late
platform's installer alone, and ``--add-to-version``)::

   ANGELO_KEYCHAIN_SERVICE=<service> scripts/angelo/publish_installers.sh --version 1.0.1 \
     --msi dist/windows/Angelo-1.0.1-windows-x64.msi --add-to-version

An addition takes only the version the checkout builds (``version.label`` in
``scripts/modules/angelo_identity.json``; an identity file without it refuses
every addition, naming the file, while the other modes still run), so a released
version never gains a platform from a later line: 1.0.0, published for macOS
alone, never takes a Windows installer; Windows ships as 1.0.1. This is a guard
rail, not a control: it protects a closed version only while the tool lives on
later lines. Merged into a closed version's own release line (for example
``angelo-v1.0-release``, whose label is 1.0.0), it would allow that version.
**Never merge this tool into a closed version's release line.** A version is
spelled one way only (ASCII digits, no leading zero), so ``01.0.0`` or other
digits never name another folder or delta.

Before sending anything it refuses: a file not named for the version; a Git LFS
pointer; a disk image that ``codesign --verify --strict``, ``stapler validate``
and ``spctl`` (which must say "Notarized Developer ID") do not accept, the same
check ``sign_notarize_macos.py`` ends with, so a disk image is published from a
Mac only; an MSI that is not what the release declares: every publish of an
MSI states ``--msi-signing unsigned`` or ``--msi-signing signed``
(``--allow-unsigned-msi`` is the old spelling of unsigned), and the declaration,
the record the release build wrote for exactly those bytes as its last gate
(``<msi>.signing.json``, ``msi_signing.py``: signed only after the publisher
check, unsigned only when neither the MSI nor its app carries a signature) and
the MSI's own ``DigitalSignature`` stream must all agree, so nothing is ever
published as the other kind by a missing flag or a stale file; and any
object it would write that already exists. A first publish also refuses a
version that holds ``SHA256SUMS``, any platform's installer or any ``.sha256``
already, so its ``SHA256SUMS`` never leaves out a file of the version (to add a
platform, pass ``--add-to-version``). An addition refuses a version without
``SHA256SUMS`` (publish it first), a platform the version already has, and any
state its own verification would reject, read from the bucket through the S3
API (``published_files.coverage``, one rule for both): a file covered twice (a
file ``SHA256SUMS`` and its installer's own ``.sha256`` list with the same
checksum is the first-publish layout, not covered twice), a
file a checksum file lists that does not exist, a ``.sha256`` listing anything
but its installer and its platform's deltas to this version, and an installer
no checksum file covers. It names every object a cut-off publish left; delete
exactly those and run the addition again.

Then it writes. A first publish uploads the installers and deltas, then each
installer's ``.sha256``, then ``SHA256SUMS`` last: once it exists, the version
is complete. An addition writes
each platform's ``<installer>.sha256`` first, then its installer and deltas: every
object an addition writes is named by a checksum file before it exists, so a
run cut off at any point is found, in full, by the next one, and an addition of
the same platform racing it stops at its first write. Every write carries
``If-None-Match: *`` and its real SHA-256 signed in (R2 refuses a body that
changed on the way, and a key that appeared since the check with ``412``).
After its writes, every publishing run, a first publish or an addition, reads
the version from the bucket again and applies the same coverage rule, so a
publish of the same version that ran at the same time (two first publishes of
different platforms, the second losing its ``SHA256SUMS`` with ``412`` after its
installer went up) fails, naming every object it left, instead of succeeding
over an installer no checksum covers. A run whose write fails (``412`` or any
other error) reads the bucket again too, best effort, and names every object it
wrote before it stopped and every leftover the bucket shows, so both racing runs
report.

Then it verifies from the custom domain: ``SHA256SUMS`` and each platform's
``<installer>.sha256``, then every file they list (installers and deltas, given
or not) and every file given, each against the checksum files that cover it (a
file covered by none, or by two that disagree, fails), and each file sent against what was
sent: status 200, ``Content-Length``, ``Content-Type``, ``Cache-Control``,
``Content-Disposition`` and the SHA-256. It never asks the domain for an
installer no checksum file lists, nor, after publishing, for a key the bucket
showed absent: Cloudflare can cache a 404, and a cached 404 on a file a later
addition writes would break that addition's check and give users a 404. It
prints the addresses, the ``.sha256`` files, the website's ``RELEASE.sha256``
values for every installer the version has and the ``--download`` arguments of
this run's files for the feed (a feed naming both platforms after an addition
takes the earlier platform's ``--download`` from its own file, as before).

A ``--verify-only`` run asks the domain for each platform's ``.sha256``, the
ones not yet published included, and for every file a ``.sha256`` lists. Run
shortly before an addition, it can leave a cached 404 on that ``.sha256``; run
during an addition (after its ``.sha256`` went up, before its installer), on the
installer itself (``.dmg`` is among the types Cloudflare caches by default).
When a file the run itself wrote answers 404, the check says so ("answered 404,
but it is the checksum file this run wrote" or "a file this run wrote"): purge
each URL it names from Cloudflare's cache (the dashboard's zone, Caching,
Configuration, Custom Purge, by URL, or ``POST
/client/v4/zones/<zone id>/purge_cache`` with ``{"files":
["https://downloads.angelo.studio/<version>/<installer>.sha256",
"https://downloads.angelo.studio/<version>/<installer>"]}``) and run
``--verify-only`` again; nothing needs publishing again. Run no ``--verify-only``
while an addition is in progress.

The read-back of each file resumes a dropped stream (``published_files.read_back``):
when the body stops short of its ``Content-Length`` or the connection breaks
mid-file, it asks for the rest with ``Range`` and ``If-Range`` on the strong
``ETag`` the ``HEAD`` answer gave, up to ``MAX_RESUMES`` (5) times. A ``206`` must
start where the read stopped. A ``200`` means the file changed, so the read
starts over from zero. Each resume and restart is printed and kept in the file's
``verified`` entry (``resumes``), so a flaky edge is visible, never silent. The
SHA-256 is still the whole file's. On 1.0.9 the edge dropped the 536 MB MSI at
218 MB mid-check, and the publish read as failed though the file was right.

A version published before 1.0.6 has a ``.sha256`` only for a platform added
later (1.0.4's MSI). ``--add-checksum-files`` (only ``--version``, and
``--dry-run``) writes each missing one: for every installer ``SHA256SUMS``
lists, its line and the lines of its platform's deltas, copied from
``SHA256SUMS``, never over a file that exists and only for a version the
coverage rule accepts; then the whole version is verified from the custom
domain, every installer downloaded again and compared with its line::

   scripts/angelo/publish_installers.sh --version 1.0.2 --add-checksum-files

Any of those addresses someone asked for before (a ``--verify-only`` run, or a
person who got the 404) can be a cached 404: purge them as above if the check
names one.

It reads its credentials only from ``R2_ACCOUNT_ID``,
``R2_DOWNLOADS_ACCESS_KEY_ID`` and ``R2_DOWNLOADS_SECRET_ACCESS_KEY``, signs every
request in its header (SigV4, no presigned URL), and prints neither a credential
nor a signature nor R2's error bodies: a failure names the request, the object
and the HTTP status. ``--verify-only`` repeats the public verification of a
published version without credentials, whichever way it was published: every
file its checksum files list is checked against them, and the files given
against the published ones. If a run stops after an upload, nothing links to
what it wrote yet: for a first publish, delete the version's objects and publish
again; for an addition, run it again, and it refuses naming every object the
cut-off left (its ``.sha256`` and whichever of its files went up): delete exactly
those and run it once more. The tool never overwrites an object. The website
links the files only after the verification succeeds.

Tagged publisher input handoff
------------------------------

The Studio cut kit supplies a descriptor manifest to the publisher extracted
from the peeled release tag. The child takes exactly these four option and
value pairs, in any order.

.. code-block:: text

   scripts/angelo/publish_installers.sh --bound-inputs-v1 MANIFEST_FD \
     --cut FULL_COMMIT --version RELEASE_VERSION --verified-sha256 VERIFIED_SHA256

The equivalent Python child is ``python3 -I -B scripts/angelo/publish_installers.py``
with the same arguments. Each option occurs once and uses a separate value.
The version must match the tagged identity. The cut is 40 lower-case hex
digits. The VERIFIED SHA-256 is 64 lower-case hex digits.

The manifest is a UTF-8 JSON object with exactly the following fields.

* ``kind`` is ``angelo-publisher-inputs-1``.
* ``cut``, ``version``, and ``verified_sha256`` repeat the independently
  supplied command values.
* ``files`` is an object keyed by the five canonical basenames
  ``Angelo-<version>-macos-arm64.dmg``,
  ``Angelo-<version>-windows-x64.msi``, ``verify.json``,
  ``Angelo-<version>-windows-x64.msi.signing.json``, and
  ``Angelo-<version>-windows-x64.msi.builder-paths.json``.
  Each entry has exactly ``fd``, ``device``, ``inode``, ``size``, and
  ``sha256``. The first four are JSON integers, with ``device`` and
  ``inode`` taken from ``fstat`` on the handed-off descriptor. ``size`` is
  in bytes and ``sha256`` is 64 lower-case hex digits.

The six descriptors, including the manifest, are distinct inherited
read-only regular file descriptors numbered 3 through 2147483647. Each
names a distinct file object. The manifest and each witness are limited to
4 MiB, and each installer to 5,000,000,000 bytes. The child rejects duplicate
JSON fields, foreign options, path operands, dry run, verify-only, and
signing overrides. Version 1 requires the pair of installers and all three
Windows witnesses. The legacy path CLI continues to publish optional Linux
tarballs with the same detached signature, manifest, and builder-path checks.

The kit owns VERIFIED, the tag check, and the exact selection of all five
files. It must compare the captured objects and their digests with VERIFIED,
check that the selected file identities have remained unchanged through
capture, and supply the resulting manifest and command pins under the
publication and Windows primary locks. It holds both locks until the child
and any subject-consuming subprocesses have exited. The child checks the
manifest tags against those command pins and duplicates the inherited
descriptors before use. A set of replacements supplied together with new
manifest and command pins would require the kit to reject the handoff.

The v1 descriptor implementation requires Linux kernel-enforced
``F_SEAL_WRITE``, ``F_SEAL_GROW``, ``F_SEAL_SHRINK``, and
``F_SEAL_SEAL``. The kit can populate a memfd with the locked, captured
bytes, seal it, then pass a read-only descriptor for that sealed object. The
manifest records the identity of the actual sealed object sent to the child.
Create and seal the manifest after recording the five inputs. A file mode or
an open read-only descriptor alone does not constrain other writable handles.
The child hashes all five objects, checks the MSI's signature stream and
the three Windows witnesses, and uses the captured installer streams for
any PUT. The canonical name supplies the public key and content type.
The bound success record adds ``bound_inputs`` with the cut, VERIFIED digest,
and name-to-size-and-digest map. Feed inputs come from the kit's own custody,
so the bound result reports an empty ``feed_downloads`` list.

**Bound publication remains disabled on every host.** Version 1 has no native
DMG path. The Darwin candidate below has a source qualification gate that
refuses before manifest intake, native checks, credential lookup or R2. The
kit must keep its dispatch guard closed.

Darwin named custody candidate
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The candidate uses ``--bound-inputs-v2`` in place of ``--bound-inputs-v1``
with the same four option-value pairs, cut/version/VERIFIED pins, five file
records, descriptor ownership, size limits and result format. Its manifest
kind is ``angelo-publisher-inputs-2``. It adds exactly one top-level field,
``custody``, with these six fields.

* ``staging_directory`` gives the normalized absolute path of the
  custodian's dedicated read-only-to-the-publisher staging directory. Its
  entries include the five canonical filenames and the manifest as
  ``publisher-inputs.json``.
* ``recovery_workspace`` gives the normalized absolute path of a fresh
  per-attempt directory on the same class of local APFS storage. The
  unprivileged publisher owns it with mode ``0700`` and an empty ACL. Its
  parent is controlled by the custodian. The child creates only
  ``native-dmg.jsonl`` and the temporary ``mount`` directory there.
* ``staging_volume_uuid`` and ``workspace_volume_uuid`` pin the provisioned
  local APFS volumes. The launcher obtains the expected values independently
  of the submitted paths. Both can identify the same volume.
* ``payload_volume_uuid`` pins the HFS volume of the selected exact DMG.
  Obtain it from trusted release evidence for the pinned DMG bytes before
  dispatch. A volume UUID identifies the filesystem, and attachment
  authority comes from the custodian.
* ``mount_owner`` gives the expected Darwin mount owner UID, either root or
  the isolated publisher UID. Supply the qualified value for the attach
  arrangement. UUIDs use canonical lower-case format and are nonzero.

The v2 candidate also requires the macOS and Windows pair. A future bound
Linux addition needs a versioned or explicitly typed descriptor contract
covering the tarball, detached signature and builder-path receipt. The kit
must pin all three, the verifier must check the detached signature and signed
inner manifest against the same frozen tarball that the child streams, and
the detached signature must be published with it. Continue to use the
existing historical signed-Linux path under its existing release policy.

The kit and a trusted root staging custodian have separate roles. The kit
selects the locked source objects and checks their identities and VERIFIED
pins. For a same-volume APFS capture the custodian can use
``fclonefileat(source_fd, staging_dir_fd, canonical_name, flags)`` with a
fresh destination, ``CLONE_NOOWNERCOPY``, and
``CLONE_NOFOLLOW_ANY``. The clone has independent metadata and file
identity. The kit checks the selected source identity through capture and
compares the clone's size and digest with the original independent pins.
The custodian freezes the clone before the kit records its actual identity
in the manifest. It applies the same final custody checks to the other
four objects, then freezes the manifest and staging directory before launch.
The kit hands off independently opened read-only descriptors for those exact
named inodes. Copy-on-write isolates later writes to the source. The kit
must qualify immutability of the named clone itself, including writes
through aliases, pre-existing writable descriptors and mappings, relevant
extended attributes, hard links, ancestor substitution, and the durability
of recovery records. The custodian must keep writable handles and mappings
to the staged objects out of request-controlled processes.

The child requires local, root-mounted APFS with ownership enforced for
each component. Staged files must be regular, root-owned, single-link,
system-immutable objects. The staging directory must be root-owned and
system-immutable. Ancestors are opened relative to checked directory
descriptors from ``/``, refusing symlinks. They must be root-owned and
either on a read-only mount, system-immutable, or free of group/other write
mode and extended ACL grants (the implementation accepts only an empty or
absent ACL in that last case). The named and absolute opens and the
retained descriptor must agree on the staging volume, inode, device, size
and captured modification and change times. The child verifies the staging
and workspace UUIDs through their directory descriptors and checks the mount
identity of all retained and named inputs against the staging mount. The
child hashes the frozen descriptor
against the manifest. It rechecks the named subject and protected ancestry
at native command and stream boundaries. After native verification it
rechecks the launch pins, workspace, manifest and all five input bindings
before Keychain lookup or R2. PUTs continue to read the retained descriptor.

Pinned Darwin launcher
~~~~~~~~~~~~~~~~~~~~~~

Only native arm64 CPython is a candidate. The shell wrapper refuses v2.
The kit would invoke the absolute, canonical CPython executable directly
with ``-I -B -S``, under the isolated publisher UID and with the protected
extracted ``scripts/angelo`` directory as working directory. It must keep
the peeled tag, entry point, imported code, identity, allowlist, interpreter
and its libraries, developer tools, and operating system stable through
child and helper exit.

.. code-block:: text

   PINNED_ABSOLUTE_CPYTHON -I -B -S ./publish_installers.py \
     --bound-inputs-v2 MANIFEST_FD --cut FULL_COMMIT \
     --version RELEASE_VERSION --verified-sha256 VERIFIED_SHA256

The child verifies the running executable path through dyld and checks the
loaded Mach-O CPU type before resolving Darwin
``fstatfs``. Native arm64 is the only admitted ABI.

Start with a cleared environment. Supply ``PATH=/usr/bin:/bin:/usr/sbin:/sbin``,
``LC_ALL=C``, and the publisher account's ``HOME``. If supplied, ``USER``
and ``LOGNAME`` must match that account. Set ``ANGELO_PUBLISH_PYTHON`` to
the exact executable path, and set ``ANGELO_PUBLISH_PYTHON_SHA256`` and
``ANGELO_PUBLISH_STAPLER_SHA256`` to the independently qualified tool
digests. Supply the absolute Xcode ``DEVELOPER_DIR`` and the existing
``ANGELO_XCODE_PIN`` in version/build form. The child checks Xcode's
``version.plist`` and pins ``DEVELOPER_DIR/usr/bin/stapler``. It invokes
that executable with ``/usr/bin/arch -arm64``. The canonical DMG basename
reaches system ``codesign``, pinned stapler, system ``spctl`` and system
``hdiutil``. Native subprocesses receive only the controlled PATH, locale,
home and developer directory. Supply the launcher-selected
``ANGELO_KEYCHAIN_SERVICE`` for the eventual credential lookup via
``/usr/bin/security`` after all local checks. The child rejects other
launch variables, including R2 credentials and toolchain overrides.

This profile trusts the kernel, root custodian, system services, launcher,
native executables and helpers, and the isolated publisher identity. The
request submitter must have no custody authority, root or sudo access,
volume-management authority, access to the publisher identity, or control
of its execution environment (including Xcode tool selection). The
custodian and OS must keep the protected volume and namespace stable for the
whole attempt. Root can clear ``SF_IMMUTABLE``. ``UF_IMMUTABLE`` can
also be cleared by the owner and is insufficient for this profile.
``F_GETPATH`` only reports a pathname and ``/dev/fd`` is scoped to its
opener. Neither supplies custody to a helper that reopens a path.

Owner, locks and recovery
~~~~~~~~~~~~~~~~~~~~~~~~~

The kit owns the attempt from launch through recovery. Under the publication
and Windows primary locks, it must first durably record a pending attempt
in its protected state, binding the cut, VERIFIED digest, frozen image
identity and digest, staging directory, and fresh workspace. If it cannot
arm this guard, it must refuse launch. A restart must reject a conflicting
request while the pending attempt exists, even if kernel locks were lost.
The dedicated clone and mount point are reserved to this transaction. The
reservation must also bind the three volume pins, mount owner, pinned
launcher and teardown custodian to the same attempt. For dispatch, supply
an explicit trusted host reservation that excludes competing changes to
the attachment through device teardown, or an OS-backed custodian that
retains exclusive authority over the exact attachment until teardown
finishes. The integration must validate the reservation or custodian
against the pending attempt and preserve its authority during recovery.
It must account for OS disk arbitration, helper failure, parent death and
device reuse. The kit locks and a fresh ``hdiutil info`` result provide
coordination and evidence. Device names are reusable and ``hdiutil``
provides no atomic compare-and-detach operation.

The Studio source has no such integration. The shipped v2 entry refuses
before manifest intake. If the source qualification gate were opened
without this integration, the native verifier would durably record
``dispatch_refused`` before signature checks, inventory or attach
and report the guarded journal path. Keep the pending attempt in that
case. Only the reservation's custodian can perform teardown.

Before any native command, the child records ``checking`` with the image
and underlying mount-directory identities and flushes the workspace and
log. Before attach it checks ``hdiutil info -plist`` and records
``attaching``. The attach must report one new whole disk and exactly one
mounted slice at the owned point. The child checks that the exact image
path and device/mount map appear in ``hdiutil info -plist``, then records
``attached`` with the device and map before scanning. It opens the raw slice
read-only and requires the kernel to report non-writable media. The mounted
block node and held raw slice must name the same device on the same filesystem.
It opens the root relative to the held workspace, without following links,
and compares its device to the slice, the kernel's mount source and path
to the reported slice and owned mount, and the filesystem to the declared
HFS volume pin and mount owner. It requires local, read-only, non-browsable,
nosuid and nodev flags and enforced ownership. Union, exported, root and
automounted views are refused.

The bound scan enumerates directories through held descriptors, verifies
each opened entry against its no-follow lookup and the root's mount
identity, and reads each regular file through its verified descriptor
through EOF. It refuses lookup, enumeration, read and consistency
failures, filesystem crossings, repeated directories and special entries.
Symbolic link targets are outside the walk under the existing rule policy.
The same builder-path rules and allowlist apply. All scan descriptors,
including the root and raw slice, close before teardown. The child
checks inventory again as corroboration, then the reserved custodian owns
the single non-forced teardown. Completion requires custodian detach
status zero, a fresh inventory free of the
subject, its device entries and mount point, and removal of the original
empty mount directory by identity. The directory removal is synced and
the child writes and fully flushes ``released``. The log preserves the
attach/detach status and diagnostic excerpts, scan failure, or the last
durable state if interrupted. A cleanly detached failed scan can have a
``released`` record and still fail publication.

The kit may ordinarily retire the native guard only after the child and its
subject consumers finish and the journal contains the valid durable
``released`` result for that attempt. The kit checks the attempt identity,
the complete newline-terminated transition history, and the absence of the
owned mount directory. It must ensure the journal and directory metadata
are durably synced before retiring the guard. A failed, timed-out, killed, or
unknown child with absent, incomplete or ambiguous evidence requires guarded
recovery, including if it ended before its first record. Keep both locks,
the frozen inputs, and the workspace until the owner can prove all relevant
processes have exited, no image/helper still consumes the subject, and the
owned mount directory has been cleaned up. On restart reacquire the same
locks before recovery and honor the durable guard throughout. Record the
recovery proof durably before clearing it. Use the exact image and owned
device evidence to investigate. A stale device name, a bare exit status or
mount path alone does not authorize detach. The child neither retries an
ambiguous detach nor issues a broad or forced detach. Native completion
only clears native custody and does not certify upload or read-back.

If the authoritative reservation was lost, preserve the journal, workspace
and frozen inputs and keep the kit guard pending. The host owner first
establishes whether the exact protected image or any helper is still active.
The kit records verified teardown and mount cleanup under the original
attempt, or verified absence of dispatch and consumers when applicable.
Keep the guard armed if ownership or cleanup remains ambiguous. Resume
normal release work only after that proof is durable.

Qualification must cover the actual APFS custody and workspace arrangement
on the target Darwin host, including SDK ABI observations, directory
``fsync`` and ``F_FULLFSYNC``, the recipient identities, all signature
checks, non-root access to the read-only raw slice, the HFS+ image's exact
mount attributes, attach/info/detach results and helper lifetime. Exercise
interruption, reuse and recovery with the live kit. Apple documents
a writable containing folder for ``stapler`` and network access for ticket
validation. If ``validate`` cannot consume this protected arrangement, the
candidate stays disabled until there is a qualified way to validate the
same frozen inode. Offline fixtures exercise the source using stand-ins and
supply no host or kit qualification.

Update feed
===========

After both installers are final (the stapled DMG, the signed MSI), and from the
second release on, the macOS delta from the previous release (the published
disk image, downloaded again and checked against its ``SHA256SUMS``)::

   python3 scripts/angelo/make_update_delta.py --platform macos-arm64 \
     --from-version 1.0.0 --from dist/1.0.0/Angelo-1.0.0-macos-arm64.dmg \
     --to-version 1.0.1 --to dist/macos/Angelo-1.0.1-macos-arm64.dmg --out dist/deltas

   python3 scripts/angelo/sign_update_feed.py build --version 1.0.0 --sequence 1 --first-feed \
     --download macos-arm64=dist/macos/Angelo-1.0.0-macos-arm64.dmg \
     --download windows-x64=dist/windows/Angelo-1.0.0-windows-x64.msi \
     --crash-reports https://console.angelo.studio/api/v1/crash-reports --out payload.json
   python3 scripts/angelo/sign_update_feed.py sign payload.json --key-id <key-id> \
     --kms "$ANGELO_UPDATE_FEED_KMS_KEY" --out stable.json
   python3 scripts/angelo/sign_update_feed.py verify stable.json

``platform=FILE`` names the installer at its published address
(``https://downloads.angelo.studio/<version>/<file name>``) and refuses a file not
named for the version; a link on that host must be that address
(``platform=URL=FILE`` and ``platform=URL=SHA256=SIZE`` remain for other hosts,
but Angelo installs only from ``downloads.angelo.studio``: a release linked
elsewhere is offered as a download). ``--delta macos-arm64=<from>=FILE`` adds a
delta (from the second release on; the older the ``from``, the larger it is, and
a build without a matching delta downloads the disk image), and
``--manual-install`` tells every build to offer this release as a download
instead of installing it.

``build`` refuses an Unreleased changelog entry, a sequence that does not grow
(``--previous`` with the published feed, from the second release on) and any
field the app would refuse; ``sign`` verifies the KMS signature before writing;
``verify`` checks the file exactly as the app does, against the shipped
``update_keys.json``. Announce ``--crash-reports`` only once that endpoint is
deployed (``updates_and_reports.rst``, "The crash-report endpoint"); a feed
without it is valid, and a later feed can add it without a new build.

Rehearsal with a throwaway key (no KMS; delete the folder afterwards)::

   R=$(mktemp -d)
   python3 scripts/angelo/sign_update_feed.py keygen --out $R/key.pem --public-out $R/public.pem
   cp scripts/addons_core/angelo_agent/update_keys.json $R/keys.json
   python3 scripts/angelo/sign_update_feed.py add-key --key-id rehearsal --pem $R/public.pem --keys $R/keys.json
   python3 scripts/angelo/sign_update_feed.py sign payload.json --key-id rehearsal --key-file $R/key.pem --out $R/stable.json
   python3 scripts/angelo/sign_update_feed.py verify $R/stable.json --keys $R/keys.json

Source code
===========

The GNU GPL covers Angelo and the Blender it is built on: every published
binary needs its complete corresponding source. For the tag::

   python3 scripts/angelo/source_release.py list --tag v1.0.0              # what goes in
   python3 scripts/angelo/source_release.py fetch-deps --tag v1.0.0 --out dist/deps
   python3 scripts/angelo/source_release.py archive --tag v1.0.0 --out dist/source \
     --dependency-sources dist/deps

``archive`` refuses a tag that is not ``v`` plus the identity version at that
commit and a Git LFS file without a local object (``git lfs fetch`` first). It
writes ``Angelo-1.0.0-source.tar.xz`` (every tracked file under
``angelo-1.0.0/``, LFS content from the local store, reproducible; Blender's
regression-test data in ``tests/files`` is left out, as Blender's own source
archive does), ``Angelo-1.0.0-dependencies.json`` (the pinned ``lib/*``
submodule commits and, from ``versions.cmake``, every library's version,
license, upstream and Blender-mirror download and checksum),
``Angelo-1.0.0-dependency-sources.tar`` (each library source checked against
its checksum; ``fetch-deps`` downloads them, several gigabytes, from Blender's
``lib-source`` mirror), ``Angelo-1.0.0-source-offer.txt`` and ``SHA256SUMS``.

The written offer is ``release/text/source_offer.txt``: CMake installs it next
to ``copyright.txt`` in both installers (``Angelo.app/Contents/Resources/text``
and the install folder), and ``source_release.py`` writes the same text for the
website. It names ``urls.source`` and ``vendor.contact_email``; both must work
before the first public download.

Community pull requests
=======================

External pull requests arrive on the public mirror repository
(``call-me-sensei-app/angelo``), which normally publishes one squashed snapshot
commit per release (``make_oss_snapshot.sh``). Never click Merge directly on
the public mirror's ``main`` branch while earlier release snapshots are still
ahead of the target release; instead, carry the contribution through the
internal release line and publish it as a **standalone primary-author commit**
on the public mirror right before the target release's snapshot commit so full
GitHub contributor reputation (homepage sidebar, Insights/API contributors,
profile contribution graph, and Merged PR status) is preserved:

* **Internal commit.** Port or cherry-pick the PR onto the target release
  branch in the internal repository keeping the contributor's original
  ``Author`` name, email and date, referencing the public PR number and commit
  in prose (no ``*-by:`` trailers on the internal release line).
* **``AUTHORS`` and ``CHANGELOG.md``.** Add the contributor alphabetically to
  ``AUTHORS`` and credit them (``<name> (@<github>, #<pr>)``) in the release's
  ``CHANGELOG.md`` entry when cutting the release.
* **Two-commit public publish.** Once the previous release snapshot (for
  example ``Angelo 2.3.0``) is on ``call-me-sensei-app/angelo`` ``main``:

  1. Land the community PR first on public ``main`` as its own primary-author
     commit (rebase the PR branch onto the previous release snapshot and merge
     PR ``#<pr>`` directly on GitHub if maintainer edits are enabled, or push a
     standalone commit with the contributor as git ``Author`` and ``Closes #<pr>``;
     if the PR GitHub account differs from the commit email account, also add
     ``Co-authored-by:`` for the PR account so both profiles are credited).
  2. Run ``make_oss_snapshot.sh`` to publish the rest of the release directly
     on top of that commit as the tagged ``v<version>`` snapshot commit.

Angelo 2.4.0 carries:

* PR #1 (``0c39f65317f``): Automatic chat naming from the first task request,
  persisted custom titles with deferred cross-window rename, and external MCP
  task completion/expiry (by yewangqiang / ``@yekailove``; publish on top of
  the ``Angelo 2.3.0`` snapshot first as primary ``Author: yewangqiang
  <yekai000000@gmail.com>`` with
  ``Co-authored-by: KaiYe <11613080+yekailove@users.noreply.github.com>``
  before pushing the rest of ``Angelo 2.4.0``).

Angelo 2.5.0 carries:

* PR #2 (selected fixes from ``01e23147c281``): Conversations popover
  ``plural_`` crash fix, per-row draw isolation, disjoint hover hit rects for
  Rename/Delete, multi-window lease deferral on connection removal, Windows OS
  timezone & day-qualified chat-list timestamps, hidden Windows console for
  background extension sync, model-switch ``switched`` error card, shortened
  repeat external MCP framing, and Windows UTF-8 test fixes (by yewangqiang /
  ``@yekailove``; publish on top of the ``Angelo 2.4.0`` snapshot first as
  primary ``Author: yewangqiang <yekai000000@gmail.com>`` with
  ``Co-authored-by: KaiYe <11613080+yekailove@users.noreply.github.com>``
  before pushing the rest of ``Angelo 2.5.0``).

Angelo 3.2.1 carries:

* PR #8 (``5ec5be94`` on ``call-me-sensei-app/angelo``):
  External MCP ``capabilities.experimental`` object wrapping and
  ``InitializeCapabilitiesTest.test_experimental_capabilities_are_objects``
  (by Maulik Shakya / ``@maulikshakya``, fixes #7; landed cleanly on top of
  ``v3.2.0`` ahead of ``v3.2.1``).

Angelo 4.0.0 carries:

* PR #9 (``075ff0f6c1fc`` on ``call-me-sensei-app/angelo``):
  Snapshot ``submitted_options`` in ``RuntimeContext.begin`` for OpenCode (and
  extended across ACP harnesses) so unpinned turns validate reasoning effort
  cleanly (by ``ClinicalSuppression`` / ``@ClinicalSuppression``; PR #9 was
  auto-closed by the 2026-12-25 base-branch force-push to ``89df2ebeb2``, so
  publish on top of the ``Angelo 3.3.2`` snapshot first as a standalone
  primary-author commit with
  ``Author: ClinicalSuppression <1096269+ClinicalSuppression@users.noreply.github.com>``,
  ``AuthorDate: 2026-12-22T08:44:00Z``, and ``Closes #9`` before running
  ``make_oss_snapshot.sh`` for ``Angelo 4.0.0``).
* PR #12 (``74a71396626f`` on ``call-me-sensei-app/angelo``):
  Server session ``ReferenceStore`` fixed UUID (``OBSERVATION_SESSION_ID``) and
  removal of duplicate ``post.preview`` image carry in ``_collect_confined_images``
  so ``angelo_view`` and ``post.preview`` return pictures cleanly (by
  ``0007heiniger-coder`` / ``@0007heiniger-coder``; PR #12 was auto-closed by
  the 2026-12-25 base-branch force-push to ``89df2ebeb2`` and has
  ``maintainerCanModify=false``, so publish on top of the ``Angelo 3.3.2``
  snapshot first as a standalone primary-author commit with
  ``Author: 0007heiniger-coder <250137967+0007heiniger-coder@users.noreply.github.com>``,
  ``AuthorDate: 2026-12-24T19:45:00Z``, and ``Closes #12`` before running
  ``make_oss_snapshot.sh`` for ``Angelo 4.0.0``).

Upstream Blender fixes
======================

Reviewed fixes Blender has not released yet reach Angelo early by
cherry-picking. The usual source is ``blender-v5.2-release``, where Blender
queues its next 5.2 LTS corrective release.

* **Commits.** Use ``git cherry-pick -x`` onto a ``bugfix/`` branch from the
  release line.

  - The upstream author and date stay as the commit's author; Jack Vinijtrongjit
    <jack@hyperbond.studio> is the committer.
  - The body ends with ``(cherry picked from commit <hash>)``.
  - A ``*-by:`` line in the upstream message becomes prose, for example
    ``Upstream co-author: <name>``, so the release line keeps its no-trailer rule.
* **Credit.** The open-source snapshot is one commit per release
  (``make_oss_snapshot.sh``), so the list below and ``AUTHORS`` are where the
  upstream authors are named. Add a missing author to ``AUTHORS`` the way
  upstream's own ``AUTHORS`` spells them.
* **Tests.** Take the tests an upstream fix brings. A Git LFS file under
  ``tests/files`` is fetched from upstream's LFS store, checked against its
  ``oid``, and stored locally.
* **Later.** When Blender tags the corrective release, merging the tag brings
  the rest, and the picks already applied merge without changes.
* **Not taken.** Upstream's version bump (Angelo keeps reporting the Blender
  release it is based on), and fixes that conflict with Angelo's own code or need
  their own validation. Those wait for the tag merge.

Angelo 1.0.3 carries these 30 fixes from the 5.2.3 candidate (on top of
``v5.2.2``):

* ``dc6fd99b3b6`` Fix: Missing invariants update after ID deletion. (by Bastien Montagne)
* ``1b64146561d`` Fix #161868: Crash when deleting invalid shapekey on blendfile read. (by Bastien Montagne)
* ``13a6e106dfc`` Fix: IDP_group_lookup_float_array checks the wrong property type (by Nick Fratto)
* ``351b6478150`` Fix: Avoid repopulating Image cache from autosave on undo (by Sean Kim)
* ``939c97c5e2f`` Fix: use-after-free passing non-UTF8 file-paths to RNA functions (by Campbell Barton)
* ``ba920ac75a4`` Fix: Cycles: Crash with SSS legacy random walk and emission (by Brecht Van Lommel)
* ``7f51a73732d`` Fix: Cycles: Crash with kernel compilation without hair or SSS (by Brecht Van Lommel)
* ``5e41f0d833f`` Fix: Materials: Potential crashes with unsanitized material slots (by Brecht Van Lommel)
* ``2e54cd605d2`` Fix: Physics: Invalid point cache extra data read (by Brecht Van Lommel)
* ``b0655d2347b`` Fix: Core: Unique naming bug with driver variables, f-modifiers, exporters (by Brecht Van Lommel)
* ``66cb847d730`` Fix: Render: Deadlock drawing render with render stats handler (by Brecht Van Lommel)
* ``4c7f2e6dbf8`` Refactor: Cycles: Remove custom Python thread save/restore (by Brecht Van Lommel)
* ``b612b782138`` Fix #164433: Crash using Bake operator in viewport with hidden object (by Jorn Visser)
* ``c707fe8be12`` Fix #164486: Crash overriding the contexts window & screen with None (by Campbell Barton)
* ``fe0c1a3d1df`` Fix #164323: UV Edge Ring Select hangs in select-sync & vertex selection (by Campbell Barton)
* ``2005e6f9ad7`` Fix  #163701: crash during viewport garbage collector (by Swann Martinez)
* ``a6cc63e7881`` Fix: Image autosave data potentially not populated to cache on file load (by Sean Kim)
* ``32e78d94819`` Fix #158954: Knife breaks under certain conditions (by Philipp Oeser)
* ``765ddb80978`` Fix #164368: Geometry Node tool on pointcloud crashes... (by Philipp Oeser)
* ``cb2d26ab9b7`` Fix: Geometry Node tool misses update if the output is empty (by Philipp Oeser)
* ``19fb59f28e3`` Fix #162536: Crash adding Grease Pencil Opacity modifier (by Philipp Oeser)
* ``9e3977607b9`` Fix #164752: Crash when Texture Painting UDIM with X-axis symmetry (by Philipp Oeser, with Campbell Barton)
* ``e8b7fe175f6`` Fix #164964: Node Tool poll skips unsupported types (by Philipp Oeser)
* ``36c568e7595`` Fix #164105 - glTF: Fix UDIM export with inline material node tree - Backport 5.2 (by Julien Duroure, with Philipp Oeser)
* ``ef20c7b6006`` Fix #164448: Unsaved image edits lost on texture garbage collection (by Brecht Van Lommel, with Philipp Oeser)
* ``126473d1199`` Fix #161954, #163193: Blender runs out VRAM when painting large images (by Miguel Pozo, with Philipp Oeser)
* ``32ede9dba15`` Fix #163193: Texture paint crashes (Vulkan) or freezes (OpenGL) (by Jeroen Bakker)
* ``935493b6cd9`` Fix: glTF: Vertex Color Export - backport 5.2 (by Julien Duroure)
* ``35fea4a8cea`` Fix #163617: bad null handling in UString::ref and UString::c_str call sites (by Jacques Lucke)
* ``c361aec8a86`` Fix #161575: GPU: Properly unbind OpenGL images in destructor (by Thomas Dinges)

And these 8 from Blender 5.3 that upstream had not backported to 5.2. Each
was taken only with a reproduction that fails on Angelo 1.0.2 and passes
with the fix:

* ``96e1a72438b`` Fix #162101: Geometry Nodes: missing relationship update after changing input from Python API (by Jacques Lucke)
* ``7d4ad6d1bd8`` Fix #163000: Geometry Nodes data-block user counts increase on save (by Tibo Stans)
* ``32296898e05`` Fix #163245: Cycles crashes with an Empty as viewport local camera (by Philipp Oeser)
* ``19726af88c0`` Fix #163272: Metal: Allow running Blender without GPU. (by Jeroen Bakker)
* ``16c0e18ebf9`` Fix #162893: ``rv3d.use_clip_planes`` API crashes on edit mode (by Jeroen Bakker)
* ``bf61b59df11`` Fix #164426: Animation: Null check ``object.pose`` when changing action (by YimingWu, with Sybren A. Stüvel)
* ``56a6f5b4ac4`` Fix: Mesh: Uninitialized attributes when adding elements (by Tibo Stans)
* ``050e8f2277b`` Fix #165230: Regression: rendering to the current directory broken (by Sybren A. Stüvel)

Angelo 1.0.11 and 2.0.0 carry this fix from Blender's main branch (5.4), which upstream had not backported to 5.2
or 5.3, taken with ``test_blender_custom_normals_transform.py`` failing on 1.0.11 and passing with it:

* ``8306860f963`` Fix #121831: Applying non-uniform or negative scale breaks custom split normals (by Tariq-Sulley)

Upstream fixed only Blender's Apply operator. Angelo extends it to ``Mesh.transform()`` and ``Mesh.flip_normals()``
(``rna_mesh_api.cc``), which the agent's ``transform_apply`` and scripts bake through, and keeps free custom normals
free in all three (the operator would have stored them in tangent space).

Angelo 2.0.0 carries this fix from Blender's main branch (5.4), which upstream had not backported to 5.3 or 5.2,
taken with ``test_blender_upstream_fix_backports.py`` failing without it (a render in a kept session differed from
the same render in a new one after the denoiser's passes changed) and passing with it:

* ``a78e8dccb9c`` Fix #166217: Cycles: Crashes changing denoisers (by Brecht Van Lommel)

Angelo 2.0.0 also carries these 21 fixes from Blender's main branch (5.4) that upstream had not backported to 5.3.
``test_blender_upstream_fix_backports.py`` fails without the OBJ, USD and bake-write fixes and passes with them;
the others were taken on upstream's review, since a window, a GPU or a damaged file is needed to see them.
One differs from upstream by a line: ``c4713dfec04`` passes the buffer size to ``BLI_path_join``, which 5.3
still takes.

* ``0d1817d58b2`` Fix: avoid crashing when renaming an ID via ui::AbstractView (by Sybren A. Stüvel)
* ``8670d139c74`` Fix: Metal framebuffer completeness errors silent in release builds (by Jeroen Bakker)
* ``54a5bec1430`` Fix: Changing Anisotropic Filtering preference has no effect on images (by Jeroen Bakker)
* ``bb8aade460e`` Fix: Metal: Out of bounds write when binding a high uniform buffer slot (by Clément Foucault)
* ``0982cb7c5f4`` Fix: Metal: Do not bind acceleration structure for stages not using it (by Clément Foucault)
* ``e1572ab87b5`` Fix: Potential nullptr dereference with invalid zones (by Omar Emara)
* ``7d4d20414bc`` Fix #165615: USD import applies parent transform despite resetXformStack (by Leon Zandman)
* ``046cf43eace`` Fix: Metal: Out of bounds read for shaders with high buffer slots (by Clément Foucault)
* ``9bd3e301984`` Fix: Metal: Out of bounds write when binding a high storage buffer slot (by Clément Foucault)
* ``4f97ee24309`` Fix: OBJ import left no active vertex group (by Hans Goudey)
* ``74dea2b7e2c`` Fix: Memory leak computing UV islands without seams (by Hans Goudey)
* ``946babe6b67`` Fix: Undefined behavior adding UV island without inner cuts (by Hans Goudey)
* ``1ab01aa5074`` Fix #165892: Crash when repeat zone contains dangling node (by Omar Emara)
* ``55570b2a31d`` Fix #165827: Cycles viewport HDRI EXR file wrong colorspace (by Oktay Comu)
* ``567c8ff08b4`` Fix: Metal: Initialize capabilities once per backend (by Tibo Stans)
* ``537a8fa6c93`` Fix: GPU: Avoid pass cache races (by Tibo Stans)
* ``5241bf98857`` Fix #165875: Lag when changing various sculpt and paint settings (by Brecht Van Lommel)
* ``380cf800058`` Fix: Geometry Nodes: Crash when unpacking empty bake files (by Tibo Stans)
* ``c4713dfec04`` Fix: Geometry Nodes bake write failures go undetected (by Tibo Stans)
* ``7041b1f7b46`` Fix: Geometry Nodes invalid bake data causes crashes (by Tibo Stans)
* ``d0ee3e1db6f`` Fix: Crash interpolating baked lists with different sizes (by Hans Goudey)

Angelo 2.0.0 also carries these 8 Vulkan and GPU fixes from Blender's main branch (5.4), which upstream had not
backported to 5.3. Blender 5.3.0 makes Vulkan the default on Windows, so Angelo 1.1 is the first release that draws
with it. They were taken on upstream's review and are proven by the Windows build and its T4 GUI round. Five files'
context in 5.3.0 differs from the commits' upstream parent: ``vk_backend.cc``, ``vk_device.cc``, ``vk_device.hh``,
``vk_shader_compiler.cc`` and ``vk_texture.cc``.

* ``88daad5c128`` Fix: Vulkan: texture size limit ignores the width (by Bernhard Wodok)
* ``fc27398118d`` Fix: Vulkan: GPU LUID reported as device UUID (by Bernhard Wodok)
* ``bf6823b64e5`` Fix: Vulkan: No OpenGL fallback when required extensions are missing (by Jeroen Bakker)
* ``859b056add9`` Fix: Vulkan: reported max batch indices is 1 on some devices (by Jeroen Bakker)
* ``21e54d946f1`` Fix: Vulkan reads back texture views of RGB16F/RGB32F textures wrong (by Jeroen Bakker)
* ``ba33d293e36`` Fix #164400: Vulkan: Memory leak using GPU in many short-lived threads (by Jeroen Bakker)
* ``7cdf6305312`` Fix: GPU: Multi draw indirect with zero stride replays first command (by Clément Foucault)
* ``05caad5ac73`` Fix: Vulkan: Missing layout transitions of layered attachments (by Jeroen Bakker)

Angelo 2.0.0 also carries these 4 fixes from Blender's main branch (5.4), which upstream had not backported to 5.3,
named by a source audit of the 1.1 tree (2026-11-13) and taken on upstream's review: each needs a GPU race, an
allocation failure or a compositor zone to see. All four apply to 5.3.0 without a conflict.

* ``f4c57c46d7f`` Fix: EEVEE: Address race condition in HiZ construction (by Mark van de Ruit)
* ``fb8bdeff4de`` Fix: Geometry Nodes: data race in Format String node with varying format strings (by Jacques Lucke)
* ``15baff794d3`` Fix: Vulkan: Invalid copy on storage buffer readback allocation failure (by Jeroen Bakker)
* ``e4c3f014c9f`` Fix: Stale viewer output for viewers inside repeat zones (by Omar Emara)

The same audit found a fault that is open in Blender 5.3.0 and in main, fixed in Angelo 2.0.0 and owed upstream as a
report: on a multires mesh with hidden faces the blur of a mask or weight array (the Pose brush's weight smoothing,
Expand's falloff blur) wrote each visible grid vertex at its grid's place in the node instead of at its own place in
the array. ``scatter_data_visible_grids`` (``mesh_brush_common.hh``) holds the fix, and two tests in
``mesh_brush_common_tests.cc`` fail without it.

Agent runtime
=============

Angelo bundles its agent runtime: a build of OpenAI Codex with the app-server
parameter ``cacheAffinityKey`` (``gpt_launch.rst``, "Agent runtime and prompt
caching"), the custom-provider ``request_compression`` capability, the line,
column, source line and caret of a failed code-mode cell in its error text, and
``code_mode_hold_dynamic_tools``: a code-mode cell kept open while a call to
an Angelo tool (``runtime_launch.HOLD_DYNAMIC_TOOLS``, every one since 1.0.8) is
unanswered, instead of a yield the model polls
(``release/license/agent-runtime/README.txt`` describes each). Since 1.0.8 the
build also emits ``turn/modelInputImages`` and reads
``code_mode_forward_dynamic_tool_images``, the setting that forwards listed
tools' pictures in code mode (``image_proof.py``); Angelo relies on either only
while the pin lists it (``notifications``, ``config_keys``), and the release
checks refuse a build whose schema lacks a pinned notification or whose binary
lacks a pinned setting. The runtime keeps
upstream's version string, so a live eval's plan names the runtime file it ran
and its SHA-256 (``plan.agent_runtime``, ``runtime_identity.py``).
``scripts/addons_core/angelo_agent/agent_runtime.json``
pins it: the Codex version (``0.180.0``), the fork's branch and
commit, the feature and, per platform, the folder in the installed app and its
files. Upstream names are kept, because Codex finds its code-mode host next to
its own executable:

=========  ==================================  ==============================================================
Platform   Installed in                        Files
=========  ==================================  ==============================================================
macOS      ``Angelo.app/Contents/Helpers``     ``codex``, ``codex-code-mode-host`` (arm64)
Windows    ``<install folder>\agent-runtime``  ``codex.exe``, ``codex-code-mode-host.exe``; when present,
                                               ``codex-command-runner.exe`` and
                                               ``codex-windows-sandbox-setup.exe``
Linux      ``<folder>/agent-runtime``          ``codex``, ``codex-code-mode-host`` (x86-64, glibc 2.28)
=========  ==================================  ==============================================================

**Building it.** In the fork, on the pinned commit, as ``ANGELO.md`` there
says (upstream's release profile, then ``strip -S -x`` on macOS). Build both
``codex`` and ``codex-code-mode-host`` on macOS.
``scripts/angelo/build_agent_runtime_macos.sh`` builds both by default. It accepts
individual names after ``<fork checkout> <folder>`` and refuses to start beside another
run's timed benchmark trial (``agent_execution.rst``, "Reproducible validation").
Both ``build_agent_runtime_macos.sh`` and ``build_agent_runtime_linux.sh`` default to
2-stage LLVM Profile-Guided Optimization (``ANGELO_CODEX_PGO=1``, trained offline with
``scripts/angelo/codex_pgo_workload.py`` using the Rust toolchain's ``llvm-profdata``
from ``rustup component add llvm-tools``) and ThinLTO (``ANGELO_CODEX_LTO=thin``, or
``fat`` for single-CGU Fat LTO), with ``-O3 -mcpu=apple-m1`` on macOS and
``-C target-cpu=x86-64-v2`` / ``-O3 -march=x86-64-v2`` on Linux. Set
``ANGELO_CODEX_PGO=0`` for faster non-PGO development builds, or pass
``ANGELO_CODEX_PGO_PROFILE=<merged.profdata>`` to skip Stage 1. Because ``cc-rs``
forwards ``-Cprofile-generate``/``-Cprofile-use`` into Clang, both scripts pass
``-fno-profile-generate``/``-fno-profile-use`` in ``CFLAGS``/``CXXFLAGS`` so C/C++
dependencies compiled with a host Clang of a different LLVM major version do not emit
incompatible ``__llvm_prf_data`` records into Rust's profile section.
On Windows use upstream's MSVC Build Tools, Windows SDK and MSVC environment
with ``scripts\angelo\build_agent_runtime_windows.ps1 -ForkCheckout <checkout>
-OutDir <folder> -CommandRunnerExe <upstream codex-command-runner.exe>``, which
defaults to the same Wave 4C slimmed profile as macOS and Linux
(``codex-angelo`` with ``opt-level=z`` / fat LTO / ``/OPT:REF /OPT:ICF``,
``codex-code-mode-host`` with ``--no-default-features`` and ``panic=unwind``,
and ``codex-windows-sandbox-setup``; pass ``-NoSlim`` for a standard ThinLTO
build); keep the ``.pdb`` files apart (``-DebugDir``), never bundled. Only
``codex-command-runner.exe`` remains OpenAI's unchanged signed release asset of
the pinned tag, checked against its published SHA-256 and valid signature.

4.0.0 pins fork commit ``191289a849e5c0e46d812c1b9b0659b229a4b5dc``
on ``angelo/rust-v0.180.0-4.0.0`` (rebased onto ``rust-v0.180.0``, carrying all Angelo
fork patches and Wave 1–4C performance/slim optimizations from
``274797d5b3477f087e9d002d4e70c0d02738ff3d``). It adds Gemini 4 Neon / Hydrogen
``xhigh`` thinking-level mapping in ``codex-api`` (clamping to ``high`` on Carbon),
adapts the single-pass rollout decoder to 0.180.0's rollout image envelopes, preserves
upstream ``EventMsg`` variant indices, and keeps Rust 1.99.1, V8 152.2.0,
``webpki-roots`` 1.0.12, and ``rustls-webpki`` 0.103.16. 0.180.0 adds seven
under-development off-by-default ``[features]`` keys and removes
``incremental_tools_legacy_gcp`` (109 top-level and 263 feature keys; ``AUTH_INPUTS``
unchanged).

3.0.0 pins fork commit ``4f6ee63cdf6edbea43ad05ac64d47a48614ccf58``
on ``angelo/rust-v0.177.3-3.0.0-perf`` (on top of ``d54276f512e2de462cf9e740e169334606255ff9``).
Codex version (0.177.3), wire/rollout formats, config schema, Rust toolchain (1.99.1),
V8 (152.2.0), ``webpki-roots`` (1.0.12), ``rustls-webpki`` (0.103.16), and external
``Cargo.lock`` packages are unchanged; the branch adds Angelo's Wave-1 and Wave-2 Rust
hot-path optimizations (pipelined stdio JSON-RPC batching, lock-free stream persistence
filtering, chunked rollout writes, CoW history normalization, reusable zstd compression,
wire-exact prompt prefix cache, O(N) WHATWG SSE parser + typed Gemini stream decoding,
circular ``memcpy`` feedback ring + high-volume TRACE filtering, single-pass ``RawValue``
rollout decoding, hardware SHA-256 image digests via ``aws-lc-rs``, disabled-analytics
short-circuit, and cached embedded skills fingerprint; see the fork's ``ANGELO.md``).

2.5.0 pins fork commit ``d54276f512e2de462cf9e740e169334606255ff9``
on ``angelo/rust-v0.177.3-2.5.0``. It carries the Angelo patches from
``4e260c4eff40d2988fe481a414c33b2faf0329a9`` onto ``rust-v0.177.3``, which
lists GPT-6.3 Astra in the bundled catalog. Build both executables from this
revision. The host includes Angelo's image callback changes. The toolchain is
Rust 1.99.1 with V8 152.2.0, webpki-roots 1.0.12 and rustls-webpki 0.103.16.

2.4.0 pins fork commit ``4e260c4eff40d2988fe481a414c33b2faf0329a9`` (branch
``angelo/rust-v0.171.0-2.4.0``, from ``c4aede52c264``): ``codex-rs/Cargo.lock`` refreshes ``webpki-roots``
from 1.0.11 to 1.0.12 (the newest on crates.io, matching the trust-store gate); Codex version (0.171.0),
V8 (152.2.0), ``rustls-webpki`` (0.103.16), patches and config schema are unchanged.

2.1.0 pins fork commit ``c4aede52c264e8b3bd1f8b81fea2263000e9dc2d`` (branch
``angelo/rust-v0.171.0-2.1.0``, from ``6077550be477``): the fork rebased onto rust-v0.171.0, the
newest stable Codex (2026-11-19), with every 0.170 patch carried and three added. Two came with the 2.1.0 re-cut:
a scheduled retry's notice names its wait and what it is for (``retryDelayMs``, ``retryWaitKind``), the first
server-advised WebSocket retry included (Ruling 34), and every HTTP streaming request bounds each attempt's wait
for its response to start by the provider's stream idle limit (Ruling 31, the Neon miss). The first is
``codex app-server --ignore-user-config`` (``app_server_flags`` in the pin), under which the runtime reads neither
the person's ``$CODEX_HOME/config.toml``, ``.env`` nor global ``AGENTS.md`` and writes nothing into that folder's
configuration or instructions, while the sign-in kept there and the ``-c`` settings apply (the fork's
``ANGELO.md``). The pin records that the build accepts the option; it passes nothing by itself. Angelo's launch
passes each listed argument and refuses to start a runtime whose pin lacks ``--ignore-user-config``; the release
checks refuse such a pin and a build whose ``codex app-server --help`` lacks one (the paragraphs below). 0.171 moves
the Rust toolchain to 1.99.1, so every platform's build of this commit is cold. V8
(152.2.0) and ``webpki-roots`` (1.0.11) are unchanged. 0.171 adds three top-level ``config.toml`` keys
(``code_mode``, ``responses``, ``rollout_trace``), none of which the runtime reads from the person's file under the
launch option. On the macOS build (2026-11-20) the agent-runtime release check passes, ``codex app-server --help``
lists the option, and the recorded endpoint tool layouts are unchanged from 0.170. The notices, regenerated over the
macOS, Windows and Linux targets, cover 947 crates (894 for macOS and Windows alone). Commits after this one on the fork's branch change only tests and line wrapping. The paragraph below is the
0.170 pin this one replaces; its first-request cache measurement was taken on the 0.170 build and has not been
repeated on this one.

2.1.0's candidate before that pinned fork commit ``5335407a9fedcc3bb338be7609ba70daaf747097`` (branch ``angelo/rust-v0.170.0``): the fork
rebased onto rust-v0.170.0, the first stable Codex whose bundled catalog lists GPT-6.2 Astra and Sol, which a team
connection, the OpenAI API mode and a custom endpoint read (``gpt_launch.rst``, "Model IDs"). Every patch is carried
except the per-input provider check, which upstream's own change (#59503) made unnecessary by no longer building
the configuration on each input. Added: ``turn/start.promptCacheTtl`` (``30m`` or ``12h``), exposing Codex's per-turn
prompt-cache lifetime (#59480) to the app-server, and ``image()`` ignoring a non-string second argument. Same V8
152.2.0 assets as 0.166; no external dependency change (the generated notices check every crate against the lock).
The branch head after that commit adds only test expectations (``core/tests``), which no shipped binary contains. The
recorded endpoint tool layouts are unchanged from 0.166 (recaptured 2026-11-18).
The first-request cache was measured against the 0.166 pin on 2026-11-18 (``codex_cache_fork_check.py``, the
bench ChatGPT subscription, Windows, 4 chats per arm with a warm-up):

* GPT-6.2 Sol, prediction fork: 0.170 cached 27,392 of 27,603 input tokens and 0.166 cached 27,520 of 27,569, on
  every chat.
* Fresh threads: 1 of 4 hit on 0.170 and 2 of 4 on 0.166, which is server routing at this sample size.
* GPT-6.2 Astra on 0.170 (2 chats): its forks cached 27,392 of 27,545.
* Times to the first event overlap (0.170 fork: 3.4 to 7.0 s; 0.166: 3.1 to 5.4 s, plus one 53.7 s outlier), so no
  latency claim rests on this.
* The 0.170 Sol warm-up met "Selected model is at capacity" once; Codex reconnected and finished it.

On Linux, ``scripts/angelo/build_agent_runtime_linux.sh <fork checkout> <folder>``
builds the pin's Linux programs for its ``rust_target``
(``x86_64-unknown-linux-gnu``) on a system with the pin's ``glibc_ceiling``
(2.28: Rocky Linux 8, upstream Blender's Linux build floor), with OpenAI's
``rusty-v8`` release artifacts for the target checked against the fork's
``third_party/v8`` checksum manifest, as upstream's own release does, and
OpenSSL linked statically (the fork's own pinned version, read from its musl
release script; Rocky 8's ``libssl.so.1.1`` is absent from Ubuntu 22.04+ and
Fedora: ``codex-http-client`` depends on ``native-tls``, which links OpenSSL on
Linux, yet references only its error type; requests go through ``reqwest`` with
rustls and the system's roots, so nothing reads OpenSSL's configuration or CA
folder, ``/usr/local/ssl``); it keeps each binary's debug info apart
(``<folder>.debug``, never bundled), strips with ``--strip-unneeded`` and runs
``release_checks.py agent-runtime <folder> --platform linux``, which reads the
ELF headers itself (``elf_info.py``) and refuses any binary needing a newer
glibc or any shared library outside the pin's ``system_libraries`` (glibc's own
and ``libgcc_s``). Codex's own Linux command sandbox (bubblewrap, which needs unprivileged
user namespaces that Ubuntu 24.04 restricts) is not bundled, and no command runs
under it: Angelo turns Codex's shell tool off and declines every approval. Codex
still runs one capability probe of the system's ``bwrap`` (below). Measured on Ubuntu 24.04
(AppArmor restricting unprivileged user namespaces, ``bwrap 0.9.0``): bubblewrap
cannot set up its user namespace there (``codex sandbox linux`` fails), and at
every app-server start Codex runs a capability probe
(``bwrap --unshare-user --unshare-net --ro-bind / / /bin/true``) found by PATH
lookup. Every start of Angelo's own runtime gets one set of rules
(``runtime_environment.for_agent_runtime``), applied once inside
``child_process.popen``/``run`` to any program ``is_agent_runtime`` names, so a
caller cannot skip them: no dynamic-loader variables on any platform, and on
Linux ``PATH=/usr/sbin:/usr/bin:/sbin:/bin`` (root-owned folders only:
``SYSTEM_PATH``). ``test_native_runtime_launch_sites`` finds every process
start in the add-on (``subprocess``, ``os.exec*``/``spawn*``/``posix_spawn*``,
``asyncio`` subprocesses, under any alias, in every subpackage) and fails one
that bypasses ``child_process`` unless it is listed with its reason ("never the
agent runtime: ..."). Only the browser sign-in (``codex login`` without an API
key) keeps the person's PATH, on purpose: it opens the sign-in page through
their browser opener (``xdg-open``), whose browser may live in ``/snap/bin`` or
a Nix profile; ``login status`` and the API-key sign-in start no program and get
``SYSTEM_PATH``. On NixOS ``SYSTEM_PATH`` holds almost nothing, which is fine for
Angelo's runtime (it finds its code-mode host beside itself and needs no other
program); git metadata in turns is then absent. Every platform's launch also
sets ``features.shell_snapshot=false`` (the snapshot started the person's login
shell for shell tools Angelo does not offer) and ``notify=[]``: the person's
Codex ``notify`` program, which runs after every turn with the turn's text
whatever ``features.hooks`` says, never runs for an Angelo thread. **The
person's own Codex config never applies to an Angelo thread**, on every
platform (coordinator rulings of 2026-11-20): the runtime's app-server starts
with ``--ignore-user-config`` (the fork's flag, as ``codex exec`` has it), so
``$CODEX_HOME/config.toml``, ``.env`` and the person's ``AGENTS.md`` are not
loaded, nothing is written there, and the sign-in still comes from
``CODEX_HOME`` (``auth.json``, or the keyring entry keyed by that folder). Of
that file Angelo hands on only what Codex's sign-in configuration reads
(``cli_auth_credentials_store``, ``forced_login_method``,
``forced_chatgpt_workspace_id``, and the ``[features]`` boolean
``secret_auth_storage``, the keyring backend: ``runtime_launch.SIGN_IN_KEYS``,
``SIGN_IN_FEATURES``; derived from the fork's auth code per pin by
``scripts/angelo/codex_config_inputs.py``, which follows both builders of the
auth configuration and their callees, prints where else the fork reads each
input, and stops with an error, never a smaller set, when that code changes
shape), except what is ruled out (``codex_config_keys.NOT_PASSED_ON``):
``chatgpt_base_url``, and the HTTP features ``respect_system_proxy``,
``system_proxy_fallback`` and ``psp``, which the sign-in reads but which
shape every Codex request, Angelo's model turns too, so
Angelo's network contract decides (agents follow ``HTTPS_PROXY``/``NO_PROXY``,
no PAC; ``enterprise_policy.rst``) and the fork's default or an admin layer
applies. Also an analytics or feedback opt-out (``OPT_OUTS``). Values are TOML
strings Codex reads back exactly. Codex's state database and logs for Angelo threads live in Angelo's
private state folder (``codex-state``: ``sqlite_home``, ``log_dir``); a chat
made before 2.1.0 is still listed and resumes there (its new database fills
from the rollouts; checked on Linux with Codex 0.166 then 0.171). Every start
through ``child_process`` (``popen``, ``run``, a ``ChildProcess`` constructed
directly) and, before a Windows shim's rewrite, ``cli_runtime.runtime_command``
is decided on every program the OS may run (``agent_runtime.check_start``):
``executable=`` over ``argv[0]``, bytes decoded, a relative path joined to
``cwd`` and to the parent's working folder, a bare name looked up on the
child's own PATH, and on Windows CreateProcess's own rules (``.exe`` appended
to a path without an extension; a bare name also searched in the parent's
folders and PATH). When one of them is the runtime, only the command lines
Angelo builds pass:
the app-server with the flag first and only ``--listen stdio://`` and ``-c``
after it, ``login`` (``status``, ``--with-api-key``) with at most the
credential-store option, ``--version``, and the model-catalog listings
``runtime_listing.catalog_listing`` builds, the one builder ``endpoint_catalog``
uses: ``debug models --bundled`` (it loads no configuration), and for each wire
the pin lists (``wire_apis``, each spelled ``[a-z][a-z0-9_]*``, which the
release checks also require) ``debug models`` with exactly the throwaway
provider's three ``-c`` settings on that wire. That one loads the
configuration and sign-in of ``CODEX_HOME`` and has no
``--ignore-user-config``, so it starts only when ``CODEX_HOME`` (the exact
name; any case only on Windows) is one absolute path whose real path is a
listing folder directly in Angelo's scratch root, never a link or junction.
One builder, so a listing can never drift from the check; a refused listing is
never cached as "no catalog", so the next launch says it again rather than
running without one. Any other root
options before a subcommand, ``exec``, ``review``, ``resume`` and the terminal
UI are refused, and so is any wrapper argument (``env``, ``sh -c``), string or
``shell=True`` command that names the runtime's file or the bundled runtime's
folder, as configured or resolved; all translated. A spelling that names
neither (another symlink to the file, a computed path inside a shell string)
is not recognised: Angelo builds none, and the inventory test lists every start
that does not go through ``child_process``.
A pin whose ``app_server_flags`` does not list the flag names a build without
it: Angelo refuses to start that runtime, never loading the person's config
instead, and the release gates refuse to ship that pin
(``release_checks.pin_problems``: ``agent-runtime``, the macOS signing check,
and ``build_release_windows.ps1`` before it configures the build); ``release_checks`` also asks ``codex app-server --help`` for each
pinned flag. A release build whose runtime is missing or quarantined refuses
("Reinstall Angelo") rather than running the person's own Codex. Inside
Angelo a person's ``openai_base_url`` or ``chatgpt_base_url`` (and FedRAMP
routing set there) no longer applies: the endpoint is the sign-in's own default,
and Angelo's custom-endpoint setting is the way to route through a gateway. A
system-wide or managed layer (``/etc/codex/config.toml``,
``managed_config.toml``, MDM, cloud requirements) still loads: admin policy,
whose MCP servers or plugins Angelo does not disable by name. The per-key pins
stay (OTEL export and logging off, memories off, no ``history.jsonl`` entries,
approvals to Angelo's client, no project ``.codex`` layer:
``project_root_markers=[]``) against those layers and for the person's own
Codex. Under the flag Codex still looks in ``CODEX_HOME`` for the person's
skills, ``rules/*.rules``, ``hooks.json`` and ``agents/*.toml``; Angelo's pins
keep each out (host skill discovery skipped, the shell tool, hooks and Codex's
own agents off), and ``test_native_codex_config_keys`` fails if one is dropped.
``codex login`` and ``login status`` take no such flag at the pin and still read
the person's whole ``config.toml``, so a key the pinned build refuses there
blocks sign-in inside Angelo (a fork ``login --ignore-user-config`` is open).
**The one exception:** ``ANGELO_AGENT_RUNTIME=off`` in a release build is the
person's explicit choice of their own Codex, whose own settings then apply; the
chat says so once (``agent_runtime.OWN_CODEX``). **Known limit (until the fork
has a thread-store folder):** Angelo's threads (rollouts) are still written to
``CODEX_HOME/sessions``, beside the person's own Codex sessions, when they share
the ChatGPT-plan sign-in. Every top-level and ``[features]`` key of the pinned
fork's ``config.schema.json`` (109 and 263 at 0.180.0: 30 pinned, 5 passed on, 74
the fork's default; 24, 1 and 238) is classified in
``tests/python/angelo_agent/codex_config_keys.py``;
``test_native_codex_config_keys`` checks both ways (each pinned key is set, each
key a launch sets is pinned or passed on) and fails when the pin's fork moves
until the lists are regenerated (``scripts/angelo/codex_config_inputs.py --fork
<checkout>``) and each new key classified. A full agent turn on 24.04 has
not been run (it needs a billed sign-in): unproven. Linux has no OS code signing;
the release's signed file manifest covers these files. The build maps its own
folders (the fork, the Cargo and rustup homes, the output and the builder's
home) out of Rust panic locations and C ``__FILE__`` strings
(``--remap-path-prefix``, ``-ffile-prefix-map``), installs the static OpenSSL
under the generic ``/usr/local`` prefix (OpenSSL compiles its prefix in), and
ends with ``release_checks.py builder-paths`` on the result. The ELF check also
requires the system's program interpreter, ``$ORIGIN``-only search folders and
every needed symbol version within the pin's ``version_ceilings``. The macOS
recipe, ``build_agent_runtime_macos.sh``, also remaps Rust and native source
paths and checks both stripped helpers with ``release_checks.py builder-paths``.

1.1.1 pins fork commit ``caab709d09b56e552daa83c5f640996325affeb0`` (branch
``angelo/rust-v0.166.0-gemini-wire``): 1.0.11's commit plus the native Gemini wire (``wire_api = "gemini"``,
``agent_runtime.json`` ``wire_apis``) that Gemini 4 Carbon runs on (``ai_providers.rst``, "Gemini 4 Carbon"), and
the config schema fixture regenerated for the new wire value (``just write-config-schema``). No dependency or lock
change. The release checks run ``codex debug models`` with a provider on each pinned wire
(offline, no request); a build without the wire refuses it.

**When the pin moves, record the runtimes' tool layouts again.** Test connection
for an organization's model server imitates the requests the runtimes send
(``endpoint_check_tools``; ``ai_providers.rst``, "Test connection"), and a fork
rebase may change where tools ride (a Responses Lite item, a namespace,
``parallel_tool_calls``). With the new build, on Mac 1 through a queue slot
(it launches Codex and Claude Code against a recorder on 127.0.0.1; no key, no
model, nothing billed)::

   python3 tests/python/angelo_agent/capture_endpoint_tool_layouts.py --codex <the new codex> \
       --built-from <its fork commit> [--fork <fork checkout>] --write

and commit ``tests/python/angelo_agent/fixtures/endpoint_tool_layouts.json``. The
fixture names the commit the codex was really built from; a build from another
commit than the pin needs ``--fork``, which records the files between the two,
and counts only while each is one no request depends on (the generated config
schema, documentation). Set ``ANGELO_CODEX_FORK`` to a fork checkout to have the
test verify that record with git.
``test_native_endpoint_tool_layouts.py`` fails while the fixture names another
pin, and while any request Test connection sends departs from the recorded
layout of the runtime and tool shape it stands for; fix the check, never the
fixture, when the runtime's own form moved.

1.0.11 pins fork commit ``2dfdc4c72e3b497b2c463bce3631eec05475cb3c``: 1.0.10's commit plus the hold of a
code-mode cell in a step without an instant-interrupt token (Angelo launches with instant interrupt off, so
1.0.10's runtime never held a waiting call). The change is in ``codex-core`` alone, with no dependency or lock
change; build every pinned executable from this commit as usual. Every release stage runs
``test_native_codex_approval_hold.py`` on the exact
bundled ``codex`` (``build_release_macos.sh``, ``windows_release_validate.ps1``), and a skip fails it.

The 1.0.10 trust refresh uses fork commit
``0ffcb4dbb1e2e310dd375d50911ea667c22f2210``, webpki-roots 1.0.11 and unchanged
rustls-webpki 0.103.16. The hosts and Windows setup helper contain Rust TLS
clients and embedded anchors, so their old binaries cannot be reused for this
refresh. Its reviewed build input records the raw source archive separately
from the lock overlay that normalizes only local workspace versions to the
already-declared 0.166.0; compile that exact input with ``--offline --locked``.
Bind the host's platform-specific V8 archive and binding hashes as well. Keep
``SHA256SUMS`` and that build provenance beside the output. Put the files in
one folder and check it::

   python3 scripts/angelo/release_checks.py agent-runtime <folder> [--platform macos|windows|linux]

It refuses a missing or wrong-platform file (an arm64 Mach-O executable on
macOS, an x64 PE executable on Windows), a Windows file listed in
``upstream_signed`` without OpenAI's embedded signature, a version other than
the pin (``codex --version``) and a build without the parameter, a pinned request field (``request_fields``) or a
pinned notification in its app-server schema (``codex app-server
generate-json-schema``: stock Codex reports the same version), a build that
does not speak a pinned model-provider wire (``wire_apis``: ``codex debug
models`` with a provider on it), and a build that does not read a pinned
provider capability (``provider_capabilities``, ``runtime_capabilities.py``):
``codex features list`` with a throwaway provider declaring each pinned value
must load, and with an unpinned value must be refused as an unknown variant,
because Codex ignores a capability it does not read. Every
``capabilities.<name>`` Angelo writes into a provider must be pinned
(``test_native_runtime_capabilities``). All run offline and write only to a
temporary ``CODEX_HOME``; ``--no-run`` checks another platform's folder without
running it. ``windows_agent_runtime_check.ps1`` and the Windows release build
(``Assert-RuntimeWires``, ``Assert-RuntimeCapabilities``) run the same probes.

**Release builds require it.** ``build_release_macos.sh`` stops without
``ANGELO_AGENT_RUNTIME_DIR``, runs that check and configures with
``-DANGELO_AGENT_RUNTIME_DIR`` and ``-DANGELO_REQUIRE_AGENT_RUNTIME=ON``
(``build_files/cmake/angelo_agent_runtime.cmake``, which installs exactly the
pinned files, refuses a folder missing one and, for a release, installs the
pin's ``release_marker``: the app then refuses any path in
``ANGELO_AGENT_RUNTIME`` and accepts only ``off``).
``build_release_windows.ps1`` takes ``-AgentRuntimeDir`` (or
``ANGELO_AGENT_RUNTIME_DIR``) and checks the same in PowerShell, plus OpenAI's
valid signature on the retained command runner (``Get-AuthenticodeSignature``),
before anything compiles: both platforms find the runtime the same way, in the folder
``ANGELO_AGENT_RUNTIME_DIR`` names on the build machine. After the build the
installed copies must be the checked files byte for byte, and the manifest
records each file's SHA-256. Without the folder the script stops at once with
what to supply; ``-AllowMissing agent-runtime`` builds a rehearsal without it
(the manifest's ``agent_runtime`` and ``release_equivalent`` say so, and Codex
connections then use the person's own Codex), and ``-Sign`` refuses it.
``test_blender_release_features`` fails on a full-feature build without the
runtime and checks a bundled one's version and parameter.

**Signing.** macOS signs both executables with Angelo's identity (`Entitlements`_).
On Windows the pin's ``upstream_signed`` list contains only the unchanged
``codex-command-runner.exe``, which keeps OpenAI's own valid Authenticode
signature (``upstream_signer``). ``sign_windows.ps1`` never signs, re-signs or
strips it, and refuses an invalid or different signer. The rebuilt
``codex.exe``, ``codex-code-mode-host.exe`` and ``codex-windows-sandbox-setup.exe``
are signed with Angelo's certificate and may never keep another signer's.
The signer derives these key files from the pin, not a codex-only allowlist.
``-Mode VerifyMsi`` requires OpenAI's signature on the command runner, Angelo's
on all three rebuilt executables, and exactly the pinned files in the MSI's
``agent-runtime`` folder.

**Checking the installed runtime.** ``windows_agent_runtime_check.ps1`` takes
``-Msi`` (unpacked with ``msiexec /a``) or ``-InstallDir``: exactly the pinned
files, byte for byte the source folder's (``-SourceRuntimeDir``), the release
marker (``-Release``), the signatures above (``-ExpectSigned`` once signed),
then, from that folder, ``codex.exe --version``, the app-server schema's
``cacheAffinityKey`` and an ``initialize`` over standard input whose user agent
must name the pinned version, as the app requires of every runtime process.
``windows_release_validate.ps1`` runs it on every MSI it validates.

**On a cloud validation machine.** ``gcp_windows_validate.sh agent-runtime
<folder>`` (a Compute Engine Windows machine in your own Google Cloud project,
named by the ``ANGELO_GCP_*`` settings) checks a Windows runtime folder locally
(``release_checks.py``, its ``SHA256SUMS``) and uploads the pinned files with
their sums to that machine's storage bucket; a ``release-build`` then fetches
them into ``C:\angelo\agent-runtime``, checks the sums again and builds with it
as ``ANGELO_AGENT_RUNTIME_DIR``.

**Notices.** ``release/license/agent-runtime`` (installed with the rest of
``release/license``): Codex's Apache-2.0 ``LICENSE.txt`` and ``NOTICE.txt``
from the pinned commit, ``README.txt`` (what is bundled, the modification and
where its source is) and ``THIRD-PARTY-NOTICES.txt``. Upstream publishes no
notices for the binaries, so ``agent_runtime_notices.py`` writes them from the
fork's ``Cargo.lock`` at the pinned commit: every run-time crate of the pinned
programs for both platform targets with its license texts, and the components
of V8 linked into the code-mode host. Rerun it whenever the pin changes::

   python3 scripts/angelo/agent_runtime_notices.py --fork <Codex fork checkout>

It reads the fork through ``git archive`` and ``cargo metadata --offline``
(the crates must be in Cargo's cache, as after a build of the runtime) and
changes nothing there. ``test_native_agent_runtime_notices.py`` checks that the
notices are this pin's.

``release/license/web-preview`` holds the licenses of what the live web preview
bundles: three.js and the five libraries it ships prebuilt (Draco and Basis
Universal, Apache-2.0, with Basis Universal's NOTICE; meshoptimizer, KTX-Parse
and zstddec, MIT), byte for byte from each project's repository, and a
``README.txt`` listing every file of ``web_preview/vendor/three`` under its
component. ``test_native_web_preview_notices.py`` fails on a bundled file
without a component or a component without its license; refresh the texts
whenever three.js is refreshed (``web_export.rst``, "Three.js is bundled").

**Returning to stock Codex.** Once upstream ships an equivalent of the
parameter (openai/codex#21796), point the pin at that release's binaries,
drop the fork from the README and the notices' modification statement, and
keep the release checks: they then guard the upstream build.

Nothing is written inside the app
=================================

A launch never writes inside the installed app. In a macOS bundle a new file
breaks the code signature's sealed resources: ``codesign --verify --deep
--strict`` then fails ("a sealed resource is missing or invalid") and macOS can
call the app damaged, and Sparkle's updates need the bundle sealed. In a
Windows install folder it leaves files Windows Installer does not own, in the
way of repair and updates. Stock Blender writes Python bytecode
(``__pycache__``) next to every module it imports: a build without the
measures below wrote 806 ``.pyc`` files (in 68 new folders) into its bundle on
one headless launch with the add-on, and 25 more on the next, a window launch:
the standard library, Blender's ``scripts`` (startup, modules, the bundled
add-ons) and 376 files of
``angelo_agent``. Where the folder is not writable (another user,
Program Files, a bundle macOS protects from a terminal without App Management
permission), Python silently compiled every module again on every launch
instead.

* **Angelo's interpreter**: before Python starts,
  ``source/blender/python/intern/bpy_interface_pycache.cc`` sets
  ``PyConfig.pycache_prefix`` to ``<bpy.app.cachedir>/pycache/<build hash>``:
  ``~/Library/Caches/Angelo/pycache/<hash>`` on macOS,
  ``%LOCALAPPDATA%\Angelo\Cache\pycache\<hash>`` on Windows. Python mirrors
  each source's absolute path below it, so two installs never share a file,
  and an updated build never reads another build's bytecode. A build without
  build information uses ``dev-<major>.<minor>``. An explicit absolute
  ``PYTHONPYCACHEPREFIX`` chooses the folder and an explicit
  ``PYTHONDONTWRITEBYTECODE`` turns writing off, as for a standalone Python,
  although Blender's isolated configuration ignores the environment otherwise.
  A relative ``PYTHONPYCACHEPREFIX`` is relative to the working folder, which
  can be inside the app (from there it wrote 509 entries into
  ``Contents/Resources``), so it turns writing off; so does a missing cache
  folder. So does an absolute folder, explicit or default, whose bytecode would
  land inside the installed app: one inside it, or ``/`` (a drive root, any
  ancestor) whose mirror of the app's sources lands inside it. The check
  compares resolved paths (symbolic links, ``..``, and case where file names
  compare without it) against the program's folder (the whole ``<name>.app``
  on macOS) and the bundled Python's folder. Without it, Angelo's own
  interpreter wrote its startup modules (``encodings``) there before
  ``sitecustomize`` could refuse the folder.
* **Its children**: ``bpy.app.python_args`` (which Blender's extension system
  passes to ``sys.executable``) carries ``-X pycache_prefix=<folder>`` (``-B``
  while writing is off), and the folder is in ``ANGELO_PYCACHE_PREFIX``: the
  bundled ``sitecustomize.py`` gives it to any other child of the bundled
  Python, such as a ``multiprocessing`` worker (``-I`` makes those ignore
  ``PYTHONPYCACHEPREFIX``).
* **Every child inherits the decision before it starts**: a child imports
  modules before ``sitecustomize`` runs (the codec of a non-UTF-8 locale or
  of ``PYTHONIOENCODING``, ``warnings`` for ``-W`` or ``PYTHONWARNINGS``) or
  never runs it (pip's isolated build puts its own ``sitecustomize`` first;
  ``-S``). Under ``-O``, ``-OO`` or ``PYTHONOPTIMIZE`` those read ``opt-N``
  files, which the app does not ship, and wrote them beside their sources:
  one file per such run, 46 from two ``pip install`` runs of source
  distributions, each breaking the seal. So ``sitecustomize.py``, which
  Angelo's own interpreter runs as it starts and before it can start
  anything, also exports its decision into the process environment:
  ``PYTHONPYCACHEPREFIX`` set to the absolute folder, or
  ``PYTHONDONTWRITEBYTECODE=1`` with no prefix. Each child reads it while its
  interpreter initializes, so all of its bytecode goes to the per-user
  folder or nowhere, whatever it imports first and whether or not it runs
  ``sitecustomize``; each child that runs it exports the same again. Angelo's
  folder replaces a person's own ``PYTHONPYCACHEPREFIX`` or ``-X
  pycache_prefix`` for its processes and their children. A run of the bundled
  Python with no Angelo parent keeps a person's absolute prefix, and
  otherwise writes no bytecode. In every case a folder that is relative,
  would put bytecode inside the app (inside it, or ``/`` or another ancestor
  whose mirror lands inside it), or cannot be written means no bytecode at
  all, never bytecode beside a source. The check compares the install
  folder as written and resolved, since Python mirrors the path as written
  (a SUBST or mapped drive, a link such as ``/var``). Optimized bytecode for
  the whole library (102.6 MB) is not shipped; only the startup modules' (see
  below). The update installer never hands the old build's decision to the
  relaunched app (``update_install.SET_BY_ANGELO``): the new build chooses its
  own folder.
* **Everything the app ships is precompiled**: a child can bypass
  ``sitecustomize`` or import modules before it: pip's isolated build of a
  source distribution puts its own ``sitecustomize`` first (43 ``.pyc`` files
  in the bundle from one ``pip install`` started as an add-on starts it), so
  does any ``sitecustomize`` on ``PYTHONPATH``; a venv made from the bundled
  Python; ``-S``; ``-W``, ``-X dev``, ``PYTHONWARNINGS``, ``-X
  frozen_modules=off`` or a user ``.pth`` file; the shipped commands in
  ``scripts/angelo`` under any of those wrote into ``scripts`` too. The install
  step (``build_files/cmake/angelo_python_bytecode.cmake``) therefore compiles
  every module of the bundled library (``site-packages`` included) and of
  Blender's ``scripts`` with the installed interpreter
  (``build_files/utils/angelo_python_bytecode.py``): 3,178 modules on macOS,
  none that cannot compile, as checked hash-based ``.pyc`` (PEP 552). Such a
  child finds valid bytecode and writes none; the files are valid whatever time
  an installer gives the sources, an edited source is compiled again, and an
  incremental install recompiles only what changed.
  ``release_checks.is_build_bytecode`` recognises them, so staging keeps them
  and drops anything Python wrote.
* **Angelo reads the bytecode it ships**: a bytecode folder makes Python look
  only there, so Angelo's interpreter used to ignore these files and compiled
  every module it imported whenever its folder was empty or could not be
  written: a new home or a sandbox, ``PYTHONDONTWRITEBYTECODE``, and every
  build's first launch. ``-b --factory-startup`` then took about 2.5 times
  stock Blender's CPU (0.95 against 0.38 s, untimed on a Mac 2 M-series; a
  person measured 1.45 against 0.66 s on 1.0.2), and matched it with a warm
  folder. The bundled ``sitecustomize.py`` now installs a path hook for the
  app's version folder (``_angelo_shipped_bytecode``): a source there loads from
  the shipped file beside it when the file is checked hash-based and its hash
  matches the source, with the code's file name set to the source's real path as
  Python's own loader does. The loader is exactly Python's
  ``SourceFileLoader``, never a subclass: the path hook gives ``FileFinder`` a
  factory that returns a plain instance with a ``get_code`` of its own. Code
  that dispatches on a loader's exact type must find Python's own: with a
  subclass, distlib had no resource finder for it and pip died on Windows
  ("Unable to locate finder for 'pip._vendor.distlib'", the 1.0.5 build4 seal
  check), and a module spec could not be pickled. ``importlib.resources``,
  ``pkgutil``, ``inspect``, ``pkg_resources``, ``importlib.reload``, a spawned
  ``multiprocessing`` worker and a pickled spec all see a plain loader
  (``test_native_shipped_loader_type.py``; with ``ANGELO_TEST_APP_PYTHON`` set to
  an app's bundled Python it also runs a real offline ``pip install`` of two
  source distributions and checks that nothing inside the app changed). The one
  visible difference: a spec found again for a loaded shipped module compares
  unequal to the module's own, because each loader has its own ``get_code``.
  Anything else (an edited source, a missing or
  damaged file, a timestamp file, a module outside the app such as a person's
  add-on) goes to Python's own loader and the bytecode folder, so nothing is
  ever written beside a shipped source. Only the few modules imported before
  ``sitecustomize`` runs (``encodings``) still go through the folder.
  An optimizing interpreter (``-O``, ``-OO``: only the bundled ``python3.13``,
  its children and ``--python-use-system-env`` runs; Angelo itself never
  optimizes) reads ``opt-N`` files, so the hook stands aside for it.
  ``test_native_shipped_bytecode.py`` runs each case in an isolated
  interpreter.
* **Startup modules at every optimization level**: the modules an interpreter
  imports while it starts (``encodings``, the ``.pth`` imports such as
  ``_distutils_hack``, ``sitecustomize``) run before ``sitecustomize`` can choose
  a folder or turn writing off. An optimizing interpreter that cannot see the
  exported folder (a child whose environment is replaced with ``env={...}``, a
  common pattern in add-ons and tools; ``-E``/``-I``; a run by hand) wrote
  their ``opt-1.pyc`` beside them (six files on 1.0.4 and without these files).
  The install step asks the installed interpreter which modules those are
  (``startup_sources``: 41 on macOS) and also compiles them as checked
  hash-based ``opt-1`` and ``opt-2`` bytecode (``precompile_optimized``, 82
  files, 1.66 MB); such runs then write nothing inside the app. The seal probe
  starts a replaced-environment ``-O`` child for this.
* **Size**: 52.9 MB of bytecode (31.8 library, 21.2 scripts); the compressed
  disk image grows 22.2 MB (441,986,752 against 419,823,789 bytes, the same
  staged app with and without it, UDZO level 9, +5.3 %); the MSI an estimated
  23 MB (the files compressed with deflate level 9; the Windows library
  differs slightly).
* **Old builds' caches** (``angelo_agent/pycache_retention.py``): a window
  session, a minute after startup on a thread, marks its build's folder used
  and removes a sibling folder only when its name is a build key the app
  generates, it is unused for seven days, and its whole tree is ``.pyc``
  files, folders and the mark: a folder anyone else put there is never
  touched. It refuses to run when the cache root, or a folder above it up to
  the Caches folder, is a symbolic link or a Windows junction. Inside its own
  folder it removes the mirrors of source folders that no longer exist, by the
  same content rule (POSIX): App Translocation gives a quarantined app launched
  where it was downloaded a new random path on each launch (about 18 MB of
  bytecode each), and a moved or deleted install leaves its mirror behind. A
  folder chosen with ``PYTHONPYCACHEPREFIX`` is not Angelo's to manage. One
  build's folder holds about 17 MB after a launch with the add-on.

Startup was unchanged when the folder came in (before the shipped bytecode
below was read): the bytecode was compiled once per build either way, then
into the cache. A first launch with an empty cache compiled about 900 modules
(1.2 s on an M4 Pro), as a build without the prefix does into its bundle on
its first launch. Since "Angelo reads the bytecode it ships" (below), a first
launch compiles only the few modules imported before ``sitecustomize`` (13
files on 1.0.10, see `First launch`_). Measured on one Mac with the
same source built without and with these measures, both staged and signed ad
hoc and started through Launch Services, interleaved (seconds from ``open``
until the add-on is enabled):

* Eight pairs at a 1-minute load average of about 7 (means), without and with:
  headless cold 1.867 and 1.868, warm 0.632 and 0.632; window cold 2.284 and
  2.283, warm 0.970 and 0.973.
* The build with these measures, with and without its bundled bytecode, eight
  pairs: with it equal or faster (headless warm 0.640 against 0.679, window
  cold 2.276 against 2.320).

**The seal check** proves it on a built app, pass or fail with a JSON report::

   python3 scripts/angelo/release_launch_checks.py seal --app <Angelo.app> --gui --report seal.json
   python scripts\angelo\release_launch_checks.py seal --install <install folder> --report seal.json

On macOS it launches a clone through Launch Services (``open``), as Finder
does: only then may the app write into its own bundle. Started from a terminal
without App Management permission its writes are refused, so such a launch
could prove nothing. It drops the caller's ``PYTHON*``, ``BLENDER_*`` and
``ANGELO_*`` variables (a caller's ``PYTHONDONTWRITEBYTECODE`` would hide every
write) and uses a throwaway profile for each launch: headless
(``scripts/angelo/release_seal_probe.py``), enabling the add-on and starting
a ``bpy.app.python_args`` child, ``pip`` building a source distribution as an
add-on would, a ``-W`` child, a ``multiprocessing`` worker, and ``-O``, ``-OO``
and ``PYTHONOPTIMIZE=1`` ``pip install`` children started with nothing but the
launch's own environment (no ``bpy.app.python_args``) and a ``-O`` child with
a replaced environment; then
(``--gui``, needs a desktop session) a window launch that runs Angelo's own
startup and quits ten seconds after the add-on loads. It refuses when the
clone's inventory changed, when ``codesign --verify --deep --strict`` no longer
passes (checked when the input was validly signed), when the launch wrote no
bytecode at all, when a child keeps its bytecode elsewhere or fails, or when a
bundled module that compiles has no precompiled bytecode or one that differs
from its source. On Windows it launches the install folder in place and
compares its inventory. It runs in ``sign_notarize_macos.py --launch-check``,
in the Windows release stage (``windows_release_validate.ps1``, on the build's
folder before any suite runs it) and in the installed-program scenario of
``windows_validate.ps1`` (Program Files, by path, size and time; the launch
must have written bytecode, to a cache outside the install folder). On a
signed build without these measures it fails: 846 ``.pyc`` files and 73 folders
added, "a sealed resource is missing or invalid"; with the cache prefix but
without the precompiled bytecode it fails too (51 entries from the pip child,
modules without bytecode).

A person can still change the bundle on purpose: ``pip install`` into the
bundled ``site-packages`` puts the package there, and an extension installed
into the System repository (``5.2/extensions/system``) writes there. Neither
happens on a launch.

Known limits:

* **Optimizing runs that cannot see the exported folder**: a child whose
  environment is replaced, an ``-E``/``-I`` child that optimizes by flag, or
  ``python3.13 -O`` run by hand with no Angelo parent reads the shipped startup
  ``opt-N`` files and writes none of those. A module such a run imports before
  ``site`` that is not a startup module still writes one ``opt-N`` file beside
  its source: the codec of a non-UTF-8 locale or of ``PYTHONIOENCODING`` set in
  that environment, ``warnings`` for ``-W`` or ``PYTHONWARNINGS``. An isolated
  ``pip`` build it starts can write more. Angelo itself starts none of these:
  ``bpy.app.python_args`` carries ``-I`` with ``-X pycache_prefix``, and
  Angelo's ``multiprocessing`` workers get ``-I`` without ``-O``.
* **A venv made from the bundled Python**: it does not run the bundled
  ``sitecustomize`` (the base ``site-packages`` is not on its path). Run with
  ``-O`` and no Angelo environment (by hand, or a replaced environment), it
  wrote 73 ``opt-1`` files of the standard library it imported (``urllib``,
  ``ssl``, ``email``) beside their sources, 52 before this change. With Angelo's
  environment it writes none. Making one and running it optimized is a
  deliberate developer action.
* **A drive or link the C++ check does not resolve**: on Windows,
  ``bpy_interface_pycache.cc`` compares the prefix lexically, so a person's
  ``PYTHONPYCACHEPREFIX`` that is a junction into the install, or a drive root
  mirroring into an install on a SUBST or mapped drive, passes it, and
  Angelo's own pre-``site`` imports (``encodings``) write there before
  ``sitecustomize`` refuses it for everything after ``site`` and for children.
  It needs a deliberate, contrived setting; the C++ is frozen for 1.0.5.
* **A person's own prefix inside the app, in a hand-run interpreter**:
  ``python3.13`` run by hand (no Angelo parent) with the person's own
  ``PYTHONPYCACHEPREFIX`` pointing inside the app writes the plain ``.pyc`` of
  the modules it imports before ``site`` (6 measured: ``encodings``,
  ``sitecustomize``, ``_distutils_hack``) under that prefix, inside the app;
  ``sitecustomize`` then refuses the prefix, so nothing more is written. Shipped
  bytecode cannot prevent it, because with a prefix set Python looks only below
  it. Inside Angelo, ``bpy_interface_pycache.cc`` refuses such a prefix.
* **The Windows update relaunch forgets a person's own setting**: the update
  installer drops ``PYTHONPYCACHEPREFIX`` and ``PYTHONDONTWRITEBYTECODE``
  because the running build cannot tell a person's value from its own
  export. The first session after an update uses Angelo's default folder (or
  writes bytecode where the person asked for none), always outside the app;
  the next normal launch reads the person's environment again. macOS never
  carried either.
* **Other programs Angelo starts inherit the folder**: a person's own Python
  started from Angelo (an add-on's ``subprocess`` call) keeps its bytecode in
  Angelo's per-user folder too, or writes none. Retention never removes the
  current build's folder; stock Blender ignores both variables.

* **Uninstalling leaves the cache**: dragging the app to the Trash leaves
  ``~/Library/Caches/Angelo/pycache`` and the MSI leaves
  ``%LOCALAPPDATA%\Angelo\Cache\pycache`` (about 17 MB per build used in the
  last week). Retention trims it while Angelo is used; nothing removes it after.
* **The Windows seal check uses the real profile's cache**: Windows gives the
  app its folders through known-folder APIs no environment variable redirects,
  so the check's throwaway profile does not move the cache; the install
  folder, which is what it checks, is unaffected.
* **MSIX paths**: under an MSIX install the mirrored bytecode paths reach 282
  characters (158 files over the 260 limit for a long user name). Python then
  cannot write those files and compiles those modules again at each launch:
  speed only, nothing is written inside the app. The MSI stays under the
  limit (232 at most for an 18-character user name).
* **Translocation on Windows**: stale mirrors are removed on POSIX only (a
  Windows mirror drops the drive letter, so a missing folder cannot be told
  from one on another drive); old build folders are removed on both.
* **App Translocation is checked by unit tests only**: a real translocated
  launch needs a quarantined app and the Gatekeeper prompt.

First launch
============

A person's first launch of a downloaded build pays costs no later launch
pays. Measured by the release kit's first-launch slot
(``rel/firstlaunch1010``: a fresh copy of the published disk image, the
quarantine attribute a browser download carries, a new user and the app's
Metal shader cache in ``getconf DARWIN_USER_CACHE_DIR`` removed; timed from
the process start to Angelo's setup card), in order:

* **macOS's first execution of new code**: Gatekeeper scans the new 190 MB
  executable and the system validates each library the first time it loads
  (``amfid``, ``syspolicyd``). It is per copied file, quarantined or not, and
  happens before ``main``: no window exists yet. A fresh copy's ``Angelo
  --version`` took 9.7 s against 0.34 s on its second run (1.0.9, Mac 2,
  untimed; Gatekeeper's scan about 4 s of it).
* **GPU shaders, compiled once per Mac**: Metal caches compiled shaders per
  app, so a first launch compiles every shader its first frames draw. Most of
  it was the 3D view's draw engines (workbench, overlays), and the first frame
  rendered the stock layout's 3D view *under* Angelo's startup cover: the main
  loop was held 3.5 s (Mac 2) before the window showed anything. The window
  manager now skips a viewport region the cover hides
  (``WM_angelo_startup_cover_hides``, ``wm_draw.cc``), keeping its layout, and
  lifting the cover tags every area for a redraw: the first frame shows the
  cover and the splash art as soon as the main loop runs, and the draw
  engines compile for the 3D view a person will see. Skipping alone would only
  move the compile after the layout, so a skipped 3D view also starts its
  overlay shaders in the shader workers (``DRW_overlay_shaders_compile_async``,
  the list the overlay engine itself starts at its first draw) and, for a
  Solid view, the Workbench shaders its first draw requests
  (``DRW_workbench_shaders_compile_async``: the view's lighting, clipping,
  X-ray, cavity, shadow and outline decide them as Workbench's own
  ``SceneState`` does); they compile while the layout settles instead of one
  at a time on the first visible draw. Upstream Blender (5.3 release branch
  and main, 2026-11-04) has neither: overlay's list is inline in its
  ``Resources::init`` and Workbench compiles on first use (a 5.3 merge must
  move 5.3's three new Gaussian-splat overlay shaders into
  ``ShaderModule::compile_async``). Both run when a covered view is tagged
  for a redraw, not every frame. A skipped region still gets its buffers, so
  depth reads, blits and window captures never find a missing viewport (a new
  buffer is cleared, its depth at the near plane, which depth picking reads as
  no hit; a kept one holds its last frame, as between any file load and a
  view's next draw), and ``view3d_depths_rect_create`` returns no depths for a
  region that has none (as ``ED_view3d_depth_override`` already did). As a
  draw does, a skip clears the view's depth override, so a depth read after
  the view moved under the cover renders afresh. Its ``RegionView3D``
  matrices are the file's until it draws. What waits for a
  hidden view's draw waits for the lift, and covered time never counts against
  its bound (``angelo_live_windows.covered``): ``qa_boot`` waits for the frame
  after it (``_cover["frame_owed"]``, cleared by that frame's first region
  draw), as do ``flow_open``'s framing, ``drawn_view.ready`` (the rail's
  pictures) and ``chat_toggle``'s follow. The Object-mode shelf's remembered
  state, which its 3D view's draws apply ``SETTLE`` seconds after the view
  entered Object mode, is applied under the cover instead
  (``media_shelf_cover``: a timer samples the covered views and applies it
  once a view's shelf state has held for a few samples, and the lift itself
  applies it to a view the samples have not reached, as a file opened later
  is covered for about a tenth of a second), not in front of a returning
  person after the lift. It waits for the view's shelf to exist (Blender gives
  a new shelf its default state), and nothing under the cover is remembered as
  their choice: the views' draws after the lift settle afresh. Material
  Preview and Rendered views get no precompile: EEVEE and Cycles start when
  the cover lifts. A file opened later is covered the same way, so its hidden
  first render is skipped too.
* **Python bytecode is not a cost**: the shipped bytecode is read (above), so
  a first launch compiles 13 modules.
* **Angelo's own startup** (the default layout, Director, the setup card) is
  the same on every launch.

Before and after, untimed on a loaded Mac 2 (M5 Max; the timed numbers come
from Mac 1's slot, ``rel/firstlaunch1010``), ad hoc 1.0.10 builds, new user and
empty Metal cache, three interleaved pairs, seconds from the process start to
the setup card: before (``4499cb70833``) 7.95, 7.90, 6.29, the hidden first
frame holding the main loop 3.2 to 3.7 s; after (``cc49385eb89``: skip,
overlay and Workbench shaders started early) 6.41, 5.34, 5.14, the first
visible 3D-view draw holding it 1.2 to 1.6 s. The same user's second launch
to the welcome: before 3.09, 2.72, 2.86; after 3.90, 2.70, 2.61.
A Gatekeeper prompt (a browser download opened from the Finder) adds the
person's own time before any of this.

Bundle contents
===============

``source/creator/CMakeLists.txt`` installs ``scripts/`` without
``scripts/angelo`` and then exactly ``ANGELO_RUNTIME_SCRIPTS``: the external CLI
launcher (``angelo_cli.py``), the MCP launcher (``angelo_mcp.py``), the worker
Blender start-up (``angelo_headless.py``), ``migrate_user_folder.py``
and ``recover_connections.py``, the commands a person or an app runs with the
bundled Python. Build, release, signing, cloud and Windows validation scripts never
ship. ``test_native_bundle_contents.py`` pins the list, installs a copy of
``scripts/angelo``'s names through the rule's own text, and checks that shipped
code only ever names those files, however it builds the path.

Bundled trust stores
====================

Angelo's own TLS (``team_http.tls_context``: the team console and gateway,
Media Studio's providers, connection checks, library transfers, updates and
crash reports) trusts roots the app ships, not only the operating system's:
the bundled certifi file Blender names in ``SSL_CERT_FILE``, and on Windows
also every certificate in the system's ROOT and CA stores, which Python loads
as plain anchors. pip vendors its own copy of certifi, and the bundled Codex
compiles in the webpki-roots set. None of these sees the operating systems'
own block lists (Apple's revocation service, Microsoft's Disallowed store), so
a root a root program withdraws stays trusted until Angelo ships a new copy.
1.0.4 shipped certifi 2025.04.26, which still held emSign ECC Root CA - G3,
whose intermediates' private keys were disclosed as recoverable on 2026-10-20.

* **Pinned packages.** ``build_files/cmake/angelo_python_packages.json`` pins
  certifi and pip (PyPI URL, SHA-256). Configuring downloads them, hash-checked
  (or reads ``ANGELO_PYTHON_WHEELS_DIR`` for an offline build); the install step
  (``angelo_python_packages.cmake``, ``build_files/utils/angelo_python_packages.py``)
  replaces the precompiled libraries' copies before bytecode is compiled, so
  the pin, not the library snapshot, decides what ships. ``versions.cmake``
  carries the same versions for a library rebuild.
* **Distrusted keys.** ``scripts/addons_core/angelo_agent/distrusted_keys.json``
  lists keys Angelo never accepts (SPKI SHA-256 and DER). The bundled
  ``sitecustomize.py`` installs ``tls_distrust`` right after the first
  ``import ssl`` of every bundled interpreter (Blender's own, ``-b`` runs, and
  children such as the extension sync), and the add-on's ``register`` again, so
  every SSL context (``tls_context``, Blender's extension downloads, add-ons,
  urllib3 / requests, asyncio) refuses a verified chain holding one, whatever
  root vouched for it (a resumed session was checked when it was made), because a
  compromised intermediate is often also cross-signed by a root that stays in
  the stores (the eMudhra keys chain to AAA Certificate Services too). Add a key
  when a CA key is compromised or a root withdrawn for misissuance, with its
  certificates in ``tests/python/angelo_agent/tls_distrust_fixtures``.
* **Release check.** ``release_checks.py trust-store <bundle>``
  (``trust_store.py``; run it on the built app before signing; 1.0.6 wires it
  into both release builds with the rebuilt Codex runtime, which 1.0.5 still
  lacks, so it reports the bundled Codex's webpki-roots until then) refuses a bundle in which any file holds a
  distrusted key, as a PEM certificate or as raw key bytes (a compiled-in
  anchor); a certifi copy older than the floor in the pins file; a pinned
  package at another version; an ``agent_runtime.json`` that does not declare
  its webpki-roots (``trust_roots``) at or above the floor; and, online, a
  pinned package or webpki-roots older than the newest stable release on PyPI
  or crates.io. A failed lookup fails the check; ``--offline`` checks the
  floors only. ``scripts/angelo/trust_store_exceptions.json`` holds the
  maintainer's known exceptions, each one exact file digest, one key and one
  runtime version with its reason and end; the check prints an accepted one and
  fails on one whose runtime version has passed. There are none since 1.0.10:
  1.0.5 to 1.0.9 had two, OpenAI's signed 0.163.0 ``codex-code-mode-host.exe``
  and ``codex-windows-sandbox-setup.exe`` (its analytics-gated metrics POST to
  ab.chatgpt.com trusted emSign ECC Root CA - G3), which ended with Codex
  0.166.0. That historical result does not qualify old hosts or setup helpers
  for the 1.0.10 trust-store refresh; the current rebuilt artifacts must still
  pass the full check above.
* **Tests.** ``test_native_trust_store.py`` checks the list against the real
  certificates, serves forged chains under every compromised key through both
  paths and requires the shipped stores to anchor none of them (the controls,
  each withdrawn root alone, anchor all of them), and checks the distrust hook
  on a loopback chain. CI fetches the pinned wheels
  (``trust_store.py fetch-wheels``) so it checks the exact bytes a build
  installs; ``ANGELO_TRUST_INSTALL`` checks an installed app instead.

No builder paths
================

Nothing Angelo ships may name the machine or the person that built it: no home
folder, temporary folder, user name or host name, in any file, binaries
included, and no credential. Two parts keep it so.

* **The build maps its own paths away.** ``build_files/cmake/angelo_build_paths.cmake``
  maps the source tree, the build folder, ``LIBDIR`` and the builder's home to
  ``angelo``, ``build``, ``lib`` and ``~`` for every target: ``-ffile-prefix-map``
  on Clang (``__FILE__`` in asserts and library headers, debug information) with
  ld64's ``-oso_prefix``; on MSVC ``/d1trimfile`` for ``__FILE__`` and
  ``/PDBALTPATH:%_PDB%``, so the executable names its ``.pdb`` (never shipped) by
  file name. OSL bytecode, where ``oslc`` writes its options and every source
  and include path, is rewritten with the same map (``angelo_map_paths.cmake``).
  Bundled Python bytecode records sources relative to the version folder
  (``build_files/utils/angelo_python_bytecode.py``); importing still shows the
  installed path in a traceback. ``ANGELO_MAP_BUILD_PATHS=OFF`` is for a local
  debugging build only.
* **Every release stage refuses what is left.** ``release_checks.py
  builder-paths <folder>`` (``scripts/angelo/builder_paths.py``) reads every
  file byte by byte, in UTF-8 and UTF-16LE, for ``/Users/<name>``,
  ``/home/<name>``, ``/var/folders`` and ``/private/var/folders``,
  ``<drive>:\Users\<name>``, the user and host names of the machine running the
  check (plus ``--identity``), and credentials in their published formats. Any
  hit fails with each file and its count. ``build_release_macos.sh`` runs it on
  ``Angelo.app``; ``build_release_windows.ps1`` on the installed folder and,
  after signing, on the MSI's administrative-install payload, writing
  ``<msi>.builder-paths.json``, a receipt tied to the MSI's SHA-256.
  Build artifacts (``.pdb``, ``.exp``, ``.ilk``, ``.iobj``, ``.ipdb``, ``.obj``,
  ``.lib``) are refused by type: they are excluded from the install
  (``source/creator/CMakeLists.txt``), never allowlisted.
  The installed-folder scan reads only what the install wrote
  (``--files-from install_manifest.txt``): build-only output beside it is never
  packed. The Windows installer carries no ``blender.pdb`` (it records every
  source path); the release keeps ``blender_public.pdb`` and
  ``blender_private.pdb`` to symbolicate crash reports
  (``ANGELO_SHIP_WINDOWS_PDB=ON`` would install it).
  ``publish_installers.py`` (``--dry-run`` included) mounts the disk image
  read-only and scans it, and refuses an MSI without a clean receipt for exactly
  its bytes. On Linux, ``build_release_linux.sh`` scans the install (inside the
  build container, with the host's real user and home passed in as identity) and
  ``linux_package.py check`` scans the unpacked tarball (`Linux package`_).
* **No diagnostic build ships.** The same scan refuses, never allowlisted, the
  marker a build made with CMake ``ANGELO_GUARD_DIAG_NO_INSTALL`` embeds (the
  agent-script guard compiled without its install: such a build refuses every
  agent script). A release configure (``blender_release.cmake``, or
  ``ANGELO_REQUIRE_AGENT_RUNTIME=ON``) refuses the option even when a shared
  build folder has it cached, and the Linux archive (``make package_archive``,
  ``build_files/package_spec/build_archive.py``) refuses an install that holds
  the marker (doc/angelo/script_confinement.rst).

The only exceptions are in ``scripts/angelo/builder_paths_allow.json``, each
with its files, its exact match and its reason: third-party files shipped
unchanged (Blender's precompiled libraries and embedded ``.blend`` data, the
Python standard library's documentation examples, the upstream agent-runtime
helpers built on public CI runners). An entry can be narrowed further: with
``"upstream": true`` it excuses a hit only in a file byte-identical to a file of
the pinned library tree (``--upstream-root LIBDIR``; bytecode counts when its
source does), and with ``"context"`` only where the text after the hit matches
(the executable's statically linked upstream libraries). The Linux entries use
both; the macOS ``lib/macos_arm64`` entry cannot yet, because signing rewrites
every Mach-O (a signature-aware comparison is planned). Credentials, matched by
their published formats (for GitHub's fine-grained tokens, the observed one) in
UTF-8 and UTF-16LE, and the building machine's own names are never allowed, and
a scan refuses to start with an entry that would cover its own home. Each hit
names its encoding and byte offset. The agent runtime Angelo builds itself (``codex``)
needs ``--remap-path-prefix`` for the builder's home, Cargo registry, toolchain
and checkout (``RUSTFLAGS``; on Windows also the fork's own MSVC
``rustflags``, which ``RUSTFLAGS`` replaces).

Rehearsals
==========

Every step has a dry run that needs no certificate, key or account and changes
nothing outside a temporary folder:

* **macOS**: ``sign_notarize_macos.py --identity - --skip-notarize
  --allow-no-update-key --launch-check`` (and ``--allow-no-agent-runtime`` for
  a build without the runtime) on a copy of the full-feature build
  signs every file ad hoc with the hardened runtime and runs every check except
  notarization and Gatekeeper (``spctl`` refuses an ad-hoc signature, as
  expected). The launch check must pass (ctypes callback, NumPy, OSL render,
  exit 0) and so must the seal check; the same app re-signed without ``allow-unsigned-executable-memory``
  is killed at the OSL render (exit -9). ``test_blender_release_features`` on a
  copy of the signed app then checks Cycles and OSL, OpenVDB, remesh, Bullet,
  every importer and exporter, FFmpeg, audio and the essential asset
  libraries. The disk image's stored window is read back on the writable and
  again on the compressed image.
* **Windows**: ``windows_sign_staging.cmake`` runs inside a real ``cpack`` with
  a stand-in signer: the packed files must be the signed ones, and a failing
  signer or a staging folder without the executable must stop cpack with no
  package. ``sign_windows.ps1 -DryRun`` lists the plan and command lines; it
  plans ``codex.exe`` and never OpenAI's files. ``sign_windows.ps1`` and
  ``build_release_windows.ps1`` are also checked by contract
  (``test_native_sign_windows.py``), and ``windows_release_validate.ps1`` runs
  every MSI's agent runtime (``windows_agent_runtime_check.ps1``).
* **Installers**: ``publish_installers.py --dry-run`` runs every local check
  (names, Git LFS pointers, the disk image's signature, ticket and Gatekeeper
  verdict, the MSI's Authenticode stream) and prints the objects, headers and
  ``SHA256SUMS`` (with ``--add-to-version``, each ``.sha256``) without
  credentials or network. ``test_native_publish_installers``
  publishes, refuses and verifies against a loopback stand-in for R2 that checks
  every signature, and runs the Keychain wrapper with stand-ins for ``security``
  and ``python3``; the signer matches AWS's published Signature Version 4 examples.
  ``test_native_publish_add_installer`` adds each platform to a version published
  with the other, refuses another version than the checkout's, every overwrite
  and every state the verification rejects with no write sent, and cuts an
  addition off at each write; ``test_native_publish_add_verify`` checks both kinds
  of checksum file (a mismatch in either fails, a delta added later included) and
  that the custom domain is never asked for a file before it is published.
* **Updating itself**: the end-to-end update on both platforms
  (``updates_and_reports.rst``, "End-to-end runs"): on macOS
  ``update_e2e_macos.py`` from one signed build to a newer one (``--skip-notarize``
  is enough; the update checks the signature's team, not the ticket), with and
  without a delta; on Windows ``update_e2e_windows.py`` with two per-user MSIs
  on a clean Windows machine.
* **Update feed**: the rehearsal commands above, with a throwaway key and a
  copy of the changelog with its entry dated. ``add-key`` refuses a private key
  file given as ``--pem``; ``verify`` accepts the feed against the temporary
  key list and refuses it against the shipped one, and the add-on's
  ``update_feed.open_feed`` accepts it. A changed download link, a changed crash
  endpoint or one flipped signature bit is refused as ``bad_signature``,
  another key id as ``unknown_key``, a truncated file as ``malformed``, and a
  feed replayed after a later sequence as ``rollback``.
  ``test_native_sign_update_feed`` repeats this.
* **Source**: ``source_release.py archive --rev HEAD --format tar.gz`` builds
  the archive from the current commit with every Git LFS file from the local
  store, the library submodule commits and libraries in the manifest and the
  offer text filled in; ``shasum -c SHA256SUMS`` must pass.

Address identity release check
==============================

Run this source gate from the release checkout on a CI worker before shipping:

.. code-block:: sh

   python3 tests/python/angelo_agent/run_address_identity_gate.py

The gate checks the whole add-on and its proof ledger. The regular host suite
runs the planted source fixtures and cache checks. The release command reuses
rows in the checkout's temporary cache slot when the reader bytes, every input
file's bytes and role, and the Python version match. Concurrent runs on a POSIX
worker wait for a cold scan to publish its rows. A missing or damaged entry is
recomputed. Run ``address_identity_gate_dump.py`` from the same directory as
the release runner to print the rows, their SHA-256 and scan time.

Before the first public release
===============================

These need the release's own accounts or a published website, so no dry run
covers them:

* A real Developer ID signature, notarization and stapling; Gatekeeper on a
  second Mac after downloading the DMG; the signed agent runtime through
  ``codex_prompt_probe.py`` (V8 under the hardened runtime, `Entitlements`_).
* The Codex fork's source at a public address, recorded in
  ``agent_runtime.json`` and the runtime's ``README.txt``; ``codex.exe``
  Authenticode-signed with the KMS key.
* Authenticode on Windows with the KMS key; the MSI installed on a clean
  machine; SmartScreen.
* The website: ``/source`` and ``LINKS.source``; ``stable.json`` served with
  ``Cache-Control: no-cache`` or a ``max-age`` of at most the feed contract's
  300 seconds; ``RELEASE.downloads`` at ``https://downloads.angelo.studio/<version>``
  and the download buttons switched on only after ``publish_installers.py`` has
  verified the files there.
* That ``vendor.contact_email`` receives mail (``_pending`` in the identity),
  and a legal read of the written offer.
