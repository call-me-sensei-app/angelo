.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Sky and Sun
===========

A physical sky with the sun where it really is for a place, a date and a time, a cloud deck and haze or fog, lighting
EEVEE and Cycles alike. It is built from Blender's own nodes: the multiple-scattering Sky Texture (5.x), one shader
group for the clouds and a Volume Scatter layer for the haze. Nothing in it needs Python at render time.

Status (2.3.0): the models (``sky_spec``, ``sky_places``), the node graphs (``sky_nodes``), applying and
taking off (``sky_system``), the operator and its row in the + menu's Render group (``sky_ui``), the card
(``sky_card``) and the agent's declaration (``light_sky_ops``) are implemented. The look, the star, keys and the
named latitudes and extra moments are ``sky_looks``, ``sky_star``, ``sky_keys``/``sky_keyed`` and ``sky_places``/
``sky_spec``. The agent reaches it through
``angelo_execute_python`` and the feature guide's ``sky`` entry until the shared wrapped-operation runner lands
(:doc:`wrapped_ops`).

What Blender already had
------------------------

Blender 5.x's Sky Texture models single and multiple scattering by air, aerosols and ozone at an altitude and draws
the sun's disc; both engines render it (EEVEE through a precomputed table). The agent's typed ``world_configure``
already sets its fields (``world_sky``). Camera Look (:doc:`camera_look`) grades the frame; it places no sun. What
was missing, and what this adds: the sun's position from a place and a time, named moments, clouds, haze, the EEVEE
settings that make EEVEE's sun match Cycles', and one action that puts it all on and takes it all off.

The sun's position
------------------

``sky_spec.sun_position``: the solar-position equations NOAA's Global Monitoring Laboratory publishes (after Meeus,
*Astronomical Algorithms*): declination and equation of time from the Julian century, the hour angle from the true
solar time, then elevation and azimuth (clockwise from north), with NOAA's refraction fit for the apparent elevation
the sky draws. About 0.01 degrees between 1901 and 2099.

* **Places.** A large city from ``sky_places`` (51 on every inhabited continent, both hemispheres, with IANA time
  zones), a named latitude (the poles, the polar circles at 66.56 degrees, the tropics at 23.44, 45 degrees north and
  south and the equator, on the prime meridian at UTC, which is local solar time there), or latitude and longitude with
  an optional ``timezone`` or ``utc_offset``.
* **Local time.** ``utc_offset`` when stated; else the zone through the platform's time-zone database, daylight
  saving included; where there is none (Windows without ``tzdata``), the zone's standard offset, and the receipt says
  daylight saving was left out (``offset_from: standard_time``); with neither a zone nor an offset, the nearest whole
  hour to the longitude.
* **Moments** are times the sun's centre reaches a geometric elevation, found by bisection on the day:
  sunrise and sunset -0.833 degrees (the upper limb on the horizon with standard refraction), golden hour +3 (the
  middle of the band's part above the horizon, -4 to +6), blue hour -5 (the middle of -4 to -6), dawn and dusk -9
  (the middle of nautical twilight, -6 to -12: deep blue, the first stars), noon the sun's highest and midnight its
  lowest as the date begins (twelve hours before noon, so a night scene and a run from the night into the day keep
  the date). East of its zone's meridian that is the evening before on the clock: ``local_date`` says so, the card
  shows that date, and Through the Day compares instants, never clock labels. Morning and afternoon are halfway in time between sunrise and noon and between noon and sunset, so they
  exist on every day the sun rises (a fixed height would not: at 45 degrees north in late November the sun never
  reaches 25 degrees); under the midnight sun they are a quarter-day from noon. A moment the sun never reaches there that day (polar day or night) is
  refused with ``UNSUPPORTED`` and nothing changes.
* **North.** +Y is north and +X east unless ``north`` turns it (degrees clockwise from +Y). Both engines hand the
  Sky Texture's kernel ``2 pi - sun_rotation`` (Cycles ``scene/shader_nodes.cpp``, EEVEE ``node_shader_tex_sky.cc``),
  so the node's rotation is a compass bearing from +Y and an azimuth A is the rotation ``A + north``
  (``sky_rotation``). The rendered shadow of a pole proves it for four azimuths.
* ``sun`` ``{elevation, azimuth}`` states the position directly instead.

Clouds and haze
---------------

**Clouds** (``CLEAR`` 0, ``FEW`` 1.5/8, ``SCATTERED`` 3.5/8, ``BROKEN`` 6/8, ``OVERCAST`` 1, the middle of each
weather-report band in oktas, or a number): a flat deck at ``cloud_altitude`` (2,000 m) seen from the ground. Each
view direction meets the deck at ``direction * altitude / z``; fractal noise there, its threshold moved by the cover,
gives the density, and the deck fades out within about 4.6 degrees of the horizon where it would be seen edge-on.
The sky lights the clouds: its radiance just beside the sun (a second Sky Texture looking at the sun, disc off)
through a Henyey-Greenstein lobe (g 0.55: bright silver edges towards the sun), plus the zenith's brightness as grey
ambient light; thick cores lose up to 60 % of the sun term. A cloud over the sun's disc hides it in the background
and in the light it casts, in both engines, because both light the scene from the world as drawn. ``wind`` (m/s)
drifts the deck east with the frame (a driver without Python). The constants are stated in ``sky_nodes`` and are the
same for every scene.

**Haze** (``LIGHT`` 20 km, ``HAZY`` 5 km, ``MIST`` 1.5 km, ``FOG`` 0.3 km, or ``visibility`` in km): Koschmieder's
extinction 3.912 / visibility (contrast falls to 2 % at the visibility distance) in a homogeneous Volume Scatter
layer from the scene's lowest point up to the layer's height (haze 800–1,000 m, mist 120 m, fog 40 m), at least
500 m and four times the scene's extent around it, so distance fades towards the sky's color (aerial perspective),
fog sits on the ground and the sky above stays visible. Haze scatters forward (anisotropy 0.6), fog flatter (0.3),
in Cycles; EEVEE scatters evenly (`Engines`_).
The layer is a box object named ``Angelo Haze`` that cannot be selected, so clicks reach what is inside it. Its
density is per metre, converted with the scene's unit scale. Its floor is 10 m below the lowest point
(``HAZE_SINK``), never on it: a ground coplanar with the floor let float precision put a hard-edged black region on a
large ground in Cycles. A camera ray that its clip end stops inside the haze loses the haze's glow (a black band along
a misty night horizon), so while the sky has haze the scene camera's Clip End reaches 5 % past the box's farthest
corner (``CLIP_MARGIN``); Take Off puts the person's value back. A 3D View not looking through the camera uses its own
Clip End (View sidebar): raise it the same way for a rendered preview of a large misty scene.

Looks
-----

``look`` (``sky_looks``) is a named weather: cloud cover and the deck's height, haze or fog by visibility and layer
height, and the air's aerosols (the Sky Texture's aerosol density: 1 is Blender's default, urban air; less is cleaner,
bluer air with a smaller bright ring round the sun; more is whiter, dustier air; ``aerosols`` states it alone). A look
never sets the place or the time, so any look goes with any moment and place. The request's own fields win group by
group: clouds or the deck's height replace the look's clouds, haze, visibility or the layer's height its haze,
aerosols its aerosols. The operator and the agent's flat fields send Clouds or Haze with a look only when they are not
Clear.

============== ===================================== ============================ ===========
Look           Clouds                                Haze or fog                  Aerosols
============== ===================================== ============================ ===========
CLEAR          clear                                 light haze, 20 km            1
CRISP          few                                   60 km in a 1 km layer        0.3 (after rain)
FAIR           few                                   light haze                   1
PARTLY_CLOUDY  scattered                             light haze                   1
OVERCAST       overcast at 1,000 m (stratus)         hazy, 5 km                   1
SUMMER_HAZE    few                                   hazy, 5 km                   3 (humid)
DUST           clear                                 4 km in a 2 km layer         8 (desert)
MORNING_MIST   clear                                 mist, 1.5 km on the ground   1
FOG            broken at 1,500 m                     fog, 0.3 km                  1
STORM          overcast at 800 m                     3 km in an 800 m layer       2
============== ===================================== ============================ ===========

The star
--------

``star`` (``sky_star``) is the star that lights the sky, stated by its colour temperature and the irradiance it gives
above the air: ``SUN`` (5,772 K, the IAU's nominal value, and 1,361 W/m², its nominal irradiance), ``BLUE_STAR``
(12,000 K), ``WHITE_STAR`` (9,500 K), ``YELLOW_WHITE_STAR`` (6,500 K), ``ORANGE_DWARF`` (4,500 K) and ``RED_DWARF``
(3,200 K); ``sun_temperature`` (1,500 to 12,000 K for a request: the range of main-sequence stars a scene is lit by,
cooler being brown dwarfs and hotter a sky that only gets bluer; the node itself takes 800 to 40,000 K) and
``sun_irradiance`` (W/m²) state either directly, and ``limb_darkening`` the disc's linear coefficient.

* **Size.** A blackbody's surface radiance depends on its temperature alone, so temperature and irradiance fix the
  disc: a sphere of angular radius ``a`` gives ``sigma T^4 sin^2(a)``, so ``sin(a)`` is the sun's times
  ``sqrt(E / 1361) (5772 / T)^2`` (0.545 degrees is the disc Blender draws for the sun; within the ranges the widest
  disc is 74 degrees, under the Sky Texture's 90). Both engines draw a disc at least 0.0005 rad across (0.029 degrees):
  a smaller star is drawn at that size, and the limb, EEVEE's sun angle and the keys use the size drawn. The presets give the sun's irradiance (a planet in its star's
  habitable zone), so the exposure stays and only the colour, the size and the limb change: a red dwarf's disc is 3.3
  times the sun's across, a blue star's a quarter.
* **Light.** The World's strength scales with ``E / 1361``. The Sky Texture's disc takes the size above; Blender
  divides the sun's irradiance by the disc's solid angle (``sky_multiple_scattering.cpp``), so the disc gives the same
  light at any size. The solid angle is taken as ``4 pi sin^2(d / 4)`` in both scattering models: Blender's
  ``2 pi (1 - cos(d / 2))`` cancels in single precision at the smallest discs (0.0005 rad), where it gave twice the
  solid angle and half the light. ``scene_sky_disc_energy_test`` holds the disc's luminance times its solid angle
  within 0.2 % from 0.0005 rad to the sun's size, and ``test_blender_sky_star_eevee`` renders the same in Cycles (SVM
  and OSL) and EEVEE. Blender draws any smaller Sun Size, 0 included, at 0.0005 rad
  (``SkyTextureNode::get_sun_size``), so such skies give their sun's full light where stock Blender gave half: the
  Cycles reference ``sky_single_decreased_disc_increased_air_aerosols`` (Sun Size 0) was rendered anew for it. The horizon's dip below level at the camera's altitude, where the ground cuts the disc, is
  ``atan(sqrt(h (2 R + h)) / R)`` in double: Blender's float form came out zero below about a quarter of a metre
  (float spacing near the Earth's radius is 0.49 m) and off by up to a quarter of a metre of height above it. ``World.sun_angle`` (EEVEE's extracted sun) follows the size, so both engines cast the star's
  shadow, softer under a larger disc.
* **Colour.** The star is the Sky Texture's own (Angelo's ``sun_temperature`` and ``limb_darkening`` on Blender's
  node, in the node's panel too): ``intern/sky`` scales the sun's irradiance at each wavelength by the ratio of two
  blackbodies' spectral radiance (Planck) at the star's and the sun's temperatures, normalised so the light above the
  air keeps the sun's luminance (CIE Y), in both the multiple- and single-scattering models. The sky and the disc are
  linear in the source spectrum wavelength by wavelength, so this is the star's sky exactly, not a tint: a red dwarf's
  sky is the air's scattering of a red spectrum. What reaches the ground can be brighter or dimmer as well as another
  colour, as the air scatters and passes each wavelength differently (a red dwarf's blue sky is dimmer). The node
  clamps a temperature outside 800 to 40,000 K to that range wherever it enters (Cycles' XML too); one that reaches
  the renderer as not a number, or not positive (only a raw input bypassing the node's range, which already makes
  0 K 800 K), is the sun's. Each renderer turns the result into RGB as Blender always has (Cycles' SVM
  kernel clamps it to non-negative, EEVEE and OSL keep its sign), so an existing file draws exactly as before. The
  clouds, lit by that sky, take it too; the stars and the moon do not.
* **Limb darkening.** Blender's disc darkened to its edge by the linear law with the sun's coefficient 0.6 in Cycles
  (``svm/sky.h``, OSL ``node_sky_texture.osl``) and EEVEE (``gpu_shader_material_tex_sky``). The node's
  ``limb_darkening`` is that coefficient ``u``, scaled by ``(1 - 0.6/3) / (1 - u/3)`` so the disc's light is the one it
  has at 0.6 whatever ``u`` (the law's mean over a whole flat disc is ``1 - u/3``; for a wide disc the mean over its
  solid angle differs slightly, and a disc cut by the horizon shows part of it), and the coefficient is clamped to 0 to
  1 where it enters (one that is not a number is the sun's 0.6). The ratio is exactly 1 at 0.6, so
  the sun draws as before, and Cycles' estimate of the disc's power for sun guiding is the sun's at any ``u``. The presets' coefficients are rounded values in the range published V-band tables give for
  main-sequence stars (cooler stars darken more); a stated temperature takes the value between the presets'.
* Files saved without these fields (any stock Blender file, or Angelo's before them) read the sun's 5772 K and 0.6,
  so every existing sky draws as before (``versioning_503.cc``, keyed on the member: Angelo never bumps Blender's file
  version). The sun adds no nodes; keys animate the two properties like the node's others.

Exposure
--------

Blender's multiple-scattering sky at strength 1 gives a surface facing a high sun about 158 W/m² (measured: 90 at
10 degrees, 142 at 30, 158 at 60), which renders a grey ground at linear 12. Sky and Sun's World strength is 0.02 by
default (``sky_spec.DAYLIGHT_STRENGTH``; ``strength`` changes it), so a sunlit surface gets about 3.2 W/m²: the scale
of Light Rig's key (3 W/m², :doc:`light_tools`) and of moonlight, so the sky, the person's lights and the night share
one exposure. Lower suns are dimmer, as they are outdoors.

Night
-----

``night`` AUTO (the default; OFF leaves the night out) adds a second Background at strength 1 to the World as night
falls: 0 at sunset (-0.833 degrees) to 1 at the end of nautical twilight (-12 degrees), smoothstepped
(``sky_night.night``). It needs a place and a time; a directly stated ``sun`` has no moon.

* **The moon** is placed by the low-precision lunar theory Paul Schlyter publishes (the moon's mean elements, its
  twelve largest longitude and five largest latitude terms, topocentric parallax): a few tenths of a degree. Its
  phase is ``(1 - cos(elongation)) / 2``. The World draws its 0.52-degree disc as a sphere seen from the Earth, each
  point lit where it faces the sun, so the phase draws its own terminator (earthshine keeps the dark side at 2 %).
* **Moonlight** is a Sun light, ``Angelo Moon``, from the moon's direction, 4,100 K, as wide as the disc, so EEVEE and
  Cycles both cast it. Its level is stated, not physical (a full moon is about 400,000 times dimmer than the sun,
  black at any exposure that shows a day): a full moon overhead gives 0.3 W/m², a little over three stops under Light
  Rig's key, times the phase and the night's depth, none with the moon below the horizon; ``moonlight`` moves it in
  stops. Cloud cover takes up to 90 % of it.
* **Stars**: a Voronoi field on the sky's unit sphere, a few per square degree, most dim (a random value to the 4th
  power), each about 0.016 degrees across, fading into the horizon. Cloud cover hides the stars and the moon's disc.
  In Cycles a night lit by the stars converges slowly: each star is smaller than a cell of the map Cycles samples
  the sky from, so its light arrives as rare bright specks (fireflies), and after denoising as blotches, worse
  through haze. For a night shot in Cycles, expect many samples before the light the stars cast settles, and set
  **Haze** to **Clear** on the Sky and Sun card; EEVEE does not show this noise.

Through the day
---------------

``animate`` ``{"to": time or moment, "frames": [first, last], "step": minutes}`` (the operator's ``animate_to``,
``frame_start`` and ``frame_end``; the card's **Through the Day**) runs the sky from its time to ``to``, later the
same day, over the frames (``sky_animate``): the sky is resolved every ``step`` minutes (10 by default) and keyed
linearly at the frames those minutes map to: every Sky Texture's sun, the sun's and the moon's directions, the
night's depth and the moon light's power and direction. Rotation keys are unwrapped so none turns the long way round.
Ten minutes of sun is under 2.5 degrees of arc, so the straight lines between keys stay within a hundredth of a degree
of the true path. A run that ends before it starts is refused.

Keys
----

Every parameter of the sky can be keyed over the frames (``sky_keys``, ``sky_keyed``). ``key`` (a frame) adds the
request's sky as a key at that frame, replacing a key already there (on a still sky it starts the keys); ``keys`` states
them all: ``{"keys": [{"frame": 1, "time": "07:00"}, {"frame": 240, "time": "18:00", "look": "OVERCAST"}],
"place": {"city": "Cape Town"}}``, whose top-level fields are the defaults each key starts from (a key that states a
time, a moment or a sun replaces the defaults' when; one that states a sun drops their place and date; one that
states a look drops their weather; one that states any field of a weather group, the clouds with their deck, the
haze with its visibility and layer height, or the aerosols, drops that group of theirs, as a look's own groups are
replaced). ``key`` and ``keys`` do not combine with ``animate`` (Through the Day).

* **Between keys** the place, the clock and ``north`` move together: the instant (UTC), the latitude and the longitude
  (the short way round) are interpolated and the sun and the moon computed at samples on whole frames (what a render
  draws, so the sky is exact there): every 2.5 degrees of the sun's or the moon's hour angle (the sun's turns with
  local solar time: the clock's change plus four minutes a degree of longitude, so two keys at one instant on either
  side of noon still pass over it; the moon's lags it by 0.508 degrees an hour), of latitude or of north, every frame
  where that is nearly every frame, then bisected at whole frames wherever the sun drawn between two samples misses the
  true sun at their middle by more than 0.005 degrees (a high noon's sharp peak, the azimuth's swing near the zenith).
  A directly stated sun moves straight between its keys. The sun is keyed as its two angles (``Angelo Sun
  Elevation``, ``Angelo Sun Rotation``, and every Sky Texture's), and the direction the clouds and the night use is
  computed from them, so between keys they always agree with the disc. The work is bounded whatever the keys: at most
  500 keys (``sky_keys.MAX_KEYS``) and 5,000 samples (``MAX_SAMPLES``); spans that need few samples keep all they need
  and the rest share what is left, so a saved timeline always rebuilds (never refused). Keys are written in bulk, one
  call per F-Curve.
* **At the keys**: cloud cover, the deck's height and size, haze or fog (density and forward scattering), aerosols,
  the exposure, the star (temperature, disc size and intensity, limb darkening, EEVEE's sun angle) and moonlight. The
  night's depth and the moon light follow the samples. Every key is linear.
* **What Blender cannot animate** is built for the largest need: the clouds and the stars and moon
  exist when any key needs them (cover 0 draws a clear sky; the night layer is built from a sample that has the moon,
  and a directly stated sun's samples draw no moon); the haze box is built for the highest layer and its height keyed
  by scale (a clear key keeps its neighbour's height at density 0); EEVEE's volume range reaches the box's farthest
  corner from the camera and the camera's clip end past it. The deck's drift is the wind's exact integral in the
  scene's frame rate: quadratic where the wind changes linearly between keys, which a Bezier key at each key with its
  handles a third of the way along at the wind's slope draws exactly, extended linearly at the end winds, so the
  clouds never jump and no key is made per frame.
* **Playback** is Blender's own animation: no frame-change handler, no Python driver. Measured on the Linux lane VM
  (56 cores, ``measure_sky_keys_playback.py``; ``frame_set`` over 240 frames, the median): a still sky 0.001 ms a frame;
  Through the Day (07:00 to 17:00 over 240 frames) 2 F-Curves, 122 keys, 0.013 ms; a keyed day of three keys with
  weather and a star 30 F-Curves, 1,480 keys, 0.12 ms a frame and 75 ms to apply; with wind 0.06 ms; the most a keyed
  sky may be (500 keys a day apart, every value changing, 5,000 samples) 110,320 keys, 0.17 ms a frame and 0.89 s to
  apply (one call a key took 39 s: hence the bulk keys), within the 10 s a wrapped operation may take
  (:doc:`wrapped_ops`). A 16 px, one-sample Cycles render (the sky's tables rebuilt each time) took 90 ms keyed against
  85 ms still.
* **Cost.** ``test_blender_sky_keys_bound`` applies that most a keyed sky may be (its 500 keys 100 frames apart, so
  the timeline holds all 5,000 samples, checked), with haze, through the operator to scenes of 2, 2,000 and 20,000
  objects: 20 timed trials each after a warm-up with no sky on, and 20 replacing a keyed sky already on; every p95 is
  checked against the 10 s turn budget. Operator timings on the Linux lane VM: 0.76, 0.88 and 2.50 s with no sky on,
  0.75, 0.84 and 1.83 s over a keyed sky. The keys' own work is constant; what grows is the scene's object count, for
  a still sky as much as a keyed one (the haze's reach reads every bounding box, and adding the haze box rebuilds the
  depsgraph). Mac 1's trials come from its billed queue; Windows joins the release-wide measurement on the
  candidate's build, and the declaration states no bound until those exist.
* The scene keeps the whole keyed request (``angelo_sky``) and the animation is rebuilt from it on the scene's own
  World, haze and moon (``sky_system``'s ownership), so a linked copy that keys never changes the source's sky, a saved
  file keeps it, the card's Cancel and a settled preview put back every key, and Take Off removes it. The card adds a
  key to the keys it opened with (never the scene's live state, which a preview may have changed), starting from the
  key it shows: a control left alone keeps that key's fields (a place's time zone, a custom star temperature); a
  changed one replaces its group and states it in full (a look or ``NONE``, the star). A still sky applied over
  a keyed one replaces it. ``facts`` reads each key's sun back at its frame (``keys``).
* **Whose keys** (``sky_world_keys``): the World's node tree, rebuilt by every Apply, is keyed in an Action of the
  sky's own (``Angelo Sky Tree``), which the next Apply removes; Blender never keys it into a slot of the World's
  Action, and a NODETREE slot already there (a person's other take) is never touched. On the World itself the sky keys
  its shadow's size (``sun_angle``) and the wind's drift, in the channel group ``Angelo Sky``, and removes only those
  curves, from every layer and strip of the World's slot (an Action another World shares is copied first). A person's
  key or driver on one of those two channels, or the World's animation in NLA tweak mode (its Action read-only), refuses
  Apply, keyed or still, before anything changes, with what to do. A curve that already holds keys takes the sky's in
  bulk whole (``test_blender_sky_world_keys``).

Engines
-------

Cycles samples the sky's sun disc from the world. EEVEE extracts the world's brightest part as a sun light: Sky and Sun
turns on its shadows (``World.use_sun_shadow``) and sets its angle to the disc's, so both engines light with the same
sun, and EEVEE's volume range (``eevee.volumetric_end``) is widened to reach the haze layer (and the camera's clip end
at most), and its volume slices are crowded towards the camera (``volumetric_sample_distribution`` at least 0.98). Take
Off puts both back. The haze scatters forward in Cycles (a glow towards the sun) and evenly in EEVEE, through a Material
Output for each engine: EEVEE lights a forward-scattering volume from the world with an approximation that draws a
coloured ring around the sun at an angle set by the anisotropy (measured on Mesa; Cycles is clean).

EEVEE reads that sun from its world probe. Blender takes one sample at the centre of each octahedral texel, and near
the probe cube's three-face corners those texels lie several cube texels apart, so a disc smaller than that spacing (a
star, a small Sun Size, an HDRI's sun) was misread there: Blender's own Sun lit the ground 1.18 times Cycles' at such a
corner. Angelo's fork takes each texel's sun as the mean of 4x4 samples over its footprint (clipped at the octahedral
fold), its direction weighted the same way, and keeps the centre sample for the probe's own radiance
(``eevee_lightprobe_sphere_bake.bsl.hh``); upstream Blender (main of 2026-12-03) still takes one sample. It changes
EEVEE's output for every scene with a world sun or HDRI (the stock Sun at 1.05 to 1.07 times Cycles' at every bearing).
``test_blender_sky_star_eevee`` checks the stock Sun against Cycles and each star against the Sun at every bearing,
the corner included. Measured on the lane VM at that corner (35.26° up, 45° round) for discs 0.09 to 1.44 degrees
across: 1.051 to 1.094 times Cycles' light with the footprint mean, against 1.067 away from the corner (Blender's
one-sample extraction: 0.755 to 1.182); the test requires the corner within 0.05 of the off-corner bearing at every
disc size.

For EEVEE's disc filtering (``gpu_shader_material_tex_sky.bsl.hh``), the sample footprint is an estimate recovered from
finite GPU derivatives (approximating the cubemap face step while EEVEE's octahedral mapping spans ``2N - 2`` intervals
in ``eevee_lightprobe_sphere.bsl.hh``), and the resolved probe disc's limb-weighted inner rim ramp uses four-point
Gauss-Legendre quadrature (``sky_star_ramp_flux``) for approximate planar flux preservation. Known mapping limit: this
footprint guarantee applies to untransformed World cubemap directions; nonuniform mapping on a Sky Texture's Vector
input can shrink the derivative cross product while leaving one sampling axis wide, which can undersize the estimated
footprint along that axis.

Fog between the camera and a card 2 m away, as a share of a far card's, against Cycles (``test_blender_sky_light_eevee``
allows three times, plus 0.005 for render noise; one value for every platform, 64 volume samples, render time
unchanged):

===========================  ===========  ============
Slice distribution           Apple Metal  Linux (Mesa)
===========================  ===========  ============
0.95 (earlier 2.2.0 builds)  3.9 times    2.5 times
0.98                         1.6 times    1.1 times
===========================  ===========  ============

Measured on the 2.2.0 base app with this add-on (Metal on an M5 Max, Linux on the lane's build); 0.99 reached only 1.5
times on Metal. EEVEE's own default (0.8) had put about ten times Cycles' fog there when first measured.

Applying and taking off
-----------------------

``angelo.sky`` (chat bar :menuselection:`+ --> Create --> Render --> Sky and Sun`, or F3) opens `The card`_. Its EXEC
path takes ``city`` (or a named latitude) or ``latitude``/``longitude``/``timezone``, ``date`` (empty: today),
``time`` (wins) or ``moment``, ``look``, ``clouds``, ``haze``, ``visibility``, ``aerosols``, ``star``,
``sun_temperature``, ``sun_irradiance``, ``limb_darkening``, ``north``, ``key`` with ``key_frame`` (0: the current
frame) and ``clear``, or ``request`` as JSON with everything
``sky_spec.resolve`` takes. The sky goes into the scene's own ``Angelo Sky`` World; the World the scene had is kept
and put back by Take Off (``clear``), which also removes the haze layer. Applying again rewrites the same World and
haze layer. One Undo step. A request with no date keeps the date it resolved to, so restoring it on another day
(the card's Cancel) gives the same sun.

What the sky keeps
------------------

Values it replaced (EEVEE's volume range and distribution) and the request are JSON on the scene (``angelo_sky``).
The datablocks are ID pointers on the scene, never names: the sky's World, the person's World, the haze, the moon and
the render camera (``sky_system.REFS``, leading underscore so Custom Properties hides them). A pointer is a user, so a
.blend saved with the sky on, or during the card's preview, keeps the person's World even when the scene was its only
user and it has no Fake User; Take Off after reopening puts it back with its own nodes.

What the person does while the sky is on wins. Any World the scene shows other than its sky's own is their pick
(``sky_system.chosen``): a World from the Lights card's World row or Blender's own, a copy of the sky's World, another
scene's sky World. Take Off leaves it, a new Apply keeps it to put back (so the file keeps it too), and Cancel on the
card leaves it, even when it was picked while the preview was on, after the preview showed again, or in a file saved
with it shown and reopened.

Each World, haze and moon the sky makes points to its scene (``sky_system.OWNER``). A scene rewrites or removes one only
when it made it and nothing else uses it: nothing in Blender's own user map but the scene (another scene's World, root
collection or World Override, a collection, an instance, a Geometry Nodes Object Info, any datablock), and in the scene
nothing beside its sky (its own view layer's World Override, an ID property of its own). Otherwise it stops using it and
makes its own. Blender's Linked Copy shares the World and objects and copies the scene's properties, so a copy that
applies or takes off never rewrites or removes the source's sky, nor the source the copy's: it takes the shared object
out of its own scene collection, and a sky World it showed goes once nothing uses it. Full Copy duplicates the World and
objects and remaps both kinds of pointer to the duplicates, so the copy owns its sky. A made haze or moon anything but a
scene uses (a collection of the person's, an instance of it, a node) is theirs: no Apply or Take Off removes it; the sky
only stops using it.

Each sky World has its own cloud and night node groups, which it records by pointer with a print of what it built
(``sky_nodes.GROUP_REFS``: its sockets, each node's settings and inputs, its links and whether each is muted; never a
node's name, which Translate New Names makes in the interface language, nor a mark on the group, which a copy would
carry too), so building another scene's sky never empties this one's or drops the keys on their inputs. The record is a
user, so a group the World made stays in a saved file while the World does, and a recorded group still exactly what the
add-on builds is used again rather than built again. When a World is rebuilt or removed, a group it leaves with no user
goes only while it is still what the sky built (``sky_nodes.release``, ``settle_released``); any other, whatever its
name (a group the person added, their edit of the sky's, a copy Blender's Remap Users put in the record), keeps a Fake
User, so a save keeps it. The one case this cannot tell apart, by the coordinator's decision on the review of
aa1179b1679: an unedited copy of the sky's group that Remap Users put in the record is the sky's own, as nothing Blender
keeps distinguishes it (pointers are remapped, marks are copied, names can change); no content is lost, since the sky
builds the same group again. The clouds' wind reads the frame rate of the scene the sky is for.

Fog stretches the render camera's clip end past the haze. Each scene's sky keeps how far it needs its camera to reach
(``clip_need``), and a camera is stretched only when some scene's sky needs it to reach farther than it does: its own
value is then kept on it (``sky_clip.CLIP_BASE``). A camera two scenes share reaches the farthest either needs,
whichever applied first and whichever is taken off first, and gets its own value back when no scene's sky needs it. Any
change by hand while a sky is on becomes the camera's own value, and a camera shortened by hand below a haze reaches it
again at the next save, load or Undo, as does a scene deleted with its sky on give its reach back
(``sky_clip.settle_clips``).

Sky and Sun first ships in 2.3.0: a state that internal builds before it wrote naming its datablocks, or a preview mark
without its underscore, is ignored, never read as this build's, so no object or World is claimed by a name
(``sky_system._INTERNAL_KEYS``); a preview mark on such a scene is dropped, never putting a sky over the World it shows;
a state that held its datablocks by pointer is this build's, the camera's value it kept on the scene left out.
Prerelease 2.3.0 files that wrote a format-3 (name-hashed) key record (``sky_world_keys.RECORD`` before format ``4:``)
refuse Apply with ``OLD_FORMAT`` (and if saved during a live preview, reload recovery also refuses and clears
``_angelo_sky_preview``, leaving the previewed sky visible); recovery is to run **Take Off** (copying the World first if
it holds hand animation) and reapply the sky. Appending
a scene saved during the card's preview settles it like a file load (``blend_import_post``). The card holds the scene
Sky and Sun was opened for, by its session id: renamed, its preview, Apply and Take Off still find it; deleted, they
touch no other scene and the card is no longer live. Its preview stays on that scene whichever window shows the card;
Apply, Key at Frame and Take Off run only while the card's window shows it (``card_scene``, below).

The card
--------

``sky_card``, in the 3D view's corner that covers least of the camera frame (``card_keep_clear``; it takes the keys but
draws no scrim over the view): **Location** (a listed city, or "latitude, longitude"), **Date** (typed in the interface
language's order, its letters as the hint: "TT.MM.JJJJ" in German; any separators, and ISO in every language; the
request stays ISO), **When** (the moments, or At a Time with a **Time** field), **Weather** (Custom, or a look, which
replaces the **Clouds** and **Haze** rows), **Clouds**, **Haze** (segments, or a list where a label would not fit its
segment), **Star**, **Stars and Moon at Night** and **Through the Day** (an **Until**
moment, over the scene's frame range; its caption names the chosen times). Two buttons: **Key at Frame N** adds the
choices as a key at the current frame (the sky then moves between its keys), and **Apply** puts the choices on as a
still sky or, with Through the Day, a run, replacing a keyed sky. A keyed sky opens on its key at or before the
current frame, with its keys' frames in the caption. Under them, as the choices change, the date
in words, the sun's elevation (the language's decimal mark), its compass direction and the local time
(``sky_spec.resolve``), and a note when daylight saving could not be known. Apply is offered only for a place it knows.
**Take Off**, with its note, when a sky is on. Below 800 px of view height (times the interface scale) the subtitle
and the toggles' captions are left out. The result moves to the corner.

Where every corner would hide more than a quarter of the camera frame (``card_fold.FOLD_SHARE``; a 1024 x 700 window
hides 68% of a centred frame), the card opens folded to its title bar, which says what the sky is for ("Sky and Sun ·
Lisbon · Golden Hour · Scattered"); a click on the title row or the chevron opens it, and the person's choice stands.
Folded, it is a corner card, so the scene under the live sky can be orbited and picked; open, it keeps the 3D view and
its keys (Tab, Return, Esc). Open over the frame, it is see-through while the pointer is elsewhere. Its title bar drags
it, and it then stays where it is put.

The sky is shown live while the card is open (``sky_preview``): a change waits 0.25 s for the next, then the still sky
(a run through the day at its start, so the World is never keyed) goes on through ``sky_system.apply`` with no Undo
step. Closing without Apply (Cancel, Esc, the close button, a file opening) puts back what the scene had: the sky it
had, applied again, or the person's own World. When that would change or delete animation the person added to the
preview's World (a key, a driver, a strip, an Action or a take of their own: ``sky_world_keys.deletable``), Cancel
says why on the card and keeps the preview; a second Cancel closes the card with the preview kept. Take Off keeps such a
World in the file (a fake user) instead of deleting it. Apply keeps the choices as one Undo step; Take Off puts the
World back.
Known limits (2.3.0): the record (``sky_world_keys``) reads the World curves the sky wrote, the node tree's whole
animation data and the layers and slots of the sky's tree Action, not either Action's own ID data nor the World's
animation data around its curves. A marker or a manual frame range added to a generated Action, a take or layer
setting added by hand to the generated World Action, or a shared Action assigned in World Properties to an unapplied
preview, can be lost on the next Apply, Cancel or Take Off; so can an edited tree Action once its World's record has
been removed by hand. Copying a generated tree Action (which inherits ``TREE_TAG``) with matching layers and slots and
assigning that copy back to the same node tree is treated as equivalent to the original binding, so Apply can delete
that replacement when the tree is its last user, along with Action-level data (such as markers) that the digest omits.
Reload stability covers the generated sky bindings (owning Scene, World, World node tree and local tagged tree Action);
any non-bound driver target falls back to its ``session_uid`` (and library filepath), which is session-scoped because
reloading a ``.blend`` file regenerates ``session_uid`` and makes such a record appear edited (current generated skies
only bind generated sky targets; any future path recording external targets would need persistent ID references).
Prerelease files carrying a format-3 record return ``OLD_FORMAT`` on Apply (and leave a saved preview visible after
clearing its preview mark); recover by running **Take Off** and reapplying. Keep hand animation on a World or Action of
your own: the guard refuses to touch those.
The preview is never kept as history: Blender records any Undo step taken while it shows (a click while the card is
folded, an agent edit), so the scene carries a mark of what to put back, and after an Undo, a Redo or a file load a
marked scene gets that back (or, with the card open, its choices shown again); a request with no date is put back for
the card's day, which the mark records. The mark (``_angelo_sky_preview``) stays out of Custom Properties, and the
settle timer is persistent, so a file load in the same tick as an Undo never leaves settling off. Ctrl+Z after Apply
gives the scene as it was before the card. The card belongs to the scene it opened on (``card_scene``): its preview
stays on that scene, and Apply, Key at Frame and Take Off write it only while the card's window shows it; with the
window switched to another scene they change nothing and the card says to switch back. The scene its preview edits
is the one the card is bound to (``card_host.request(..., scope=card_scene.resolve(context))``: under a scene
override, with INVOKE_SCREEN, from a timer), and ``_apply`` refuses a preview of any other scene.

The agent
---------

The feature guide's ``sky`` entry teaches ``bpy.ops.angelo.sky(...)`` in ``angelo_execute_python``; the declaration
``light_sky_ops.WRAPPED_OPS`` (``sky``) is registered for the shared runner. Its checks: the sky is on with the
multiple-scattering model; the sun is within 0.01 degrees of the requested position (re-resolved from the parameters);
EEVEE's extracted sun casts shadows and the disc is on (engine parity); the haze's visibility is the one asked; the
scene's own World is kept; the star's temperature is the one asked. For a key every check reads the World's curves at
the key's frame, against the key as asked resolved on the timeline it joined (its inherited place, date, weather and
star), whatever frame is current. The receipt names the World, the sun's elevation and rotation, the clouds and the
haze, the current frame, each key's frame, date, sun, star and haze, and a note where the frames cannot show the
sun's motion. A
rendered look of the camera (:doc:`agent_execution`) checks the picture.

Validation
----------

``test_native_sky_spec``: elevation at the equinox, the solstice's declination, the equation of time's extremes,
morning and evening azimuths on three continents; published sunrises and sunsets in six cities within two minutes;
moments in order and at their heights; polar refusals; the standard-time fallback without a tz database; the
rotation against Cycles' own direction formula; Koschmieder; clouds by oktas; the places table.

``test_native_sky_star``: the star against blackbody geometry at held-out temperatures and irradiances, the disc's
irradiance at any size, the flux-preserving limb law integrated over the disc, refusals; every look a distinct weather
that never sets the place or the time, groups replaced by stated fields; dawn and dusk at nautical twilight on three
continents, midnight the day's lowest sun, the moments in the day's order; the Arctic Circle's midnight sun at the
solstice, the pole's sun at its declination; keys' defaults and refusals, a merged key, the sun between keys against
the sun computed at the interpolated instant, one sample a frame at most, the short way round the date line, the
wind's integral; the declaration's star, look and key checks. ``test_native_sky_card_extras``: the Weather, Star and
Key rows, a keyed sky opening on its key, its open lists reachable in the view (wheel both ways, right to left).
``test_native_sky_card_scene``: Apply, Key at Frame and Take Off write only the scene the card is bound to.

``test_native_light_sky_ops``: the declarations register, their schemas and defaults validate, every parameter is an
operator property with its default, enums are the models', and the checks on good and bad snapshots.

``test_native_light_sky_cards``: the card's layouts and its request; ``test_native_light_sky_card_fit``: short views
(the scroll starts below the heading's icon; the Lights card's compact step, then the kit's scroll; both cards'
buttons stay whole as a footer at any scroll offset); ``test_native_sky_preview``: the preview and its history mark.

``test_native_eval_leaks`` (the scan is the helper ``eval_leaks``, whose docstring states its scope and rules): no eval
task of any lane, keyed by (set, id), is answered in what the model reads: the shipped add-on's string literals
(joined pieces too; a registered class's docstring when it has no ``bl_description``), its data files and the script
guard's C++ refusal texts; the bundled Codex fork's own instructions are not covered. No run of a prompt's or a
steer's words (a short text whole, each CJK character a word); no case's answer literals (``ANSWERS``, dates, times
and coordinates also restated) all in ONE entry, a .py literal or a data file's own entry, so a guide teaching the fix
in general passes; no ``bpy.ops.angelo.*`` call holding a case's graded arguments (``ANSWER_PARAMS``); no eval scene
object (``SCENE_OBJECTS``) quoted. Every task declares ``ANSWERS`` or ``ANSWERS_NONE``, or is on
``eval_leaks_undeclared.json``, which may only shrink. The light-sky live cases: dev golden_hour, rim_left and lisbon
(lisbon was held out until the Sky guide's example turned out to be its answer, 11-27); held out nairobi, overcast_fog
and key_fill.

``test_blender_sky_light`` (background, Cycles CPU and EEVEE): the sun lights a grey card from the computed direction
(its shadow falls opposite the azimuth), EEVEE and Cycles agree on the lit-to-shadow ratio, overcast removes the hard
shadow, fog fades a far card towards the sky, a 1.2 km ground under light haze and a low sun is lit evenly and dimmed by
no more than the sun path's extinction, a camera clipping at 100 m sees the same misty night horizon as one seeing 100
km (its clip end reaches past the haze and Take Off restores it), Take Off puts the World, volume range and objects
back, and the operator's EXEC path with its refusals. ``test_blender_sky_scene_data`` (background, no render): the
person's single-user World saved and back after Apply and during an uncommitted preview, a scene with no World, Linked
and Full Copy applied and taken off in both orders without touching the other scene, a shared camera's clip end, an
undated sky restored on another day. ``test_blender_sky_scene_users`` (background, no render): a World picked over the
sky (another, a copy of the sky's, another scene's sky World, one picked mid-preview) kept by Take Off, a new Apply
(saved) and Cancel; two scenes sharing a camera, either one going first, one deleted, and a small hand edit to a large
clip end; a haze in the person's collection, an instance of it, a Geometry Nodes Object Info and a World Override in
another scene; the card's scene switched, renamed and deleted; a cloudy night's node groups through another scene's sky,
and an artist's group named like the sky's. ``test_blender_sky_scene_edges`` (background, no render): a linked copy's
own sky after the source's Take Off, a pick kept through a refreshed preview and a reload, the scene's own World
Override and ID property, a camera shortened or nudged by hand, a card opened for another scene and its wind's driver,
an artist's group, or their copy of a sky's, in a sky World, a deleted scene's card, a state an internal build wrote and
a saved haze's slices. ``test_blender_sky_scene_gui`` (GUI, en and narrow) drives the same through the card: Apply,
save, the file read by a fresh process, reopened and taken off; saved during the preview and settled on reopening;
Linked and Full Copy applied and taken off while the window switches scenes, the source unchanged; Place Light on the
linked copy lighting only it.
``test_blender_sky_star_keys`` (background, Cycles CPU): a red
dwarf tints the sky red at the sun's sunlit brightness; its disc through a long lens gives the sun's light however
large it is drawn, and a stronger limb coefficient darkens the edge at equal flux; a keyed day from morning to an
overcast evening on the sun's true path with clouds, haze, star and wind keyed, read back per key, a key added by the
operator, kept through a saved file, put back by the card's restore, replaced by a still sky and taken off with nothing
left; a linked copy's key never touching the source; a keyed wind that plays in any frame rate and is put back the same
after the rate changed; Lights' World power refused on a keyed sky's daylight (playback would overwrite it), still
skies unchanged. ``test_blender_sky_star_denoise`` (background, Cycles CPU, OpenImageDenoise): a blue star's small disc
(under half a 5x5 box) and a large one, few samples with Denoise off and on against a many-sample reference: the
denoised disc keeps its light and colour; its light, colour and edge-over-centre ratios are the baseline the Cycles
background bypass's proof compares against. ``test_blender_sky_keys_bound`` (background, timed): the worst keyed request's p95 at 2, 2,000
and 20,000 objects within the turn budget.
