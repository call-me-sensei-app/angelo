# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A reply that is only a tool call written as text, named to the person and never to a model.

Contract: doc/angelo/ai_providers.rst, "Personal model servers" (small models). A model that can't drive tools
through its server's tool-call support sometimes writes the call it meant as the reply's text: a JSON object with
the tool's name and its arguments, often in a code fence or a tag of its chat template. Nothing runs, and the chat
shows the JSON as if it were the answer. At the turn's end (``turn_end.end_turn_calls``) the chat adds a card
under it that says what happened and what to try, for any model and any connection.

The test is the reply's shape alone, never its wording: the whole reply (inside one optional code fence or
``<tool_call>`` tag, or after a ``<|python_tag|>`` marker) parses as one call or a list of calls, each a JSON object
naming a tool (``name``, or a ``function`` object with one) with its ``arguments`` or ``parameters``. A reply with
any other text is the model's answer, and gets no card. The card is ``person_only``: no handoff, external app or
model summary reads it (``document_offer.person_only``), so nothing reaches a model.

No ``bpy``: host-testable.
"""

import json
import re

from .ui_text import n_, notice

WROTE_CALL = n_("The model wrote a tool call as text instead of using a tool, so nothing was done. Small models "
                "often can't drive Angelo's tools: try a larger model, or another connection.")
TEMPLATES = (WROTE_CALL,)
_WRAPPED = re.compile(r"\A(?:```[A-Za-z0-9_-]*\s*\n?(?P<fenced>.*?)\n?```|<tool_call>\s*(?P<tagged>.*?)\s*</tool_call>)\Z",
                      re.S)
_MARKERS = ("<|python_tag|>",)   # A chat template's tool-call marker before the call's JSON.
LONGEST = 20000                   # Characters of a reply read at most: a written call is short.


def _one_call(value):
    if not isinstance(value, dict):
        return False
    function = value.get("function")
    if isinstance(function, dict):   # {"type": "function", "function": {"name": ..., "arguments": ...}}
        value = function
    name = value.get("name")
    return isinstance(name, str) and bool(name.strip()) and ("arguments" in value or "parameters" in value)


def written_call(text):
    """Whether ``text`` is only a tool call (or a list of them) written as text."""
    if not isinstance(text, str) or len(text) > LONGEST:
        return False
    body = text.strip()
    for marker in _MARKERS:
        body = body[len(marker):].strip() if body.startswith(marker) else body
    wrapped = _WRAPPED.match(body)
    if wrapped:
        body = (wrapped.group("fenced") if wrapped.group("fenced") is not None else wrapped.group("tagged")).strip()
    if not body.startswith(("{", "[")):
        return False
    try:
        value = json.loads(body)
    except ValueError:
        return False
    calls = value if isinstance(value, list) else [value]
    return bool(calls) and all(_one_call(call) for call in calls)


def row():
    return {"role": "system", "notice": True, "person_only": True, **notice(WROTE_CALL)}


def is_card(message):
    return isinstance(message, dict) and (message.get("i18n") or [None])[0] == WROTE_CALL


def note(controller):
    """Add the card under this turn's last reply when it is only a written tool call; True when it added one.

    A chat hosted in a worker Blender (``hosted_in_worker``) adds nothing here: its state is replaced by the worker's
    journal, where the worker's own turn end adds it."""
    if getattr(controller, "hosted_in_worker", False):
        return False
    with controller.lock:
        messages = controller.state["messages"]
        last = None
        for message in reversed(messages):
            role = message.get("role") if isinstance(message, dict) else None
            if role == "user" or is_card(message):   # A later end of the same turn (a restore, a reconnect): one card.
                break
            if role == "assistant":
                last = message
                break
        if last is None or not written_call(last.get("text")):
            return False
        messages.append(row())
    return True
