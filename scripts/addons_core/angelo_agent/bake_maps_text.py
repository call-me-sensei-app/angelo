# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The words a texture-set bake shows a person: channel and packing names, and its approval and card lines.

Shared by the Bake Maps card (``bake_maps_card``), the approval (``job_approvals``)
and the job's chat card (``job_chat``), so each says a channel the same way.
Constants are ``n_``-marked and translated where they are drawn; the model reads
the English identifiers (``bake_maps_spec``), never these.
"""

import re

from . import bake_maps_extra as extra
from .ui_text import iface_, join, list_join, plural_, n_

CHANNEL_LABELS = {"BASE_COLOR": n_("Base Color"), "METALLIC": n_("Metallic"), "ROUGHNESS": n_("Roughness"),
                  "NORMAL": n_("Normal"), "EMISSION": n_("Emission"), "ALPHA": n_("Alpha"),
                  "AO": n_("Ambient Occlusion"), "HEIGHT": n_("Height"), "MATERIAL_ID": n_("Material ID"),
                  "CURVATURE": n_("Curvature"), "THICKNESS": n_("Thickness"),
                  "OBJECT_NORMAL": n_("Object-space Normal"), "TRANSMISSION": n_("Transmission Weight"),
                  "COAT": n_("Coat Weight"), "COAT_ROUGHNESS": n_("Coat Roughness"), "SHEEN": n_("Sheen Weight"),
                  "SPECULAR": n_("Specular Level"), "SUBSURFACE": n_("Subsurface Weight")}
# Not Blender's own one-word labels ("Transmission", "Coat"): Blender's catalogue answers those first, without a
# context, and some languages hold another sense there (German "Übergang", a transition).
PACKING_LABELS = {"SEPARATE": n_("Separate maps"), "ORM": n_("ORM packed"), "GLTF": n_("glTF metallic-roughness"),
                  "UNREAL": n_("Unreal Engine"), "UNITY": n_("Unity")}
FORMAT_LABELS = {"PNG": "PNG", "OPEN_EXR": "OpenEXR"}   # i18n: file format names, never translated


# Lighting maps and their passes (bake_maps_extra): phrases of their own, for the reason above ("Transmission").
LIGHT_LABELS = {"COMBINED": n_("Combined Lighting"), "SHADOW": n_("Shadow Map"), "DIFFUSE": n_("Diffuse Pass"),
                "GLOSSY": n_("Glossy Pass"), "TRANSMISSION": n_("Transmission Pass")}
PASS_LABELS = {"DIRECT": n_("Direct Light"), "INDIRECT": n_("Indirect Light"), "COLOR": n_("Surface Color"),
               "DIFFUSE": n_("Diffuse Light"), "GLOSSY": n_("Glossy Light"), "TRANSMISSION": n_("Transmitted Light"),
               "EMIT": n_("Emitted Light")}
NODE_LABEL = n_("Node output {name}")
OUTPUT_IDENTIFIER = n_("{output} ({identifier})")
NEED_LIGHT_PASS = n_("Choose at least one pass for Diffuse, Glossy or Transmission.")
NO_MATERIAL_CHANNELS = n_("No material channels were baked.")


def channel_label(channel):
    """A channel as a person reads it: a lighting map with its passes when they are not all of them, a node map by
    its file's name."""
    if not extra.is_extra(channel):
        return iface_(CHANNEL_LABELS[channel]) if channel in CHANNEL_LABELS else None
    head, first, rest = extra.parse(channel)
    if head == extra.NODE:
        return iface_(NODE_LABEL, name=rest)
    label = iface_(LIGHT_LABELS[first])
    if tuple(rest) != extra.PASSES[first]:
        label = iface_("{map} ({passes})", map=label, passes=list_join(iface_(PASS_LABELS[part]) for part in rest))
    return label


def channel_list(channels):
    return join([label for label in (channel_label(channel) for channel in channels) if label])


def title(facts):
    names = ", ".join(facts.get("targets") or [])
    return plural_(len(facts.get("targets") or [1]), "Bake the texture set of {names}",
                   "Bake the texture sets of {names}", names=names)


def approval_lines(facts, request):
    """What a texture-set bake will bake and write, from its admission facts."""
    lines = []
    for name, channels in (facts.get("channels") or {}).items():
        if channels:
            lines.append(iface_("{object}: {maps}", object=name, maps=channel_list(channels)))
    for item in facts.get("node_maps") or ():
        output = iface_(item["output"])
        if output in map(iface_, item.get("other_outputs", ())):
            output = iface_(OUTPUT_IDENTIFIER, output=output, identifier=item["output_identifier"])
        lines.append(iface_("Node output {node} > {output} in {material}", node=item["node"],
                            output=output, material=item["material"]))
    lines.append(iface_("Packing: {packing}; {format} files", packing=iface_(PACKING_LABELS.get(
        request.get("packing", "SEPARATE"), "")), format=FORMAT_LABELS.get(request.get("format", "PNG"), "")))
    if facts.get("files"):
        lines.append(plural_(facts["files"], "Writes {count} map", "Writes {count} maps"))
    if facts.get("light_samples"):
        lines.append(plural_(facts["light_samples"], "Lighting maps: {count} sample a texel",
                             "Lighting maps: {count} samples a texel"))
    for name, tiles in (facts.get("tiles") or {}).items():
        lines.append(iface_("{object}: UDIM tiles {tiles}", object=name, tiles=", ".join(str(n) for n in tiles)))
    if facts.get("approximated"):
        lines.append(iface_("Read approximately (not a BSDF Angelo knows): {nodes}",
                            nodes=", ".join(facts["approximated"])))
    for pair in facts.get("pairs") or ():
        lines.append(iface_("From {sources} onto {target}", sources=", ".join(pair["sources"]), target=pair["target"]))
    if facts.get("atlas"):
        lines.append(iface_("One texture set for {objects}; where their UVs overlap, the later one is kept",
                            objects=", ".join(facts["atlas"].get("targets") or facts.get("targets") or [])))
    if facts.get("material") and facts.get("atlas"):
        lines.append(iface_("Makes one new baked material for them; nothing is assigned."))
    elif facts.get("material"):
        lines.append(iface_("Makes a new baked material per object; nothing is assigned."))
    lines.append(iface_("Bakes into temporary images; your images and materials stay as they are."))
    return lines


def facts_line(record):
    """The chat card's one-line summary: how many maps, of which objects."""
    detail = record["detail"]
    parts = []
    if detail.get("files"):
        parts.append(plural_(detail["files"], "{count} map", "{count} maps"))
    if detail.get("targets"):
        parts.append(", ".join(detail["targets"]))
    if detail.get("packing"):
        parts.append(iface_(PACKING_LABELS.get(detail["packing"], "")))
    return parts


def receipt_lines(receipt):
    lines = []
    if receipt.get("maps"):
        lines.append(iface_("Maps written: {count}", count=receipt["maps"]))
    materials = receipt.get("materials") or []
    names = [name for name in materials if isinstance(name, str)]
    if names:
        lines.append(iface_("Baked materials: {names}", names=", ".join(names)))
    elif materials and all(isinstance(item, dict) and item.get("error") == NO_MATERIAL_CHANNELS for item in materials):
        lines.append(iface_(NO_MATERIAL_CHANNELS))
    return lines


_NAME_CLASHES = (
    re.compile(r"Node map name \S+ conflicts with map file (?P<name>\S+); give the node map another name"),
    re.compile(r"\S+ is the name of a texture set's own (?P<name>\S+) map; give the node map another name"),
    re.compile(r"node_maps writes two files named (?P<name>\S+); give one a name"),
)


def admission_refusal(error):
    """Show a node resolution template, or recognize the English errors wrapped by the request validator."""
    from . import bake_maps_writers as writers
    if writers.busy_jobs(error):   # The jobs a busy file runs, by kind, in the interface language.
        return writers.shown(writers.busy_jobs(error))
    if getattr(error, "template", None):
        from .display_text import error_message
        return error_message(error)
    message = str(error)
    for pattern in _NAME_CLASHES:
        if match := pattern.fullmatch(message):
            return iface_("{name} is already a map filename. Give the node map another name.", **match.groupdict())
    if match := re.fullmatch(r"(\S+) is already one of this texture set's files \(packing \w+\); "
                             r"give the custom packed map another name", message):
        return iface_("{name} is already a map filename. Give the custom packed map another name.",
                      name=match[1])
    if message.startswith(("node_maps lists ", "Each of node_maps ", "A node map's ")):
        return iface_("Check the node map selection.")
    if message == "A SHADOW light map takes no passes; leave passes out":
        return iface_("Shadow maps have no passes.")
    if message == "COMBINED needs EMIT, or DIRECT or INDIRECT with one of DIFFUSE, GLOSSY or TRANSMISSION":
        return iface_("Combined Lighting needs emission or a diffuse, glossy or transmission contribution with direct "
                      "or indirect light.")
    if message.endswith(" needs one of DIRECT, INDIRECT or COLOR"):
        return iface_(NEED_LIGHT_PASS)
    if match := re.fullmatch(r"([A-Z]+)'s passes are from: .+, each once", message):
        if match[1] in LIGHT_LABELS:
            passes = list_join(iface_(PASS_LABELS[part]) for part in extra.PASSES[match[1]])
            return iface_("For {map}, choose from {passes} and use each pass once.",
                          map=iface_(LIGHT_LABELS[match[1]]), passes=passes)
    if message.startswith(("light_maps lists ", "Each of light_maps ", "A light map's map is ", "light_maps names ")):
        return iface_("Check the lighting maps and their passes.")
    return iface_(message)


def folder_text(folder):
    """A workspace folder as one unit in a sentence: never broken at its own spaces, and laid out in its own direction
    inside right-to-left text (``rtl_isolate.isolate``), so the sentence's period stays after it."""
    from .rtl_isolate import isolate
    return isolate(folder.replace(" ", "\u00a0")) if folder else folder
