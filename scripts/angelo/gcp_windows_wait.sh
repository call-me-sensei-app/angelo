# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Dispatching and watching a Windows run (sourced by gcp_windows_validate.sh; needs NAME, ZONE, BUCKET, STAGES,
# MAX_HOURS, HEARTBEAT_MINUTES, STALL_MINUTES, STALL_CONFIRM and g): the run's result, a release stage's failures, a
# hung run (the stall guard), and wait_off, which confirms the machine is powered off after every use and puts its
# maximum run time back to the default; a pre-boot's wait for PREBOOT READY and its `bench deliver`.

check_receipt_path() {
  local path="$1" slug="${ANGELO_VM_LOCK_SLUG:-}"
  [[ "$slug" =~ ^cut220-[A-Za-z0-9._-]{1,53}$ ]] || {
    echo "ANGELO_GCP_OWNERSHIP_RECEIPT needs a unique ANGELO_VM_LOCK_SLUG of the form cut220-<request-id> (60 characters at most)." >&2; exit 2; }
  [[ "$path" == /* && "$path" != */ && -d "${path%/*}/" && ! -e "$path" && ! -L "$path" ]] || {
    echo "ANGELO_GCP_OWNERSHIP_RECEIPT must be an unused absolute file path in an existing directory." >&2; exit 2; }
}

# One snapshot ties the target, power state and exact lock to the metadata we inspect.
read_redo_request() {
  local lock="$1" format='json(name,zone,selfLink,status,metadata.items)'; shift
  case "$1" in reserved|scope|inspect) format=json ;; esac
  g compute instances describe "$NAME" --zone="$ZONE" --format="$format" |
    python3 -I -c '
import json, sys
from urllib.parse import urlsplit

project, zone, vm, bucket, lock, generation, signing, action, *args = sys.argv[1:]
try:
    instance = json.load(sys.stdin)
    target = ["projects", project, "zones", zone, "instances", vm]
    metadata = instance["metadata"]["items"]
    items = {item["key"]: item["value"] for item in metadata}
    if ((items.get("angelo-bucket") or f"{project}-{vm}") != bucket
            or instance["name"] != vm or instance["zone"].rsplit("/", 1)[-1] != zone
            or urlsplit(instance["selfLink"]).path.split("/")[-6:] != target
            or len(items) != len(metadata) or items.get("angelo-lock") != (lock or None)
            or items.get("angelo-lock-generation") != (generation or None)):
        raise ValueError
    if action not in ("attached", "scope", "inspect") and instance["status"] not in ("TERMINATED", "STOPPED"):
        raise ValueError
    if action == "stale":
        print(",".join(sorted(key for key in items if key.startswith("angelo-bench-") and key not in args)))
    elif action not in ("reserved", "scope"):
        commit, nonce = args
        if items.get("angelo-src-commit") != commit or items.get("angelo-src-nonce") != nonce:
            raise ValueError
        if action == "attached" and signing != "1" and items.get("angelo-signing-hold"):
            sys.exit("REFUSED: use request actions for the signing hold.")
    if action in ("reserved", "scope", "inspect"):
        json.dump(instance, sys.stdout)
except (AttributeError, KeyError, TypeError, ValueError):
    sys.exit(f"REFUSED: VM {vm} did not confirm this request and its metadata.")
' "$PROJECT" "$ZONE" "$NAME" "$BUCKET" "$lock" "$VM_LEASE_GENERATION" "${GCP_SIGNING_HOLD:-0}" "$@"
}

clear_stale_bench_metadata() {
  local stale entry entries=() keys=()
  IFS=, read -r -a entries <<< "$EXTRA_META"
  for entry in "${entries[@]}"; do keys+=("${entry%%=*}"); done
  stale="$(read_redo_request "$VM_LOCK_VALUE" stale "${keys[@]}")" || exit 3
  if [[ -n "$stale" ]]; then
    vm_lock_require "$VM_LOCK_VALUE" || exit 3
    vm_mutate "remove stale bench metadata" compute instances remove-metadata "$NAME" --zone="$ZONE" --keys="$stale" >/dev/null
  fi
}

# A private copy binds the bytes we hash to the bytes handed to gcloud.
snapshot_candidate() {
  local file="$1" expected="$2" copy="$3" actual
  [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || return 3
  cp -- "$file" "$copy" || return 3
  actual="$(shasum -a 256 "$copy" | awk '{print $1}')" || return 3
  [[ "$actual" == "$expected" ]] || { vm_refuse "candidate changed after it was selected."; return 3; }
}

upload_candidate() {
  local file="$1" expected="$2" url="$3" copy="$VM_JOURNAL/candidate" listed generation actual again
  [[ "$url" == "gs://$BUCKET/bench/candidate/$expected.msi" ||
     "$url" == "gs://$BUCKET/mcpwin-msi/$expected/"* ]] || return 3
  [[ "$url" != *[\#\*\?\[\]]* && "$url" != *[[:cntrl:]]* ]] || return 3
  snapshot_candidate "$file" "$expected" "$copy" || return 3
  listed="$(vm_storage_optional ls "$url")" || return 3
  if [[ -z "$listed" ]]; then
    vm_mutate "upload candidate $expected" storage cp --if-generation-match=0 "$copy" "$url" || return 3
  else
    [[ "$listed" == "$url" ]] || return 3
    generation="$(g storage objects describe "$url" --format='value(generation)')" || return 3
    [[ "$generation" =~ ^[1-9][0-9]*$ ]] || return 3
    actual="$(g storage cat "$url#$generation" | shasum -a 256 | awk '{print $1}')" || return 3
    again="$(g storage objects describe "$url" --format='value(generation)')" || return 3
    [[ "$generation" == "$again" && "$actual" == "$expected" ]] ||
      { vm_refuse "candidate $url does not confirm SHA-256 $expected at a stable generation."; return 3; }
  fi
  rm -f "$copy"
}

dispatch_redo() {
  local commit="$1" nonce="$2" receipt="$3" runtime="$4" candidate="$5" candidate_meta="$6"
  vm_lock_require "$VM_LOCK_VALUE" || exit 3
  read_redo_request "$VM_LOCK_VALUE" verify "$commit" "$nonce" || exit 3
  if [[ -n "$receipt" ]]; then
    if [[ "${GCP_SIGNING_HOLD:-0}" == 1 ]]; then hold_prestart "$commit" "$nonce" cold || exit 3; fi
    write_ownership_receipt "$receipt" "$commit" "$nonce"
  fi
  if [[ "$candidate_meta" == gs://* && "$candidate" != vm:* ]]; then
    upload_candidate "$candidate" "$BENCH_CANDIDATE_SHA" "$candidate_meta" || exit 3
  fi
  if [[ -n "$runtime" ]]; then
    if [[ -n "$receipt" ]]; then read_redo_request "$VM_LOCK_VALUE" verify "$commit" "$nonce" || exit 3; fi
    vm_mutate "upload bench runtime" storage cp "$runtime" "gs://$BUCKET/bench/mcp-runtime.tar.gz" || exit 3
  fi
  vm_mutate "set run limit" compute instances set-scheduling "$NAME" --zone="$ZONE" \
    --max-run-duration="${ANGELO_GCP_RUN_DURATION:-${RUN_HOURS}h}" --instance-termination-action=STOP || exit 3
  VM_LIMIT_CHANGED=1
  vm_lock_require "$VM_LOCK_VALUE" && read_redo_request "$VM_LOCK_VALUE" verify "$commit" "$nonce" || exit 3
  GCP_WAIT_BOUND=1; GCP_WAIT_GENERATION="$VM_LEASE_GENERATION"; GCP_WAIT_BOUND_LOCK="$VM_LOCK_VALUE"
  GCP_WAIT_BOUND_NONCE="$nonce"; GCP_WAIT_BOUND_COMMIT="$commit"
  if [[ "${GCP_SIGNING_HOLD:-0}" == 1 ]]; then
    hold_prestart "$commit" "$nonce" scheduled && hold_start "$commit" "$nonce" || exit 3
  else
    vm_pending "start VM $PROJECT/$ZONE/$NAME (lock [$VM_LOCK_VALUE], source $commit/$nonce, lease generation $VM_LEASE_GENERATION)" || exit 3
    g compute instances start "$NAME" --zone="$ZONE" || exit 3
  fi
  VM_STARTED=1
  vm_confirm || exit 3
}

# Keep the exact terminal bytes beside the predecessor identity in the private journal before clearing
# shared results. An unreadable predecessor is a pre-start failure, so the live objects remain intact.
save_predecessor_result() {
  local kind url listed
  for kind in DONE FAILED; do
    url="gs://$BUCKET/result/$kind"
    listed="$(vm_storage_optional ls "$url")" || return 3
    if [[ -n "$listed" ]]; then
      [[ "$listed" == "$url" ]] && g storage cat "$url" > "$VM_JOURNAL/predecessor-$kind" || return 3
    fi
  done
}

read_ownership_receipt() {
  local path="$1" fields
  [[ "$path" == /* ]] || return 3
  fields="$(python3 -I - "$path" "$PROJECT" "$ZONE" "$NAME" "${ANGELO_VM_LOCK_SLUG:-}" <<'PYRECEIPT'
import json
from pathlib import Path
import re
import sys

path, project, zone, vm, slug = sys.argv[1:]
def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate keys")
    return result

try:
    file = Path(path)
    if file.is_symlink() or not file.is_file():
        raise ValueError("receipt is not a regular file")
    with file.open(encoding="utf-8") as stream:
        receipt = json.load(stream, object_pairs_hook=unique)
    if (set(receipt) != {"project", "zone", "vm", "lock", "commit", "source_nonce"}
            or (receipt["project"], receipt["zone"], receipt["vm"]) != (project, zone, vm)
            or not re.fullmatch(r"cut220-[A-Za-z0-9._-]{1,53}", slug)
            or not re.fullmatch(re.escape(slug) + r" [0-9]+ [^\s|]+", receipt["lock"])
            or not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", receipt["commit"])
            or not re.fullmatch(r"[0-9]+-[0-9]+-[0-9a-f]{32}", receipt["source_nonce"])):
        raise ValueError("identity mismatch")
    print(receipt["lock"], receipt["commit"], receipt["source_nonce"], sep="|")
except (OSError, KeyError, TypeError, ValueError):
    sys.exit("REFUSED: could not validate the six-field Windows ownership receipt.")
PYRECEIPT
)" || return 3
  IFS='|' read -r GCP_WAIT_LOCK GCP_WAIT_COMMIT GCP_WAIT_NONCE <<< "$fields"
}

# Hold the operation guard while revalidating the receipt and through any ensuing write.
# Both waiter styles retain the generation, lock and boot source identity they joined.
require_owned_wait() {
  vm_lock_enter && bind_owned_wait
}

bind_owned_wait() {
  local path="${ANGELO_GCP_OWNERSHIP_RECEIPT:-}"
  if [[ -z "$VM_LEASE_GENERATION" && -n "$VM_CURRENT_FAILED" && "${GCP_WAIT_BOUND:-0}" != 1 ]]; then
    [[ -z "$VM_LOCK_VALUE" ]] || return 3
    if [[ -n "$path" ]]; then
      read_ownership_receipt "$path" || return 3
      [[ "$VM_CURRENT_FAILED" == "${GCP_WAIT_LOCK%% *}/$GCP_WAIT_NONCE/"* ]] || return 3
    else
      [[ "$VM_CURRENT_FAILED" == "$(vm_lock_slug)/"* ]] || return 3
    fi
    vm_off "$VM_STATUS" || return 3
    echo "FAILED: pre-start dispatch $VM_CURRENT_FAILED; VM $NAME is confirmed off." >&2
    return 1
  fi
  vm_bucket_markers "$VM_LOCK_VALUE" || return 3
  [[ -z "$VM_LEASE_GENERATION" || -n "$VM_MARKER_GENERATION" ]] ||
    { vm_refuse "the live request's compatibility marker is missing."; return 3; }
  if [[ -n "$path" ]]; then
    read_ownership_receipt "$path" || return 3
    [[ "$VM_LEASE_RECORD" == "$(vm_lease_record receipt "$GCP_WAIT_COMMIT" "$GCP_WAIT_NONCE" "$GCP_WAIT_LOCK")" ]] &&
      read_redo_request "$GCP_WAIT_LOCK" attached "$GCP_WAIT_COMMIT" "$GCP_WAIT_NONCE" ||
      { vm_refuse "the receipt does not match the live reservation, VM lock, commit and source nonce."; return 3; }
  elif [[ "$VM_LEASE_KIND" == receipt ]]; then
    vm_refuse "VM $NAME requires its existing request receipt."
    return 3
  else
    [[ -z "$VM_LOCK_VALUE" || "${VM_LOCK_VALUE%% *}" == "$(vm_lock_slug)" ]] ||
      { vm_refuse "VM $NAME is held by ${VM_LOCK_VALUE%% *}."; return 3; }
    if [[ "$VM_LEASE_KIND" == legacy && "$VM_LEASE_NONCE" != - && "$VM_LEASE_NONCE" != "$VM_CURRENT_NONCE" ]]; then
      vm_refuse "the legacy reservation has not confirmed its intended boot nonce."
      return 3
    fi
    GCP_WAIT_LOCK="$VM_LOCK_VALUE"
  fi
  if [[ "${GCP_WAIT_BOUND:-0}" == 1 ]]; then
    [[ "$VM_LEASE_GENERATION" == "$GCP_WAIT_GENERATION" && "$VM_LOCK_VALUE" == "$GCP_WAIT_BOUND_LOCK" &&
       "$VM_CURRENT_NONCE" == "$GCP_WAIT_BOUND_NONCE" && "$VM_CURRENT_COMMIT" == "$GCP_WAIT_BOUND_COMMIT" ]] ||
      { vm_refuse "the VM request changed while waiting."; return 3; }
  else
    GCP_WAIT_BOUND=1; GCP_WAIT_GENERATION="$VM_LEASE_GENERATION"; GCP_WAIT_BOUND_LOCK="$VM_LOCK_VALUE"
    GCP_WAIT_BOUND_NONCE="$VM_CURRENT_NONCE"; GCP_WAIT_BOUND_COMMIT="$VM_CURRENT_COMMIT"
    if [[ -n "$path" ]]; then
      export ANGELO_GCP_RUN_SINCE="${GCP_WAIT_NONCE%%-*}"
      STAGES="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(metadata.items.angelo-stages)')" || return 3
    fi
  fi
}

vm_continue_or_take() {
  local sender="${1:-}"
  if [[ "${GCP_WAIT_BOUND:-0}" == 1 || -n "${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" ]]; then
    require_owned_wait
    return "$?"
  fi
  vm_lock_enter || return 3
  if [[ -n "$sender" ]]; then same_commit_still "$sender" || return 3; fi
  if [[ -n "$VM_LOCK_VALUE" || -n "$VM_CURRENT_FAILED" ]]; then bind_owned_wait; else vm_lock_take "" - - "" "$sender"; fi
}

wait_pause_authority() {
  if [[ "${GCP_KEEP_GUARD:-0}" != 1 ]]; then vm_guards_leave || return 3; fi
}

# The run's own result once it ended: DONE says "validate exit code: N" (the last failed stage's code, the bench stage's
# included; 0 when all passed), FAILED that the bootstrap itself failed.
run_result() {
  local text
  if [[ " $1 " == *" FAILED "* ]]; then
    text="$(g storage cat "gs://$BUCKET/result/FAILED" 2>/dev/null | head -n 1 | tr -d '\r' || true)"
    echo "FAILED (${text:-no reason readable})"; return
  fi
  text="$(g storage cat "gs://$BUCKET/result/DONE" 2>/dev/null | tr -d '\r' || true)"
  if [[ "$text" =~ exit\ code:\ *([0-9]+) ]]; then echo "${BASH_REMATCH[1]}"; else echo "unknown (${text:-DONE unreadable})"; fi
}

# The checks the release stage marked FAIL in result/release/release-results.json (uploaded when it ends, before any
# hold), joined by "; "; empty while there is none. Its MSI is then not this commit's build, so waiting on is pointless.
release_failures() {
  (g storage cat "gs://$BUCKET/result/release/release-results.json" 2>/dev/null || true) | python3 -I -c 'import json, sys
rows = json.loads(sys.stdin.buffer.read().decode("utf-8-sig").strip() or "[]")   # One check: an object, not a list.
print("; ".join(str(r.get("Check")) for r in (rows if isinstance(rows, list) else [rows])
                if isinstance(r, dict) and r.get("Status") == "FAIL"))' 2>/dev/null || true
}

# A run ended with stage exit code 0 is a success; anything else (FAILED, a nonzero or unreadable code, no end) is not.
run_passed() {
  [[ -n "$1" ]] || return 1
  [[ "$2" == 0 ]] && return 0
  echo "The run FAILED: stage exit code $2 (details: $0 logs)" >&2; return 1
}

# A hung run (heartbeat_stall): the heartbeat is older than HEARTBEAT_MINUTES (or absent that long after the send),
# or the output folders it reports have not changed for STALL_MINUTES. Prints why, with the machine's last log lines.
heartbeat_stall() {
  local since="$1" quiet="$2" text errors
  # A read that fails for any reason but the object's absence (a token expiry, the network) is unknown: "?".
  errors="$(mktemp)"
  if ! text="$(g storage cat "gs://$BUCKET/live/HEARTBEAT" 2>"$errors")" || [[ -z "$text" ]]; then
    if ! grep -q "matched no objects" "$errors"; then rm -f "$errors"; echo "?"; return; fi
    text=""
  fi
  text="$(printf '%s' "$text" | tr -d '\r')"
  rm -f "$errors"
  HEARTBEAT_TEXT="$text" python3 - "$since" "$HEARTBEAT_MINUTES" "$quiet" <<'PY'
import os, re, sys, time
since, beat, stall = int(sys.argv[1]), int(sys.argv[2]) * 60, int(sys.argv[3]) * 60
text = os.environ.get("HEARTBEAT_TEXT", "")
head = text.split("\n--", 1)[0]   # The fields, one per line (or on one line, as a heartbeat may write them).
found = {key: re.search(r"\b%s: (\S+)" % key, head) for key in ("at", "progress", "newest")}
fields = {key: match.group(1) for key, match in found.items() if match}
now = time.time()
try:
    at, progress = int(fields.get("at", "")), int(fields.get("progress", "0"))
except ValueError:
    at = progress = 0
if not at:
    if now - since > beat:
        print("no heartbeat %d minutes after the send" % ((now - since) // 60))
elif now - at > beat:
    print("heartbeat %d minutes old" % ((now - at) // 60))
elif stall and progress and now - max(progress, since) > stall:
    print("no output for %d minutes (newest %s)\n%s" % ((now - max(progress, since)) // 60, fields.get("newest", "?"),
                                                    text.split("\n--", 1)[-1].strip()))
PY
}

# Wait for the run to end, then confirm the VM is off: it must be powered off after every use (a stopped VM is not
# billed for compute). The VM
# stops itself when a run ends (angelo-stop-when-done) and at the latest after its maximum run time; if it is still
# running a while after the run's DONE or FAILED, or when the wait runs out, it is stopped from here and checked again.
# Exits 0 only when the run ended with stage exit code 0 and the VM is confirmed off: a failed stage never counts as
# done, nor as READY FOR SIGN-IN (told only when the stage is still waiting ANGELO_GCP_READY_SETTLE_SECONDS after
# its first SIGN-IN-READY, and taken back if the stage fails afterwards).
# A send sets the machine's maximum run time for its own run (redo); once the machine is off it goes back to the
# default (MAX_HOURS), so a later send from a sender without this step never inherits a short limit.
restore_limit() {
  local limit
  vm_lock_require "$VM_LOCK_VALUE" || return 3
  vm_off "$VM_STATUS" || return 0
  limit="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(scheduling.maxRunDuration.seconds)')" || return 3
  [[ "$limit" != "$(( MAX_HOURS * 3600 ))" ]] || return 0
  vm_mutate "restore run limit" compute instances set-scheduling "$NAME" --zone="$ZONE" \
    --max-run-duration="${MAX_HOURS}h" --instance-termination-action=STOP >/dev/null
}

wait_off() {
  local code=0
  GCP_WAIT_RESULT_FAILED=0
  [[ "${ANGELO_GCP_DRY_RUN:-0}" != 1 ]] || { echo "DRY RUN: wait-off would wait and may stop the VM."; return 0; }
  require_owned_wait || return "$?"
  wait_pause_authority || return 3
  wait_off_run || code=$?
  [[ "$code" != 3 && -z "$VM_UNCERTAIN" ]] || return 3
  require_owned_wait || return 3
  restore_limit || return 3
  if [[ "${GCP_KEEP_GUARD:-0}" != 1 ]]; then vm_lock_release_if_off || return 3; fi
  return "$code"
}

stop_owned_vm() {
  local ownership=0
  [[ -z "$VM_UNCERTAIN" ]] || return 3
  require_owned_wait || ownership=$?
  if [[ "$ownership" == 1 ]]; then return 0; fi   # The failed dispatch is settled and confirmed off.
  [[ "$ownership" == 0 ]] || return 3
  if vm_off "$VM_STATUS"; then return 0; fi
  vm_mutate "stop VM (lock [$VM_LOCK_VALUE])" compute instances stop "$NAME" --zone="$ZONE"
}

result_objects() {
  local listed url
  listed="$(vm_storage_optional ls "gs://$BUCKET/result/")" || return 3
  while IFS= read -r url; do
    [[ -n "$url" ]] || continue
    [[ "$url" == "gs://$BUCKET/result/"* ]] || return 3
    printf '%s ' "${url##*/}"
  done <<< "$listed"
}

wait_off_run() {
  local deadline=$(( $(date +%s) + ${ANGELO_GCP_WAIT_HOURS:-$((MAX_HOURS + 1))} * 3600 )) grace="${ANGELO_GCP_OFF_GRACE_MINUTES:-15}"
  local ended="" result="" vm objects told="" ready_seen="" kept_said="" nap failed stalled since="${ANGELO_GCP_RUN_SINCE:-$(date +%s)}" misses=0
  while :; do
    vm="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(status)' 2>/dev/null || echo UNKNOWN)"
    objects="$(result_objects)" || { GCP_WAIT_RESULT_FAILED=1; return 3; }
    nap="${ANGELO_GCP_POLL_SECONDS:-120}"
    if [[ -z "$ended" && ( " $objects " == *" DONE "* || " $objects " == *" FAILED "* ) ]]; then
      ended="$(date +%s)"; result="$(run_result "$objects")"
      echo "$(date '+%H:%M') run ended: $objects(stage exit code: $result)"
      if [[ "$told" == ready && "$result" != 0 ]]; then
        echo "NOT READY: the stage failed after READY FOR SIGN-IN (exit code $result) and the machine powers off; do not sign in." >&2
      fi
    fi
    if [[ -z "$ended" ]] && failed="$(release_failures)" && [[ -n "$failed" ]]; then
      # Ends the wait now (a hold would only keep the machine up); the VM is stopped from here at the next look.
      ended="$(date +%s)"; result="release-results.json FAIL"; grace=0
      echo "$(date '+%H:%M') release stage FAILED: $failed (release-results.json); not waiting for the run's end" >&2
    fi
    # A kept sign-in is only said: the stage may go on for hours (prepdry's dry run), so the stall guard stays on.
    if [[ -z "$ended" && -z "$told" && -z "$kept_said" && " $objects " == *" SIGNED-IN-KEPT "* ]]; then
      kept_said=1; echo "SIGNED IN ALREADY: the machine's earlier sign-ins are still there (checked by existence) and were kept; no sign-in needed."
    elif [[ -z "$ended" && -z "$told" && " $objects " == *" SIGN-IN-READY "* && "$vm" == RUNNING ]]; then
      # bench prep: the operator's turn to sign in, once a second look shows the stage still waiting for it.
      if [[ -z "$ready_seen" ]]; then
        ready_seen=1; nap="${ANGELO_GCP_READY_SETTLE_SECONDS:-60}"
      else
        told=ready; echo "READY FOR SIGN-IN: sign in to Claude Code and Codex on the machine over remote desktop (the stage waits for it)."
      fi
    fi
    case "$vm" in
      TERMINATED|STOPPED)
        [[ -n "$ended" ]] || echo "The VM stopped before the run ended (its maximum run time?): '$0 release-build' again continues the incremental build."
        echo "VM $NAME: $vm (confirmed powered off)"
        if run_passed "$ended" "$result"; then return 0; fi
        return 1 ;;
    esac
    stalled=""
    if [[ -z "$ended" && -z "$told" && "$vm" == RUNNING ]]; then
      stalled="$(heartbeat_stall "$since" "$([[ "$STAGES" == bench ]] && echo "$STALL_MINUTES" || echo 0)")"
      # One reading is not enough (a single failed read of the heartbeat): STALL_CONFIRM in a row stop the run.
      if [[ "$stalled" == "?" ]]; then stalled=""; echo "$(date '+%H:%M') heartbeat unreadable this poll" >&2
      elif [[ -n "$stalled" ]]; then misses=$(( ${misses:-0} + 1 )); else misses=0; fi
      [[ -z "$stalled" ]] || echo "$(date '+%H:%M') STALLED ($misses of $STALL_CONFIRM): $stalled" >&2
      (( ${misses:-0} >= STALL_CONFIRM )) || stalled=""
    fi
    if [[ -n "$ended" && $(( $(date +%s) - ended )) -gt $(( grace * 60 )) ]] || [[ $(date +%s) -gt $deadline ]] \
        || [[ -n "$stalled" ]]; then
      echo "$(date '+%H:%M') VM $NAME still $vm; stopping it"
      stop_owned_vm || return 3
      vm="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(status)' 2>/dev/null || echo UNKNOWN)"
      if [[ "$vm" == TERMINATED || "$vm" == STOPPED ]]; then
        echo "VM $NAME: $vm (confirmed powered off)"
        if run_passed "$ended" "$result"; then return 0; fi
        return 1
      fi
      echo "VM $NAME is $vm and could not be confirmed off: stop it in the console now." >&2; return 1
    fi
    echo "$(date '+%H:%M') VM $vm; results: ${objects:-none yet}"
    sleep "$nap"
  done
}

# Return the exact ready request under the operation guard, before either delivery effect.
require_preboot_ready() {
  local objects named
  objects="$(result_objects)" || return 3
  [[ "$VM_STATUS" == RUNNING && " $objects " == *" PREBOOT-READY "* && " $objects " != *" DONE "* && " $objects " != *" FAILED "* ]] ||
    { vm_refuse "$NAME is $VM_STATUS and not waiting in pre-boot (result: ${objects:-none})."; return 3; }
  [[ "$VM_INSTANCE_ID" =~ ^[1-9][0-9]*$ && "$VM_LEASE_GENERATION" =~ ^[1-9][0-9]*$ &&
     "$VM_CURRENT_NONCE" =~ ^[0-9]+-[0-9]+-[0-9a-f]{32}$ && "$VM_LEASE_NONCE" == "$VM_CURRENT_NONCE" &&
     "$VM_CURRENT_COMMIT" =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || return 3
  vm_object_read "gs://$BUCKET/result/PREBOOT-READY" &&
    [[ "$VM_OBJECT_RECORD" == "ready-v1|$VM_CURRENT_NONCE|$VM_CURRENT_COMMIT" ]] ||
    { vm_refuse "$NAME's readiness does not match its boot nonce and full commit."; return 3; }
  named="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(metadata.items.angelo-bench-candidate-msi)')" || return 3
  [[ -z "$named" ]] || { vm_refuse "$NAME already took its candidate ($named)."; return 3; }
  GCP_PREBOOT_ID="$PROJECT|$ZONE|$NAME|$BUCKET|$VM_INSTANCE_ID|$VM_LEASE_GENERATION|$VM_CURRENT_NONCE|$VM_CURRENT_COMMIT|$VM_LOCK_VALUE"
}

wait_preboot() {
  [[ "${ANGELO_GCP_DRY_RUN:-0}" != 1 ]] || { echo "DRY RUN: wait-preboot would wait for PREBOOT-READY."; return 0; }
  require_owned_wait || return "$?"
  wait_pause_authority || return 3
  local deadline=$(( $(date +%s) + ${ANGELO_GCP_PREBOOT_READY_MINUTES:-30} * 60 )) vm objects code
  while :; do
    vm="$(vm_status)"
    objects="$(result_objects)" || return 3
    if [[ " $objects " == *" DONE "* || " $objects " == *" FAILED "* ]] || vm_off "$vm"; then
      echo "PRE-BOOT FAILED: the stage ended before it was ready ($objects); see $0 logs" >&2
      code=0; wait_off || code=$?
      [[ "$code" != 3 ]] || return 3
      return 1
    fi
    if [[ " $objects " == *" PREBOOT-READY "* ]]; then
      require_owned_wait && require_preboot_ready || return 3
      echo "PREBOOT READY: $NAME boot $VM_CURRENT_NONCE, commit $VM_CURRENT_COMMIT"
      echo "PREBOOT REQUEST: $GCP_PREBOOT_ID"
      return 0
    fi
    if (( $(date +%s) > deadline )); then
      echo "PRE-BOOT FAILED: not ready within ${ANGELO_GCP_PREBOOT_READY_MINUTES:-30} minutes; stopping it" >&2
      stop_owned_vm >/dev/null || return 3
      code=0; wait_off || code=$?
      [[ "$code" != 3 ]] || return 3
      return 1
    fi
    sleep "${ANGELO_GCP_POLL_SECONDS:-30}"
  done
}

# A receipt caller already brings its intended request. Legacy callers bring the identity from their earlier wait.
bench_deliver() {
  local msi="${3:-}" request="${4:-}" sha meta code=0
  [[ -f "$msi" && "$#" -le 4 ]] || { echo "usage: $0 bench deliver MSI [PREBOOT-REQUEST]" >&2; return 2; }
  [[ "$msi" == /* ]] || msi="$PWD/$msi"
  sha="$(shasum -a 256 "$msi" | awk '{print $1}')" || return 3
  meta="gs://$BUCKET/bench/candidate/$sha.msi"
  if [[ "${ANGELO_GCP_DRY_RUN:-0}" == 1 ]]; then
    echo "DRY RUN: would upload $msi to $meta, name it in $NAME's metadata, then wait-off."
    return 0
  fi
  [[ -n "$request" || -n "${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" ]] ||
    { vm_refuse "bench deliver needs the PREBOOT REQUEST from the earlier ready wait."; return 3; }
  require_owned_wait && require_preboot_ready || return 3
  [[ -z "$request" || "$request" == "$GCP_PREBOOT_ID" ]] ||
    { vm_refuse "the intended pre-boot request no longer owns $NAME."; return 3; }
  request="$GCP_PREBOOT_ID"
  upload_candidate "$msi" "$sha" "$meta" || return 3
  require_owned_wait && require_preboot_ready && [[ "$request" == "$GCP_PREBOOT_ID" ]] || return 3
  vm_mutate "name bench candidate $sha" compute instances add-metadata "$NAME" --zone="$ZONE" \
    --metadata="angelo-bench-candidate-msi=$meta,angelo-bench-candidate-sha256=$sha" >/dev/null || return 3
  echo "delivered $(basename "$msi") (${sha:0:12}) to $NAME"
  STAGES=bench
  wait_off || code=$?
  echo "Results: gcloud storage ls gs://$BUCKET/bench/  (logs: $0 logs)"
  return "$code"
}
