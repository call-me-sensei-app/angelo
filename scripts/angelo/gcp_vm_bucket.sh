# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# GCS generation is the authority. An operation guard serializes workstation commands within a bucket;
# a separate reservation survives the shell, including while Windows is consuming the shared inputs.

VM_GUARD_COUNT=0
VM_UNCERTAIN=""
VM_JOURNAL=""

vm_refuse() { echo "REFUSED: $*" >&2; return 3; }
vm_off() { [[ "$1" == TERMINATED || "$1" == STOPPED ]]; }

vm_journal() {
  if [[ -z "$VM_JOURNAL" ]]; then
    local directory="${TMPDIR:-/tmp}" receipt="${ANGELO_GCP_OWNERSHIP_RECEIPT:-}"
    if [[ "$receipt" == /* && -d "${receipt%/*}/" ]]; then directory="${receipt%/*}/"; fi
    directory="${ANGELO_GCP_RECOVERY_DIR:-$directory}"
    VM_JOURNAL="$(mktemp -d "$directory/angelo-win-ownership.XXXXXXXX")" || return 3
    trap 'vm_exit $?' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
  fi
  # Do not record arbitrary command arguments (metadata can include account identifiers).
  printf '%s\n' "$*" >> "$VM_JOURNAL/recovery"
}

# Call before submitting a write. A failed synchronous gcloud invocation, including interruption, is
# insufficient evidence of rejection. Leave the operation guard in place for control-plane reconciliation.
vm_pending() {
  vm_journal "pending $*" || return 3
  VM_UNCERTAIN="$*"
}

vm_confirm() {
  vm_journal "confirmed $VM_UNCERTAIN" || return 3
  VM_UNCERTAIN=""
}

vm_mutate() {
  local label="$1"; shift
  # Check at each signing boot upload, including after source packing.
  if [[ "${GCP_SIGNING_HOLD:-0}" == 1 && "$1 $2" == "storage cp" ]]; then hold_sealed_iam || return 3; fi
  vm_pending "$label ($PROJECT/$ZONE/$NAME, gs://$BUCKET)" || return 3
  g "$@" || return 3
  vm_confirm
}

# Only gcloud's complete no-match diagnostic denotes absence. A partial result or additional
# diagnostic (403, interrupted listing, etc.) fails the prerequisite.
vm_storage_optional() {
  local result rc=0
  result="$(g storage "$@" 2>&1)" || rc=$?
  if (( rc == 0 )); then printf '%s' "$result"; return 0; fi
  if [[ "$result" == 'ERROR: (gcloud.storage.'"${1}"') One or more URLs matched no objects.' ]]; then return 0; fi
  printf '%s\n' "$result" >&2
  return 3
}

vm_remove_optional() {
  local url="${!#}" listed entry
  listed="$(vm_storage_optional ls "$url")" || return 3
  [[ -n "$listed" ]] || return 0
  while IFS= read -r entry; do
    [[ -z "$entry" || "$entry" == "gs://$BUCKET/"* ]] || return 3
  done <<< "$listed"
  vm_mutate "remove shared objects under $url" storage rm --quiet "$@"
}

# Pin the bytes to the described generation and confirm it is still the live generation (buckets
# may retain older versions). Strict comparison also checks the record's trailing newline.
vm_object_read() {
  local url="$1" generation again record
  generation="$(g storage objects describe "$url" --format='value(generation)')" || return 3
  [[ "$generation" =~ ^[1-9][0-9]*$ ]] || return 3
  record="$(g storage cat "$url#$generation" && printf X)" || return 3
  again="$(g storage objects describe "$url" --format='value(generation)')" || return 3
  [[ "$again" == "$generation" && "$record" == *$'\n'X ]] || return 3
  VM_OBJECT_GENERATION="$generation"
  VM_OBJECT_RECORD="${record%$'\n'X}"
}

vm_object_optional() {
  local listed
  VM_OBJECT_GENERATION=""; VM_OBJECT_RECORD=""
  listed="$(vm_storage_optional ls "$1")" || return 3
  [[ -n "$listed" ]] || return 0
  [[ "$listed" == "$1" ]] && vm_object_read "$1"
}

vm_object_require() {
  vm_object_read "$1" && [[ "$VM_OBJECT_GENERATION" == "$2" && "$VM_OBJECT_RECORD" == "$3" ]] ||
    vm_refuse "the live generation or record of $1 changed or could not be read."
}

vm_object_create() {
  local url="$1" record="$2" previous="${3:-0}" result action=create
  if [[ "$previous" != 0 ]]; then action=replace; fi
  vm_pending "$action $url if generation $previous with record [$record]" || return 3
  if ! result="$(printf '%s\n' "$record" | g storage cp --quiet --if-generation-match="$previous" - "$url" 2>&1)"; then
    printf '%s\n' "$result" >&2
    # A signing create may have been retried by the SDK. A competitor and its 412
    # cannot settle that pending write. Preserve the ordinary launcher's behavior.
    if [[ "${GCP_SIGNING_HOLD:-0}" != 1 && "$previous" == 0 && "$result" == *'HTTPError 412:'* ]] &&
       vm_object_read "$url" && [[ "$VM_OBJECT_RECORD" != "$record" ]]; then
      vm_confirm || return 3
    fi
    return 3
  fi
  vm_object_read "$url" && [[ "$VM_OBJECT_RECORD" == "$record" && "$VM_OBJECT_GENERATION" != "$previous" ]] || return 3
  vm_journal "generation $VM_OBJECT_GENERATION $url" && vm_confirm
}

vm_object_remove() {
  local url="$1" generation="$2" record="$3"
  vm_object_require "$url" "$generation" "$record" || return 3
  vm_pending "remove $url generation $generation with record [$record]" || return 3
  g storage rm --quiet --if-generation-match="$generation" "$url" >/dev/null || return 3
  vm_confirm
}

vm_new_id() { python3 -I -c 'import uuid; print(uuid.uuid4().hex)'; }
vm_guard_url() { printf 'gs://%s/angelo-windows-operation' "$1"; }
vm_lease_url() { printf 'gs://%s/angelo-windows-lease' "$BUCKET"; }

vm_guard_enter() {
  local bucket="$1" i url record token
  [[ "$bucket" =~ ^[a-z0-9._-]+$ && "$PROJECT" =~ ^[A-Za-z0-9._:-]+$ &&
     "$ZONE" =~ ^[a-z0-9-]+$ && "$NAME" =~ ^[a-z0-9-]+$ ]] || return 3
  url="$(vm_guard_url "$bucket")"
  for (( i=0; i<VM_GUARD_COUNT; i++ )); do
    if [[ "${VM_GUARD_URLS[i]}" == "$url" ]]; then
      vm_object_require "$url" "${VM_GUARD_GENERATIONS[i]}" "${VM_GUARD_RECORDS[i]}"
      return "$?"
    fi
  done
  vm_object_optional "$url" || return 3
  [[ -z "$VM_OBJECT_GENERATION" ]] || { vm_refuse "$url is held; retry after that operation or reconcile its recovery record."; return 3; }
  token="$(vm_new_id)" || return 3
  record="$PROJECT|$ZONE|$NAME|$(vm_lock_slug)|$token"
  vm_object_create "$url" "$record" || { vm_refuse "could not reserve $url; another operation or an unresolved write may own it."; return 3; }
  VM_GUARD_URLS[VM_GUARD_COUNT]="$url"
  VM_GUARD_GENERATIONS[VM_GUARD_COUNT]="$VM_OBJECT_GENERATION"
  VM_GUARD_RECORDS[VM_GUARD_COUNT]="$record"
  VM_GUARD_COUNT=$(( VM_GUARD_COUNT + 1 ))
}

vm_guard_require() {
  local i url
  url="$(vm_guard_url "${1:-$BUCKET}")"
  for (( i=0; i<VM_GUARD_COUNT; i++ )); do
    if [[ "${VM_GUARD_URLS[i]}" == "$url" ]]; then
      vm_object_require "$url" "${VM_GUARD_GENERATIONS[i]}" "${VM_GUARD_RECORDS[i]}"
      # Bash can otherwise return the EXIT trap's original failure status.
      return "$?"
    fi
  done
  vm_refuse "no operation guard for $url."
}

vm_guards_leave() {
  local i
  while (( VM_GUARD_COUNT > 0 )); do
    i=$(( VM_GUARD_COUNT - 1 ))
    vm_object_remove "${VM_GUARD_URLS[i]}" "${VM_GUARD_GENERATIONS[i]}" "${VM_GUARD_RECORDS[i]}" || return 3
    VM_GUARD_COUNT="$i"
  done
}

vm_exit() {
  local rc="$1"
  trap - EXIT
  if [[ -z "$VM_UNCERTAIN" ]]; then
    if (( rc != 0 )) && ! vm_lock_backout; then
      rc=3
      if [[ -n "${VM_DISPATCH_NONCE:-}" && -z "$VM_UNCERTAIN" ]]; then
        vm_pending "settle failed dispatch $VM_DISPATCH_NONCE generation $VM_LEASE_GENERATION" || VM_UNCERTAIN="dispatch settlement"
      fi
    fi
    if [[ -z "$VM_UNCERTAIN" ]] && declare -F vm_exit_hook >/dev/null; then vm_exit_hook || rc=3; fi
    if [[ -z "$VM_UNCERTAIN" ]]; then vm_guards_leave || rc=3; fi
  fi
  if [[ -n "$VM_UNCERTAIN" ]]; then rc=3; fi
  if [[ -n "$VM_UNCERTAIN" || "$rc" == 3 || "${VM_DISPATCH_SETTLED:-0}" == 1 ]]; then
    rm -rf "$VM_JOURNAL/source" "$VM_JOURNAL/candidate"
    echo "Windows ownership recovery record: $VM_JOURNAL." >&2
    if [[ -n "$VM_UNCERTAIN" || ( "$rc" == 3 && "${VM_DISPATCH_SETTLED:-0}" != 1 ) || "$VM_GUARD_COUNT" != 0 ]]; then echo "Reconcile any pending operation before cleanup or retry." >&2; fi
  else
    rm -rf "$VM_JOURNAL"
  fi
  if [[ -n "${GCP_BENCH_WORK:-}" ]]; then rm -rf "$GCP_BENCH_WORK"; fi
  exit "$rc"
}
