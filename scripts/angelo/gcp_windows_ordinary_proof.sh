# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# ANGELO_GCP_ORDINARY_PROOF_INTERFACE=1
# ANGELO_GCP_ORDINARY_TERMINAL_SCHEMA=2

ordinary_committed_marker() {
  local commit="$1" path="$2" marker="$3"
  git --no-replace-objects -C "$ROOT" show "$commit:$path" | grep -Fx -- "$marker" >/dev/null
}

ordinary_redo_metadata() {
  local commit="$1" mode="${ANGELO_GCP_ORDINARY_PROOF:-}" candidate="${ANGELO_GCP_ORDINARY_CANDIDATE_COMMIT:-}"
  local hash="${ANGELO_GCP_ORDINARY_CANDIDATE_SHA256:-}" schema="${ANGELO_GCP_ORDINARY_TERMINAL_SCHEMA:-}"
  if [[ -n "$mode" ]]; then
    [[ -n "${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" && "${ANGELO_GCP_EXPECTED_SOURCE:-}" == "$commit" &&
       "$commit" =~ ^[0-9a-f]{40}$ && "$HOLD" =~ ^[1-9][0-9]*$ && "$STOP_WHEN_DONE" == 1 && -z "$RELEASE_SIGN" ]] ||
      { vm_refuse "ordinary proof needs an exact sender, receipt, owned hold and unsigned boot."; return 3; }
    case "$mode:$STAGES" in
      release:release) [[ -z "$candidate$hash" ]] || return 3; candidate="$commit"; hash=- ;;
      t4-desktop:gui|t4-system:none) [[ "$candidate" =~ ^[0-9a-f]{40}$ && "$hash" =~ ^[0-9a-f]{64}$ ]] || return 3 ;;
      *) vm_refuse "ordinary proof boot mode disagrees with the selected stages."; return 3 ;;
    esac
    ordinary_committed_marker "$commit" scripts/angelo/gcp_windows_ordinary_proof.sh '# ANGELO_GCP_ORDINARY_PROOF_INTERFACE=1' &&
      ordinary_committed_marker "$commit" scripts/angelo/windows_ordinary_proof.ps1 '# ANGELO_WINDOWS_ORDINARY_PROOF=1' ||
      { vm_refuse "sender does not advertise the committed ordinary proof capability."; return 3; }
    [[ "$schema" == 2 ]] &&
      ordinary_committed_marker "$commit" scripts/angelo/gcp_windows_ordinary_proof.sh '# ANGELO_GCP_ORDINARY_TERMINAL_SCHEMA=2' &&
      ordinary_committed_marker "$commit" scripts/angelo/windows_ordinary_proof.ps1 '# ANGELO_WINDOWS_ORDINARY_TERMINAL_SCHEMA=2' ||
      { vm_refuse "fresh ordinary proof requires separately negotiated terminal schema 2."; return 3; }
    vm_refuse "ordinary dispatch is held pending protected first-use and cached runtime custody, SYSTEM origin and controller authority."
    return 3
  fi
  [[ -z "$schema" ]] || { vm_refuse "ordinary terminal schema needs an ordinary boot mode."; return 3; }
  printf ',angelo-ordinary-proof=-,angelo-ordinary-terminal-schema=-,angelo-ordinary-command=-,angelo-ordinary-release=-,angelo-ordinary-finish=-'
}

require_legacy_command_queue() {
  local config
  config="$(g compute instances describe "$NAME" --zone="$ZONE" --format='value(metadata.items.angelo-ordinary-proof)')" || return 3
  [[ -z "$config" || "$config" == - ]] || vm_refuse "this boot requires the owned ordinary proof queue."
}

ordinary_proof() {
  shift # proof
  local authority_fd="" value transition="" commit instance
  if [[ "${1:-}" == --authority-fd ]]; then
    authority_fd="${2:-}"
    [[ "$authority_fd" =~ ^([3-9]|[1-9][0-9]+)$ ]] || { vm_refuse "invalid ordinary authority descriptor."; return 3; }
    shift 2
  fi
  local action="${1:-}" verifier="$ROOT/scripts/angelo/windows_ordinary_cli.py"
  case "$action:$#" in
    ready:1|execution:1|terminal:1|consumed:1|verify:1|archive:1|send:2|reconcile-send:1|release:1|ack:1) ;;
    *) echo 'usage: proof --authority-fd FD {ready|send FILE|reconcile-send|execution|release|terminal|ack|consumed|verify}; proof archive' >&2; return 2 ;;
  esac
  [[ -n "${ANGELO_GCP_OWNERSHIP_RECEIPT:-}" && -n "${ANGELO_GCP_EXPECTED_SOURCE:-}" ]] || return 3
  local -a binding=()
  if [[ "$action" == archive ]]; then
    [[ -z "$authority_fd" ]] || return 3
    commit="$ANGELO_GCP_EXPECTED_SOURCE"
    [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || return 3
  else
    [[ -n "$authority_fd" ]] || { vm_refuse "ordinary proof requires an explicitly provisioned authority."; return 3; }
    commit="$(sender_commit)" && same_commit_still "$commit" || return 3
    [[ -f "$verifier" && ! -L "$verifier" ]] &&
      git -C "$ROOT" cat-file -e "$commit:scripts/angelo/windows_ordinary_cli.py" || return 3
    python3 -IB "$verifier" --authority-preflight "$authority_fd" || return 3
  fi
  require_owned_wait || return 3
  [[ "$VM_LEASE_KIND" == receipt && "$GCP_WAIT_COMMIT" == "$commit" ]] || return 3
  instance="$VM_INSTANCE_ID"
  if [[ -n "$authority_fd" ]]; then binding=(--authority-fd "$authority_fd" "$instance"); fi
  case "$action" in
    send|reconcile-send) transition=command ;;
    release) transition=release ;;
    ack) transition=finish ;;
  esac
  value="$(python3 -IB "$verifier" "${binding[@]}" "$action" "$PROJECT" "$ZONE" "$NAME" "$BUCKET" \
    "$VM_LOCK_VALUE" "$VM_LEASE_GENERATION" "$GCP_WAIT_NONCE" "$commit" "${ANGELO_GCP_OWNERSHIP_RECEIPT%/*}/ordinary-proof-v1" \
    "${@:2}")" || return "$?"
  vm_lock_require "$VM_LOCK_VALUE" && bind_owned_wait || return 3
  if [[ "$action" == archive ]]; then
    printf '%s\n' "$value" >&2
    return 3
  elif [[ "$action" == verify ]]; then
    [[ "$VM_INSTANCE_ID" == "$instance" ]] && vm_off "$VM_STATUS" || return 3
  else
    [[ "$VM_INSTANCE_ID" == "$instance" && "$VM_STATUS" == RUNNING ]] || return 3
  fi
  if [[ -n "$transition" ]]; then
    local key="angelo-ordinary-$transition" current
    current="$(g compute instances describe "$NAME" --zone="$ZONE" --format="value(metadata.items.$key)")" || return 3
    if [[ "$current" != "$value" ]]; then
      [[ "$current" == - ]] || return 3
      vm_mutate "publish ordinary $transition for $GCP_WAIT_NONCE ($value)" compute instances add-metadata "$NAME" \
        --zone="$ZONE" --metadata="$key=$value" >&2 || return 3
    fi
    vm_lock_require "$VM_LOCK_VALUE" && bind_owned_wait && [[ "$VM_INSTANCE_ID" == "$instance" ]] &&
      [[ "$(g compute instances describe "$NAME" --zone="$ZONE" --format="value(metadata.items.$key)")" == "$value" ]] ||
      { vm_pending "reconcile ordinary $transition for $GCP_WAIT_NONCE ($value)"; return 3; }
  fi
  printf '%s\n' "$value"
}
