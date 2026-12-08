#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# ANGELO_GCP_REQUEST_OWNER_INTERFACE=4
# ANGELO_GCP_SIGNING_HOLD_INTERFACE=3
# ANGELO_GCP_SIGNING_CERTIFICATE_INTERFACE=1
#
# Run the Windows identity validation on a throwaway Google Compute Engine machine, unattended.
#
#   scripts/angelo/gcp_windows_validate.sh up       create everything and start the run
#   scripts/angelo/gcp_windows_validate.sh redo     send what changed since the commit the VM confirmed (redo --full: all of HEAD) and run the
#                                                   build and validate stage again (only the changed files are rebuilt).
#                                                   Stop a running request before starting the next one.
#   scripts/angelo/gcp_windows_validate.sh status   what stage is it in, is it finished
#   scripts/angelo/gcp_windows_validate.sh logs     print the newest logs from the bucket
#   scripts/angelo/gcp_windows_validate.sh fetch    download results (and the MSI) into ./windows-validation
#   scripts/angelo/gcp_windows_validate.sh stop     power the VM off (it keeps its disk; `redo` starts it again; `unlock`: gcp_vm_lock.sh)
#   scripts/angelo/gcp_windows_validate.sh down --disposable INSTANCE_ID   delete explicitly approved disposable resources
#
# The full-feature build (blender_release with every GPU device and its kernels, BlendThumb.dll, the MSI, then the
# BACKGROUND native suites on it; windows_release_validate.ps1):
#   scripts/angelo/gcp_windows_validate.sh toolkits FILE...   upload GPU toolkit installers (CUDA Toolkit .exe, OptiX SDK
#                                                             .exe, AMD HIP SDK .exe, DLSS SDK headers .zip) that you
#                                                             downloaded yourself
#   scripts/angelo/gcp_windows_validate.sh agent-runtime DIR  upload the Windows agent runtime (DIR as for ANGELO_AGENT_RUNTIME_DIR:
#                                                             codex.exe, codex-code-mode-host.exe and the sandbox helpers),
#                                                             checked here first; the release stage bundles it
#   scripts/angelo/gcp_windows_validate.sh release-build      send HEAD, run only the 'release' stage, then wait-off
#   scripts/angelo/gcp_windows_validate.sh wait-off           wait for the run's end, then confirm the VM is powered off
#                                                             (powering it off itself if it is not); exit 1 if it can't,
#                                                             or if the run failed (its stage exit code, or FAILED)
#   ANGELO_GCP_RELEASE_ALLOW_MISSING=hip+hiprt   build without the named parts (cuda, optix, hip, hiprt, oneapi, dlss, agent-runtime);
#                                                the manifest then says the build is not release-equivalent
#   ANGELO_GCP_RELEASE_DLSS=off                  a release without NVIDIA DLSS (still release-equivalent; the manifest
#                                                records it): used when NVIDIA's written approval of its marks is missing
#   scripts/angelo/gcp_windows_validate.sh release-signing DIR|none   a remote-signed release's inputs (sign_remote.sh's
#                                                             output: certificate.crt, payload/..., and for the second
#                                                             pass signed-msi/<name>.msi), with sums of every file; the
#                                                             release stage packs with them (-Sign, Presigned) and
#                                                             finishes with the signed MSI, in a run started with
#                                                             ANGELO_GCP_RELEASE_SIGN=presigned. 'none' removes them.
#
# Validation work on a held machine (ANGELO_GCP_HOLD_MINUTES > 0 on `redo`: it runs remote commands before powering off):
#   scripts/angelo/gcp_windows_validate.sh send FILE.ps1 [gui]   run a PowerShell script there (gui: in the desktop session)
#   scripts/angelo/gcp_windows_validate.sh sync                  send what changed since the confirmed commit, without a restart
#   scripts/angelo/gcp_windows_validate.sh out [N]               the newest N command outputs (default 3)
#   scripts/angelo/gcp_windows_validate.sh tools                 publish this checkout's queue tool for a boot of the same commit
#   scripts/angelo/gcp_windows_validate.sh release [gui]         stop waiting for commands; the run continues and ends
#   scripts/angelo/gcp_windows_validate.sh proof ACTION [...]   owned ordinary evidence (doc/angelo/windows_ordinary_proof.rst)
#
# The final measurement runs on Windows (doc/angelo/final_runs.rst; the commands are documented in this script); each waits for the stage, then confirms the VM stopped:
#   scripts/angelo/gcp_windows_validate.sh bench prep            release build, install, freeze; wait for the RDP sign-in
#   scripts/angelo/gcp_windows_validate.sh bench dry             every unbilled check of the campaign (no model request)
#   scripts/angelo/gcp_windows_validate.sh bench run --authorize-billed-runs   BILLED: run or resume the campaign
#   scripts/angelo/gcp_windows_validate.sh bench wait            re-attach: wait-off (the run's end, then the VM off)
#   scripts/angelo/gcp_windows_validate.sh bench prepdry         prep then dry in one request (needs a kept sign-in)
#     ANGELO_BENCH_CANDIDATE_WAIT_MINUTES=N, no candidate: pre-boot; returns at PREBOOT READY, the machine waiting
#   scripts/angelo/gcp_windows_validate.sh bench deliver MSI PREBOOT-REQUEST   the earlier ready request's candidate
#   ANGELO_GCP_OWNERSHIP_RECEIPT=/absolute/unused/file and a unique ANGELO_VM_LOCK_SLUG=cut220-<request-id>
#   opt a cold redo (including bench) into an atomic request receipt before it starts the VM.
#   redo --signing-hold and request {ready,ties,run,fetch,put-identical,put-certificate,artifact,close} drive the cut-kit builder hold.
#   put-certificate FILE EXACT_URI EXPECTED_SHA256 RECEIPT returns a verified generation to guarded repack.
#   artifact {put,run} REQUEST PROOF INPUT submits once. artifact recover REQUEST PROOF reads the submitting hold.
#   scripts/angelo/gcp_windows_validate.sh wait-preboot          re-attach to a pre-boot until PREBOOT READY
#   (ANGELO_GCP_DRY_RUN=1: bench, redo, release-build print what they would send and change nothing; other changers refuse)
#   scripts/angelo/gcp_windows_validate.sh clone NAME    another bench machine from the image $ANGELO_GCP_NAME-bench-base
#                                                        (its own bucket; no sign-in); ANGELO_GCP_DRY_RUN=1 prints it
#   scripts/angelo/gcp_windows_validate.sh oneshot-sources DIR   upload the one-shot tests' source pictures (checked
#                                                        against the tests' SHA-256 pins) to the private bucket only
#
# Needs a signed-in gcloud (the account must be able to create these resources), ANGELO_GCP_PROJECT (your
# Google Cloud project), ANGELO_GCP_ZONE (its zone) and ANGELO_GCP_NAME (the VM's name; the network, firewall
# rule, service account and default bucket are named after it). Nothing is pushed anywhere: the source travels as an archive of HEAD plus the
# small set of Git LFS files the build needs, through a private bucket only the VM's service
# account can read. The VM sits in its own network with no inbound rule except IAP's RDP range, so
# nothing is reachable from the internet. It powers itself off when a run ends, and at the latest after ANGELO_GCP_MAX_HOURS (default 8) of one run (stopped, never deleted).
# A running VM is billed per hour and its 300 GB disk while stopped; stop keeps them for another request.
# Bash only (under zsh, BASH_REMATCH and the read-only `status` broke stages and the lock, 2026-11-28): re-run in bash.
if [ -z "${BASH_VERSION:-}" ]; then exec bash "$0" "$@"; fi
set -euo pipefail

PROJECT="${ANGELO_GCP_PROJECT:?set ANGELO_GCP_PROJECT}"
ZONE="${ANGELO_GCP_ZONE:?set ANGELO_GCP_ZONE to a Compute Engine zone with T4 GPUs (for example us-central1-a)}"
REGION="${ZONE%-*}"
NAME="${ANGELO_GCP_NAME:?set ANGELO_GCP_NAME to the VM name to create or reuse (for example angelo-validate)}"
# Official stock Blender installer for the side-by-side checks (a ~350 MB download on the VM).
STOCK_URL="${ANGELO_GCP_STOCK_BLENDER_URL:-https://download.blender.org/release/Blender5.2/blender-5.2.2-windows-x64.msi}"
STOP_WHEN_DONE="${ANGELO_GCP_STOP_WHEN_DONE:-1}"   # 1 = the VM powers itself off when a run ends
STAGES="${ANGELO_GCP_STAGES:-identity+teams}"   # which checks a run does, joined by +: identity, teams, thumbs, agent, gui
HOLD="${ANGELO_GCP_HOLD_MINUTES:-0}"            # > 0: run remote commands until this many idle minutes (or `release`)
ALLOW_MISSING="${ANGELO_GCP_RELEASE_ALLOW_MISSING:-}"   # release stage: GPU parts it may build without, joined by +
RELEASE_DLSS="${ANGELO_GCP_RELEASE_DLSS:-on}"           # release stage: on, or off for a release without DLSS
[[ "$RELEASE_DLSS" == on || "$RELEASE_DLSS" == off ]] || { echo "ANGELO_GCP_RELEASE_DLSS is '$RELEASE_DLSS', not on or off" >&2; exit 2; }
GPU="${ANGELO_GCP_GPU:-1}"                    # 1 = T4 virtual workstation (GUI checks), 0 = none
MACHINE="${ANGELO_GCP_MACHINE:-n1-standard-16}"
MAX_HOURS="${ANGELO_GCP_MAX_HOURS:-8}"
BUCKET="${ANGELO_GCP_BUCKET:-$PROJECT-$NAME}"
# bench: the hours one stage may run (below the VM's own --max-run-duration), the MCP side's stock Blender (5.2.2).
BENCH_HOURS="${ANGELO_GCP_BENCH_HOURS:-$((MAX_HOURS - 1))}"
# The run's own limit, enforced by Compute Engine outside the machine (redo sets it before each start): a stage that
# hangs before its own deadline still ends here. A bench sets its hours plus one (boot and the last upload).
RUN_HOURS="${ANGELO_GCP_RUN_HOURS:-$MAX_HOURS}"
# ANGELO_GCP_RUN_DURATION (e.g. 25m) replaces it outright: a test of the limit itself.
# The Mac's wait (wait_off) stops a run whose heartbeat (windows_cloud_bootstrap.ps1, every 5 minutes) is older than
# HEARTBEAT_MINUTES, or, for a bench, whose output folders have not changed for STALL_MINUTES: hung, not slow. A build
# can be quiet for longer (GPU kernels), so other stages are held to the heartbeat and their maximum run time only.
HEARTBEAT_MINUTES="${ANGELO_GCP_HEARTBEAT_MINUTES:-20}"
STALL_MINUTES="${ANGELO_GCP_STALL_MINUTES:-45}"
STALL_CONFIRM="${ANGELO_GCP_STALL_CONFIRM:-2}"   # Consecutive stalled readings (one poll apart) before a stop.
BENCH_STOCK_URL="${ANGELO_BENCH_STOCK_URL:-https://download.blender.org/release/Blender5.2/blender-5.2.2-windows-x64.zip}"
EXTRA_META=""; GCP_WAIT_LOCK=""; GCP_WAIT_BOUND=0
GCP_BENCH_WORK=""; GCP_KEEP_GUARD=0
GCP_SIGNING_HOLD=0; GCP_SIGNING_ACCOUNT=""
# A remote-signed release run (release-signing): asked for per run, never inferred from what the bucket holds.
# Written on EVERY send, empty when unset: add-metadata merges keys, so a value left by an earlier run would otherwise
# stay on the machine and turn a later run, a bench preparation included, into a signing run (break-it review 2, N4).
case "${ANGELO_GCP_RELEASE_SIGN:-}" in
  ""|presigned) RELEASE_SIGN="${ANGELO_GCP_RELEASE_SIGN:-}" ;;
  *) echo "ANGELO_GCP_RELEASE_SIGN is presigned or empty, not '$ANGELO_GCP_RELEASE_SIGN'" >&2; exit 2 ;;
esac
# The second pass's signed MSI, by the SHA-256 the signing VM recorded (sign_remote.sh: signed-msi.sha256, from a bucket
# the build pool cannot write); also written on every send.
SIGNED_MSI_SHA256="${ANGELO_GCP_SIGNED_MSI_SHA256:-}"
[[ -z "$SIGNED_MSI_SHA256" || "$SIGNED_MSI_SHA256" =~ ^[0-9a-f]{64}$ ]] || { echo "ANGELO_GCP_SIGNED_MSI_SHA256 must be a lowercase SHA-256" >&2; exit 2; }
SA="$NAME-build"
SA_EMAIL="$SA@$PROJECT.iam.gserviceaccount.com"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="${ANGELO_GCP_OUT:-$PWD/windows-validation}"

g() { gcloud --project="$PROJECT" "$@"; }
# No AppleDouble "._name" entries from macOS tar (on Windows they became stray ._*.png/._*.dat files tests picked up).
export COPYFILE_DISABLE=1
# git archive keeps LFS pointers, never downloading every large file (metered); the needed ones: angelo-lfs.tar.gz.
export GIT_LFS_SKIP_SMUDGE=1
export GIT_NO_REPLACE_OBJECTS=1

# What the machine receives and how (archives, the delta, LFS files, `sync`): gcp_windows_source.sh.
source "$ROOT/scripts/angelo/gcp_windows_source.sh"; source "$ROOT/scripts/angelo/gcp_vm_lock.sh"   # one sender per VM
source "$ROOT/scripts/angelo/gcp_windows_ordinary_proof.sh"

boot_metadata_files() {
  printf 'windows-startup-script-ps1=%s/windows_cloud_bootstrap.ps1' "$1"
  if [[ -f "$1/windows_queue_loader.ps1" ]]; then printf ',angelo-queue-loader=%s/windows_queue_loader.ps1' "$1"; fi
}

redo() {
  local receipt="${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" runtime="${3:-}" head_sha="${6:-}" work base="" nonce token retention="" queue_digest old_loader ordinary_meta tracked
  cd "$ROOT"
  if [[ -n "$head_sha" ]]; then same_commit_still "$head_sha" || exit 3; else head_sha="$(sender_commit)" || exit 3; fi
  if [[ "$GCP_SIGNING_HOLD" == 1 && -z "${ANGELO_GCP_EXPECTED_SOURCE:-}" ]]; then
    vm_refuse "signing hold start requires ANGELO_GCP_EXPECTED_SOURCE."; exit 3
  fi
  ordinary_meta="$(ordinary_redo_metadata "$head_sha")" || exit 3
  need_real_files "$head_sha"
  tracked="$(git status --porcelain --untracked-files=no)" || exit 3
  [[ -z "$tracked" ]] || { echo "Commit first: the archive is HEAD." >&2; exit 1; }
  [[ "${ANGELO_GCP_DRY_RUN:-0}" != "1" ]] || { local was=""; [[ "${2:-}" == "--full" ]] || was="$(confirmed_commit)"
    echo "dry run: would send $(git rev-parse --short=11 "$head_sha") ($([[ -n "$was" ]] && echo "the delta since ${was:0:11}" || echo "all of HEAD")) to $NAME and restart it (stages $STAGES); nothing was changed"; exit 0; }
  if [[ -n "$receipt" ]]; then check_receipt_path "$receipt"; fi
  token="$(vm_new_id)" || exit 3
  nonce="$(date +%s)-$$-$token"
  if [[ "$GCP_SIGNING_HOLD" == 1 ]]; then hold_intent "$head_sha" "$nonce" || exit 3; fi
  if [[ -n "$receipt" ]]; then
    vm_lock_take fresh "$head_sha" "$nonce" cold "$head_sha" || exit 3
  else
    vm_lock_take dispatch - "$nonce" cold "$head_sha" || exit 3
  fi
  if [[ "$GCP_SIGNING_HOLD" == 1 ]]; then
    VM_NEW_REQUEST=0   # The recorded signing intent owns cleanup from here, even before a receipt.
    hold_prepare "$head_sha" "$nonce" || exit 3
  fi
  work="$VM_JOURNAL/source"; mkdir "$work"
  snapshot_windows_inputs "$work/boot" "$head_sha" boot
  if [[ "$GCP_SIGNING_HOLD" == 1 ]]; then   # The boot's queue digest and startup script cover the signing hold.
    snapshot_windows_inputs "$work/signing" "$head_sha" signing &&
      hold_render_queue "$work/boot/windows_command_queue.ps1" "$head_sha" "$nonce" "$work/signing" &&
      hold_write_signing_bootstrap "$nonce" "$work/boot/windows_cloud_bootstrap.ps1" "$work/signing/windows_cloud_bootstrap.ps1" &&
      hold_record_boot "$work/boot" || exit 3
  fi
  queue_digest="$(queue_boot_digest "$work/boot")"
  save_predecessor_result
  prune_source_sends "$VM_CURRENT_NONCE" || exit 3
  [[ "${2:-}" == "--full" ]] || base="$(confirmed_commit)"
  vm_lock_require "$VM_LOCK_VALUE" && same_commit_still "$head_sha" || exit 3
  send_source "$work" "$nonce" "$base" "$head_sha"
  publish_tools "$work/boot" "$head_sha"
  export ANGELO_GCP_RUN_SINCE="${nonce%%-*}"   # The send's start (epoch), for the stall check.
  if [[ -n "$receipt" && -n "$runtime" ]]; then clear_stale_bench_metadata; fi
  vm_lock_require "$VM_LOCK_VALUE" || exit 3
  if [[ "+$STAGES+" == *+bench+* ]]; then retention=",angelo-workstation-retain=bench"; fi
  if [[ ! -f "$work/boot/windows_queue_loader.ps1" ]]; then
    old_loader="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(metadata.items.angelo-queue-loader)')"
    if [[ -n "$old_loader" ]]; then vm_mutate "remove previous boot's queue loader" compute instances remove-metadata "$NAME" --zone="$ZONE" --keys=angelo-queue-loader; fi
  fi
  # The new lease's nonce only becomes adoptable after the predecessor's shared results are gone.
  vm_remove_optional -r "gs://$BUCKET/result/" || exit 3
  vm_remove_optional -r "gs://$BUCKET/live/" || exit 3
  if [[ "$GCP_SIGNING_HOLD" == 1 ]]; then hold_sealed_iam || exit 3; fi
  vm_mutate "set request metadata" compute instances add-metadata "$NAME" --zone="$ZONE" \
    --metadata="angelo-dispatch-failed=,angelo-queue-sha256=$queue_digest,angelo-min-free-gb=${ANGELO_GCP_MIN_FREE_GB:-30},angelo-src-nonce=$nonce,angelo-src-commit=$head_sha,angelo-stop-when-done=$STOP_WHEN_DONE,angelo-stages=$STAGES,angelo-hold-minutes=$HOLD,angelo-libs-sha=$(git ls-tree "$head_sha" lib/windows_x64 | awk '{print $3}'),angelo-release-allow-missing=$ALLOW_MISSING,angelo-release-dlss=$RELEASE_DLSS,angelo-release-sign=$RELEASE_SIGN,angelo-release-signed-msi-sha256=$SIGNED_MSI_SHA256${STOCK_URL:+,angelo-stock-blender-url=$STOCK_URL}$EXTRA_META$retention$ordinary_meta" \
    --metadata-from-file="$(boot_metadata_files "$work/boot")"
  dispatch_redo "$head_sha" "$nonce" "$receipt" "$runtime" "${4:-}" "${5:-}"
  rm -rf "$work"; echo "Restarted; the validate stage runs again after the reboot. Watch with: $0 status"
}

status() {
  local identity objects
  vm_snapshot && [[ "$VM_CURRENT_BUCKET" == "$BUCKET" ]] && vm_lease_read || return 3
  echo "VM: $VM_STATUS"
  if [[ -n "$VM_CURRENT_FAILED" ]]; then
    echo "FAILED: pre-start dispatch $VM_CURRENT_FAILED; shared results may belong to its predecessor." >&2
    return 1
  fi
  if [[ -n "$VM_LEASE_NONCE" && "$VM_LEASE_NONCE" != - && "$VM_LEASE_NONCE" != "$VM_CURRENT_NONCE" ]]; then
    vm_refuse "the reserved request has not published its boot nonce."; return 3
  fi
  identity="$VM_INSTANCE_ID|$VM_CURRENT_GENERATION|$VM_CURRENT_LOCK|$VM_CURRENT_NONCE|$VM_CURRENT_COMMIT"
  objects="$(result_objects)" || return 3
  vm_snapshot && [[ "$VM_CURRENT_BUCKET" == "$BUCKET" && -z "$VM_CURRENT_FAILED" &&
    "$identity" == "$VM_INSTANCE_ID|$VM_CURRENT_GENERATION|$VM_CURRENT_LOCK|$VM_CURRENT_NONCE|$VM_CURRENT_COMMIT" ]] ||
    { vm_refuse "the VM request changed while reading status."; return 3; }
  echo "--- result objects: ${objects:-none}"
  echo "--- newest log lines:"; logs | tail -n 12
}

logs() {
  local tmp; tmp="$(mktemp -d)"
  g storage cp --quiet "gs://$BUCKET/logs/*" "$tmp/" 2>/dev/null || { echo "(no logs yet)"; return 0; }
  for f in $(ls -t "$tmp"); do echo "### $f"; tail -n "${ANGELO_GCP_LOG_LINES:-40}" "$tmp/$f"; done
  rm -rf "$tmp"
}

fetch() {
  mkdir -p "$OUT"; g storage cp --recursive "gs://$BUCKET/result/*" "gs://$BUCKET/logs/*" "$OUT/"
  echo "Downloaded to $OUT"; ls -lh "$OUT"
}

stop() {
  stop_owned_vm || return 3
  vm_lock_require "$VM_LOCK_VALUE" && vm_off "$VM_STATUS" || return 3
  vm_lock_release_if_off
}

# Remote commands (windows_command_queue.ps1): only a machine started by `redo` with ANGELO_GCP_HOLD_MINUTES > 0 runs them.
send() {
  local file="${2:?send FILE.ps1 [gui]}" prefix="cmd"
  [[ "${3:-}" == "gui" ]] && prefix="cmd-gui"
  local name
  vm_continue_or_take && require_legacy_command_queue || return 3
  name="$(date +%Y%m%d-%H%M%S)-$(basename "$file" .ps1)"
  vm_mutate "queue PowerShell command" storage cp --quiet "$file" "gs://$BUCKET/$prefix/$name.ps1" || return 3
  echo "queued $prefix/$name; output: $0 out"
}

# sync (what changed since the confirmed commit, received without a restart): gcp_windows_source.sh.

out() {
  local tmp; tmp="$(mktemp -d)"
  g storage cp --quiet "gs://$BUCKET/cmd-out/*" "$tmp/" 2>/dev/null || { echo "(no command output yet)"; return 0; }
  for f in $(ls "$tmp"/*.log | sort -r | head -n "${2:-3}"); do
    echo "### $(basename "$f") exit $(cat "$f.exit" 2>/dev/null | tr -d '[:space:]')"; tail -n "${ANGELO_GCP_LOG_LINES:-60}" "$f"
  done
  # A listing or download the machine could not make (windows_command_queue.ps1): its newest problem per queue.
  for f in "$tmp"/*-queue-problem.txt; do [[ -f "$f" ]] && echo "### $(basename "$f"): $(cat "$f")"; done
  rm -rf "$tmp"
}

release() {
  require_owned_wait && require_legacy_command_queue || return 3
  local marker="$VM_JOURNAL/release"; echo release > "$marker"
  vm_mutate "release command queue" storage cp --quiet "$marker" "gs://$BUCKET/$([[ "${2:-}" == "gui" ]] && echo cmd-gui || echo cmd)-release"
}

# GPU toolkit installers for the release stage. They are licensed downloads (NVIDIA's CUDA Toolkit, OptiX SDK and DLSS
# SDK headers, AMD's HIP SDK): whoever runs this downloaded them and accepted their terms; the machine installs what it
# finds here.
toolkits() {
  shift
  [[ $# -gt 0 ]] || { echo "toolkits FILE... (cuda_<version>_..._windows.exe, the OptiX SDK .exe, the AMD HIP SDK .exe, dlss-sdk-<version>-headers.zip)" >&2; exit 2; }
  local f
  for f in "$@"; do [[ -f "$f" ]] || { echo "$f is not a file" >&2; exit 1; }; done
  vm_publication || return 3
  vm_mutate "publish toolkits" storage cp "$@" "gs://$BUCKET/toolkits/" || return 3
  g storage ls -l "gs://$BUCKET/toolkits/"
}

# The Windows agent runtime for the release stage (doc/angelo/releasing.rst, "Agent runtime"): the folder a build machine
# names in ANGELO_AGENT_RUNTIME_DIR, exactly as on macOS. It is checked here (release_checks.py: the pinned files, x64
# executables, OpenAI's signature still on its unchanged helpers) and against its own SHA256SUMS when it has one; the
# pinned files and their sums then replace gs://<bucket>/agent-runtime/, and the machine checks the sums again and
# passes the folder to the build as ANGELO_AGENT_RUNTIME_DIR (windows_cloud_bootstrap.ps1).
agent_runtime() {
  local dir="${2:?agent-runtime DIR (the folder holding codex.exe, codex-code-mode-host.exe and the sandbox helpers)}"
  [[ -d "$dir" ]] || { echo "$dir is not a folder" >&2; exit 1; }
  python3 "$ROOT/scripts/angelo/release_checks.py" agent-runtime "$dir" --platform windows --no-run || exit 1
  if [[ -f "$dir/SHA256SUMS" ]]; then
    ( cd "$dir" && shasum -a 256 -c SHA256SUMS >/dev/null ) || { echo "$dir/SHA256SUMS does not match its files" >&2; exit 1; }
  fi
  local work name
  work="$(mktemp -d)"
  # Only the pinned files travel (agent_runtime.json, platforms.windows), with sums of exactly those.
  for name in $(python3 -c 'import json, sys
pin = json.load(open(sys.argv[1]))["platforms"]["windows"]
print(" ".join(pin["required"] + pin["optional"]))' "$ROOT/scripts/addons_core/angelo_agent/agent_runtime.json"); do
    if [[ -f "$dir/$name" ]]; then cp "$dir/$name" "$work/"; fi
  done
  ( cd "$work" && shasum -a 256 -- *.exe > SHA256SUMS )
  if [[ -f "$dir/PROVENANCE.txt" ]]; then cp "$dir/PROVENANCE.txt" "$work/"; fi
  vm_publication || return 3
  vm_remove_optional "gs://$BUCKET/agent-runtime/**" || return 3
  vm_mutate "publish agent runtime" storage cp "$work"/* "gs://$BUCKET/agent-runtime/" || return 3
  g storage ls -l "gs://$BUCKET/agent-runtime/"
  rm -rf "$work"
}

# A remote-signed release's inputs for the release stage (doc/angelo/releasing.rst, "Or SSL.com eSigner"): the public
# certificate, the signing VM's signed payload files and, for the second pass, its signed MSI. Every file travels with
# its SHA-256 in SHA256SUMS; the build machine checks them all and refuses any file the sums do not name.
release_signing() {
  local dir="${2:?release-signing DIR (certificate.crt, payload/..., optionally signed-msi/<name>.msi) or none}" work
  local roots=(certificate.crt payload) signed_msi_dir="" msi_count
  if [[ "$dir" == none ]]; then
    vm_publication && vm_remove_optional "gs://$BUCKET/release-signing/**" || return 3
    echo "release-signing inputs removed"; return 0
  fi
  [[ -f "$dir/certificate.crt" && -d "$dir/payload" ]] || { echo "$dir needs certificate.crt and payload/" >&2; exit 1; }
  if [[ -d "$dir/signed-msi" ]]; then
    signed_msi_dir="$dir/signed-msi"
    roots+=(signed-msi)
    msi_count="$(find "$signed_msi_dir" -type f -name '*.msi' | wc -l)" || return 1
    if (( msi_count != 1 )); then
      echo "$signed_msi_dir must hold exactly one .msi" >&2; return 1
    fi
  fi
  work="$(mktemp -d)" || return 1
  if ! ( cd "$dir" && find "${roots[@]}" -type f | LC_ALL=C sort |
    while IFS= read -r f; do shasum -a 256 -- "$f" || exit 1; done ) > "$work/SHA256SUMS"; then
    echo "Could not checksum release signing inputs in $dir." >&2
    rm -rf "$work"
    return 1
  fi
  vm_publication && vm_remove_optional "gs://$BUCKET/release-signing/**" || return 3
  vm_mutate "publish release signing inputs" storage cp --quiet --recursive "$dir/certificate.crt" "$dir/payload" "gs://$BUCKET/release-signing/" || return 3
  if [[ -n "$signed_msi_dir" ]]; then
    vm_mutate "publish signed MSI" storage cp --quiet --recursive "$signed_msi_dir" "gs://$BUCKET/release-signing/" || return 3
  fi
  vm_mutate "publish signing checksums" storage cp --quiet "$work/SHA256SUMS" "gs://$BUCKET/release-signing/SHA256SUMS" || return 3
  echo "release-signing: $(wc -l < "$work/SHA256SUMS" | tr -d ' ') files; the next release run signs (Presigned)"
  rm -rf "$work"
}

# Dispatching a redo and watching a run to its end (its result, the stall guard, wait_off).
source "$ROOT/scripts/angelo/gcp_windows_wait.sh"

# The full-feature build: only the 'release' stage, the machine powering itself off at the end, then wait_off.
release_build() {
  local vm STAGES=release
  vm="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(status)' 2>/dev/null || echo MISSING)"
  [[ "$vm" == TERMINATED || "$vm" == STOPPED ]] || { echo "The VM is $vm: another run may be using it. Wait for it to power off first." >&2; exit 1; }
  HOLD=0 STOP_WHEN_DONE=1 redo redo "${2:-}"
  wait_off
}

bench() {
  local mode="${2:-}" claude_version codex_version head_sha work only="${ANGELO_BENCH_ONLY:-}"
  local wait_minutes="${ANGELO_BENCH_CANDIDATE_WAIT_MINUTES:-0}"
  case "$mode" in
    prep|dry|prepdry) ;;
    run) [[ "${3:-}" == "--authorize-billed-runs" ]] || {
           echo "bench run sends BILLED model requests on the signed-in accounts: pass --authorize-billed-runs" >&2; exit 2; } ;;
    wait) wait_off; return ;;
    deliver) bench_deliver "$@"; return ;;
    *) echo "usage: $0 bench prep|dry|prepdry|run --authorize-billed-runs|deliver MSI [PREBOOT-REQUEST]|wait" >&2; exit 2 ;;
  esac
  head_sha="$(sender_commit)" || return 3
  [[ "$wait_minutes" =~ ^[0-9]+$ ]] || { echo "ANGELO_BENCH_CANDIDATE_WAIT_MINUTES: whole minutes" >&2; exit 2; }
  if (( wait_minutes > 0 )); then
    [[ "$mode" == prep || "$mode" == prepdry ]] || { echo "pre-boot (ANGELO_BENCH_CANDIDATE_WAIT_MINUTES) is for prep or prepdry" >&2; exit 2; }
    [[ -z "${ANGELO_BENCH_CANDIDATE_MSI:-}" ]] || { echo "pre-boot waits for its candidate: leave ANGELO_BENCH_CANDIDATE_MSI unset (bench deliver)" >&2; exit 2; }
  fi
  local runtime="${ANGELO_BENCH_MCP_RUNTIME:?set ANGELO_BENCH_MCP_RUNTIME to the frozen-runtime folder of the pilot}"
  # The CLI versions the Mac measures with; the VM installs exactly these (a missing version fails the stage): Claude
  # Code from npm at the Mac's version, stock Codex from its GitHub release at the agent runtime's pinned version.
  claude_version="${ANGELO_BENCH_CLAUDE_VERSION:-$("$HOME/.local/bin/claude" --version 2>/dev/null | awk '{print $1}')}"
  codex_version="${ANGELO_BENCH_CODEX_VERSION:-}"
  if [[ -z "$codex_version" ]]; then
    codex_version="$(git -C "$ROOT" cat-file blob "$head_sha:scripts/addons_core/angelo_agent/agent_runtime.json" |
      python3 -I -c 'import json, sys; print(json.load(sys.stdin)["version"])')" || return 3
  fi
  # The candidate: an MSI (a file here, uploaded; or vm:<path> on the machine) installed and frozen there; without
  # one, prep builds this commit (the 'release' stage) and the bench freezes that build.
  local candidate="${ANGELO_BENCH_CANDIDATE_MSI:-}" candidate_meta="" candidate_sha="${ANGELO_BENCH_CANDIDATE_SHA256:-}"
  if [[ -n "$candidate" && "$candidate" != vm:* ]]; then
    [[ -f "$candidate" ]] || { echo "ANGELO_BENCH_CANDIDATE_MSI: $candidate is not a file" >&2; exit 2; }
    [[ "$candidate" == /* ]] || candidate="$PWD/$candidate"
    candidate_sha="$(shasum -a 256 "$candidate" | awk '{print $1}')"
    candidate_meta="gs://$BUCKET/bench/candidate/$candidate_sha.msi"
  elif [[ -n "$candidate" ]]; then
    candidate_meta="${candidate#vm:}"
  fi
  [[ -n "$claude_version" && -n "$codex_version" ]] || {
    echo "Set ANGELO_BENCH_CLAUDE_VERSION and ANGELO_BENCH_CODEX_VERSION (the versions the Mac runs use)." >&2; exit 2; }
  [[ "$only" != *,* ]] || { echo "ANGELO_BENCH_ONLY: separate globs with spaces" >&2; exit 2; }
  # The ChatGPT account the billed runs must use, named by the operator's kit (never in this repository): the machine
  # exports it to every run (windows_final_runs.ps1), and each billed start refuses another (provider_accounts).
  local codex_account="${ANGELO_TEST_CODEX_ACCOUNT:?set ANGELO_TEST_CODEX_ACCOUNT to <account id prefix>|<email> (the release kit exports it)}"
  [[ "$codex_account" != *,* && "$codex_account" != *=* ]] || { echo "ANGELO_TEST_CODEX_ACCOUNT holds no , or =" >&2; exit 2; }
  # The Claude account a billed Claude step must use (an email or account UUID), named the same way; optional here
  # (a ChatGPT-only send has none), refused by each billed Claude start without it. Written on every send, empty
  # when unset, so a value an earlier send left in the metadata never carries over.
  local claude_account="${ANGELO_TEST_CLAUDE_ACCOUNT:-}"
  [[ "$claude_account" != *,* && "$claude_account" != *=* ]] || { echo "ANGELO_TEST_CLAUDE_ACCOUNT holds no , or =" >&2; exit 2; }
  local temp_root="${TMPDIR:-/tmp}"
  [[ "$temp_root" == /* ]] || temp_root="$PWD/$temp_root"   # redo changes directory.
  # An existing vm_exit already cleans up GCP_BENCH_WORK. For a direct launch,
  # vm_journal takes over from this local fallback before the first cloud write.
  if [[ -z "$VM_JOURNAL" ]]; then
    trap '[[ -z "$GCP_BENCH_WORK" ]] || rm -rf -- "$GCP_BENCH_WORK"' EXIT
  fi
  GCP_BENCH_WORK="$(mktemp -d "$temp_root/angelo-win-bench.XXXXXXXX")" || return 3
  work="$GCP_BENCH_WORK"
  git -C "$ROOT" cat-file blob "$head_sha:tests/python/angelo_agent/final_runs_mcp.py" > "$work/final_runs_mcp.py"
  python3 -I "$work/final_runs_mcp.py" bundle --runtime "$runtime" --into "$work/mcp-runtime.tar.gz" >/dev/null
  # prep also brings the full-feature build to this commit (the 'release' stage, incremental) unless an MSI is the
  # candidate; the bench freezes the candidate.
  STAGES="$([[ "$mode" == prep && -z "$candidate" && "$wait_minutes" == 0 ]] && echo release+bench || echo bench)"; HOLD=0; STOP_WHEN_DONE=1
  [[ "$STAGES" == bench && -z "${ANGELO_GCP_RUN_HOURS:-}" ]] && RUN_HOURS=$(( BENCH_HOURS + 1 ))
  # A pre-boot's wait comes before the request's own hours (the stage starts them with its candidate): the machine's
  # maximum run time covers both.
  (( wait_minutes > 0 )) && RUN_HOURS=$(( RUN_HOURS + (wait_minutes + 59) / 60 ))
  EXTRA_META=",angelo-bench-mode=$mode,angelo-bench-claude-version=$claude_version,angelo-bench-codex-version=$codex_version"
  EXTRA_META+=",angelo-bench-hours=$BENCH_HOURS,angelo-bench-stock-url=$BENCH_STOCK_URL,angelo-bench-only=$only"
  # The preparation's own deadline on the machine (windows_cloud_bootstrap.ps1), and a test-only hang in it.
  EXTRA_META+=",angelo-bench-prep-minutes=${ANGELO_GCP_BENCH_PREP_MINUTES:-90}"
  EXTRA_META+=",angelo-bench-test-prep-hang-minutes=${ANGELO_GCP_TEST_PREP_HANG_MINUTES:-0}"
  EXTRA_META+=",angelo-bench-signin-minutes=${ANGELO_BENCH_SIGNIN_MINUTES:-60}"
  EXTRA_META+=",angelo-bench-candidate-msi=$candidate_meta,angelo-bench-candidate-sha256=$candidate_sha"
  EXTRA_META+=",angelo-bench-candidate-wait-minutes=$wait_minutes"
  # The request's named inputs, each validated and written on every send: the session folder, the API-key secret name.
  git -C "$ROOT" cat-file blob "$head_sha:scripts/angelo/gcp_windows_bench_inputs.sh" > "$work/bench-inputs.sh"
  source "$work/bench-inputs.sh"
  if [[ "${ANGELO_GCP_DRY_RUN:-0}" == "1" ]]; then
    echo "DRY RUN: nothing is uploaded or started."
    echo "  VM $NAME in $ZONE (project $PROJECT), bucket gs://$BUCKET; stage bench, mode $mode"
    echo "  would upload: HEAD $(git -C "$ROOT" rev-parse --short "$head_sha") (as redo), $(ls -lh "$work/mcp-runtime.tar.gz" | awk '{print $5}') MCP runtime"
    echo "  metadata: angelo-stages=$STAGES${EXTRA_META//,/ }"
    echo "  then: wait-off (the run's DONE or FAILED, then confirm the VM is TERMINATED, stopping it if not)"
    rm -rf -- "$work"
    GCP_BENCH_WORK=""
    return 0
  fi
  EXTRA_META+=",angelo-bench-codex-account=$codex_account"   # After the dry run's listing: it never prints the email.
  EXTRA_META+=",angelo-bench-claude-account=$claude_account"   # The same: never printed.
  local vm; vm="$(vm_status)"
  [[ "$vm" == TERMINATED || "$vm" == STOPPED ]] || { echo "The VM is $vm: another run may be using it. Wait for it to power off first." >&2; exit 1; }
  BENCH_CANDIDATE_SHA="$candidate_sha" redo bench "" "$work/mcp-runtime.tar.gz" "$candidate" "$candidate_meta" "$head_sha"
  rm -rf -- "$work"
  GCP_BENCH_WORK=""
  if (( wait_minutes > 0 )); then wait_preboot; return; fi
  local code=0
  wait_off || code=$?
  echo "Results: gcloud storage ls gs://$BUCKET/bench/  (logs: $0 logs)"
  return "$code"
}

source "$ROOT/scripts/angelo/gcp_windows_provision.sh"

# The live MCP wrapper sources these entry points to keep one operation guard across its workflow.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return; fi
[[ "${ANGELO_GCP_DRY_RUN:-0}" != "1" ]] || case "${1:-}" in bench|clone|redo|release-build|status|logs|fetch|out|wait-off|wait-preboot|"") ;; *) echo "ANGELO_GCP_DRY_RUN=1: '${1:-}' has no dry run, so nothing was done" >&2; exit 2 ;; esac
case "${1:-}" in
  up) up ;; stop) stop ;; unlock) unlock "$@" ;; status) status ;; logs) logs ;; fetch) fetch ;; down) down "$@" ;;
  redo)
    if [[ "${2:-}" == --signing-hold ]]; then
      [[ $# == 2 ]] || exit 2
      source "$ROOT/scripts/angelo/gcp_windows_signing_hold.sh"
      hold_setup || exit 3
    fi
    redo redo "${2:-}" ;;
  request)
    shift
    source "$ROOT/scripts/angelo/gcp_windows_signing_hold.sh"
    signing_request "$@" ;;
  send) send "$@" ;; sync) sync ;; out) out "$@" ;; tools) tools ;; release) release "$@" ;; bench) bench "$@" ;;
  proof) ordinary_proof "$@" ;;
  toolkits) toolkits "$@" ;; agent-runtime) agent_runtime "$@" ;; release-build) release_build "$@" ;; release-signing) release_signing "$@" ;; wait-off) wait_off ;; wait-preboot) wait_preboot ;;
  clone) clone "$@" ;; oneshot-sources) oneshot_sources "$@" ;;
  *) awk 'NR == 1 { next } /^#/ { print; next } { exit }' "$0"; exit 2 ;;
esac
