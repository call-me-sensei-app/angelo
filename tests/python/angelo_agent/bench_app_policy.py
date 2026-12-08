# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the AI app and add-on policy costs (enterprise_policy.rst, "External AI apps", "Cost"). No Blender.

Times, in this process, with ``time.perf_counter_ns`` over many calls after a warm-up (median of repeats):

* ``current_cached``: ``managed_policy.current()`` with a signed-in organization's policy, as every app command now
  reads it (the combination kept while neither policy changes), against ``current_rebuilt``: the combination built on
  every call, as before this change.
* ``refusal``: ``app_policy.refusal`` for an allowed app and command (``ExternalHost.drain``'s added work), and
  ``refusal_refused``: the refused path (building the reason); ``action_of_settings``: a settings command's
  classification; ``revoked_policy_check``: the policy check a waiting app message's dispatch makes.
* ``audit_hook_per_event``: the cost of ``addon_servers``' audit hook once armed (``arm_at_start`` under a policy
  file that refuses add-on servers), per audited event: fresh
  interpreters with and without it, interleaved (plain, hooked, plain, hooked, ...), each timing ``sys.audit`` of
  an event nobody judges in a loop (``audit_plain`` and ``audit_hooked``: medians over the runs).

::

    python3 bench_app_policy.py [--out result.json]
"""

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
CALLS, REPEATS = 20000, 7

HOOK_LOOP = """
import os, sys, tempfile, time
sys.path.insert(0, {addons!r})
if {hooked}:   # Armed as Angelo arms it at startup, from a policy that refuses add-on servers.
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, "policy.json"), "w") as handle:
        handle.write('{{"AllowAddOnServers": false}}')
    os.environ["ANGELO_POLICY_FILE"] = os.path.join(folder, "policy.json")
    from angelo_agent import addon_servers
    addon_servers.arm_at_start(folder)
    assert addon_servers.refused()
audit = sys.audit
for _ in range(20000):
    audit("angelo.bench")
samples = []
for _ in range({repeats}):
    start = time.perf_counter_ns()
    for _ in range({calls}):
        audit("angelo.bench")
    samples.append((time.perf_counter_ns() - start) / {calls})
samples.sort()
print(samples[len(samples) // 2])
"""


def per_call(function, calls=CALLS, repeats=REPEATS):
    for _ in range(1000):
        function()
    samples = []
    for _ in range(repeats):
        start = time.perf_counter_ns()
        for _ in range(calls):
            function()
        samples.append((time.perf_counter_ns() - start) / calls)
    return round(statistics.median(samples), 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    args = parser.parse_args()
    from angelo_agent import app_policy, managed_policy
    from angelo_agent.managed_policy import Policy
    from angelo_agent.team_view import org_policy
    organization = org_policy({"allowVoice": False, "externalApps": ["claude_code", "codex"]})
    managed_policy.reset(Policy())
    managed_policy.set_organization_source(lambda: organization)
    machine = managed_policy.machine()
    result = {
        "python": sys.version.split()[0], "platform": sys.platform, "calls": CALLS, "repeats": REPEATS,
        "unit": "ns per call (median of repeats)",
        "current_cached": per_call(managed_policy.current),
        "current_rebuilt": per_call(lambda: managed_policy.with_organization(machine, organization)),
        "refusal": per_call(lambda: app_policy.refusal(managed_policy.current(), "codex",
                                                       app_policy.action_of({"action": "read"}))),
        "refusal_refused": per_call(lambda: app_policy.refusal(Policy(allow_external_apps=False), "codex", "read"),
                                    calls=CALLS // 4),
        # A settings command: whether it changes anything (external_settings.asks, shared with choose).
        "action_of_settings": per_call(lambda: app_policy.action_of({"action": "settings", "effort": ""})),
        # A waiting app message's dispatch check (external_access.revoked): the policy for its app.
        "revoked_policy_check": per_call(lambda: app_policy.reason(managed_policy.current(), "codex", "send")),
    }
    managed_policy.reset()
    runs = {False: [], True: []}
    for _ in range(5):
        for hooked in (False, True):
            code = HOOK_LOOP.format(addons=str(HERE.parents[2] / "scripts/addons_core"), hooked=hooked,
                                    calls=CALLS * 10, repeats=REPEATS)
            value = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
            runs[hooked].append(float(value.stdout.strip()))
    result["audit_plain"] = round(statistics.median(runs[False]), 1)
    result["audit_hooked"] = round(statistics.median(runs[True]), 1)
    result["audit_hook_per_event"] = round(result["audit_hooked"] - result["audit_plain"], 1)
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
