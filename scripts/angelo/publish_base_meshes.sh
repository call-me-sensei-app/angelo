#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Publishes the optional Human Base Meshes to Cloudflare R2 (angelo-downloads), reading R2 credentials from macOS Keychain.
#
#   scripts/angelo/publish_base_meshes.sh --stage DIR
#   ANGELO_KEYCHAIN_SERVICE=<service> scripts/angelo/publish_base_meshes.sh --stage DIR --upload
set -euo pipefail
set +x   # Never trace: the trace would print credentials.

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
needs_credentials=0
for argument in "$@"; do
    case "$argument" in
        --upload) needs_credentials=1 ;;
        -h|--help) needs_credentials=0; break ;;
    esac
done

if [[ "$needs_credentials" == 1 ]]; then
    for name in R2_ACCOUNT_ID R2_DOWNLOADS_ACCESS_KEY_ID R2_DOWNLOADS_SECRET_ACCESS_KEY; do
        [[ -n "${!name:-}" ]] && continue
        if [[ -z "${ANGELO_KEYCHAIN_SERVICE:-}" ]]; then
            echo "publish_base_meshes.sh: $name is not set; set ANGELO_KEYCHAIN_SERVICE to the Keychain service that" \
                 "holds it" >&2
            exit 1
        fi
        if ! value="$(security find-generic-password -s "$ANGELO_KEYCHAIN_SERVICE" -a "$name" -w 2>/dev/null)"; then
            echo "publish_base_meshes.sh: no Keychain item for $name in service $ANGELO_KEYCHAIN_SERVICE" >&2
            exit 1
        fi
        export "$name=$value"
        unset value
    done
fi

exec python3 "$here/publish_base_meshes.py" "$@"
