# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decal pictures GUI suite's stateless helpers (test_blender_decal_pictures_gui.py): its pictures, the chat's
hits and the person's clicks there, Blender's file browser driven as a person drives it, and the agent's script.
Split from the suite to keep it under the repo's 500 lines."""

import json

import bpy
import numpy as np

import qa_input

NAMES = ("badge.png", "scan.jpg", "ridges.png")
AGENT_PICTURE = "stamp.png"   # In a folder of its own: new to the scene when the agent adds it.


def window():
    return bpy.context.window_manager.windows[0]


def _save(folder, name, rgba, file_format):
    height, width = rgba.shape[:2]
    image = bpy.data.images.new("draw " + name, width, height, alpha=True)
    image.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    image.filepath_raw, image.file_format = str(folder / name), file_format
    image.save()
    bpy.data.images.remove(image)


def draw_pictures(folder, agent_folder):
    """Four pictures none of which was used while the feature was built: a shield with transparency, dark marks on
    paper (JPEG), a ridged height field, and the agent's stamp."""
    folder.mkdir(parents=True, exist_ok=True)
    agent_folder.mkdir(parents=True, exist_ok=True)
    y, x = np.mgrid[0:240, 0:240] / 240.0
    badge = np.zeros((240, 240, 4))
    shield = (np.abs(x - 0.5) < 0.35) & (y > 0.15 + np.abs(x - 0.5) ** 2 * 2.4) & (y < 0.85)
    badge[shield] = (0.9, 0.55, 0.05, 1.0)
    badge[shield & (np.abs(x - 0.5) < 0.06)] = (0.1, 0.1, 0.12, 1.0)
    _save(folder, "badge.png", badge, 'PNG')
    y, x = np.mgrid[0:200, 0:600] / np.array([200.0, 600.0])[:, None, None]
    scan = np.empty((200, 600, 4))
    scan[...] = (0.94, 0.92, 0.86, 1.0)
    scan[(np.abs(y - 0.5) < 0.22) & (np.mod(x * 7, 1.0) < 0.55) & (x > 0.08) & (x < 0.92)] = (0.12, 0.05, 0.05, 1.0)
    _save(folder, "scan.jpg", scan, 'JPEG')
    y, x = np.mgrid[0:160, 0:320] / np.array([160.0, 320.0])[:, None, None]
    ridges = np.clip(np.sin(x * np.pi * 10) * 0.5 + 0.5, 0, 1) * (np.abs(y - 0.5) < 0.4)
    _save(folder, "ridges.png", np.dstack([ridges] * 3 + [np.ones_like(ridges)]), 'PNG')
    y, x = np.mgrid[0:128, 0:128] / 128.0
    stamp = np.zeros((128, 128, 4))
    ring = np.abs(np.hypot(x - 0.5, y - 0.5) - 0.32) < 0.07
    stamp[ring] = (0.7, 0.05, 0.1, 1.0)
    _save(agent_folder, AGENT_PICTURE, stamp, 'PNG')


AGENT_CODE = """import bpy, json, os
obj = bpy.data.objects['Crate']
folder = %r
bpy.ops.angelo.decal_add_images(directory=folder, files=[{'name': %r}])
path = os.path.normpath(os.path.join(folder, %r))
image = next(i for i in bpy.data.images if os.path.normpath(bpy.path.abspath(i.filepath)) == path
             and i.get('angelo_decal_derived') is None)
with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
    bpy.ops.angelo.decal_place(images=[{'name': image.name}], towards=(0.0, -1.0, 0.0))
made = [o for o in bpy.data.objects if o.angelo_decal.is_decal and o.angelo_decal.image == image]
result = {'made': [o.name for o in made],
          'checks': [c for o in made for c in json.loads(o.angelo_decal.facts)['checks']]}
"""


def agent_code(folder):
    return AGENT_CODE % (str(folder), AGENT_PICTURE, AGENT_PICTURE)


# -- the chat: its drawn hits and the person's clicks there ---------------------------------------------------
def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def hits():
    from angelo_agent import chat_view
    state = chat_view._views.get(chat()[0].session_uid, {})
    return state.get("popup_hits", []) + state.get("hits", [])


def point(action=None, value=None):
    _, region = chat()
    rect = next((r for r, a, v in hits() if (action is None or a == action) and (value is None or v == value)), None)
    return None if rect is None else qa_input.chat_point(region, rect)


def click(action=None, value=None):
    from angelo_agent import chat_view
    _, region = chat()
    found = next(((r, a) for r, a, v in hits() if (action is None or a == action) and (value is None or v == value)),
                 None)
    assert found is not None, "not drawn: %s %s" % (action, value)
    qa_input.window_click(window(), region, found[0], found[1], scale=chat_view.ui_scale())


def send(text):
    area, region = chat()
    area.spaces.active.history[-1].body = text
    x, y = region.x + region.width // 2, region.y + 60
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='RET', value=value, x=x, y=y)


def controller():
    from angelo_agent import ui
    return ui.get_controller()


def idle():
    c = controller()
    return not c.busy and not (c._worker and c._worker.is_alive()) and not c.pending


def rows(tool):
    return [m for m in controller().state["messages"] if m.get("tool") == tool]


def turn_requests(state_folder):
    path = state_folder / "codex-requests.jsonl"
    found = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
    return [row for row in found if row["method"] == "turn/start"]


# -- Blender's file browser, as a person drives it ------------------------------------------------------------
def file_browser():
    for win in bpy.context.window_manager.windows:
        area = next((a for a in win.screen.areas if a.type == 'FILE_BROWSER'), None)
        if area is not None:
            return win, area
    return None


def browser_directory():
    directory = file_browser()[1].spaces.active.params.directory
    return directory.decode("utf-8", "surrogateescape") if isinstance(directory, bytes) else directory


def go_to(folder):
    """The browser shows ``folder`` (as its path bar does once a person types it; Return there would accept the
    browser at once), its list read again."""
    win, area = file_browser()
    area.spaces.active.params.directory = str(folder).encode("utf-8")
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.file.refresh()


def select_all_files():
    """A over the browser's file list: every listed picture selected."""
    win, area = file_browser()
    region = next(r for r in area.regions if r.type == 'WINDOW')
    x, y = region.x + region.width // 2, region.y + region.height // 2
    win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    for value in ('PRESS', 'RELEASE'):
        win.event_simulate(type='A', value=value, x=x, y=y)


def accept():
    win, _area = file_browser()
    x, y, w, h = qa_input.region_button(win, "file.execute")
    qa_input.press(win, x + w / 2, y + h / 2)
