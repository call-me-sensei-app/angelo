# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# ANGELO_GCP_SIGNING_DRAIN_INTERFACE=1
# Release plan, exact marker authorization, and the originating guest's drain proof.

hold_release_listing() {
  local uri="$1" error="$VM_JOURNAL/signing-release-list-error" output="$VM_JOURNAL/signing-release-list" rc=0
  shift
  HOLD_RELEASE_LIST=""
  g storage ls "$@" "$uri" >"$output" 2>"$error" || rc=$?
  if (( rc == 1 )) && [[ ! -s "$output" ]] &&
    printf '%s\n' 'ERROR: (gcloud.storage.ls) One or more URLs matched no objects.' | cmp -s - "$error"; then
    return 0
  fi
  (( rc == 0 )) && [[ -s "$output" && ! -s "$error" ]] &&
    HOLD_RELEASE_LIST="$(cat "$output")" && [[ -n "$HOLD_RELEASE_LIST" ]] &&
    printf '%s\n' "$HOLD_RELEASE_LIST" | cmp -s - "$output" ||
    vm_refuse "could not establish the signing release listing at $uri."
}

hold_release_capable() {
  local queue="$HOLD_DIR/signing-queue-sha" sha
  hold_local private "$queue" && sha="$(cat "$queue")" && [[ "$sha" =~ ^[0-9a-f]{64}$ ]] &&
    hold_record_matches signing-drain-v1 "drain-v1|$GCP_WAIT_COMMIT|$GCP_WAIT_NONCE|$sha"
}

hold_release_read_plan() {
  local path="$HOLD_DIR/signing-release" prefix token
  hold_local private "$path" && HOLD_RELEASE_RECORD="$(cat "$path")" &&
    hold_record_matches signing-release "$HOLD_RELEASE_RECORD" || return 3
  HOLD_RELEASE_DEADLINE="${HOLD_RELEASE_RECORD##*|}"
  [[ "$HOLD_RELEASE_DEADLINE" =~ ^[1-9][0-9]{0,11}$ ]] || return 3
  prefix="${HOLD_RELEASE_RECORD%|*}"; token="${prefix##*|}"
  if [[ "$HOLD_RELEASE_MODE" == drain-v1 ]]; then
    [[ "$token" =~ ^[0-9a-f]{32}$ &&
       "$prefix" == "$HOLD_CLOSE_SEAL|drain-v1|$GCP_WAIT_COMMIT|$GCP_WAIT_NONCE|$HOLD_INSTANCE_ID|$HOLD_STARTED_BOOT|$token" ]] ||
      return 3
    HOLD_RELEASE_TOKEN="$token"
    HOLD_RELEASE_DIGEST="$(hold_sha "$path")" || return 3
    HOLD_RELEASE_METADATA="angelo-signing-release=$token,angelo-signing-plan-sha256=$HOLD_RELEASE_DIGEST"
  else
    [[ "$prefix" == "$HOLD_CLOSE_SEAL" ||
       ( "$token" =~ ^[0-9a-f]{32}$ && "$prefix" == "$HOLD_CLOSE_SEAL|$HOLD_STARTED_BOOT|$token" ) ]] || return 3
  fi
}

hold_release_plan() {
  local path="$HOLD_DIR/signing-release" grace="${ANGELO_GCP_OFF_GRACE_MINUTES:-15}" token deadline
  HOLD_RELEASE_MODE=legacy; HOLD_RELEASE_RECORD=""; HOLD_RELEASE_DEADLINE=0
  if [[ -e "$HOLD_DIR/signing-drain-v1" || -L "$HOLD_DIR/signing-drain-v1" ]]; then
    hold_release_capable || return 3
    HOLD_RELEASE_MODE=drain-v1
  fi
  if [[ -e "$path" || -L "$path" ]]; then
    hold_release_read_plan
  elif [[ "$1" == submit && "$HOLD_RELEASE_MODE" == drain-v1 ]] && ! vm_off "$HOLD_STATE"; then
    [[ "$grace" =~ ^(0|[1-9][0-9]?)$ ]] &&
      hold_release_listing "gs://$BUCKET/cmd-release" && [[ -z "$HOLD_RELEASE_LIST" ]] &&
      token="$(vm_new_id)" || return 3
    deadline=$(( $(date +%s) + grace * 60 ))
    hold_record signing-release "$HOLD_CLOSE_SEAL|drain-v1|$GCP_WAIT_COMMIT|$GCP_WAIT_NONCE|$HOLD_INSTANCE_ID|$HOLD_STARTED_BOOT|$token|$deadline" &&
      hold_release_read_plan
  fi
}

# Describe all queried objects by name and immutable generation. Metadata
# mismatch is a foreign object, which only the history scan may skip.
hold_creation_generation() {
  local uri="$1" metadata="$2" json
  json="$(g storage objects describe "$uri" --format=json)" || return 3
  python3 -I - "$uri" "$metadata" "$json" <<'PY_DESCRIBE'
import json
import re
import sys

def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate storage fields")
    return result

uri, metadata, raw = sys.argv[1:]
base, _, pin = uri.partition("#")
bucket, name = base[5:].split("/", 1)
try:
    obj = json.loads(raw, object_pairs_hook=unique)
    generation = str(obj["generation"])
    if ((obj["bucket"], obj["name"]) != (bucket, name)
            or not re.fullmatch(r"[1-9][0-9]*", generation) or (pin and pin != generation)
            or obj["storage_url"] != f"{base}#{generation}"):
        raise ValueError("storage described the wrong release object")
    expected = dict(field.split("=", 1) for field in metadata.split(","))
    if str(obj["metageneration"]) != "1" or obj.get("custom_fields") != expected:
        sys.exit(4)
    print(generation)
except (AttributeError, KeyError, TypeError, ValueError) as error:
    print(f"REFUSED: {error}", file=sys.stderr)
    sys.exit(3)
PY_DESCRIBE
}

hold_release_capture() {
  local uri="$1" record="$2" expected="${3:-}" generation copy="$VM_JOURNAL/signing-release-read" rc=0
  HOLD_RELEASE_GENERATION=""
  hold_release_listing "$uri" || return 3
  [[ -n "$HOLD_RELEASE_LIST" ]] || return 4
  [[ "$HOLD_RELEASE_LIST" == "$uri" ]] || return 3
  generation="$(hold_creation_generation "$uri" "$HOLD_RELEASE_METADATA")" || rc=$?
  if (( rc == 4 )); then return 5; fi  # Readable live object with different creation metadata.
  (( rc == 0 )) && [[ -z "$expected" || "$generation" == "$expected" ]] &&
    rm -f -- "$copy" && g storage cp --quiet "$uri#$generation" "$copy" &&
    printf '%s\n' "$record" | cmp -s - "$copy" || return 3
  [[ "$(hold_creation_generation "$uri" "$HOLD_RELEASE_METADATA")" == "$generation" ]] || return 3
  HOLD_RELEASE_GENERATION="$generation"
}

hold_unique_creation() {
  local uri="$1" expected="$2" metadata="$3" listed version generation rc count=0
  hold_release_listing "$uri" --all-versions || return 3
  listed="$HOLD_RELEASE_LIST"
  while IFS= read -r version; do
    [[ "$version" == "$uri#"* && "${version#*#}" =~ ^[1-9][0-9]*$ ]] || return 3
    rc=0; generation="$(hold_creation_generation "$version" "$metadata")" || rc=$?
    case "$rc" in
      0) [[ "$generation" == "$expected" ]] || return 3; count=$((count + 1)) ;;
      4) ;;
      *) return 3 ;;
    esac
  done <<< "$listed"
  [[ "$count" == 1 && "$(hold_creation_generation "$uri" "$metadata")" == "$expected" ]]
}

hold_release_saved_pin() {
  local name="$1" record="$2" raw
  hold_local private "$HOLD_DIR/$name" && raw="$(cat "$HOLD_DIR/$name")" || return 3
  HOLD_RELEASE_GENERATION="${raw##*|}"
  [[ "$HOLD_RELEASE_GENERATION" =~ ^[1-9][0-9]*$ ]] &&
    hold_record_matches "$name" "$record|$HOLD_RELEASE_GENERATION" || return 3
}

hold_created_pin() {
  local line generation=""
  while IFS= read -r line; do
    case "$line" in
      'Created:'*)
        [[ -z "$generation" ]] || return 3
        generation="${line##*#}"
        [[ "$generation" =~ ^[1-9][0-9]*$ && "$line" == "Created: $2#$generation" ]] || return 3 ;;
      'ERROR:'*) return 3 ;;
    esac
  done < "$1"
  [[ -z "$line" && -n "$generation" ]] && printf '%s' "$generation"
}

# A later SDK attempt can return 412 while an earlier one is still in flight.
# Only the unique original metadata and pinned bytes can resolve that reply.
hold_create_upload() {
  local uri="$1" source="$2" copy="$3" digest="$4" stderr="$VM_JOURNAL/upload-stderr"
  local metadata token expected="" generation
  token="$(vm_new_id)" || return 3
  metadata="angelo-signing-upload=$token"
  hold_running && vm_pending "create $uri (sha256 $digest, $metadata)" || return 3
  if g storage cp --quiet --if-generation-match=0 --print-created-message "--custom-metadata=$metadata" \
    "$source" "$uri" > "$VM_JOURNAL/upload-stdout" 2> "$stderr"; then
    expected="$(hold_created_pin "$stderr" "$uri")" || { vm_refuse "upload has no complete creation reply."; return 3; }
  else
    cat "$stderr" >&2
  fi
  hold_download "$uri" "$copy" || return 3
  generation="$HOLD_OBJECT_GENERATION"
  [[ -z "$expected" || "$generation" == "$expected" ]] || return 3
  hold_creation_generation "$uri#$generation" "$metadata" >/dev/null &&
    hold_generation "$uri" && [[ "$HOLD_OBJECT_GENERATION" == "$generation" ]] && cmp -s "$source" "$copy" &&
    { [[ -n "$expected" ]] || hold_unique_creation "$uri" "$generation" "$metadata"; } &&
    vm_journal "generation $generation $uri" && vm_confirm || return 3
}

hold_release_submit() {
  local uri="$1" record="$2" pending="$3" pin="$4" mode="$5" response="$HOLD_DIR/$3-output"
  local body="$VM_JOURNAL/signing-release-upload"
  if [[ -e "$HOLD_DIR/$pin" || -L "$HOLD_DIR/$pin" ]]; then
    hold_release_saved_pin "$pin" "$record"
    return
  fi
  if [[ -e "$HOLD_DIR/$pending" || -L "$HOLD_DIR/$pending" ]]; then
    hold_record_matches "$pending" "$record" || return 3
  else
    [[ "$mode" == submit ]] || return 4
    hold_release_listing "$uri" && [[ -z "$HOLD_RELEASE_LIST" ]] && hold_read close || return 3
    vm_off "$HOLD_STATE" && return 4
    hold_sealed_iam && printf '%s\n' "$record" > "$body" &&
      vm_pending "create signing release object $uri ($GCP_WAIT_NONCE)" &&
      hold_record "$pending" "$record" || return 3
    (set -o noclobber; g storage cp --quiet --if-generation-match=0 \
      "--custom-metadata=$HOLD_RELEASE_METADATA" "$body" "$uri" > "$response" 2>&1) || true
  fi
  hold_release_capture "$uri" "$record" || return "$?"
  hold_unique_creation "$uri" "$HOLD_RELEASE_GENERATION" "$HOLD_RELEASE_METADATA" || return 3
  hold_record "$pin" "$record|$HOLD_RELEASE_GENERATION" || return 3
  [[ -z "$VM_UNCERTAIN" ]] || vm_confirm
}

hold_release_permit_line() {
  HOLD_PERMIT="drain-v1|$GCP_WAIT_NONCE|$GCP_WAIT_COMMIT|$HOLD_INSTANCE_ID|$HOLD_STARTED_BOOT|$HOLD_RELEASE_TOKEN|$1|$HOLD_RELEASE_DIGEST"
}

hold_release_local_proof() {
  local digest="${HOLD_DRAIN_PROOF##*:}" path="$HOLD_DIR/signing-drained"
  [[ "$HOLD_DRAIN_PROOF" =~ ^drain-v1:[1-9][0-9]*:[0-9a-f]{64}$ ]] &&
    hold_release_capable || return 3
  HOLD_RELEASE_MODE=drain-v1
  hold_release_read_plan &&
    hold_release_saved_pin signing-release-submitted "$HOLD_RELEASE_RECORD" || return 3
  hold_release_permit_line "$HOLD_RELEASE_GENERATION"
  hold_release_saved_pin signing-release-authorized "$HOLD_PERMIT" &&
    hold_record_matches signing-drained "$HOLD_PERMIT|$HOLD_RELEASE_GENERATION|queue-empty" &&
    hold_record_matches signing-drained-generation "${HOLD_DRAIN_PROOF#drain-v1:}" &&
    [[ "$(hold_sha "$path")" == "$digest" ]] || return 3
}

hold_release_collect() {
  local uri="$1" record="$HOLD_PERMIT|$2|queue-empty"
  hold_release_capture "$uri" "$record" || return
  hold_unique_creation "$uri" "$HOLD_RELEASE_GENERATION" "$HOLD_RELEASE_METADATA" || return 3
}

hold_release_save_proof() {
  local record="$HOLD_PERMIT|$1|queue-empty" digest
  digest="$(hold_sha "$VM_JOURNAL/signing-release-read")" || return 3
  if [[ -e "$HOLD_DIR/signing-drained" || -L "$HOLD_DIR/signing-drained" ]]; then
    hold_record_matches signing-drained "$record" || return 3
  else
    hold_record signing-drained "$record" || return 3
  fi
  if [[ -e "$HOLD_DIR/signing-drained-generation" || -L "$HOLD_DIR/signing-drained-generation" ]]; then
    hold_record_matches signing-drained-generation "$HOLD_RELEASE_GENERATION:$digest" || return 3
  else
    hold_record signing-drained-generation "$HOLD_RELEASE_GENERATION:$digest" || return 3
  fi
  HOLD_DRAIN_PROOF="drain-v1:$HOLD_RELEASE_GENERATION:$digest"
}

hold_release_check_marker() {
  local uri="$1" pin="$2" rc=0
  hold_release_listing "$uri" || return 3
  [[ -n "$HOLD_RELEASE_LIST" ]] || return 4
  [[ "$HOLD_RELEASE_LIST" == "$uri" && "$pin" =~ ^[1-9][0-9]*$ ]] ||
    { vm_refuse "unrecognized live signing release marker."; return 3; }
  if [[ "$HOLD_RELEASE_MODE" == drain-v1 ]]; then
    hold_release_capture "$uri" "$HOLD_RELEASE_RECORD" "$pin" || rc=$?
    [[ "$rc" == 0 || "$rc" == 4 ]] && return "$rc"
    return 3
  else
    vm_object_require "$uri" "$pin" "$HOLD_RELEASE_RECORD"
  fi
}

hold_release_guest() {
  local uri="gs://$BUCKET/cmd-release" prefix="gs://$BUCKET/signing-releases/$GCP_WAIT_NONCE"
  local forced="$HOLD_DIR/signing-force-stop" force="${1:-}" rc=4 marker="" permit="" live=4 mode=recover
  local authorized="$HOLD_DIR/signing-release-authorized" authorizing="$HOLD_DIR/signing-release-authorizing"
  HOLD_OUTCOME=off-incomplete; HOLD_ARCHIVE=-; HOLD_DRAIN_PROOF=-
  if [[ -e "$forced" || -L "$forced" ]]; then
    hold_record_matches signing-force-stop "$HOLD_CLOSE_SEAL" || return 3
    HOLD_OUTCOME=forced-stop
  elif hold_sealed_iam; then
    mode=submit
  fi
  hold_release_plan "$mode" || return 3
  if [[ -n "$HOLD_RELEASE_RECORD" && "$HOLD_RELEASE_MODE" == drain-v1 ]]; then
    rc=0
    hold_release_submit "$uri" "$HOLD_RELEASE_RECORD" signing-release-submitting signing-release-submitted "$mode" || rc=$?
    [[ "$rc" == 0 || "$rc" == 4 ]] || return 3
    if (( rc == 0 )); then
      marker="$HOLD_RELEASE_GENERATION"
      hold_release_permit_line "$marker"
      live=0
      hold_release_check_marker "$uri" "$marker" || live=$?
      (( live != 3 )) || return 3
      # The exact saved authorization still controls timing in recovery mode.
      if (( live == 0 )) || [[ -e "$authorized" || -L "$authorized" || -e "$authorizing" || -L "$authorizing" ]]; then
        hold_release_submit "$prefix/permit" "$HOLD_PERMIT" signing-release-authorizing signing-release-authorized "$mode" || rc=$?
        [[ "$rc" == 0 || "$rc" == 4 || "$rc" == 5 ]] || return 3
        if (( rc == 0 )); then permit="$HOLD_RELEASE_GENERATION"; fi
      fi
    fi
  elif [[ -n "$HOLD_RELEASE_RECORD" && -f "$HOLD_DIR/signing-release-submitted" ]]; then
    if hold_release_saved_pin signing-release-submitted "$HOLD_RELEASE_RECORD"; then marker="$HOLD_RELEASE_GENERATION"; fi
  fi
  while ! vm_off "$HOLD_STATE"; do
    hold_read close || return 3
    if vm_off "$HOLD_STATE"; then break; fi
    [[ -n "$permit" && $(date +%s) -lt "$HOLD_RELEASE_DEADLINE" ]] || break
    sleep "${ANGELO_GCP_POLL_SECONDS:-15}"
  done
  if ! vm_off "$HOLD_STATE"; then
    [[ "$force" == --force-stop && -z "$VM_UNCERTAIN" ]] ||
      { vm_refuse "guest drain has not powered off; retry close or explicitly request --force-stop."; return 3; }
    live=0; hold_release_check_marker "$uri" "$marker" || live=$?
    [[ "$live" == 0 || "$live" == 4 ]] &&
      vm_bucket_markers "$GCP_WAIT_LOCK" && [[ "${VM_MARKER_GENERATION:--}" == "$HOLD_CLOSE_MARKER" ]] &&
      hold_read close || return 3
    if ! vm_off "$HOLD_STATE"; then
      if [[ ! -e "$forced" ]]; then hold_record signing-force-stop "$HOLD_CLOSE_SEAL" || return 3; fi
      vm_pending "force stop signing hold $GCP_WAIT_NONCE" || return 3
      g compute instances stop "$NAME" --zone="$ZONE" --quiet && hold_read close && vm_off "$HOLD_STATE" && vm_confirm || return 3
      HOLD_OUTCOME=forced-stop
    fi
  fi
  [[ -z "$VM_UNCERTAIN" ]] || return 3
  live=0; hold_release_check_marker "$uri" "$marker" || live=$?
  [[ "$live" == 0 || "$live" == 4 ]] || return 3
  if [[ "$mode" == submit && "$HOLD_OUTCOME" != forced-stop && -n "$permit" && "$live" == 4 ]] && hold_sealed_iam; then
    rc=0; hold_release_collect "$prefix/drained" "$permit" || rc=$?
    [[ "$rc" == 0 || "$rc" == 4 ]] || return 3
    if (( rc == 0 )); then
      hold_release_listing "gs://$BUCKET/cmd/" --recursive || return 3
      if [[ -z "$HOLD_RELEASE_LIST" ]] && hold_close_archives; then
        if hold_sealed_iam; then
          hold_release_save_proof "$permit" || return 3
          HOLD_OUTCOME=guest-release
          return 0
        fi
      elif [[ "$force" != --force-stop ]]; then
        vm_refuse "guest drain was observed but finalization evidence is incomplete."
        return 3
      fi
      HOLD_ARCHIVE=-
    fi
  fi
  if (( live == 0 )); then
    vm_object_remove "$uri" "$marker" "$HOLD_RELEASE_RECORD" &&
      hold_release_listing "$uri" && [[ -z "$HOLD_RELEASE_LIST" ]] || return 3
  fi
}
