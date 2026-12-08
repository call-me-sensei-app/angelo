# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native coverage, wall time, and guarded-walk equivalence on stored runtime RNA."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json
from pathlib import Path
from statistics import median
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
import zlib

import _bpy
import addon_utils
import bpy

from angelo_agent import exact_fence, native_fingerprint, program_admission, program_dependencies as dependencies
from angelo_agent.program_job_state import ProgramError
from angelo_agent.program_verification import ProgramVerificationMixin


FP = _bpy._angelo_fingerprint
COUNT = 256
SAMPLES = 3


def build_scene():
    scene = bpy.data.scenes.new("Runtime fingerprint sample")
    pairs = []
    for index in range(COUNT):
        mesh = bpy.data.meshes.new(f"Panel mesh {index}")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        material = bpy.data.materials.new(f"Panel finish {index}")
        mesh.materials.append(material)
        obj = bpy.data.objects.new(f"Panel {index}", mesh)
        obj.location.x = 2 * index
        scene.collection.objects.link(obj)
        if index % 3 == 1:
            obj.angelo_baked.ao = False
            material.angelo_web_shader.uniforms.clear()
        elif index % 3 == 2:
            obj.selection_sets.add().name = "Hinges"
            obj.angelo_baked.ao = True
            material.angelo_web_shader.uniforms.add().value = 0.25
        pairs.append((obj, material))
    with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
        scene.view_layers[0].update()
    return scene, pairs


def wall_time(operation):
    operation()  # Populate RNA and dependency caches before taking samples.
    samples = []
    for _ in range(SAMPLES):
        start = perf_counter()
        operation()
        samples.append((perf_counter() - start) * 1000)
    return {"median_ms": median(samples), "samples_ms": samples}


def stage_fixture(scene):
    owned = [scene, *scene.objects]
    for obj in scene.objects:
        if obj.data is not None:
            owned.append(obj.data)
        owned.extend(slot.material for slot in obj.material_slots if slot.material is not None)
    return SimpleNamespace(scene=scene, originals={}, objects={}, owned_ids=owned, binding={"writes": ()},
                           context=SimpleNamespace(created_ids=()))


def measure(scene, pairs):
    probe = bpy.data.scenes.new("One stage root at a time")
    counts = {check: {"objects": 0, "materials": 0} for check in ("closure", "custom_links", "stage_isolation")}
    for obj, material in pairs:
        result = FP.program_closure_digest(obj)
        if result is not None:
            counts["closure"]["objects"] += 1
            counts["closure"]["materials"] += int(material.session_uid in result[1])
        counts["custom_links"]["objects"] += int(FP.check_custom_links(obj) is True)
        counts["custom_links"]["materials"] += int(FP.check_custom_links(material) is True)
        probe.collection.objects.link(obj)
        result = FP.check_stage_isolation(probe)
        if result is not None:
            counts["stage_isolation"]["objects"] += 1
            # This probe has one object and one mesh. Reaching a third block requires its material.
            counts["stage_isolation"]["materials"] += int(result[1] >= 3)
        probe.collection.objects.unlink(obj)
    bpy.data.scenes.remove(probe)

    def fingerprints():
        for obj, _ in pairs:
            dependencies._fingerprint(obj)

    def custom_links():
        for obj, material in pairs:
            program_admission.assert_supported_custom_links(obj)
            program_admission.assert_supported_custom_links(material)

    stage = stage_fixture(scene)
    return {
        "objects": len(pairs), "materials": len(pairs), "native_counts": counts,
        "native_fraction": {check: {kind: count / len(pairs) for kind, count in values.items()}
                            for check, values in counts.items()},
        "whole_scene_stage_native": FP.check_stage_isolation(scene) is not None,
        "wall": {"closure": wall_time(fingerprints), "custom_links": wall_time(custom_links),
                 "stage_isolation": wall_time(lambda: ProgramVerificationMixin().check_stage(stage))},
    }


def digest_pair(obj):
    native = FP.program_closure_digest(obj)
    assert native is not None, "Runtime RNA sent this closure to Python"
    with patch.object(native_fingerprint, "program_closure_digest", return_value=None):
        python = dependencies._fingerprint(obj)
    assert set(native[1]) == {block.session_uid for block in dependencies._mutable_dependencies(obj)}
    return native[0], python


def rejects(operation, code, message):
    try:
        operation()
    except ProgramError as error:
        assert error.code == code and message in str(error), (error.code, str(error))
        return error
    raise AssertionError(f"Expected {code} for {message}")


def equivalence(scene, obj, material):
    from angelo_agent.program_verification import _check_stage_python

    stage = stage_fixture(scene)
    owned_uids = {block.session_uid for block in stage.owned_ids}
    before = digest_pair(obj)
    for name in ("angelo_baked", "angelo_decal"):
        assert not obj.is_property_set(name)
        getattr(obj, name)
    assert not material.is_property_set("angelo_web_shader")
    web = material.angelo_web_shader
    assert digest_pair(obj) == before
    obj.angelo_baked.ao = False
    obj.active_selection_set = 0
    web.uniforms.add()
    web.uniforms.clear()
    assert digest_pair(obj) == before

    def changed():
        assert all(a != b for a, b in zip(before, digest_pair(obj)))

    obj.angelo_baked.ao = True
    changed()
    obj.angelo_baked.ao = False
    assert digest_pair(obj) == before
    row = web.uniforms.add()
    changed()  # A row of defaults still contributes.
    row_start = digest_pair(obj)
    row.color = (0.25, 0.5, 0.75)
    assert all(a != b for a, b in zip(row_start, digest_pair(obj)))
    web.uniforms.clear()
    assert digest_pair(obj) == before

    for block in (obj, material):
        assert FP.check_custom_links(block) is True
        with exact_fence.fence():
            program_admission._walk_custom_links(block)
    assert FP.check_stage_isolation(scene) is not None
    with exact_fence.fence():
        _check_stage_python(stage, owned_uids)

    outside = bpy.data.objects.new("Unstaged link target", None)
    try:
        obj.angelo_baked.sources.add().object = outside
        link_message = "ID-valued custom properties"
        rejects(lambda: program_admission.assert_supported_custom_links(obj), "UNSUPPORTED", link_message)
        with exact_fence.fence():
            rejects(lambda: program_admission._walk_custom_links(obj), "UNSUPPORTED", link_message)
            stage_message = "outside its isolated scene"
            rejects(lambda: native_fingerprint.check_stage_isolation(scene, None), "INTERNAL_ERROR", stage_message)
            rejects(lambda: _check_stage_python(stage, owned_uids), "INTERNAL_ERROR", stage_message)
    finally:
        obj.angelo_baked.sources.clear()
        bpy.data.objects.remove(outside)
    assert digest_pair(obj) == before


def incompatible_storage(obj):
    class RuntimeStorageFixture(bpy.types.PropertyGroup):
        vector: bpy.props.FloatVectorProperty(size=3)
        target: bpy.props.IntProperty()

    bpy.utils.register_class(RuntimeStorageFixture)
    bpy.types.Object.runtime_storage_fixture = bpy.props.PointerProperty(type=RuntimeStorageFixture)
    try:
        settings = obj.runtime_storage_fixture
        settings.vector = (0.25, 0.5, 0.75)
        settings.target = 12
        for name, replacement in (("vector", bpy.props.FloatVectorProperty(size=4)),
                                  ("target", bpy.props.PointerProperty(type=bpy.types.Material))):
            before = tuple(settings[name]) if name == "vector" else settings[name]
            setattr(RuntimeStorageFixture, name, replacement)
            for read in (dependencies._fingerprint, dependencies._rna_values):
                error = rejects(lambda: read(obj), "UNSUPPORTED", f"RuntimeStorageFixture.{name}")
                assert error.details["reason"] == "incompatible_storage"
                after = tuple(settings[name]) if name == "vector" else settings[name]
                assert after == before, "The exact read repaired the original storage"
            del settings[name]
    finally:
        obj.property_unset("runtime_storage_fixture")
        del bpy.types.Object.runtime_storage_fixture
        bpy.utils.unregister_class(RuntimeStorageFixture)


def runtime_enums(obj):
    calls = []
    items = [("NEAR", "Near", "", 3), ("FAR", "Far", "", 11)]

    def dynamic_items(_owner, _context):
        calls.append(True)
        return items

    bpy.types.Object.runtime_fixed_range = bpy.props.EnumProperty(items=items, default="NEAR")
    bpy.types.Object.runtime_dynamic_range = bpy.props.EnumProperty(items=dynamic_items, default=3)
    try:
        before = digest_pair(obj)
        assert not calls
        obj.runtime_fixed_range = "FAR"
        fixed = digest_pair(obj)
        assert all(left != right for left, right in zip(before, fixed)) and not calls
        obj.runtime_dynamic_range = "FAR"
        calls.clear()  # The ordinary setter can consult its enum items.
        dynamic = digest_pair(obj)
        assert all(left != right for left, right in zip(fixed, dynamic)) and not calls
        assert dependencies._rna_values(obj)["runtime_dynamic_range"] == 11
        assert not calls
    finally:
        for name in ("runtime_fixed_range", "runtime_dynamic_range"):
            obj.property_unset(name)
            delattr(bpy.types.Object, name)


def runtime_group_wrappers(scene, obj):
    calls = []
    base = bpy.types.PropertyGroup

    class ClassCreationMeta(type(base)):
        def __new__(mcls, *args):
            calls.append("metaclass __new__")
            return super().__new__(mcls, *args)

    class InstanceCallMeta(type(base)):
        def __call__(cls, *args):
            calls.append("metaclass __call__")
            return super().__call__(*args)

    def getattribute(self, name):
        calls.append("__getattribute__")
        return base.__getattribute__(self, name)

    def getattr_missing(self, name):
        calls.append("__getattr__")
        raise AttributeError(name)

    def new(cls, *args):
        calls.append("__new__")
        return base.__new__(cls, *args)

    def init(self, *args):
        calls.append("__init__")
        base.__init__(self, *args)

    def finalize(self):
        calls.append("__del__")

    cases = (
        ("Native", type(base), {}, True),
        ("ClassCreation", ClassCreationMeta, {}, True),
        ("InstanceCall", InstanceCallMeta, {}, False),
        ("Getattribute", type(base), {"__getattribute__": getattribute}, False),
        ("Getattr", type(base), {"__getattr__": getattr_missing}, False),
        ("New", type(base), {"__new__": new}, False),
        ("Init", type(base), {"__init__": init}, False),
        ("Finalize", type(base), {"__del__": finalize}, False),
    )
    operations = (lambda: FP.program_closure_digest(obj), lambda: FP.check_custom_links(obj),
                  lambda: FP.check_stage_isolation(scene))
    for suffix, metaclass, hooks, readable in cases:
        name = f"RuntimeFingerprint{suffix}Group"
        cls = metaclass(name, (base,), {"__slots__": (), "__module__": __name__,
                                       "__annotations__": {"count": bpy.props.IntProperty()}, **hooks})
        bpy.utils.register_class(cls)
        bpy.types.Object.fingerprint_group_fixture = bpy.props.PointerProperty(type=cls)
        try:
            obj.fingerprint_group_fixture.count = 7  # Allocate the backing group before guarded reads.
            if metaclass is InstanceCallMeta:
                assert "metaclass __call__" in calls
            calls.clear()
            for read in operations:
                if readable:
                    assert read() is not None, name
                else:
                    try:
                        read()
                    except ValueError as error:
                        assert error.args == ("rna_python_read", name, None), error
                    else:
                        raise AssertionError(f"Expected wrapper refusal for {name}")
                assert not calls, (name, calls)
            # Review r8 MUST 4: bind and stage take the guarded Python walk; it admits exactly the same wrappers.
            try:
                with patch.object(native_fingerprint, "program_closure_digest", return_value=None):
                    dependencies._fingerprint(obj)
            except ProgramError as error:
                assert not readable and error.code == "UNSUPPORTED", (name, error.code, str(error))
            else:
                assert readable, f"Expected the guarded walk to refuse {name}"
            assert not calls, (name, calls)
        finally:
            obj.property_unset("fingerprint_group_fixture")
            del bpy.types.Object.fingerprint_group_fixture
            bpy.utils.unregister_class(cls)


def runtime_node_wrappers(scene, obj):
    class RuntimeFingerprintNode(bpy.types.Node):
        __slots__ = ()
        bl_idname = "RuntimeFingerprintNode"
        bl_label = "Fingerprint node"

        @classmethod
        def poll(cls, node_tree):
            return node_tree.bl_idname == "GeometryNodeTree"

    class RuntimeFingerprintSocket(bpy.types.NodeSocket):
        __slots__ = ()
        bl_idname = "RuntimeFingerprintSocket"
        bl_label = "Fingerprint socket"

        def draw(self, context, layout, node, text):
            layout.label(text=text)

    bpy.utils.register_class(RuntimeFingerprintSocket)
    bpy.utils.register_class(RuntimeFingerprintNode)
    tree = bpy.data.node_groups.new("Runtime wrapper graph", "GeometryNodeTree")
    modifier = obj.modifiers.new("Runtime wrapper graph", 'NODES')
    try:
        tree.is_modifier = True
        modifier.node_group = tree
        node = tree.nodes.new(RuntimeFingerprintNode.bl_idname)
        socket = node.inputs.new(RuntimeFingerprintSocket.bl_idname, "Input")
        assert type(node) is RuntimeFingerprintNode and type(socket) is RuntimeFingerprintSocket
        before = FP.program_closure_digest(obj)
        assert before is not None and tree.session_uid in before[1]
        for wrapper in (node, socket):
            wrapper.name += " edited"
            after = FP.program_closure_digest(obj)
            assert after is not None and before[0] != after[0]
            before = after
        assert FP.check_custom_links(obj) is True
        assert FP.check_stage_isolation(scene) is not None
    finally:
        obj.modifiers.remove(modifier)
        bpy.data.node_groups.remove(tree)
        bpy.utils.unregister_class(RuntimeFingerprintNode)
        bpy.utils.unregister_class(RuntimeFingerprintSocket)


def hook_membership(scene):
    """Review r8 MUST 1: a dynamic-length array (Hook vertex membership) is part of the exact digest."""
    mesh = bpy.data.meshes.new("Hooked mesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    obj = bpy.data.objects.new("Hooked", mesh)
    scene.collection.objects.link(obj)
    hook = obj.modifiers.new("Hook", 'HOOK')
    try:
        digests = []
        for indices in ((0, 1), (0, 2), (0, 1)):
            hook.vertex_indices_set(indices)
            native = FP.program_closure_digest(obj)
            assert native is not None, "Hook membership sent the closure to Python"
            digests.append(native[0])
        assert digests[0] != digests[1] and digests[0] == digests[2], digests
    finally:
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)


def packed_crc():
    from angelo_agent.decal_fingerprint import packed_crc as crc

    image = bpy.data.images.new("Packed sample", 2, 2)
    first, second = b"abcde", b"uvwxy"
    try:
        image.pack(data=first, data_len=len(first))
        assert crc(image) == crc(image) == f"{zlib.crc32(first):08x}"
        previous = FP.packed_file_token(image)
        assert previous is not None and FP.packed_file_token(image, previous) is previous
        image.pack(data=second, data_len=len(second))
        assert FP.packed_file_token(image, previous) is not previous
        assert crc(image) == f"{zlib.crc32(second):08x}"
    finally:
        bpy.data.images.remove(image)


def enum_item_lifetime():
    from angelo_agent import flow_video_node

    items = flow_video_node._choice("resolution", "resolutions").keywords["items"]
    with patch.object(flow_video_node, "_offer", return_value={"resolutions": ("384p", "768p")}):
        assert items(object(), None) is items(object(), None)
    with patch.object(flow_video_node, "_offer", return_value={"resolutions": ("576p",)}):
        assert items(object(), None) == [("576p", "576p", "")]


def main():
    assert addon_utils.enable("angelo_agent", default_set=False, persistent=False) is not None
    scene, pairs = build_scene()
    report = measure(scene, pairs)
    if os.environ.get("ANGELO_QA_ADDRESS_BASELINE") != "1":
        assert report["whole_scene_stage_native"], report
        assert all(count == COUNT for values in report["native_counts"].values() for count in values.values()), report
        equivalence(scene, *pairs[0])
        incompatible_storage(pairs[0][0])
        runtime_enums(pairs[0][0])
        runtime_group_wrappers(scene, pairs[0][0])
        runtime_node_wrappers(scene, pairs[0][0])
        hook_membership(scene)
        packed_crc()
        enum_item_lifetime()
    report.update(success=True, phase="complete")
    (Path(os.environ["ANGELO_QA_DIR"]) / "runtime-fingerprints.json").write_text(json.dumps(report, indent=2))


main()
