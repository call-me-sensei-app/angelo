# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card (``card_host``): every PBR map of the selected objects as a texture set, in one click.

Contract: doc/angelo/long_jobs.rst, "Texture sets". Opened by ``angelo.bake_maps``
from the chat bar's + menu and F3. Drawn with ``card_kit``, three phases like the
AI render card:

* **compose** (centred, modal): the selected meshes, each baked on its own or,
  with two or more selected, high to low: pairs read from their names
  (``bake_maps_names.pair_by_name``: "Crate_low" from "Crate_high") or else the
  others onto the active one, with distances Angelo measures unless the scene's
  cage or extrusion is set; one texture set for every object; every map the
  materials use or a chosen list, and the mesh maps; packing, size, file format
  and 16 bits, margin, and a baked material. Bake is the person's approval of
  exactly that job (as F12 is a render's).
* **running** (the 3D view's corner, non-modal): the job's own progress; Stop
  cancels it, Close leaves it running (its chat card and status bar item stay).
* **done / failed** (corner): Open Folder, Use Baked Material (assigns it to the
  object, one Undo step), or the reason.

It holds the objects it bakes by identity (``card_identity``; doc/angelo/ui_kit.rst, "Cards hold user data by
identity"): a renamed one is followed, a deleted one refuses Bake and Use Baked Material with its name, and another
object that takes an old name, in any scene, is never baked or given the material.

It acts on the objects it bakes, so it keeps clear of them (``card_keep_clear``,
read as it draws): composing, it stands where it hides least of them
(``place_beside``); in the corner it opens folded to a title saying what it holds
when every corner would hide too much of them (``bake_maps_card_corner``,
``card_fold``).

The job is the agent's ``BAKE_MAPS`` (``job_bake_maps``), started through the same
manager, so it shares one queue, Cancel and the chat's job card.
"""

import bpy
from bpy.types import Operator

from .bake_maps_card_corner import retries
from . import card_fold, card_kit as kit, card_kit_fit as kit_fit, card_keep_clear as keep
from . import bake_maps_card_corner as corner
from . import bake_maps_card_output as output_options
from . import bake_maps_card_targets as target_options
# Named here too, as before the split (the card states suite and others read them from the card's module).
from .bake_maps_card_targets import ATLAS, ATLAS_WHY, EACH, HIGH_TO_LOW, ONTO, PAIRS, PAIRS_SCENE  # noqa: F401
from .input_policy import modal_options
from .bake_maps_names import pair_by_name, selection
from .bake_maps_spec import MATERIAL_CHANNELS, MESH_CHANNELS, card_request
from .card_identity import GONE
from .bake_maps_text import CHANNEL_LABELS, NEED_LIGHT_PASS, admission_refusal, folder_text
from .ui_text import iface_, n_

WIDTH, CORNER_WIDTH = 540, 380
TITLE = n_("Bake every map")
SUBTITLE = n_("Each PBR map the materials use, as a texture set in {folder}. Your materials and images stay as "
              "they are.")
NO_SELECTION = n_("Select one or more meshes with UVs and materials, then open Bake Maps again.")
MESH_MAPS = n_("Mesh maps for texturing")
AUTO_MAPS = n_("Every map the materials use")
AUTO_WHY = n_("Base color, metallic and roughness, plus normal, emission, alpha, AO, height, transmission, coat, "
              "sheen, specular and subsurface where present")
BAKE, CANCEL, CLOSE, STOP = n_("Bake"), n_("Cancel"), n_("Close"), n_("Stop")
RUNNING = n_("Baking the texture set")
RUNNING_WHY = n_("{maps} of {objects}. You can keep working; Stop discards it.")
DONE = n_("Your texture set is ready")
DONE_WHY = n_("{count} files in {folder}.")
FAILED = n_("The texture set wasn't baked")
STOPPED = n_("Stopped")
NO_UV, NO_UV_WHY = n_("{name} has no UV map"), n_("Unwrap it before baking; Bake waits until every object to bake onto "
                                                   "has one.")
UNWRAP = n_("Unwrap {name}")
OPEN, USE = n_("Open Folder"), n_("Use Baked Material")
OPTIONS = "bake_options"   # The scroll section of its options (card_kit_section).
WARN, ERROR = "warn", "error"   # i18n: notice kinds (ui_kit_status), never shown


class BakeMapsCard(kit.BaseCard):
    kind, priority, cancel_action, default_action, outside_dismisses = "bake_maps", 50, "close", None, False
    # Bake, Unwrap, Use and Again work on its window's scene: only while that is the card's own (card_scene).
    scene_actions = frozenset({"bake", "unwrap", "use", "again"})
    drag_action = "move_card"   # Its title bar drags it in the corner phases (card_host_input.dragged).

    def __init__(self, objects, active):
        """``objects``/``active``: the selected meshes and the active one (blocks; a name is read once, now: the
        request). Held by identity under keys, their names now (``card_identity.Held``)."""
        from .card_identity import Held
        self.phase, self.error, self.select_open = "compose", "", False
        self.held, keys = Held(collection="objects"), []
        for item in objects:
            block = bpy.data.objects.get(item) if isinstance(item, str) else item
            keys.append(self.held.add(block) if block is not None else item)
        given = list(objects)
        self.objects = keys
        self.active = keys[given.index(active)] if active is not None and active in given else None
        self.high_to_low, self.auto, self.maps = False, True, set(MATERIAL_CHANNELS)
        self.pairs = pair_by_name(self.objects) if len(self.objects) > 1 else None   # [(low, [highs])] or None.
        self.atlas, self.mesh = False, set()
        from .bake_maps_card_pack import PackEditor
        from .bake_maps_card_light import LightEditor
        self.pack, self.light = PackEditor(), LightEditor()   # bake_maps_card_pack, bake_maps_card_light.
        self.packing, self.size, self.image_format = "SEPARATE", 2048, "PNG"
        self.deep, self.margin, self.material = False, 16, True
        self.job, self.record, self._version, self.refused = None, None, 0, False
        self.screen, self.fold, self.anchor = keep.NOTHING, card_fold.Fold(), None   # Keep clear of what it bakes.

    @property
    def modal(self):
        return self.phase == "compose"

    @property
    def animated(self):
        return self.phase == "running"

    def version(self):
        progress = round(self.record.get("progress", 0.0), 3) if self.record else 0
        found = self.held.resolve()   # Once per draw: follows renames for every name it shows.
        missing = tuple(self.missing_uvs()) if self.phase == "compose" else ()   # An unwrap elsewhere redraws it.
        names = tuple(self.held.label(key) for key in self.objects)   # A rename lays it out again.
        self.screen = keep.view_screen([found.get(key) for key in self.objects])   # Where it is, as it draws.
        light = self.light.version(self._node_selection()) if self.phase == "compose" else None
        return (self._version, self.phase, self.select_open, progress, self.pack.version(), missing, self.screen,
                self.fold.folded, self.anchor, light, names)

    def shown(self, keys):
        """The held objects' names now, joined, the first six (``Held.label``: refreshed as the card draws)."""
        keys = list(keys)
        return ", ".join(self.held.label(key) for key in keys[:6]) + (" …" if len(keys) > 6 else "")

    def blocks(self, keys):
        """``{key: object or None}``: the held objects, never another one of the same name."""
        return self.held.resolve(keys)

    def stops_while_locked(self):
        """The job its Stop ends while a job locks the interface (card_host_locked; its check's pictures render with
        Lock Interface), or None: its own job while the job manager runs it and it is not already stopping, read from
        the manager, never from the card's last poll (the review of 3ebfb6d2fba: a job that ended in between)."""
        from . import job_ui
        jobs = job_ui.manager(create=False) if self.phase == "running" and self.job else None
        record = jobs.active() if jobs is not None else None
        running = record is not None and record.get("id") == self.job and record.get("status") != "stopping"
        return self.job if running else None

    def drag(self, x, top):
        """Dragged by its title bar (``card_host_input.dragged``: region pixels, y up, the card's top-left): it stays
        where it is let go, until the card closes."""
        self.anchor = (x, top)

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        if self.phase != "compose":
            return corner.layout(self, view, region_w, region_h, scale, ui)
        from .ui_text import is_rtl
        _keep_clear, target, edges = self.screen

        def plan(size):   # Modal: centred, or beside what it bakes when centred would hide it.
            # Taller than its room, its options scroll and its heading, notices and buttons stay in view. The room is
            # the kit's own (card_room.place: the headers over the view's top, Adjust Last Operation and the shelf):
            # where the first guess leaves the card too tall, the kit scrolls the whole card in exactly that room, so
            # the options are given it once more; only a room too small for them keeps the kit's whole-card scroll.
            room = region_h - getattr(ui, "bottom_inset", 0.0) - (16 + kit_fit.EDGE) * size
            followed, scroll = getattr(ui, "followed", None), dict(ui.scroll)
            for _attempt in range(2):   # Each attempt follows Tab as the first did (the kit's auto_scroll tries).
                ui.followed, ui.scroll = followed, dict(scroll)
                builder = self._compose(view, size, region_w, ui)
                builder.limit(room, kit_fit.MIN_WINDOW)   # As little as the kit's own scroll keeps: Bake in view.
                placed = keep.place_beside(builder, region_w, region_h, target, is_rtl(), edges)[0]
                if OPTIONS in placed.scroll or not placed.full_height:
                    break
                room = placed.card[3]
            return placed
        return kit.fit(plan, region_w, region_h, scale)

    def _heading(self, b, icon, title, subtitle):
        corner.heading(b, icon, title, subtitle)

    def _label(self, b, text):
        b.paragraph(text, 12.5, x=b.pad + 2 * b.s)
        b.y += 4 * b.s

    def _grid(self, b, action, channels, chosen, column, labels=CHANNEL_LABELS):
        """Checkboxes in two columns, a row at a time (the taller of each pair sets the row)."""
        for row in range(0, len(channels), 2):
            top, bottom = b.y, b.y
            for index, channel in enumerate(channels[row:row + 2]):
                b.y = top
                b.checkbox(action, channel, iface_(labels[channel]), channel in chosen,
                           x=b.pad + index * (column + 12 * b.s), width=column)
                bottom = max(bottom, b.y)
            b.y = bottom + 2 * b.s

    def _compose(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=26)
        folder = self.request()["output"] if self.objects else ""   # As the done card names it; a taken one moves on.
        self._heading(b, "maps", iface_(TITLE), iface_(SUBTITLE, folder=folder_text(folder)))
        if not self.objects:
            b.notice(WARN, iface_(NO_SELECTION))
            b.gap(18)
            b.buttons([("close", None, iface_(CLOSE), "primary", True)])
            b.close_button("close")
            return b
        b.paragraph(self.shown(self.objects), 13, kit.TEXT)
        b.gap(10)
        b.scroll_begin(OPTIONS)   # The options scroll when the card is taller than its view; the rest stays put.
        target_options.draw(self, b)
        b.toggle("auto", None, iface_(AUTO_MAPS), self.auto, caption=iface_(AUTO_WHY))
        column = (b.inner - 12 * b.s) / 2
        if not self.auto:
            b.gap(6)
            self._grid(b, "map", MATERIAL_CHANNELS, self.maps, column)
        b.gap(12)
        self._label(b, iface_(MESH_MAPS))
        self._grid(b, "mesh", MESH_CHANNELS, self.mesh, column)
        b.gap(12)
        output_options.draw(self, b, view, column)
        b.gap(10)
        self.pack.draw(b)
        b.gap(10)
        found = self._node_selection()
        self.light.draw(b, found, lambda b, action, values, labels, chosen:
                        self._grid(b, action, values, chosen, column, labels), high_to_low=self.high_to_low)
        b.scroll_end()
        missing = self.missing_uvs()
        if missing:
            b.gap(10)
            name = self.held.label(missing[0])
            b.notice(WARN, iface_(NO_UV, name=name), iface_(NO_UV_WHY),
                     actions=[("unwrap", missing[0], iface_(UNWRAP, name=name), "secondary")])
        if self.error:
            b.gap(10)
            b.notice(ERROR, self.error)
        valid_passes = self.light.valid()
        if not valid_passes:
            b.gap(10)
            b.notice(WARN, iface_(NEED_LIGHT_PASS))
        b.gap(18)
        # Bake waits for every object to bake onto to have UVs, and after a refusal until something changes.
        chosen = self.auto or self.maps or self.mesh or self.light.count()
        ready = bool(chosen) and valid_passes and not missing and not self.refused
        b.buttons([("close", None, iface_(CANCEL), "secondary", True),
                   ("bake", self.light.node, iface_(BAKE), "primary", ready)])
        b.close_button("close")
        return b

    # -- input ---------------------------------------------------------------------------------------------
    def _close_lists(self, keep_open=None):
        self.select_open = self.select_open and keep_open == "packing_open"
        self.pack.open = self.pack.open if keep_open == "pack_open" else None
        self.light.open = self.light.open and keep_open == "light_output_open"

    def editor_fields(self):   # card_host_input._fields: the Pack name, while its keys are the card's (key_event).
        return (self.pack.name,) if self.phase == "compose" else ()

    def _picker_shown(self):
        if self.phase != "compose" or self.fold.folded or not self.objects:
            return False
        return (self.select_open or (self.pack.expanded and self.pack.open is not None)
                or (self.light.expanded and self.light.open and self.light.node is not None))

    def key_event(self, event, host):
        if self.phase != "compose" or self.fold.folded or not self.objects:
            return False
        if self._picker_shown():
            if event.type in {'ESC', 'TAB'}:
                self._close_lists()
                self._version += 1
            return True   # Only a picker currently shown owns keys (never an invisible one after Bake/fold).
        if self.pack.expanded and self.pack.key_event(event, lambda: bpy.context.window_manager.clipboard):
            host.redraw()
            return True
        return False

    def act(self, action, value, host):
        if self.pack.act(action, value) or self.light.act(action, value, self._node_selection):
            if action in {"pack_open", "light_output_open"}:
                self._close_lists(keep_open=action)
                self.pack.name.editing = False
            elif action == "pack_name":
                self._close_lists()
        elif action == "mode":
            self.high_to_low = value == "high"
            self._close_lists()
            self.light.update_node(self._node_selection())
        elif action == "auto":
            self.auto = not self.auto
        elif action == "map":
            self.maps ^= {value}
        elif action == "mesh":
            self.mesh ^= {value}
        elif action == "atlas":
            self.atlas = not self.atlas
        elif action == "size":
            self.size = int(value)
        elif action == "format":
            self.image_format = value
        elif action == "deep":
            self.deep = not self.deep
        elif action == "margin":
            self.margin = int(value)
        elif action == "material":
            self.material = not self.material
        elif action == "packing_open":
            self._close_lists(keep_open=action)
            self.pack.name.editing = False
            self.select_open = not self.select_open
        elif action == "packing_close":
            self.select_open = False
        elif action == "packing":
            self.packing, self.select_open = value, False
        elif action == "bake":
            self._bake(host, value)
        elif action == "again" and self.phase == "failed" and retries(self.record or {}):   # The choices, again.
            self.phase = "compose"
            self._bake(host, self.light.node)
        elif action == "stop":
            from . import job_ui
            from .job_spec import JobRequestError
            if self.job:
                try:   # A person's Stop, as the chat card's; at once (a set stopped only during its check is kept).
                    job_ui.manager().cancel(self.job, by="user")
                    self.phase = "stopping"
                except JobRequestError:   # It ended meanwhile: nothing to stop; the card's poll shows its end.
                    pass
        elif action == "unwrap":
            from .bake_maps_card_unwrap import unwrap
            unwrap(self, value, host)
        elif action == "open":
            from . import job_ui
            try:
                job_ui.open_output(self.record)
            except Exception as error:   # Moved or deleted since: said on the card.
                self.error = str(error)
        elif action == "use":
            self._use_material()
        elif action in {"collapse", "expand"}:   # The chevron, or a click on the folded title row.
            self.fold.toggle()
            self._close_lists()
            self.pack.name.editing = False
        elif action in {"close", "dismiss"}:
            host.close("closed")
            return
        if action != "bake":
            self.refused = False   # A change since the refusal: Bake is the person's to try again.
        self._version += 1
        host.redraw()

    def missing_uvs(self):
        """The objects to bake onto that have no UV map (the job would refuse them), in order."""
        return [key for key, obj in self.blocks(self.aimed()).items()
                if obj is not None and obj.type == 'MESH' and not obj.data.uv_layers]

    def aimed(self):
        return target_options.aimed(self)

    def request(self):
        """The job request this card's choices make (``bake_maps_spec.card_request``)."""
        aimed = self.aimed()
        request = card_request(self.size, self.packing, self.image_format, self.margin, self.material,
                               None if self.auto else self.maps, self.deep,
                               bpy.path.clean_name(self.held.label(self.active or aimed[0])) or "Object", self.mesh,
                               self.atlas and len(aimed) > 1, self.pack.files())
        return dict(request, **self.light.fields(self._node_selection() if self.light.node else None))

    def _node_selection(self):
        return target_options.node_selection(self)

    def _bake(self, host, shown_node):
        if self.phase != "compose":
            return
        found = self.blocks(self.objects)
        gone = [key for key, obj in found.items() if obj is None]
        if not self.objects or gone:   # Deleted since it was selected: never another object of its name.
            self.error = iface_(GONE, name=self.held.label(gone[0])) if gone else iface_(NO_SELECTION)
            return
        arguments = self.request()
        if self.light.node != shown_node:
            return   # The click was drawn for a different node choice.
        from . import job_host, job_ui, ui
        from .bake_maps_nodes import OUTPUTS_CHANGED, bound_maps
        from .job_spec import JobRequestError

        arguments.update(target_options.fields(self, found))
        controller, window = ui.get_controller(), host.window()
        try:
            # The agent's own admission (job_host): the same refusals, and a taken folder name gets the next free one.
            request, runner = job_host._admit(controller, window, arguments, person=True)
            if shown_node is not None and tuple(
                    choice for choice, _file in bound_maps(runner.node_bindings)) != (shown_node,):
                raise JobRequestError(OUTPUTS_CHANGED, code="STALE_REVISION")
            record = job_ui.manager().submit(controller.state["id"], "", request, runner)
        except (JobRequestError, RuntimeError, ReferenceError) as error:
            self.error = admission_refusal(error)
            # Bake waits until something changes; a busy file is no refusal of these choices (review r23).
            self.refused = getattr(error, "code", None) != "WRITER_BUSY"
            return
        self._close_lists()
        self.pack.name.editing = False
        self.job, self.record, self.phase, self.error = record["id"], record, "running", ""
        job_ui.redraw()
        host.after(0.5, lambda: _poll(self, host))

    def _use_material(self):
        from .bake_maps_card_use import use   # By identity, in the card's own scene, all checked first.
        use(self)

def _poll(card, host):
    """While the card is open: follow its job and show its result when it ends."""
    from . import job_ui
    from .job_store import TERMINAL
    record = job_ui.manager().record(card.job) if card.job else None
    if record is None:
        return None
    card.record = record
    if record["status"] in TERMINAL:
        if record["status"] == "done":
            card.phase = "done"   # It finished before a Stop reached it: its files are there.
        elif record["status"] == "cancelled" or card.phase == "stopping":
            card.phase = "stopped"   # Stopped here or from the chat: nothing was published.
        else:
            card.phase = "failed"
        card._version += 1
        host.redraw()
        return None
    card._version += 1
    host.redraw()
    return 0.5


class ANGELO_OT_bake_maps_note(Operator):
    """The texture-set job's own report after each bake: Blender's bake reports that its map was "saved to internal
    image, save it externally or pack it", which is about the job's scratch image, removed at once; the latest report
    is the one the top bar shows, so this one replaces it. Modal for one timer tick: Angelo shows a report only from
    an operator it runs itself (one that Python calls has its reports printed, never shown)."""
    bl_description = ""   # No tooltip. Blender shows a class docstring as one; this one is a note for developers.
    bl_idname = "angelo.bake_maps_note"
    bl_label = "Bake Maps Progress"
    bl_options = {'INTERNAL'} | modal_options(bl_idname)   # Auto-save never waits for it (input_policy).

    done: bpy.props.IntProperty(options={'SKIP_SAVE'})
    total: bpy.props.IntProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        self._timer = context.window_manager.event_timer_add(0.01, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type != 'TIMER':   # Passes every event on: it only waits for its own tick.
            return {'PASS_THROUGH'}
        from .ui_text import rpt_
        context.window_manager.event_timer_remove(self._timer)
        self.report({'INFO'}, rpt_("Baking the texture set: {done} of {total} bakes done", done=self.done,
                                   total=self.total))
        return {'FINISHED'}

    def cancel(self, context):
        """Blender ends it before its tick (a file loads, its window closes): its timer goes with it."""
        try:
            context.window_manager.event_timer_remove(self._timer)
        except Exception:   # Freed with its window already.
            pass


class ANGELO_OT_bake_maps(Operator):
    bl_idname = "angelo.bake_maps"
    bl_label = "Bake Maps"
    bl_description = ("Bake every PBR map the selected objects' materials use (base color, metallic, roughness, "
                      "normal, emission, alpha, AO, height) into a texture set, as a background job")

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active("bake_maps"):
            return {'FINISHED'}
        try:   # The meshes of one scene, the scene its card then bakes in.
            scope = card_scene.resolve(context)
            meshes, active = selection(scope)
            scope.take(meshes)
        except card_scene.Refused as why:
            self.report({'ERROR'}, str(why))
            return {'CANCELLED'}
        card_host.request(BakeMapsCard(meshes, active), scope=scope)
        card_host.pump(lambda: True)
        return {'FINISHED'}


def register():
    from . import chat_destinations
    bpy.utils.register_class(ANGELO_OT_bake_maps)
    bpy.utils.register_class(ANGELO_OT_bake_maps_note)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "bake_maps", n_("Bake maps…"), n_("Every PBR map of the selection as a texture set, packed for your engine"),
        glyph="bake_maps", order=24, section=chat_destinations.CREATE, operator="angelo.bake_maps",
        owner="bake_maps_card", opens="card"))


def unregister():
    from . import chat_destinations
    chat_destinations.unregister("bake_maps")
    bpy.utils.unregister_class(ANGELO_OT_bake_maps_note)
    bpy.utils.unregister_class(ANGELO_OT_bake_maps)
