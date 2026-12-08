# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Automatic enforcement of the human-configured snapshot retention policy.

The saved policy (Snapshot Settings) is the standing human choice; enforcing
it needs no per-run confirmation. Each run plans with the same conservative
planner as the manual review (checkpoint_policy.plan_retention) and removes
the planned points oldest first, leaving PRUNED tombstones so restore links
show "unavailable". Never removed:

* durably protected safety snapshots;
* ``protected_refs``: the current/active request snapshots of every chat,
  collected on Blender's main thread when the run was requested;
* snapshots captured after that collection (timeline ``boundary`` greater
  than ``watermark``), whose chats may not have bound them yet;
* snapshots owning file-journal versions a retained restore point needs.

When protection prevents meeting a limit, the summary says so and why.
Store chunks are released afterwards by snapshot_maintenance's garbage
collection. Runs on the snapshot worker thread; holds the profile transaction
only while planning and removing, never while asking git.

Most runs remove nothing: the profile is under every limit. Planning reads the
whole history (O(n) in stored snapshots), and Blender's main thread needs the
same transaction to capture the next request, so the run first plans without
the transaction (a probe, which re-reads only changed records:
``checkpoint_inventory_cache``). A probe that finds nothing to remove, the budget met
and no issues ends the run: nothing is deleted, so a read racing a concurrent
write cannot cause harm, and a missed change is seen by the next run. Anything
else repeats the exact locked flow below; the probe only replaces its first,
advisory plan (the input of the git preference), and only when the probe saw
no issues that could be a write in progress. The probe first plans with an
upper bound of the store's bytes (``snapshot_accounting.StoreBound``, two
aggregate queries) and reads every manifest only when that bound does not
already show the history within its limits; its summary's byte figures are
then that bound's.
"""

from contextlib import contextmanager

from .checkpoint_policy import _protected_refs, clean_policy, plan_retention, scene_usable
from .checkpoint_transactions import _transaction, policy_lock
from .snapshot_accounting import store_accounting, store_bound

MAX_POLICY_RETRIES = 4


def _limited(policy):
    return any(policy[key] for key in ("max_count", "max_bytes", "max_age_days"))


def _pending_refs(pending_ingest):
    return pending_ingest() if callable(pending_ingest) else (pending_ingest or ())


def _plan(checkpoints, policy, protected_refs, watermark, now, preferred_refs, probe=False, pending_ingest_refs=()):
    inventory = checkpoints._inventory(probe=probe)
    refs = set(_protected_refs(protected_refs))
    if watermark is not None:
        refs |= {item["ref"] for item in inventory["checkpoints"]
                 if item.get("boundary") and item["boundary"] > watermark}
    if probe:
        # Most probes find the history within its limits: decide that from an upper bound of the store's
        # bytes before reading every manifest (snapshot_accounting.StoreBound). Anything else plans exactly.
        bound = store_bound(checkpoints)
        if bound is not None:
            plan = plan_retention(inventory, policy, protected_refs=sorted(refs), now=now,
                                  accounting=bound, preferred_refs=preferred_refs,
                                  pending_ingest_refs=pending_ingest_refs)
            if not plan["candidates"] and plan["budget_met"] and not plan["blocked"]:
                return plan, inventory
    accounting = store_accounting(checkpoints, inventory)
    plan = plan_retention(inventory, policy, protected_refs=sorted(refs), now=now,
                          accounting=accounting, preferred_refs=preferred_refs,
                          pending_ingest_refs=pending_ingest_refs)
    return plan, inventory


def _preferences(inventory, plan, git_signal):
    """Snapshots captured before a matching git commit of their project."""
    protected = {item["ref"] for item in plan["protected"]}
    usable = [item for item in inventory["checkpoints"] if scene_usable(item)
              and item["ref"] not in protected and item.get("original_path")]
    try:
        times = git_signal({item["original_path"] for item in usable}) or {}
    except Exception:  # The signal is advisory; any failure means "no preference".
        return ()
    return sorted(item["ref"] for item in usable
                  if item["original_path"] in times and item["created"] < times[item["original_path"]])


def _commit_guard(root, aborted, policy_loader, expected_revision):
    @contextmanager
    def guard():
        if aborted and aborted():
            yield False
            return
        if policy_loader is None:
            yield True
            return
        with policy_lock(root):
            if aborted and aborted():
                yield False
                return
            loaded = policy_loader()
            fresh_paused = loaded[1]
            current_revision = loaded[2] if len(loaded) > 2 else None
            if fresh_paused or current_revision != expected_revision:
                yield False
                return
            yield True
    return guard


def enforce_retention(checkpoints, policy, *, protected_refs=(), watermark=None, git_signal=None, now=None,
                      probe=None, aborted=None, policy_loader=None, pending_ingest=()):
    """Apply ``policy`` now and return a summary for the user notice.

    ``checkpoints`` is any CheckpointStore of the profile. ``git_signal`` maps
    project paths to commit times (snapshot_git.committed_project_times) and is
    consulted only when something must be removed. ``probe``, a dict, receives
    the lock-free probe's inventory as ``"inventory"`` when the run ended there
    (nothing removed), for the worker's orphan probe to share. ``aborted``, when
    given, lets a superseded worker run exit before modifying history;
    ``policy_loader`` reloads the saved policy inside the removal transaction so
    a newly saved policy is never overridden by an in-flight run.
    ``pending_ingest`` (collection or callable) supplies full-copy refs queued
    or running for ingestion so byte-only removals defer until they finish.
    """
    policy = clean_policy(policy)
    summary = {"removed": [], "bytes_freed": 0, "store_bytes_pending": 0, "budget_met": True,
               "pressure_budget_met": True, "blocked": False, "protected": [], "preferred": [], "policy": policy,
               "remaining_bytes": 0, "pressure_bytes": 0, "unavailable_bytes": 0,
               "deferred_ingest_bytes": 0, "remaining_pressure_bytes": 0, "remaining_unavailable_bytes": 0,
               "remaining_deferred_bytes": 0, "deferred_ingest_refs": [],
               "byte_removals_deferred": False, "budget_deferred": False}
    if aborted and aborted():
        return None
    if not _limited(policy):
        return summary
    plan, inventory = _plan(checkpoints, policy, protected_refs, watermark, now, (), probe=True,
                            pending_ingest_refs=_pending_refs(pending_ingest))  # No transaction.
    if not plan["candidates"] and plan["budget_met"] and not plan["blocked"]:
        if probe is not None:
            probe["inventory"] = inventory
        summary.update(budget_met=True, pressure_budget_met=True, protected=plan["protected"],
                       remaining_bytes=plan["remaining_bytes"],
                       remaining_count=plan["remaining_count"], released_bytes=0,
                       pressure_bytes=plan["pressure_bytes"], unavailable_bytes=plan["unavailable_bytes"],
                       deferred_ingest_bytes=plan["deferred_ingest_bytes"],
                       remaining_pressure_bytes=plan["remaining_pressure_bytes"],
                       remaining_unavailable_bytes=plan["remaining_unavailable_bytes"],
                       remaining_deferred_bytes=plan["remaining_deferred_bytes"],
                       deferred_ingest_refs=plan["deferred_ingest_refs"],
                       byte_removals_deferred=plan["byte_removals_deferred"],
                       budget_deferred=plan["budget_deferred"])
        return summary
    if plan["blocked"]:
        if aborted and aborted():
            return None
        with _transaction(checkpoints.root):
            if aborted and aborted():
                return None
            plan, inventory = _plan(checkpoints, policy, protected_refs, watermark, plan["planned_at"], (),
                                    pending_ingest_refs=_pending_refs(pending_ingest))
    preferred = ()
    if plan["candidates"] and not plan["blocked"] and git_signal is not None:
        preferred = _preferences(inventory, plan, git_signal)
    if aborted and aborted():
        return None
    with _transaction(checkpoints.root):
        expected_revision = None
        result = {}
        for _ in range(MAX_POLICY_RETRIES):
            if aborted and aborted():
                return None
            if policy_loader is not None:
                with policy_lock(checkpoints.root):
                    if aborted and aborted():
                        return None
                    loaded = policy_loader()
                fresh_policy, fresh_paused = loaded[0], loaded[1]
                expected_revision = loaded[2] if len(loaded) > 2 else None
                if fresh_paused:
                    summary["paused"] = True
                    return summary
                policy = clean_policy(fresh_policy)
                summary["policy"] = policy
                if not _limited(policy):
                    return summary
            # Re-plan inside the removal transaction: nothing may change between
            # the plan that is reported and the removal that is applied.
            plan, _ = _plan(checkpoints, policy, protected_refs, watermark, plan["planned_at"], preferred,
                            pending_ingest_refs=_pending_refs(pending_ingest))
            result = {}
            if plan["candidates"] and not plan["blocked"]:
                guard = (_commit_guard(checkpoints.root, aborted, policy_loader, expected_revision)
                         if (aborted is not None or policy_loader is not None) else None)
                result = checkpoints._remove(plan, commit_guard=guard)
                if result.get("aborted") and not result.get("removed"):
                    if aborted and aborted():
                        return None
                    if policy_loader is not None:
                        continue
                    return None
            break
    removed_refs = set(result.get("removed", ()))
    interrupted = bool(result.get("aborted"))
    released_bytes = (sum(item["bytes"] for item in plan["candidates"] if item["ref"] in removed_refs)
                      if interrupted else plan["candidate_bytes"])
    summary.update(removed=result.get("removed", []), bytes_freed=result.get("bytes_freed", 0),
                   store_bytes_pending=result.get("store_bytes_pending", 0), budget_met=plan["budget_met"],
                   pressure_budget_met=plan["pressure_budget_met"],
                   blocked=plan["blocked"], protected=plan["protected"], preferred=plan["preferred_refs"],
                   remaining_bytes=plan["remaining_bytes"], remaining_count=plan["remaining_count"],
                   released_bytes=released_bytes, pressure_bytes=plan["pressure_bytes"],
                   unavailable_bytes=plan["unavailable_bytes"],
                   deferred_ingest_bytes=plan["deferred_ingest_bytes"],
                   remaining_pressure_bytes=plan["remaining_pressure_bytes"],
                   remaining_unavailable_bytes=plan["remaining_unavailable_bytes"],
                   remaining_deferred_bytes=plan["remaining_deferred_bytes"],
                   deferred_ingest_refs=plan["deferred_ingest_refs"],
                   byte_removals_deferred=plan["byte_removals_deferred"],
                   budget_deferred=plan["budget_deferred"])
    if interrupted:
        summary["interrupted"] = True
    return summary
