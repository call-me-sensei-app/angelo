# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Provisioning and teardown also take the default bucket's guard. Its name is
# independent of the effective data bucket and covers the project-scoped network.

ensure_windows_bucket() {
  local bucket="${1:-$BUCKET}" names
  [[ "$bucket" =~ ^[a-z0-9._-]+$ ]] || return 3
  if g storage buckets describe "gs://$bucket" >/dev/null 2>&1; then return 0; fi
  names="$(g storage buckets list --format='value(name)')" || return 3
  if [[ $'\n'"$names"$'\n' == *$'\n'"$bucket"$'\n'* ]]; then
    vm_refuse "bucket $bucket exists but could not be described."
    return 3
  fi
  vm_mutate "create validation bucket $bucket" storage buckets create "gs://$bucket" --location="$REGION" \
    --uniform-bucket-level-access --public-access-prevention
}

vm_provision_guard() {
  # Bucket names use the project ID, not an alias for the same Compute project.
  [[ "$PROJECT" =~ ^[a-z][a-z0-9-]*$ && "$ZONE" =~ ^[a-z0-9-]+$ && "$NAME" =~ ^[a-z0-9-]+$ ]] || return 3
  if [[ "${1:-}" != existing ]]; then ensure_windows_bucket "$PROJECT-$NAME" || return 3; fi
  vm_guard_enter "$PROJECT-$NAME"
}

vm_teardown_url() { printf 'gs://%s-%s/angelo-windows-teardown' "$PROJECT" "$NAME"; }

vm_listed_id() {
  local type="$1" scope="$2" name="$3" args
  case "$type" in
    accounts) args=(iam service-accounts) ;;
    subnets) args=(compute networks subnets) ;;
    *) args=(compute "$type") ;;
  esac
  g "${args[@]}" list --format=json | python3 -I -c '
import json, sys
kind, scope, name = sys.argv[1:]
rows = json.load(sys.stdin)
if not isinstance(rows, list):
    sys.exit(3)
if kind == "accounts":
    ids = [str(row["uniqueId"]) for row in rows if row["email"] == name]
else:
    field, _, location = scope.partition("/")
    ids = [str(row["id"]) for row in rows if row["name"] == name
           and (not field or row[field].rsplit("/", 1)[-1] == location)]
if len(ids) > 1 or any(not value.isascii() or not value.isdecimal() or value.startswith("0") for value in ids):
    sys.exit(3)
print(ids[0] if ids else "absent")
' "$type" "$scope" "$name"
}

vm_absent() {
  local id
  id="$(vm_listed_id instances "zone/$ZONE" "$NAME")" && [[ "$id" == absent ]]
}

reserve_new_vm() {
  local token sender="${1:-}" nonce="${2:--}"
  if [[ -n "$sender" ]]; then same_commit_still "$sender" || return 3; fi
  vm_provision_guard && vm_object_optional "$(vm_teardown_url)" && [[ -z "$VM_OBJECT_GENERATION" ]] &&
    vm_absent ||
    { vm_refuse "could not establish that $NAME is new in $ZONE."; return 3; }
  ensure_windows_bucket && vm_guard_enter "$BUCKET" || return 3
  if [[ -n "$sender" ]]; then same_commit_still "$sender" || return 3; fi
  vm_bucket_busy && [[ -z "$VM_BUCKET_SHARERS" ]] ||
    { vm_refuse "new VM bucket $BUCKET already has readers."; return 3; }
  vm_object_optional "$(vm_lease_url)" && [[ -z "$VM_OBJECT_GENERATION" ]] || return 3
  VM_STATUS=TERMINATED
  vm_bucket_markers "" prune || return 3
  if [[ -n "$sender" ]]; then same_commit_still "$sender" || return 3; fi
  token="$(vm_new_id)" || return 3
  VM_LOCK_VALUE="$(vm_lock_slug) $(date +%s) $(hostname -s 2>/dev/null || echo host)-$token"
  VM_LEASE_RECORD="$(vm_lease_record legacy - "$nonce" "$VM_LOCK_VALUE")"
  vm_object_create "$(vm_lease_url)" "$VM_LEASE_RECORD" || return 3
  VM_LEASE_GENERATION="$VM_OBJECT_GENERATION"
  VM_PROVISIONING=1
  vm_object_create "gs://$BUCKET/LOCK-${VM_LOCK_VALUE%% *}" "$VM_LOCK_VALUE $NAME" || return 3
}

vm_provision_backout() {
  local marker="gs://$BUCKET/LOCK-${VM_LOCK_VALUE%% *}" url
  url="$(vm_lease_url)"
  vm_guard_require "$PROJECT-$NAME" && vm_guard_require && vm_absent &&
    vm_object_require "$url" "$VM_LEASE_GENERATION" "$VM_LEASE_RECORD" || return 3
  vm_object_optional "$marker" || return 3
  if [[ -n "$VM_OBJECT_GENERATION" ]]; then
    [[ "$VM_OBJECT_RECORD" == "$VM_LOCK_VALUE $NAME" ]] || return 3
    vm_object_remove "$marker" "$VM_OBJECT_GENERATION" "$VM_OBJECT_RECORD" || return 3
  fi
  vm_object_remove "$url" "$VM_LEASE_GENERATION" "$VM_LEASE_RECORD"
}

up() {
  cd "$ROOT"
  local work nonce head_sha libs_sha accel=() meta token queue_digest
  head_sha="$(sender_commit)" || return 3
  need_real_files "$head_sha"
  [[ -z "$(git status --porcelain --untracked-files=no)" ]] || { echo "Commit first: the archive is HEAD." >&2; return 1; }
  libs_sha="$(git ls-tree "$head_sha" lib/windows_x64 | awk '{print $3}')"

  token="$(vm_new_id)" || return 3
  nonce="$(date +%s)-$$-$token"
  reserve_new_vm "$head_sha" "$nonce" || return 3
  work="$VM_JOURNAL/source"; mkdir "$work"
  snapshot_windows_inputs "$work/boot" "$head_sha" boot
  queue_digest="$(queue_boot_digest "$work/boot")"
  echo "== network (private: only IAP may reach RDP)"
  g compute networks describe "$NAME-net" >/dev/null 2>&1 ||
    vm_mutate "create VM network" compute networks create "$NAME-net" --subnet-mode=custom
  g compute networks subnets describe "$NAME-subnet" --region="$REGION" >/dev/null 2>&1 ||
    vm_mutate "create VM subnet" compute networks subnets create "$NAME-subnet" --network="$NAME-net" --region="$REGION" --range=10.77.0.0/24
  g compute firewall-rules describe "$NAME-iap-rdp" >/dev/null 2>&1 ||
    vm_mutate "create VM firewall rule" compute firewall-rules create "$NAME-iap-rdp" --network="$NAME-net" --direction=INGRESS \
      --allow=tcp:3389 --source-ranges=35.235.240.0/20

  g iam service-accounts describe "$SA_EMAIL" >/dev/null 2>&1 ||
    vm_mutate "create VM service account" iam service-accounts create "$SA" --display-name="Angelo Windows validation"
  vm_mutate "grant VM access to its bucket" storage buckets add-iam-policy-binding "gs://$BUCKET" \
    --member="serviceAccount:$SA_EMAIL" --role=roles/storage.objectAdmin >/dev/null
  vm_remove_optional "gs://$BUCKET/input/confirmed-commit"
  prune_source_sends ""
  send_source "$work" "$nonce" "" "$head_sha"
  publish_tools "$work/boot" "$head_sha"
  vm_remove_optional -r "gs://$BUCKET/result/"
  vm_remove_optional -r "gs://$BUCKET/logs/"

  meta="angelo-bucket=$BUCKET,angelo-workstation-created=$PROJECT/$ZONE/$NAME/$token,angelo-src-commit=$head_sha,angelo-src-nonce=$nonce,angelo-queue-sha256=$queue_digest,angelo-libs-sha=$libs_sha,angelo-gpu=$GPU,angelo-stop-when-done=$STOP_WHEN_DONE,$VM_LOCK_KEY=$VM_LOCK_VALUE,$VM_GENERATION_KEY=$VM_LEASE_GENERATION"
  [[ "$GPU" == 1 ]] && accel=(--accelerator=type=nvidia-tesla-t4-vws,count=1)
  vm_mutate "create and boot VM" compute instances create "$NAME" --zone="$ZONE" --machine-type="$MACHINE" ${accel[@]+"${accel[@]}"} \
    --maintenance-policy=TERMINATE --image-family=windows-2022 --image-project=windows-cloud \
    --boot-disk-size=300GB --boot-disk-type=pd-ssd --network="$NAME-net" --subnet="$NAME-subnet" \
    --service-account="$SA_EMAIL" --scopes=storage-rw --max-run-duration="${MAX_HOURS}h" --instance-termination-action=STOP \
    --metadata="$meta" --metadata-from-file="$(boot_metadata_files "$work/boot")"
  VM_PROVISIONING=0
  rm -rf "$work"
  echo "Started. Watch with: $0 status (the VM powers off when the run ends or after ${MAX_HOURS}h)"
}

# The first boot proves the clone's tree in its own bucket. Guard both ends of its input copy.
clone() (
  local new="${2:?clone NAME (for example angelo-bench-2)}" image="${ANGELO_GCP_IMAGE:-$NAME-bench-base}"
  local source_bucket="$BUCKET" bucket="$PROJECT-$new" code=0
  if [[ "${ANGELO_GCP_DRY_RUN:-0}" == 1 ]]; then
    echo "DRY RUN: nothing is created."
    echo "  bucket gs://$bucket ($REGION), objectAdmin for $SA_EMAIL"
    echo "  copy gs://$BUCKET/bench/mcp-runtime.tar.gz and gs://$BUCKET/bench/oneshot-sources/* into it"
    echo "  instance $new in $ZONE from machine image $image, metadata angelo-bucket=$bucket angelo-hold-minutes=0"
    echo "  then: confirm $new is TERMINATED (it powers itself off after its first boot)"
    return 0
  fi
  [[ "$bucket" != "$source_bucket" ]] || return 3
  g compute machine-images describe "$image" >/dev/null || return 1
  vm_publication || return 3
  NAME="$new"; BUCKET="$bucket"
  reserve_new_vm || return 3
  vm_mutate "grant clone access to its bucket" storage buckets add-iam-policy-binding "gs://$BUCKET" \
    --member="serviceAccount:$SA_EMAIL" --role=roles/storage.objectAdmin >/dev/null
  vm_mutate "copy clone runtime" storage cp "gs://$source_bucket/bench/mcp-runtime.tar.gz" "gs://$BUCKET/bench/mcp-runtime.tar.gz"
  vm_mutate "copy clone source pictures" storage cp "gs://$source_bucket/bench/oneshot-sources/*" "gs://$BUCKET/bench/oneshot-sources/"
  vm_mutate "create and boot clone" compute instances create "$NAME" --zone="$ZONE" --source-machine-image="$image" \
    --metadata="angelo-bucket=$BUCKET,angelo-workstation-created=,angelo-dispatch-failed=,angelo-hold-minutes=0,angelo-stop-when-done=1,$VM_LOCK_KEY=$VM_LOCK_VALUE,$VM_GENERATION_KEY=$VM_LEASE_GENERATION"
  VM_PROVISIONING=0
  ANGELO_GCP_WAIT_HOURS=1 wait_off || code=$?
  [[ "$code" != 3 ]] || return 3
  vm_snapshot && vm_off "$VM_STATUS" || return 3
  echo "$NAME: $VM_STATUS"
)

# A teardown must have no other VM readers or consumers in this project.
vm_teardown_exclusive() {
  vm_bucket_busy && [[ -z "$VM_BUCKET_SHARERS" ]] ||
    { vm_refuse "teardown needs a bucket with no other readers."; return 3; }
  g compute instances list --format=json | python3 -I -c '
import json, sys
project, zone, vm, region, account = sys.argv[1:]
rows = json.load(sys.stdin)
if not isinstance(rows, list):
    sys.exit(3)
network = f"/projects/{project}/global/networks/{vm}-net"
subnet = f"/projects/{project}/regions/{region}/subnetworks/{vm}-subnet"
for row in rows:
    if (row["name"], row["zone"].rsplit("/", 1)[-1]) == (vm, zone):
        continue
    if (any(interface["network"].endswith(network) or interface.get("subnetwork", "").endswith(subnet)
            for interface in row.get("networkInterfaces", []))
            or any(service["email"] == account for service in row.get("serviceAccounts", []))):
        sys.exit("REFUSED: another VM uses the teardown network, subnet or service account.")
' "$PROJECT" "$ZONE" "$NAME" "$REGION" "$SA_EMAIL"
}

vm_teardown_objects() {
  local listed url
  listed="$(vm_storage_optional ls --all-versions "gs://$BUCKET/**")" || return 3
  while IFS= read -r url; do
    [[ -n "$url" ]] || continue
    [[ "${url%#*}" == "gs://$BUCKET/"* && "${url##*#}" =~ ^[1-9][0-9]*$ &&
       "${url%#*}" != *[\#\*\?\[\]]* && "$url" != *[[:cntrl:]]* ]] || return 3
    case "${url%#*}" in
      "$(vm_guard_url "$BUCKET")"|"$(vm_teardown_url)") continue ;;
    esac
    printf '%s\n' "$url"
  done <<< "$listed"
}

vm_teardown_instance() {
  local approved="$1" token="$2"
  vm_lock_enter && vm_off "$VM_STATUS" && [[ "${token##*/}" =~ ^[0-9a-f]{32}$ &&
    "$token" == "$PROJECT/$ZONE/$NAME/${token##*/}" && "$VM_INSTANCE_ID" == "$approved" && "$VM_CREATED_TOKEN" == "$token" &&
    -z "$VM_LOCK_VALUE" && -z "$VM_LEASE_GENERATION" && -z "$VM_RETAIN_REASON" ]] && vm_bucket_markers "" ||
    vm_refuse "teardown needs the exact disposable instance powered off, unreserved and without a bench retention marker."
}

vm_teardown_resource() {
  local expected="$1" type="$2" scope="$3" name="$4" current
  shift 4
  current="$(vm_listed_id "$type" "$scope" "$name")" || return 3
  [[ "$current" != absent ]] || return 0
  [[ "$current" == "$expected" ]] ||
    { vm_refuse "$type $name has a different identity from the approved teardown."; return 3; }
  vm_mutate "delete $type $name (ID $expected)" "$@" --quiet || return 3
}

down() {
  local approved="${3:-}" url scope proof generation token firewall subnet network account listed current objects entry
  if [[ "${2:-}" != --disposable || ! "$approved" =~ ^[1-9][0-9]*$ || $# != 3 ]]; then
    vm_refuse "usage: $0 down --disposable INSTANCE_ID (confirm the dedicated VM and resources can be discarded)"
    return 3
  fi
  vm_provision_guard existing && vm_guard_enter "$BUCKET" && vm_teardown_exclusive || return 3
  url="$(vm_teardown_url)"
  scope="$PROJECT|$ZONE|$NAME|$BUCKET|$approved"
  vm_object_optional "$url" || return 3
  if [[ -z "$VM_OBJECT_GENERATION" ]]; then
    vm_snapshot || return 3
    token="$VM_CREATED_TOKEN"
    vm_teardown_instance "$approved" "$token" || return 3
    firewall="$(vm_listed_id firewall-rules "" "$NAME-iap-rdp")" && subnet="$(vm_listed_id subnets "region/$REGION" "$NAME-subnet")" &&
      network="$(vm_listed_id networks "" "$NAME-net")" && account="$(vm_listed_id accounts "" "$SA_EMAIL")" &&
      objects="$(vm_teardown_objects)" || return 3
    proof="$scope"$'\n'"$token|$firewall|$subnet|$network|$account"
    if [[ -n "$objects" ]]; then proof+=$'\n'"$objects"; fi
    vm_object_create "$url" "$proof" || return 3
  fi
  proof="$VM_OBJECT_RECORD"; generation="$VM_OBJECT_GENERATION"
  {
    IFS= read -r current || return 3
    [[ "$current" == "$scope" ]] || { vm_refuse "teardown proof does not match this approval."; return 3; }
    IFS='|' read -r token firewall subnet network account || return 3
    objects="$(cat)" || return 3
  } <<< "$proof"
  for entry in "$firewall" "$subnet" "$network" "$account"; do
    [[ "$entry" == absent || "$entry" =~ ^[1-9][0-9]*$ ]] || return 3
  done
  # Obtain and validate the complete generation listing before deleting anything.
  listed="$(vm_teardown_objects)" || return 3
  printf '%s\n' "$objects" | LC_ALL=C sort -u > "$VM_JOURNAL/teardown-approved" || return 3
  printf '%s\n' "$listed" | LC_ALL=C sort -u > "$VM_JOURNAL/teardown-live" || return 3
  objects="$(LC_ALL=C comm -12 "$VM_JOURNAL/teardown-approved" "$VM_JOURNAL/teardown-live")" || return 3
  current="$(vm_listed_id instances "zone/$ZONE" "$NAME")" || return 3
  if [[ "$current" != absent ]]; then
    [[ "$current" == "$approved" ]] && vm_teardown_instance "$approved" "$token" || return 3
    vm_teardown_resource "$approved" instances "zone/$ZONE" "$NAME" compute instances delete "$NAME" --zone="$ZONE" || return 3
  fi
  vm_absent && vm_teardown_exclusive || return 3
  while IFS= read -r entry; do
    [[ -n "$entry" ]] || continue
    vm_mutate "delete approved bucket generation" storage rm --quiet "$entry" || return 3
  done <<< "$objects"
  vm_teardown_resource "$firewall" firewall-rules "" "$NAME-iap-rdp" compute firewall-rules delete "$NAME-iap-rdp" &&
    vm_teardown_resource "$subnet" subnets "region/$REGION" "$NAME-subnet" compute networks subnets delete "$NAME-subnet" --region="$REGION" &&
    vm_teardown_resource "$network" networks "" "$NAME-net" compute networks delete "$NAME-net" &&
    vm_teardown_resource "$account" accounts "" "$SA_EMAIL" iam service-accounts delete "$SA_EMAIL" || return 3
  vm_object_remove "$url" "$generation" "$proof" || return 3
  echo "Completed teardown of $NAME (ID $approved). Bucket $BUCKET is available for reuse."
}

# The one-shot tests' source pictures (doc/angelo/final_runs.rst, "What a machine holds"): never in the repository and
# never public. Only a bucket with uniform access, public access prevention enforced and no allUsers or
# allAuthenticatedUsers binding receives them; DIR is checked against the tests' SHA-256 pins first
# (final_runs_sources.py) and only the pinned files travel. Prepare-Bench downloads and checks them again; a clone
# gets a copy in its own bucket.
oneshot_sources() {
  local dir="${2:?oneshot-sources DIR (the folder holding the pictures the one-shot tests pin)}" info policy files f
  [[ -d "$dir" ]] || { echo "$dir is not a folder" >&2; exit 1; }
  vm_publication || return 3
  info="$(g storage buckets describe "gs://$BUCKET" --format=json)"
  policy="$(g storage buckets get-iam-policy "gs://$BUCKET" --format=json)"
  python3 -c 'import json, sys
bucket, policy = json.loads(sys.argv[1]), json.loads(sys.argv[2])
members = {m for binding in policy.get("bindings", []) for m in binding.get("members", [])}
problems = [p for p, bad in (("uniform bucket-level access is off", not bucket.get("uniform_bucket_level_access")),
                             ("public access prevention is not enforced",
                              bucket.get("public_access_prevention") != "enforced"),
                             ("the bucket grants allUsers or allAuthenticatedUsers",
                              bool(members & {"allUsers", "allAuthenticatedUsers"}))) if bad]
sys.exit("not private: " + "; ".join(problems) if problems else 0)' "$info" "$policy" || {
    echo "gs://$BUCKET is not private enough for the source pictures; nothing was uploaded." >&2; exit 1; }
  files="$(python3 "$ROOT/tests/python/angelo_agent/final_runs_sources.py" paths --dir "$dir")" || {
    echo "$dir does not hold the pinned pictures; nothing was uploaded." >&2; exit 1; }
  while IFS= read -r f; do
    vm_mutate "publish pinned source picture" storage cp "$f" "gs://$BUCKET/bench/oneshot-sources/$(basename "$f")" || return 3
  done <<< "$files"
  g storage ls -l "gs://$BUCKET/bench/oneshot-sources/"
}
