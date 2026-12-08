# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card's lighting and node maps (``light_maps``, ``node_maps``): one collapsed section.

Contract: doc/angelo/long_jobs.rst, "Lighting maps" and "Node maps". Opened, it
lists Cycles' Combined, Shadow, Diffuse, Glossy and Transmission bakes as
checkboxes; with a Diffuse, Glossy or Transmission map, the passes they read
(Direct, Indirect, Color; Combined always reads every one of its passes); with any
lighting map, the samples a texel. Below them, the active node of the material
the card offers (from a source when baking high to low) as one checkbox, with
its output chosen from a list when it has several. The card asks
``fields`` for the request's own fields and hands this editor its controls' clicks
(``act``). Reads Blender data while drawing, never writes it. Main thread only.
"""

from collections import Counter

from . import bake_maps_extra as extra
from .bake_maps_nodes import eligible, output_choice
from .bake_maps_text import LIGHT_LABELS, OUTPUT_IDENTIFIER, PASS_LABELS
from .ui_text import iface_, n_

TITLE = n_("Lighting and Node Maps ({count})")
LIGHTING = n_("Lighting maps (Cycles)")
PASSES = n_("Diffuse, glossy and transmission passes")
SAMPLES = n_("Samples a texel")
SAMPLES_WHY = n_("Light is noisy at few samples; OpenEXR keeps light above 1 as it is")
NODE = n_("Node output")
NODE_PICK = n_("{node} in {material}")
NODE_NONE = n_("Make a node active in the Shader Editor (the active object's material) to bake its output")
SOURCE_NODE_NONE = n_("Choose a source with an editable active material and an active node with a color, value or "
                      "vector output.")
OUTPUT = n_("Output")
SAMPLE_CHOICES = (64, 128, 256, 512, 1024)
DEFAULT_SAMPLES = 256
SPLIT = ("DIFFUSE", "GLOSSY", "TRANSMISSION")   # The maps the pass switches apply to.


def active_node(objects):
    """The first eligible active material and node among the given objects (None for a deleted one), with its
    bakeable outputs."""
    for obj in objects:
        material = getattr(obj, "active_material", None)
        if material is None or material.library is not None or not material.is_editable:
            continue
        tree = material.node_tree
        node = tree.nodes.active if tree is not None else None
        if node is not None and (outputs := eligible(node)):
            return material, node, outputs
    return None


def node_hint(high_to_low):
    return iface_(SOURCE_NODE_NONE if high_to_low else NODE_NONE)


class LightEditor:
    def __init__(self):
        self.expanded, self.open = False, False   # ``open``: the node's output list.
        self.lights, self.passes = set(), set(extra.LIGHTING)
        self.samples, self.node = DEFAULT_SAMPLES, None   # The checked OutputChoice.

    def update_node(self, found):
        """Build click values for the live outputs and clear a choice that is no longer offered."""
        choices = ()
        if found:
            material, node, outputs = found
            choices = tuple(output_choice(material, node, socket) for socket in outputs)
        if self.node is not None and self.node not in choices:
            self.node = None
        if self.node is None or len(choices) < 2:
            self.open = False
        return choices

    def version(self, found):
        choices = self.update_node(found)
        shown = tuple(zip(choices, (socket.name for socket in found[2]))) if found else ()
        return (self.expanded, self.open, tuple(sorted(self.lights)), tuple(sorted(self.passes)), self.samples,
                self.node, shown)

    def count(self):
        """How many lighting and node maps are selected for the request."""
        return len(self.lights) + int(self.node is not None)

    def valid(self):
        """A Diffuse, Glossy or Transmission map reads at least one pass."""
        return bool(self.passes) or self.lights.isdisjoint(SPLIT)

    def fields(self, found):
        """The request's ``light_maps``, ``node_maps`` and ``samples``."""
        self.update_node(found)
        out = {}
        lights = []
        for name in extra.LIGHT_MAPS:
            if name in self.lights:
                item = {"map": name}
                if name in SPLIT:
                    item["passes"] = [part for part in extra.LIGHTING if part in self.passes]
                lights.append(item)
        if lights:
            out["light_maps"], out["samples"] = lights, self.samples
        if self.node is not None:
            out["node_maps"] = [{"material": self.node.material, "node": self.node.node,
                                 "output": self.node.identifier}]
        return out

    def draw(self, b, found, grid, *, high_to_low):
        """``grid(b, action, values, labels, chosen)`` draws checkboxes in the card's two columns."""
        choices = self.update_node(found)
        b.disclosure("light_toggle", iface_(TITLE, count=self.count()), self.expanded)
        if not self.expanded:
            return
        b.gap(6)
        b.paragraph(iface_(LIGHTING), 12.5, x=b.pad + 2 * b.s)
        b.y += 4 * b.s
        grid(b, "light", extra.LIGHT_MAPS, LIGHT_LABELS, self.lights)
        if not self.lights.isdisjoint(SPLIT):
            b.gap(6)
            b.paragraph(iface_(PASSES), 12.5, x=b.pad + 2 * b.s)
            b.y += 4 * b.s
            grid(b, "light_pass", extra.LIGHTING, PASS_LABELS, self.passes)
        if self.lights:
            b.gap(6)
            b.paragraph(iface_(SAMPLES), 12.5, x=b.pad + 2 * b.s)
            b.y += 4 * b.s
            b.segmented("light_samples", [(str(n), str(n)) for n in SAMPLE_CHOICES], str(self.samples))
            b.paragraph(iface_(SAMPLES_WHY), 11.5, x=b.pad + 2 * b.s, width=b.inner - 2 * b.s)
        b.gap(10)
        b.paragraph(iface_(NODE), 12.5, x=b.pad + 2 * b.s)
        b.y += 4 * b.s
        if not choices:
            b.paragraph(node_hint(high_to_low), 11.5, x=b.pad + 2 * b.s, width=b.inner - 2 * b.s)
            return
        material, node, outputs = found
        b.checkbox("light_node", self.node or choices[0], iface_(NODE_PICK, node=node.name, material=material.name),
                   self.node is not None, x=b.pad, width=b.inner)
        if self.node is not None and len(choices) > 1:
            b.gap(6)
            labels = [iface_(s.name) for s in outputs]
            counts = Counter(labels)
            options = [(choice, iface_(OUTPUT_IDENTIFIER, output=label, identifier=choice.identifier)
                        if counts[label] > 1 else label) for choice, label in zip(choices, labels)]
            b.select("light_output_open", self.node, options, self.node,
                     open=lambda: self.expanded and self.open and self.node is not None, label=iface_(OUTPUT),
                     option_action="light_output", close_action="light_output_close")

    def act(self, action, value, current_node):
        """True when ``action`` was this editor's."""
        if action == "light_toggle":
            self.expanded, self.open = not self.expanded, False
        elif action == "light":
            self.lights ^= {value}
        elif action == "light_pass":
            self.passes ^= {value}
        elif action == "light_samples":
            self.samples = int(value)
        elif action == "light_output_close":
            self.open = False
        elif action in {"light_node", "light_output_open", "light_output"}:
            choices = self.update_node(current_node())
            if action == "light_node" and value in choices:
                self.node, self.open = (value if self.node is None else None), False
            elif action == "light_output_open" and self.node is not None and value == self.node and len(choices) > 1:
                self.open = not self.open
            elif action == "light_output" and self.open and value in choices:
                self.node, self.open = value, False
        else:
            return False
        return True
