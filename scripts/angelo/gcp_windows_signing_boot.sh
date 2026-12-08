# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Signing hold boot staging and Compute readback. Sourced by gcp_windows_signing_hold.sh.

hold_iam_snapshot() {
  local dir="$1" type id
  mkdir "$dir" &&
    g storage buckets describe "gs://$BUCKET" --raw --format=json > "$dir/bucket" &&
    g storage buckets get-iam-policy "gs://$BUCKET" --format=json > "$dir/bucket-iam" &&
    g projects describe "$PROJECT" --format=json > "$dir/project" &&
    g projects get-ancestors "$PROJECT" --format='value(type,id)' > "$dir/ancestors" &&
    g resource-manager org-policies describe iam.disableCrossProjectServiceAccountUsage --effective --format=json \
      > "$dir/org-policy" &&
    g storage managed-folders list "gs://$BUCKET" --format=json > "$dir/managed-folders" || return 3
  while read -r type id; do
    [[ "$id" =~ ^[A-Za-z0-9._:-]+$ ]] || return 3
    case "$type" in
      project) g projects get-iam-policy "$PROJECT" --format='value(etag)' > "$dir/project-$id.etag" &&
        gcloud iam roles list --project="$PROJECT" --show-deleted --format='value(name,etag)' > "$dir/project-$id.roles" ;;
      folder) gcloud resource-manager folders get-iam-policy "$id" --format='value(etag)' > "$dir/folder-$id.etag" ;;
      organization) gcloud organizations get-iam-policy "$id" --format='value(etag)' > "$dir/organization-$id.etag" &&
        gcloud iam roles list --organization="$id" --show-deleted --format='value(name,etag)' > "$dir/organization-$id.roles" ;;
      *) false ;;
    esac < /dev/null || return 3
  done < "$dir/ancestors"
  g iam service-accounts keys list --iam-account="$GCP_SIGNING_ACCOUNT" --managed-by=user --format=json > "$dir/account-keys" ||
    { vm_refuse "could not list user-managed keys for the builder account."; return 3; }
  g iam service-accounts get-iam-policy "$GCP_SIGNING_ACCOUNT" --format='value(etag)' > "$dir/account.etag" &&
    g compute instances get-iam-policy "$NAME" --zone="$ZONE" --format='value(etag)' > "$dir/vm.etag" &&
    python3 -IB "$ROOT/scripts/angelo/gcp_windows_signing_policy.py" snapshot \
      "$PROJECT" "$BUCKET" "$GCP_SIGNING_ACCOUNT" "${ANGELO_GCP_SIGNING_ACCEPTED_WRITERS:-}" "$dir"
}

# The custody limits this hold ships with (2.2.0 coordinator ruling on review r2). Admission records them beside the
# reviewed writer exceptions and every sealed check requires these exact bytes. doc/angelo/windows_signing_hold.rst.
HOLD_CUSTODY_LIMITS='custody-v1|L1 analyzer answers carry no policy etags|L2 grants on unanalyzed resources|L3 predefined-role changes and cross-project token grants'

hold_iam_seal() {
  local intent account exceptions
  hold_local private "$HOLD_DIR/signing-intent" && intent="$(hold_sha "$HOLD_DIR/signing-intent")" &&
    hold_record_matches signing-account "$GCP_SIGNING_ACCOUNT" && account="$(hold_sha "$HOLD_DIR/signing-account")" &&
    hold_local private "$HOLD_DIR/signing-writer-exceptions" &&
    exceptions="$(hold_sha "$HOLD_DIR/signing-writer-exceptions")" || return 3
  printf 'iam-v2|%s|%s|%s|%s' "$intent" "$account" "$1" "$exceptions"
}

# Only hold_prepare reaches admission, after the one-time intent has been written under the guard.
hold_admit_iam() (
  local snapshot scope number fingerprint first found seal
  local policy="$ROOT/scripts/angelo/gcp_windows_signing_policy.py"
  [[ ! -e "$HOLD_DIR/signing-iam-fingerprint" && ! -L "$HOLD_DIR/signing-iam-fingerprint" &&
     ! -e "$HOLD_DIR/signing-writer-exceptions" && ! -L "$HOLD_DIR/signing-writer-exceptions" ]] || return 3
  hold_local private "$HOLD_DIR/signing-intent" &&
    hold_record_matches signing-account "$GCP_SIGNING_ACCOUNT" || return 3
  snapshot="$(mktemp -d "$VM_JOURNAL/signing-policy.XXXXXXXX")" || return 3
  trap 'rm -rf -- "$snapshot"' EXIT
  first="$(hold_iam_snapshot "$snapshot/before")" || return 3
  IFS='|' read -r scope number fingerprint <<< "$first"
  found="$(python3 -IB "$policy" analyze-admission "$PROJECT" "$ZONE" "$NAME" "$BUCKET" "$GCP_SIGNING_ACCOUNT" \
    "${ANGELO_GCP_SIGNING_ACCEPTED_WRITERS:-}" "$scope" "$number")" || return 3
  hold_iam_snapshot "$snapshot/after" >/dev/null &&
    cmp -s "$snapshot/before/canonical" "$snapshot/after/canonical" ||
    { vm_refuse "IAM policies changed during the writer analysis, or could not be re-read."; return 3; }
  hold_record signing-writer-exceptions "$found" && hold_record signing-custody-limits "$HOLD_CUSTODY_LIMITS" &&
    seal="$(hold_iam_seal "$fingerprint")" &&
    hold_record signing-iam-fingerprint "$seal"
)

# Each evidence path uses this check, including those without a live lease or operation guard.
hold_sealed_iam() (
  local snapshot current seal
  hold_validate_account "$GCP_SIGNING_ACCOUNT" || return 3
  hold_local private "$HOLD_DIR/signing-iam-fingerprint" ||
    { vm_refuse "this hold has no sealed IAM fingerprint."; return 3; }
  hold_local private "$HOLD_DIR/signing-writer-exceptions" ||
    { vm_refuse "this hold has no sealed writer exceptions."; return 3; }
  hold_record_matches signing-custody-limits "$HOLD_CUSTODY_LIMITS" ||
    { vm_refuse "this hold's recorded custody limits are missing or differ from this Studio's."; return 3; }
  snapshot="$(mktemp -d "$HOLD_DIR/.signing-policy.XXXXXXXX")" || return 3
  trap 'rm -rf -- "$snapshot"' EXIT
  current="$(hold_iam_snapshot "$snapshot/current")" && seal="$(hold_iam_seal "${current##*|}")" || return 3
  hold_record_matches signing-iam-fingerprint "$seal" ||
    { vm_refuse "IAM policies changed since this hold's admission, or its seal differs. Close it and start a new hold."; return 3; }
  python3 -IB "$ROOT/scripts/angelo/gcp_windows_signing_policy.py" sealed \
    "${ANGELO_GCP_SIGNING_ACCEPTED_WRITERS:-}" "$HOLD_DIR/signing-writer-exceptions" || return 3
)

# Consume the base's exact identity/lock/nonce snapshot and check the signing
# settings in that same describe. Print only shell-safe selected fields.
hold_instance() {
  if [[ "$1" == cold || "$1" == scheduled ]]; then
    hold_local private "$HOLD_DIR/signing-boot-sha" && hold_local private "$HOLD_DIR/signing-queue-sha" || return 3
  fi
  python3 -I -c '
import hashlib, json, re, sys
from pathlib import Path

account, bucket, mode, instance_id, nonce, seconds, default_seconds, marker, subset, stopped, hold_dir, *ties = sys.argv[1:]
try:
    vm = json.load(sys.stdin)
    meta = {row["key"]: row["value"] for row in vm["metadata"]["items"]}
    status, actual_id = vm["status"], str(vm["id"])
    boot = vm.get("lastStartTimestamp") or "-"
    if (not re.fullmatch(r"[0-9]+", actual_id) or instance_id not in ("-", actual_id)
            or not re.fullmatch(r"[A-Z_]+", status) or not re.fullmatch(r"[-+:.T0-9Z]+", boot)):
        raise ValueError("instance ID, status or start time differs")
    if meta.get("angelo-bucket") != bucket:
        raise ValueError("the guest does not explicitly name the builder bucket")
    if mode != "reset" and [row["email"] for row in vm.get("serviceAccounts", [])] != [account]:
        raise ValueError("expected the dedicated builder service account")
    values = [meta.get(key, "") for key in ties]
    limit = None
    if mode == "idle":
        if status not in ("TERMINATED", "STOPPED") or marker in meta:
            raise ValueError("expected a stopped VM without a signing marker")
    elif mode == "reset":
        if status not in ("TERMINATED", "STOPPED") or any(key in meta for key in [subset, *stopped.split(",")]):
            raise ValueError("closed metadata was not confirmed")
    elif mode == "reserved":
        values = [",".join(key for key in (marker, subset, *ties, "angelo-stock-blender-url") if key in meta)]
    elif mode == "retire":
        if status not in ("TERMINATED", "STOPPED") or meta.get(marker, nonce) != nonce:
            raise ValueError("expected this stopped signing request")
        values = ["signing" if marker in meta else "reset"]
        if marker not in meta:
            if any(key in meta for key in [subset, *stopped.split(",")]):
                raise ValueError("partially cleared signing metadata")
            limit = default_seconds
    else:
        expected = {marker: nonce, "angelo-stages": "none", "angelo-stop-when-done": "1",
                    "angelo-hold-minutes": str(int(seconds) // 60)}
        if (any(meta.get(key) != value for key, value in expected.items())
                or subset in meta or meta.get("angelo-release-sign", "") or meta.get("angelo-stock-blender-url", "")
                or any(value and not re.fullmatch(r"[0-9a-f]{64}", value) for value in values)):
            raise ValueError("expected a no-build hold in full signing mode")
        if mode in ("cold", "scheduled"):
            directory = Path(hold_dir)
            boot_digests = re.fullmatch(rb"([0-9a-f]{64})\|([0-9a-f]{64})\n", (directory / "signing-boot-sha").read_bytes())
            queue_digest = re.fullmatch(rb"([0-9a-f]{64})\n", (directory / "signing-queue-sha").read_bytes())
            if not boot_digests or not queue_digest:
                raise ValueError("invalid staged signing boot digests")
            for key, expected_sha in zip(("windows-startup-script-ps1", "angelo-queue-loader"), boot_digests.groups()):
                script = meta.get(key)
                if not isinstance(script, str) or hashlib.sha256(script.encode("utf-8")).hexdigest() != expected_sha.decode("ascii"):
                    raise ValueError(f"Compute readback differs from the staged {key}")
            if meta.get("angelo-queue-sha256") != queue_digest[1].decode("ascii"):
                raise ValueError("Compute readback differs from the staged angelo-queue-sha256")
        if mode in ("live", "scheduled", "restored"):
            limit = default_seconds if mode == "restored" else seconds
    if limit is not None:
        schedule = vm["scheduling"]
        if (str(schedule["maxRunDuration"]["seconds"]) != limit
                or schedule.get("instanceTerminationAction") != "STOP"):
            raise ValueError("unexpected Compute Engine run limit or termination action")
    print(status, actual_id, boot, *values, sep="|")
except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
    sys.exit(f"REFUSED: signing-hold VM readback: {error}")
' "$GCP_SIGNING_ACCOUNT" "$BUCKET" "$1" "$2" "$3" "$HOLD_SECONDS" "$(( MAX_HOURS * 3600 ))" \
    "$HOLD_MARKER_KEY" "$HOLD_SUBSET_KEY" "$HOLD_STOPPED_KEYS" "$HOLD_DIR" \
    "$HOLD_GATED_KEY" "$HOLD_PAYLOAD_KEY" "$HOLD_SIGNED_KEY"
}

hold_prestart() {
  local snapshot state instance boot unused clean
  clean="$(git -C "$ROOT" status --porcelain --untracked-files=no)" && [[ -z "$clean" ]] &&
    [[ "$(sender_commit)" == "$1" ]] || return 3
  vm_lock_require "$VM_LOCK_VALUE" && vm_bucket_busy || return 3
  snapshot="$(read_redo_request "$VM_LOCK_VALUE" inspect "$1" "$2" | hold_instance "$3" "$HOLD_INSTANCE_ID" "$2")" || return 3
  IFS='|' read -r state instance boot unused <<< "$snapshot"
  vm_off "$state" && [[ "$boot" == "$HOLD_PRIOR_BOOT" ]] && hold_sealed_iam
}

hold_start() {
  local commit="$1" nonce="$2" snapshot state instance boot unused
  hold_record signing-start-pending "$commit|$nonce" || return 3
  vm_pending "start signing hold [$VM_LOCK_VALUE] on instance $HOLD_INSTANCE_ID ($commit/$nonce)" || return 3
  g compute instances start "$NAME" --zone="$ZONE" || return 3
  vm_lock_require "$VM_LOCK_VALUE" || return 3
  snapshot="$(read_redo_request "$VM_LOCK_VALUE" inspect "$commit" "$nonce" |
    hold_instance scheduled "$HOLD_INSTANCE_ID" "$nonce")" || return 3
  IFS='|' read -r state instance boot unused <<< "$snapshot"
  [[ "$boot" != - && "$boot" != "$HOLD_PRIOR_BOOT" ]] || return 3
  printf '%s\n' "$boot" > "$VM_JOURNAL/start" && hold_local publish "$VM_JOURNAL/start" "$HOLD_DIR/signing-start" && vm_confirm
}

# Prefix the committed boot script snapshot ($3) with this hold's nonce.
hold_write_signing_bootstrap() {
  local nonce="$1" destination="$2" source="$3"
  [[ "$nonce" =~ ^[0-9]+-[0-9]+-[0-9a-f]{32}$ && -f "$source" ]] || return 3
  {
    printf "\$script:SigningQueueExpectedNonce = '%s'\n" "$nonce" && cat "$source"
  } > "$destination.render" && mv -f "$destination.render" "$destination"
}

hold_record_boot() {
  local boot="$1" bootstrap_sha loader_sha
  bootstrap_sha="$(hold_sha "$boot/windows_cloud_bootstrap.ps1")" &&
    loader_sha="$(hold_sha "$boot/windows_queue_loader.ps1")" &&
    hold_record signing-boot-sha "$bootstrap_sha|$loader_sha"
}

# Render from the cut's committed queue and signing extensions, snapshotted in $4.
hold_render_queue() {
  local output="$1" cut="$2" nonce="$3" source="$4" slug="$(vm_lock_slug)" transfer=0 sha
  if hold_transfer_bound; then transfer=1; fi
  python3 -I - "$source" "$output.render" "$cut" "$nonce" "$slug" "$HOLD_INSTANCE_ID" "$transfer" <<'PY_RENDER' || return 3
from pathlib import Path
import re
import sys

root, output = map(Path, sys.argv[1:3])
cut, nonce, slug, instance, transfer = sys.argv[3:]
values = dict(Cut=cut, Nonce=nonce, Slug=slug, Instance=instance, Transfer=transfer)
patterns = dict(Cut=r"[0-9a-f]{40}", Nonce=r"[0-9]+-[0-9]+-[0-9a-f]{32}", Slug=r"cut220-[0-9a-f]{32}",
                Instance=r"[0-9]+", Transfer=r"[01]")
if not all(re.fullmatch(patterns[key], value) for key, value in values.items()):
    sys.exit("REFUSED: invalid signing queue identity")
source = (root / "windows_command_queue.ps1").read_text()
hook = "function Wait-QueuedCommands("
if source.count(hook) != 1:
    sys.exit("REFUSED: the stock queue changed around its signing wait hook")
source = source.replace(hook, "function Wait-OrdinaryQueuedCommands(")
identity = "\n".join(f"$script:SigningQueue{key} = '{value}'" for key, value in values.items())
extensions = [(root / name).read_text() for name in
              ("gcp_windows_signing_queue.ps1", "gcp_windows_signing_release.ps1")]
output.write_text("\n".join([source, identity, *extensions]))
PY_RENDER
  mv -f "$output.render" "$output" || return 3
  sha="$(hold_sha "$output")" && hold_record signing-queue-sha "$sha" &&
    hold_record signing-drain-v1 "drain-v1|$cut|$nonce|$sha"
}
