# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# A bench request's named inputs (sourced by gcp_windows_validate.sh's bench stage; needs BUCKET and EXTRA_META): each
# is validated and written to the machine's metadata on every send, empty when unset, so an earlier send's never
# carries over. A refused input exits the launcher with 2, as the stage itself does.

# A session command in place of final_runs.py (windows_final_runs.ps1 -Session): a gs:// folder in this VM's bucket
# holding session.ps1.
local session_input="${ANGELO_BENCH_SESSION_INPUT:-}"
[[ -z "$session_input" || "$session_input" == "gs://$BUCKET/"* ]] || { echo "ANGELO_BENCH_SESSION_INPUT must be a folder in gs://$BUCKET/" >&2; exit 2; }
[[ "$session_input" != *,* && "$session_input" != *=* ]] || { echo "ANGELO_BENCH_SESSION_INPUT holds no , or =" >&2; exit 2; }
EXTRA_META+=",angelo-bench-session-input=$session_input"
# An API-key gate's Secret Manager secret NAME (bench_api_key.py), in the bench prefix, never echoed; sent always.
local gemini_secret="${ANGELO_BENCH_GEMINI_SECRET_NAME:-}"; [[ -z "$gemini_secret" || "$gemini_secret" =~ ^angelo-bench-[A-Za-z0-9_-]{1,242}$ ]] || { echo "ANGELO_BENCH_GEMINI_SECRET_NAME is not an angelo-bench-... secret name (not shown: it may be a key)" >&2; exit 2; }; EXTRA_META+=",angelo-bench-gemini-secret=$gemini_secret"
# The campaign's own name beside the candidate's (windows_final_runs.ps1: campaign-msi-<sha12>-<name>): a run or an
# A/B arm names itself so it never resumes another run's STATE.json on the machine (final_runs.rst, "One campaign per run").
local campaign_name="${ANGELO_BENCH_CAMPAIGN:-}"
[[ -z "$campaign_name" || "$campaign_name" =~ ^[a-z0-9][a-z0-9-]{0,47}$ ]] || { echo "ANGELO_BENCH_CAMPAIGN: lowercase letters, digits and - only (48 at most)" >&2; exit 2; }
EXTRA_META+=",angelo-bench-campaign=$campaign_name"
# The connection store the billed runs use (windows_final_runs.ps1): empty for bench\connections, or the name of
# another store on the machine, bench\<name>-connections (a second sign-in kept in a store of its own).
local connections_store="${ANGELO_BENCH_CONNECTIONS:-}"
[[ -z "$connections_store" || "$connections_store" =~ ^([a-z0-9][a-z0-9-]{0,35}-)?connections$ ]] || { echo "ANGELO_BENCH_CONNECTIONS: connections or <name>-connections (lowercase letters, digits and -)" >&2; exit 2; }
EXTRA_META+=",angelo-bench-connections=$connections_store"
