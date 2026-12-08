# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The notice a plan's turn ends with when host checks did not certify it, saying what its operations' own results
show: they changed the scene, they changed nothing, or they cannot tell.

Every uncertified plan ended with ``codex_plan.NOT_CERTIFIED``, which the chat shows as "Changes applied"
(``activity_text.notice_view``), so a plan of read-only steps (a script that only read the scene) claimed changes
it never made (2.2.0 e2e screenshots). Each operation's result is judged by its own fields: a change when it says so
(``scene_changed``, a field that says a change may have begun, a non-empty object read-back ``changes``, the script
host's changed-World read-back ``world``), no change when it says so (``scene_changed`` false) or its tool only reads
(``READ_ONLY_TOOLS``), else unknown: a script's object read-back cannot see a material, an image's pixels or a custom
property it set, so an empty read-back proves nothing. A batch is judged by the batch's own result, whose read-back
holds the scene's changes, never by its child rows. The notices speak of the scene only and claim nothing of Undo: a
step's own read-back says what Undo covers, and a file a step wrote is no scene change (review 7 of 556aedb8eaa).
Stored notices keep their English text, which the view matches; this module only chooses which one to store.

The closing notice never claims the scene is unchanged (review 13 of b0fb973ea98): no receipt is a complete proof of
that. A look's comparison can run out of budget before it reads transforms (``scene_check_partial`` beside
``scene_changed`` false), a look of several views folds its parts' evidence into ``results`` under an outer receipt,
and an earlier round of the same request may have made the change a later verification round does not repeat. So a
plan ends "Changes applied" when one of its results proves a change, else a neutral "Done". ``NOTHING_CHANGED`` stays
for notices stored by development builds, which the view still reads."""

from .ui_text import n_

NOTHING_CHANGED = n_("Native plan completed without changing the scene. Tool read-backs are shown above.")
# Neutral: it ends every plan whose results do not prove a change: inconclusive, unchanged or missing receipts (review 11
# of 1ca9cd9ff1f: true with no read-backs above).
FINISHED = n_("Native plan finished. Any tool read-backs are shown above; check them for what it did.")
CHANGED, UNCHANGED, UNKNOWN = "changed", "unchanged", "unknown"


def outcome(tool, result):
    """What one operation's result says of the scene: ``CHANGED``, ``UNCHANGED`` or ``UNKNOWN``."""
    from .request_recovery import MAY_HAVE_CHANGED
    from .tool_specs import READ_ONLY_TOOLS
    if not isinstance(result, dict):
        return UNKNOWN
    changes = result.get("changes")
    listed = isinstance(changes, dict) and any(changes.get(key) for key in ("added", "removed", "modified"))
    world = tool == "angelo_execute_python" and result.get("world")   # Set only when the script changed it.
    reported = result.get("scene_changed") is True or listed or any(result.get(key) for key in MAY_HAVE_CHANGED)
    if tool in READ_ONLY_TOOLS:
        # A read-only tool changes nothing itself. A change it reports was made by someone else while it ran (a look
        # rendering while the person moved an object: ``changed_during_view``), and ``scene_changed`` None means it
        # could not rule one out (add-on Python ran): neither is the plan's change, nor proof the scene is unchanged
        # (review 12 of fd24565f15f).
        return UNKNOWN if reported or ("scene_changed" in result and result["scene_changed"] is None) else UNCHANGED
    if reported or world:
        return CHANGED
    if result.get("scene_changed") is False:
        return UNCHANGED
    return UNKNOWN


def split(calls):
    """``(tools, results)`` of ``(call, result)`` pairs; a call is an operation (``{"tool": ...}``) or a tool call
    object (``.name``)."""
    tools = [call.get("tool") if isinstance(call, dict) else getattr(call, "name", None) for call, _result in calls]
    return tools, [result for _call, result in calls]


def completed(tools, results):
    """The notice text for a plan whose operations ran ``tools`` with ``results`` (in order): ``NOT_CERTIFIED`` ("Changes
    applied") only when a result says it changed the scene, else ``FINISHED`` ("Done"), never ``NOTHING_CHANGED``
    (module docstring; reviews 10 and 13)."""
    from .codex_plan import NOT_CERTIFIED
    return NOT_CERTIFIED if CHANGED in [outcome(tool, result) for tool, result in zip(list(tools), results)] else FINISHED
