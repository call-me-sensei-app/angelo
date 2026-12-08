# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Request-owned program review snapshots and cooperative native canvas layouts.

Preparation is display-only; execution and Accept always revalidate separately.
The request owns immutable controls and at most one layout per live chat canvas.
When only a call's display labels change, a canvas keeps drawing the last
complete rows of the same review until the replacement rows are ready; a new
review, geometry or language never inherits them.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
import copy
import hashlib
import json
import time
from types import MappingProxyType

from . import canvas_rtl, live_windows, rtl_isolate, rtl_text
from .approvals import _recovery_text, _review_arguments, _review_obligations, approval_detail_parts, approval_message
from .ui_text import FilenameSpan, iface_, is_rtl, language


def _immutable(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _immutable(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_immutable(item) for item in value)
    return value


def _sources(call, binding):
    return (call.arguments, getattr(call, "program_arguments", None), binding, getattr(call, "document", None),
            getattr(call, "recovery_review", False), getattr(call, "recovery_evidence", None))


@dataclass(frozen=True)
class _PreparedReview:
    """Presentation only: never consulted by the controller, staging or Accept."""

    sources: tuple
    canonical_digest: str
    checks_digest: str
    encoded: str
    arguments: Mapping
    token: object = field(default_factory=object, compare=False)
    layouts: dict = field(default_factory=dict, compare=False)


_PROGRAM_TOOLS = frozenset({"angelo_scene_program", "angelo_apply_recipe"})


@dataclass
class _ApprovalTitle:
    value: str
    source: tuple | None = None
    filename: FilenameSpan | None = None
    geometry: tuple | None = None
    header: tuple = ()

    def iter_rows(self, width, size, font, wrap, scale):
        if self.source is None:
            yield from wrap(self.value, width, size, font)
        else:
            from .canvas_wrap import iter_source_rows
            yield from iter_source_rows(*self.source, width, size, font, scale, filename=self.filename)

    def rows(self, view, width, size, reserve):
        from .chat_card_draw import title_room, title_rows

        geometry = (title_room(width, reserve), size, view._font, view._scale)
        if geometry != self.geometry:
            with rtl_text.probing():  # Prepared headers never reflow their visual rows.
                self.header = title_rows(self.value, width, size, reserve, source=self.source, filename=self.filename)
            self.geometry = geometry
        return self.header


@dataclass(frozen=True)
class _ReviewSummary:
    title: _ApprovalTitle
    preview: tuple
    body: tuple
    source: str
    selectable: tuple


@dataclass
class _ReviewLayout:
    key: tuple
    labels_source: object
    summary: _ReviewSummary | None = None
    details: tuple = ()
    rows: list = field(default_factory=list)
    iterator: object = None
    summary_pending: bool = True
    # The (summary, Details) rows an earlier layout of this review completed for the
    # same geometry, drawn until this layout's own rows are published (late labels).
    kept: tuple = ((), ())

    @property
    def preview(self):
        return self.summary.preview if self.summary else ()


def _shown(layout):
    """The complete summary and Details, including any kept from the last layout."""
    return layout.summary or layout.kept[0], layout.details or layout.kept[1]


def clear_review(call):
    """Drop all snapshots, unfinished iterators and font rows with the request."""
    call._approval_review = None


def prepare_review(call, binding):
    """Prepare one exact program revision at admission or an admitted frame rebind.

    Explicit updates call this again, even for in-place argument changes. A failed
    update drops the old presentation. Ordinary precondition revalidation never
    calls this: a new binding must not replace what the person approved.
    """
    if call.name not in _PROGRAM_TOOLS:
        return binding
    clear_review(call)
    obligations = _review_obligations(call, binding)
    reviewed = _review_arguments(call, obligations)
    encoded = json.dumps(reviewed, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    call._approval_review = _PreparedReview(_sources(call, binding), _canonical_digest(call),
                                            obligations.checks_digest, encoded, _immutable(reviewed))
    return binding


def _canonical_digest(call):
    canonical = json.dumps({"arguments": call.arguments, "program": getattr(call, "program_arguments", None),
                            "recovery_review": getattr(call, "recovery_review", False),
                            "recovery_evidence": getattr(call, "recovery_evidence", None)},
                           sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()   # Any text (worker_consent).


def _current_review(call):
    review = getattr(call, "_approval_review", None)
    if review is not None and all(before is after for before, after in zip(
            review.sources, _sources(call, getattr(call, "precondition", None)))):
        return review
    return None


def review_token(call):
    review = _current_review(call)
    return (call.id, review.token) if review else None


def approve_current_review(controller, call_id, state):
    """Reject a stale manual hit, without adding an automatic approval gate.

    Press captures an opaque token, not a snapshot reference. Content hashing
    happens only on the explicit click, also detecting in-place argument edits.
    """
    shown = state.pop("pressed_approval_review", state.get("approval_review"))
    call = controller.pending.get(call_id)
    if call is None or call.name not in {"angelo_scene_program", "angelo_apply_recipe"}:
        return True
    if getattr(controller, "document_invalid", False) or call.document != controller.document:
        return False
    review = _current_review(call)
    if review is None or shown != (call.id, review.token):
        return False
    try:
        current_digest = _canonical_digest(call)
    except (ValueError, TypeError, RecursionError, OverflowError):
        current_digest = None
    if current_digest != review.canonical_digest:
        clear_review(call)
        return False
    return True


def review_arguments(call):
    """Detached program controls; canvas draws use ``review_rows``.

    Standalone callers can request an unprepared review, but no returned nested
    value aliases either executed arguments or the request's immutable snapshot.
    """
    if call.name not in {"angelo_scene_program", "angelo_apply_recipe"}:
        return _review_arguments(call)
    review = _current_review(call)
    return json.loads(review.encoded) if review is not None else copy.deepcopy(_review_arguments(call))


def _detail_lines(name, args, labels, message, title):
    from .agent_workspace_ui import iter_control_lines
    yield title
    if "_recovery" in args:
        explanation = _recovery_text(args, complete=True)
        if explanation:
            yield from explanation.split("\n")
            yield ""
        args = {key: value for key, value in args.items() if key != "_recovery"}
    if name == "angelo_apply_recipe":
        yield from iter_control_lines(args["program"], target_labels=labels)
        yield ""
        yield iface_("Recipe inputs, defaults included")
        yield from iter_control_lines({"recipe": args["recipe"], "parameters": args["parameters"]}, target_labels=labels)
    else:
        yield from iter_control_lines(args, target_labels=labels)
    yield ""
    yield message["warning"]


def _detail_rows(lines, width, size, font, iter_wrap, scale):
    offset = 0
    for line in lines:
        if isinstance(line, _ApprovalTitle):
            rows = line.iter_rows(width, size, font, iter_wrap, scale)
            length = len(line.source[0]) if line.source is not None else len(line.value)
        else:
            rows = iter_wrap(line, width, size, font)
            length = len(line)
        for text, inner in rows:
            yield text, offset + inner
        offset += length + 1


def _owned_title(value):
    """Resolve the formatter result while its logical source is still available by identity."""
    original = rtl_isolate._source(value)
    filename = rtl_isolate.filename_span(value)
    logical = value if original is None else original
    marked = rtl_text.strip_isolates(logical) != logical
    if filename is not None:
        # The formatter supplies explicit units wherever this title needs bidi layout.
        return _ApprovalTitle(value, (logical, () if marked else None), filename)
    if marked or canvas_rtl.has_rtl(logical):
        logical, literals = rtl_text.logical_for_cut(value)
        return _ApprovalTitle(value, (logical, tuple(literals)))
    return _ApprovalTitle(value)


def _usage_route(call):
    route = getattr(call, "usage_route", None)
    if isinstance(route, tuple) and len(route) == 2:
        return route
    if getattr(call, "name", "") == "angelo_studio_generate":
        from . import studio_approvals
        return studio_approvals.route_from_precondition(getattr(call, "precondition", None))
    return None


def _approval_message_with_title(call, arguments, labels):
    with rtl_isolate.capture_sources():
        message = approval_message(call.name, arguments, getattr(call, "usage_label", ""), target_labels=labels,
                                   chat_id=getattr(call, "chat_id", ""), usage_route=_usage_route(call))
        return message, _owned_title(message["title"])


def _body_text(message):
    return rtl_text.join_lines(message["body"], "", message["warning"]) if message["warning"] else message["body"]


def _summary_rows(message, title, width, size, font, iter_wrap, scale, selectable=None):
    body = _body_text(message)
    title_count = 0
    for row in title.iter_rows(width, size, font, iter_wrap, scale):
        title_count += 1
        yield row
    ordered = (title.source is not None or canvas_rtl.has_rtl(body) or rtl_text.strip_isolates(body) != body)
    selection_rows = []
    if selectable is None:
        rows = iter_wrap(body, width, size, font)
    else:
        def with_selection():
            for row in selectable(body, width, size, font, scale=scale):
                selection_rows.append(row)
                yield row.value, row.offset
        rows = with_selection()
    for row, offset in rows:
        yield row, 0 if ordered else len(title.value) + 1 + offset
    return title, title_count, message, body, tuple(selection_rows)


def detail_font(font, mono):
    """Details use the same font for wrapping and drawing."""
    return font if is_rtl() else mono


def _layout_key(call, width, size, font, details_font):
    return width, size, font, details_font, language(), getattr(call, "usage_label", ""), _usage_route(call)


def advance_review_layout(call, owner, width, size, font, mono, iter_wrap, deadline, *, scale=1.0, selectable=None):
    """Advance one live canvas's layout until the shared monotonic deadline.

    Each iterator step formats one bounded control or wraps one visible row.
    Summary rows become available first; partial Details are never advertised
    as complete. One geometry per live canvas, owned and cleared by the request.
    """
    review = _current_review(call)
    if review is None:
        return False
    labels = getattr(call, "target_labels", None)
    details_font = detail_font(font, mono)
    key = _layout_key(call, width, size, font, details_font)
    layout = review.layouts.get(owner)
    if layout is None or layout.key != key or layout.labels_source is not labels:
        message, title = _approval_message_with_title(call, review.arguments, labels)
        # Rows wrapped for other geometry, fonts or another language would not fit.
        kept = _shown(layout) if layout is not None and layout.key == key else ((), ())
        layout = _ReviewLayout(key, labels,
                               iterator=_summary_rows(message, title, width, size, font, iter_wrap, scale, selectable),
                               kept=kept)
        review.layouts[owner] = layout
    # At least one step per call: when this call's own work (or a loaded machine) has already spent the shared tick
    # budget, the layout still advances, so an approval card always finishes laying out.
    stepped = False
    while layout.iterator is not None and (time.monotonic() < deadline or not stepped):
        stepped = True
        try:
            layout.rows.append(next(layout.iterator))
        except StopIteration as complete:
            if layout.summary_pending:
                title, title_count, message, body, selection_rows = complete.value
                layout.summary = _ReviewSummary(title, tuple(layout.rows), tuple(layout.rows[title_count:]),
                                                body, selection_rows)
                layout.rows, layout.summary_pending = [], False
                lines = _detail_lines(call.name, review.arguments, labels, message, title)
                layout.iterator = _detail_rows(lines, width, size - 1, details_font, iter_wrap, scale)
            else:
                layout.details, layout.rows, layout.iterator = tuple(layout.rows), [], None
    if layout.preview:  # Own rows replace kept ones part by part; Details only once complete.
        layout.kept = ((), () if layout.details else layout.kept[1])
    return layout.iterator is not None


def _ordinary_details(call, arguments, labels, width, size, font, wrap, scale):
    with rtl_isolate.capture_sources():
        before, repeated, after = approval_detail_parts(call.name, arguments, labels, named_attachment=True)
        title = _owned_title(repeated) if repeated is not None else None
    if title is None or title.source is None:
        details = before + (repeated or "") + after if before or repeated else after
        return wrap(details, width, size, font) if details else ()
    # Preserve the blank lines around the slot. The title can itself span paragraphs.
    lines = (before[:-1], title, after[1:]) if before else (title, after[1:])
    return tuple(_detail_rows(lines, width, size, font, wrap, scale))


def review_rows(call, owner, width, size, font, mono, wrap, expanded, *, scale=1.0):
    """Constant-size program lookup: no traversal, hashing, copying or wrapping.

    A layout for this geometry whose display labels are outdated still draws its
    complete rows (the same review) until the timer publishes the replacement.
    """
    if call.name in _PROGRAM_TOOLS:
        review = _current_review(call)
        layout = review.layouts.get(owner) if review else None
        key = _layout_key(call, width, size, font, detail_font(font, mono))
        if layout is None or layout.key != key:
            return (), ()
        summary, details = _shown(layout)
        return summary.preview if summary else (), details if expanded else ()
    arguments, labels = _review_arguments(call), getattr(call, "target_labels", None)
    message, title = _approval_message_with_title(call, arguments, labels)
    details = (_ordinary_details(call, arguments, labels, width, size - 1, detail_font(font, mono), wrap, scale)
               if expanded else ())
    return tuple(_summary_rows(message, title, width, size, font, wrap, scale)), details


def review_card(call, owner, width, size, font, mono, wrap, expanded, *, scale=1.0, transcript=None):
    """The prepared title and body of a decision card, plus any complete Details."""
    if call.name in _PROGRAM_TOOLS:
        preview, details = review_rows(call, owner, width, size, font, mono, wrap, expanded)
        if not preview:
            return None, (), ()
        summary, _ = _shown(_current_review(call).layouts[owner])
        if transcript is not None and summary.selectable:
            transcript["_transcript_text"] = summary.source
            return summary.title, summary.selectable, details
        return summary.title, summary.body, details
    arguments, labels = _review_arguments(call), getattr(call, "target_labels", None)
    message, title = _approval_message_with_title(call, arguments, labels)
    details = (_ordinary_details(call, arguments, labels, width, size - 1, detail_font(font, mono), wrap, scale)
               if expanded else ())
    body = _body_text(message)
    if transcript is not None:
        from . import chat_selection
        transcript["_transcript_text"] = body
        # Part of the body; the card also draws it above Approve and offers Approve only while that copy is seen.
        transcript["disclosure"] = message.get("disclosure") or ""
        return title, chat_selection.wrap(body, width, size, font, scale), details
    return title, wrap(body, width, size, font), details


def preview_text(call):
    """What an approval card says before its Details: title, body (its usage label included) and warning, as
    ``approval_message`` words them. The plain card a broken one falls back to says the same (``chat_guard``)."""
    message = approval_message(call.name, _review_arguments(call), getattr(call, "usage_label", ""),
                               target_labels=getattr(call, "target_labels", None), chat_id=getattr(call, "chat_id", ""),
                               usage_route=_usage_route(call))
    return rtl_text.join_lines(message["title"], _body_text(message))


def details_preparing(call, owner):
    """Whether a program's Details are not yet complete for this canvas.

    Partial Details are never drawn; the card says they are being prepared.
    """
    if call.name not in _PROGRAM_TOOLS:
        return False
    review = _current_review(call)
    layout = review.layouts.get(owner) if review else None
    return layout is not None and not _shown(layout)[1]


CANVAS_INSET = 64   # A program card's rows are this much narrower than the chat (chat_card_draw.REVIEW_INSET).


def canvas_geometry(area, region, scale=None):
    """Review width in unscaled canvas units, less the card's inset, and the canvas text size."""
    from . import chat_view
    scale = chat_view.ui_scale() if scale is None else scale
    return (max(40, region.width / scale - CANVAS_INSET),
            max(12, int(area.spaces.active.font_size * 0.8)))


def prepare_canvas_reviews():
    """Existing canvas timer hook; font calls remain on Blender's main thread."""
    import bpy
    from . import approval_wait, canvas_wrap, chat_view, console, ui
    controller = ui.get_controller()
    call = approval_wait.awaiting(controller) if controller else None   # The call chat_blocks draws a card for.
    review = _current_review(call) if call is not None else None
    if review is None:
        if call is not None:
            clear_review(call)  # Release stale rows outside draw, including their unfinished iterator.
        return False
    areas = [area for _window, area in live_windows.window_areas(bpy.context.window_manager) if console.is_chat(area)]
    owners = {area.session_uid for area in areas}
    for owner in tuple(review.layouts):
        if owner not in owners:
            del review.layouts[owner]
    working = False
    deadline = time.monotonic() + 0.004
    # Window RNA does not expose the DPI that Blender applies on making a window drawable.
    scale = chat_view.ui_scale()
    iter_wrap = partial(canvas_wrap.iter_wrap, scale=scale)
    for area in areas:
        region = next((region for region in area.regions if region.type == 'WINDOW'), None)
        if region is not None:
            width, size = canvas_geometry(area, region, scale)
            previous = review.layouts.get(area.session_uid)
            preview, details = (previous.preview, previous.details) if previous else ((), ())
            working |= advance_review_layout(call, area.session_uid, width, size,
                                             chat_view._font, chat_view._mono, iter_wrap, deadline, scale=scale,
                                             selectable=canvas_wrap.selectable)
            current = review.layouts[area.session_uid]
            if current.preview is not preview or current.details is not details:
                region.tag_redraw()
    return working
