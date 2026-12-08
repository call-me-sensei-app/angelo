# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Private files, exact GCS objects, and the four Phase 2 queue contracts.
# The caller holds the Studio operation guard for the entire action.

hold_local() {
  python3 -I - "$@" <<'PY'
import os
from pathlib import Path
import re
import shutil
import stat
import sys

action, filename, *args = sys.argv[1:]
path = Path(filename)

def directory(folder, private=False):
    info = folder.stat()
    mask = 0o077 if private else 0o022
    if (folder.resolve(strict=True) != folder or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & mask):
        raise ValueError(f"unsafe signing directory {folder}")

def private_file(file):
    info = file.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError(f"unsafe signing file {file}")
    return info

def durable(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def reservation(file, hold):
    directory(hold, private=True)
    info = private_file(file)
    if (file.parent != hold or not re.fullmatch(r"\.return\.[a-zA-Z0-9]{8}", file.name)
            or info.st_nlink != 1 or info.st_size != 0):
        raise ValueError("expected the kit's unused fetch reservation")
    return f"{info.st_dev}:{info.st_ino}"

try:
    if action != "copy" and (not path.is_absolute() or str(path) != filename or path.resolve() != path):
        raise ValueError("expected a canonical absolute signing path")
    if action == "root":
        if path.name != "ownership.json" or path.parent.name != args[0]:
            raise ValueError("receipt path must be hold-<request ID>/ownership.json")
        directory(path.parent.parent)
        directory(path.parent, private=True)
    elif action == "destination":
        hold = Path(args[0])
        if path.parent not in (hold, hold.parent / "work2"):
            raise ValueError("fetch output must be in the hold directory or its work2 sibling")
        directory(path.parent, private=path.parent == hold)
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", path.name)
                or path.name in ("ownership.json", "closed", "closed.tmp", "redo.log")
                or path.name.startswith(("angelo-win-ownership.", "signing-", "transfer-"))
                or path.exists()):
            raise ValueError("fetch needs an unused output name")
    elif action == "reservation":
        print(reservation(path, Path(args[0])))
    elif action == "fulfill":
        if reservation(path, Path(args[0])) != args[1]:
            raise ValueError("the fetch reservation changed")
        source = Path(args[2])
        private_file(source)
        durable(source)
        os.replace(source, path)
        durable(path.parent)
    elif action == "private":
        private_file(path)
    elif action == "copy":
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError("expected a regular signing input")
            with open(args[0], "xb") as target:
                shutil.copyfileobj(source, target)
    elif action in ("publish", "publish-identical", "replace"):
        # Both directories were validated. Replacement is only for a private
        # unsettled close record under the operation guard.
        private_file(path)
        durable(path)
        if action == "replace":
            private_file(Path(args[0]))
            os.replace(path, args[0])
        else:
            try:
                os.link(path, args[0], follow_symlinks=False)
            except FileExistsError:
                if action != "publish-identical":
                    raise
                target = Path(args[0])
                private_file(target)
                if path.read_bytes() != target.read_bytes():
                    raise ValueError(f"conflicting signing file {target}")
        durable(Path(args[0]).parent)
except (OSError, ValueError) as error:
    sys.exit(f"REFUSED: {error}")
PY
}

hold_sha() {
  local digest
  digest="$(shasum -a 256 < "$1" | cut -c1-64)" && [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || return 3
  printf '%s' "$digest"
}

# Code 4 only for an exact, authoritative no-match: a blank listing, mixed output or failed copy never proves absence.
hold_generation() {
  local uri="$1" listed generation rc=0 error="$VM_JOURNAL/signing-list-error"
  HOLD_OBJECT_GENERATION=""
  listed="$(g storage ls "$uri" 2>"$error")" || rc=$?
  if [[ "$rc" == 1 && -z "$listed" &&
        "$(cat "$error")" == 'ERROR: (gcloud.storage.ls) One or more URLs matched no objects.' ]]; then return 4; fi
  if [[ "$rc" != 0 || "$listed" != "$uri" || -s "$error" ]]; then
    vm_refuse "could not establish the live object at $uri: ${listed:-$(cat "$error")}"; return 3
  fi
  generation="$(g storage objects describe "$uri" --format='value(generation)')" || return 3
  [[ "$generation" =~ ^[1-9][0-9]*$ ]] || return 3
  HOLD_OBJECT_GENERATION="$generation"
}

# `poll` (third argument): an object replaced during the read returns 5 quietly, for a caller that waits on it.
hold_download() {
  local uri="$1" file="$2" mode="${3:-}" pinned again rc=0
  hold_generation "$uri" || rc=$?
  (( rc == 0 )) || return "$rc"
  pinned="$HOLD_OBJECT_GENERATION"
  rm -f -- "$file" || return 3
  if ! g storage cp --quiet "$uri#$pinned" "$file"; then  # no noncurrent generations: a replacement fails the copy
    again="$(g storage objects describe "$uri" --format='value(generation)' 2>/dev/null)" || again=""
    [[ "$mode" == poll && "$again" =~ ^[1-9][0-9]*$ && "$again" != "$pinned" ]] && HOLD_REPLACED_BY="$again" &&
      return 5 || return 3; fi
  [[ -f "$file" && ! -L "$file" ]] || return 3
  again="$(g storage objects describe "$uri" --format='value(generation)')" || return 3
  [[ "$again" == "$pinned" ]] || { [[ "$mode" == poll && "$again" =~ ^[1-9][0-9]*$ ]] && HOLD_REPLACED_BY="$again" && return 5
    vm_refuse "the live generation of $uri changed during its read."; return 3; }
  chmod 600 "$file" || return 3
}

hold_download_version() {
  local uri="$1" file="$2" listed actual rc=0 error="$VM_JOURNAL/signing-list-error"
  listed="$(g storage ls --all-versions "$uri" 2>"$error")" || rc=$?
  if [[ "$rc" == 1 && -z "$listed" &&
        "$(cat "$error")" == 'ERROR: (gcloud.storage.ls) One or more URLs matched no objects.' ]]; then return 4; fi
  [[ "$rc" == 0 && "$listed" == "$uri" && ! -s "$error" ]] || return 3
  actual="$(g storage objects describe "$uri" --format='value(generation)')" || return 3
  [[ "$actual" == "${uri##*#}" ]] && g storage cp --quiet "$uri" "$file" &&
    [[ -f "$file" && ! -L "$file" ]] && chmod 600 "$file" || return 3
}

hold_certificate_generation() {
  local uri="$1" raw error="$VM_JOURNAL/certificate-describe-error"
  raw="$(g storage objects describe "$uri" --format=json 2>"$error")" && [[ ! -s "$error" ]] || return 3
  python3 -IB - "$ROOT/scripts/angelo" "$uri" "$raw" <<'PY'
import json
import re
import sys

scripts, uri, raw = sys.argv[1:]
sys.path.insert(0, scripts)
from gcp_windows_signing_request import unique

base, _, pin = uri.partition("#")
bucket, name = base.removeprefix("gs://").split("/", 1)
try:
    obj = json.loads(raw, object_pairs_hook=unique)
    generation = str(obj["generation"])
    if (not re.fullmatch(r"[1-9][0-9]{0,18}", generation) or (pin and pin != generation)
            or (obj["bucket"], obj["name"], obj["storage_url"]) != (bucket, name, f"{base}#{generation}")):
        raise ValueError(f"storage described a different object at {uri}")
    print(generation)
except (KeyError, TypeError, ValueError) as error:
    sys.exit(f"REFUSED: certificate generation: {error}")
PY
}

hold_json() {
  python3 -I - "$@" <<'PY'
import json
from pathlib import Path
import re
import sys

action, file, commit, *expected = sys.argv[1:]

def unique(rows):
    values = dict(rows)
    if len(values) != len(rows):
        raise ValueError("duplicate witness keys")
    return values

def sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)

try:
    doc = json.loads(Path(file).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if action != "bp" and doc["commit"] != commit:
        raise ValueError("commit differs")
    if action == "manifest":
        name, digest = doc["msi"]["name"], doc["msi"]["sha256"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.msi", name) or not sha(digest):
            raise ValueError("unsafe frozen MSI name or digest")
        print(name, digest, sep="|")
    if action == "repack":
        gated, payload, name = expected
        digest = doc["repacked_msi_sha256"]
        if ([doc[key] for key in ("frozen_msi_sha256", "signer_list_sha256", "repacked_msi", "mode")]
                != [gated, payload, name, "all"] or not sha(digest)):
            raise ValueError("repack does not bind the full payload manifest and gated MSI")
        print(digest)
    if action == "verify":
        if [doc["unsigned_msi_sha256"], doc["signed_msi_sha256"]] != expected:
            raise ValueError("verify does not bind the gated and signed MSI digests")
    if action == "bp":
        name, signed = expected
        if ([doc[key] for key in ("kind", "installer", "sha256")]
                != ["angelo-builder-paths", name, signed]
                or type(doc["hits"]) is not int or doc["hits"] != 0
                or type(doc["files"]) is not int or doc["files"] <= 0 or not sha(doc["allow_sha256"])):
            raise ValueError("builder-paths receipt does not prove a clean scan for the signed MSI")
except (OSError, KeyError, TypeError, ValueError) as error:
    sys.exit(f"REFUSED: {Path(file).name}: {error}")
PY
}

hold_manifest() {
  local manifest="$VM_JOURNAL/frozen-manifest.json" fields
  hold_download "$HOLD_FROZEN/manifest.json" "$manifest" || return 3
  HOLD_MANIFEST_GENERATION="$HOLD_OBJECT_GENERATION"
  fields="$(hold_json manifest "$manifest" "$GCP_WAIT_COMMIT")" || return 3
  IFS='|' read -r HOLD_MSI HOLD_FROZEN_GATED <<< "$fields"
  [[ -z "$HOLD_GATED" || "$HOLD_GATED" == "$HOLD_FROZEN_GATED" ]] ||
    { vm_refuse "the frozen manifest and the request's gated MSI digest differ."; return 3; }
}

hold_ties() {
  local pair key value seen="," metadata="" gated="$HOLD_GATED" payload="$HOLD_PAYLOAD" signed="$HOLD_SIGNED" previous
  hold_manifest || return 3
  for pair in "$@"; do
    key="${pair%%=*}"; value="${pair#*=}"
    [[ "$value" =~ ^[0-9a-f]{64}$ && "$seen" != *",$key,"* ]] || return 3
    case "$key" in
      "$HOLD_GATED_KEY") [[ "$value" == "$HOLD_FROZEN_GATED" ]] || return 3; previous="$gated"; gated="$value" ;;
      "$HOLD_PAYLOAD_KEY") previous="$payload"; payload="$value" ;;
      "$HOLD_SIGNED_KEY") previous="$signed"; signed="$value" ;;
      *) vm_refuse "metadata field $key is outside the signing ties."; return 3 ;;
    esac
    [[ -z "$previous" || "$previous" == "$value" ]] ||
      { vm_refuse "an established signing tie cannot change ($key)."; return 3; }
    seen+="$key,"
    if [[ -z "$previous" ]]; then metadata="${metadata:+$metadata,}$pair"; fi
  done
  [[ -n "$metadata" ]] || return 0
  if [[ "$signed" != "$HOLD_SIGNED" ]]; then
    local copy="$VM_JOURNAL/signed-for-tie.msi"
    if hold_transfer_bound; then
      HOLD_SIGNED="$signed" hold_transfer tie || return 3
    else
      hold_download "$HOLD_FROZEN/signed/$HOLD_MSI" "$copy" && [[ "$(hold_sha "$copy")" == "$signed" ]] ||
        { vm_refuse "the signed MSI tie does not match the live signed bytes."; return 3; }
    fi
  fi
  hold_running && vm_pending "set signing ties [$GCP_WAIT_LOCK]" || return 3
  g compute instances add-metadata "$NAME" --zone="$ZONE" --metadata="$metadata" >/dev/null || return 3
  hold_require_ready && [[ "$HOLD_GATED" == "$gated" && "$HOLD_PAYLOAD" == "$payload" && "$HOLD_SIGNED" == "$signed" ]] &&
    vm_confirm && hold_sealed_iam
}

hold_fetch() {
  local uri="$1" file="$2" copy="$VM_JOURNAL/fetch" rc=0 reservation="" artifact=0 canonical="${1%%#*}"
  if [[ "$uri" != "$canonical" ]]; then
    [[ "${uri#*#}" =~ ^[1-9][0-9]*$ ]] || return 3
  fi
  if [[ "$uri" != "$canonical" && "$file" == "$HOLD_DIR/.return."* ]]; then
    reservation="$(hold_local reservation "$file" "$HOLD_DIR")" || return 3
  else
    hold_local destination "$file" "$HOLD_DIR" || return 3
  fi
  hold_manifest || return 3
  case "$canonical" in
    "$HOLD_FROZEN/repacked/$HOLD_MSI"|"$HOLD_FROZEN/repacked/repack.json"|"$HOLD_FROZEN/repacked/light.log") ;;
    "$HOLD_FROZEN/signed/$HOLD_MSI"|"$HOLD_FROZEN/verify/verify.json"|"$HOLD_FROZEN/signed/$HOLD_MSI.signing.json") artifact=1 ;;
    "$HOLD_FROZEN/builder-paths/$HOLD_MSI.builder-paths.json")
      [[ "$uri" != "$canonical" ]] || hold_transfer_bound || return 3
      artifact=1 ;;
    *) vm_refuse "fetch path is outside this hold's Phase 2 artifacts."; return 3 ;;
  esac
  if [[ "$uri" != "$canonical" ]]; then
    hold_download_version "$uri" "$copy" || rc=$?
  elif (( artifact )) && hold_transfer_bound; then
    hold_generation "$uri" || rc=$?
    [[ "$rc" == 4 ]] || { vm_refuse "Studio artifact fetch requires its exact generation."; return 3; }
  else
    hold_download "$uri" "$copy" || rc=$?
  fi
  case "$rc" in
    0)
      hold_require_ready || return 3
      if [[ "$canonical" == "$HOLD_FROZEN/signed/$HOLD_MSI" && -n "$HOLD_SIGNED" ]]; then
        [[ "$(hold_sha "$copy")" == "$HOLD_SIGNED" ]] || return 3
      fi
      hold_sealed_iam || return 3
      if [[ -n "$reservation" ]]; then
        hold_local fulfill "$file" "$HOLD_DIR" "$reservation" "$copy" || return 3
      else
        hold_local destination "$file" "$HOLD_DIR" && hold_local publish "$copy" "$file" || return 3
      fi ;;
    4) hold_require_ready || return 3; return 4 ;;
    *) return 3 ;;
  esac
}

hold_put() {
  local mode="$1" file="$2" uri="$3" copy="$VM_JOURNAL/upload" actual rc=0
  hold_manifest || return 3
  case "$mode:$uri" in
    "put-identical:$HOLD_FROZEN/signed-payload.json"|"put-identical:$HOLD_FROZEN/signed-payload.zip"| \
    "put-identical:$HOLD_FROZEN/certificate.cer"|"put-new:$HOLD_FROZEN/signed/$HOLD_MSI") ;;
    *) vm_refuse "upload mode or path is outside this hold's Phase 2 inputs."; return 3 ;;
  esac
  hold_local copy "$file" "$copy" || return 3
  actual="$(hold_sha "$copy")" || return 3
  [[ -n "$HOLD_GATED" && -n "$HOLD_PAYLOAD" ]] || return 3
  if [[ "$uri" == "$HOLD_FROZEN/signed-payload.json" && "$actual" != "$HOLD_PAYLOAD" ]]; then
    vm_refuse "signed-payload.json differs from the established manifest digest."; return 3
  fi
  if [[ "$uri" == "$HOLD_FROZEN/signed/$HOLD_MSI" && -n "$HOLD_SIGNED" && "$actual" != "$HOLD_SIGNED" ]]; then
    vm_refuse "signed MSI bytes differ from the established digest."; return 3
  fi
  hold_generation "$uri" || rc=$?
  case "$rc" in
    0)
      [[ "$mode" == put-identical ]] || { vm_refuse "$uri already exists (create-only)."; return 3; }
      local pinned="$HOLD_OBJECT_GENERATION"
      hold_download "$uri" "$VM_JOURNAL/existing" && [[ "$HOLD_OBJECT_GENERATION" == "$pinned" ]] &&
        [[ "$(hold_sha "$VM_JOURNAL/existing")" == "$actual" ]] && hold_require_ready ||
        { vm_refuse "existing bytes or generation do not match $uri."; return 3; }
      hold_sealed_iam
      return ;;
    4) ;;
    *) return 3 ;;
  esac
  hold_create_upload "$uri" "$copy" "$VM_JOURNAL/upload-readback" "$actual" &&
    hold_require_ready && hold_sealed_iam || return 3
}

# Preserve each result as soon as it is available, even on failure.
# Rendered holds publish the consumption sidecar after the exact input delete.
# A pre-drain hold still uses its original log and exit pair.
hold_queue() {
  local file="$1" label="$2" deadline="$3" token name uri log object rc log_rc exit_rc log_generation="" exit_generation=""
  local consumed="" consumed_generation="" consumed_rc
  token="$(vm_new_id)" || return 3
  name="$(vm_lock_slug)-$label-$token"
  HOLD_COMMAND_DIR="$(mktemp -d "$HOLD_DIR/signing-$label.XXXXXXXX")" || return 3
  HOLD_COMMAND_LOG="$HOLD_COMMAND_DIR/cmd-cmd-$name.log"
  log="gs://$BUCKET/cmd-out/${HOLD_COMMAND_LOG##*/}"
  uri="gs://$BUCKET/cmd/$name.ps1"
  hold_local copy "$file" "$HOLD_COMMAND_DIR/$name.ps1" || return 3
  printf '%s\n' "$uri" "$log" "$log.exit" > "$HOLD_COMMAND_DIR/objects" || return 3
  printf 'Signing %s queue evidence: %s\n' "$label" "$HOLD_COMMAND_DIR"
  if [[ -e "$HOLD_DIR/signing-drain-v1" ]]; then consumed="$log.consumed"; fi
  for object in "$uri" "$log" "$log.exit" ${consumed:+"$consumed"}; do
    rc=0; hold_generation "$object" || rc=$?
    [[ "$rc" == 4 ]] || return 3
  done
  hold_running && vm_pending "queue signing $label at $uri" || return 3
  if ! g storage cp --quiet --if-generation-match=0 "$HOLD_COMMAND_DIR/$name.ps1" "$uri"; then
    # A lost submission reply can leave guest output. Save what is already
    # readable, and leave the operation guarded for reconciliation.
    hold_download "$log" "$HOLD_COMMAND_LOG" || true
    hold_download "$log.exit" "$HOLD_COMMAND_LOG.exit" || true
    return 3
  fi
  # Continue holding the guard until the guest outcome can be tied to this
  # submission. A timeout or a lost reply must not trigger a second command.
  while :; do
    log_rc=0; exit_rc=0; consumed_rc=0
    if [[ -z "$log_generation" ]]; then
      hold_download "$log" "$HOLD_COMMAND_LOG" || log_rc=$?
      if (( log_rc == 0 )); then log_generation="$HOLD_OBJECT_GENERATION"; fi
    fi
    if [[ -z "$exit_generation" ]]; then
      hold_download "$log.exit" "$HOLD_COMMAND_LOG.exit" || exit_rc=$?
      if (( exit_rc == 0 )); then exit_generation="$HOLD_OBJECT_GENERATION"; fi
    fi
    if [[ -n "$consumed" && -z "$consumed_generation" ]]; then
      hold_download "$consumed" "$HOLD_COMMAND_LOG.consumed" || consumed_rc=$?
      if (( consumed_rc == 0 )); then consumed_generation="$HOLD_OBJECT_GENERATION"; fi
    fi
    [[ "$log_rc" != 3 && "$exit_rc" != 3 && "$consumed_rc" != 3 ]] || return 3
    if [[ -n "$log_generation" && -n "$exit_generation" && ( -z "$consumed" || -n "$consumed_generation" ) ]]; then break; fi
    if ! hold_running || (( SECONDS >= deadline )); then
      vm_refuse "the exact $label queue result is incomplete. Evidence: $HOLD_COMMAND_DIR"; return 3
    fi
    sleep "${ANGELO_GCP_POLL_SECONDS:-15}"
  done
  hold_generation "$log" && [[ "$HOLD_OBJECT_GENERATION" == "$log_generation" ]] &&
    hold_generation "$log.exit" && [[ "$HOLD_OBJECT_GENERATION" == "$exit_generation" ]] || return 3
  if [[ -n "$consumed" ]]; then
    hold_generation "$consumed" && [[ "$HOLD_OBJECT_GENERATION" == "$consumed_generation" ]] &&
      cmp -s "$HOLD_COMMAND_LOG.exit" "$HOLD_COMMAND_LOG.consumed" || return 3
  fi
  rc=0; hold_generation "$uri" || rc=$?
  [[ "$rc" == 4 ]] || return 3
  printf '%s %s\n%s %s\n' "$log_generation" "$log" "$exit_generation" "$log.exit" > "$HOLD_COMMAND_DIR/generations" &&
    vm_confirm || return 3
  python3 -I - "$HOLD_COMMAND_LOG.exit" <<'PY' || return 3
from pathlib import Path
import sys

raw = Path(sys.argv[1]).read_bytes()
if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
    raw = raw.decode("utf-16").encode("ascii")
if raw not in (b"0", b"0\n", b"0\r\n"):
    sys.exit("REFUSED: the exact queue exit object is not zero")
PY
}

hold_pass() {
  python3 -I - "$HOLD_COMMAND_LOG" "$@" <<'PY'
from pathlib import Path
import re
import sys

raw = Path(sys.argv[1]).read_bytes()
encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
lines = [re.sub(r"^\[[0-9]{2}:[0-9]{2}:[0-9]{2}\] ", "", line)
         for line in raw.decode(encoding, errors="replace").splitlines()]
passes = [line for line in lines if line.startswith("PASS ")]
pattern = re.escape(sys.argv[2])
builder_paths = len(sys.argv) == 4 and sys.argv[3] == "bp"
if builder_paths:
    pattern += r"#([1-9][0-9]*) sha256 ([0-9a-f]{64})"
match = re.fullmatch(pattern, passes[0]) if len(passes) == 1 else None
if (not match
        or any(line.startswith(("FAIL ", "FAIL:", "TIMED OUT ", "NOT RUN:")) for line in lines)):
    sys.exit(f"REFUSED: no unique matching PASS witness in {sys.argv[1]}")
print("|".join(match.groups()) if builder_paths else passes[0])
PY
}

hold_builder_paths() {
  local signed="$1" destination="$2" uri="$3" proof="$HOLD_COMMAND_DIR/${3##*/}" witness generation digest
  local gated="$4" payload="$5" manifest_generation="$6"
  witness="$(hold_pass "PASS bp: $HOLD_MSI $signed receipt -> $uri" bp)" || return 3
  IFS='|' read -r generation digest <<< "$witness"
  hold_download "$uri" "$proof" && [[ "$HOLD_OBJECT_GENERATION" == "$generation" && "$(hold_sha "$proof")" == "$digest" ]] &&
    hold_json bp "$proof" "$GCP_WAIT_COMMIT" "$HOLD_MSI" "$signed" &&
    hold_require_ready && [[ "$HOLD_GATED" == "$gated" && "$HOLD_PAYLOAD" == "$payload" && "$HOLD_SIGNED" == "$signed" ]] &&
    hold_generation "$HOLD_FROZEN/manifest.json" && [[ "$HOLD_OBJECT_GENERATION" == "$manifest_generation" ]] &&
    hold_generation "$uri" && [[ "$HOLD_OBJECT_GENERATION" == "$generation" ]] && hold_sealed_iam &&
    printf '%s %s %s\n' "$generation" "$digest" "$uri" > "$HOLD_COMMAND_DIR/result-generation" &&
    hold_local destination "$destination" "$HOLD_DIR" && hold_local publish "$proof" "$destination" || return 3
  printf 'PASS bp: %s %s receipt -> %s#%s sha256 %s\n' "$HOLD_MSI" "$signed" "$uri" "$generation" "$digest"
}

hold_run() {
  local file="$1" label="$2" destination="${3:-}" digest proof pass rc=0 bp_uri
  case "$label:${file##*/}:$#" in
    repack:repack_signed.ps1:2|verify:verify_signed.ps1:2|rec:rec_signed.ps1:2|bp:bp_signed.ps1:3) ;;
    *) vm_refuse "expected a Phase 2 script and its matching label."; return 3 ;;
  esac
  hold_manifest && [[ -n "$HOLD_GATED" && -n "$HOLD_PAYLOAD" ]] || return 3
  if [[ "$label" != repack && -z "$HOLD_SIGNED" ]]; then
    vm_refuse "this command requires the signed MSI digest."; return 3
  fi
  local gated="$HOLD_GATED" payload="$HOLD_PAYLOAD" signed="$HOLD_SIGNED"
  if [[ "$label" == bp ]]; then
    bp_uri="$HOLD_FROZEN/builder-paths/$HOLD_MSI.builder-paths.json"
    hold_local destination "$destination" "$HOLD_DIR" || return 3
    hold_generation "$bp_uri" || rc=$?
    [[ "$rc" == 4 ]] || { vm_refuse "builder-paths needs an absent receipt before dispatch."; return 3; }
  fi
  hold_queue "$file" "$label" "$((SECONDS + HOLD_SECONDS))" || return 3
  hold_sealed_iam && hold_require_ready &&
    [[ "$HOLD_GATED" == "$gated" && "$HOLD_PAYLOAD" == "$payload" && "$HOLD_SIGNED" == "$signed" ]] ||
    return 3
  case "$label" in
    repack)
      proof="$HOLD_COMMAND_DIR/repack.json"
      hold_download "$HOLD_FROZEN/repacked/repack.json" "$proof" || return 3
      digest="$(hold_json repack "$proof" "$GCP_WAIT_COMMIT" "$gated" "$payload" "$HOLD_MSI")" || return 3
      pass="PASS repack: $HOLD_MSI $digest -> $HOLD_FROZEN/repacked/" ;;
    verify)
      proof="$HOLD_COMMAND_DIR/verify.json"
      hold_download "$HOLD_FROZEN/verify/verify.json" "$proof" &&
        hold_json verify "$proof" "$GCP_WAIT_COMMIT" "$gated" "$signed" || return 3
      pass="PASS verify: the signed MSI differs from the gated unsigned MSI by signatures alone" ;;
    bp) hold_builder_paths "$signed" "$destination" "$bp_uri" "$gated" "$payload" "$HOLD_MANIFEST_GENERATION"; return ;;
    rec) pass="PASS rec: $HOLD_MSI $signed signing record -> $HOLD_FROZEN/signed/$HOLD_MSI.signing.json" ;;
  esac
  hold_sealed_iam && hold_pass "$pass"
}
