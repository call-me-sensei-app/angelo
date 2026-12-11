# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests of how an in-between treats the layers of a character's Action (motion_layers; 2.2.0 anim-layers v5
review S8): it writes absolute poses into the bottom layer, never the active one, and only while the bottom layer is
what plays. Stand-ins of Blender's ActionLayer/ActionStrip/channelbag (the attributes the module reads) stand for the
layer stacks Add Layer, Offset layers, mute and solo make."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import motion_layers as L  # noqa: E402

SLOT = object()


def _curve(path, index=0, mute=False, keys=1, modifiers=0):
    """An F-Curve as the rule reads it (native is_fcurve_evaluatable: a path, not muted, keys or modifiers)."""
    return NS(data_path=path, array_index=index, mute=mute, keyframe_points=[None] * keys, modifiers=[None] * modifiers)


class _Strip:
    def __init__(self, curves):
        self.bag = NS(fcurves=[_curve(c) if isinstance(c, str) else c for c in curves]) if curves is not None else None

    def channelbag(self, slot, ensure=False):
        if slot is not SLOT:
            return None
        if self.bag is None and ensure:
            self.bag = NS(fcurves=[])
        return self.bag


class _Strips(list):
    def new(self, type="KEYFRAME"):
        strip = _Strip(None)
        self.append(strip)
        return strip


def _layer(name, curves=None, mix_mode="REPLACE", influence=1.0, mute=False, solo=False):
    return NS(name=name, strips=_Strips([_Strip(curves)]), mix_mode=mix_mode, influence=influence, mute=mute,
              solo=solo)


class _Wrapper:
    """What Blender hands Python for an ActionLayer: a NEW wrapper on every access, equal (``==``, ``as_pointer``) to
    another of the same layer but never identical to it (``is``), as for every non-ID struct (2026-11-30: the layer
    rule compared layers with ``is``, so the bottom layer never matched itself and every keyed rig was refused in the
    real app while these stand-ins, plain objects, passed)."""

    def __init__(self, layer):
        object.__setattr__(self, "_layer", layer)

    def __getattr__(self, name):
        return getattr(self._layer, name)

    def __setattr__(self, name, value):
        setattr(self._layer, name, value)

    def __eq__(self, other):
        return isinstance(other, _Wrapper) and other._layer is self._layer

    def __hash__(self):
        return id(self._layer)

    def as_pointer(self):
        return id(self._layer)


class _Layers(list):
    def __init__(self, layers, active=None):
        super().__init__(layers)
        self.active = active if active is not None else (layers[-1] if layers else None)

    def __iter__(self):
        return (_Wrapper(layer) for layer in list.__iter__(self))

    def __getitem__(self, index):
        found = list.__getitem__(self, index)
        return [_Wrapper(layer) for layer in found] if isinstance(index, slice) else _Wrapper(found)

    def new(self, name):
        layer = _layer(name)
        self.append(layer)
        return layer


def _rig(*layers, active=None):
    action = NS(layers=_Layers(list(layers), active), name="Walk", is_editable=True, override_library=None)
    return NS(animation_data=NS(action=action, action_slot=SLOT))


class Layers(unittest.TestCase):
    def test_one_layer_that_plays_is_admitted(self):
        self.assertFalse(L.absolute_refused(_rig(_layer("Base", ["loc"]))))

    def test_an_empty_offset_layer_made_active_is_admitted_and_the_bottom_layer_written(self):
        # Add Layer makes a new Offset layer and makes it active: the in-between must still go to the bottom layer.
        base, top = _layer("Base", ["loc", "rot"]), _layer("Offset", [], mix_mode="OFFSET")
        rig = _rig(base, top, active=top)
        self.assertFalse(L.absolute_refused(rig))
        self.assertIs(L.base_bag(rig), base.strips[0].bag)
        self.assertIs(L.base_bag(rig, ensure=True), base.strips[0].bag)
        self.assertEqual(len(L.curves(rig)), 2)

    def test_a_playing_layer_with_keys_above_is_refused(self):
        for mode in ("OFFSET", "ADD", "REPLACE"):
            rig = _rig(_layer("Base", ["loc"]), _layer("Upper", ["loc"], mix_mode=mode))
            self.assertTrue(L.absolute_refused(rig), mode)

    def test_a_layer_above_that_doesnt_play_is_admitted(self):
        self.assertFalse(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", ["loc"], mute=True))))
        self.assertFalse(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", ["loc"], influence=0.0))))

    def test_the_bottom_layer_must_play(self):
        for bottom in (_layer("Base", ["loc"], mute=True), _layer("Base", ["loc"], influence=0.0)):
            self.assertTrue(L.absolute_refused(_rig(bottom)), bottom)
        # The lowest playing layer is taken whole (Blender's evaluation): its mix mode and influence don't matter.
        for bottom in (_layer("Base", ["loc"], mix_mode="OFFSET"), _layer("Base", ["loc"], influence=0.5)):
            self.assertFalse(L.absolute_refused(_rig(bottom, _layer("Upper", []))), bottom)

    def test_solo(self):
        base = _layer("Base", ["loc"], solo=True)
        self.assertFalse(L.absolute_refused(_rig(base, _layer("Upper", ["loc"]))), "only the bottom layer plays")
        self.assertTrue(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", [], solo=True))),
                        "the bottom layer doesn't play")
        self.assertTrue(L.absolute_refused(_rig(base, _layer("Upper", ["loc"], solo=True))), "both soloed, both keyed")
        # A muted layer with solo=True does NOT silence unmuted Base (action_layers.cc action_has_solo_layer).
        self.assertFalse(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Ghost", ["loc"], mute=True,
                                                                                 solo=True))),
                         "a muted layer's solo hides nothing")

    def test_a_muted_layers_solo_is_ignored(self):
        # Native action_has_solo_layer: a soloed layer that is muted solos nothing, so the bottom layer still plays.
        rig = _rig(_layer("Base", ["loc"]), _layer("Upper", ["loc"], mute=True, solo=True))
        self.assertFalse(L.absolute_refused(rig))

    def test_only_curves_that_evaluate_count_above(self):
        # A muted F-Curve, or one with no keys and no modifiers, plays nothing (native is_fcurve_evaluatable).
        for curve in (_curve("loc", mute=True), _curve("loc", keys=0), _curve("", keys=1)):
            self.assertFalse(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", [curve]))), curve)
        self.assertTrue(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", [_curve("loc", keys=0,
                                                                                               modifiers=1)]))))
        # Blender's own emptiness test wins where it is there: a curve baked to samples (no keys) plays, a keyless
        # curve whose only modifier generates nothing does not (FCurve.is_empty).
        sampled, idle = _curve("loc", keys=0), _curve("loc", keys=0, modifiers=1)
        sampled.is_empty, idle.is_empty = False, True
        self.assertTrue(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", [sampled]))))
        self.assertFalse(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", [idle]))))

    def test_the_bakes_and_held_poses_read_the_same_rule(self):
        # anim_channels.absolute_channelbag (bakes, rest keys) refuses exactly where the in-between does.
        from angelo_agent import anim_channels
        cases = [_rig(_layer("Base", ["loc"])), _rig(_layer("Base", ["loc"], mute=True)),
                 _rig(_layer("Base", ["loc"]), _layer("Upper", ["loc"])),
                 _rig(_layer("Base", ["loc"]), _layer("Upper", [])),
                 _rig(_layer("Base", ["loc"]), _layer("Upper", ["loc"], solo=True))]
        for rig in cases:
            try:
                bag = anim_channels.absolute_channelbag(rig)
                refused = False
            except anim_channels.AnimationError as error:
                self.assertEqual(error.code, "ACTION_LAYERED")
                refused, bag = True, None
            self.assertEqual(refused, L.absolute_refused(rig))
            self.assertIs(bag, None if refused else L.base_bag(rig))
        linked = _rig(_layer("Base", ["loc"]))
        linked.animation_data.action.is_editable = False
        with self.assertRaises(anim_channels.AnimationError) as raised:
            anim_channels.absolute_channelbag(linked)
        self.assertEqual(raised.exception.code, "ACTION_LINKED")

    def test_upper_layer_with_only_muted_or_empty_curves_is_admitted(self):
        muted_curve = NS(data_path="location", mute=True, is_empty=False)
        empty_curve = NS(data_path="location", mute=False, is_empty=True)
        self.assertFalse(L.absolute_refused(_rig(_layer("Base", ["loc"]), _layer("Upper", [muted_curve, empty_curve]))))

    def test_upper_layer_with_unresolved_path_is_admitted_and_base_is_not_scanned(self):
        scanned = []

        class _Guard:
            def __len__(self):
                return 1

            def __iter__(self):
                scanned.append(True)
                yield "loc"

        base = _layer("Base", [])
        base.strips[0].bag.fcurves = _Guard()
        upper = _layer("Upper", [NS(data_path='["deleted"]', array_index=0, mute=False, is_empty=False)])
        rig = _rig(base, upper)
        rig.path_resolve = lambda p: (_ for _ in ()).throw(ValueError(p))
        self.assertFalse(L.absolute_refused(rig))
        self.assertEqual(scanned, [])
    def test_no_action_or_no_layer(self):
        self.assertFalse(L.absolute_refused(NS(animation_data=None)))
        self.assertEqual(L.bags(NS(animation_data=None)), [])
        empty = NS(animation_data=NS(action=NS(layers=_Layers([])), action_slot=SLOT))
        self.assertFalse(L.absolute_refused(empty))
        self.assertIsNone(L.base_bag(empty))


class Writers(unittest.TestCase):
    def test_the_in_between_writes_through_the_bottom_layer_only(self):
        # Every absolute writer of the in-between reads and writes the person's Action through motion_layers.
        addon = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        source = (addon / "job_motion_between.py").read_text(encoding="utf-8")
        body = source[source.index("def _replace_inside("):]
        # The bottom layer of the action the work copy carries (the person's merged copy, handed over at the finish).
        self.assertIn("base_bag(carrier or target, ensure=True)", body)
        self.assertNotIn("anim_channels.channelbag(target, ensure=True)", body)
        self.assertEqual(source.count("absolute_refused(target)"), 2, "refused at admission and again at the merge")


class PlayingLayers(unittest.TestCase):
    """What the world bound and the work copy read (2.3.0 hardening r1 MUST 1): the curves of every layer Blender
    evaluates, and which channels a playing layer above index 0 keys (action_layers.cc reserves raw evaluation for
    layer index 0 only, so any playing upper layer blends over what is below or defaults: refused)."""

    def test_channels_keyed_above_the_bottom_layer_are_blended(self):
        base = _layer("Base", [_curve("scale", 0), _curve("location", 0)])
        upper = _layer("Upper", [_curve("scale", 0)], influence=0.25)
        self.assertEqual(L.blended(_rig(base, upper)), {("scale", 0)})
        # Disjoint channels blend too: an Add layer's scale over a base that keys only location (r2 MUST 1).
        add = _layer("Add", [_curve("scale", 1)], mix_mode="ADD", influence=0.75)
        self.assertEqual(L.blended(_rig(_layer("Base", [_curve("location", 0)]), add)), {("scale", 1)})
        self.assertEqual(L.blended(_rig(base, _layer("Muted", [_curve("scale", 0)], mute=True))), set())
        self.assertEqual(L.blended(_rig(base, _layer("Off", [_curve("scale", 0, mute=True)]))), set())
        # Layer index 0 alone is taken raw regardless of its mix mode or influence.
        self.assertEqual(L.blended(_rig(_layer("Base", [_curve("scale", 0)], mix_mode="ADD", influence=0.5))), set())
        # Any playing layer above index 0 blends over defaults even when layer 0 is empty, muted, or excluded by solo.
        self.assertEqual(L.blended(_rig(_layer("Empty", []), _layer("Keys", [_curve("scale", 0)]))), {("scale", 0)})
        self.assertEqual(L.blended(_rig(_layer("MutedBase", [_curve("scale", 0)], mute=True),
                                        _layer("Add", [_curve("scale", 0)], mix_mode="ADD"))), {("scale", 0)})
        self.assertEqual(L.blended(_rig(base, _layer("SoloAdd", [_curve("scale", 0)], mix_mode="ADD", solo=True))),
                         {("scale", 0)})
        self.assertEqual(L.blended(_rig(_layer("SoloBase", [_curve("scale", 0)], solo=True),
                                        _layer("Upper", [_curve("scale", 0)], mix_mode="ADD"))), set())
        self.assertEqual(L.blended(_rig(base, _layer("Ghost", [_curve("scale", 0)], mute=True, solo=True))), set())
        self.assertEqual(len(L.playing_curves(_rig(base, upper))), 3)

    def test_a_muted_layers_solo_hides_nothing(self):
        base = _layer("Base", [_curve("scale", 0)])
        ghost = _layer("Ghost", [_curve("location", 0)], mute=True, solo=True)
        self.assertEqual([c.data_path for c in L.playing_curves(_rig(base, ghost))], ["scale"])
        soloed = _layer("Solo", [_curve("location", 0)], solo=True)
        self.assertEqual([c.data_path for c in L.playing_curves(_rig(base, soloed))], ["location"])


class BindSlot(unittest.TestCase):
    """Explicit handle-based slot binding (F9 r3 MUST 1): never accepts name-based auto-assign."""

    def test_binds_by_handle_overriding_auto_assign_and_rejects_missing(self):
        walk, hero = NS(handle=11, name_display="Walk"), NS(handle=22, name_display="Hero")
        action = NS(slots=[walk, hero])

        class _AnimData:
            def __init__(self):
                self._action = None
                self._slot = None
                self.action_slot_handle = 0

            @property
            def action(self):
                return self._action

            @action.setter
            def action(self, value):
                self._action = value
                self._slot = hero   # Simulate Blender's name-based auto-assign picking Hero.
                self.action_slot_handle = hero.handle

            @property
            def action_slot(self):
                return self._slot

            @action_slot.setter
            def action_slot(self, value):
                self._slot = value
                self.action_slot_handle = value.handle if value is not None else 0

        ad = _AnimData()
        bound = L.bind_slot(ad, action, 11)
        self.assertIs(bound, walk)
        self.assertIs(ad.action_slot, walk)
        self.assertEqual(ad.action_slot_handle, 11)
        self.assertIsNone(L.bind_slot(ad, action, None))
        self.assertIsNone(ad.action_slot)
        with self.assertRaises(RuntimeError):
            L.bind_slot(ad, action, 99)


if __name__ == "__main__":
    unittest.main()
