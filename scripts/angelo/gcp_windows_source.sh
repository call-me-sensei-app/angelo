# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# The source a Windows build machine receives (sourced by gcp_windows_validate.sh; needs ROOT, BUCKET and g): archives
# of HEAD through the private bucket, never a push. The machine extracts them with scripts/angelo/source_tree.py,
# which travels beside them, so every name arrives as its exact UTF-8 path (Windows tar.exe garbled non-ASCII names).
#
# Which commit the machine has is known only from the machine: input/confirmed-commit, which it writes after proving
# its tree is that commit (source_send.py). A delta is computed from that commit and nothing else; with none, the
# send is all of HEAD. The launcher writes input/pending-commit (what it is sending), never the machine's state:
# twice a marker the launcher wrote before the machine had the commit outlived a cut-off send, and the next send was
# an empty delta from it. Each send is its own folder, input/send-<nonce>/, finished by send.json, and the machine
# is told its nonce only once every file is up, so neither a cut-off send nor a later one can mix into it.
#
# Path lists are written with core.quotePath=false: a non-ASCII name travels as its UTF-8 bytes, not as git's octal
# escapes, which name no file (a deletion or a delta file with such a name was silently missed). git still quotes a
# name holding a quote, a backslash or a control character; no Windows file name can hold one. The delta archive's
# pathspecs are literal, so a name with *, ? or [ is that file, not a pattern.
#
# One send is one commit: the caller resolves HEAD once and every step below takes that commit, never HEAD again. A
# send that read HEAD at each step packed a commit made during it while send.json and the metadata named the one
# before (the 2026-10-20 11:18 send named bfcf73f4296 and packed 4416202f87d). The source helpers come from Git
# blobs, and the LFS archive is checked against the selected commit's pointers before it can be uploaded.

# Every Git LFS file of the sent commit travels as a real file (angelo-lfs.tar.gz) beside the archive of HEAD, whose
# LFS files are pointers: the build installs some, and the machine's native suites read others (Blender's tests/files).
# A pointer anywhere in the sent tree is refused, here and in the machine's proof: the count must be 0. 2.3.0 R3 sent
# only the folders the build installs, and test_blender_anim_layers_heldout read tests/files/animation as pointers.
SOURCE_TOOLS=(source_tree.py source_extract.py source_send.py shipped_sources.py windows_source_send.ps1 windows_native_call.ps1)

# Only the fixed, tracked guest helpers go into these private directories. Use blob bytes even if
# attributes, a checkout move or a working-tree edit would substitute different bytes at the path.
snapshot_windows_inputs() {
  local work="$1" commit="$2" purpose="$3" file entry path
  local files=()
  case "$purpose" in
    boot) files=(windows_cloud_bootstrap.ps1 windows_queue_loader.ps1 windows_command_queue.ps1) ;;
    queue) files=(windows_command_queue.ps1) ;;
    signing) files=(windows_cloud_bootstrap.ps1 windows_command_queue.ps1 gcp_windows_signing_queue.ps1 gcp_windows_signing_release.ps1) ;;
    source) files=("${SOURCE_TOOLS[@]}") ;;
    *) return 1 ;;
  esac
  mkdir -m 700 "$work" || return 1
  for file in "${files[@]}"; do
    path="scripts/angelo/$file"
    entry="$(git -C "$ROOT" ls-tree "$commit" -- "$path")" || return 1
    if [[ -z "$entry" ]]; then
      # Old unpinned tooling may have no queue. A reviewed boot pin needs both tracked blobs.
      if [[ "$purpose" != boot || -z "${ANGELO_GCP_EXPECTED_SOURCE+x}" ]]; then
        case "$file" in windows_queue_loader.ps1|windows_command_queue.ps1) continue ;; esac
      fi
    fi
    [[ "$entry" =~ ^100(644|755)\ blob\  ]] || { echo "Missing regular Git blob $commit:$path" >&2; return 1; }
    git -C "$ROOT" cat-file blob "$commit:$path" > "$work/$file" || return 1
  done
}

# Publish the fixed queue inputs staged from the same commit as the boot.
publish_tools() {
  local tmp="$1" commit="$2"
  [[ -f "$tmp/windows_command_queue.ps1" ]] || { echo "No queue tool in $commit: none published." >&2; return 0; }
  python3 -I -c 'import hashlib, json, sys
print(json.dumps({"windows_command_queue.ps1": {"sha256": hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest(),
                                                "commit": sys.argv[2]}}))' "$tmp/windows_command_queue.ps1" "$commit" > "$tmp/manifest.json" || return 1
  vm_mutate "publish queue tool" storage cp --quiet "$tmp/windows_command_queue.ps1" "$tmp/manifest.json" "gs://$BUCKET/tools/"
}

queue_boot_digest() {
  if [[ -f "$1/windows_command_queue.ps1" ]]; then shasum -a 256 "$1/windows_command_queue.ps1" | awk '{print $1}'; fi
}

tools() {
  local commit tmp
  commit="$(sender_commit)" || return 3
  vm_publication queue "$commit" || return 3
  tmp="$VM_JOURNAL/source"
  snapshot_windows_inputs "$tmp" "$commit" queue && publish_tools "$tmp" "$commit" || return 3
  echo "published the queue tool to gs://$BUCKET/tools/ for boot commit $commit"
}

# Keep the predecessor's source available through a replacement. Retire only older sender
# directories with the exact nonce format, leaving legacy and unrelated input paths alone.
prune_source_sends() {
  local predecessor="$1" prefix="gs://$BUCKET/input/" listed entry folder
  listed="$(vm_storage_optional ls "$prefix")" || return 3
  while IFS= read -r entry; do
    folder="${entry#"$prefix"}"
    if [[ "$entry" == "$prefix"* && "$folder" =~ ^send-[0-9]+-[0-9]+-[0-9a-f]{32}/$ &&
          "$folder" != "send-$predecessor/" ]]; then
      vm_remove_optional -r "$entry" || return 3
    fi
  done <<< "$listed"
}

# Refuse to send any Git LFS pointer (the count must be 0): run 'git lfs checkout' (local objects) first.
need_real_files() {
  # Every git lfs ls-files row of the checkout checked against the selected commit's own Git LFS inventory, then every
  # expected file's bytes on disk (git lfs's "*" is not trusted): a dry run stops here, so it must never report
  # "0 pointers" wrongly (reviews d331f437af0, 206c81e33a4). The count of pointers must be 0.
  (cd "$ROOT" && python3 -I -B - "$ROOT/scripts/angelo" "${1:-HEAD}" <<'PY') || exit 1
import subprocess
import sys
sys.path.insert(0, sys.argv[1])
import shipped_sources
listed = subprocess.run(['git', 'lfs', 'ls-files', '--long', sys.argv[2]], capture_output=True, text=True)
if listed.returncode != 0:
    sys.exit('git lfs ls-files failed: ' + listed.stderr.strip()[:300])
try:
    rows = shipped_sources.lfs_rows(listed.stdout, shipped_sources.lfs_inventory('.', sys.argv[2]))
except ValueError as error:
    sys.exit(f'Git LFS inventory of the checkout: {error}')
pointers = []
for path in sorted(rows):
    try:
        with open(path, 'rb') as stream:
            if shipped_sources.is_lfs_pointer(stream.read(1024)):
                pointers.append(path)
    except OSError as error:
        sys.exit(f'cannot read the Git LFS file {path}: {error}')
if pointers:
    count = f'{len(pointers)} of {len(rows)}; the sent tree must hold 0'
    sys.exit(f'Git LFS pointers in place of files the build ships or its native suites read ({count}); '
             'run git lfs checkout (from the local cache) first:\n' + '\n'.join('  ' + path for path in pointers))
print(f'Git LFS: {len(rows)} file(s) in the checkout, 0 pointers')
PY
}

# The commit the machine last proved its tree to be (it alone writes input/confirmed-commit), when this checkout has
# it; empty otherwise, which makes the next send all of HEAD.
confirmed_commit() {
  local sha
  sha="$(g storage cat "gs://$BUCKET/input/confirmed-commit" 2>/dev/null | tr -d '[:space:]' || true)"
  if [[ "$sha" =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] && git cat-file -e "$sha^{commit}" 2>/dev/null; then echo "$sha"; fi
}

# Into folder $1: angelo-src.tar.gz (all of HEAD, LFS files as pointers), angelo-lfs.tar.gz (every Git LFS file of the
# commit, real) and angelo-lfs-real.txt, their list: the machine's proof, which reads the commit's Git LFS files from
# the commit itself, fails while any is a pointer (git status cannot tell, the LFS clean filter passes one unchanged). The machine applies the large-file
# archive with every send and writes only what differs, so no digest decides whether a renamed or re-moded file
# arrives real.
pack_head() {
  git archive --format=tar.gz -o "$1/angelo-src.tar.gz" "$2"
  pack_lfs "$1" "$2"
}
pack_lfs() {
  local work="$1" commit="$2"
  git lfs ls-files --long "$commit" > "$work/lfs-pointers" || { echo "git lfs ls-files failed for $commit" >&2; return 1; }
  # One validated inventory: the commit's own Git LFS pointer blobs (path -> oid), which every git lfs ls-files row must
  # match exactly; it writes the list of files to send real and what each must hash to (review 70bf63007ee MUST).
  python3 -I -B - "$work" "$commit" "$(git rev-parse --show-toplevel)/scripts/angelo" <<'PY' || return 1
import json
from pathlib import Path
import sys

work, commit = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, sys.argv[3])
import shipped_sources

try:
    expected = shipped_sources.lfs_inventory('.', commit)
except ValueError as error:
    sys.exit(f'Git LFS inventory of {commit}: {error}')
try:
    shipped_sources.lfs_rows((work / 'lfs-pointers').read_text(encoding='utf-8'), expected)
except ValueError as error:
    sys.exit(str(error))
if any('\n' in path or '\r' in path for path in expected):
    sys.exit('a Git LFS path with a line break cannot be listed for the machine')
(work / 'angelo-lfs-real.txt').write_text(''.join(path + '\n' for path in sorted(expected)), encoding='utf-8')
(work / 'lfs-expected.json').write_text(json.dumps(expected, sort_keys=True), encoding='utf-8')
PY
  tar -czf "$work/angelo-lfs.tar.gz" -T "$work/angelo-lfs-real.txt"
  python3 -I - "$work" <<'PY'
import hashlib
import json
from pathlib import Path
import sys
import tarfile

work = Path(sys.argv[1])
remaining = json.loads((work / 'lfs-expected.json').read_text(encoding='utf-8'))
with tarfile.open(work / 'angelo-lfs.tar.gz', 'r|gz') as archive:
    for entry in archive:
        expected = remaining.pop(entry.name, None)
        if not expected or not entry.isfile():
            sys.exit(f'Unexpected LFS archive entry: {entry.name}')
        digest = hashlib.sha256()
        with archive.extractfile(entry) as stream:
            for block in iter(lambda: stream.read(8 << 20), b''):
                digest.update(block)
        if digest.hexdigest() != expected:
            sys.exit(f'LFS archive bytes do not match the selected commit: {entry.name}')
if remaining:
    sys.exit('The LFS archive is missing files from the selected commit: %s' % ', '.join(sorted(remaining)[:5]))
print('Git LFS: %d file(s) travel real, each matching its oid; pointers in the sent tree: 0'
      % len(json.loads((work / 'lfs-expected.json').read_text(encoding='utf-8'))))
PY
}

# What changed from commit $1 to the sent commit $3, into folder $2: changed and angelo-deleted.txt. Every changed path
# travels, a large file as its pointer (the machine's index holds pointers; the large-file archive brings the real ones).
delta_lists() {
  local base="$1" work="$2" commit="$3"
  git -c core.quotePath=false diff --no-renames --name-only --diff-filter=ACMRT "$base" "$commit" > "$work/changed"
  git -c core.quotePath=false diff --no-renames --name-only --diff-filter=D "$base" "$commit" > "$work/angelo-deleted.txt"
  if [[ ! -s "$work/changed" && ! -s "$work/angelo-deleted.txt" ]] &&
     [[ "$(git rev-parse "$base^{tree}")" != "$(git rev-parse "$commit^{tree}")" ]]; then
    echo "The delta from $base is empty although its tree differs from HEAD's: not sending it." >&2; return 1
  fi
}

# Folder $1's angelo-delta.tar.gz: the files delta_lists listed in $1/changed, as the sent commit $2 holds them.
pack_delta() {
  local work="$1" commit="$2" files=() f
  : > "$work/angelo-delta.tar"
  if [[ -s "$work/changed" ]]; then
    while IFS= read -r f; do files+=("$f"); done < "$work/changed"
    git --literal-pathspecs archive --format=tar -o "$work/angelo-delta.tar" "$commit" -- "${files[@]}"
  fi
  gzip -f "$work/angelo-delta.tar"
}

# Folder $1's angelo-commit.pack: the sent commit $3's object and the objects of its tree the machine lacks (no
# history): all of them, or for a delta only those not in confirmed commit $2's tree, which the machine holds.
pack_commit() {
  local work="$1" base="${2:-}" commit="$3"
  git rev-list --objects "$commit^{tree}" | cut -d' ' -f1 | LC_ALL=C sort -u > "$work/objects"
  if [[ -n "$base" ]]; then
    git rev-list --objects "$base^{tree}" | cut -d' ' -f1 | LC_ALL=C sort -u > "$work/objects.base"
    LC_ALL=C comm -23 "$work/objects" "$work/objects.base" > "$work/objects.new"
    mv "$work/objects.new" "$work/objects"
  fi
  { echo "$commit"; cat "$work/objects"; } | git pack-objects --stdout -q > "$work/angelo-commit.pack"
}

# ANGELO_GCP_EXPECTED_SOURCE_INTERFACE=1
sender_commit() {
  local observed expected="${ANGELO_GCP_EXPECTED_SOURCE:-}"
  observed="$(git -C "$ROOT" rev-parse --verify 'HEAD^{commit}')" || return 3
  if [[ -n "${ANGELO_GCP_EXPECTED_SOURCE+x}" ]]; then
    [[ "$expected" =~ ^[0-9a-f]{40}$ && "$observed" == "$expected" ]] || {
      echo "REFUSED: the sender is not at the expected full cut commit." >&2
      return 3
    }
  fi
  printf '%s\n' "$observed"
}

# The branch is a build-info label. Use it only when that ref names the selected commit.
sender_branch() {
  local ref
  if ref="$(git symbolic-ref --quiet HEAD)" && [[ "$ref" == refs/heads/* ]] &&
     [[ "$(git rev-parse --verify "$ref^{commit}")" == "$1" ]]; then
    printf '%s\n' "${ref#refs/heads/}"
  else
    printf 'HEAD\n'
  fi
}

# Keep the caller's selection and its clean-checkout requirement through staging. The blob and
# LFS checks still bind the outgoing bytes if a checkout edit races past this check.
same_commit_still() {
  local now status
  now="$(sender_commit)" || return 3
  [[ "$now" == "$1" ]] || { echo "HEAD moved from $1 to $now during the send: not sending it; send again." >&2; return 1; }
  status="$(git -C "$ROOT" status --porcelain --untracked-files=no)" || return 3
  [[ -z "$status" ]] ||
    { echo "A tracked file changed during the send of $1: not sending it; commit, then send again." >&2; return 1; }
}

# Send commit $4 (the caller's one reading of HEAD, which its metadata names too) as input/send-$2/, a delta from
# confirmed commit $3 (empty: all of it), staging in folder $1. Every file goes up before send.json; the caller tells
# the machine the nonce only after this returns. Call it as a plain command: the caller's set -e stops the send at
# any failed step, and an || or if around the call would turn that off inside it.
send_source() {
  local work="$1" nonce="$2" base="$3" head="$4" mode files branch file tools=() prefix="gs://$BUCKET/input/send-$2"
  [[ "$head" =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || { echo "send_source needs the full commit it sends." >&2; exit 1; }
  same_commit_still "$head"
  vm_journal "prepare source $head/$nonce for $PROJECT/$ZONE/$NAME (gs://$BUCKET)"
  need_real_files "$head"   # every send: up, redo (release-build, bench) and sync; the commit it sends (review 0959b77eebd)
  # A tracked symbolic link, or two paths differing only in letter case, could never be made exact on the machine.
  snapshot_windows_inputs "$work/helpers" "$head" source
  python3 -I -B "$work/helpers/source_tree.py" sendable --tree "$ROOT" --rev "$head"
  for file in "${SOURCE_TOOLS[@]}"; do tools+=("$work/helpers/$file"); done
  branch="$(sender_branch "$head" | sed 's/\\/\\\\/g; s/"/\\"/g')"
  printf '%s\n' "$head" > "$work/pending-commit"
  vm_mutate "publish pending source commit" storage cp --quiet "$work/pending-commit" "gs://$BUCKET/input/pending-commit"
  if [[ -n "$base" ]]; then
    mode=delta; delta_lists "$base" "$work" "$head"; pack_delta "$work" "$head"; pack_lfs "$work" "$head"
    files=("$work/angelo-delta.tar.gz" "$work/angelo-deleted.txt")
    echo "== delta $(git rev-parse --short "$base")..$(git rev-parse --short "$head") (the confirmed commit): $(wc -l < "$work/changed" | tr -d ' ') changed, $(wc -l < "$work/angelo-deleted.txt" | tr -d ' ') deleted"
  else
    mode=full; pack_head "$work" "$head"; files=("$work/angelo-src.tar.gz")
    echo "== all of HEAD ($(git rev-parse --short "$head")): no confirmed commit to send a delta from"
  fi
  pack_commit "$work" "$base" "$head"
  same_commit_still "$head"
  vm_mutate "upload source bundle" storage cp --quiet "${files[@]}" "$work/angelo-lfs.tar.gz" "$work/angelo-lfs-real.txt" "$work/angelo-commit.pack" \
    "${tools[@]}" "$prefix/"
  same_commit_still "$head"   # nothing names this send yet: no send.json, no nonce
  printf '{"commit": "%s", "mode": "%s", "base": "%s", "branch": "%s"}\n' "$head" "$mode" "$base" "$branch" > "$work/send.json"
  vm_mutate "publish source manifest" storage cp --quiet "$work/send.json" "$prefix/send.json"
}

# What changed since the confirmed commit, received by the machine's tree from a remote command (no restart, no build).
sync() {
  cd "$ROOT"
  [[ -z "$(git status --porcelain --untracked-files=no)" ]] || { echo "Commit first: the archive is HEAD." >&2; exit 1; }
  [[ -z "${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" ]] || { vm_refuse "sync would change the source commit of a receipt request."; exit 3; }
  local work base head_sha nonce token
  head_sha="$(sender_commit)" || exit 3
  vm_continue_or_take "$head_sha" || exit 3
  work="$VM_JOURNAL/source"; mkdir "$work"
  token="$(vm_new_id)" || exit 3
  nonce="$(date +%s)-$$-$token"
  base="$(confirmed_commit)"
  [[ -n "$base" ]] || { echo "The machine has confirmed no commit this checkout has; use redo (all of HEAD)." >&2; exit 1; }
  send_source "$work" "$nonce" "$base" "$head_sha"
  cat > "$work/sync.ps1" <<PS1
\$ErrorActionPreference = "Stop"
\$gcloud = @("C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd", "C:\Program Files\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd") | Where-Object { Test-Path \$_ } | Select-Object -First 1
\$folder = "C:\angelo\download\send-$nonce"
Remove-Item \$folder -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force \$folder | Out-Null
& \$gcloud storage cp --quiet --recursive "gs://$BUCKET/input/send-$nonce/*" \$folder
. (Join-Path \$folder "windows_source_send.ps1")
Receive-Send \$folder "C:\angelo\src" \$gcloud "$BUCKET" "$head_sha"
"synced $base..$head_sha"
PS1
  # The boot metadata stays with the boot. Receive-Send records the synchronized commit in sent.commit.
  send send "$work/sync.ps1"
  rm -rf "$work"
}
