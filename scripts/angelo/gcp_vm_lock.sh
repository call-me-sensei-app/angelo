# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Windows workstation ownership. Every entry point takes the fixed bucket operation guard before
# checking the VM or changing shared data. The request lease survives that command until an
# off/release boundary. angelo-lock and LOCK-<slug> remain interlocks for older tooling.
source "$ROOT/scripts/angelo/gcp_vm_bucket.sh"

VM_LOCK_KEY=angelo-lock
VM_GENERATION_KEY=angelo-lock-generation
VM_LOCK_VALUE=""
VM_LEASE_GENERATION=""
VM_LEASE_RECORD=""
VM_NEW_REQUEST=0
VM_DISPATCH_NONCE=""
VM_DISPATCH_SETTLED=0
VM_PROVISIONING=0
VM_STARTED=0
VM_LIMIT_CHANGED=0

vm_lock_slug() {
  local slug="${ANGELO_VM_LOCK_SLUG:-$(basename "$ROOT")}"
  slug="$(printf '%s' "$slug" | tr -c 'A-Za-z0-9._-' '-' | cut -c1-60)"
  printf '%s' "${slug:-unnamed}"
}

vm_lock_age_min() {   # minutes since a lock's time field: an epoch, or ISO-8601 as written by hand
  # (LANE-RULES 10:55: "angelo-lock=<slug> <start time>", e.g. 2026-11-27T14:40+0900). Prints nothing when the time
  # cannot be read: such a lock is never stale (fail closed), and only its holder or `unlock --force` clears it
  # (2026-11-27, uiux-audit: an ISO time read as epoch 0 made a 4-minute-old hand lock on an off VM "stale").
  python3 - "${1:-}" <<'PY' 2>/dev/null || true
import datetime, re, sys, time
t = sys.argv[1]
if re.fullmatch(r"[0-9]+", t):
    when = int(t)
else:
    t = re.sub(r"([+-][0-9]{2})([0-9]{2})$", r"\1:\2", t.replace("Z", "+00:00"))
    try:
        d = datetime.datetime.fromisoformat(t)
    except ValueError:
        sys.exit(0)
    if d.tzinfo is None:
        sys.exit(0)            # no offset: the writer's clock is unknown, so the age is too
    when = int(d.timestamp())
age = (int(time.time()) - when) // 60
if age >= 0:
    print(age)
PY
}

vm_status() { g compute instances describe "$NAME" --zone="$ZONE" --format='value(status)' 2>/dev/null || echo UNKNOWN; }

vm_snapshot() {
  local fields
  fields="$(g compute instances describe "$NAME" --zone="$ZONE" --format=json | python3 -I -c '
import json, sys
project, zone, name = sys.argv[1:]
instance = json.load(sys.stdin)
path = f"/projects/{project}/zones/{zone}/instances/{name}"
if (instance["name"] != name or instance["zone"].rsplit("/", 1)[-1] != zone
        or not instance["selfLink"].endswith(path)):
    sys.exit("VM identity did not match")
rows = (instance.get("metadata") or {}).get("items", [])
items = {row["key"]: row["value"] for row in rows}
if len(items) != len(rows):
    sys.exit("Duplicate metadata keys")
values = (instance["status"], items.get("angelo-bucket") or f"{project}-{name}", items.get("angelo-lock", ""),
          items.get("angelo-lock-generation", ""), items.get("angelo-src-nonce", ""),
          str(instance.get("id", "")), items.get("angelo-workstation-created", ""),
          items.get("angelo-workstation-retain", ""), items.get("angelo-src-commit", ""),
          items.get("angelo-dispatch-failed", ""))
for value in values:
    if not isinstance(value, str) or any(c in value for c in "|\r\n"):
        sys.exit("Invalid VM metadata")
print("|".join(values))
' "$PROJECT" "$ZONE" "$NAME")" || { vm_refuse "could not read the exact VM and metadata for $NAME."; return 3; }
  IFS='|' read -r VM_STATUS VM_CURRENT_BUCKET VM_CURRENT_LOCK VM_CURRENT_GENERATION VM_CURRENT_NONCE \
    VM_INSTANCE_ID VM_CREATED_TOKEN VM_RETAIN_REASON VM_CURRENT_COMMIT VM_CURRENT_FAILED <<< "$fields"
  [[ "$VM_STATUS" =~ ^[A-Z_]+$ && "$VM_CURRENT_BUCKET" =~ ^[a-z0-9._-]+$ ]] || return 3
  [[ -z "$VM_CURRENT_FAILED" || "$VM_CURRENT_FAILED" =~ ^[A-Za-z0-9._-]{1,60}/[0-9]+-[0-9]+-[0-9a-f]{32}/[1-9][0-9]*$ ]]
}

# Include same-name machines in other zones. Unknown/incomplete input is a failure.
vm_bucket_sharers() {
  # The SDK otherwise warns and returns a successful partial inventory.
  CLOUDSDK_COMPUTE_ALLOW_PARTIAL_ERROR=false g compute instances list --format=json | python3 -I -c '
import json, sys
project, zone, name, bucket, dedicated_account = sys.argv[1:]
rows = json.load(sys.stdin)
if not isinstance(rows, list):
    sys.exit("Instance listing is not a list")
for row in rows:
    other = row["name"]
    where = row["zone"].rsplit("/", 1)[-1]
    state = row["status"]
    if not all(isinstance(v, str) and v and not any(c.isspace() for c in v) for v in (other, where, state)):
        sys.exit("Incomplete instance listing")
    metadata = (row.get("metadata") or {}).get("items", [])
    items = {item["key"]: item["value"] for item in metadata}
    if len(items) != len(metadata):
        sys.exit("Duplicate metadata keys in instance listing")
    if (where, other) == (zone, name):
        continue
    uses_bucket = (items.get("angelo-bucket") or f"{project}-{other}") == bucket
    uses_account = dedicated_account and any(account["email"] == dedicated_account
                                              for account in row.get("serviceAccounts", []))
    if uses_bucket or uses_account:
        print(f"{other} {state}")
' "$PROJECT" "$ZONE" "$NAME" "$BUCKET" "${GCP_SIGNING_ACCOUNT:-}"
}

vm_bucket_busy() {
  local rows row
  rows="$(vm_bucket_sharers)" || { vm_refuse "could not list every VM sharing $BUCKET."; return 3; }
  VM_BUCKET_SHARERS="$rows"
  while IFS= read -r row; do
    if [[ -n "$row" ]] && { [[ -n "${GCP_SIGNING_ACCOUNT:-}" ]] || ! vm_off "${row#* }"; }; then
      vm_refuse "bucket $BUCKET or its signing-hold builder account is also used by ${row%% *} (${row#* })."
      return 3
    fi
  done <<< "$rows"
}

vm_lock_is_stale() {
  local holder when rest age stale="${ANGELO_VM_LOCK_STALE_MINUTES:-30}"
  read -r holder when rest <<< "$1"
  age="$(vm_lock_age_min "$when")"
  [[ "$stale" =~ ^[0-9]+$ && -n "$age" ]] && (( age >= 10#$stale ))
}

# Old launcher markers contain "<lock> <vm>"; old MCP markers contain "<lock>".
# Ignore only a marker that matches the actual VM lock, even when slugs coincide.
vm_bucket_markers() {
  local own="$1" action="${2:-check}" urls url slug record generation
  VM_MARKER_GENERATION=""; VM_MARKER_RECORD=""
  urls="$(vm_storage_optional ls "gs://$BUCKET/LOCK-*")" || return 3
  while IFS= read -r url; do
    [[ -n "$url" ]] || continue
    slug="${url##*/LOCK-}"
    [[ "$url" == "gs://$BUCKET/LOCK-$slug" && "$slug" =~ ^[A-Za-z0-9._-]{1,60}$ ]] || return 3
    vm_object_read "$url" || { vm_refuse "could not confirm legacy marker $url."; return 3; }
    record="$VM_OBJECT_RECORD"; generation="$VM_OBJECT_GENERATION"
    if [[ -n "$own" && "$slug" == "${own%% *}" && ( "$record" == "$own $NAME" || "$record" == "$own" ) ]]; then
      VM_MARKER_GENERATION="$generation"; VM_MARKER_RECORD="$record"
    elif [[ "$action" == prune ]] && vm_off "$VM_STATUS" && vm_lock_is_stale "$record" &&
         [[ "$record" == "$slug "* ]]; then
      echo "Bucket $BUCKET: removing stale legacy marker $slug (all readers are off)." >&2
      vm_object_remove "$url" "$generation" "$record" || return 3
    else
      vm_refuse "legacy marker $url is held or its exact ownership could not be established."
      return 3
    fi
  done <<< "$urls"
}

vm_lease_read() {
  local record scope_project scope_zone scope_vm scope_bucket kind commit nonce lock
  vm_object_optional "$(vm_lease_url)" || return 3
  VM_LEASE_GENERATION="$VM_OBJECT_GENERATION"; VM_LEASE_RECORD="$VM_OBJECT_RECORD"; VM_LEASE_KIND=""; VM_LEASE_NONCE=""
  [[ "$VM_LEASE_GENERATION" == "$VM_CURRENT_GENERATION" ]] ||
    { vm_refuse "the live reservation generation does not match the VM metadata."; return 3; }
  [[ -n "$VM_LEASE_GENERATION" ]] || return 0
  record="$VM_LEASE_RECORD"
  IFS='|' read -r scope_project scope_zone scope_vm scope_bucket kind commit nonce lock <<< "$record"
  [[ "$record" == "$PROJECT|$ZONE|$NAME|$BUCKET|$kind|$commit|$nonce|$lock" &&
     "$lock" =~ ^[A-Za-z0-9._-]{1,60}\ [^[:space:]\|]+(\ [^[:space:]\|]+)?$ &&
     "$lock" == "$VM_CURRENT_LOCK" ]] ||
    { vm_refuse "the reservation of $BUCKET does not match the current $NAME lock."; return 3; }
  case "$kind" in
    legacy) [[ "$commit" == - && ( "$nonce" == - || "$nonce" =~ ^[0-9]+-[0-9]+-[0-9a-f]{32}$ ) ]] || return 3 ;;
    receipt) [[ "$commit" =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ && "$nonce" =~ ^[0-9]+-[0-9]+-[0-9a-f]{32}$ ]] || return 3 ;;
    *) return 3 ;;
  esac
  VM_LEASE_KIND="$kind"; VM_LEASE_NONCE="$nonce"
}

vm_lease_record() { printf '%s|%s|%s|%s|%s|%s|%s|%s' "$PROJECT" "$ZONE" "$NAME" "$BUCKET" "$@"; }

vm_lock_require() {
  vm_guard_require && vm_snapshot && [[ "$VM_CURRENT_BUCKET" == "$BUCKET" && "$VM_CURRENT_LOCK" == "$1" &&
       "$VM_CURRENT_GENERATION" == "$VM_LEASE_GENERATION" ]] &&
    { [[ -z "$VM_LEASE_GENERATION" ]] || vm_object_require "$(vm_lease_url)" "$VM_LEASE_GENERATION" "$VM_LEASE_RECORD"; } ||
    vm_refuse "VM $NAME no longer confirms this operation's exact ownership."
}

vm_lock_enter() {
  vm_guard_enter "$BUCKET" && vm_snapshot &&
    [[ "$VM_CURRENT_BUCKET" == "$BUCKET" ]] && vm_bucket_busy ||
    { vm_refuse "could not verify $NAME and all readers of $BUCKET under the operation guard."; return 3; }
  vm_lease_read || return 3
  VM_LOCK_VALUE="$VM_CURRENT_LOCK"
}

vm_lock_take() {
  local mode="${1:-}" commit="${2:--}" nonce="${3:--}" required_state="${4:-}" sender="${5:-}"
  local me wanted kind=legacy previous marker token new_lock=0 wrote_lease=0 prior_generation lease_commit="$commit"
  vm_lock_enter || return 3
  if [[ -n "$sender" ]]; then same_commit_still "$sender" || return 3; fi
  case "$required_state" in
    cold) vm_off "$VM_STATUS" || { vm_refuse "VM $NAME must be off; it is $VM_STATUS."; return 3; } ;;
  esac
  me="$(vm_lock_slug)"; previous="$VM_CURRENT_LOCK"
  vm_bucket_markers "$previous" prune || return 3
  if [[ -n "$previous" && "${previous%% *}" != "$me" ]]; then
    [[ -z "$VM_LEASE_GENERATION" ]] && vm_off "$VM_STATUS" && vm_lock_is_stale "$previous" ||
      { vm_refuse "VM $NAME is locked by ${previous%% *} (VM $VM_STATUS)."; return 3; }
  fi
  if [[ "$mode" == fresh ]]; then
    [[ -z "$VM_LEASE_GENERATION" && "${previous%% *}" != "$me" ]] ||
      { vm_refuse "VM $NAME already has a request; use its receipt or finish it first."; return 3; }
    kind=receipt
  elif [[ "$VM_LEASE_KIND" == receipt ]]; then
    vm_refuse "VM $NAME requires its existing request receipt."
    return 3
  fi
  if [[ "$mode" == dispatch || "$mode" == fresh ]]; then
    vm_journal "predecessor boot commit [$VM_CURRENT_COMMIT] nonce [$VM_CURRENT_NONCE] lock [$previous] lease generation [$VM_LEASE_GENERATION] record [$VM_LEASE_RECORD] failure [$VM_CURRENT_FAILED]" || return 3
  fi
  if [[ "$mode" == dispatch ]]; then lease_commit=-; fi
  if [[ "${previous%% *}" == "$me" ]]; then
    wanted="$previous"   # preserve ownership for a legacy held machine (including keep)
  else
    token="$(vm_new_id)" || return 3
    wanted="$me $(date +%s) $(hostname -s 2>/dev/null || echo host)-$token"
    new_lock=1
  fi
  if [[ -z "$VM_LEASE_GENERATION" || "$mode" == dispatch ]]; then
    if [[ -n "$sender" ]]; then same_commit_still "$sender" || return 3; fi
    prior_generation="${VM_LEASE_GENERATION:-0}"
    VM_LEASE_RECORD="$(vm_lease_record "$kind" "$lease_commit" "$nonce" "$wanted")"
    vm_object_create "$(vm_lease_url)" "$VM_LEASE_RECORD" "$prior_generation" || return 3
    VM_LEASE_GENERATION="$VM_OBJECT_GENERATION"
    wrote_lease=1
  fi
  VM_LOCK_VALUE="$wanted"
  if (( wrote_lease )); then
    vm_pending "write VM lock [$wanted] on $PROJECT/$ZONE/$NAME (previous [$previous])" || return 3
    g compute instances add-metadata "$NAME" --zone="$ZONE" --metadata="$VM_LOCK_KEY=$wanted,$VM_GENERATION_KEY=$VM_LEASE_GENERATION" >/dev/null || return 3
    vm_lock_require "$wanted" || return 3
    VM_NEW_REQUEST="$new_lock"
    if [[ "$mode" == dispatch || "$mode" == fresh ]]; then VM_DISPATCH_NONCE="$nonce"; fi
    vm_confirm || return 3
  fi
  # A stale lock on this VM may have its own marker. Remove only the generation already verified.
  if [[ -n "$VM_MARKER_GENERATION" && "$wanted" != "$previous" ]]; then
    vm_object_remove "gs://$BUCKET/LOCK-${previous%% *}" "$VM_MARKER_GENERATION" "$VM_MARKER_RECORD" || return 3
    VM_MARKER_GENERATION=""
  fi
  marker="gs://$BUCKET/LOCK-$me"
  if [[ -z "$VM_MARKER_GENERATION" ]]; then
    vm_object_create "$marker" "$wanted $NAME" || return 3
  fi
  vm_lock_require "$wanted" && vm_bucket_busy && vm_bucket_markers "$wanted" && [[ -n "$VM_MARKER_GENERATION" ]] || return 3
  echo "VM $NAME: locked by '$me' (bucket $BUCKET)"
}

# Standalone input publishers may use an off VM's own legacy hold. Queue tools can
# also be prepared for the next boot from that same legacy hold.
vm_publication() {
  local mode="${1:-idle}" sender="${2:-}"
  vm_lock_enter || return 3
  if [[ -n "$sender" ]]; then same_commit_still "$sender" || return 3; fi
  if [[ "$mode" != queue ]] || [[ -z "$VM_LOCK_VALUE" ]]; then vm_off "$VM_STATUS" || return 3; fi
  if [[ -n "$VM_LOCK_VALUE" ]]; then
    [[ "$VM_LEASE_KIND" != receipt && "${VM_LOCK_VALUE%% *}" == "$(vm_lock_slug)" ]] ||
      { vm_refuse "bucket $BUCKET is reserved for another request."; return 3; }
  fi
  vm_bucket_markers "$VM_LOCK_VALUE" prune || return 3
  [[ -z "$VM_LEASE_GENERATION" || -n "$VM_MARKER_GENERATION" ]]
}

vm_lock_clear() {
  local held="$1" slug="${1%% *}" marker generation="" record=""
  vm_lock_require "$held" || return 3
  if [[ -n "$VM_LEASE_GENERATION" ]]; then vm_off "$VM_STATUS" || return 3; fi
  if [[ -n "$held" ]]; then
    marker="gs://$BUCKET/LOCK-$slug"
    vm_object_optional "$marker" || return 3
    generation="$VM_OBJECT_GENERATION"; record="$VM_OBJECT_RECORD"
    [[ -z "$generation" || "$record" == "$held $NAME" || "$record" == "$held" ]] || return 3
    vm_pending "remove VM lock [$held] on $PROJECT/$ZONE/$NAME" || return 3
    g compute instances remove-metadata "$NAME" --zone="$ZONE" --keys="$VM_LOCK_KEY,$VM_GENERATION_KEY" >/dev/null || return 3
    vm_snapshot && [[ "$VM_CURRENT_BUCKET" == "$BUCKET" && -z "$VM_CURRENT_LOCK" && -z "$VM_CURRENT_GENERATION" ]] || return 3
    vm_confirm || return 3
    if [[ -n "$generation" ]]; then vm_object_remove "$marker" "$generation" "$record" || return 3; fi
  fi
  if [[ -n "$VM_LEASE_GENERATION" ]]; then
    vm_object_remove "$(vm_lease_url)" "$VM_LEASE_GENERATION" "$VM_LEASE_RECORD" || return 3
  fi
  VM_LEASE_GENERATION=""; VM_LEASE_RECORD=""; VM_LOCK_VALUE=""; VM_NEW_REQUEST=0
}

vm_lock_backout() {
  if [[ "${VM_PROVISIONING:-0}" == 1 ]]; then
    vm_provision_backout
    return "$?"
  fi
  if [[ -n "$VM_DISPATCH_NONCE" && "$VM_STARTED" == 0 ]]; then
    vm_fail_dispatch
    return "$?"
  fi
  (( VM_NEW_REQUEST && ! VM_STARTED )) || return 0
  [[ -n "$VM_LOCK_VALUE" ]] || return 0
  vm_lock_require "$VM_LOCK_VALUE" && vm_off "$VM_STATUS" || return 3
  if (( VM_LIMIT_CHANGED )); then restore_limit || return 3; fi
  vm_lock_clear "$VM_LOCK_VALUE"
}

# Publish a complete, private file in one step without replacing any existing path.
write_ownership_receipt() {
  python3 -I - "$1" "$NAME" "$ZONE" "$PROJECT" "$2" "$VM_LOCK_VALUE" "$3" <<'PY'
import json
import os
from pathlib import Path
import sys
import tempfile

path = Path(sys.argv[1])
fields = dict(zip(("vm", "zone", "project", "commit", "lock", "source_nonce"), sys.argv[2:]))
try:
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".angelo-ownership-") as staging:
        pending = Path(staging) / "receipt"
        with os.fdopen(os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            json.dump(fields, stream)
            stream.write("\n")
        os.link(pending, path)
except OSError as error:
    sys.exit(f"Could not publish ANGELO_GCP_OWNERSHIP_RECEIPT: {error.strerror}.")
PY
}

# The predecessor's nonce and result can still exist when a new lease fails. Keep a failed
# dispatch marker through lease release so a later legacy waiter cannot adopt that result.
vm_fail_dispatch() {
  local failed="${VM_LOCK_VALUE%% *}/$VM_DISPATCH_NONCE/$VM_LEASE_GENERATION"
  vm_lock_require "$VM_LOCK_VALUE" && vm_off "$VM_STATUS" || return 3
  if (( VM_LIMIT_CHANGED )); then restore_limit || return 3; fi
  vm_mutate "record failed pre-start dispatch $failed" compute instances add-metadata "$NAME" --zone="$ZONE" \
    --metadata="angelo-dispatch-failed=$failed" >/dev/null || return 3
  vm_lock_require "$VM_LOCK_VALUE" && vm_off "$VM_STATUS" && [[ "$VM_CURRENT_FAILED" == "$failed" ]] || return 3
  # The live MCP wrapper restores metadata before releasing this lease in its exit hook.
  # Other guard holders (including the kit) can only close a receipt-less request once it is cold and unowned.
  # A signing hold's recorded intent owns its lease: `request close` retires it (never-started).
  if [[ "${GCP_SIGNING_HOLD:-0}" == 1 ]]; then
    :
  elif [[ "${GCP_KEEP_GUARD:-0}" != 1 ]] || ! declare -F vm_exit_hook >/dev/null; then
    vm_lock_clear "$VM_LOCK_VALUE" || return 3
  fi
  VM_DISPATCH_SETTLED=1
  echo "FAILED: request $failed stopped before dispatch; VM $NAME is confirmed off." >&2
}

vm_lock_release_if_off() {
  vm_lock_require "$VM_LOCK_VALUE" || return 3
  vm_off "$VM_STATUS" || return 0
  [[ -n "$VM_LOCK_VALUE" && "${VM_LOCK_VALUE%% *}" == "$(vm_lock_slug)" ]] || return 0
  vm_lock_clear "$VM_LOCK_VALUE" || return 3
  echo "VM $NAME: $VM_STATUS, lock released"
}

unlock() {
  if [[ -n "${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" ]]; then
    require_owned_wait || return 3
  else
    vm_lock_enter || return 3
    if [[ "$VM_LEASE_KIND" == receipt && "${2:-}" != --force ]]; then
      vm_refuse "unlock requires the request receipt or an explicit --force on an off VM."
      return 3
    fi
  fi
  [[ -n "$VM_LOCK_VALUE" ]] || { echo "VM $NAME: no lock"; return 0; }
  if [[ "${VM_LOCK_VALUE%% *}" == "$(vm_lock_slug)" || "${2:-}" == --force ]] &&
     { vm_off "$VM_STATUS" || [[ -z "$VM_LEASE_GENERATION" && "${VM_LOCK_VALUE%% *}" == "$(vm_lock_slug)" ]]; }; then
    vm_lock_clear "$VM_LOCK_VALUE" || return 3
    echo "VM $NAME: lock released"
  else
    vm_refuse "VM $NAME is owned by ${VM_LOCK_VALUE%% *} (VM $VM_STATUS). A request lease is released only when off."
  fi
}
