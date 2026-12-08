# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test connection's context check: does the server keep a request as long as Angelo's?

Contract: doc/angelo/ai_providers.rst, "Personal model servers" (Test connection).
Angelo's first request to a model already carries the agent runtime's
instructions and every tool Angelo offers, and a task's later requests are
longer. A server that serves a model with a shorter context than that does not
always refuse the request: some cut it to fit (Ollama keeps the end of the
prompt within the model's ``num_ctx``), so the model never sees the instructions
or the tools and the chat fails in ways that look like the model's. Nothing in
the request or the reply says so, except the server's own count of the tokens
it read.

So the check sends three requests that differ only in their length: two short
ones, which every server keeps whole, give the server's own count for the
instruction and for each added line; the third, with its reply, fills a context
of ``tokens`` by that count, so a server whose context is exactly that long passes. When the server's count for the third falls short of what the first two
predict, the server cut it, and the check says how much it kept. When the server
refuses the third (an HTTP error), that is reported as the size it refused,
with the server's own message; when it reports no counts, the check says it
couldn't tell. Each reply is cut at a few tokens: only the counts are read.

Before the long request, the server is asked for the window it gives the model
(``endpoint_check_window``: Ollama, LM Studio, llama.cpp and vLLM say it). When
it does, that is the answer and the long request, minutes on a local model, is
never sent; a model whose own maximum is shorter than ``tokens`` is named as
such, since no server setting can lengthen it.

Standard library only; no bpy. Blocking: call it off the main thread.
"""

import math
import time
from urllib.parse import quote

from .display_text import Text
from .ui_text import n_

KEPT_SHARE = 0.9          # A count below this share of the prediction: the server cut the request.
SHORT_LINES = 64          # The second short request's added lines (a few hundred tokens on any tokenizer).
REPLY_TOKENS = 16         # Each reply's limit: only the server's counts are read.
LONG_TIMEOUT = 600.0      # Seconds for the long request: a local model reads a long prompt before it answers.
# Model-facing text, never translated: an instruction, and lines that differ from each other (a repeated line can
# tokenize differently from a counted one at its edges, never by more than a token a line).
INSTRUCTION = "This is a length check. Reply with the word ok and nothing else."  # i18n: model-facing
LINE = "Line {n:05d} of the length check: every line here is counted, and none of it needs an answer.\n"  # i18n: model-facing

CONTEXT_OK = n_("{format}: {model} read a request of {tokens} tokens whole, enough for Angelo's requests")
CONTEXT_CUT = n_("{format}: the server cut a request of about {tokens} tokens to {kept}. {model} would lose Angelo's "
                 "instructions and tools. Give the model a context length of at least {tokens} tokens on the server "
                 "(Ollama: OLLAMA_CONTEXT_LENGTH or num_ctx; LM Studio: Context Length when it loads the model; "
                 "vLLM: --max-model-len).")
CONTEXT_REFUSED = n_("{format}: the server refused a request of about {tokens} tokens (HTTP {status}: {message}). "
                     "Give {model} a context length of at least {tokens} tokens on the server (Ollama: "
                     "OLLAMA_CONTEXT_LENGTH or num_ctx; LM Studio: Context Length when it loads the model; vLLM: "
                     "--max-model-len).")
CONTEXT_UNKNOWN = n_("{format}: the server reports no token counts for {model}, so the check couldn't tell whether "
                     "it keeps a request of {tokens} tokens. Give {model} a context length of at least {tokens} tokens "
                     "on the server (Ollama: OLLAMA_CONTEXT_LENGTH or num_ctx; LM Studio: Context Length when it loads "
                     "the model; vLLM: --max-model-len).")
CONTEXT_SERVED = n_("{format}: the server gives {model} a context of {window} tokens, enough for Angelo's requests")
CONTEXT_SERVED_SHORT = n_("{format}: the server gives {model} a context of {window} tokens, but Angelo's requests need "
                          "{tokens}. Give {model} a context length of at least {tokens} tokens on the server (Ollama: "
                          "OLLAMA_CONTEXT_LENGTH or num_ctx; LM Studio: Context Length when it loads the model; vLLM: "
                          "--max-model-len).")
CONTEXT_MODEL_MAX = n_("{format}: {model} can read at most {maximum} tokens, but Angelo's requests need {tokens}, and no "
                       "server setting can lengthen a model's own maximum. Choose a model with a longer context.")
STEP_WINDOW = n_("{format}: asking the server how long a request it gives {model}")
STEP_LONG = n_("{format}: sending {model} a request as long as Angelo's ({tokens} tokens). The server reads all of it "
               "before it answers, which on one computer can take several minutes.")
CONTEXT_SLOW = n_("{format}: {model} didn't answer a request of about {tokens} tokens within {seconds} s. It may be "
                  "too slow on this computer for Angelo's requests.")


def lines(count):
    return "".join(LINE.format(n=index) for index in range(count))


def body(format_id, model, text):
    """One streamed request whose reply is cut at ``REPLY_TOKENS``: ``(path under the format's URL, body)``."""
    if format_id == "anthropic-messages":
        return "/v1/messages", {"model": model, "max_tokens": REPLY_TOKENS, "stream": True,
                                "messages": [{"role": "user", "content": text}]}
    if format_id == "gemini":
        return ("/models/%s:streamGenerateContent" % quote(model, safe=""),
                {"contents": [{"role": "user", "parts": [{"text": text}]}],
                 "generationConfig": {"maxOutputTokens": REPLY_TOKENS}})
    return "/responses", {"model": model, "input": [{"role": "user", "content": text}], "stream": True,
                          "store": False, "max_output_tokens": REPLY_TOKENS}


def counted(format_id, events):
    """The server's own count of the input tokens it read, from a streamed reply's events, or None."""
    found = None
    for _, event in events:
        if not isinstance(event, dict):
            continue
        if format_id == "anthropic-messages":
            usage = (event.get("message") or {}).get("usage") if isinstance(event.get("message"), dict) else None
            usage = usage if isinstance(usage, dict) else event.get("usage") if isinstance(event.get("usage"), dict) else None
            if usage and isinstance(usage.get("input_tokens"), int) and usage["input_tokens"] > 0:
                found = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                                        "cache_creation_input_tokens") if isinstance(usage.get(k), int))
        elif format_id == "gemini":
            usage = event.get("usageMetadata") if isinstance(event.get("usageMetadata"), dict) else {}
            if isinstance(usage.get("promptTokenCount"), int):
                found = usage["promptTokenCount"]
        else:
            response = event.get("response") if isinstance(event.get("response"), dict) else {}
            usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
            if isinstance(usage.get("input_tokens"), int) and usage["input_tokens"] > 0:
                found = usage["input_tokens"]
    return found


def plan(base, per_line, tokens):
    """The lines of the longest request that, with its reply, still fits a context of ``tokens`` by the server's
    count, from its count of the instruction alone (``base``) and per added line (``per_line``).

    A server whose context is exactly ``tokens`` must pass: the reply needs room too (``REPLY_TOKENS``), and
    ``per_line`` comes from whole counts over ``SHORT_LINES`` lines, so it may be low by up to 1/``SHORT_LINES`` of a
    token; the lines are counted at that upper bound, so the request never overshoots.
    """
    return max(SHORT_LINES + 1, math.floor((tokens - REPLY_TOKENS - base) / (per_line + 1 / SHORT_LINES)))


def served_finding(window, label, model, tokens):
    """The context ``Finding`` from the window the server reports (``endpoint_check_window.Window``), or None when
    it doesn't settle the question and the check measures."""
    from .endpoint_check import ERROR, OK, Finding
    if window is None:
        return None
    if window.maximum and window.maximum < tokens:
        return Finding(ERROR, Text(CONTEXT_MODEL_MAX, format=label, model=model, maximum=window.maximum,
                                   tokens=tokens))
    if window.served and window.served < tokens:
        return Finding(ERROR, Text(CONTEXT_SERVED_SHORT, format=label, model=model, window=window.served,
                                   tokens=tokens))
    if window.served:
        return Finding(OK, Text(CONTEXT_SERVED, format=label, model=model, window=window.served))
    return None


def finding(send, format_id, model, tokens, label, window=None, progress=None):
    """The context ``Finding`` for one model. ``send(text, timeout)`` sends one request (``body``) and returns its
    events; it raises ``endpoint_check._Failure`` for a refused or failed request. ``window()``: the window the
    server reports for the model (``endpoint_check_window.read``), asked once the first request has loaded it.
    ``progress(text)``: told each step as it starts."""
    progress = progress or (lambda text: None)
    from .endpoint_check import ERROR, OK, WARNING, Finding, HTTP_ERROR, UNREACHABLE, _Failure
    progress(Text(STEP_WINDOW, format=label, model=model))
    try:
        base = counted(format_id, send(INSTRUCTION, None))
        reported = served_finding(window() if window else None, label, model, tokens)
        if reported is not None:
            return reported
        short = counted(format_id, send(lines(SHORT_LINES) + INSTRUCTION, None))
    except _Failure as failure:
        return failure.finding
    if not base or not short or short <= base:
        return Finding(WARNING, Text(CONTEXT_UNKNOWN, format=label, tokens=tokens, model=model))
    per_line = (short - base) / SHORT_LINES
    count = plan(base, per_line, tokens)
    predicted = base + per_line * count
    progress(Text(STEP_LONG, format=label, model=model, tokens=tokens))
    started = time.monotonic()
    try:
        kept = counted(format_id, send(lines(count) + INSTRUCTION, LONG_TIMEOUT))
    except _Failure as failure:
        text = failure.finding.text
        if text.template == HTTP_ERROR:
            return Finding(ERROR, Text(CONTEXT_REFUSED, format=label, tokens=tokens, model=model,
                                       status=text.fields["status"], message=text.fields["message"]))
        if text.template == UNREACHABLE and time.monotonic() - started >= LONG_TIMEOUT * 0.95:
            return Finding(ERROR, Text(CONTEXT_SLOW, format=label, tokens=tokens, model=model,
                                       seconds=int(LONG_TIMEOUT)))
        return failure.finding
    if not kept:
        return Finding(WARNING, Text(CONTEXT_UNKNOWN, format=label, tokens=tokens, model=model))
    if kept < KEPT_SHARE * predicted:
        return Finding(ERROR, Text(CONTEXT_CUT, format=label, tokens=tokens, kept=kept, model=model))
    return Finding(OK, Text(CONTEXT_OK, format=label, tokens=tokens, model=model))


def sender(opener, endpoint, format_id, key, model):
    """``send(text, timeout)`` for ``finding``: one request of ``body``'s to ``model``, its events."""
    from . import endpoint_check

    def send(text, timeout):
        path, payload = body(format_id, model, text)
        url = endpoint.url(format_id) + path + ("?alt=sse" if format_id == "gemini" else "")  # i18n: a URL query
        started = time.monotonic()
        response = endpoint_check._request(opener, endpoint, format_id, key, url, path, payload, stream=True,
                                           timeout=timeout or endpoint_check.TIMEOUT)
        return endpoint_check._events(response, started, key, format_id)
    return send

