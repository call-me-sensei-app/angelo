# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Request sequencing for the terminal Team Library recovery GUI fixture."""

import suite_isolation  # noqa: F401

import json
import os
import uuid
from functools import partial
from pathlib import Path
from unittest.mock import patch

import fake_provider_cli
import provider_isolation

from angelo_agent import providers
from angelo_agent.checkpoint_policy import scene_usable
from angelo_agent.request_fences import RequestFence
from angelo_agent.sessions import read_transcript


def _wait(qa, condition):
    while not qa.wait(condition):
        yield


def _require(qa, name, condition, **observations):
    qa.check(name, condition, observations)
    assert condition, name


def scripted_requests(qa, cleanup):
    """Use the GUI suite's installed Claude stand-in and release any holds on fixture exit."""
    assert not any(name in os.environ for name in (provider_isolation.OPT_IN, provider_isolation.KEYCHAIN_OPT_IN))
    assert provider_isolation.satisfied(os.environ), "Terminal recovery requires the isolated stand-in profile"
    rounds = qa.OUT / ("terminal-rounds-" + uuid.uuid4().hex)
    rounds.mkdir()
    launch_inputs = providers.ClaudeProvider.launch_inputs

    def isolated_launch(provider, context):
        assert context.state["provider"] == "claude_subscription" and not context.api_key
        executable, environment = launch_inputs(provider, context)
        assert Path(executable).resolve() == (qa.OUT / "bin" / "claude").resolve(strict=True)
        assert environment.get("ANGELO_FAKE_CLI_ROUNDS") == str(rounds)
        assert not any(provider_isolation.credential(name) for name in environment)
        return executable, environment

    cleanup.enter_context(patch.dict(os.environ, ANGELO_FAKE_CLI_ROUNDS=str(rounds), ANGELO_CLAUDE_DIRECT_TOOLS="0"))
    cleanup.enter_context(patch.object(providers.ClaudeProvider, "launch_inputs", isolated_launch))
    return partial(_start_request, qa, rounds=rounds, cleanup=cleanup)


def submit_import(qa, controller, label, item_id, fence, *, owner=None):
    qa.state["asked"] = len(qa.state["replies"])
    controller.request_tool(label, "angelo_team_library_import", {"item_id": item_id},
                            qa.state["replies"].append, request_fence=fence, delivery_owner=owner)
    qa.chat()[0].tag_redraw()
    return controller.state["id"] + "/" + label


def probe_old_request(qa, controller, item_id, old_fence):
    fence = RequestFence.capture(controller)
    assert not old_fence.matches(controller) and not controller.busy and controller._request_message_index is None
    call_id = submit_import(qa, controller, "team-old-request-probe", item_id, fence)
    refusal = qa.reply()  # The barrier refuses synchronously, before reserving the invocation ID.
    reason = ("An unclassified or internal failure may have changed the scene in ways no read can show. "
              "Scene edits wait for the next request; read tools stay available, "
              "and the pre-request checkpoint can be restored.")
    transcript = read_transcript(controller.store.path)
    qa.state["team_old_request_probe"] = {
        "call_id": call_id, "old_generation": old_fence.generation, "generation": fence.generation, "reply": refusal,
    }
    _require(qa, "team_old_request_refuses_without_approval_or_job",
             refusal is not None and len(qa.state["replies"]) == qa.state["asked"] + 1
             and refusal.get("error_code") == "RECOVERY_REQUIRED"
             and refusal.get("error") == (
                 "Scene edits wait for an informed look after a refused edit that may have run. " + reason)
             and refusal.get("refusal_details") == {"recovery": {"holding": True, "reason": reason,
                 "read_tools": ["angelo_scene_object", "angelo_scene_settings"]}}
             and fence.matches(controller)
             and call_id not in controller.pending and call_id not in controller.media_jobs
             and ("approve", call_id) not in qa.actions()
             and call_id not in transcript["invocations"]["entries"] and call_id not in transcript["results"]
             and not any(row.get("call_id") == call_id for row in transcript["messages"]),
             call_id=call_id, reply=refusal)


def _start_request(qa, controller, case, index, used_checkpoints, *, rounds, cleanup):
    text = "Review the scene for checkpoint recovery " + case + "."
    answer = "The recovery request is ready for review (" + case + ")."
    response_gate = rounds / ("hold-" + case)
    cleanup.callback(fake_provider_cli.acknowledge, response_gate, 0)
    events = [fake_provider_cli.hold(response_gate), {
        "type": "result", "subtype": "success", "is_error": False, "session_id": "fixture-" + case,
        "structured_output": {"reply": answer, "operations": [], "verify": False},
    }]
    (rounds / ("round-%d.json" % index)).write_text(json.dumps(events), encoding="utf-8")
    old_fence = RequestFence.capture(controller)
    row_start = len(controller.state["messages"])
    assert controller.state["provider"] == "claude_subscription" and not controller.state.get("next_route")
    controller.send(text, observation={}, references=())
    fence = RequestFence.capture(controller)
    bound = controller.request_checkpoint
    qa.state.setdefault("team_fresh_requests", {})[case] = {
        "session": controller.state["id"], "previous_generation": old_fence.generation,
        "generation": fence.generation, "epoch": fence.epoch, "checkpoint": bound,
    }
    _require(qa, "team_fresh_request_generation_and_checkpoint_" + case,
             fence.generation > old_fence.generation and not old_fence.matches(controller)
             and controller._turn_route is None
             and bool(bound) and bound not in used_checkpoints and scene_usable(controller.checkpoints.load(bound)),
             previous_generation=old_fence.generation, generation=fence.generation, checkpoint=bound)

    def provider_held():
        assert controller.busy and fence.matches(controller), (
            "Scripted request ended before its hold in %s (generation %d): %r" %
            (case, fence.generation, controller.state["messages"][row_start:]))
        return fake_provider_cli.held(response_gate) and controller._request_message_index is not None

    yield from _wait(qa, provider_held)
    row_index = controller._request_message_index
    row = controller.state["messages"][row_index]
    runtime = controller._runtime_context
    _require(qa, "team_fresh_person_request_held_" + case,
             row_index >= row_start and row.get("role") == "user" and row.get("text") == text
             and row.get("checkpoint") == bound and row.get("checkpoint_scope") == "before_request"
             and runtime is not None and runtime.request_fence == fence and runtime.delivery_owner.current(controller)
             and text in (rounds / ("prompt-%d.txt" % index)).read_text(encoding="utf-8"),
             generation=fence.generation, checkpoint=bound, row=row)
    return bound, fence, runtime.delivery_owner, response_gate, row_index, answer


def wait_for_approval(qa, case, call_id, fence, checkpoint):
    def arrived():
        refusal = qa.reply()
        if refusal is not None:
            qa.state["team_early_reply"] = {
                "case": case, "call_id": call_id, "generation": fence.generation,
                "checkpoint": checkpoint, "reply": refusal,
            }
            raise AssertionError("Early Team Library reply while waiting for approval in %s (%s): %r" %
                                 (case, call_id, refusal))
        return ("approve", call_id) in qa.actions()

    yield from _wait(qa, arrived)
