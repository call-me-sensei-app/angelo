# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter: assets placed on the active mesh by rules, as a new Geometry Nodes system (doc/angelo/scatter.rst).

``angelo.scatter``: invoked by a person it opens the Scatter card (``scatter_card``: a biome or the
selected objects, Library models per layer); it also runs from its properties alone (EXEC_DEFAULT: the agent's ``scatter``
operation through the shared typed-operation pattern, ``scatter_ops``): checked ``layers`` as JSON, or a ``biome``
preset whose layers take their objects from ``biome_assets``. The surface and the assets are only read; the system
is one new object and one new node group, so Undo removes it in one step. Reached from the chat bar's + menu and F3.
``angelo.scatter_wind`` (``scatter_wind``) and ``angelo.scatter_realize`` (``scatter_realize``) act on an existing
system: from the card opened on it, F3, and the agent's operations.
"""

import json
import time

import bpy

from . import scatter_spec, scatter_system
from .ui_text import iface_, join, n_, plural_

TITLE = n_("Scatter", "Angelo")   # Blender's own "Scatter" is light scattering in several languages.
WHY = n_("Place assets on a surface by slope, height, masks and distance")
GLYPH = "scatter"
MAX_ESTIMATE = 1_000_000   # Instances one system may place at full density: beyond it, lower density or split.


def _object(name, what):
    obj = bpy.data.objects.get(name) if isinstance(name, str) else None
    if obj is None:
        raise scatter_spec.ScatterError("%s: no object is named %s" % (what, name), code="VALIDATION")
    return obj


def resolve_assets(layers, surface, held=None):
    """Each layer's asset objects, in its assets' order. Library items must be imported first. ``held``: {layer name:
    [object per asset slot]} the caller already holds by identity (a launch's selection, the card's picks): each slot's
    own object while it still has that slot's name, before any lookup by name, which could find another object of that
    name (a linked one beside a local one, another scene's; W-20 review r4 MUST-3, r3 MUST-6)."""
    held = held or {}
    out = []
    for layer in layers:
        objects, slots = [], held.get(layer["name"]) or []
        for index, asset in enumerate(layer["assets"]):
            if "library_id" in asset or "query" in asset:
                raise scatter_spec.ScatterError(
                    "Layer %s names a Library item; import it first (angelo_library_import), then name its object"
                    % layer["name"], code="VALIDATION")
            name = asset.get("object") or asset.get("object_name")
            given = slots[index] if index < len(slots) else None
            obj = given if given is not None and given.name == name else _object(name, "Layer %s" % layer["name"])
            if obj == surface:
                raise scatter_spec.ScatterError("Layer %s scatters the surface on itself; pick other objects"
                                                % layer["name"], code="VALIDATION")
            if max(scatter_system.footprint(obj)[:2]) <= 0.0:
                raise scatter_spec.ScatterError("%s has no width on the ground to space it by" % obj.name,
                                                code="VALIDATION")
            objects.append(obj)
        for name in layer["rules"].get("distance", {}).get("objects", ()):
            _object(name, "Layer %s's distance rule" % layer["name"])   # i18n: part of a refusal the agent reads
        out.append(objects)
    return out


def surface_area(surface):
    """The area the scatter places points on, in world space: the surface as evaluated, instances realized
    (``scatter_bounds.surface_area``)."""
    from . import scatter_bounds
    return scatter_bounds.surface_area(surface)


def biome_layers(name, assets):
    """A preset's layers with their assets replaced by ``assets`` ({layer name: [object names]}); every layer
    needs objects, so a preset is applied only with the person's or the agent's choices."""
    path = scatter_spec.PRESET_DIR / ("%s.angelo-biome.json" % name)   # i18n: a shipped preset's file name
    if not path.is_file():
        raise scatter_spec.ScatterError("No biome preset is named %s" % name, code="VALIDATION")
    biome = scatter_spec.load_biome(path.read_text(encoding="utf-8"))
    missing = [layer["name"] for layer in biome["layers"] if not assets.get(layer["name"])]
    if missing:
        raise scatter_spec.ScatterError("biome_assets names no objects for: %s" % ", ".join(missing),
                                        code="VALIDATION")
    unknown = set(assets) - {layer["name"] for layer in biome["layers"]}
    if unknown:
        raise scatter_spec.ScatterError("The %s preset has no layer named %s" % (name, ", ".join(sorted(unknown))),
                                        code="VALIDATION")
    raw = json.loads(json.dumps(biome["layers"]))
    for layer in raw:
        layer["assets"] = [{"object_name": item} for item in assets[layer["name"]]]
    return scatter_spec.check_layers(raw)


def selection_layers(names, density=1.0, spacing=scatter_spec.DEFAULT_SPACING, max_slope=90.0, align=0.0,
                     scale=tuple(scatter_spec.DEFAULT_TRANSFORM["scale"]), seed=0):
    """One checked layer of the objects ``names`` (a person's selection, the surface left out)."""
    if not names:
        raise scatter_spec.ScatterError("Select the objects to scatter, then the surface last (active)",
                                        code="VALIDATION")
    return scatter_spec.check_layers([{
        "name": "Layer", "assets": [{"object_name": name} for name in names[:scatter_spec.MAX_ASSETS]],
        "density": density, "spacing": spacing, "seed": seed,
        "rules": {"slope": {"min": 0.0, "max": max_slope}} if max_slope < 90.0 else {},
        "transform": {"scale": [min(scale), max(scale)], "align": align}}])


def request_layers(layers="", biome="", biome_assets=""):
    """Checked layers from the operator's JSON ``layers``, or from a ``biome`` preset with ``biome_assets``."""
    if layers and biome:
        raise scatter_spec.ScatterError("Give layers or a biome, not both", code="VALIDATION")
    if not (layers or biome):
        raise scatter_spec.ScatterError("Give layers, or a biome with biome_assets", code="VALIDATION")
    if biome:
        try:
            assets = json.loads(biome_assets or "{}")
        except ValueError:
            assets = None
        if not isinstance(assets, dict):
            raise scatter_spec.ScatterError("biome_assets is {layer name: [object names]}", code="VALIDATION")
        return biome_layers(biome, assets)
    try:
        value = json.loads(layers)
    except ValueError:
        raise scatter_spec.ScatterError("layers is JSON", code="VALIDATION") from None
    return scatter_spec.check_layers(value, handles=lambda item, what: item)


OPTIONS = ("seed", "density_scale", "cull_camera", "cull_viewport", "cull_render", "cull_distance", "proxy",
           "viewport_display", "system_name")


def apply(context, surface, layers, seed=0, density_scale=1.0, cull_camera="", cull_viewport=False,
          cull_render=False, cull_distance=0.0, proxy=False, viewport_display=1.0, system_name="Scatter", held=None):
    """A new scatter system on ``surface`` for checked ``layers``; its receipt. Every refusal comes first.
    ``held``: assets by identity (``resolve_assets``)."""
    from . import scatter_bounds
    with scatter_bounds.cached():   # Each asset measured once: the width check, spacing and culling reach.
        return _apply(context, surface, layers, seed, density_scale, cull_camera, cull_viewport, cull_render,
                      cull_distance, proxy, viewport_display, system_name, held)


def _apply(context, surface, layers, seed, density_scale, cull_camera, cull_viewport, cull_render, cull_distance,
           proxy, viewport_display, system_name, held=None):
    assets = resolve_assets(layers, surface, held)
    # The distributor makes its candidates at each layer's full density on the surface as evaluated, whatever the
    # density scale (which only thins them after), so the cap budgets those.
    area = surface_area(surface)
    estimate = int(sum(layer["density"] for layer in layers) * area)
    if estimate > MAX_ESTIMATE:
        raise scatter_spec.ScatterError(
            "About %d instances at this density on %.0f square metres; lower density (at most %d)"
            % (estimate, area, MAX_ESTIMATE), code="LIMIT_EXCEEDED")
    camera = None
    if cull_viewport or cull_render or cull_distance > 0.0:
        camera = _object(cull_camera, "cull_camera") if cull_camera else context.scene.camera
        if camera is None or camera.type != "CAMERA":
            raise scatter_spec.ScatterError("Culling keeps a camera's view; name a camera or set the scene's",
                                            code="VALIDATION")
    start = time.perf_counter()
    system, radii = scatter_system.create(context, surface, layers, assets, name=system_name or "Scatter")
    scatter_system.set_inputs(system, {"Seed": seed, "Density Scale": density_scale, "Proxy": proxy,
                                       "Viewport Display": viewport_display})
    if camera is not None:
        scatter_system.set_culling(system, context.scene, camera, cull_viewport, cull_render, cull_distance)
    facts = scatter_system.facts(system, context.evaluated_depsgraph_get())
    return {"object": system.name, "surface": surface.name, "instances": facts["instances"],
            "layers": [{"name": layer["name"], "instances": count, "radius": round(radius, 4)}
                       for layer, count, radius in zip(layers, facts["layers"], radii)],
            "estimate": estimate, "build_ms": round((time.perf_counter() - start) * 1e3, 1), "proxy": proxy}


def apply_request(context, surface, properties, held=None):
    """``apply`` for ``angelo.scatter``'s JSON properties (``layers``, or ``biome`` with ``biome_assets``) and the
    defaults of its other options: the Scatter card's path, the same as the operator's EXEC. ``held``: the card's
    picks by identity (``resolve_assets``)."""
    unknown = set(properties) - {"layers", "biome", "biome_assets"}
    if unknown:
        raise ValueError("apply_request takes layers, biome and biome_assets")
    return apply(context, surface, request_layers(**properties), held=held)


class ANGELO_OT_scatter(bpy.types.Operator):
    bl_idname = "angelo.scatter"
    bl_label = TITLE
    bl_translation_context = "Angelo"   # Its label in TITLE's context.
    bl_description = WHY
    bl_options = {"REGISTER", "UNDO"}

    layers: bpy.props.StringProperty(name="Layers", default="", options={"SKIP_SAVE", "HIDDEN"},
                                     description="The layers as JSON (scatter_spec)")
    biome: bpy.props.StringProperty(name="Biome", default="", options={"SKIP_SAVE", "HIDDEN"},
                                    description="A biome preset's name; its layers take biome_assets' objects")
    biome_assets: bpy.props.StringProperty(name="Biome Assets", default="", options={"SKIP_SAVE", "HIDDEN"},
                                           description="JSON: the object names for each layer")
    density: bpy.props.FloatProperty(name="Per Square Metre", default=1.0, min=0.001, max=scatter_spec.MAX_DENSITY)
    spacing: bpy.props.FloatProperty(name="Spacing", default=1.0, min=0.0, max=scatter_spec.MAX_SPACING,
                                     description="Multiplies each asset's footprint radius: 1 lets footprints touch")
    max_slope: bpy.props.FloatProperty(name="Steepest Slope", default=90.0, min=0.0, max=180.0)
    align: bpy.props.FloatProperty(name="Follow Surface", default=0.0, min=0.0, max=1.0, subtype="FACTOR")
    scale_min: bpy.props.FloatProperty(name="Smallest", default=0.8, min=0.01, max=100.0)
    scale_max: bpy.props.FloatProperty(name="Largest", default=1.2, min=0.01, max=100.0)
    seed: bpy.props.IntProperty(name="Seed", default=0, min=0)
    density_scale: bpy.props.FloatProperty(name="Density Scale", default=1.0, min=0.0, max=1.0, subtype="FACTOR")
    cull_camera: bpy.props.StringProperty(name="Camera", default="", options={"SKIP_SAVE"},
                                          description="The camera culling keeps the view of (empty: the scene's)")
    cull_viewport: bpy.props.BoolProperty(name="Cull in Viewport", default=False)
    cull_render: bpy.props.BoolProperty(name="Cull in Render", default=False,
                                        description="Drop instances the camera cannot see in renders too. Assets "
                                                    "with modifiers, particles or volumes always render all instances")
    cull_distance: bpy.props.FloatProperty(name="Cull Beyond", default=0.0, min=0.0, max=1e6, unit="LENGTH",
                                           description="Drop instances farther from the camera (0: no limit)")
    proxy: bpy.props.BoolProperty(name="Points in Viewport", default=False,
                                  description="Draw points in the viewport instead of the assets; renders keep them")
    viewport_display: bpy.props.FloatProperty(name="Viewport Share", default=1.0, min=0.0, max=1.0,
                                              subtype="FACTOR")
    system_name: bpy.props.StringProperty(name="Name", default="Scatter", maxlen=63)
    from_selection: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE", "HIDDEN"},
                                           description="The selected objects as one layer, with the values above")

    @classmethod
    def poll(cls, context):
        """The launch layer's target (``launch_targets``), in its own mode: never the window's other layer's."""
        from . import card_scene, launch_targets
        try:
            target = launch_targets.active(context, card_scene.launch_layer(context))
        except card_scene.Refused:
            return False
        return target is not None and target.type == "MESH" and target.mode == "OBJECT"

    def invoke(self, context, event):
        """A person's Scatter is the card (scatter_card), which applies through ``apply_request`` as the agent's EXEC
        path does; on a scatter system (or its wind) the card offers its wind and Make Editable. This run changes
        nothing, so it pushes no Undo step."""
        from . import card_host, card_scene, launch_targets, scatter_card, scatter_wind
        if not card_host.is_active("scatter"):
            try:   # The surface and the selection of one scene, the scene its card then scatters in.
                scope = card_scene.resolve(context)   # A script's explicit targets when the layer holds them.
                active = launch_targets.active(context, scope.view_layer())
                chosen = [obj for obj in launch_targets.selected(context, scope.view_layer()) if obj.type != 'CAMERA']
                scope.take([active, *chosen])
            except card_scene.Refused as why:
                self.report({"ERROR"}, str(why))
                return {"CANCELLED"}
            system = scatter_wind.system_of(active)
            if system is not None:   # A system (or its wind) is active: its wind and Make Editable.
                card = scatter_card.ScatterCard(None, [], system=system.name, system_uid=system.session_uid,
                                                window_pointer=context.window.session_uid)
            else:
                card = scatter_card.ScatterCard(active, chosen,   # Held by identity (card_identity).
                                                window_pointer=context.window.session_uid)
            card_host.request(card, scope=scope)
            card_host.pump(lambda: True)
        return {"CANCELLED"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "density")
        layout.prop(self, "spacing")
        layout.prop(self, "max_slope")
        layout.prop(self, "align")
        row = layout.row(align=True)
        row.prop(self, "scale_min")
        row.prop(self, "scale_max")
        layout.prop(self, "seed")
        layout.separator()
        layout.prop(self, "cull_viewport")
        layout.prop(self, "cull_render")
        layout.prop(self, "cull_distance")
        layout.prop(self, "proxy")

    def _layers(self, context, surface, chosen):
        if self.layers or self.biome or not self.from_selection:
            return request_layers(self.layers, self.biome, self.biome_assets)
        assets = [obj.name for obj in chosen if obj != surface and obj.type != "CAMERA"]
        return selection_layers(assets, self.density, self.spacing, self.max_slope, self.align,
                                (self.scale_min, self.scale_max), self.seed)

    def run(self, context):
        """The launch's surface and selection (``launch_targets``: a script's explicit targets when its layer holds
        them, else that layer's own), the selection carried by identity into the system (W-20 review r4)."""
        from . import card_scene, launch_targets
        try:
            scope = card_scene.resolve(context)
            surface = launch_targets.active(context, scope.view_layer())
            chosen = launch_targets.selected(context, scope.view_layer()) if self.from_selection else []
        except card_scene.Refused as why:
            raise scatter_spec.ScatterError(str(why), code="VALIDATION") from None
        options = {name: getattr(self, name) for name in OPTIONS}
        layers = self._layers(context, surface, chosen)
        slots = [obj for obj in chosen if obj != surface and obj.type != "CAMERA"]   # As _layers names them.
        return apply(context, surface, layers, held={layers[0]["name"]: slots} if slots else None, **options)

    def execute(self, context):
        try:
            receipt = self.run(context)
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))
            return {"CANCELLED"}
        empty = [layer["name"] for layer in receipt["layers"] if not layer["instances"]]
        parts = [plural_(receipt["instances"], "{count} instance on {surface}", "{count} instances on {surface}",
                         surface=receipt["surface"]),
                 plural_(len(receipt["layers"]), "{count} layer", "{count} layers")]
        if empty:
            parts.append(iface_("Nothing placed for: {names}", names=", ".join(empty)))
        self.report({"WARNING"} if empty else {"INFO"}, join(parts))
        return {"FINISHED"}


def find_system(context, name):
    """The scatter system named ``name`` (or whose wind it is), else the active object's; refuses saying the fix."""
    from . import card_scene, launch_targets, scatter_wind
    try:   # The launch layer's active object, never the window's other layer's (W-20 review r4).
        obj = _object(name, "system") if name else launch_targets.active(context, card_scene.launch_layer(context))
    except card_scene.Refused as why:
        raise scatter_spec.ScatterError(str(why), code="VALIDATION") from None
    system = scatter_wind.system_of(obj)
    if system is None:
        raise scatter_spec.refusal(scatter_wind.NOT_A_SYSTEM, name=obj.name if obj is not None else "Nothing")
    return system


WIND_TITLE = n_("Scatter Wind")
WIND_WHY = n_("Sway a scatter system's instances in a seeded wind, with no keyframes")
REALIZE_TITLE = n_("Make Scatter Editable")
REALIZE_WHY = n_("Turn a scatter system's instances into objects you can move or delete one by one")
WIND_VALUES = ("strength", "direction", "frequency", "gust_size", "seed")


class ANGELO_OT_scatter_wind(bpy.types.Operator):
    """Values a call leaves unset keep the system's current wind (the declared defaults for new wind): each value
    property is SKIP_SAVE, so a run never inherits an earlier run's values, and ``execute`` passes only the set ones."""
    bl_idname = "angelo.scatter_wind"
    bl_label = WIND_TITLE
    bl_description = WIND_WHY
    bl_options = {"REGISTER", "UNDO"}

    system: bpy.props.StringProperty(name="System", default="", options={"SKIP_SAVE"},
                                     description="The scatter system (empty: the active object's)")
    strength: bpy.props.FloatProperty(name="Strength", default=6.0, min=0.0, max=45.0, options={"SKIP_SAVE"},
                                      description="Degrees of lean at a full gust (0 removes the wind)")
    direction: bpy.props.FloatProperty(name="Direction", default=0.0, min=-360.0, max=360.0, options={"SKIP_SAVE"},
                                       description="Where the wind blows to, in degrees around Z from +X")
    frequency: bpy.props.FloatProperty(name="Gusts per Second", default=0.4, min=0.0, max=5.0, options={"SKIP_SAVE"})
    gust_size: bpy.props.FloatProperty(name="Gust Size", default=8.0, min=0.1, max=1e4, unit="LENGTH",
                                       options={"SKIP_SAVE"}, description="The distance between gust fronts")
    seed: bpy.props.IntProperty(name="Seed", default=0, min=0, options={"SKIP_SAVE"})
    sway: bpy.props.StringProperty(name="Sway", default="", options={"SKIP_SAVE", "HIDDEN"},
                                   description="JSON: how much each layer sways, from 0 to 1, by layer name")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def invoke(self, context, event):
        """From F3: the target's current wind fills the values not given, so the redo panel adjusts it."""
        from . import scatter_wind
        try:
            system = find_system(context, self.system)
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))
            return {"CANCELLED"}
        self.system = system.name
        if self.properties.is_property_set("strength") and self.strength == 0.0:
            return self.execute(context)   # Off reads nothing of the wind: it works on one whose group was changed.
        wind = scatter_wind.wind_of(system)
        try:
            current = scatter_wind.settings(wind, system) if wind is not None else scatter_wind.DEFAULTS
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))
            return {"CANCELLED"}
        for key in WIND_VALUES:
            if not self.properties.is_property_set(key):
                setattr(self, key, current[key])
        self.system = system.name
        return self.execute(context)

    def execute(self, context):
        from . import scatter_wind
        values = {key: getattr(self, key) for key in WIND_VALUES if self.properties.is_property_set(key)}
        try:
            if self.sway:
                try:
                    values["sway"] = json.loads(self.sway)
                except ValueError:
                    values["sway"] = "?"   # Refused by scatter_wind.check, saying the shape.
                if values["sway"] is None:
                    values["sway"] = "?"   # Given as null: a shape it refuses, not "keep as it is".
            receipt = scatter_wind.apply(context, find_system(context, self.system), **values)
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))
            return {"CANCELLED"}
        if receipt["wind"] is None:
            self.report({"INFO"}, iface_("No wind on {system}", system=receipt["system"]))
        else:
            self.report({"INFO"}, iface_("Wind on {system}: {strength}° toward {direction}°",
                                         system=receipt["system"], strength="%g" % round(receipt["strength"], 2),
                                         direction="%g" % round(receipt["direction"], 2)))
        return {"FINISHED"}


class ANGELO_OT_scatter_realize(bpy.types.Operator):
    bl_idname = "angelo.scatter_realize"
    bl_label = REALIZE_TITLE
    bl_description = REALIZE_WHY
    bl_options = {"REGISTER", "UNDO"}

    system: bpy.props.StringProperty(name="System", default="", options={"SKIP_SAVE"},
                                     description="The scatter system (empty: the active object's)")
    restore: bpy.props.BoolProperty(name="Bring Back Scatter", default=False, options={"SKIP_SAVE"},
                                    description="Delete the objects Make Editable made and show the scatter again")
    confirm_large: bpy.props.BoolProperty(name="Make Them Anyway", default=False, options={"SKIP_SAVE"},
                                          description="Make more objects than Make Editable makes without asking, "
                                                      "knowing its estimate")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        from . import scatter_realize
        try:
            system = find_system(context, self.system)
            if self.restore:
                receipt = scatter_realize.restore(context, system)
            else:
                receipt = scatter_realize.realize(context, system, confirm=self.confirm_large)
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))
            return {"CANCELLED"}
        if self.restore:
            from .scatter_restore import left_text
            done = plural_(receipt["removed"], "{count} object removed; {system} is back",
                           "{count} objects removed; {system} is back", system=receipt["system"])
            note = left_text(receipt)
            self.report({"INFO"}, join([done, note]) if note else done)
        else:
            self.report({"INFO"}, plural_(receipt["objects"], "{count} object in {collection}",
                                          "{count} objects in {collection}", collection=receipt["collection"]))
        return {"FINISHED"}


REBUILD_TITLE = n_("Rebuild Scatter")
REBUILD_WHY = n_("Rebuild a scatter made by an earlier Angelo with today's placement: one asset per point, every seed "
                 "its own, culling by each asset's reach")


class ANGELO_OT_scatter_rebuild(bpy.types.Operator):
    """A system whose group an earlier Angelo built (``scatter_system.outdated``) rebuilt from its own layers; one Undo
    step. Its inputs keep their values; its placement changes to today's."""
    bl_idname = "angelo.scatter_rebuild"
    bl_label = REBUILD_TITLE
    bl_description = REBUILD_WHY
    bl_options = {"REGISTER", "UNDO"}

    system: bpy.props.StringProperty(name="System", default="", options={"SKIP_SAVE"},
                                     description="The scatter system (empty: the active object)")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        system = bpy.data.objects.get(self.system) if self.system else context.active_object
        try:
            if system is None or scatter_system.modifier(system) is None \
                    or scatter_system.LAYERS_PROPERTY not in system:
                from . import scatter_rebuild
                raise scatter_spec.refusal(scatter_rebuild.NOT_ACTIVE, code="VALIDATION",
                                           name=system.name if system else "-")
            receipt = scatter_system.rebuild(context, system)
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Rebuilt {system}", system=receipt["object"]))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_scatter, ANGELO_OT_scatter_wind, ANGELO_OT_scatter_realize,
           ANGELO_OT_scatter_rebuild)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        # After Workflows (25), before Start from's Base meshes (40): the last Create tile, under Create's heading.
        "scatter", TITLE, WHY, glyph=GLYPH, order=30, section=chat_destinations.CREATE,
        operator=ANGELO_OT_scatter.bl_idname, owner="scatter_ui", opens="card"))


def unregister():
    from . import chat_destinations
    chat_destinations.unregister("scatter")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
