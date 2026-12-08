# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex-reference geometry in logical pixels, independent of Blender rendering."""

from typing import NamedTuple


BUTTON = 28   # The toolbar's + and Send: never smaller, never overlapping.
BUTTON_GAP = 4   # The least room between them.
SIDE = 36   # Their centres from the chat's edges, where the chat has room.
CHIP_PITCH, CHIP_HEIGHT, CHIP_GAP = 50, 40, 10
CHIP_PICTURE, CHIP_CLOSE = 32, 26
# Picture and remove tap target, both insets, and room to start the title.
CHIP_MIN_WIDTH = CHIP_PICTURE + CHIP_CLOSE + 4 + 8 + 12


def toolbar_side(width):
    """The distance of + and Send's centres from the chat's edges: ``SIDE``, and in a chat too narrow for that (a
    large interface scale: 84 px at 1024 x 700 and Resolution Scale 4) closer to the edges, so the two keep their
    size and ``BUTTON_GAP`` between them; never past half a button from the edge (below 64 px nothing fits)."""
    return max(BUTTON / 2 + 2, min(SIDE, (width - BUTTON - BUTTON_GAP) / 2))


def slot_fits(geometry):
    """Whether the toolbar's third kept slot (``mic_x``: the mic, End voice, or a turn's send arrow) fits between + and
    Send with ``BUTTON_GAP`` on both sides: from a 140 px chat with ``SIDE`` (2.2.0 review C-M1: below that End voice
    was drawn on top of +, at 1024 x 700 and Resolution Scale 3 or 4)."""
    half = BUTTON / 2
    return (geometry["mic_x"] - half >= geometry["plus_x"] + half + BUTTON_GAP
            and geometry["mic_x"] + half + BUTTON_GAP <= geometry["send_x"] - half)


def kept_controls(geometry, voice_active=False, mic=False, steer=False):
    """Where the toolbar's kept buttons are drawn ({control: centre x}) and which fold into the + menu, in a chat with
    ``geometry`` (``composer_layout``): + (``attach``) and Send always; the third slot (``mic_x``) holds End voice
    while voice is on, else the mic (``mic``), else a turn's send arrow for a typed message (``steer``). Where no
    third button fits (``slot_fits``), End voice takes Send's place until it ends, and the mic or the arrow folds into
    the + menu ("voice", "send"). No two of them ever overlap (2.2.0 review C-M1, C-S1)."""
    places, folded = {"attach": geometry["plus_x"], "send": geometry["send_x"]}, []
    wanted = "voice" if voice_active or mic else "steer" if steer else None
    if wanted and slot_fits(geometry):
        places[wanted] = geometry["mic_x"]
    elif voice_active:
        places["voice"] = places.pop("send")
    elif wanted:
        folded.append("voice" if wanted == "voice" else "send")
    return places, folded


def composer_layout(width, draft_rows=1, attachment_rows=0):
    height = 98 + max(0, min(8, draft_rows) - 1) * 22 + attachment_rows * CHIP_PITCH
    side = toolbar_side(width)
    inset = max(2, min(15, side - 21))   # The composer's own margin follows its buttons in (15 where there is room).
    return {"rect": (inset, 20, width - 2 * inset, height), "radius": 22,
            "input_x": 28, "toolbar_y": 42, "plus_x": side,
            "approval_x": side + 30, "mic_x": width - side - 36, "send_x": width - side,
            "bubble_max_width": (width - 32) * 0.7, "message_left": 16, "message_right": 16}


def chip_columns(width):
    """Keep both controls usable when a pair of pictures and remove buttons cannot share the row."""
    inset = max(4, min(28, (width - CHIP_MIN_WIDTH) / 2))
    columns = 2 if width - 2 * inset >= 2 * CHIP_MIN_WIDTH + CHIP_GAP else 1
    return inset, columns, (width - 2 * inset - (columns - 1) * CHIP_GAP) / columns


SEAM = 1   # Layout units between a row of controls and the composer card painted over its edge (chat_covers).


class BandBudget(NamedTuple):
    transcript: float
    reconnect: float
    history: float
    usage: float
    pill_count: int
    gap: float


def transcript_reserve(room, line_height, history, usage, reconnect, compact_reconnect, pill_heights, padding):
    """Allocate whole bands above the usable composer, leaving a seam for its paint-over rule."""
    spare = max(0, room)
    line = line_height if line_height <= spare else 0
    spare -= line
    row = compact_reconnect if compact_reconnect + SEAM <= spare else 0
    seam = SEAM if row else 0
    spare -= row + seam
    history_height = history if history <= spare else 0
    spare -= history_height
    count = max(index for index, height in enumerate(pill_heights) if height <= spare)
    gap = pill_heights[count]
    spare -= gap
    meter = usage if (usage <= spare and history_height == history and row == compact_reconnect
                      and count == len(pill_heights) - 1) else 0
    spare -= meter
    if row and reconnect - row <= spare:
        spare -= reconnect - row
        row = reconnect
    return BandBudget(line, row, history_height, meter, count, gap + seam + min(spare, padding))
