.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Place Light, Light Rig and Lights
=================================

Three tools for lighting by what the light does rather than where it is: **Place Light** puts a light where its
highlight, its light or a shadow lands on a point you choose; **Light Rig** puts role lights (key, fill, rim, back,
top) around the subject as the camera sees it, at stated ratios; **Lights** lists every light and the World with
on, off, solo, power in stops and color temperature. They change only Blender's own lights and World.

Status (2.2.0, in progress): the models (``light_spec``), the scene side (``light_system``), the modal tool
(``light_place_tool``), the operators and + menu rows (``light_ui``), the Lights card (``light_card``) and the agent's
declarations (``light_sky_ops``) are implemented. The agent reaches them through ``angelo_execute_python`` and the
feature guide's ``light_tools`` entry until the shared wrapped-operation runner lands (:doc:`wrapped_ops`). Gobos and
light textures are not built yet.

Placing by a point
------------------

``light_spec.place``, then ``light_system.place`` moves and aims the light (-Z at what it lights, +Y as near up as it
can be):

HIGHLIGHT
  On the viewer's ray mirrored about the surface normal at the point, ``distance`` away: its reflection (the
  highlight) sits on the point as that view sees it. A face seen from behind mirrors on the side the viewer sees.
DIRECT
  On the normal, facing the point square on. A face seen from behind (a room's wall modelled outward, a one-sided
  ground) puts it on the side the viewer sees, never behind the surface.
SHADOW
  On the line from the point through the shadow caster's centre (the selection's bounding box, or ``caster``),
  ``distance`` beyond the caster, so the caster's shadow falls on the point.

Moving a light keeps the light on its target the same: its power follows the squared distance (inverse square),
unless asked not to (Alt in the tool, ``keep_light`` False).

The tool
--------

``angelo.light_place`` (chat bar :menuselection:`+ --> Create --> Render --> Place Light`, or F3) in a 3D View works on
the active light, or a new area light. The light follows the pointer over any surface that can be selected (never
the haze layer
of :doc:`sky_atmosphere`); a line and a ring show what it lights. **Wheel**: nearer or farther; **Ctrl+Wheel**: power
by a third of a stop; **Shift+Wheel**: size (softness: an area light's size, a point or spot light's radius, a sun's
angle); **Alt**: move without changing the power; **Tab**: Highlight, Direct, Shadow; **click**: keep (no key keeps it, so a Return typed for the chat never places a light);
**Esc** or a right click: everything back (a new light is removed); so when Blender ends the tool itself (its window
closes, a file opens). Middle-mouse and trackpad navigation still work. The agent's call checks every input first, so a
refused call (an unknown object, no camera, no normal, a shadow with nothing to cast it) leaves no new light, and
nor does any other failure after it made one.
One Undo step. Started from the + menu (the chat) or any other editor, it runs in the window's largest 3D View. A
hint card in the view's corner (``light_place_card``; Director has no status bar) shows the mode, the light's
distance from the point and its power as they change (the language's decimal mark), and the keys, with Ctrl, Shift
and Alt named as Blender's keymaps name them in the interface language; it takes no input. It opens no stock redo
panel: the hint card and the Lights card are where a light is adjusted. A new light is named by
Blender's rule for new data (translated only with Translate New Data on).

Its EXEC path (the agent's): ``light`` (empty: the active light or a new one), ``mode``, ``object`` (the point of it
the scene camera sees towards its middle, by a ray cast, else its closest surface point) or ``point`` and ``normal``,
``distance`` (0: as now, 3 for a new light), ``keep_light``, ``caster``. The viewer is the scene's camera.

Light Rig
---------

``angelo.light_rig``: ``roles`` (any of KEY, FILL, RIM, BACK, TOP), ``side`` (AUTO, LEFT, RIGHT as the camera
sees it), ``light_type`` (AREA, SPOT, POINT), ``subjects`` (JSON names; empty: the selection, else every visible
mesh), ``key_irradiance`` (W/m² on the subject from the key, 3 by default: Blender's Sun at strength 3 lights a grey
well) and ``temperature`` (Kelvin, 0 white). Each role sits by azimuth from the camera's side of the subject, turning
towards the camera's right, at an elevation, ``3 ×`` the subject's bounding radius away, with a power for its stops
from the key and a size for its angular softness (``light_spec.ROLES``):

====== ======== ========= ===== ===========
Role   Azimuth  Elevation Stops Angular size
====== ======== ========= ===== ===========
KEY    40       35        0     30
FILL   55       10        -1.5  50
RIM    145      25        +0.5  15
BACK   180      50        0     20
TOP    0        85        -1    60
====== ======== ========= ===== ===========

The side (LEFT or RIGHT, as the camera sees it) is the side of the camera the light is on; an azimuth never carries one.
Usual sides: the key right, the fill and rim left, back and top right. A stated side is the key's; the fill and rim go
opposite it (a lone role takes the side asked: "a rim light from camera left" is RIM, LEFT). Power is set for the
irradiance on the subject on axis: point and spot lights radiate ``P / (4 pi d²)``, area lights ``P / (pi d²)`` (one
Lambertian face, small against its distance), sun lights are W/m² (``energy_for``). A role's light is tagged
(``angelo_light_role``) and applying it again moves that light, never a second one. Given another light type, a role's
light this scene owns is replaced here: the old one leaves this scene's collections and then the file, unless something
still references it: another scene's own collection keeps it there, a Fake User keeps it, and a scene naming it other
than in its collections (a keying set path, which Blender saves but doesn't count) keeps it with a Fake User, whatever
else still counts it, so a save never drops what it names. A shared rig light is changed where it is owned: one this
scene reaches through a collection something else also uses (another scene, a collection instance, another collection,
a custom or add-on property pointing at it, anything the scene itself holds besides its tree's links such as its root
collection's property, a Freestyle line set or a keying set path, an importer), one another object uses (a
parent, a constraint), one a scene shows through its background set, one this scene shows only from its own background
set, or one from a linked file or library override is left as it is, and Light Rig says what shares it and the way out,
with nothing changed (``light_owner``, judged from Blender's user map, with a count of each collection's users as a
backstop). An add-on property that takes a name Blender's own answers to on a type the rig reads
(``Collection.users``, say) makes Light Rig refuse, naming it, before it reads that name. Known limit: an add-on
property under another Blender name (``BlendData.user_map``, say) can stop Light Rig with an error instead, and on a
type that keeps add-on properties (a scene, an object) reading it gives that add-on's empty property its default
storage; no light or other data changes. A rig asking for several lights checks them all first and changes all or
none. If it still fails part-way (which needs such an add-on, or a failure inside Blender), it puts everything back
except the view state of the affected lights in every scene (a light returned to a collection goes to the end of its
list, and its settings on each collection link, its Local View membership, its visibility in the view layer (the eye
icon), its selection and the active object can reset), and a failure in the last step (removing the old light or
taking its name) is not undone.
While a light is solo, the rig's other lights wait off, and leaving solo turns them on.
Rig lights are not seen by the camera (an area light's panel would otherwise show in the frame); reflections still show
them, as a studio's soft boxes show in a product's gloss.

Gobos and IES
-------------

``angelo.light_shape`` (``light``, ``gobo``, ``ies``; the Lights card's **Pattern** and **IES profile**), in
``light_shape``:

* **Gobos** are a pattern card in front of the light: a plane parented to it on its axis, 15 % of the way to what it
  lights (3 m when it lights nothing in particular), sized to the beam, with a cut-out material that casts shadows
  (EEVEE's transparent shadows) and is never seen by the camera, in reflections or in volumes. Being geometry, it
  patterns the light the same in EEVEE and Cycles (EEVEE ignores a light's node textures). Angelo's own patterns from
  Blender's procedural textures: WINDOW (a four-pane opening inside the beam, with the wall around it blocking, so the
light lands as a window rather than as the beam's round edge), BLINDS, LEAVES, DAPPLE, BREAKUP. A sun refuses one.
* **IES profiles** are written from analytic curves as IESNA LM-63 text inside the file (an IES Texture node in
  Internal mode on the light's node tree): DOWNLIGHT (cos⁴ cut off at 35 degrees), NARROW (a Gaussian 8-degree beam),
  BATWING (peaking 40 degrees off axis) and FLOOD (cosine to 75 degrees). Nothing is loaded from disk. Cycles renders
  them; EEVEE draws the light unshaped, and the operator says so.

Lights
------

``angelo.light_list`` opens the Lights card (it keeps the scene it was opened for: it lists and adjusts that
scene's lights wherever it shows, and Select, Place, Rig and HDRIs, which use its window, run only while its window
shows that scene; ui_kit.rst "Which window a card shows in"): every light (its color, name, type, power, temperature, off or solo)
and the World (its strength). It sits in the 3D view's corner that covers least of the picked light
(``card_keep_clear``); still over it, it is see-through while the pointer is elsewhere (``card_fold``). Its chevron
folds it to a title bar naming the picked light ("Lights · Key Light"), whose row opens it again; its title bar drags
it, and it then stays where it is put. A list longer than the view scrolls by whole rows. The card never shrinks below
the interface scale: in a short view it drops its subtitle and tightens its gaps (compact), and in one too short even
for that the card scrolls under its heading with its buttons kept below as a footer (the card kit's own scroll).
Picking a light shows **On / Off / Solo**,
**Power (stops)** **−1, −⅓, +⅓, +1** (one minus sign), color
temperature (its own color, 2700 K to 6500 K), **Pattern (gobo)** and **IES profile (Cycles)** (a sun says why it
has neither), **Place** (Place Light on it) and **Select** (once picked, the light or World is held by identity;
known limit: an unclicked list row still resolves by name at the click if a deleted light's name was reused before
redraw). The World shows its power, a **World** list of every World
in the file (``USE`` makes one the scene's) and **Find HDRIs…**, which opens the Angelo Library on its HDRIs. **Add Rig Lights** (a secondary button) runs Light Rig with key, fill and rim. Solo turns every other light off and keeps each light's
render and viewport visibility apart, by the light itself (``angelo_light_solo``; a rename keeps it), so leaving solo
puts both back as they were. ``angelo.light_adjust`` (``light``, ``action``
ON/OFF/SOLO/STOPS/TEMPERATURE, ``value``) is the same change for the agent; each is one Undo step.

The agent
---------

The feature guide's ``light_tools`` entry teaches ``bpy.ops.angelo.light_rig``, ``light_place`` and ``light_adjust``
in ``angelo_execute_python``; ``light_sky_ops.WRAPPED_OPS`` declares ``light_rig``, ``light_place`` and
``light_adjust`` for the shared runner. Checks: every light is aimed at its target within 0.05 degrees
(``light_system.rig_facts``: the angle between its -Z and the line to its stored target), every requested role is
placed, each role's irradiance is its stops from the key, and an adjusted light is in the asked state (solo: only it
on). A rendered look of the camera checks the picture.

Validation
----------

``test_native_light_spec``: the law of reflection on 200 random surfaces and viewers, direct and shadow placement,
the aim basis, power against irradiance and inverse square, rig roles where the camera sees them for random camera
headings and both sides, ratios and refusals.

``test_native_light_sky_ops`` and ``test_native_light_sky_cards``: the declarations, the card's layouts (picked
controls, the World's power only, a long list that scrolls) and its subtitles.

``test_blender_sky_light`` (background): a point light of ``energy_for`` gives the same render brightness as a sun of
the same irradiance in Cycles and EEVEE, so the stated irradiance is what the render shows; Light Place's highlight
lands on the clicked point in a mirror-like render; a rim light from camera left lights the subject's left edge;
solo, off, stops and temperature, and the EXEC paths' refusals.
