# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Signing hold intent, guest release and resumable ownership removal.

hold_record() {
  local name="$1" value="$2" staged="$VM_JOURNAL/$1"
  local mode="${3:-publish}"
  if [[ "$mode" == replace ]]; then staged+=".revised"; fi
  printf '%s\n' "$value" > "$staged" && chmod 400 "$staged" && hold_local "$mode" "$staged" "$HOLD_DIR/$name"
}

hold_record_matches() {
  local path="$HOLD_DIR/$1"
  hold_local private "$path" && printf '%s\n' "$2" | cmp -s - "$path"
}

hold_context() {
  printf '%s|%s|%s|%s|%s' "$PROJECT" "$ZONE" "$NAME" "$BUCKET" "$(vm_lock_slug)"
}

hold_fence_uri() { printf 'gs://%s/signing-fences/%s' "$BUCKET" "$(vm_lock_slug)"; }

hold_intent() {
  local snapshot state instance boot unused
  hold_default_account && vm_guard_enter "$BUCKET" || return 3
  [[ ! -e "$HOLD_DIR/signing-intent" && ! -L "$HOLD_DIR/signing-intent" ]] ||
    { vm_refuse "this signing hold already has an intent; use request close."; return 3; }
  vm_lock_enter && vm_off "$VM_STATUS" && [[ -z "$VM_LOCK_VALUE" && -z "$VM_LEASE_GENERATION" ]] &&
    vm_bucket_markers "" || return 3
  vm_object_optional "$(hold_fence_uri)" && [[ -z "$VM_OBJECT_GENERATION" ]] ||
    { vm_refuse "this signing hold ID was fenced or its fence is unreadable."; return 3; }
  [[ ! -e "$HOLD_DIR/signing-closed" && ! -L "$HOLD_DIR/signing-closed" &&
     ! -e "$HOLD_DIR/signing-closing" && ! -L "$HOLD_DIR/signing-closing" ]] || return 3
  snapshot="$(read_redo_request "" reserved | hold_instance reserved - -)" || return 3
  IFS='|' read -r state instance boot unused <<< "$snapshot"
  # The account has its own record, written first: the intent keeps the kit's nine fields.
  if [[ -e "$HOLD_DIR/signing-account" || -L "$HOLD_DIR/signing-account" ]]; then
    hold_record_matches signing-account "$GCP_SIGNING_ACCOUNT" || { vm_refuse "this hold already names another builder account."; return 3; }
  else
    hold_record signing-account "$GCP_SIGNING_ACCOUNT" || return 3
  fi
  hold_record signing-intent "$(hold_context)|$1|$2|$instance|$boot" || return 3
  if [[ -n "${CUT220_SIGN_LOCK_FDS:-}${CUT220_SIGN_ATTEMPT:-}${CUT220_SIGN_PAYLOAD:-}" ]]; then
    hold_transfer bind || return 3
  fi
  HOLD_INSTANCE_ID="$instance"; HOLD_PRIOR_BOOT="$boot"
}

hold_read_intent() {
  local intent="$HOLD_DIR/signing-intent" context="$(hold_context)" raw account
  local supplied="${ANGELO_GCP_BUILDER_ACCOUNT:-}"
  hold_local private "$intent" && raw="$(cat "$intent")" && [[ "$raw" == "$context|"* ]] || return 3
  IFS='|' read -r HOLD_INTENT_COMMIT HOLD_INTENT_NONCE HOLD_INTENT_INSTANCE HOLD_INTENT_BOOT <<< "${raw#"$context|"}"
  [[ "$HOLD_INTENT_COMMIT" =~ ^[0-9a-f]{40}$ && "$HOLD_INTENT_NONCE" =~ ^[0-9]+-[0-9]+-[0-9a-f]{32}$ &&
     "$HOLD_INTENT_INSTANCE" =~ ^[0-9]+$ && "$HOLD_INTENT_BOOT" =~ ^[-+:.T0-9Z]+$ ]] &&
    hold_record_matches signing-intent "$context|$HOLD_INTENT_COMMIT|$HOLD_INTENT_NONCE|$HOLD_INTENT_INSTANCE|$HOLD_INTENT_BOOT" ||
    { vm_refuse "invalid signing-intent for this hold."; return 3; }
  if [[ "${1:-}" == replay && ! -e "$HOLD_DIR/signing-account" && ! -L "$HOLD_DIR/signing-account" ]]; then
    # Local settlement validates the original intent digest before it can be replayed.
    HOLD_INTENT_SHA="$(hold_sha "$intent")" && GCP_SIGNING_ACCOUNT="" && return 0
    return 3
  fi
  hold_local private "$HOLD_DIR/signing-account" && account="$(cat "$HOLD_DIR/signing-account")" ||
    { vm_refuse "this hold has no signing-account; reconcile it before live use."; return 3; }
  hold_validate_account "$account" && hold_record_matches signing-account "$account" || return 3
  [[ -z "$supplied" ]] || [ "$supplied" = "$account" ] ||
    { vm_refuse "ANGELO_GCP_BUILDER_ACCOUNT differs from the account in signing-intent."; return 3; }
  HOLD_INTENT_SHA="$(hold_sha "$intent")" || return 3
  GCP_SIGNING_ACCOUNT="$account"
}

hold_close_identity() {
  local intent="$HOLD_DIR/signing-intent" context="$(hold_context)"
  HOLD_INTENT_SHA=-; HOLD_RECEIPT_SHA=-; HOLD_SCOPE_SHA=-; HOLD_LEASE=-
  HOLD_INSTANCE_ID=-; HOLD_STARTED_BOOT=-; HOLD_PRIOR_BOOT=-
  GCP_WAIT_COMMIT=-; GCP_WAIT_NONCE=-; GCP_WAIT_LOCK=-
  if [[ -e "$intent" || -L "$intent" ]]; then
    hold_read_intent "$@" || return 3
    GCP_WAIT_COMMIT="$HOLD_INTENT_COMMIT"; GCP_WAIT_NONCE="$HOLD_INTENT_NONCE"; HOLD_INSTANCE_ID="$HOLD_INTENT_INSTANCE"
    HOLD_STARTED_BOOT="$HOLD_INTENT_BOOT"; HOLD_PRIOR_BOOT="$HOLD_INTENT_BOOT"
  else
    hold_default_account || return 3
  fi
  if [[ -e "$HOLD_RECEIPT" || -L "$HOLD_RECEIPT" ]]; then
    [[ "$HOLD_INTENT_SHA" != - ]] ||
      { vm_refuse "the signing receipt needs its matching account-bound intent."; return 3; }
    hold_scope || return 3
    if [[ -e "$HOLD_DIR/signing-start-pending" || -L "$HOLD_DIR/signing-start-pending" ]]; then
      hold_local private "$HOLD_DIR/signing-start-pending" &&
        [[ "$(cat "$HOLD_DIR/signing-start-pending")" == "$GCP_WAIT_COMMIT|$GCP_WAIT_NONCE" &&
           "$HOLD_STARTED_BOOT" != "$HOLD_PRIOR_BOOT" ]] ||
        { vm_refuse "the start was submitted or interrupted without a confirmed boot."; return 3; }
    fi
  else
    [[ ! -e "$HOLD_DIR/signing-start" && ! -L "$HOLD_DIR/signing-start" &&
       ! -e "$HOLD_DIR/signing-start-pending" && ! -L "$HOLD_DIR/signing-start-pending" ]] || return 3
    if [[ -e "$HOLD_DIR/signing-scope" || -L "$HOLD_DIR/signing-scope" ]]; then
      [[ "$HOLD_INTENT_SHA" != - ]] && hold_read_scope || return 3
      GCP_WAIT_LOCK="$HOLD_SCOPE_LOCK"
    fi
  fi
  HOLD_CLOSE_SEAL="$context|$HOLD_INTENT_SHA|$HOLD_RECEIPT_SHA|$HOLD_SCOPE_SHA"
}

# Finalization for a no-build hold produces DONE and a bootstrap transcript.
# The transcript must include this send and its own finalization footer.
hold_close_archives() {
  local result="gs://$BUCKET/result/DONE" failure="gs://$BUCKET/result/FAILED"
  local listed uri leaf done_generation log_generation archive done_sha log_sha archive_sha rc=0
  hold_generation "$failure" || rc=$?
  [[ "$rc" == 4 ]] || return 3
  archive="$(mktemp -d "$HOLD_DIR/signing-archives.XXXXXXXX")" || return 3
  hold_download "$result" "$archive/DONE" || return 3
  [[ "$(tr -d '\r' < "$archive/DONE")" == 'validate exit code: 0' ]] || return 3
  done_generation="$HOLD_OBJECT_GENERATION"
  listed="$(vm_storage_optional ls "gs://$BUCKET/logs/bootstrap-*.log")" || return 3
  while IFS= read -r uri; do
    leaf="${uri##*/}"
    [[ "$uri" == "gs://$BUCKET/logs/$leaf" && "$leaf" =~ ^bootstrap-[0-9]{8}-[0-9]{6}\.log$ ]] || return 3
    hold_download "$uri" "$archive/$leaf" || return 3
    if python3 -I - "$archive/$leaf" "$GCP_WAIT_NONCE" <<'PY'
from pathlib import Path
import sys

raw = Path(sys.argv[1]).read_bytes()
encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
lines = raw.decode(encoding, errors="replace").splitlines()
if any(line.startswith("BOOTSTRAP FAILED:") for line in lines):
    sys.exit(1)
remaining = iter(lines)
for marker in (f"== stage: receive source (send {sys.argv[2]})", "== stage: results"):
    if not any(line == marker for line in remaining):
        sys.exit(1)
sys.exit(0 if any(line in ("Windows PowerShell transcript end", "PowerShell transcript end") for line in remaining) else 1)
PY
    then
      log_generation="$HOLD_OBJECT_GENERATION"
      hold_generation "$result" && [[ "$HOLD_OBJECT_GENERATION" == "$done_generation" ]] || return 3
      done_sha="$(hold_sha "$archive/DONE")" && log_sha="$(hold_sha "$archive/$leaf")" || return 3
      printf '%s %s %s\n%s %s %s\n' "$done_generation" "$done_sha" "$result" \
        "$log_generation" "$log_sha" "$uri" > "$archive/generations" || return 3
      archive_sha="$(hold_sha "$archive/generations")" || return 3
      HOLD_ARCHIVE="${archive##*/}:$archive_sha"
      return 0
    fi
    rm -f -- "$archive/$leaf" || return 3
  done <<< "$listed"
  return 3
}

hold_archive_record() {
  local archive="$HOLD_DIR/${HOLD_ARCHIVE%:*}" uri generation digest file count=0
  local expected="gs://$BUCKET/result/DONE" bootstrap="gs://$BUCKET/logs/bootstrap-"
  [[ "$HOLD_ARCHIVE" =~ ^signing-archives\.[A-Za-z0-9]{8}:[0-9a-f]{64}$ ]] &&
    hold_local private "$archive/generations" && [[ "$(hold_sha "$archive/generations")" == "${HOLD_ARCHIVE#*:}" ]] || return 3
  while read -r generation digest uri; do
    file="${uri##*/}"
    if (( count == 0 )); then
      [[ "$uri" == "$expected" ]] || return 3
    else
      [[ "$uri" == "$bootstrap"* && "$file" =~ ^bootstrap-[0-9]{8}-[0-9]{6}\.log$ ]] || return 3
    fi
    [[ "$generation" =~ ^[1-9][0-9]*$ && "$digest" =~ ^[0-9a-f]{64}$ ]] &&
      hold_local private "$archive/$file" && [[ "$(hold_sha "$archive/$file")" == "$digest" ]] || return 3
    count=$((count + 1))
  done < "$archive/generations"
  [[ "$count" == 2 ]]
}

# Read the stopped target with the lock still present or both lock keys absent.
hold_terminal() {
  local actual_lock actual_generation action=reserved mode=idle snapshot state
  vm_guard_require && vm_snapshot && vm_off "$VM_STATUS" && [[ "$VM_CURRENT_BUCKET" == "$BUCKET" ]] || return 3
  actual_lock="$VM_CURRENT_LOCK"; actual_generation="$VM_CURRENT_GENERATION"
  [[ ( -z "$actual_lock" && -z "$actual_generation" ) ||
     ( "$actual_lock" == "$GCP_WAIT_LOCK" && "$actual_generation" == "$HOLD_LEASE" ) ]] || return 3
  if [[ "$HOLD_CLEANUP" == signing ]]; then action=inspect; mode=retire; fi
  snapshot="$(VM_LEASE_GENERATION="$actual_generation" read_redo_request "$actual_lock" "$action" "$GCP_WAIT_COMMIT" "$GCP_WAIT_NONCE" |
    hold_instance "$mode" "$HOLD_INSTANCE_ID" "$GCP_WAIT_NONCE")" || return 3
  IFS='|' read -r state HOLD_TERMINAL_INSTANCE HOLD_TERMINAL_BOOT HOLD_TERMINAL_META <<< "$snapshot"
  [[ "$HOLD_INSTANCE_ID" == - || "$HOLD_TERMINAL_BOOT" == "$HOLD_STARTED_BOOT" ]]
}

hold_finish_close() {
  local marker="gs://$BUCKET/LOCK-$(vm_lock_slug)" lease="$(vm_lease_url)" record got_lease got_marker
  local settled guard="$HOLD_DIR/signing-close-guard" pin_mode=publish
  hold_terminal && vm_bucket_markers "$GCP_WAIT_LOCK" || return 3
  got_marker="${VM_MARKER_GENERATION:--}"
  [[ "$got_marker" == - || ( "$got_marker" == "$HOLD_CLOSE_MARKER" && "$VM_MARKER_RECORD" == "$GCP_WAIT_LOCK $NAME" ) ]] || return 3
  vm_object_optional "$lease" || return 3
  got_lease="${VM_OBJECT_GENERATION:--}"
  record="$(vm_lease_record receipt "$GCP_WAIT_COMMIT" "$GCP_WAIT_NONCE" "$GCP_WAIT_LOCK")"
  [[ "$got_lease" == - || ( "$got_lease" == "$HOLD_LEASE" && "$VM_OBJECT_RECORD" == "$record" ) ]] || return 3
  if (( HOLD_CLOSE_ORPHAN )); then
    [[ -z "$VM_CURRENT_LOCK" && "$got_marker" == - ]] || return 3
  fi
  if [[ -n "$VM_CURRENT_LOCK" ]]; then
    [[ "$got_lease" != - && "$got_marker" == "$HOLD_CLOSE_MARKER" ]] || return 3
    if [[ "$HOLD_TERMINAL_META" == signing ]]; then
      VM_LEASE_GENERATION="$HOLD_LEASE"; VM_LEASE_RECORD="$record"; VM_LOCK_VALUE="$GCP_WAIT_LOCK"
      hold_read close && vm_off "$HOLD_STATE" && restore_limit && hold_read restored && vm_off "$HOLD_STATE" &&
        [[ "$HOLD_GATED:$HOLD_PAYLOAD:$HOLD_SIGNED" == "$HOLD_CLOSE_TIES" ]] || return 3
      vm_pending "clear signing hold ties [$GCP_WAIT_LOCK]" || return 3
      g compute instances remove-metadata "$NAME" --zone="$ZONE" \
        --keys="$HOLD_STOPPED_KEYS" >/dev/null || return 3
      hold_terminal && [[ "$VM_CURRENT_LOCK" == "$GCP_WAIT_LOCK" && "$HOLD_TERMINAL_META" == reset ]] && vm_confirm || return 3
    fi
    vm_pending "remove signing lock [$GCP_WAIT_LOCK]" || return 3
    g compute instances remove-metadata "$NAME" --zone="$ZONE" \
      --keys="$VM_LOCK_KEY,$VM_GENERATION_KEY" >/dev/null || return 3
    hold_terminal && [[ -z "$VM_CURRENT_LOCK" && "$HOLD_TERMINAL_META" != signing ]] && vm_confirm || return 3
  fi
  hold_terminal && [[ -z "$VM_CURRENT_LOCK" && "$HOLD_TERMINAL_META" != signing ]] || return 3
  if [[ "$got_marker" != - ]]; then
    [[ "$got_lease" != - ]] && vm_object_remove "$marker" "$got_marker" "$GCP_WAIT_LOCK $NAME" || return 3
  fi
  # Keep the operation guard pending across the last deletion and local proof.
  # The lease blocks acquisition until this point even if the VM lock is gone.
  vm_pending "settle signing retirement [$GCP_WAIT_LOCK], lease $got_lease, plan $HOLD_CLOSE_SHA" || return 3
  if [[ "$got_lease" != - ]]; then
    vm_object_require "$lease" "$got_lease" "$record" &&
      g storage rm --quiet --if-generation-match="$got_lease" "$lease" >/dev/null || return 3
  fi
  vm_object_optional "$lease" && [[ -z "$VM_OBJECT_GENERATION" ]] && vm_bucket_markers "" &&
    hold_terminal && [[ -z "$VM_CURRENT_LOCK" && "$HOLD_TERMINAL_META" != signing ]] || return 3
  vm_guard_require || return 3
  # A pending plan can contain positive evidence collected before IAM changed.
  # Settle the proven cleanup as incomplete when the seal no longer holds.
  if [[ "$HOLD_OUTCOME" == guest-release ]] && ! hold_sealed_iam; then
    HOLD_OUTCOME=off-incomplete; HOLD_ARCHIVE=-; HOLD_DRAIN_PROOF=-
    hold_record signing-closing "$(hold_close_line)" replace &&
      HOLD_CLOSE_SHA="$(hold_sha "$HOLD_DIR/signing-closing")" &&
      vm_journal "revised signing retirement plan $HOLD_CLOSE_SHA after IAM refusal" || return 3
  fi
  # Save the originating guard before settlement so a different invocation can
  # finish its exact deletion. Earlier failed settlement writes can leave a pin.
  [[ ! -e "$guard" && ! -L "$guard" ]] || pin_mode=replace
  settled="$HOLD_CLOSE_SHA|$HOLD_TERMINAL_INSTANCE|$HOLD_TERMINAL_BOOT"
  hold_record signing-close-guard "guard-v1|$settled|$VM_OBJECT_GENERATION|$VM_OBJECT_RECORD" "$pin_mode" &&
    hold_record signing-settled "$settled"
}

hold_close_authority() {
  local lock
  vm_guard_require && vm_snapshot && [[ "$VM_CURRENT_BUCKET" == "$BUCKET" ]] || return 3
  VM_LOCK_VALUE="$VM_CURRENT_LOCK"
  if [[ -n "$VM_CURRENT_LOCK" || -n "$VM_CURRENT_GENERATION" ]]; then
    vm_lease_read || return 3
    vm_bucket_markers "$VM_LOCK_VALUE" || return 3
    return 0
  fi
  vm_bucket_markers "" && vm_object_optional "$(vm_lease_url)" || return 3
  [[ -n "$VM_OBJECT_GENERATION" ]] || return 0

  # Acquisition publishes the lease before either lock key or the legacy marker.
  # Only a signing intent with no later local authority can own this window.
  lock="${VM_OBJECT_RECORD##*|}"
  [[ "$HOLD_RECEIPT_SHA" == - && "$HOLD_SCOPE_SHA" == - && "$GCP_WAIT_NONCE" != - &&
     "${lock%% *}" == "$(vm_lock_slug)" && "$lock" =~ ^[^[:space:]]+\ [0-9]+\ [^[:space:]\|]+-[0-9a-f]{32}$ &&
     "$VM_OBJECT_RECORD" == "$(vm_lease_record receipt "$GCP_WAIT_COMMIT" "$GCP_WAIT_NONCE" "$lock")" ]] || return 3
  GCP_WAIT_LOCK="$lock"; HOLD_LEASE="$VM_OBJECT_GENERATION"
  hold_terminal && [[ -z "$VM_CURRENT_LOCK" ]] || return 3
  if [[ -e "$HOLD_DIR/signing-orphan-lease" || -L "$HOLD_DIR/signing-orphan-lease" ]]; then
    hold_record_matches signing-orphan-lease "$HOLD_CLOSE_SEAL|$lock|$HOLD_LEASE"
  else
    hold_record signing-orphan-lease "$HOLD_CLOSE_SEAL|$lock|$HOLD_LEASE"
  fi
}

hold_plan_close() {
  local snapshot state instance boot keys
  HOLD_CLEANUP=untouched; HOLD_OUTCOME=never-started; HOLD_ARCHIVE=-; HOLD_CLOSE_TIES=-; HOLD_DRAIN_PROOF=-
  hold_close_authority || return 3
  HOLD_CLOSE_MARKER="${VM_MARKER_GENERATION:--}"
  if [[ -n "$VM_LEASE_GENERATION" ]]; then
    [[ "$GCP_WAIT_NONCE" != - ]] &&
      [ "$VM_LEASE_RECORD" = "$(vm_lease_record receipt "$GCP_WAIT_COMMIT" "$GCP_WAIT_NONCE" "$VM_LOCK_VALUE")" ] &&
      { [[ "$HOLD_CLOSE_MARKER" == - ]] || [ "$VM_MARKER_RECORD" = "$VM_LOCK_VALUE $NAME" ]; } || return 3
    if [[ "$HOLD_SCOPE_SHA" != - ]]; then
      [ "$VM_LOCK_VALUE|$VM_LEASE_GENERATION" = "$GCP_WAIT_LOCK|$HOLD_LEASE" ] ||
        { vm_refuse "live lock or lease generation differs from the saved signing scope."; return 3; }
    else
      GCP_WAIT_LOCK="$VM_LOCK_VALUE"; HOLD_LEASE="$VM_LEASE_GENERATION"
    fi
    [[ "$HOLD_RECEIPT_SHA" == - || "$HOLD_CLOSE_MARKER" != - ]] || return 3
    snapshot="$(read_redo_request "$GCP_WAIT_LOCK" scope | hold_instance reserved "$HOLD_INSTANCE_ID" "$GCP_WAIT_NONCE")" || return 3
    IFS='|' read -r state instance boot keys <<< "$snapshot"
    [[ "$boot" == "$HOLD_STARTED_BOOT" ]] || return 3
    if [[ ",$keys," == *",$HOLD_MARKER_KEY,"* ]]; then
      HOLD_CLEANUP=signing
      hold_read close || return 3
      HOLD_CLOSE_TIES="$HOLD_GATED:$HOLD_PAYLOAD:$HOLD_SIGNED"
      if [[ "$HOLD_STARTED_BOOT" == "$HOLD_PRIOR_BOOT" ]]; then
        vm_off "$HOLD_STATE" || return 3
      else
        hold_release_guest "$@" || return 3
      fi
    else
      [[ "$HOLD_RECEIPT_SHA" == - ]] && vm_off "$state" || return 3
    fi
  else
    [[ "$HOLD_SCOPE_SHA" == - && "$HOLD_RECEIPT_SHA" == - && -z "$VM_LOCK_VALUE" && "$HOLD_CLOSE_MARKER" == - ]] || return 3
  fi
  hold_terminal
}

hold_close_record() {
  local path="$1" raw lock lease extra fields
  hold_local private "$path" && raw="$(cat "$path")" && [[ "$raw" == "$HOLD_CLOSE_SEAL|"* ]] || return 3
  IFS='|' read -r HOLD_OUTCOME HOLD_CLEANUP lock lease HOLD_CLOSE_MARKER HOLD_ARCHIVE HOLD_CLOSE_TIES HOLD_DRAIN_PROOF extra <<< "${raw#"$HOLD_CLOSE_SEAL|"}"
  fields="$HOLD_CLOSE_SEAL|$HOLD_OUTCOME|$HOLD_CLEANUP|$lock|$lease|$HOLD_CLOSE_MARKER|$HOLD_ARCHIVE|$HOLD_CLOSE_TIES"
  if [[ "$raw" == "$fields" ]]; then HOLD_DRAIN_PROOF=-; else fields+="|$HOLD_DRAIN_PROOF"; fi
  [[ "$raw" == "$fields" ]] && hold_record_matches "${path##*/}" "$raw" &&
    [[ "$HOLD_OUTCOME" =~ ^(guest-release|never-started|forced-stop|off-incomplete)$ && "$HOLD_CLEANUP" =~ ^(signing|untouched)$ &&
     ( "$lock" == - || "$lock" == "$(vm_lock_slug) "* ) && "$lease" =~ ^(-|[1-9][0-9]*)$ &&
     "$HOLD_CLOSE_MARKER" =~ ^(-|[1-9][0-9]*)$ ]] || return 3
  if [[ "$HOLD_CLEANUP" == signing ]]; then
    [[ "$HOLD_CLOSE_TIES" =~ ^([0-9a-f]{64})?:([0-9a-f]{64})?:([0-9a-f]{64})?$ ]] || return 3
  else
    [[ "$HOLD_CLOSE_TIES" == - ]] || return 3
  fi
  if [[ "$HOLD_OUTCOME" == guest-release ]]; then
    [[ "$HOLD_DRAIN_PROOF" != - ]] ||
      { vm_refuse "legacy guest-release has no originating drain proof."; return 3; }
    [[ "$HOLD_CLEANUP" == signing && "$HOLD_STARTED_BOOT" != "$HOLD_PRIOR_BOOT" ]] &&
      hold_archive_record && hold_release_local_proof || return 3
  else
    [[ "$HOLD_ARCHIVE" == - && "$HOLD_DRAIN_PROOF" == - ]] || return 3
  fi
  if [[ "$HOLD_SCOPE_SHA" != - ]]; then
    [ "$lock|$lease" = "$GCP_WAIT_LOCK|$HOLD_LEASE" ] || return 3
  fi
  GCP_WAIT_LOCK="$lock"; HOLD_LEASE="$lease"
  HOLD_CLOSE_ORPHAN=0
  if [[ -e "$HOLD_DIR/signing-orphan-lease" || -L "$HOLD_DIR/signing-orphan-lease" ]]; then
    [[ "$HOLD_OUTCOME" == never-started && "$HOLD_CLEANUP" == untouched && "$HOLD_CLOSE_MARKER" == - &&
       "$lock" != - && "$lease" != - && "$HOLD_SCOPE_SHA" == - && "$HOLD_RECEIPT_SHA" == - ]] &&
      hold_record_matches signing-orphan-lease "$HOLD_CLOSE_SEAL|$lock|$lease" || return 3
    HOLD_CLOSE_ORPHAN=1
  fi
}

hold_fence_close() {
  local fence record
  [[ "$HOLD_RECEIPT_SHA" == - ]] || return 0
  # Fence a delayed invocation even if its local receipt path differs.
  fence="$(hold_fence_uri)"; record="$(hold_context)|never-acquire"
  vm_object_optional "$fence" || return 3
  if [[ -z "$VM_OBJECT_GENERATION" ]]; then
    vm_object_create "$fence" "$record"
  else
    [[ "$VM_OBJECT_RECORD" == "$record" ]]
  fi
}

hold_check_settled() {
  local path="$HOLD_DIR/signing-settled" record digest instance boot
  hold_local private "$path" && record="$(cat "$path")" || return 3
  IFS='|' read -r digest instance boot <<< "$record"
  [[ "$digest" == "$HOLD_CLOSE_SHA" && "$instance" =~ ^[0-9]+$ && "$boot" =~ ^[-+:.T0-9Z]+$ &&
     ( "$HOLD_INSTANCE_ID" == - || ( "$instance" == "$HOLD_INSTANCE_ID" && "$boot" == "$HOLD_STARTED_BOOT" ) ) ]] &&
    hold_record_matches signing-settled "$digest|$instance|$boot" || return 3
  HOLD_SETTLED_RECORD="$record"
}

hold_close_guard() {
  local pin="$HOLD_DIR/signing-close-guard" finished="$HOLD_DIR/signing-guard-finished"
  local uri="$(vm_guard_url "$BUCKET")" prefix="guard-v1|$HOLD_SETTLED_RECORD|"
  local proof generation="" record token live_generation
  if [[ -e "$pin" || -L "$pin" ]]; then
    hold_local private "$pin" && proof="$(cat "$pin")" && [[ "$proof" == "$prefix"* ]] || return 3
    IFS='|' read -r generation record <<< "${proof#"$prefix"}"
    token="${record##*|}"
    [[ "$generation" =~ ^[1-9][0-9]*$ && "$token" =~ ^[0-9a-f]{32}$ &&
       "$record" == "$PROJECT|$ZONE|$NAME|$(vm_lock_slug)|$token" ]] &&
      hold_record_matches signing-close-guard "$prefix$generation|$record" || return 3
  else
    # Older settlements lack a pin. Only authoritative absence can reconcile
    # those guards, since there is no safe way to identify a live one to remove.
    proof="guard-absent-v1|$HOLD_SETTLED_RECORD"
  fi
  if [[ -e "$finished" || -L "$finished" ]]; then
    hold_record_matches signing-guard-finished "$proof" || return 3
  else
    vm_journal "reconcile signing close guard $uri generation ${generation:-unknown}" &&
      hold_release_listing "$uri" || return 3
    if [[ -n "$HOLD_RELEASE_LIST" ]]; then
      [[ -n "$generation" && "$HOLD_RELEASE_LIST" == "$uri" ]] ||
        { vm_refuse "could not reconcile this settlement's originating operation guard."; return 3; }
      live_generation="$(g storage objects describe "$uri" --format='value(generation)')" &&
        [[ "$live_generation" =~ ^[1-9][0-9]*$ ]] || return 3
      if [[ "$live_generation" == "$generation" ]]; then
        g storage cat "$uri#$generation" | cmp -s - <(printf '%s\n' "$record") ||
          { vm_refuse "the live operation guard does not match this settlement's pin."; return 3; }
        vm_pending "remove signing close guard $uri generation $generation" &&
          g storage rm --quiet --if-generation-match="$generation" "$uri" >/dev/null || return 3
      fi
    fi
    # A different live generation belongs to another operation and is left alone.
    hold_record signing-guard-finished "$proof" publish-identical || return 3
  fi
  if (( VM_GUARD_COUNT == 1 )) && [[ "${VM_GUARD_URLS[0]}" == "$uri" && "${VM_GUARD_GENERATIONS[0]}" == "$generation" ]]; then
    VM_GUARD_COUNT=0
  fi
  if [[ -n "$VM_UNCERTAIN" ]]; then vm_confirm || return 3; fi
}

hold_close_line() {
  printf '%s|%s|%s|%s|%s|%s|%s|%s|%s' "$HOLD_CLOSE_SEAL" "$HOLD_OUTCOME" "$HOLD_CLEANUP" "$GCP_WAIT_LOCK" \
    "$HOLD_LEASE" "$HOLD_CLOSE_MARKER" "$HOLD_ARCHIVE" "$HOLD_CLOSE_TIES" "$HOLD_DRAIN_PROOF"
}

hold_replay_close() {
  local closing="$HOLD_DIR/signing-closing" closed="$HOLD_DIR/signing-closed"
  hold_close_identity replay && hold_close_record "$closing" &&
    HOLD_CLOSE_SHA="$(hold_sha "$closing")" && hold_check_settled && hold_close_guard || return 3
  hold_local publish-identical "$closing" "$closed" || return 3
}

hold_close() {
  local closing="$HOLD_DIR/signing-closing" closed="$HOLD_DIR/signing-closed" settled="$HOLD_DIR/signing-settled"
  if [[ ! -e "$closed" && ! -L "$closed" && ! -e "$settled" && ! -L "$settled" ]]; then
    hold_close_identity && vm_guard_enter "$BUCKET" || return 3
    if [[ ! -e "$settled" && ! -L "$settled" ]]; then
      vm_bucket_busy || return 3
      if [[ -e "$closing" || -L "$closing" ]]; then
        hold_close_record "$closing" && hold_fence_close || return 3
      else
        hold_plan_close "$@" && hold_fence_close || return 3
        if [[ "$HOLD_LEASE" == - ]]; then vm_pending "settle idle signing retirement $(vm_lock_slug)" || return 3; fi
        hold_record signing-closing "$(hold_close_line)" || return 3
        hold_close_record "$closing" || return 3
      fi
      HOLD_CLOSE_SHA="$(hold_sha "$closing")" && hold_finish_close || return 3
    fi
  fi
  hold_replay_close || return 3
  printf 'Signing hold closed (%s, %s).\n' "$GCP_WAIT_NONCE" "$HOLD_OUTCOME"
  [[ "$HOLD_OUTCOME" == guest-release || "$HOLD_OUTCOME" == never-started ]] || return 5
}
