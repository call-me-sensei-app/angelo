# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun: a physical sky for a place, a date and a time (doc/angelo/sky_atmosphere.rst).

One operator, ``angelo.sky``: invoked by a person it opens the Sky and Sun card (``sky_card``); its redo panel shows
the place, date, moment or time, clouds and haze; it also runs from its properties alone (EXEC_DEFAULT: the agent's
``sky`` operation, ``light_sky_ops``), where ``request`` as JSON states everything ``sky_spec.resolve`` takes.
``clear`` takes the sky off and puts the person's World back. Reached from the chat bar's + menu and F3.
"""

import json

import bpy

from . import sky_spec, sky_system
from .ui_text import iface_, n_

TITLE = n_("Sky and Sun")
WHY = n_("A physical sky for a place, a date and a time, with clouds and haze, in EEVEE and Cycles")
GLYPH = "sky"
MOMENT_ITEMS = (
    ("MIDNIGHT", n_("Midnight", "Angelo"), n_("The sun at its lowest, as the date begins")),
    ("DAWN", n_("Dawn", "Angelo"), n_("Sun 9° below the horizon before sunrise: deep blue, the last stars")),
    ("BLUE_HOUR_MORNING", n_("Blue Hour (Morning)", "Angelo"), n_("Sun 5° below the horizon before sunrise")),
    ("SUNRISE", n_("Sunrise", "Angelo"), ""),
    ("GOLDEN_HOUR_MORNING", n_("Golden Hour (Morning)", "Angelo"), n_("Sun 3° above the horizon after sunrise")),
    ("MORNING", n_("Morning", "Angelo"), n_("Halfway between sunrise and noon")),
    ("NOON", n_("Noon", "Angelo"), n_("The sun at its highest")),
    ("AFTERNOON", n_("Afternoon", "Angelo"), n_("Halfway between noon and sunset")),
    ("GOLDEN_HOUR", n_("Golden Hour", "Angelo"), n_("Sun 3° above the horizon before sunset")),
    ("SUNSET", n_("Sunset", "Angelo"), ""),
    ("BLUE_HOUR", n_("Blue Hour", "Angelo"), n_("Sun 5° below the horizon after sunset")),
    ("DUSK", n_("Dusk", "Angelo"), n_("Sun 9° below the horizon after sunset: deep blue, the first stars")))
CLOUD_ITEMS = (("CLEAR", n_("Clear", "Angelo"), ""), ("FEW", n_("Few", "Angelo"), n_("1 to 2 eighths of the sky")),
               ("SCATTERED", n_("Scattered", "Angelo"), n_("3 to 4 eighths")),
               ("BROKEN", n_("Broken", "Angelo"), n_("5 to 7 eighths")),
               ("OVERCAST", n_("Overcast", "Angelo"), n_("The whole sky")))
HAZE_ITEMS = (("CLEAR", n_("Clear", "Angelo"), ""), ("LIGHT", n_("Light Haze", "Angelo"), n_("20 km visibility")),
              ("HAZY", n_("Hazy", "Angelo"), n_("5 km visibility")), ("MIST", n_("Mist", "Angelo"),
                                                                       n_("1.5 km visibility")),
              ("FOG", n_("Fog", "Angelo"), n_("300 m visibility")))


LOOK_ITEMS = (
    ("NONE", n_("Custom", "Angelo"), n_("Clouds and haze as chosen")),
    ("CLEAR", n_("Clear Day", "Angelo"), n_("No clouds, a light haze")),
    ("CRISP", n_("Crisp", "Angelo"), n_("Clean air after rain: deep blue, a few clouds, 60 km visibility")),
    ("FAIR", n_("Fair Weather", "Angelo"), n_("A few fair-weather clouds")),
    ("PARTLY_CLOUDY", n_("Partly Cloudy", "Angelo"), n_("Scattered clouds")),
    ("OVERCAST", n_("Overcast", "Angelo"), n_("A low grey deck over the whole sky")),
    ("SUMMER_HAZE", n_("Summer Haze", "Angelo"), n_("Humid, milky air and 5 km visibility")),
    ("DUST", n_("Dust", "Angelo"), n_("Desert dust: a pale sky and 4 km visibility")),
    ("MORNING_MIST", n_("Morning Mist", "Angelo"), n_("Mist on the ground under a clear sky")),
    ("FOG", n_("Fog", "Angelo"), n_("Fog under broken cloud")),
    ("STORM", n_("Storm", "Angelo"), n_("A low dark deck and 3 km visibility")),
    ("WHITEOUT", n_("Whiteout", "Angelo"), n_("Heavy blizzard overcast and 120 m visibility")))
STAR_ITEMS = (
    ("SUN", n_("Sun", "Angelo"), n_("Our sun: 5,772 K")),
    ("BLUE_STAR", n_("Blue Star", "Angelo"), n_("12,000 K: blue-white, a small disc")),
    ("WHITE_STAR", n_("White Star", "Angelo"), n_("9,500 K")),
    ("YELLOW_WHITE_STAR", n_("Yellow-White Star", "Angelo"), n_("6,500 K")),
    ("ORANGE_DWARF", n_("Orange Dwarf", "Angelo"), n_("4,500 K: orange, a larger disc")),
    ("RED_DWARF", n_("Red Dwarf", "Angelo"), n_("3,200 K: deep orange-red, a disc three times the sun's")))
WEATHER_FIELDS = ("look", "clouds", "haze", "visibility", "aerosols", "star", "sun_temperature", "sun_irradiance",
                  "limb_darkening", "ice_halo")
NIGHT_ITEMS = (("AUTO", n_("Stars and Moon", "Angelo"), n_("Stars and the moon come out as night falls")),
               ("OFF", n_("Off", "Angelo"), n_("No stars or moon")))


def request_from(op):
    """The ``sky_spec.resolve`` request the operator's fields state (``request`` JSON wins): ``city``, else latitude
    and longitude (with ``timezone``); ``time`` when given, else ``moment``."""
    if op.request:
        try:
            value = json.loads(op.request)
        except ValueError:
            raise sky_spec.SkyError("request is JSON") from None
        if not isinstance(value, dict):
            raise sky_spec.SkyError("request is an object")
        return value
    place = {"city": op.city} if op.city else {"latitude": op.latitude, "longitude": op.longitude}
    if not op.city and op.timezone:
        place["timezone"] = op.timezone
    request = {"place": place, "north": op.north}
    request.update(sky_spec.weather_fields({name: getattr(op, name) for name in WEATHER_FIELDS}))
    if op.date:
        request["date"] = op.date
    if op.time:
        request["time"] = op.time
    else:
        request["moment"] = op.moment
    request["night"] = op.night
    if op.moonlight:
        request["moonlight"] = op.moonlight
    if op.animate_to:
        scene = bpy.context.scene
        first = op.frame_start or scene.frame_start
        last = op.frame_end or scene.frame_end
        request["animate"] = {"to": op.animate_to, "frames": [first, last]}
    if op.key:   # A key states its look and star in full, so the keyed sky's defaults never win over the choice.
        request.update(key=op.key_frame or bpy.context.scene.frame_current, look=op.look, star=op.star)
    return request


class ANGELO_OT_sky(bpy.types.Operator):
    bl_idname = "angelo.sky"
    bl_label = TITLE
    bl_description = WHY
    bl_options = {"REGISTER", "UNDO"}

    request: bpy.props.StringProperty(name="Request", default="", options={"SKIP_SAVE", "HIDDEN"},
                                      description="JSON: place, date, time or moment or sun, clouds, haze, ...")
    city: bpy.props.StringProperty(name="City", default="", description="A city from Angelo's list (empty: the "
                                   "latitude and longitude)")
    latitude: bpy.props.FloatProperty(name="Latitude", default=45.0, min=-90.0, max=90.0)
    longitude: bpy.props.FloatProperty(name="Longitude", default=0.0, min=-180.0, max=180.0)
    timezone: bpy.props.StringProperty(name="Time Zone", default="", description="IANA zone (Asia/Tokyo); "
                                       "empty: the nearest whole hour to the longitude")
    date: bpy.props.StringProperty(name="Date", default="", description="YYYY-MM-DD (empty: today)")
    moment: bpy.props.EnumProperty(name="When", items=MOMENT_ITEMS, default="GOLDEN_HOUR",
                                   translation_context="Angelo")
    time: bpy.props.StringProperty(name="Time", default="", description="HH:MM local, 24-hour (empty: the moment)")
    clouds: bpy.props.EnumProperty(name="Clouds", items=CLOUD_ITEMS, default="CLEAR", translation_context="Angelo")
    haze: bpy.props.EnumProperty(name="Haze", items=HAZE_ITEMS, default="CLEAR", translation_context="Angelo")
    look: bpy.props.EnumProperty(name="Weather", items=LOOK_ITEMS, default="NONE", translation_context="Angelo",
                                 description="A named weather; Clouds or Haze other than Clear replace its part")
    aerosols: bpy.props.FloatProperty(name="Aerosols", default=-1.0, min=-1.0, max=10.0,
                                      description="Dust and droplets in the air: 1 is typical city air, less is "
                                                  "cleaner and bluer (-1: the weather's)")
    star: bpy.props.EnumProperty(name="Star", items=STAR_ITEMS, default="SUN", translation_context="Angelo")
    sun_temperature: bpy.props.FloatProperty(name="Star Temperature", default=0.0, min=0.0, max=12000.0,
                                             description="Kelvin, 1,500 to 12,000 (0: the star's)")
    sun_irradiance: bpy.props.FloatProperty(name="Star Irradiance", default=0.0, min=0.0, max=100000.0,
                                            description="W/m² above the air (0: the sun's 1,361)")
    limb_darkening: bpy.props.FloatProperty(name="Limb Darkening", default=-1.0, min=-1.0, max=1.0,
                                            description="How much darker the disc's edge is, 0 to 1 (-1: the "
                                                        "star's)")
    ice_halo: bpy.props.FloatProperty(name="Ice Halo", default=0.0, min=0.0, max=1.0,
                                      description="22-degree atmospheric ice-crystal halo, parhelia & sun pillar")
    key: bpy.props.BoolProperty(name="Key at Frame", default=False, options={"SKIP_SAVE"},
                                description="Add this sky as a key at the frame; the sky changes between its keys")
    key_frame: bpy.props.IntProperty(name="Key Frame", default=0, description="0: the current frame")
    visibility: bpy.props.FloatProperty(name="Visibility", default=0.0, min=0.0, max=300.0,
                                        description="Kilometres (0: the haze's own)")
    north: bpy.props.FloatProperty(name="North", default=0.0, min=-360.0, max=360.0,
                                   description="Where north is, degrees clockwise from +Y")
    night: bpy.props.EnumProperty(name="Night", items=NIGHT_ITEMS, default="AUTO", translation_context="Angelo")
    moonlight: bpy.props.FloatProperty(name="Moonlight", default=0.0, min=-10.0, max=10.0,
                                       description="Stops over Angelo's moonlight level")
    animate_to: bpy.props.StringProperty(name="Through the Day To", default="",
                                         description="A time (HH:MM) or moment the sky runs to over the frames "
                                                     "(empty: a still sky)")
    frame_start: bpy.props.IntProperty(name="From Frame", default=0, min=0, description="0: the scene's first frame")
    frame_end: bpy.props.IntProperty(name="To Frame", default=0, min=0, description="0: the scene's last frame")
    clear: bpy.props.BoolProperty(name="Take Off", default=False, options={"SKIP_SAVE"},
                                  description="Take the sky off and put the scene's own World back")

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def invoke(self, context, event):
        """A person's Sky and Sun is the card (sky_card), which applies through ``sky_system.apply`` as this operator's
        EXEC path does; this run changes nothing, so it pushes no Undo step."""
        from . import card_host, card_scene, sky_card
        if not card_host.is_active("sky"):
            scope = card_scene.resolve(context)   # Bound to its scene: an override's, with no asking window too.
            scene = scope.scene
            card_host.request(sky_card.SkyCard(sky_system.state(scene).get("request"),
                                               frames=(scene.frame_start, scene.frame_end),
                                               current=scene.frame_current, scene=scene), scope=scope)
            card_host.pump(lambda: True)
        return {"CANCELLED"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "city")
        if not self.city:
            for name in ("latitude", "longitude", "timezone"):
                layout.prop(self, name)
        for name in ("date", "moment", "time", "look", "clouds", "haze"):
            layout.prop(self, name)
        if self.haze != "CLEAR":
            layout.prop(self, "visibility")
        for name in ("aerosols", "star", "sun_temperature", "sun_irradiance", "limb_darkening", "north", "night",
                     "moonlight", "key"):
            layout.prop(self, name)
        if self.key:
            layout.prop(self, "key_frame")
        for name in ("animate_to",):
            layout.prop(self, name)
        if self.animate_to:
            layout.prop(self, "frame_start")
            layout.prop(self, "frame_end")

    def execute(self, context):
        try:
            if self.clear:
                sky_system.clear(context.scene)
                self.report({"INFO"}, iface_("Sky taken off: the scene's World is back"))
                return {"FINISHED"}
            receipt = sky_system.apply(context.scene, request_from(self))
        except sky_spec.SkyError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Sun {elevation}° up at {azimuth}°, {time}",
                                     elevation="%.1f" % receipt["shown"]["sun_elevation"],
                                     azimuth="%.0f" % receipt["shown"]["azimuth"],
                                     time=receipt["shown"].get("time", "")))
        from .sky_card_weather import unshown_text
        if unshown_text(receipt):
            self.report({"WARNING"}, unshown_text(receipt))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_sky,)


def register():
    from . import chat_destinations, sky_preview
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    sky_preview.register()   # A previewed sky never comes back with Undo, Redo or a saved file.
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "sky", TITLE, WHY, glyph=GLYPH, order=26,   # In the Render group, after Camera Look.
        operator=ANGELO_OT_sky.bl_idname, owner="sky_ui", opens="card"))


def unregister():
    from . import chat_destinations, sky_preview
    sky_preview.unregister()
    chat_destinations.unregister("sky")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
