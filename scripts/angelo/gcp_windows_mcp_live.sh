#!/bin/zsh -f
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# External AI apps driving Angelo over MCP on a signed-in Windows bench machine (LIVE, billed; windows_mcp_live.ps1).
#
#   VM=<signed-in bench machine> MSI=/path/Angelo-<v>-windows-x64.msi BASE=<commit the MSI was built from> \
#     ONLY="claude_agent claude_steer" scripts/angelo/gcp_windows_mcp_live.sh
#
# Sends this checkout's HEAD (committed, clean), holds the machine with a desktop session (stages 'gui'), queues
# windows_mcp_live.ps1 there with the MSI and the overlay (the files under scripts/ that differ between BASE and HEAD),
# waits for it, fetches that run's results folder (no installers; never under ANGELO_MIN_FREE_GB, default 30, free
# here) into ./windows-mcp-live, then releases the hold and confirms the machine
# is TERMINATED. An unresolved cloud operation retains both guards for recovery. It never signs in: refuses unless the machine is TERMINATED to start with, never
# writes into a bucket another machine reads (a clone is given its own for the run), and never deletes, re-images or
# clones it. Needs ANGELO_GCP_PROJECT and ANGELO_GCP_ZONE; for app runs also
# ANGELO_TEST_CLAUDE_ACCOUNT / ANGELO_TEST_CODEX_ACCOUNT (source the release kit's tools/eval_accounts.sh). SUITES alone
# (ONLY="") runs native suites on the installed app with no account and no model.
# Set ANGELO_MCP_GUEST_SCRIPT to the exact guest filename (default: windows_mcp_live.ps1).
# For windows_mcp_hidden.ps1, leave SUITES unset. Migrate legacy PS1 selections to
# ANGELO_MCP_GUEST_SCRIPT, especially when calling Bash directly, since Bash can discard PS1 on startup.

# Check the two legacy tokens before handing off to Bash. A nonempty dedicated selector takes precedence.
if [ -z "${ANGELO_MCP_GUEST_SCRIPT:-}" ] &&
   { [ "${PS1:-}" = windows_mcp_live.ps1 ] || [ "${PS1:-}" = windows_mcp_hidden.ps1 ]; }; then
  printf 'Legacy PS1 guest selector: set ANGELO_MCP_GUEST_SCRIPT=%s instead.\n' "$PS1" >&2
  exit 2
fi
if [ -z "${BASH_VERSION:-}" ]; then exec bash "$0" "$@"; fi
set -euo pipefail
GUEST_SCRIPT=${ANGELO_MCP_GUEST_SCRIPT:-windows_mcp_live.ps1}
# The test builtin compares literal strings even when Bash startup enabled nocasematch.
if [ "$GUEST_SCRIPT" != windows_mcp_live.ps1 ] && [ "$GUEST_SCRIPT" != windows_mcp_hidden.ps1 ]; then
  printf 'Unknown live MCP script: %s\n' "$GUEST_SCRIPT" >&2
  exit 2
fi
VM=${VM:?set VM to a signed-in bench machine}; MSI=${MSI:?set MSI}; BASE=${BASE:?set BASE}
ONLY=${ONLY-claude_agent claude_steer}   # Empty: no app run (an unbilled suites-only hold).
SUITES=${SUITES:-}
LOOKS=${LOOKS:-}
suite_names=()
IFS=$' \t' read -r -a suite_names <<< "$SUITES"
[[ "$SUITES" != *$'\n'* && "$SUITES" != *$'\r'* ]] || { echo "SUITES must be on one line." >&2; exit 2; }
seen_suites=" "
for suite in "${suite_names[@]:+"${suite_names[@]}"}"; do
  [[ "$suite" =~ ^[A-Za-z0-9_][A-Za-z0-9_.@-]*$ ]] ||
    { echo "SUITES takes exact suite names from run_native_suites.py --list." >&2; exit 2; }
  [[ "$seen_suites" != *" $suite "* ]] || { echo "SUITES contains a duplicate name: $suite" >&2; exit 2; }
  seen_suites+="$suite "
done
SUITES="${seen_suites# }"; SUITES="${SUITES% }"
if [ "$GUEST_SCRIPT" = windows_mcp_hidden.ps1 ] && [ -n "$SUITES" ]; then
  echo "The hidden MCP proof does not run native suites; use windows_mcp_live.ps1 for SUITES." >&2
  exit 2
fi
[[ -z "${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" ]] || { echo "The live MCP wrapper manages its own request." >&2; exit 2; }
SLUG=${ANGELO_LOCK_SLUG:-mcp-live}
[[ "$SLUG" =~ ^[a-z0-9][a-z0-9-]{1,40}$ ]] || { echo "ANGELO_LOCK_SLUG must be a short lowercase slug." >&2; exit 2; }
export ANGELO_VM_LOCK_SLUG="$SLUG" ANGELO_GCP_NAME="$VM"
LIVE_OUT=${OUT:-$PWD/windows-mcp-live}
[[ "$LIVE_OUT" == /* ]] || LIVE_OUT="$PWD/$LIVE_OUT"
[[ "$MSI" == /* ]] || MSI="$PWD/$MSI"
source "$(dirname "${BASH_SOURCE[0]}")/gcp_windows_validate.sh"
OUT="$LIVE_OUT"; mkdir -p "$OUT"; L="$OUT/run.log"
BK="gs://$BUCKET"
GCP_KEEP_GUARD=1  # wait-off keeps the reservation through metadata restoration.
say() { echo "$(date '+%F %T') $*" | tee -a "$L"; }
die() { say "STOP: $*"; exit 1; }
authority_failure() { say "REFUSED: $*"; exit 3; }
MIN_FREE_GB=${ANGELO_MIN_FREE_GB:-30}

floor() {
  local free
  free=$(df -k "$OUT" | awk 'NR==2 {print int($4/1048576)}')
  (( free >= MIN_FREE_GB )) || die "only ${free} GB free here, under the ${MIN_FREE_GB} GB floor: free space first ($1)"
}

# Keep these binary reads separate from vm_object_read's newline-terminated lease records.
mcp_object_snapshot() {
  local observed shape=$'^[1-9][0-9]*\t(0|[1-9][0-9]*)$'
  observed="$(g storage objects describe "$1" --format='value(generation,size)')" || return 1
  [[ "$observed" =~ $shape ]] && printf '%s\n' "$observed"
}

mcp_object_fetch() {
  local url="$1" observed="$2" file="$3" ref bytes
  ref="$url#${observed%%$'\t'*}"
  g storage cat "$ref" > "$file" || return 1
  bytes="$(LC_ALL=C wc -c < "$file")" || return 1
  [[ "${bytes//[[:space:]]/}" == "${observed#*$'\t'}" && "$(mcp_object_snapshot "$url")" == "$observed" ]] || return 1
  printf '%s\n' "$ref" >> "$OUT/evidence.generations"
}

mcp_log_claim() {
  # Strip a line-ending CR without changing the raw log or accepting multiple claims.
  LC_ALL=C awk -v prefix="$1: " '
    index($0, prefix) == 1 { sub(/\r$/, ""); value = substr($0, length(prefix) + 1); count++ }
    END { if (count == 1) print value; else if (count > 1) exit 1 }
  ' "$OUT/command.log"
}

restore_metadata() {
  local now plan sets removes
  now=$(g compute instances describe "$VM" --zone="$ZONE" --format=json) || return 3
  plan=$(printf '%s\n' "$now" | python3 -I "$ROOT/scripts/angelo/gcp_metadata_restore.py" "$VM_JOURNAL/metadata-before.json" \
    "$VM_JOURNAL/metadata-values" --leave angelo-bucket,angelo-lock,angelo-lock-generation) || return 3
  sets=${plan%%$'\n'*}; sets=${sets#set}; sets=${sets# }
  removes=${plan#*$'\n'}; removes=${removes#remove}; removes=${removes# }
  if [[ -n "$sets" ]]; then
    vm_mutate "restore original metadata values" compute instances add-metadata "$VM" --zone="$ZONE" --metadata-from-file="$sets" >/dev/null || return 3
  fi
  if [[ -n "$removes" ]]; then
    vm_mutate "remove extra metadata values" compute instances remove-metadata "$VM" --zone="$ZONE" --keys="$removes" >/dev/null || return 3
  fi
  now=$(g compute instances describe "$VM" --zone="$ZONE" --format=json) || return 3
  [[ "$(printf '%s\n' "$now" | python3 -I "$ROOT/scripts/angelo/gcp_metadata_restore.py" "$VM_JOURNAL/metadata-before.json" \
    "$VM_JOURNAL/metadata-check" --leave angelo-bucket,angelo-lock,angelo-lock-generation)" == $'set\nremove' ]]
}

live_claimed=0; live_pointed=0
live_cleanup() {
  local code=0 readers ran_cleanup=$((live_claimed || live_pointed))
  [[ -z "$VM_UNCERTAIN" ]] || return 3
  if (( live_claimed )); then
    if [[ "$GCP_WAIT_BOUND" == 1 ]]; then require_owned_wait || return 3
    else vm_lock_require "$VM_LOCK_VALUE" || return 3; fi
    if ! vm_off "$VM_STATUS"; then
      release release gui || return 3
      release release || return 3
      ANGELO_GCP_POLL_SECONDS=30 ANGELO_GCP_OFF_GRACE_MINUTES=5 ANGELO_GCP_WAIT_HOURS=1 wait_off > "$OUT/waitoff.out" 2>&1 || code=$?
      if [[ "$code" == 3 ]]; then
        [[ "$GCP_WAIT_RESULT_FAILED" == 1 && -z "$VM_UNCERTAIN" ]] || return 3
        say "Result polling failed for $VM. Rechecking ownership before stopping it."
        stop_owned_vm >> "$OUT/waitoff.out" 2>&1 || return 3
      fi
    fi
    vm_lock_require "$VM_LOCK_VALUE" && vm_off "$VM_STATUS" || return 3
    restore_limit && restore_metadata && vm_lock_clear "$VM_LOCK_VALUE" || return 3
    live_claimed=0
  fi
  if (( live_pointed )); then
    vm_guard_enter "$OLD_BUCKET" && vm_guard_require &&
      vm_snapshot && vm_off "$VM_STATUS" && [[ "$VM_CURRENT_BUCKET" == "$BUCKET" && -z "$VM_CURRENT_LOCK" && -z "$VM_CURRENT_GENERATION" ]] || return 3
    readers="$(BUCKET="$OLD_BUCKET" vm_bucket_sharers)" || return 3
    if [[ -n "$readers" ]]; then
      say "$VM keeps reading $BK because its old bucket has other readers."
    elif [[ -n "$META_BUCKET" ]]; then
      vm_mutate "restore original VM bucket" compute instances add-metadata "$VM" --zone="$ZONE" --metadata="angelo-bucket=$META_BUCKET" >/dev/null || return 3
    else
      vm_mutate "restore default VM bucket" compute instances remove-metadata "$VM" --zone="$ZONE" --keys=angelo-bucket >/dev/null || return 3
    fi
    if [[ -z "$readers" ]]; then
      vm_snapshot && vm_off "$VM_STATUS" && [[ "$VM_CURRENT_BUCKET" == "$OLD_BUCKET" ]] || return 3
    fi
    live_pointed=0
  fi
  if (( ran_cleanup )); then say "Cleanup verified: $VM is powered off and request metadata restored."; fi
}

vm_exit_hook() {
  if ! live_cleanup; then
    if [[ -z "$VM_UNCERTAIN" ]]; then
      vm_pending "reconcile live MCP cleanup for $PROJECT/$ZONE/$NAME (snapshot $VM_JOURNAL/metadata-before.json)" || VM_UNCERTAIN="live MCP cleanup"
    fi
    return 3
  fi
}

cd "$ROOT"
live_commit="$(sender_commit)" || exit 3
base_commit="$(git rev-parse --verify "$BASE^{commit}")" || die "could not resolve the installed MSI's base commit"
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || die "commit first: the machine gets HEAD"
vm_snapshot && vm_off "$VM_STATUS" && [[ -z "$VM_CURRENT_LOCK" ]] || authority_failure "$VM is unavailable, running or already held"
OLD_BUCKET="$VM_CURRENT_BUCKET"
ensure_windows_bucket || die "prepare $BK"
[[ "$(g storage buckets describe "$BK" --format='value(uniform_bucket_level_access,public_access_prevention)')" == \
  $'True\tenforced' ]] || die "$BK needs uniform access and enforced public access prevention"
vm_guard_enter "$OLD_BUCKET" && vm_guard_enter "$BUCKET" || authority_failure "could not reserve the old and target buckets"
same_commit_still "$live_commit" || exit 3
vm_snapshot && vm_off "$VM_STATUS" && [[ "$VM_CURRENT_BUCKET" == "$OLD_BUCKET" && -z "$VM_CURRENT_LOCK" && -z "$VM_CURRENT_GENERATION" ]] ||
  authority_failure "$VM changed while reserving the buckets"
vm_bucket_busy && [[ -z "$VM_BUCKET_SHARERS" ]] && vm_bucket_markers "" prune || authority_failure "$BK has readers, legacy markers or an unreadable listing"
vm_object_optional "$(vm_lease_url)" && [[ -z "$VM_OBJECT_GENERATION" ]] || authority_failure "$BK has an existing or unreadable request"
if [[ "$OLD_BUCKET" != "$BUCKET" ]]; then
  BUCKET="$OLD_BUCKET" vm_object_optional "gs://$OLD_BUCKET/angelo-windows-lease" &&
    [[ -z "$VM_OBJECT_GENERATION" ]] && BUCKET="$OLD_BUCKET" vm_bucket_markers "" ||
    authority_failure "the old bucket has an active or unreadable request or legacy marker"
fi
META_BUCKET="$(g compute instances describe "$VM" --zone="$ZONE" --format='value(metadata.items.angelo-bucket)')" || die "read the original bucket"
g compute instances describe "$VM" --zone="$ZONE" --format=json > "$VM_JOURNAL/metadata-before.json" || die "save the original metadata"
vm_journal "MCP original metadata snapshot: $VM_JOURNAL/metadata-before.json" || die "record the recovery snapshot"
if [[ "$OLD_BUCKET" != "$BUCKET" ]]; then
  account=$(g compute instances describe "$VM" --zone="$ZONE" --format='value(serviceAccounts[0].email)') || die "read the VM service account"
  [[ -n "$account" ]] || die "$VM has no service account to read $BK"
  vm_mutate "grant VM access to target bucket" storage buckets add-iam-policy-binding "$BK" --member="serviceAccount:$account" \
    --role=roles/storage.objectAdmin >/dev/null || die "let the VM read $BK"
  vm_mutate "point VM from $OLD_BUCKET to $BUCKET" compute instances add-metadata "$VM" --zone="$ZONE" --metadata="angelo-bucket=$BUCKET" >/dev/null ||
    die "point $VM at $BK"
  live_pointed=1
  say "$VM reads $BK for this run"
fi
vm_lock_take "" - - cold "$live_commit" || exit 3
live_claimed=1
# The wrapper restores metadata before release, including on a safe pre-start failure.
VM_NEW_REQUEST=0
SHA=$(shasum -a 256 "$MSI" | cut -c1-64)
overlay_inputs="$VM_JOURNAL/source"
mkdir -p "$overlay_inputs/scripts/angelo" "$overlay_inputs/source/creator"
for file in scripts/angelo/install_rule.py source/creator/CMakeLists.txt; do
  git cat-file blob "$live_commit:$file" > "$overlay_inputs/$file"
done
# The overlay mirrors the commit, limited to what the app installs (install_rule.py reads CMake's install rule:
# release tooling under scripts/angelo never enters the app under test): files it added or changed are copied, files
# it deleted are removed from the install.
CHANGED=$(git diff --name-only --no-renames --diff-filter=d "$base_commit" "$live_commit" -- scripts)
SHIPS=$(printf '%s\n' "$CHANGED" | python3 -I "$overlay_inputs/scripts/angelo/install_rule.py" ships) || die "install_rule.py failed"
OVERLAY=$(printf '%s\n' "$SHIPS" | sed 's#^scripts/##' | tr '/' '\\' | paste -sd ';' -)
REMOVED=$(git diff --name-only --no-renames --diff-filter=D "$base_commit" "$live_commit" -- scripts | python3 -I "$overlay_inputs/scripts/angelo/install_rule.py" ships |
  sed 's#^scripts/##' | tr '/' '\\' | paste -sd ';' -)
say "not installed, not overlaid: $(( $(printf '%s\n' "$CHANGED" | grep -c . || true) - $(printf '%s\n' "$SHIPS" | grep -c . || true) )) files"
# Catalogues the commit changed are compiled into the install (i18n/mo.py): the MSI's predate its strings.
CATALOGS=$(git diff --quiet "$base_commit" "$live_commit" -- locale/angelo/po && echo 0 || echo 1)
rm -rf "$overlay_inputs"
say "START $VM: HEAD ${live_commit:0:11}, MSI $(basename "$MSI") ${SHA:0:12}, overlay $(printf '%s' "$OVERLAY" | tr ';' '\n' | grep -c . || true) files"
URL=$BK/mcpwin-msi/$SHA/$(basename "$MSI")
upload_candidate "$MSI" "$SHA" "$URL" >> "$L" 2>&1 || { say "Candidate verification failed (see $L)."; exit 3; }
token="$(vm_new_id)" || die "could not allocate the command result scope"
rendered="$VM_JOURNAL/mcp-$token.ps1"
git cat-file blob "$live_commit:scripts/angelo/$GUEST_SCRIPT" | \
  sed -e "s#@@RESULT_SCOPE@@#$token#g" -e "s#@@MSI_URL@@#$URL#g" -e "s#@@MSI_SHA@@#$SHA#g" -e "s#@@OVERLAY@@#${OVERLAY//\\/\\\\}#g" \
  -e "s#@@REMOVED@@#${REMOVED//\\/\\\\}#g" -e "s#@@CATALOGS@@#$CATALOGS#g" -e "s#@@ONLY@@#$ONLY#g" \
  -e "s#@@SOURCE_COMMIT@@#$live_commit#g" -e "s#@@SUITES@@#$SUITES#g" -e "s#@@LOOKS@@#${LOOKS:-}#g" > "$rendered"
grep -q '@@' "$rendered" && die "a placeholder is left"
cp "$rendered" "$OUT/windows_mcp_live.ps1"
# A bench's leftover metadata must never turn this hold into a billed bench run (gate VMs keep it).
keys=$(g compute instances describe "$VM" --zone="$ZONE" --format=json | python3 -c "import json,sys; print(','.join(i['key'] for i in json.load(sys.stdin)['metadata'].get('items',[]) if i['key'].startswith('angelo-bench-') and i['key'] not in ('angelo-bench-claude-account','angelo-bench-codex-account')))")
if [[ -n "$keys" ]]; then
  vm_mutate "remove stale bench metadata" compute instances remove-metadata "$VM" --zone="$ZONE" --keys="$keys" >/dev/null
fi
for kind in claude codex; do
  case "$kind" in
    claude) value=${ANGELO_TEST_CLAUDE_ACCOUNT:-} ;;
    codex) value=${ANGELO_TEST_CODEX_ACCOUNT:-} ;;
  esac
  [[ -z "$value" ]] && continue
  [[ "$value" != *,* ]] || die "benchmark account selector holds a comma"
  vm_mutate "set bench account selector" compute instances add-metadata "$VM" --zone="$ZONE" \
    --metadata="angelo-bench-$kind-account=$value" >/dev/null
done
vm_remove_optional "$BK/cmd-release"
vm_remove_optional "$BK/cmd-gui-release"
floor "start"
STAGES=gui; HOLD=60; STOP_WHEN_DONE=1
redo redo "" "" "" "" "$live_commit" > "$OUT/redo.out"
# A pipeline would run send in a subshell and lose its recovery state on failure.
send send "$rendered" gui > "$OUT/send.out"
id=$(sed -n 's#^queued cmd-gui/\([^;]*\);.*#\1#p' "$OUT/send.out")
[[ "$id" =~ ^[0-9]{8}-[0-9]{6}-mcp-$token$ ]] || die "the exact command was not queued"
release release > /dev/null
say "queued as $id; waiting (up to 120 min)"
end=$(( $(date +%s) + 7200 ))
log="$BK/cmd-out/cmd-cmd-gui-$id.log"
: > "$OUT/command.exit"; : > "$OUT/command.log"; : > "$OUT/evidence.generations"
while :; do
  listed="$(vm_storage_optional ls "$log.exit")" || die "could not list the queue command exit"
  [[ "$listed" != "$log.exit" ]] || break
  [[ -z "$listed" ]] || die "queue exit listing did not name the exact object"
  (( $(date +%s) > end )) && die "did not finish in 120 min"
  power="$(vm_status)" || authority_failure "could not read $VM power while waiting for the queue exit"
  if vm_off "$power"; then die "$VM powered off before it finished"; fi
  sleep 30
done
require_owned_wait || authority_failure "lost the exact request before collection"
exit_snapshot="$(mcp_object_snapshot "$log.exit")" || die "queue command exit has no readable generation and size"
log_snapshot="$(mcp_object_snapshot "$log")" || log_snapshot=""
mcp_object_fetch "$log.exit" "$exit_snapshot" "$OUT/command.exit" || die "queue command exit changed or could not be read in full"
[[ -n "$log_snapshot" ]] || die "queue command log has no readable generation and size"
mcp_object_fetch "$log" "$log_snapshot" "$OUT/command.log" || die "queue command log changed or could not be read in full"
tr -d '\r' < "$OUT/command.log" | grep -aE "^(PASS|FAIL) " | cut -c1-600 | tee -a "$L" || true
if grep -aq '^NOT RUN' "$OUT/command.log"; then die "queue command did not pass (see command.log)"; fi
queue_failed=0
if ! python3 -I -c 'from pathlib import Path; import re, sys
sys.exit(not re.fullmatch(rb"0(?:\r?\n)?", Path(sys.argv[1]).read_bytes()))' "$OUT/command.exit"; then
  queue_failed=1
  say "STOP: queue command failed (see command.exit and command.log)"
fi
# The command reports the digest after publishing its fresh, exact result scope.
run="$BK/mcpwin/$token/"
reported="$(mcp_log_claim results)" && digest="$(mcp_log_claim results-sha256)" || die "queue command has ambiguous result claims"
[[ "$reported" == "$run" && "$digest" =~ ^[0-9a-f]{64}$ ]] || die "queue command did not attest to its result scope and digest"
floor "results"
results="$OUT/mcpwin/$token"
mkdir -p "$OUT/mcpwin" && mkdir "$results" || die "create a fresh result folder"
steps_url="${run}steps.log"
steps_snapshot="$(mcp_object_snapshot "$steps_url")" || die "steps.log has no readable generation and size"
if [ "$GUEST_SCRIPT" = windows_mcp_live.ps1 ]; then
  steps_ref="$(mcp_log_claim results-steps)" || die "queue command has ambiguous steps.log generations"
  [[ "$steps_ref" == "$steps_url#${steps_snapshot%%$'\t'*}" ]] || die "steps.log generation differs from the guest upload"
fi
summary_url=""
if [[ -n "$SUITES" ]]; then
  summary_ref="$(mcp_log_claim results-summary)" || die "queue command has ambiguous runner summary generations"
  if [[ -n "$summary_ref" || "$queue_failed" == 0 ]]; then
    summary_pattern='^(suites/angelo-native-suites-[A-Za-z0-9_-]+/summary\.json)#[1-9][0-9]*$'
    [[ "$summary_ref" == "$run"* && "${summary_ref#"$run"}" =~ $summary_pattern ]] ||
      die "queue command did not name one generation of the exact primary runner summary"
    summary_path="${BASH_REMATCH[1]}"
    summary_url="$run$summary_path"
    summary_snapshot="$(mcp_object_snapshot "$summary_url")" || die "runner summary has no readable generation and size"
    [[ "$summary_ref" == "$summary_url#${summary_snapshot%%$'\t'*}" ]] || die "runner summary generation differs from the guest upload"
  fi
fi

# Only the qualified reads can supply evidence. The live prefix contributes diagnostics.
inputs='(?i).*\.(msi|exe|msix|zip|whl)$|^steps\.log$|^suites/angelo-native-suites-[^/]+/summary\.json$'
g storage rsync --recursive --exclude="$inputs" "${run%/}" "$results" > /dev/null 2>&1 || die "fetch the command results"
mcp_object_fetch "$steps_url" "$steps_snapshot" "$results/steps.log" || die "steps.log changed or could not be read in full"
if [[ -n "$summary_url" ]]; then
  mkdir -p "$results/${summary_path%/*}" || die "create the runner summary folder"
  mcp_object_fetch "$summary_url" "$summary_snapshot" "$results/$summary_path" || die "runner summary changed or could not be read in full"
fi
require_owned_wait || authority_failure "lost the exact request during collection"
[[ "$(mcp_object_snapshot "$log.exit")" == "$exit_snapshot" && "$(mcp_object_snapshot "$log")" == "$log_snapshot" &&
   "$(mcp_object_snapshot "$steps_url")" == "$steps_snapshot" ]] || die "queue or step evidence changed during collection"
if [[ -n "$summary_url" ]]; then
  [[ "$(mcp_object_snapshot "$summary_url")" == "$summary_snapshot" ]] || die "runner summary changed during collection"
fi
(( ! queue_failed )) || exit 1
actual="$(shasum -a 256 "$results/steps.log" | awk '{print $1}')" || die "command results are missing steps.log"
[[ "$actual" == "$digest" ]] || die "command result digest differs from the queue log"
if grep -aq '^FAIL ' "$OUT/command.log"; then die "queue command reported a failed step (see command.log)"; fi
required=(install)
if [ "$GUEST_SCRIPT" = windows_mcp_hidden.ps1 ]; then
  required+=(installed_is_the_commit startup startup_breakdown)
  if [[ "$ONLY" == unbilled ]]; then required+=(hidden_proof_unbilled); else required+=(hidden_proof); fi
else
  required+=(source overlay round_trip)
  if [[ -n "$SUITES" ]]; then required+=(native_suites); fi
  if [[ -n "${ONLY//[[:space:]]/}" ]]; then required+=(apps_found clients); fi
fi
if [[ "$CATALOGS" == 1 ]]; then required+=(catalogs); fi
if grep -aq '^FAIL ' "$results/steps.log"; then die "the result record contains a failed step"; fi
for step in "${required[@]}"; do
  grep -aq "^PASS $step:" "$results/steps.log" || die "command results lack a passing $step step"
done
if [[ -n "$SUITES" ]]; then
  python3 -I - "$results" "$results/$summary_path" "$live_commit" "${suite_names[@]}" <<'PYSUITES' || die "native suite evidence did not pass"
import hashlib
import json
import ntpath
from pathlib import Path
import re
import sys

results = Path(sys.argv[1])
summary_file = Path(sys.argv[2])
expected_source, *requested = sys.argv[3:]


def require(ok, message):
    if not ok:
        sys.exit(f"Native suites: {message}")


def unique(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "duplicate JSON keys")
    return fields


try:
    prefix = b"PASS native_suites: "
    records = [line[len(prefix):] for line in (results / "steps.log").read_bytes().splitlines()
               if line.startswith(prefix)]
    require(len(records) == 1, "expected one sealed runner attestation")
    record = json.loads(records[0], object_pairs_hook=unique)
    require(type(record["exit"]) is int and record["exit"] == 0, "runner exit did not pass")
    require(record["source_revision"] == expected_source, "fresh guest source proof differs from the pin")
    raw = summary_file.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == record["summary_sha256"], "collected summary digest differs")
    summary = json.loads(raw, object_pairs_hook=unique)
    require(summary["source_revision"] == expected_source, "runner source revision differs from the pin")
    require(summary["includes"] == requested, "runner selected different inputs")

    rows = summary["suites"]
    names = [row["name"] for row in rows]
    skipped = [f'{row["name"]}: {row["reason"]}' for row in summary["skipped"] if row["name"] in requested]
    require(not skipped, "requested suites skipped: " + ", ".join(skipped))
    require(sorted(names) == sorted(requested), "results differ from the exact requested suite names")
    require(summary["success"] is True and summary["interrupted"] is False and
            all(row["status"] == "passed" for row in rows), "every requested suite must pass")

    binary, installed = summary["binary"], record["binary"]
    require(ntpath.isabs(installed["path"]) and
            ntpath.normcase(binary["path"]) == ntpath.normcase(installed["path"]) and
            re.fullmatch(r"[0-9a-f]{64}", installed["sha256"]) and binary["sha256"] == installed["sha256"] and
            type(installed["bytes"]) is int and installed["bytes"] > 0 and
            type(binary["bytes"]) is int and binary["bytes"] == installed["bytes"],
            "runner executable path, SHA-256 or size differs from the verified install")
    print(f"Native suites passed: {', '.join(requested)} (summary SHA-256 {record['summary_sha256']})")
except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
    sys.exit(f"Native suites: unreadable evidence ({error})")
PYSUITES
fi
live_cleanup || { say "Cleanup needs reconciliation (see $OUT)."; exit 3; }
say "DONE: every step passed; results in $results"
