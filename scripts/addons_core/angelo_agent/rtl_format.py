# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interpolate interface fields without losing their reading order or retained quote ranges."""

from string import Formatter
from typing import NamedTuple

from . import rtl_text as rtl
from .rtl_isolate import Source, clipboard_source, directed, explicit_source, literal_source


def unit(value):
    """A translated sentence flows inline. Other strings are independently directed fields."""
    if rtl.source_record(value) is not None:
        source = rtl.inline_source(value)
        if not rtl.has_rtl(source.text) and source.text == rtl.strip_isolates(source.text):
            return directed(source, rtl._FSI)
        return source
    if rtl.is_visual(value):
        return rtl.inline_source(value)
    return Source(rtl.isolate_left_to_right(value) if rtl.is_path(value) else rtl.isolate(value))


def _bound_signs(template):
    """Keep a sign or unit written onto a placeholder with the value it introduces."""
    out, last = [], 0
    for start, end in rtl.bound_fields(template):
        out.extend((template[last:start], rtl.isolate_left_to_right(template[start:end])))
        last = end
    return "".join([*out, template[last:]])


def _source_prefix(record, size):
    """Apply string precision in authored characters and close any cut layout isolates."""
    controls = tuple((index, mark) for i, (index, mark) in enumerate(record.controls) if index + i < size)
    stop = rtl.marked_index(record.text, size - len(controls))
    spans = tuple((first, min(last, stop), depth) for first, last, depth in record.fragments if first < stop)
    return explicit_source(record.text[:stop], spans, controls)


def _format_source(record, spec, *, arabic):
    if not spec:
        return record
    value = clipboard_source(record)
    # Python determines precision, the fill, and the split of centered padding. Use a character distinct
    # from the fill so even padding identical to the actual text has unambiguous boundaries.
    sample = "Y" if spec.startswith("X") else "X"
    padded = format(sample * len(value), spec)
    size = padded.count(sample)

    def padding(text):
        source = literal_source(text)
        # The filler can have its own shaping direction while occupying an LTR
        # slot beside the field. Keep its run independent on each side.
        return directed(source, rtl._LRI) if not arabic and rtl.has_rtl(source.text) else source

    if not size:
        return padding(padded)
    start = padded.index(sample)
    field = _source_prefix(record, size) if size < len(value) else record
    return rtl.join_sources((padding(padded[:start]), field, padding(padded[start + size:])))


def _format_field_source(record, spec, *, arabic):
    if not arabic and rtl.has_rtl(record.text):
        record = directed(record, rtl._RLI)
    field = _format_source(record, spec, arabic=arabic)
    # The completed field occupies one LTR slot between template affixes.
    return directed(field, rtl._LRI) if not arabic and rtl.has_rtl(field.text) else field


class _PlainField(NamedTuple):
    value: object
    conversion: str | None
    spec: str
    formatted: str

    def source(self, formatter, *, arabic):
        if arabic:
            source = literal_source(self.formatted)
            if issubclass(type(self.value), str):
                # Python already converted and formatted this subclass. Give the completed
                # field its own direction without calling back into the value.
                return directed(source, rtl._LRI if rtl.is_path(source.text) else rtl._FSI)
            return source
        if type(self.value) is not str:
            return literal_source(self.formatted)
        if rtl.is_visual(self.value):
            # Preserve the established inverse when a detached display value
            # flows beside an owned field.
            source = unit(self.value)
            if self.conversion not in (None, "s"):
                source = literal_source(formatter.convert_field(clipboard_source(source), self.conversion))
        elif self.conversion in (None, "s") and rtl.has_rtl(self.formatted):
            source = directed(literal_source(self.value), rtl._LRI if rtl.is_path(self.value) else rtl._FSI)
        else:
            return literal_source(self.formatted)
        return _format_field_source(source, self.spec, arabic=arabic)


class _SourceFormatter(Formatter):
    """Record top-level parts while Formatter evaluates fields and nested specs in order."""

    def __init__(self, arabic):
        self.arabic = arabic
        self.depth = 0
        self.owned = False
        self.parts = []

    def parse(self, template):
        self.depth += 1
        try:
            for part in super().parse(template):
                if self.depth == 1:
                    self.parts.append(Source(part[0]) if self.arabic else literal_source(part[0]))
                yield part
        finally:
            self.depth -= 1

    def convert_field(self, value, conversion):
        if self.depth == 1:
            self.field = value, conversion
            owned = rtl.source_record(value) is not None
            self.owned |= owned
            if owned or (self.arabic and type(value) is str):
                record = unit(value)
                if conversion not in (None, "s"):
                    record = literal_source(super().convert_field(clipboard_source(record), conversion))
                self.field_source = record
                return value
            self.field_source = None
        return super().convert_field(value, conversion)

    def format_field(self, value, spec):
        if self.depth == 1 and self.field_source is not None:
            self.parts.append(_format_field_source(self.field_source, spec, arabic=self.arabic))
            return ""
        formatted = super().format_field(value, spec)
        if self.depth == 1:
            self.parts.append(_PlainField(*self.field, spec, formatted))
        return formatted


def fill(template, fields, *, arabic=False):
    """Format each occurrence once and keep source from the fields that supply it."""
    if arabic:
        template = _bound_signs(rtl.to_logical(template))
    formatter = _SourceFormatter(arabic)
    formatted = formatter.format(template, **fields)
    if not arabic and not formatter.owned:
        return formatted
    record = rtl.join_sources(part.source(formatter, arabic=arabic) if isinstance(part, _PlainField) else part
                              for part in formatter.parts)
    if not arabic:
        record = (directed(record, rtl._LRI) if record.fragments or rtl.has_rtl(record.text)
                  else record._replace(text=rtl.strip_isolates(record.text)))
    if arabic and not (record.fragments or record.controls):
        return rtl.to_visual(record.text)
    return rtl.display_visual(*record, own=True)
