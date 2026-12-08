# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Phase 2's workstation continuation. The Studio lock/lease owns the lifecycle.
# The private hold directory binds the six-field receipt to the immutable VM ID,
# lease generation, selected boot, and raw queue evidence.
source "$ROOT/scripts/angelo/gcp_windows_signing_objects.sh"
source "$ROOT/scripts/angelo/gcp_windows_signing_release.sh"
source "$ROOT/scripts/angelo/gcp_windows_signing_close.sh"
source "$ROOT/scripts/angelo/gcp_windows_signing_boot.sh"

HOLD_GATED_KEY=angelo-release-gated-msi-sha256
HOLD_PAYLOAD_KEY=angelo-release-signed-payload-sha256
HOLD_SIGNED_KEY=angelo-release-signed-msi-sha256
HOLD_SUBSET_KEY=angelo-release-sign-set-sha256
HOLD_MARKER_KEY=angelo-signing-hold
HOLD_TIE_KEYS="$HOLD_GATED_KEY,$HOLD_PAYLOAD_KEY,$HOLD_SIGNED_KEY"
HOLD_STOPPED_KEYS="$HOLD_TIE_KEYS,$HOLD_MARKER_KEY,angelo-hold-minutes,angelo-release-sign"
HOLD_MINUTES=150
HOLD_SECONDS=$(( HOLD_MINUTES * 60 ))

hold_setup() {
  local slug="${ANGELO_VM_LOCK_SLUG:-}"
  HOLD_RECEIPT="${ANGELO_GCP_OWNERSHIP_RECEIPT:-}"
  [[ "$slug" =~ ^cut220-[0-9a-f]{32}$ && "$BUCKET" == "$PROJECT-$NAME" ]] ||
    { vm_refuse "signing needs a cut220 request ID and the builder's own bucket."; return 3; }
  hold_local root "$HOLD_RECEIPT" "hold-${slug#cut220-}" || return 3
  HOLD_DIR="${HOLD_RECEIPT%/*}"
  ANGELO_GCP_RECOVERY_DIR="$HOLD_DIR"
  GCP_SIGNING_HOLD=1
  HOLD="$HOLD_MINUTES"; STAGES=none; STOP_WHEN_DONE=1
  RELEASE_SIGN=""; SIGNED_MSI_SHA256=""; STOCK_URL=""
  ANGELO_GCP_RUN_DURATION="${HOLD_MINUTES}m"
  umask 077
}

hold_validate_account() {
  [[ "$1" == *@* && "${1%%@*}" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] &&
    [ "${1#*@}" = "$PROJECT.iam.gserviceaccount.com" ] ||
    vm_refuse "signing needs a dedicated service account of project $PROJECT."
}

hold_default_account() {
  GCP_SIGNING_ACCOUNT="${ANGELO_GCP_BUILDER_ACCOUNT:-$SA_EMAIL}"
  hold_validate_account "$GCP_SIGNING_ACCOUNT"
}


hold_prepare() {
  local commit="$1" nonce="$2" snapshot instance boot prior="" keys rc=0
  [[ ! -e "$HOLD_DIR/signing-scope" && ! -L "$HOLD_DIR/signing-scope" ]] || return 3
  snapshot="$(read_redo_request "$VM_LOCK_VALUE" reserved | hold_instance reserved - -)" || return 3
  IFS='|' read -r VM_STATUS instance boot keys <<< "$snapshot"
  [[ "$instance" == "$HOLD_INSTANCE_ID" && "$boot" == "$HOLD_PRIOR_BOOT" ]] || return 3
  # A successor cannot reconcile the originating guest's local journal.
  hold_release_listing "gs://$BUCKET/cmd/" --recursive &&
    [[ -z "$HOLD_RELEASE_LIST" ]] || { vm_refuse "the builder console queue is not provably empty."; return 3; }
  hold_release_listing "gs://$BUCKET/cmd-release" &&
    [[ -z "$HOLD_RELEASE_LIST" ]] || { vm_refuse "the builder release marker is not provably absent."; return 3; }
  vm_lock_require "$VM_LOCK_VALUE" && vm_off "$VM_STATUS" || return 3
  hold_generation "gs://$BUCKET/input/confirmed-commit" || rc=$?
  case "$rc" in 0) prior="$HOLD_OBJECT_GENERATION" ;; 4) ;; *) return 3 ;; esac
  hold_admit_iam && vm_lock_require "$VM_LOCK_VALUE" && vm_off "$VM_STATUS" || return 3
  if [[ -n "$keys" ]]; then
    vm_mutate "clear old signing-hold metadata" compute instances remove-metadata "$NAME" --zone="$ZONE" --keys="$keys" >/dev/null || return 3
  fi
  printf '%s|%s|%s|%s|%s|%s|%s|%s\n' "$VM_LEASE_GENERATION" "$instance" "$boot" "${prior:--}" \
    "$commit" "$nonce" "$VM_LOCK_VALUE" "$BUCKET" > "$VM_JOURNAL/signing-scope" || return 3
  hold_local publish "$VM_JOURNAL/signing-scope" "$HOLD_DIR/signing-scope" || return 3
  HOLD_INSTANCE_ID="$instance"; HOLD_PRIOR_BOOT="$boot"
  EXTRA_META=",$HOLD_MARKER_KEY=$nonce"
}

hold_read_scope() {
  local path="$HOLD_DIR/signing-scope" record commit nonce lock bucket
  local lock_pattern='^[^[:space:]|]+ [0-9]+ [^[:space:]|]+$'
  hold_local private "$path" && record="$(cat "$path")" || return 3
  IFS='|' read -r HOLD_LEASE HOLD_INSTANCE_ID HOLD_PRIOR_BOOT HOLD_PRIOR_CONFIRM commit nonce lock bucket <<< "$record"
  [[ "$HOLD_LEASE" =~ ^[1-9][0-9]*$ && "$HOLD_PRIOR_CONFIRM" =~ ^(-|[1-9][0-9]*)$ && "$lock" =~ $lock_pattern ]] &&
    [ "$commit|$nonce|$HOLD_INSTANCE_ID|$HOLD_PRIOR_BOOT" = "$HOLD_INTENT_COMMIT|$HOLD_INTENT_NONCE|$HOLD_INTENT_INSTANCE|$HOLD_INTENT_BOOT" ] &&
    [ "${lock%% *}|$bucket" = "$(vm_lock_slug)|$BUCKET" ] &&
    hold_record_matches signing-scope "$HOLD_LEASE|$HOLD_INSTANCE_ID|$HOLD_PRIOR_BOOT|$HOLD_PRIOR_CONFIRM|$commit|$nonce|$lock|$bucket" ||
    { vm_refuse "the saved signing scope does not confirm the exact intent."; return 3; }
  HOLD_SCOPE_LOCK="$lock"
  HOLD_SCOPE_SHA="$(hold_sha "$path")" || return 3
}

hold_scope() {
  hold_local private "$HOLD_RECEIPT" && read_ownership_receipt "$HOLD_RECEIPT" && hold_read_scope || return 3
  [ "$GCP_WAIT_COMMIT|$GCP_WAIT_NONCE|$GCP_WAIT_LOCK" = "$HOLD_INTENT_COMMIT|$HOLD_INTENT_NONCE|$HOLD_SCOPE_LOCK" ] ||
    { vm_refuse "the signing scope and six-field ownership receipt differ."; return 3; }
  HOLD_RECEIPT_SHA="$(hold_sha "$HOLD_RECEIPT")" || return 3
  HOLD_FROZEN="gs://$BUCKET/frozen/$GCP_WAIT_COMMIT"
  HOLD_STARTED_BOOT="$HOLD_PRIOR_BOOT"
  if [[ -e "$HOLD_DIR/signing-start" || -L "$HOLD_DIR/signing-start" ]]; then
    hold_local private "$HOLD_DIR/signing-start" || return 3
    HOLD_STARTED_BOOT="$(cat "$HOLD_DIR/signing-start")" || return 3
    [[ "$HOLD_STARTED_BOOT" =~ ^[+:.T0-9Z-]+$ && "$HOLD_STARTED_BOOT" != - &&
       "$HOLD_STARTED_BOOT" != "$HOLD_PRIOR_BOOT" ]] || return 3
  fi
}

hold_read() {
  local snapshot instance
  vm_lock_require "$GCP_WAIT_LOCK" && [[ "$VM_LEASE_GENERATION" == "$HOLD_LEASE" ]] || return 3
  snapshot="$(read_redo_request "$GCP_WAIT_LOCK" inspect "$GCP_WAIT_COMMIT" "$GCP_WAIT_NONCE" |
    hold_instance "$1" "$HOLD_INSTANCE_ID" "$GCP_WAIT_NONCE")" || return 3
  IFS='|' read -r HOLD_STATE instance HOLD_BOOT HOLD_GATED HOLD_PAYLOAD HOLD_SIGNED <<< "$snapshot"
  [[ "$HOLD_BOOT" == "$HOLD_STARTED_BOOT" ]] || { vm_refuse "the VM start differs from this signing request."; return 3; }
}

hold_running() {
  hold_read live && [[ "$HOLD_STATE" == RUNNING && "$HOLD_BOOT" != - && "$HOLD_BOOT" != "$HOLD_PRIOR_BOOT" ]]
}

hold_confirmation() {
  local confirmed="$VM_JOURNAL/confirmed-commit" rc=0
  # Only a generation-pinned read counts. The guest may replace its confirmation between the generation read and the
  # pinned copy (no old generations are kept): that read is discarded and logged, and ready polls again, at most
  # three times per request.
  hold_download "gs://$BUCKET/input/confirmed-commit" "$confirmed" poll || rc=$?
  if (( rc == 5 )); then
    HOLD_CONFIRM_REPLACED=$(( ${HOLD_CONFIRM_REPLACED:-0} + 1 ))
    echo "confirmation replaced during its read (generation $HOLD_OBJECT_GENERATION -> $HOLD_REPLACED_BY)" >&2
    (( HOLD_CONFIRM_REPLACED <= 3 )) && return 4
    vm_refuse "the guest kept replacing its confirmation during reads."; return 3
  fi
  (( rc == 0 )) || return "$rc"
  [[ "$HOLD_OBJECT_GENERATION" != "$HOLD_PRIOR_CONFIRM" ]] || return 4
  printf '%s' "$GCP_WAIT_COMMIT" | cmp -s - "$confirmed" ||
    { vm_refuse "the fresh guest confirmation names another commit."; return 3; }
}

hold_ready_record() {
  printf '%s|%s|%s|%s\n' "$HOLD_RECEIPT_SHA" "$HOLD_SCOPE_SHA" "$HOLD_BOOT" "$HOLD_OBJECT_GENERATION"
}

hold_require_ready() {
  local path="$HOLD_DIR/signing-ready"
  vm_bucket_busy && hold_running && hold_confirmation && hold_local private "$path" &&
    [[ "$(cat "$path")" == "$(hold_ready_record)" ]] ||
    { vm_refuse "the builder does not confirm this receipt's ready boot and source generation."; return 3; }
}

hold_ready() {
  local deadline=$((SECONDS + HOLD_SECONDS)) rc=0 boot confirmation probe="$VM_JOURNAL/probe.ps1"
  local queue_check="" queue_sha queue_path='C:\angelo\state\tools\windows_command_queue.ps1'
  if [[ -e "$HOLD_DIR/signing-ready" || -L "$HOLD_DIR/signing-ready" ]]; then hold_require_ready; return; fi
  while :; do
    hold_read live || return 3
    case "$HOLD_STATE" in
      RUNNING)
        hold_running || return 3
        rc=0; hold_confirmation || rc=$?
        case "$rc" in 0) break ;; 4) ;; *) return 3 ;; esac ;;
      STAGING|PROVISIONING) ;;
      *) vm_refuse "the builder left startup before confirming this source."; return 3 ;;
    esac
    (( SECONDS < deadline )) || { vm_refuse "the builder did not publish fresh source confirmation."; return 3; }
    sleep "${ANGELO_GCP_POLL_SECONDS:-15}"
  done
  hold_sealed_iam || return 3
  boot="$HOLD_BOOT"; confirmation="$HOLD_OBJECT_GENERATION"
  if hold_transfer_bound || [[ -e "$HOLD_DIR/signing-drain-v1" || -L "$HOLD_DIR/signing-drain-v1" ]]; then
    hold_local private "$HOLD_DIR/signing-queue-sha" || return 3
    queue_sha="$(cat "$HOLD_DIR/signing-queue-sha")"
    [[ "$queue_sha" =~ ^[0-9a-f]{64}$ ]] || return 3
    queue_check="
if ((Get-Content -LiteralPath 'C:\angelo\state\queue-tool.txt' -Raw).Trim() -cne '$queue_path' -or
    (Get-FileHash -LiteralPath '$queue_path' -Algorithm SHA256).Hash.ToLowerInvariant() -cne '$queue_sha') {
    throw 'wrong signing transfer queue tool'
}"
  fi
  cat > "$probe" <<PS
\$ErrorActionPreference = 'Stop'
\$header = @{ 'Metadata-Flavor' = 'Google' }
\$server = 'http://metadata.google.internal/computeMetadata/v1/instance/'
\$identity = Invoke-RestMethod -Headers \$header -Uri (\$server + 'id')
\$hold = Invoke-RestMethod -Headers \$header -Uri (\$server + 'attributes/$HOLD_MARKER_KEY')
\$nonce = (Get-Content -LiteralPath 'C:\angelo\state\src.nonce' -Raw).Trim()
\$commit = (Get-Content -LiteralPath 'C:\angelo\state\sent.commit' -Raw).Trim()
if ("\$identity" -cne '$HOLD_INSTANCE_ID' -or "\$hold" -cne '$GCP_WAIT_NONCE' -or
    \$nonce -cne '$GCP_WAIT_NONCE' -or \$commit -cne '$GCP_WAIT_COMMIT') { throw 'wrong signing hold boot' }
$queue_check
Write-Output 'PASS ready: $GCP_WAIT_COMMIT $GCP_WAIT_NONCE $HOLD_INSTANCE_ID'
PS
  hold_queue "$probe" ready "$deadline" || return 3
  vm_bucket_busy && hold_running && hold_confirmation &&
    [[ "$HOLD_BOOT" == "$boot" && "$HOLD_OBJECT_GENERATION" == "$confirmation" ]] || return 3
  hold_sealed_iam && hold_pass "PASS ready: $GCP_WAIT_COMMIT $GCP_WAIT_NONCE $HOLD_INSTANCE_ID" || return 3
  hold_ready_record > "$VM_JOURNAL/ready" || return 3
  hold_local publish "$VM_JOURNAL/ready" "$HOLD_DIR/signing-ready" || return 3
  echo "Signing hold ready for $GCP_WAIT_COMMIT ($GCP_WAIT_NONCE)."
}

hold_transfer_bound() {
  [[ -e "$HOLD_DIR/signing-interface-3" || -L "$HOLD_DIR/signing-interface-3" ]]
}

hold_transfer() {
  local operation="$1"; shift
  HOLD_VALIDATED_RECEIPT_SHA="${HOLD_RECEIPT_SHA:-}" python3 -IB "$ROOT/scripts/angelo/gcp_windows_signing_transfer.py" \
    "$operation" "$HOLD_RECEIPT" "${GCP_WAIT_COMMIT:-${ANGELO_GCP_EXPECTED_SOURCE:-}}" "$PROJECT" "$BUCKET" \
    "${HOLD_MSI:-}" "${HOLD_GATED:-}" "${HOLD_SIGNED:-}" "$HOLD_SECONDS" "$@"
}

hold_certificate_output() {
  python3 -IB - "$ROOT/scripts/angelo" "$HOLD_RECEIPT" "$GCP_WAIT_COMMIT" "$HOLD_RECEIPT_SHA" "$@" <<'PY'
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sys

scripts, receipt, cut, receipt_sha, filename, *reply = sys.argv[1:]
sys.path.insert(0, scripts)
from gcp_windows_signing_request import context, local, read, require, sha

receipt, path = Path(receipt), Path(filename)
hold = receipt.parent
work = hold.parent / "work2"
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

def open_directory(stack, name, parent=None):
    fd = os.open(name, flags, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd

try:
    fds = [int(fd) for fd in os.environ.get("CUT220_SIGN_LOCK_FDS", "").split(",") if fd]
    require(fds, "certificate request requires the Studio signing guard")
    for fd in fds:
        os.fstat(fd)
    require(read(hold / "signing-interface-3") == context(receipt, cut) and sha(local(receipt)) == receipt_sha,
            "certificate request differs from the acquired Studio hold")
    require(str(path) == filename and path.parent.parent == work
            and re.fullmatch(r"\.certificate-repack-[A-Za-z0-9_-]+", path.parent.name)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", path.name), "invalid certificate receipt path")
    with ExitStack() as opened:
        work_fd = open_directory(opened, "/")
        for part in work.parts[1:]:
            work_fd = open_directory(opened, part, work_fd)
        parent_fd = open_directory(opened, path.parent.name, work_fd)
        parent = os.fstat(parent_fd)
        for info, mask in ((os.fstat(work_fd), 0o022), (parent, 0o077)):
            require(info.st_uid == os.getuid() and not info.st_mode & mask, "unsafe certificate receipt directory")
        identity = f"{parent.st_dev}:{parent.st_ino}"
        if reply:
            expected, staged, uri, generation, leaf_sha = reply
            require(identity == expected, "certificate receipt directory changed")
            raw = json.dumps(dict(uri=uri, generation=generation, sha256=leaf_sha), separators=(",", ":"))
            raw = raw.encode("ascii") + b"\n"
            source = Path(staged)
            with source.open("x+b") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
                sealed = os.fstat(stream.fileno())
                os.link(local(source), path.name, dst_dir_fd=parent_fd, follow_symlinks=False)
                os.fsync(parent_fd)
                require(os.path.samestat(parent, path.parent.lstat()) and os.path.samestat(sealed, path.lstat()),
                        "certificate receipt path changed")
                stream.seek(0)
                require(stream.read(len(raw) + 1) == raw, "certificate receipt bytes changed during publication")
            # Bind the Kit's later open to the bytes written through the retained handle.
            print(hashlib.sha256(raw).hexdigest())
        else:
            try:
                os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                print(identity)
            else:
                raise ValueError("certificate receipt needs an unused path")
except (KeyError, OSError, TypeError, ValueError) as error:
    sys.exit(f"REFUSED: {error}")
PY
}

hold_put_certificate() {
  local file="$1" uri="$2" expected="$3" receipt="$4" copy="$VM_JOURNAL/certificate-upload"
  local readback="$VM_JOURNAL/certificate-readback" sealed="$VM_JOURNAL/certificate-reply"
  local directory generation pin receipt_sha
  [[ "$uri" == "$HOLD_FROZEN/certificate.cer" && "$expected" =~ ^[0-9a-f]{64}$ ]] ||
    { vm_refuse "expected the exact frozen certificate URI and a lowercase SHA-256."; return 3; }
  directory="$(hold_certificate_output "$receipt")" || return 3
  hold_local copy "$file" "$copy" && [[ "$(hold_sha "$copy")" == "$expected" ]] ||
    { vm_refuse "the selected certificate bytes differ from the expected SHA-256 or could not be read."; return 3; }
  hold_release_listing "$uri" || return 3
  if [[ -z "$HOLD_RELEASE_LIST" ]]; then
    hold_create_upload "$uri" "$copy" "$readback" "$expected" || return 3
    generation="$HOLD_OBJECT_GENERATION"
  else
    [[ "$HOLD_RELEASE_LIST" == "$uri" ]] && generation="$(hold_certificate_generation "$uri")" &&
      g storage cp --quiet "$uri#$generation" "$readback" >&2 || return 3
  fi
  pin="$uri#$generation"
  [[ "$(hold_certificate_generation "$pin")" == "$generation" ]] &&
    [[ -f "$readback" && ! -L "$readback" ]] &&
    cmp -s "$copy" "$readback" && [[ "$(hold_sha "$readback")" == "$expected" ]] && hold_require_ready >&2 &&
    [[ "$(hold_certificate_generation "$uri")" == "$generation" ]] ||
    { vm_refuse "certificate readback did not prove the selected generation and bytes."; return 3; }
  hold_sealed_iam && vm_journal "certificate generation $generation $uri (sha256 $expected)" &&
    receipt_sha="$(hold_certificate_output "$receipt" "$directory" "$sealed" "$uri" "$generation" "$expected")" &&
    [[ "$receipt_sha" =~ ^[0-9a-f]{64}$ ]] || return 3
  # The Kit also requires zero process status after the exit guard cleanup.
  printf 'BUILDER_CERTIFICATE_RECEIPT\t%s\n' "$receipt_sha"
}

signing_request() {
  local action="${1:-}"
  case "$action:$#" in
    ready:1|close:1|run:3|run:4|fetch:3|put-new:3|put-identical:3|put-certificate:5) ;;
    close:2) [[ "$2" == --force-stop ]] || return 2 ;;
    ties:*) [[ $# -ge 2 ]] || return 2 ;;
    artifact:4) [[ "$2" == recover ]] || return 2 ;;
    artifact:5) [[ "$2" == put || "$2" == run ]] || return 2 ;;
    *) echo "usage: request ready | ties KEY=VALUE... | run FILE LABEL | fetch URI FILE | put-identical FILE URI | put-certificate FILE EXACT_URI EXPECTED_SHA256 RECEIPT | artifact {put,run} REQUEST PROOF INPUT | artifact recover REQUEST PROOF | close [--force-stop]" >&2; return 2 ;;
  esac
  shift
  hold_setup || return 3
  if [[ "$action" == close ]]; then hold_close "$@"; return; fi
  hold_read_intent && hold_scope || return 3
  if [[ "$action" == artifact && "$1" == recover ]]; then
    hold_transfer "$@"
    return
  fi
  require_owned_wait && [[ "$VM_LEASE_GENERATION" == "$HOLD_LEASE" ]] || return 3
  local record
  for record in signing-release signing-force-stop signing-closing signing-closed; do
    [[ ! -e "$HOLD_DIR/$record" && ! -L "$HOLD_DIR/$record" ]] ||
      { vm_refuse "this signing hold is already closing; use request close."; return 3; }
  done
  hold_sealed_iam || return 3
  if [[ "$action" == ready ]]; then hold_ready; return; fi
  if [[ "$action" == put-certificate ]]; then
    hold_require_ready >&2 && hold_put_certificate "$@"
    return
  fi
  hold_require_ready || return 3
  case "$action" in
    ties) hold_ties "$@" ;;
    run)
      if hold_transfer_bound && [[ "$2" != repack || $# != 2 ]]; then
        vm_refuse "Studio witness commands require request artifact run."; return 3
      fi
      hold_run "$@" ;;
    fetch) hold_fetch "$@" ;;
    put-new)
      if hold_transfer_bound; then vm_refuse "Studio MSI uploads require request artifact put."; return 3; fi
      hold_put "$action" "$@" ;;
    put-identical) hold_put "$action" "$@" ;;
    artifact)
      hold_manifest && [[ -n "$HOLD_GATED" && -n "$HOLD_PAYLOAD" ]] || return 3
      hold_transfer "$@" ;;
  esac
}
