# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``Object.angelo_decal``: what makes an object a decal, and the watch that keeps decals on their hosts.

Contract: doc/angelo/decals.rst, "Moving and editing". A depsgraph update only sets flags (a decal whose box moved, a
host whose surface changed); a timer re-projects the flagged decals afterwards, at most every ``INTERVAL`` seconds and
never taking more than ``BUSY_SHARE`` of the time (a huge host re-fits less often, so a drag stays responsive),
so dragging a decal with G re-conforms it live without work inside the update. The decals' own mesh writes are
geometry updates of the decal, never transform ones, so they do not flag it again. Main thread only.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import PropertyGroup

INTERVAL = 1 / 30
BUSY_SHARE = 0.5     # Re-fitting may take at most this share of the time while a decal is dragged.
_dirty_decals, _dirty_hosts = set(), set()   # session_uid of decals and hosts to project again.
_posed_hosts = set()   # Animated hosts seen at a new frame: their cached surface is dropped, their decals kept.
_took = [0.0]   # The last pass's seconds (its delay follows from it).
_interval = [INTERVAL]   # The next pass's delay: longer when the last pass took long (a huge host), so a drag stays live.
_hosts = [None]      # session_uid of every object some decal sits on; None: read again from the file.
_decal_uids = [None]  # {session_uid: last_name} for objects carrying is_decal=True (O(D) & rename-safe!).
_frame = [None]      # The frame the last update was seen at: a frame step is animation, not an edit.


def _refresh_decal_index():
    host_uids = set()
    duids = {}
    for obj in bpy.data.objects:
        st = obj.angelo_decal
        if st.is_decal:
            duids[obj.session_uid] = obj.name
            if st.host is not None:
                host_uids.add(st.host.session_uid)
    _hosts[0] = host_uids
    _decal_uids[0] = duids


def hosts():
    """The session_uid of every object a decal sits on (read once, again after ``stale``). Keyed by session_uid, never
    by name: a renamed host stays watched, and a new object given a deleted host's name is not taken for it."""
    if _hosts[0] is None:
        _refresh_decal_index()
    return _hosts[0]


def stale():
    _hosts[0] = None
    _decal_uids[0] = None


def editable(obj):
    """Whether a decal can be written: not linked from a library (a linked decal keeps the mesh its file has)."""
    return getattr(obj, "is_editable", True) and (obj.data is None or getattr(obj.data, "is_editable", True))


def _poll_mesh(self, obj):
    return obj.type == 'MESH' and not obj.angelo_decal.is_decal


def _redraw(self, context):
    """A value only the decal's material reads (its opacity, through an Attribute node): redraw, no projection."""
    owner = self.id_data
    if isinstance(owner, bpy.types.Object):
        owner.update_tag(refresh={'OBJECT'})


def _look_changed(self, context):
    """Per-decal roughness or normal_strength: synchronously swap to/from ``|controls`` material when needed,
    detaching shared Alt+D meshes inside a transaction so sibling decals are never mutated."""
    from . import decal, decal_images, decal_journal, decal_spec
    owner = self.id_data
    if not isinstance(owner, bpy.types.Object) or not self.is_decal or not editable(owner):
        return
    host = self.host
    item = decal_images.item_of(owner)
    if host is not None and item is not None and host.type == 'MESH' and len(owner.data.polygons):
        try:
            with decal_images.transaction():
                wanted = decal._wanted_materials(owner, host, item)
                if [m for m in owner.data.materials] != wanted:
                    if owner.data.users > 1:
                        decal_journal.own_mesh(owner)
                    decal._assign_materials(owner, wanted)
        except (decal_spec.Refused, RuntimeError, ReferenceError):
            _changed(self, context)
            return
    owner.update_tag(refresh={'OBJECT'})


def _changed(self, context):
    owner = self.id_data
    stale()
    if isinstance(owner, bpy.types.Object) and self.is_decal:
        _dirty_decals.add(owner.session_uid)
        _schedule()


def _material_changed(self, context):
    """A material decal's Material field: bound to the material it names now (by identity from then on)."""
    from . import decal_material, decal_spec
    owner = self.id_data
    if isinstance(owner, bpy.types.Object):
        try:
            decal_material.bind_source(owner, self.material)
        except decal_spec.Refused:   # None or two of that name: unbound; its projection says why.
            owner.pop(decal_material.SOURCE, None)
    _changed(self, context)


def _use_changed(self, context):
    """A relief or normal map is masked by its transparency or not at all (its brightness is its relief)."""
    from . import decal_sources
    if self.use in ("RELIEF", "NORMAL_MAP") and self.mask not in decal_sources.RELIEF_MASKS:
        self.mask = 'AUTO'   # Its own update projects the decal again.
    _changed(self, context)


USES = (('COLOR', "Colors", "The picture's colors, as a sign or label"),
        ('RELIEF', "Relief", "The picture's brightness as height: raised where it is light"),
        ('NORMAL_MAP', "Normal Map", "The picture is a tangent-space normal map"),
        ('MASK', "Material Mask", "A material shown through the picture's shape"))
USE_CHOICES = (('AUTO', "Automatic", "As each picture reads: a normal map, else its colors"),
               ('COLOR', "Colors", "The picture's colors, as a sign or label"),
               ('RELIEF', "Relief", "The picture's brightness as height: raised where it is light"),
               ('NORMAL_MAP', "Normal Map", "The picture is a tangent-space normal map"),
               ('MASK', "Material Mask", "A material shown through the picture's shape"))   # An operator's: AUTO too.
MASKS = (('AUTO', "Automatic", "Transparency when the picture uses it, else the parts unlike a plain background, "
                               "else the whole picture"),
         ('ALPHA', "Transparency", "Shown where the picture is opaque"),
         ('LUMINANCE', "Light Parts", "Shown where the picture is light"),
         ('DARK', "Dark Parts", "Shown where the picture is dark, as ink on paper"),
         ('NONE', "Whole Picture", "The whole rectangle shows"))


PROJECTIONS = (('PLANAR', "Planar", "Box projection onto flat or gently curved surfaces (up to 89.9°)"),
               ('CONFORM', "Conform Wrap", "Isometric surface unfolding for pipes, bottles, corrugated sheets and limbs (up to 180°)"))


_updating_projection = [False]


def _projection_changed(self, context):
    if _updating_projection[0]:
        return
    _updating_projection[0] = True
    try:
        if self.projection == 'PLANAR' and self.angle > 89.9:
            self.angle = 80.0
        elif self.projection == 'CONFORM' and abs(self.angle - 80.0) < 1e-3:
            self.angle = 175.0
    finally:
        _updating_projection[0] = False
    _changed(self, context)


class AngeloDecalSettings(PropertyGroup):
    is_decal: BoolProperty(name="Decal", description="This object is a decal projected onto its host")
    host: PointerProperty(name="Host", type=bpy.types.Object, poll=_poll_mesh, update=_changed,
                          description="The surface the decal sits on")
    item: StringProperty(name="Library Item", description="The decal library item it draws")
    image: PointerProperty(name="Picture", type=bpy.types.Image, update=_changed,
                           description="A picture of your own the decal draws instead of a library item")
    use: EnumProperty(name="Use", items=USES, default='COLOR', update=_use_changed,
                      description="What the picture gives the decal")
    mask: EnumProperty(name="Mask", items=MASKS, default='AUTO', update=_changed,
                       description="Where the picture shows")
    finish: EnumProperty(name="Finish", update=_changed, items=(
        ('HOST', "Host's Finish", "Shade like the surface under it, with the decal's color (paint)"),
        ('OWN', "Own Finish", "A sticker with a finish of its own")), default='HOST')
    material: StringProperty(name="Material", update=_material_changed,
                             description="Material decals: the material shown through the decal's shape")
    opacity: FloatProperty(name="Opacity", min=0.0, max=1.0, default=1.0, subtype='FACTOR', update=_redraw,
                           description="How strongly the decal shows")
    offset: FloatProperty(name="Lift", min=1e-6, soft_max=0.01, default=1e-4, unit='LENGTH', precision=5,
                          update=_changed, description="How far the decal sits off the surface, so the two never "
                                                       "share a depth")
    layer: IntProperty(name="Layer", min=0, default=0,
                       description="Overlapping decals on one host sit on separate layers, higher ones further out")
    projection: EnumProperty(name="Projection", items=PROJECTIONS, default='PLANAR', update=_projection_changed,
                             description="How the decal maps onto curved surfaces")
    angle: FloatProperty(name="Wrap Angle", min=1.0, max=180.0, soft_min=15.0, default=80.0,
                         precision=1, step=100, update=_changed,
                         description="Faces turned further than this from the decal are left out (degrees; clamped to 89.9° in Planar)")
    crease: FloatProperty(name="Crease Stop", min=0.0, max=180.0, default=75.0, precision=1, step=100,
                          update=_changed,
                          description="Conform Wrap: stop unfolding across sharp edges steeper than this angle (degrees)")
    fade: FloatProperty(name="Facing Fade", min=0.0, max=180.0, soft_max=60.0, default=0.0,
                        precision=1, step=100, update=_changed,
                        description="Softly fade out over the last N degrees before the angle limit (0 = crisp edge)")
    roughness: FloatProperty(name="Roughness", min=0.0, max=1.0, default=0.35, subtype='FACTOR', precision=2,
                             update=_look_changed,
                             description="Own Finish stickers: surface roughness override (0 = gloss, 1 = matte)")
    normal_strength: FloatProperty(name="Normal Strength", min=0.0, max=10.0, soft_max=2.0, default=1.0,
                                   precision=2, update=_look_changed,
                                   description="Relief decals: normal-map bump intensity (0 = flat, 1 = default)")
    coverage: FloatProperty(name="Coverage", min=0.0, max=1.0,
                            description="The share of the decal's footprint with surface under it")
    follow: BoolProperty(name="Follow", default=True,
                         description="Project the decal again whenever it or its host moves or changes")
    facts: StringProperty(name="Facts", description="The last placement check, as JSON")
    baked: BoolProperty(name="Baked", description="Baked into the host's textures; hidden in renders")


@bpy.app.handlers.persistent   # Every handler here must survive File > Open, which drops the others.
def _flag(scene, depsgraph):
    stepped = _frame[0] is not None and scene.frame_current != _frame[0]
    _frame[0] = scene.frame_current
    moved = None
    for update in depsgraph.updates:
        obj = update.id
        if not isinstance(obj, bpy.types.Object):
            continue
        original = obj.original
        settings = getattr(original, "angelo_decal", None)
        if settings is None:
            continue
        if settings.is_decal:
            # Pick up Shift+D duplicated decals immediately without O(N) scanning on normal frames!
            if _decal_uids[0] is not None and original.session_uid not in _decal_uids[0]:
                _decal_uids[0][original.session_uid] = original.name
                if _hosts[0] is not None and settings.host is not None:
                    _hosts[0].add(settings.host.session_uid)
            if stepped and settings.host is not None and update.is_updated_transform:
                if moved is None:
                    moved = {u.id.original.session_uid for u in depsgraph.updates if isinstance(u.id, bpy.types.Object)}
                if settings.host.session_uid in moved:
                    continue   # It moved with its animated host (or its parent), not by a person's hand.
            if update.is_updated_transform and settings.follow:
                _dirty_decals.add(original.session_uid)
        elif update.is_updated_geometry or update.is_updated_transform:
            from . import decal
            if original.session_uid not in hosts():
                # A surface cached for a mesh no decal sits on yet (the hand tool's hover, a refused placement) is
                # dropped by the same changes as a host's: the next placement reads the mesh where it is now.
                decal.forget(original.session_uid)
                continue
            if stepped and decal.deforming(original):   # Played or scrubbed: its decals' Surface Deform follows.
                _posed_hosts.add(original.session_uid)
                continue
            _dirty_hosts.add(original.session_uid)
    if _dirty_decals or _dirty_hosts or _posed_hosts:
        _schedule()


def _refresh_facts(obj, patch=None):
    """Update ``angelo_decal.facts`` synchronously after refit so panel stretch & check badges stay current."""
    import json
    from . import decal_ops, decal_verify
    try:
        facts = decal_verify.decal_facts(obj, patch=patch, _flush=False)
        obj.angelo_decal.facts = json.dumps({"facts": facts, "checks": decal_ops.decal_checks(facts)}, sort_keys=True)
    except (RuntimeError, ReferenceError, ValueError):
        pass


def refit(obj, refresh_facts=False):
    """Project one decal again (the live refit's and Project Decals Again's one way): a Host edit (the Host field
    differs from the parent) must land on faces; when it is not applied (refused, or nothing drawable) the host is put
    back, and that compensating write queues no refit of its own (one would accept the miss as the old host's).
    Re-raises a refusal after putting the host back; returns the patch or None."""
    from . import decal
    settings = obj.angelo_decal
    moving = settings.host is not None and settings.host != obj.parent
    patch = None
    try:
        patch = decal.reproject(obj, miss="" if moving else None)
    finally:
        parent = obj.parent
        if patch is None and settings.host is not None and settings.host != parent \
                and (parent is None or parent.type == 'MESH'):
            settings.host = parent
            _dirty_decals.discard(obj.session_uid)
    if patch is not None and refresh_facts:
        _refresh_facts(obj, patch=patch)
    return patch


def flush(host=None, obj=None):
    """Synchronously refit pending dirty decals for ``host`` or ``obj`` before bake, verify, or inspect."""
    from . import decal
    if obj is not None:
        uid = obj.session_uid
        h = obj.angelo_decal.host if getattr(obj, "angelo_decal", None) else None
        h_uid = h.session_uid if h is not None else None
        uid_dirty = uid in _dirty_decals
        host_dirty = h_uid is not None and h_uid in _dirty_hosts
        if not (uid_dirty or host_dirty):
            return
        if host_dirty:
            decal.forget(h_uid, keep_geom_state=True)
            _dirty_hosts.discard(h_uid)
            # Keep sibling decals queued so flushing one decal never strands the host's other decals!
            siblings = False
            for sibling in decal.decals_of(h):
                if sibling != obj and not sibling.angelo_decal.baked and sibling.angelo_decal.follow:
                    _dirty_decals.add(sibling.session_uid)
                    siblings = True
            if siblings:
                _schedule()
        if not (uid_dirty or (host_dirty and obj.angelo_decal.follow)):
            return
        if obj.mode != 'OBJECT':   # Wait for Object Mode; never drop pending refit.
            return
        _dirty_decals.discard(uid)
        if editable(obj) and not obj.angelo_decal.baked:
            try:
                refit(obj)
            except (RuntimeError, ReferenceError, ValueError):
                pass
        return
    if host is not None:
        h_uid = host.session_uid
        host_dirty = h_uid in _dirty_hosts
        if host_dirty:
            decal.forget(h_uid, keep_geom_state=True)
            _dirty_hosts.discard(h_uid)
        for d in decal.decals_of(host):
            d_uid = d.session_uid
            if not (d_uid in _dirty_decals or (host_dirty and d.angelo_decal.follow)):
                continue
            if d.mode != 'OBJECT':
                continue
            _dirty_decals.discard(d_uid)
            if editable(d) and not d.angelo_decal.baked:
                try:
                    refit(d)
                except (RuntimeError, ReferenceError, ValueError):
                    pass


EDIT_MODE_RETRY = 0.5   # Seconds between looks at decals whose refit waits for Object Mode.


def _schedule():
    # Blender's own registration is the guard, never a flag of ours: a load drops pending timers without telling us.
    if not bpy.app.timers.is_registered(_run):
        bpy.app.timers.register(_run, first_interval=_interval[0])


def _run():
    import time
    from . import decal
    hosts_, uids = set(_dirty_hosts), set(_dirty_decals)
    _dirty_hosts.clear()
    _dirty_decals.clear()
    for uid in hosts_:
        decal.forget(uid, keep_geom_state=True)
    for uid in _posed_hosts:
        decal.forget(uid)
    _posed_hosts.clear()
    waiting = set()
    started = time.perf_counter()
    live_decal_uids = set()
    if _decal_uids[0] is None:
        _refresh_decal_index()
    # Resolve by cached name + session_uid verification; if any decal was renamed or duplicated, rebuild index once!
    resolved = []
    needs_rescan = any(u not in _decal_uids[0] for u in uids)
    if not needs_rescan:
        for duid, dname in tuple(_decal_uids[0].items()):
            obj = bpy.data.objects.get(dname)
            if obj is None or obj.session_uid != duid:
                needs_rescan = True
                break
            resolved.append(obj)
    if needs_rescan:
        _refresh_decal_index()
        resolved = [bpy.data.objects.get(nm) for nm in _decal_uids[0].values()]
    stale_uids = []
    for obj in resolved:
        if obj is None or not obj.angelo_decal.is_decal:
            if obj is not None:
                stale_uids.append(obj.session_uid)
            continue
        settings = obj.angelo_decal
        live_decal_uids.add(obj.session_uid)
        if settings.baked or (not settings.follow and obj.session_uid not in uids):
            continue
        host = settings.host
        if obj.session_uid not in uids and (host is None or host.session_uid not in hosts_):
            continue
        if not editable(obj):
            continue
        if obj.mode != 'OBJECT':   # Its mesh is being edited: its refit waits for Object Mode (nothing is lost).
            waiting.add(obj.session_uid)
            continue
        try:   # A refusal comes before reproject changes the decal: that one keeps its mesh, the rest are refit.
            if obj.session_uid not in uids and decal.sync_weathering_only(obj):
                continue
            refit(obj)
        # A refusal (decal_spec.Refused), numpy's LinAlgError (both ValueErrors) or a host removed mid-drag: that decal
        # keeps its mesh, never the rest of the pass.
        except (RuntimeError, ReferenceError, ValueError) as error:
            print("Angelo decal: %s not projected again: %s" % (obj.name, error))
    for duid in stale_uids:
        _decal_uids[0].pop(duid, None)
    decal.prune_dead_caches(live_decal_uids)
    took = _took[0] = time.perf_counter() - started
    _interval[0] = max(INTERVAL, took / BUSY_SHARE - took)
    if waiting:   # Asked again while their meshes are in Edit Mode, slowly.
        _dirty_decals.update(waiting)
        return EDIT_MODE_RETRY
    return None


@bpy.app.handlers.persistent
def _undone(*_args):
    """Undo and Redo reload the file's data: every cached surface and the watched hosts are read again."""
    from . import decal
    decal.forget()
    stale()
    _dirty_decals.clear()
    _dirty_hosts.clear()
    _posed_hosts.clear()


@bpy.app.handlers.persistent
def _loaded(*_args):
    """A file opened: its surfaces and watched hosts are read again, and nothing pending or the last frame seen belongs
    to the file that was open before."""
    from . import decal, decal_images
    decal.forget()
    decal_images.claim_owners()   # Before any duplicate is made: the images the file was saved with own their ids.
    stale()
    _dirty_decals.clear()
    _dirty_hosts.clear()
    _posed_hosts.clear()
    _frame[0] = None


classes = (AngeloDecalSettings,)


def register():
    for cls in classes:
        if not getattr(cls, "is_registered", False):
            bpy.utils.register_class(cls)
    if not hasattr(bpy.types.Object, "angelo_decal"):
        bpy.types.Object.angelo_decal = PointerProperty(type=AngeloDecalSettings)
    if _flag not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_flag)
    if _loaded not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_loaded)
    from . import decal_images
    try:   # The file open when the add-on is enabled: its images own their ids (at startup, load_post does it).
        decal_images.claim_owners()
    except AttributeError:   # bpy.data is not readable while Blender starts.
        pass
    if _undone not in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.append(_undone)
    if _undone not in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.append(_undone)


def ensure_registered():
    """Idempotently ensure Object.angelo_decal is registered (needed in fast headless -b mode)."""
    if not hasattr(bpy.types.Object, "angelo_decal"):
        register()


def unregister():
    for handlers, function in ((bpy.app.handlers.depsgraph_update_post, _flag), (bpy.app.handlers.load_post, _loaded),
                               (bpy.app.handlers.undo_post, _undone), (bpy.app.handlers.redo_post, _undone)):
        if function in handlers:
            handlers.remove(function)
    if bpy.app.timers.is_registered(_run):
        bpy.app.timers.unregister(_run)
    if hasattr(bpy.types.Object, "angelo_decal"):
        del bpy.types.Object.angelo_decal
    for cls in reversed(classes):
        if getattr(cls, "is_registered", False):
            bpy.utils.unregister_class(cls)
