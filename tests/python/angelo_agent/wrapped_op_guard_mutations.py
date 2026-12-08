# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Revert each wrapped-operations runner guard in turn and show that its own Blender case then fails (the break-it
review of 8501b89ff68, S6: tests that fail when a guard is reverted).

For each mutation: replace one snippet (it must occur exactly once) in the source tree and in the app's bundled
add-on alike (``run_native_suites`` refuses an app whose add-on differs from the tree's), run
``test_blender_wrapped_op*``, read the case's check, and restore both files. Prints ``MUTATION file case CAUGHT``
or ``MISSED``. Two guards have a second layer that catches the same input when they are reverted (``assert_staged``
after the call: the stage's own validation; ``UNMEASURED``: ``wrapped_op_budget.admit``); their cases stay green under
the mutation, listed as ``LAYERED``.

    python3 wrapped_op_guard_mutations.py --src CHECKOUT --app APP_VERSION_DIR --binary ANGELO

Not a test file: it rewrites files and runs Blender. Run it on a lane VM or in a slot, never against a shared app.
"""

import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile

A = "scripts/addons_core/angelo_agent/"
INCLUDE = "test_blender_wrapped_op*"   # The suites each mutation runs; every case is one of their checks.
LAYERED = {"target_linked_outside_the_stage_refused", "unmeasured_bound_refused"}
MUTATIONS = (
    ("wrapped_op_guards.py", "    if freed:\n        refuse(", "    if False:\n        refuse(", "freed_id_refused"),
    ("wrapped_op_guards.py", "    if others:\n        refuse(", "    if False:\n        refuse(", "new_material_refused"),
    ("wrapped_op_guards.py", "    if any(context.scene.objects.get(obj.name) != obj for obj in objects):",
     "    if False:", "object_outside_the_stage_refused"),
    ("wrapped_op_guards.py", "    if objects and not allowed_creates(item, parameters):", "    if False:",
     "undeclared_object_refused"),
    ("wrapped_op_guards.py", "            if declared & set(needs):\n                continue",
     "            if True:\n                continue", "undeclared_location_refused"),
    ("wrapped_op_guards.py", "            if declared & set(needs):\n                continue",
     "            if True:\n                continue", "bone_constraint_refused"),
    ("wrapped_op_guards.py", '        guard(context, handle, "object")', "        pass", "shared_action_refused"),
    ("wrapped_op_runner.py", "        if bad:\n            refuse(", "        if False:\n            refuse(",
     "infinite_channel_refused"),
    ("wrapped_op_runner.py", "    if moved:", "    if False:", "keeps_geometry_broken_refused"),
    ("wrapped_op_runner.py", "    if changed:\n        refuse(", "    if False:\n        refuse(", "read_handle_moved_refused"),
    ("wrapped_op_guards.py", "            context.track_id(block)", "            pass", "refusal_leaves_no_new_id"),
    # AUD-PB-01: the mutation boundary (a refusal before the call still claims), a handler's document ID left and
    # refused, the registration generation, and the dispatch that must reach the sealed class itself.
    ("wrapped_op_runner.py", "        except BaseException as error:\n            # A refusal asks",
     "        except ZeroDivisionError as error:\n            # A refusal asks",
     "price_leak_claimed_by_the_stage"),
    ("wrapped_op_guards.py", "    document = set(called_back)\n", "    document = set()\n",
     "handler_document_id_left_and_refused"),
    ("wrapped_op_guards.py", "            if block not in document and any(user not in inside",
     "            if False and any(user not in inside", "late_live_reference_refused"),
    ("program_storage.py", "        if spared:   # Kept as the document's", "        if False:   # Kept as the document's",
     "reference_after_the_run_spared"),
    ("wrapped_op_seal.py", "        if registration_then is None or vars(cls).get(\"bl_rna\") is not registration_then:", "        if False:",
     "reregistered_operator_refused"),
    ("wrapped_op_seal.py", "        if taken != [token]:", "        if False:", "dispatch_swapped_inside_the_call_refused"),
    ("wrapped_op_runner.py", "        if context.scene.frame_current != frame:", "        if False:", "frame_put_back"),
    ("wrapped_op_runner.py", "        context.assert_staged(target)   # Back in Object mode, still the private copy.",
     "        pass", "target_linked_outside_the_stage_refused"),
    ("wrapped_op_cost.py", ' + live.get("declared", 0.0))', ")", "priced_past_one_turn_refused"),
    ("wrapped_op_runner.py", '        seconds = float(item["price"](view))', "        seconds = 0.0",
     "price_that_raises_refused"),
    ("wrapped_op_runner.py", "    missing = [name for name in bound if", "    missing = [] and [name for name in bound if",
     "unmeasured_bound_refused"),
    ("wrapped_op_seal.py",
     "rna.identifier != rna_then or not _identity(members(cls), members_then)\n",
     "rna.identifier != rna_then\n", "inherited_execute_swap_refused"),
    # The sealed declarations' fresh copies (wrapped_op_kinds._sealed) are host-tested: test_native_wrapped_op_runner
    # Sealed fails when ``declaration`` hands out its master (``item = master[kind]``).
    ("wrapped_op_guards.py", 'key=lambda name: (name != "pose_extras",', 'key=lambda name: (False,',
     "bone_constraint_refused"),
    ("program_commit.py", '                if "pose_constraints" in resources:', "                if False:",
     "unkeyed_constraint_setting_commits"),
    ("rigging_wrapped_ops.py", "\"frames\": _frames(action) * passes,", "\"frames\": 0,", "far_keys_past_the_grid_refused"),
    ("rigging_wrapped_ops.py", "    if data is not None and any(strip.action for track in data.nla_tracks",
     "    if False and any(strip.action for track in data.nla_tracks", "root_motion_with_nla_refused_before_baking"),
    ("rigging_wrapped_ops.py", '    return max(1, sum(len(obj.data.bones) for obj in objects["staged"] if obj.type == "ARMATURE"))',
     '    return max(1, sum(sum(b.use_deform for b in obj.data.bones) for obj in objects["staged"] if obj.type == "ARMATURE"))',
     "control_only_rig_counts_its_bones"),
    ("wrapped_op_cost.py", "    if spent + needed > TURN_BUDGET_S:", "    if False:", "two_calls_past_one_turn_refused"),
    ("wrapped_op_cost.py", "    stepped = live[\"evaluation\"] * frames", "    stepped = 0.0", "solvers_are_timed_on_the_stage"),
    ("wrapped_op_cost.py", "            obj.update_tag()", "            pass", "retarget_target_is_timed"),
    # Break-it r2: a lost span read as "nothing happened", the teardown recheck made one pass again, a seal error
    # escaping its callers.
    ("wrapped_op_guards.py", "    if read is None:\n        raise RefusalError(SPAN_LOST",
     "    if False:\n        raise RefusalError(SPAN_LOST", "lost_span_refuses_the_call"),
    ("wrapped_op_guards.py", "any(user not in inside or user in document for user", "any(user not in inside for user",
     "spared_material_keeps_its_image"),
    ("wrapped_op_runner.py", "        if token is not None and not guards.span_end(token):",
     "        if token is not None and not guards.span_end(token) and False:",
     "lost_span_at_end_refuses_the_call"),
    ("program_storage.py", "    except Exception as error:   # noqa: BLE001\n        stage_recheck.unproven(",
     "    except ZeroDivisionError as error:   # noqa: BLE001\n        stage_recheck.unproven(",
     "unproven_recheck_keeps_every_stage_id"),
    # Codex r8: Blender's deletion closure, the residue and adoption reported, the registration attempt undone.
    ("stage_recheck.py", "    while True:   # A kept shape-key block keeps its owner", "    while False:   # Mutated",
     "shape_key_target_keeps_its_owner"),
    ("program_storage.py", "        except Exception as error:   # noqa: BLE001\n            stage_recheck.unproven(",
     "        except ZeroDivisionError as error:   # noqa: BLE001\n            stage_recheck.unproven(",
     "unproven_inventory_keeps_and_reports"),
    ("stage_recheck.py", '        result["document_kept"] = kept[:KEPT_NAMES]\n', "",
     "shape_key_target_keeps_its_owner"),
    ("wrapped_op_runner.py", "            _, made, _freed = guards.claim(context, token)\n",
     "            _, made, _freed = guards.claim(context, token, walk=False)\n",
     "refusal_reports_document_adoption"),
    ("wrapped_op_guards.py", "            context.untrack_id(block)", "            pass",
     "refusal_reports_document_adoption"),
    ("wrapped_op_runner.py",
     '           **dict(timing, limit="turn_budget", ran_s=round(ran, 3), allowed_s=round(allowed, 3)))',
     '           limit="turn_budget", ran_s=round(ran, 3), allowed_s=round(allowed, 3), **timing)',
     "deadline_refuses_after_verification"),
    ("registration_attempt.py", "            if previous is not None and _replaced(bpy, cls) is None:",
     "            if False:", "partial_registration_rolled_back"),
    ("wrapped_op_seal.py", "        except Exception as error:   # noqa: BLE001  Every caller alike",
     "        except ZeroDivisionError as error:   # noqa: BLE001  Every caller alike",
     "seal_failure_refuses_only_wrapped_calls"),
    ("rigging_wrapped_ops.py", "    if others:\n        raise ValueError(", "    if False:\n        raise ValueError(",
     "another_object_in_the_program_is_unmeasurable"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--src", required=True)
    parser.add_argument("--app", required=True, help="the app's <version> folder (its scripts/ beside python/)")
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    missed = []
    for name, old, new, case in MUTATIONS:
        paths = [os.path.join(args.src, A, name), os.path.join(args.app, A, name)]
        originals = [open(path, encoding="utf-8").read() for path in paths]
        if any(text.count(old) != 1 for text in originals):
            print("MUTATION", name, case, "SNIPPET NOT FOUND ONCE")
            missed.append(case)
            continue
        try:
            for path, text in zip(paths, originals):
                open(path, "w", encoding="utf-8").write(text.replace(old, new))
            out = tempfile.mkdtemp(prefix="angelo-mutation-")   # This mutation's own reports, never another run's.
            subprocess.run([sys.executable, "tests/python/angelo_agent/run_native_suites.py", "--binary", args.binary,
                            "--include", INCLUDE, "--output", out], cwd=args.src,
                           capture_output=True, timeout=1800)
            checks = {}
            for report in glob.glob(out + "/**/wrapped-op*.json", recursive=True):
                checks.update(json.load(open(report)).get("checks", {}))
            caught = checks.get(case) is False
            verdict = ("CAUGHT" if caught else "NO EVIDENCE (no report names it)" if case not in checks
                       else "LAYERED" if case in LAYERED else "MISSED (%s)" % checks.get(case))
            print("MUTATION", name, case, verdict, flush=True)
            if not caught and case not in LAYERED:
                missed.append(case)
        finally:
            for path, text in zip(paths, originals):
                open(path, "w", encoding="utf-8").write(text)
    sys.exit(1 if missed else 0)


if __name__ == "__main__":
    main()
